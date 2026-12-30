"""Diagnostics download.

Built only from fields known to be harmless. The key, account email, folder and
file IDs, filenames and note text are left out.
"""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant

from .coordinator import DriveNotesConfigEntry


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: DriveNotesConfigEntry
) -> dict[str, Any]:
    """Describe the connection and the state of each note."""
    coordinator = entry.runtime_data
    interval = coordinator.update_interval
    return {
        "options": dict(entry.options),
        "connected": coordinator.data.unreachable is None,
        "unreachable_reason": coordinator.data.unreachable,
        "last_good_check": coordinator.last_good,
        "current_poll_seconds": interval.total_seconds() if interval else None,
        "notes": [
            {
                "status": view.status,
                "status_message": view.status_message,
                "modified": view.modified,
                "stale_since": view.stale_since,
                "can_edit": view.can_edit,
                "content_length": len(view.content),
            }
            for view in coordinator.data.notes.values()
        ],
    }
