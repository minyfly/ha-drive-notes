"""The card file reaches the dashboard without any setup by the user."""

import re

from homeassistant.components.frontend import DATA_EXTRA_MODULE_URL
from homeassistant.setup import async_setup_component

from custom_components.drive_notes.card import CARD_PATH, CARD_URL
from custom_components.drive_notes.const import DOMAIN


async def test_card_is_loaded_and_served(
    hass, enable_custom_integrations, hass_client_no_auth
):
    assert await async_setup_component(hass, DOMAIN, {})
    [url] = [
        url for url in hass.data[DATA_EXTRA_MODULE_URL].urls if url.startswith(CARD_URL)
    ]
    assert re.fullmatch(re.escape(CARD_URL) + r"\?v=[0-9a-f]{12}", url)

    response = await (await hass_client_no_auth()).get(url)
    assert response.status == 200
    assert "javascript" in response.headers["Content-Type"]
    assert await response.text() == CARD_PATH.read_text()


async def test_address_changes_with_the_file(
    hass, enable_custom_integrations, tmp_path, monkeypatch
):
    changed = tmp_path / CARD_PATH.name
    changed.write_bytes(CARD_PATH.read_bytes() + b"\n")
    monkeypatch.setattr("custom_components.drive_notes.card.CARD_PATH", changed)
    assert await async_setup_component(hass, DOMAIN, {})
    from custom_components.drive_notes import card

    new = card._fingerprint()
    monkeypatch.undo()
    assert new != card._fingerprint()
    assert f"{CARD_URL}?v={new}" in hass.data[DATA_EXTRA_MODULE_URL].urls
