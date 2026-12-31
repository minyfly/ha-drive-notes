"""Serves the dashboard card and has every dashboard load it."""

from __future__ import annotations

import hashlib
from pathlib import Path

from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import StaticPathConfig
from homeassistant.core import HomeAssistant

from .const import DOMAIN

CARD_PATH = Path(__file__).parent / "frontend" / "drive-notes-card.js"
CARD_URL = f"/{DOMAIN}/{CARD_PATH.name}"


def _fingerprint() -> str:
    return hashlib.sha256(CARD_PATH.read_bytes()).hexdigest()[:12]


async def async_setup_card(hass: HomeAssistant) -> None:
    """Register the card."""
    # Browsers keep the file for a month, so its address changes with its content.
    fingerprint = await hass.async_add_executor_job(_fingerprint)
    await hass.http.async_register_static_paths(
        [StaticPathConfig(CARD_URL, str(CARD_PATH), cache_headers=True)]
    )
    add_extra_js_url(hass, f"{CARD_URL}?v={fingerprint}")
