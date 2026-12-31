"""Google Drive client. Knows nothing about Home Assistant.

Error messages never contain the key, tokens, IDs or note text, so they are
safe to log and to show on a dashboard.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from dataclasses import dataclass
from typing import Any

import aiohttp
import jwt

TOKEN_URL = "https://oauth2.googleapis.com/token"
FILES_URL = "https://www.googleapis.com/drive/v3/files"
UPLOAD_URL = "https://www.googleapis.com/upload/drive/v3/files"
SCOPE = "https://www.googleapis.com/auth/drive"
FOLDER_MIME = "application/vnd.google-apps.folder"
FILE_FIELDS = (
    "id,name,mimeType,md5Checksum,headRevisionId,modifiedTime,size,capabilities/canEdit"
)
REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=20)
RATE_LIMIT_REASONS = {
    "dailyLimitExceeded",
    "quotaExceeded",
    "rateLimitExceeded",
    "userRateLimitExceeded",
    "RATE_LIMIT_EXCEEDED",
}
API_DISABLED_REASONS = {"accessNotConfigured", "SERVICE_DISABLED"}


class DriveError(Exception):
    """Google refused a request. The message is written for the user."""


class DriveAuthError(DriveError):
    """The key is not accepted; a new one is needed."""


class DriveUnavailableError(DriveError):
    """A temporary problem: network, timeout or a Google server error."""


class DriveRateLimitError(DriveUnavailableError):
    """Google asked for fewer requests."""


class DriveApiDisabledError(DriveError):
    """The Drive API is not enabled in the key's Google Cloud project."""


class DriveNotFoundError(DriveError):
    """The item does not exist or is not shared with the service account."""


class DriveNotAFolderError(DriveError):
    """The configured ID belongs to something other than a folder."""


class DriveFolderTrashedError(DriveError):
    """The folder is in the trash, so its files are hidden."""


class InvalidKeyError(ValueError):
    """The text is not a service account JSON key."""


class InvalidFolderError(ValueError):
    """The text is not a Drive folder ID or link."""


@dataclass(frozen=True, slots=True)
class DriveFile:
    """The metadata of one file with downloadable content."""

    id: str
    name: str
    md5: str
    size: int
    modified: str
    can_edit: bool


@dataclass(frozen=True, slots=True)
class DriveFolder:
    """The metadata of the shared folder."""

    name: str
    can_edit: bool


def parse_key(text: str | bytes) -> dict[str, str]:
    """Check a service account key file and keep only the parts that are needed."""
    try:
        data = json.loads(text)
    except ValueError as err:
        raise InvalidKeyError from err
    if not isinstance(data, dict) or data.get("type") != "service_account":
        raise InvalidKeyError
    key = {
        name: data.get(name)
        for name in ("client_email", "private_key", "private_key_id")
    }
    if not all(isinstance(value, str) and value for value in key.values()):
        raise InvalidKeyError
    return key


def parse_folder(text: str) -> str:
    """Return the ID from a folder link or a bare ID."""
    match = re.search(r"/folders/([\w-]+)|[?&]id=([\w-]+)", text)
    found = (match.group(1) or match.group(2)) if match else text.strip()
    if not re.fullmatch(r"[\w-]{10,}", found):
        raise InvalidFolderError
    return found


def _sign(key: dict[str, str], now: int) -> str:
    """Create the signed request for an access token. Slow; run in an executor."""
    claims = {
        "iss": key["client_email"],
        "scope": SCOPE,
        "aud": TOKEN_URL,
        "iat": now,
        "exp": now + 3600,
    }
    try:
        return jwt.encode(
            claims,
            key["private_key"],
            algorithm="RS256",
            headers={"kid": key["private_key_id"]},
        )
    except ValueError, TypeError, jwt.PyJWTError:
        raise DriveAuthError("The private key in the key file is damaged.") from None


def _error(status: int, body: bytes) -> DriveError:
    """Sort an error response from the token endpoint or the Drive API."""
    reasons: set[str] = set()
    description = ""
    try:
        error = json.loads(body)["error"]
        if isinstance(error, str):
            reasons.add(error)
            description = str(json.loads(body).get("error_description", ""))
        else:
            for item in [*error.get("errors", []), *error.get("details", [])]:
                reasons.add(item.get("reason", ""))
    except ValueError, KeyError, TypeError, AttributeError:
        pass

    if status == 429 or (status == 403 and reasons & RATE_LIMIT_REASONS):
        return DriveRateLimitError("Google Drive is limiting requests.")
    if status >= 500 or status == 408:
        return DriveUnavailableError("Google Drive has a temporary problem.")
    if "invalid_grant" in reasons and "timeframe" in description:
        return DriveUnavailableError("Home Assistant's clock is wrong.")
    if status == 401 or reasons & {"invalid_grant", "invalid_client"}:
        return DriveAuthError("Google rejected the service account key.")
    if status == 403 and reasons & API_DISABLED_REASONS:
        return DriveApiDisabledError("The Google Drive API is not enabled.")
    if status == 404:
        return DriveNotFoundError("Not found, or not shared with the service account.")
    return DriveError(f"Google Drive refused the request (HTTP {status}).")


class DriveClient:
    """Read and change the files of one shared folder as a service account."""

    def __init__(self, session: aiohttp.ClientSession, key: dict[str, str]) -> None:
        self._session = session
        self._key = key
        self._token = ""
        self._token_expires = 0.0

    async def _send(self, method: str, url: str, **kwargs: Any) -> bytes:
        try:
            async with self._session.request(
                method, url, timeout=REQUEST_TIMEOUT, **kwargs
            ) as response:
                body = await response.read()
                status = response.status
        except (aiohttp.ClientError, TimeoutError) as err:
            raise DriveUnavailableError("Can't connect to Google Drive.") from err
        if status >= 400:
            raise _error(status, body)
        return body

    @staticmethod
    def _parse(body: bytes) -> dict[str, Any]:
        try:
            data = json.loads(body)
        except ValueError:
            data = None
        if not isinstance(data, dict):
            raise DriveUnavailableError("Google Drive sent an unreadable response.")
        return data

    async def authenticate(self) -> None:
        """Get a new access token."""
        now = int(time.time())
        assertion = await asyncio.get_running_loop().run_in_executor(
            None, _sign, self._key, now
        )
        data = self._parse(
            await self._send(
                "POST",
                TOKEN_URL,
                data={
                    "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                    "assertion": assertion,
                },
            )
        )
        try:
            self._token = data["access_token"]
            self._token_expires = now + int(data["expires_in"])
        except (KeyError, TypeError, ValueError) as err:
            raise DriveUnavailableError(
                "Google Drive sent an unreadable response."
            ) from err

    @staticmethod
    def _parse_file(item: dict[str, Any]) -> DriveFile:
        return DriveFile(
            id=item["id"],
            name=item["name"],
            md5=item["md5Checksum"],
            size=int(item.get("size", 0)),
            modified=item["modifiedTime"],
            can_edit=item.get("capabilities", {}).get("canEdit", False),
        )

    async def _call(
        self, method: str, url: str, params: dict[str, str], data: bytes | None = None
    ) -> bytes:
        fresh = False
        if time.time() > self._token_expires - 60:
            await self.authenticate()
            fresh = True
        while True:
            headers = {"Authorization": f"Bearer {self._token}"}
            kwargs: dict[str, Any] = {"params": params, "headers": headers}
            if data is not None:
                headers["Content-Type"] = "text/markdown; charset=utf-8"
                kwargs["data"] = data
            try:
                return await self._send(method, url, **kwargs)
            except DriveAuthError:
                # Google can end a token early. Only a refused new one means a bad key.
                if fresh:
                    raise
                await self.authenticate()
                fresh = True

    async def get_folder(self, folder_id: str) -> DriveFolder:
        """Check that the folder exists, is shared and is not in the trash."""
        data = self._parse(
            await self._call(
                "GET",
                f"{FILES_URL}/{folder_id}",
                {"fields": "name,mimeType,trashed,capabilities/canEdit"},
            )
        )
        if data.get("mimeType") != FOLDER_MIME:
            raise DriveNotAFolderError("The configured Drive ID is not a folder.")
        if data.get("trashed"):
            raise DriveFolderTrashedError("The Drive folder is in the trash.")
        return DriveFolder(
            name=data.get("name", ""),
            can_edit=data.get("capabilities", {}).get("canEdit", False),
        )

    async def list_files(self, folder_id: str) -> list[DriveFile]:
        """List the folder's files. Skips folders, shortcuts and Google Docs."""
        files: list[DriveFile] = []
        params = {
            "q": f"'{folder_id}' in parents and trashed = false",
            "pageSize": "1000",
            "fields": f"nextPageToken,files({FILE_FIELDS})",
        }
        while True:
            page = self._parse(await self._call("GET", FILES_URL, params))
            files.extend(
                self._parse_file(item)
                for item in page.get("files", [])
                if "md5Checksum" in item
            )
            if not (token := page.get("nextPageToken")):
                return files
            params = {**params, "pageToken": token}

    async def download(self, file_id: str) -> bytes:
        """Return a file's content."""
        return await self._call("GET", f"{FILES_URL}/{file_id}", {"alt": "media"})

    async def find_file(self, file_id: str, folder_id: str) -> DriveFile | None:
        """Look up a file. None if it is gone, in the trash or outside the folder.

        Drive accepts uploads to files in the trash, so check this before saving.
        """
        try:
            item = self._parse(
                await self._call(
                    "GET",
                    f"{FILES_URL}/{file_id}",
                    {"fields": f"{FILE_FIELDS},trashed,parents"},
                )
            )
        except DriveNotFoundError:
            return None
        if (
            item.get("trashed")
            or folder_id not in item.get("parents", [])
            or "md5Checksum" not in item
        ):
            return None
        return self._parse_file(item)

    async def upload(self, file_id: str, data: bytes) -> DriveFile:
        """Replace a file's content and keep its ID."""
        body = await self._call(
            "PATCH",
            f"{UPLOAD_URL}/{file_id}",
            {"uploadType": "media", "fields": FILE_FIELDS},
            data,
        )
        try:
            return self._parse_file(self._parse(body))
        except KeyError as err:
            raise DriveUnavailableError(
                "Google Drive sent an unreadable response."
            ) from err
