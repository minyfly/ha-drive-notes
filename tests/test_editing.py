"""Editing notes through the commands the card uses."""

import asyncio
from datetime import timedelta

import pytest
from fake_drive import FOLDER_ID, KEY
from homeassistant.components.recorder import Recorder, migration
from homeassistant.helpers import recorder as recorder_helper
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)
from sqlalchemy import inspect, text
from sqlalchemy.orm import Session

from custom_components.drive_notes import api
from custom_components.drive_notes.const import MAX_NOTE_BYTES
from custom_components.drive_notes.notes import checksum, encode_like

MENU = "sensor.drive_notes_weekly_menu"
OLD = "- **Mon:** Tacos\n"
NEW = "- **Mon:** Soup\n"


@pytest.fixture
async def card(hass, entry, google, hass_ws_client):
    """Send the card's commands to a running integration with one note."""
    google.add("menu_1", "Weekly Menu.md", OLD)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    client = await hass_ws_client(hass)

    async def send(command, entity_id=MENU, **data):
        await client.send_json_auto_id(
            {"type": f"drive_notes/note/{command}", "entity_id": entity_id, **data}
        )
        reply = await client.receive_json()
        return reply["result"] if reply["success"] else reply["error"]["message"]

    return send


async def poll(hass, entry, times=1):
    for _ in range(times):
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()


def shown(hass):
    return hass.states.get(MENU).attributes["content"]


def md5(content):
    return checksum(content.encode())


async def test_get_returns_the_newest_text(card, google):
    google.edit("menu_1", NEW)
    assert await card("get") == {"content": NEW, "checksum": md5(NEW)}


async def test_save(hass, entry, card, google, hass_storage):
    reply = await card("save", content=NEW, base_checksum=md5(OLD))
    assert reply == {"result": "saved", "checksum": md5(NEW)}
    assert google.files["menu_1"].data == NEW.encode()
    # Shown right away, without waiting for a poll or a download.
    assert shown(hass) == NEW
    assert hass.states.get(MENU).state > "2026-01-01T08:00:00+00:00"
    [saved] = hass_storage[f"drive_notes.{entry.entry_id}"]["data"]["notes"]
    assert saved["text"] == NEW
    downloads = len(google.downloads)
    await poll(hass, entry)
    assert len(google.downloads) == downloads


async def test_conflict_saves_nothing_and_can_be_overruled(hass, card, google):
    google.edit("menu_1", "from the Mac")
    reply = await card("save", content=NEW, base_checksum=md5(OLD))
    assert reply == {
        "result": "conflict",
        "content": "from the Mac",
        "checksum": md5("from the Mac"),
    }
    assert google.uploads == []

    # Overruling only counts for the version that was shown.
    google.edit("menu_1", "from the Mac again")
    second = await card("save", content=NEW, base_checksum=reply["checksum"])
    assert second["result"] == "conflict"
    third = await card("save", content=NEW, base_checksum=second["checksum"])
    assert third["result"] == "saved"
    assert shown(hass) == NEW


async def test_retry_after_a_lost_answer(hass, card, google):
    google.lose_upload_replies = 1
    reply = await card("save", content=NEW, base_checksum=md5(OLD))
    assert reply == "Can't connect to Google Drive."
    assert shown(hass) == OLD
    reply = await card("save", content=NEW, base_checksum=md5(OLD))
    assert reply == {"result": "saved", "checksum": md5(NEW)}
    assert google.uploads == ["menu_1"]
    assert shown(hass) == NEW


async def test_too_large(card, google):
    long = "é" * (MAX_NOTE_BYTES // 2)
    reply = await card("save", content=long + "x", base_checksum=md5(OLD))
    assert "over 64 KB" in reply
    assert google.uploads == []
    reply = await card("save", content=long, base_checksum=md5(OLD))
    assert reply["result"] == "saved"


async def test_view_only(card, google):
    google.set_state("menu_1", can_edit=False)
    message = "This note is view-only in Google Drive."
    assert await card("get") == message
    assert await card("save", content=NEW, base_checksum=md5(OLD)) == message


@pytest.mark.parametrize(
    ("data", "message"),
    [(b"x" * (MAX_NOTE_BYTES + 1), "over 64 KB"), (b"\xff\xfe", "not UTF-8")],
)
async def test_file_that_cannot_be_edited(card, google, data, message):
    google.edit("menu_1", data)
    assert message in await card("get")
    assert message in await card("save", content=NEW, base_checksum=md5(OLD))
    assert google.files["menu_1"].data == data


async def test_drive_down(hass, card, google):
    google.failure = "network"
    assert await card("get") == "Can't connect to Google Drive."
    reply = await card("save", content=NEW, base_checksum=md5(OLD))
    assert reply == "Can't connect to Google Drive."
    assert shown(hass) == OLD


async def test_saving_ends_an_outage(hass, entry, card, google):
    google.failure = "network"
    await poll(hass, entry)
    assert hass.states.get(MENU).attributes["status"] == "stale"
    google.failure = None
    await card("save", content=NEW, base_checksum=md5(OLD))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get(MENU).attributes["status"] == "ok"
    assert shown(hass) == NEW


@pytest.mark.parametrize("state", [{"trashed": True}, {"in_folder": False}])
async def test_gone_file_is_never_written(card, google, state):
    google.set_state("menu_1", **state)
    message = "This note's file is no longer in the Drive folder."
    assert await card("get") == message
    assert await card("save", content=NEW, base_checksum=md5(OLD)) == message
    assert google.uploads == []


async def test_replaced_file(hass, entry, card, google):
    new_id = google.replace("menu_1", "from the Mac")
    reply = await card("save", content=NEW, base_checksum=md5(OLD))
    assert reply["result"] == "conflict"
    assert reply["content"] == "from the Mac"
    reply = await card("save", content=NEW, base_checksum=reply["checksum"])
    assert reply["result"] == "saved"
    assert google.uploads == [new_id]
    await poll(hass, entry, 3)
    assert hass.states.async_entity_ids("sensor") == [MENU]
    assert shown(hass) == NEW


async def test_replacement_is_not_another_note(hass, entry, card, google):
    google.add("menu_2", "Weekly Menu.md", "a second note with the same name")
    await poll(hass, entry, 3)
    google.set_state("menu_1", trashed=True)
    reply = await card("save", content=NEW, base_checksum=md5(OLD))
    assert "no longer in the Drive folder" in reply
    assert google.uploads == []


async def test_renamed_file_is_still_saved(card, google):
    google.files["menu_1"].name = "Dinner Plan.md"
    reply = await card("save", content=NEW, base_checksum=md5(OLD))
    assert reply["result"] == "saved"


async def test_old_listing_after_a_save(hass, entry, card, google, freezer):
    google.lag = 9999
    first = await card("save", content=NEW, base_checksum=md5(OLD))
    downloads = len(google.downloads)
    await poll(hass, entry, 2)
    assert shown(hass) == NEW
    assert hass.states.get(MENU).state > "2026-01-01T08:00:00+00:00"
    assert len(google.downloads) == downloads

    # Going back to the first text makes that checksum the right one again.
    google.lag = 0
    await card("save", content=OLD, base_checksum=first["checksum"])
    await poll(hass, entry)
    assert shown(hass) == OLD

    # Someone else's return to an earlier text is only held back for a minute.
    google.edit("menu_1", NEW)
    await poll(hass, entry)
    assert shown(hass) == OLD
    freezer.tick(timedelta(seconds=61))
    await poll(hass, entry)
    assert shown(hass) == NEW


async def test_save_waits_for_a_running_poll(hass, entry, card, google, monkeypatch):
    coordinator = entry.runtime_data
    listed, go_on = asyncio.Event(), asyncio.Event()
    list_files = coordinator._client.list_files

    async def slow_list(folder_id):
        files = await list_files(folder_id)
        listed.set()
        await go_on.wait()
        return files

    google.edit("menu_1", "from the Mac")
    monkeypatch.setattr(coordinator._client, "list_files", slow_list)
    polling = hass.async_create_task(coordinator.async_refresh())
    await listed.wait()
    saving = hass.async_create_task(
        card("save", content=NEW, base_checksum=md5("from the Mac"))
    )
    for _ in range(20):
        await asyncio.sleep(0)
    assert google.uploads == []
    go_on.set()
    await polling
    assert (await saving)["result"] == "saved"
    assert shown(hass) == NEW


async def test_two_saves_at_once(hass, entry, card, google):
    coordinator = entry.runtime_data
    key = next(iter(coordinator.data.notes))
    results = await asyncio.gather(
        coordinator.save_note(key, "one", md5(OLD)),
        coordinator.save_note(key, "two", md5(OLD)),
    )
    assert [result.saved for result in results] == [True, False]
    assert results[1].latest.content == "one"
    assert google.files["menu_1"].data == b"one"


async def test_windows_line_endings_are_kept(hass, card, google):
    original = b"\xef\xbb\xbfone\r\ntwo\r\n"
    google.edit("menu_1", original)
    note = await card("get")
    assert note["content"] == "one\r\ntwo\r\n"
    # What a browser's text box makes of it.
    reply = await card(
        "save", content="one\n2\nthree\n", base_checksum=note["checksum"]
    )
    assert reply["result"] == "saved"
    assert google.files["menu_1"].data == b"\xef\xbb\xbfone\r\n2\r\nthree\r\n"


@pytest.mark.parametrize(
    ("original", "expected"),
    [(b"", b"a\nb"), (b"x\ny\r\nz\n", b"a\nb"), (b"x\r\ny\r\nz\n", b"a\r\nb")],
)
def test_line_endings_follow_the_file(original, expected):
    assert encode_like("a\nb", original) == expected
    assert encode_like("a\r\nb", original) == expected


async def test_only_notes_can_be_reached(card):
    not_a_note = "This is not a Drive Notes note."
    assert await card("get", "binary_sensor.drive_notes_connected") == not_a_note
    assert await card("get", "sensor.unknown") == not_a_note


async def test_read_only_user(
    hass, card, google, hass_ws_client, hass_read_only_access_token
):
    client = await hass_ws_client(hass, hass_read_only_access_token)
    for command in (
        {"type": "drive_notes/note/get"},
        {"type": "drive_notes/note/save", "content": NEW, "base_checksum": md5(OLD)},
    ):
        await client.send_json_auto_id({**command, "entity_id": MENU})
        assert (await client.receive_json())["error"]["code"] == "unauthorized"
    assert google.uploads == []


async def test_not_running(hass, entry, card):
    await hass.config_entries.async_unload(entry.entry_id)
    assert await card("get") == "Drive Notes isn't running."


async def test_upload_with_an_ended_token(hass, google):
    google.add("menu_1", "Weekly Menu.md", OLD)
    client = api.DriveClient(async_get_clientsession(hass), KEY)
    file = await client.find_file("menu_1", FOLDER_ID)
    google.reject_tokens = 1
    saved = await client.upload(file.id, NEW.encode())
    assert (saved.id, saved.md5) == ("menu_1", md5(NEW))


@pytest.fixture
def recorder_types(monkeypatch):
    """HA's test plugin looks up types that HA only imports for type checkers."""
    monkeypatch.setattr(migration, "Recorder", Recorder, raising=False)
    monkeypatch.setattr(recorder_helper, "Session", Session, raising=False)


async def test_no_note_text_in_the_database(recorder_types, recorder_mock, hass, card):
    await card("get")
    await card("save", content=NEW, base_checksum=md5(OLD))
    await card("save", content="a conflicting text", base_checksum=md5(OLD))
    await async_wait_recording_done(hass)

    def everything():
        with recorder_mock.engine.connect() as connection:
            tables = inspect(connection).get_table_names()
            return "".join(
                str(connection.execute(text(f"SELECT * FROM {table}")).all())
                for table in tables
            )

    stored = await recorder_mock.async_add_executor_job(everything)
    # The note itself is recorded, so the search looks in the right place.
    assert "Weekly Menu.md" in stored
    for word in ("Tacos", "Soup", "conflicting"):
        assert word not in stored
