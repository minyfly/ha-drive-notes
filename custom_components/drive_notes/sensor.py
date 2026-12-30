"""One sensor per note."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    DOMAIN as SENSOR_DOMAIN,
    SensorDeviceClass,
    SensorEntity,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import slugify

from .const import DOMAIN
from .coordinator import DriveNotesConfigEntry, DriveNotesCoordinator
from .notes import NoteView

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: DriveNotesConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add a sensor for each note, now and whenever notes come or go."""
    coordinator = entry.runtime_data
    registry = er.async_get(hass)
    added: set[str] = set()

    @callback
    def sync_entities() -> None:
        current = set(coordinator.data.notes)
        # Remove first, so a new note can take over a freed entity ID. The registry
        # also lists notes that were dropped while this integration wasn't running.
        for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
            if entity.domain == SENSOR_DOMAIN and entity.unique_id not in current:
                registry.async_remove(entity.entity_id)
        new = [key for key in coordinator.data.notes if key not in added]
        added.clear()
        added.update(current)
        async_add_entities(NoteSensor(coordinator, key) for key in new)

    sync_entities()
    entry.async_on_unload(coordinator.async_add_listener(sync_entities))


class NoteSensor(CoordinatorEntity[DriveNotesCoordinator], SensorEntity):
    """A note. The state is when it was last changed; the text is an attribute."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_translation_key = "note"
    # Keeps note text out of the history database.
    _unrecorded_attributes = frozenset({"content"})

    def __init__(self, coordinator: DriveNotesCoordinator, key: str) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = key
        self._view: NoteView = coordinator.data.notes[key]
        # Only a suggestion for new entities. Later renames don't change the ID.
        self.entity_id = f"{SENSOR_DOMAIN}.{DOMAIN}_{slugify(self._view.name)}"

    @callback
    def _handle_coordinator_update(self) -> None:
        view = self.coordinator.data.notes.get(self._attr_unique_id)
        if view is not None and view != self._view:
            self._view = view
            self.async_write_ha_state()

    @property
    def available(self) -> bool:
        """Always show the last text, whatever happens to the connection."""
        return True

    @property
    def name(self) -> str:
        return self._view.name

    @property
    def native_value(self) -> datetime | None:
        return self._view.modified

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        view = self._view
        attributes = {
            "content": view.content,
            "status": view.status,
            "status_message": view.status_message,
            "filename": view.filename,
            "can_edit": view.can_edit,
        }
        if view.stale_since is not None:
            attributes["stale_since"] = view.stale_since
        return attributes
