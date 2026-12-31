"""A fake Google Drive that answers the integration's HTTP requests. No real data."""

from __future__ import annotations

import re
from pathlib import Path
from unittest.mock import patch

import aiohttp
import pytest
from fake_drive import FOLDER_ID, KEY, ConnectionLost, FakeGoogle
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)

from custom_components.drive_notes.const import CONF_FOLDER_ID, CONF_KEY, DOMAIN


@pytest.fixture(autouse=True)
def frontend(tmp_path: Path):
    """HA's own pages are a large package the tests don't need."""
    with patch(
        "homeassistant.components.frontend._frontend_root", return_value=tmp_path
    ):
        yield


@pytest.fixture
def google(aioclient_mock: AiohttpClientMocker) -> FakeGoogle:
    fake = FakeGoogle()

    async def respond(method, url, data) -> AiohttpClientMockResponse:
        headers = aioclient_mock.mock_calls[-1][3] or {}
        token = headers.get("Authorization", "").removeprefix("Bearer ")
        try:
            reply = fake.handle(method.upper(), url.path, url.query, data, token)
        except ConnectionLost:
            raise aiohttp.ClientConnectionError("made-up outage") from None
        return AiohttpClientMockResponse(method, url, reply.status, response=reply.body)

    anything = re.compile(r"^https://(oauth2|www)\.googleapis\.com/")
    for method in ("get", "post", "patch"):
        aioclient_mock.request(method, anything, side_effect=respond)
    return fake


@pytest.fixture
def entry(
    hass: HomeAssistant,
    hass_storage: dict,
    enable_custom_integrations: None,
    google: FakeGoogle,
) -> MockConfigEntry:
    """A configured integration that has not been started. Its cache stays in memory."""
    config_entry = MockConfigEntry(
        domain=DOMAIN,
        title="Drive Notes",
        data={CONF_KEY: KEY, CONF_FOLDER_ID: FOLDER_ID},
    )
    config_entry.add_to_hass(hass)
    return config_entry
