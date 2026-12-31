"""Commands the card uses to edit notes.

They are not actions, because Home Assistant's history database stores the data
of every action call, and note text must stay out of it.
"""

from __future__ import annotations

from typing import Any

import probatio
from homeassistant.auth.permissions.const import POLICY_CONTROL
from homeassistant.components import websocket_api
from homeassistant.components.sensor import DOMAIN as SENSOR_DOMAIN
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import Unauthorized
from homeassistant.helpers import config_validation as cv, entity_registry as er

from .const import DOMAIN
from .coordinator import DriveNotesConfigEntry, DriveNotesCoordinator, NoteEditError

ERR_NOT_POSSIBLE = "not_possible"


@callback
def async_setup_websocket(hass: HomeAssistant) -> None:
    """Register the commands."""
    websocket_api.async_register_command(hass, get_note)
    websocket_api.async_register_command(hass, save_note)


def _find(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, entity_id: str
) -> tuple[DriveNotesCoordinator, str]:
    """Return the coordinator and the note's key."""
    if not connection.user.permissions.check_entity(entity_id, POLICY_CONTROL):
        raise Unauthorized(entity_id=entity_id)
    entity = er.async_get(hass).async_get(entity_id)
    if entity is None or (entity.platform, entity.domain) != (DOMAIN, SENSOR_DOMAIN):
        raise NoteEditError("This is not a Drive Notes note.")
    entries: list[DriveNotesConfigEntry] = hass.config_entries.async_loaded_entries(
        DOMAIN
    )
    if not entries:
        raise NoteEditError("Drive Notes isn't running.")
    return entries[0].runtime_data, entity.unique_id


@websocket_api.websocket_command(
    {
        probatio.Required("type"): f"{DOMAIN}/note/get",
        probatio.Required("entity_id"): cv.entity_id,
    }
)
@websocket_api.async_response
async def get_note(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Return a note's newest text."""
    try:
        coordinator, key = _find(hass, connection, msg["entity_id"])
        note = await coordinator.get_note(key)
    except NoteEditError as err:
        connection.send_error(msg["id"], ERR_NOT_POSSIBLE, str(err))
        return
    connection.send_result(
        msg["id"], {"content": note.content, "checksum": note.checksum}
    )


@websocket_api.websocket_command(
    {
        probatio.Required("type"): f"{DOMAIN}/note/save",
        probatio.Required("entity_id"): cv.entity_id,
        probatio.Required("content"): str,
        probatio.Required("base_checksum"): str,
    }
)
@websocket_api.async_response
async def save_note(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Save a note. A conflict is a normal result, with the text that is in Drive."""
    try:
        coordinator, key = _find(hass, connection, msg["entity_id"])
        result = await coordinator.save_note(key, msg["content"], msg["base_checksum"])
    except NoteEditError as err:
        connection.send_error(msg["id"], ERR_NOT_POSSIBLE, str(err))
        return
    if result.saved:
        response = {"result": "saved", "checksum": result.latest.checksum}
    else:
        response = {
            "result": "conflict",
            "content": result.latest.content,
            "checksum": result.latest.checksum,
        }
    connection.send_result(msg["id"], response)
