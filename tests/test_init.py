"""Polling, cache, entities and the refresh action in a running Home Assistant."""

import logging
from datetime import UTC, datetime, timedelta

import pytest
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.template import Template
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.drive_notes.const import CONF_POLL_INTERVAL, DOMAIN

MENU = "sensor.drive_notes_weekly_menu"
CONNECTED = "binary_sensor.drive_notes_connected"
BAD_KEY = (400, {"error": "invalid_grant", "error_description": "Invalid signature."})


@pytest.fixture
def menu(google):
    google.add("menu_1", "Weekly Menu.md", "- **Mon:** Tacos")


async def start(hass, entry):
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def poll(hass, entry, times=1):
    for _ in range(times):
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()


async def restart(hass, entry):
    await hass.config_entries.async_unload(entry.entry_id)
    await start(hass, entry)


def reauth_flows(hass):
    return [
        flow
        for flow in hass.config_entries.flow.async_progress()
        if flow["context"]["source"] == SOURCE_REAUTH
    ]


async def test_note_entity(hass, entry, google, menu):
    google.add("ignored", "CLAUDE.md")
    await start(hass, entry)
    state = hass.states.get(MENU)
    assert state.state == "2026-01-01T08:00:00+00:00"
    assert state.name == "Weekly Menu"
    attributes = dict(state.attributes)
    assert {k: attributes[k] for k in ("content", "status", "status_message")} == {
        "content": "- **Mon:** Tacos",
        "status": "ok",
        "status_message": None,
    }
    assert attributes["filename"] == "Weekly Menu.md"
    assert attributes["can_edit"] is True
    assert "stale_since" not in attributes
    assert hass.states.get(CONNECTED).state == "on"
    assert len(hass.states.async_entity_ids("sensor")) == 1


async def test_note_text_is_kept_out_of_the_database(hass, entry, menu):
    await start(hass, entry)
    assert "content" in hass.states.get(MENU).state_info["unrecorded_attributes"]


async def test_templates_in_a_note_are_not_run(hass, entry, google):
    google.add("menu_1", "Weekly Menu.md", "Sum: {{ 1 + 1 }}")
    await start(hass, entry)
    card = Template(f"{{{{ state_attr('{MENU}', 'content') }}}}", hass)
    assert card.async_render() == "Sum: {{ 1 + 1 }}"


async def test_quiet_polls_download_and_write_nothing(hass, entry, google, menu):
    await start(hass, entry)
    before = hass.states.get(MENU)
    await poll(hass, entry, 3)
    assert google.downloads == ["menu_1"]
    assert google.requests == ["list"] * 4
    after = hass.states.get(MENU)
    assert after.last_reported == before.last_reported


async def test_polls_on_schedule(hass, entry, google, menu, freezer):
    await start(hass, entry)
    google.add("menu_1", "Weekly Menu.md", "new", modified="2026-01-02T08:00:00Z")
    freezer.tick(16)
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    state = hass.states.get(MENU)
    assert state.attributes["content"] == "new"
    assert state.state == "2026-01-02T08:00:00+00:00"


async def test_new_file_is_added_while_running(hass, entry, google):
    await start(hass, entry)
    google.add("menu_1", "Weekly Menu.md")
    await poll(hass, entry)
    assert hass.states.get(MENU).attributes["status"] == "ok"


async def test_rename_keeps_the_entity(hass, entry, google, menu):
    await start(hass, entry)
    google.files["menu_1"].name = "Dinner Plan.md"
    await poll(hass, entry)
    assert hass.states.get(MENU).name == "Dinner Plan"
    assert hass.states.async_entity_ids("sensor") == [MENU]


async def test_duplicate_names(hass, entry, google, menu, caplog):
    await start(hass, entry)
    google.add("menu_2", "Weekly Menu.md", "other")
    await poll(hass, entry, 4)
    assert hass.states.get(f"{MENU}_2").attributes["content"] == "other"
    assert caplog.text.count("More than one file is named") == 1


async def test_removed_returned_and_dropped(hass, entry, google, menu, freezer):
    await start(hass, entry)
    file = google.files.pop("menu_1")
    await poll(hass, entry)
    assert hass.states.get(MENU).attributes["status"] == "ok"
    await poll(hass, entry)
    state = hass.states.get(MENU)
    assert state.attributes["status"] == "removed"
    assert state.attributes["content"] == "This note was removed from Google Drive."

    google.files["menu_1"] = file
    await poll(hass, entry)
    assert hass.states.get(MENU).attributes["content"] == "- **Mon:** Tacos"

    del google.files["menu_1"]
    await poll(hass, entry, 2)
    freezer.tick(timedelta(days=7, minutes=1))
    await poll(hass, entry)
    assert hass.states.get(MENU) is None
    assert er.async_get(hass).async_get(MENU) is None

    google.add("menu_9", "Weekly Menu.md")
    await poll(hass, entry)
    assert hass.states.get(MENU).attributes["status"] == "ok"


@pytest.mark.parametrize("cause", ["unshared", "trashed"])
async def test_hidden_folder_is_not_mistaken_for_deleted_notes(
    hass, entry, google, menu, cause
):
    await start(hass, entry)
    if cause == "unshared":
        google.shared = False
    else:
        google.folder["trashed"] = True
    await poll(hass, entry, 4)
    state = hass.states.get(MENU)
    assert state.attributes["status"] == "stale"
    assert state.attributes["content"] == "- **Mon:** Tacos"
    assert hass.states.get(CONNECTED).state == "off"


async def test_outage_backoff_and_recovery(hass, entry, google, menu, caplog, freezer):
    freezer.move_to(datetime(2026, 1, 1, 12, tzinfo=UTC))
    await start(hass, entry)
    google.failure = "network"
    seconds = []
    for _ in range(7):
        freezer.tick(60)
        await poll(hass, entry)
        seconds.append(entry.runtime_data.update_interval.total_seconds())
    assert seconds == [30, 60, 120, 240, 300, 300, 300]
    state = hass.states.get(MENU)
    assert state.attributes["status"] == "stale"
    assert state.attributes["content"] == "- **Mon:** Tacos"
    assert state.attributes["stale_since"] == datetime(2026, 1, 1, 12, tzinfo=UTC)
    assert state.attributes["can_edit"] is False
    problems = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert len([r for r in problems if DOMAIN in r.name]) == 1

    google.failure = None
    await poll(hass, entry)
    assert hass.states.get(MENU).attributes["status"] == "ok"
    assert hass.states.get(CONNECTED).state == "on"
    assert entry.runtime_data.update_interval.total_seconds() == 15


async def test_slowest_polling_still_works_during_an_outage(hass, entry, google, menu):
    hass.config_entries.async_update_entry(entry, options={CONF_POLL_INTERVAL: 300})
    await start(hass, entry)
    google.failure = (429, "rateLimitExceeded")
    await poll(hass, entry, 2)
    assert entry.runtime_data.update_interval.total_seconds() == 300


async def test_restart_during_an_outage_uses_the_cache(hass, entry, google, menu):
    await start(hass, entry)
    google.failure = "network"
    await restart(hass, entry)
    assert entry.state is ConfigEntryState.LOADED
    state = hass.states.get(MENU)
    assert state.attributes["content"] == "- **Mon:** Tacos"
    assert state.attributes["status"] == "stale"
    assert state.attributes["stale_since"] is not None

    google.failure = None
    await poll(hass, entry)
    assert hass.states.get(MENU).attributes["status"] == "ok"
    assert google.downloads == ["menu_1"]


async def test_first_start_without_drive_is_retried(hass, entry, google):
    google.failure = "network"
    await start(hass, entry)
    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_one_bad_file_does_not_stop_the_others(hass, entry, google, menu, caplog):
    google.add("bad_1", "Bad.md", "one")
    google.add("other_1", "Other.md", "one")
    google.broken_downloads["bad_1"] = (500, "backendError")
    await start(hass, entry)
    assert hass.states.get("sensor.drive_notes_bad").attributes["status"] == "error"
    assert hass.states.get("sensor.drive_notes_other").attributes["content"] == "one"

    google.broken_downloads.clear()
    await poll(hass, entry)
    assert hass.states.get("sensor.drive_notes_bad").attributes["content"] == "one"

    google.add("bad_1", "Bad.md", "two")
    google.add("other_1", "Other.md", "two")
    google.broken_downloads["bad_1"] = (403, "cannotDownloadFile")
    caplog.clear()
    await poll(hass, entry, 3)
    bad = hass.states.get("sensor.drive_notes_bad").attributes
    assert (bad["status"], bad["content"]) == ("stale", "one")
    assert bad["stale_since"] is not None
    assert hass.states.get("sensor.drive_notes_other").attributes["content"] == "two"
    assert hass.states.get(CONNECTED).state == "on"
    assert caplog.text.count("Couldn't download Bad.md") == 1


async def test_rejected_key_asks_once_and_keeps_the_notes(hass, entry, google, menu):
    await start(hass, entry)
    google.token_failure = BAD_KEY
    google.reject_tokens = 99
    await poll(hass, entry, 3)
    assert len(reauth_flows(hass)) == 1
    assert hass.states.get(MENU).attributes["content"] == "- **Mon:** Tacos"
    assert hass.states.get(MENU).attributes["status"] == "stale"

    google.token_failure = None
    google.reject_tokens = 0
    await poll(hass, entry)
    assert not reauth_flows(hass)
    assert hass.states.get(MENU).attributes["status"] == "ok"


async def test_rejected_key_at_startup(hass, entry, google, menu):
    google.token_failure = BAD_KEY
    await start(hass, entry)
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert len(reauth_flows(hass)) == 1


async def test_refresh_action(hass, entry, google, menu):
    await start(hass, entry)
    google.add("menu_1", "Weekly Menu.md", "new")
    await hass.services.async_call(DOMAIN, "refresh", blocking=True)
    assert hass.states.get(MENU).attributes["content"] == "new"
    google.failure = "network"
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(DOMAIN, "refresh", blocking=True)
    await hass.config_entries.async_unload(entry.entry_id)
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(DOMAIN, "refresh", blocking=True)


async def test_cache_is_private_and_deleted_with_the_integration(
    hass, entry, google, menu, hass_storage
):
    await start(hass, entry)
    saved = hass_storage[f"{DOMAIN}.{entry.entry_id}"]["data"]
    assert saved["notes"][0]["text"] == "- **Mon:** Tacos"
    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert f"{DOMAIN}.{entry.entry_id}" not in hass_storage


async def test_lost_cache_does_not_leave_dead_entities(
    hass, entry, google, menu, hass_storage
):
    await start(hass, entry)
    await hass.config_entries.async_unload(entry.entry_id)
    del hass_storage[f"{DOMAIN}.{entry.entry_id}"]
    await start(hass, entry)
    assert hass.states.async_entity_ids("sensor") == [MENU]
    assert hass.states.get(MENU).attributes["status"] == "ok"
