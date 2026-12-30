"""Saves the last good notes, so they survive a restart without Drive."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.storage import Store

from .const import DOMAIN

VERSION = 1
# A quiet folder is only written at shutdown, to spare the disk.
QUIET_SAVE_DELAY = 3600


class NoteStore:
    """The cache file of one config entry."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._store: Store[dict[str, Any]] = Store(
            hass, VERSION, f"{DOMAIN}.{entry_id}", private=True, atomic_writes=True
        )

    async def load(self) -> dict[str, Any] | None:
        """Return the saved data, or None."""
        return await self._store.async_load()

    async def save(self, data: dict[str, Any]) -> None:
        """Save now."""
        await self._store.async_save(data)

    @callback
    def save_at_shutdown(self, get_data: Callable[[], dict[str, Any]]) -> None:
        """Save when HA stops, or after a long quiet period."""
        self._store.async_delay_save(get_data, QUIET_SAVE_DELAY)

    async def remove(self) -> None:
        """Delete the cache file."""
        await self._store.async_remove()
