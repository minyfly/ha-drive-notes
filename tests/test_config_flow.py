"""Setup, reauth, options and diagnostics."""

import json
from contextlib import contextmanager
from unittest.mock import patch

import pytest
from fake_drive import EMAIL, FOLDER_ID, KEY, KEY_FILE
from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.drive_notes import api
from custom_components.drive_notes.const import (
    CONF_FOLDER_ID,
    CONF_KEY,
    CONF_POLL_INTERVAL,
    DOMAIN,
)
from custom_components.drive_notes.diagnostics import async_get_config_entry_diagnostics

LINK = f"https://drive.google.com/drive/folders/{FOLDER_ID}?usp=sharing"
UPLOAD = {"key_file": "0123456789abcdef0123456789abcdef"}
MENU = "sensor.drive_notes_weekly_menu"


@pytest.fixture(autouse=True)
def integrations(enable_custom_integrations, hass_storage):
    """Let Home Assistant find the integration."""


@pytest.fixture
def key_file(tmp_path):
    """Stand in for HA's upload helper. Returns the file that was 'uploaded'."""
    path = tmp_path / "key.json"
    path.write_text(KEY_FILE)

    @contextmanager
    def uploaded(hass, file_id):
        if not path.exists():
            raise ValueError("File does not exist")
        yield path

    with patch(
        "custom_components.drive_notes.config_flow.process_uploaded_file", uploaded
    ):
        yield path


async def submit(hass, result, data):
    return await hass.config_entries.flow.async_configure(result["flow_id"], data)


async def to_folder_step(hass):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert (result["type"], result["step_id"]) == (FlowResultType.FORM, "user")
    result = await submit(hass, result, UPLOAD)
    assert (result["step_id"], result["errors"]) == ("folder", {})
    return result


async def test_setup(hass, google, key_file):
    google.add("menu_1", "Weekly Menu.md")
    result = await to_folder_step(hass)
    assert result["description_placeholders"]["email"] == EMAIL
    result = await submit(hass, result, {"folder": LINK})
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Drive Notes"
    assert result["data"] == {CONF_KEY: KEY, CONF_FOLDER_ID: FOLDER_ID}
    assert hass.states.get(MENU).attributes["status"] == "ok"


async def test_view_only_folder_is_allowed_with_a_warning(hass, google, key_file):
    google.folder["capabilities"]["canEdit"] = False
    result = await submit(hass, await to_folder_step(hass), {"folder": FOLDER_ID})
    assert (result["type"], result["step_id"]) == (FlowResultType.FORM, "view_only")
    result = await submit(hass, result, {})
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_only_one_setup(hass, entry):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["reason"] == "single_instance_allowed"


@pytest.mark.parametrize(
    ("content", "token_failure", "network", "errors"),
    [
        ("not a key", None, None, {"key_file": "invalid_key"}),
        ("[" + " " * 70_000 + "]", None, None, {"key_file": "invalid_key"}),
        (None, None, None, {"key_file": "upload_missing"}),
        ("good", (400, {"error": "invalid_grant"}), None, {"base": "key_rejected"}),
        ("good", None, "network", {"base": "cannot_connect"}),
    ],
)
async def test_key_problems_can_be_fixed(
    hass, google, key_file, content, token_failure, network, errors
):
    if content is None:
        key_file.unlink()
    elif content != "good":
        key_file.write_text(content)
    google.token_failure = token_failure
    google.failure = network
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await submit(hass, result, UPLOAD)
    assert (result["step_id"], result["errors"]) == ("user", errors)

    key_file.write_text(KEY_FILE)
    google.token_failure = google.failure = None
    assert (await submit(hass, result, UPLOAD))["step_id"] == "folder"


@pytest.mark.parametrize(
    ("problem", "errors"),
    [
        ({"failure": (403, "accessNotConfigured")}, {"base": "api_disabled"}),
        ({"shared": False}, {"base": "folder_not_shared"}),
        ({"folder": {"mimeType": "text/plain"}}, {"base": "not_a_folder"}),
        (
            {"folder": {"mimeType": api.FOLDER_MIME, "trashed": True}},
            {"base": "folder_trashed"},
        ),
        ({"failure": (503, "backendError")}, {"base": "cannot_connect"}),
    ],
)
async def test_folder_problems_can_be_fixed(hass, google, key_file, problem, errors):
    result = await to_folder_step(hass)
    good = {name: getattr(google, name) for name in problem}
    for name, value in problem.items():
        setattr(google, name, value)
    result = await submit(hass, result, {"folder": LINK})
    assert (result["step_id"], result["errors"]) == ("folder", errors)
    for name, value in good.items():
        setattr(google, name, value)
    result = await submit(hass, result, {"folder": LINK})
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_folder_text_that_is_not_a_link(hass, google, key_file):
    result = await submit(hass, await to_folder_step(hass), {"folder": "HA Notes"})
    assert result["errors"] == {"folder": "invalid_folder"}


async def test_reauth_keeps_entities(hass, entry: MockConfigEntry, google, key_file):
    google.add("menu_1", "Weekly Menu.md")
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, CONF_KEY: {**KEY, "private_key_id": "old"}}
    )
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    note = entry.runtime_data.data.notes.keys()

    result = await entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"
    google.shared = False
    result = await submit(hass, result, UPLOAD)
    assert result["errors"] == {"base": "new_account_not_shared"}
    assert result["description_placeholders"]["email"] == EMAIL
    key_file.write_text("not a key")
    result = await submit(hass, result, UPLOAD)
    assert result["errors"] == {"key_file": "invalid_key"}

    google.shared = True
    key_file.write_text(KEY_FILE)
    result = await submit(hass, result, UPLOAD)
    await hass.async_block_till_done()
    assert result["reason"] == "reauth_successful"
    assert entry.data == {CONF_KEY: KEY, CONF_FOLDER_ID: FOLDER_ID}
    assert entry.state is ConfigEntryState.LOADED
    assert entry.runtime_data.data.notes.keys() == note
    assert hass.states.async_entity_ids("sensor") == [MENU]


async def test_options_change_the_polling_interval(hass, entry, google):
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_POLL_INTERVAL: 60}
    )
    await hass.async_block_till_done()
    assert entry.options == {CONF_POLL_INTERVAL: 60}
    assert entry.runtime_data.update_interval.total_seconds() == 60


async def test_diagnostics_reveal_nothing_private(hass, entry, google):
    google.add("menu_file_id", "Weekly Menu.md", "Secret tacos")
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    data = await async_get_config_entry_diagnostics(hass, entry)
    assert data["connected"] is True
    assert data["notes"][0]["content_length"] == len("Secret tacos")
    text = json.dumps(data, default=str)
    for private in (
        EMAIL,
        FOLDER_ID,
        "menu_file_id",
        "Secret",
        "Weekly Menu",
        KEY["private_key_id"],
        "PRIVATE KEY",
        "made-up-1",
    ):
        assert private not in text
