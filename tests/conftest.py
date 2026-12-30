"""A fake Google Drive that answers the integration's HTTP requests. No real data."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field

import aiohttp
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)

from custom_components.drive_notes import api
from custom_components.drive_notes.const import CONF_FOLDER_ID, CONF_KEY, DOMAIN

FOLDER_ID = "folder_made_up_1"
EMAIL = "robot@example.invalid"
PRIVATE_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
KEY = {
    "client_email": EMAIL,
    "private_key": PRIVATE_KEY.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode(),
    "private_key_id": "made_up_key_id",
}
KEY_FILE = json.dumps({"type": "service_account", "project_id": "made-up", **KEY})


@dataclass
class FakeFile:
    name: str
    data: bytes
    modified: str = "2026-01-01T08:00:00.000Z"
    can_edit: bool = True
    google_doc: bool = False


@dataclass
class FakeGoogle:
    files: dict[str, FakeFile] = field(default_factory=dict)
    folder: dict = field(
        default_factory=lambda: {
            "name": "HA Notes",
            "mimeType": api.FOLDER_MIME,
            "trashed": False,
            "capabilities": {"canEdit": True},
        }
    )
    shared: bool = True
    # Applied to every request: "network", or a (status, reason) pair.
    failure: str | tuple[int, str] | None = None
    token_failure: tuple[int, dict] | None = None
    broken_downloads: dict[str, tuple[int, str]] = field(default_factory=dict)
    reject_tokens: int = 0
    downloads: list[str] = field(default_factory=list)
    requests: list[str] = field(default_factory=list)
    tokens: int = 0

    def add(
        self, file_id: str, name: str, text: str | bytes = "text", **kwargs
    ) -> None:
        data = text if isinstance(text, bytes) else text.encode()
        self.files[file_id] = FakeFile(name, data, **kwargs)

    async def respond(self, method, url, data) -> AiohttpClientMockResponse:
        def reply(status=200, content=b"", **body):
            if body:
                content = json.dumps(body).encode()
            return AiohttpClientMockResponse(method, url, status, response=content)

        def error(status, reason):
            return reply(status, error={"message": "m", "errors": [{"reason": reason}]})

        if self.failure == "network":
            raise aiohttp.ClientConnectionError("made-up outage")
        if str(url) == api.TOKEN_URL:
            if self.token_failure:
                return reply(self.token_failure[0], **self.token_failure[1])
            claims = jwt.decode(
                data["assertion"],
                PRIVATE_KEY.public_key(),
                algorithms=["RS256"],
                audience=api.TOKEN_URL,
            )
            assert claims["iss"] == EMAIL
            assert claims["exp"] - claims["iat"] == 3600
            self.tokens += 1
            return reply(access_token=f"made-up-{self.tokens}", expires_in=3600)
        if self.failure:
            return error(*self.failure)
        if self.reject_tokens:
            self.reject_tokens -= 1
            return error(401, "authError")

        if url.path == "/drive/v3/files":
            self.requests.append("list")
            assert url.query["q"] == f"'{FOLDER_ID}' in parents and trashed = false"
            if not self.shared:
                return error(404, "notFound")
            visible = [] if self.folder["trashed"] else list(self.files.items())
            start = int(url.query.get("pageToken", 0))
            body = {"files": [self._meta(*item) for item in visible[start : start + 2]]}
            if start + 2 < len(visible):
                body["nextPageToken"] = str(start + 2)
            return reply(**body)

        file_id = url.path.rsplit("/", 1)[1]
        if file_id == FOLDER_ID:
            self.requests.append("folder")
            return reply(**self.folder) if self.shared else error(404, "notFound")
        if file_id in self.broken_downloads:
            return error(*self.broken_downloads[file_id])
        if file_id not in self.files:
            return error(404, "notFound")
        assert url.query["alt"] == "media"
        self.downloads.append(file_id)
        return reply(content=self.files[file_id].data)

    @staticmethod
    def _meta(file_id: str, file: FakeFile) -> dict:
        meta = {
            "id": file_id,
            "name": file.name,
            "modifiedTime": file.modified,
            "capabilities": {"canEdit": file.can_edit},
        }
        if not file.google_doc:
            meta["md5Checksum"] = hashlib.md5(file.data).hexdigest()
            meta["size"] = str(len(file.data))
        return meta


@pytest.fixture
def google(aioclient_mock: AiohttpClientMocker) -> FakeGoogle:
    fake = FakeGoogle()
    anything = re.compile(r"^https://(oauth2|www)\.googleapis\.com/")
    aioclient_mock.get(anything, side_effect=fake.respond)
    aioclient_mock.post(anything, side_effect=fake.respond)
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
