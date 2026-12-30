"""Actions."""

from __future__ import annotations

from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from .const import DOMAIN
from .coordinator import DriveNotesConfigEntry

SERVICE_REFRESH = "refresh"


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register the actions."""

    async def refresh(call: ServiceCall) -> None:
        """Check Drive now."""
        entries: list[DriveNotesConfigEntry] = hass.config_entries.async_loaded_entries(
            DOMAIN
        )
        if not entries:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="not_loaded"
            )
        coordinator = entries[0].runtime_data
        await coordinator.async_refresh()
        if (reason := coordinator.data.unreachable) is not None:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="refresh_failed",
                translation_placeholders={"reason": reason},
            )

    hass.services.async_register(DOMAIN, SERVICE_REFRESH, refresh)
