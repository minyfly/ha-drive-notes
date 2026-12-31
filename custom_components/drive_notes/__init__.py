"""Drive Notes: shows markdown notes from a Google Drive folder."""

from __future__ import annotations

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

from .card import async_setup_card
from .const import DOMAIN
from .coordinator import DriveNotesConfigEntry, DriveNotesCoordinator
from .services import async_setup_services
from .store import NoteStore
from .websocket import async_setup_websocket

PLATFORMS = [Platform.BINARY_SENSOR, Platform.SENSOR]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the actions, the card and the commands it uses."""
    async_setup_services(hass)
    async_setup_websocket(hass)
    await async_setup_card(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: DriveNotesConfigEntry) -> bool:
    """Start polling and add the entities."""
    coordinator = DriveNotesCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: DriveNotesConfigEntry) -> bool:
    """Stop polling and save the notes."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        await entry.runtime_data.save()
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: DriveNotesConfigEntry) -> None:
    """Delete the cached notes with the integration."""
    await NoteStore(hass, entry.entry_id).remove()
