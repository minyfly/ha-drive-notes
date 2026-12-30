"""A fake Google Drive for development. It holds made-up notes and never contacts Google.

The automated tests call `FakeGoogle.handle` directly. `tools/dev_ha.py` serves it
over HTTP, with a control page for editing notes and causing problems.
"""

from __future__ import annotations

import asyncio
import hashlib
import html
import json
import re
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import jwt
from aiohttp import web
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

TOKEN_PATH = "/token"
TOKEN_URL = f"https://oauth2.googleapis.com{TOKEN_PATH}"
FILES_PATH = "/drive/v3/files"
UPLOAD_PATH = "/upload/drive/v3/files"

FOLDER_ID = "folder_made_up_1"
OTHER_FOLDER_ID = "folder_made_up_2"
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

# What Drive returns about a file when the request doesn't name any fields.
DEFAULT_FIELDS = "id,name,mimeType"


class ConnectionLost(Exception):
    """The caller gets no answer."""


@dataclass
class Reply:
    """An HTTP answer."""

    status: int = 200
    body: bytes = b""


@dataclass
class FakeFile:
    """A file in the fake Drive."""

    name: str
    data: bytes
    modified: str = "2026-01-01T08:00:00.000Z"
    can_edit: bool = True
    google_doc: bool = False
    trashed: bool = False
    in_folder: bool = True


def _json(status: int = 200, **body: Any) -> Reply:
    return Reply(status, json.dumps(body).encode())


def _error(status: int, reason: str) -> Reply:
    return _json(status, error={"message": "m", "errors": [{"reason": reason}]})


def _pick(meta: dict[str, Any], fields: str) -> dict[str, Any]:
    """Keep only the requested fields, as Drive does."""
    wanted = {name.split("/")[0] for name in fields.split(",")}
    return {name: value for name, value in meta.items() if name in wanted}


@dataclass
class FakeGoogle:
    """The notes, and the problems to cause."""

    files: dict[str, FakeFile] = field(default_factory=dict)
    folder: dict[str, Any] = field(
        default_factory=lambda: {
            "name": "HA Notes",
            "mimeType": "application/vnd.google-apps.folder",
            "trashed": False,
            "capabilities": {"canEdit": True},
        }
    )
    shared: bool = True
    # Applied to every request: "network", or a (status, reason) pair.
    failure: str | tuple[int, str] | None = None
    token_failure: tuple[int, dict[str, Any]] | None = None
    broken_downloads: dict[str, tuple[int, str]] = field(default_factory=dict)
    reject_tokens: int = 0
    # The next uploads are saved, but their answer never arrives.
    lose_upload_replies: int = 0
    # How long the file list keeps showing the state before a change, in seconds.
    lag: float = 0
    page_size: int = 2
    downloads: list[str] = field(default_factory=list)
    uploads: list[str] = field(default_factory=list)
    requests: list[str] = field(default_factory=list)
    tokens: int = 0
    _old_list: tuple[float, list[dict[str, Any]]] | None = None

    # Changes made outside Home Assistant

    def add(
        self, file_id: str, name: str, text: str | bytes = "text", **kwargs: Any
    ) -> None:
        """Add a file."""
        self._before_change()
        data = text if isinstance(text, bytes) else text.encode()
        self.files[file_id] = FakeFile(name, data, **kwargs)

    def edit(self, file_id: str, text: str | bytes) -> None:
        """Change a file's content and keep its ID."""
        self._before_change()
        file = self.files[file_id]
        file.data = text if isinstance(text, bytes) else text.encode()
        file.modified = _now()

    def replace(self, file_id: str, text: str | bytes) -> str:
        """Save like some editors do: trash the file and create one with its name."""
        new_id = f"{file_id}_new"
        self._before_change()
        old = self.files[file_id]
        old.trashed = True
        data = text if isinstance(text, bytes) else text.encode()
        self.files[new_id] = FakeFile(old.name, data, _now(), old.can_edit)
        return new_id

    def set_state(self, file_id: str, **state: bool) -> None:
        """Change `trashed`, `in_folder` or `can_edit`."""
        self._before_change()
        for name, value in state.items():
            setattr(self.files[file_id], name, value)

    # Requests

    def handle(
        self,
        method: str,
        path: str,
        query: Mapping[str, str],
        body: Any = None,
        token: str | None = None,
    ) -> Reply:
        """Answer a request. `body` is a mapping for forms, otherwise bytes."""
        if self.failure == "network":
            raise ConnectionLost
        if path == TOKEN_PATH:
            return self._sign_in(body)
        if isinstance(self.failure, tuple):
            return _error(*self.failure)
        if self.reject_tokens:
            self.reject_tokens -= 1
            return _error(401, "authError")
        if token not in {f"made-up-{number + 1}" for number in range(self.tokens)}:
            return _error(401, "authError")

        if path == FILES_PATH and method == "GET":
            return self._list(query)
        parent, _, file_id = path.rpartition("/")
        if parent == FILES_PATH and method == "GET":
            return self._get(file_id, query)
        if parent == UPLOAD_PATH and method == "PATCH":
            return self._upload(file_id, query, body)
        return _error(404, "notFound")

    def _sign_in(self, form: Mapping[str, str]) -> Reply:
        if self.token_failure:
            return _json(self.token_failure[0], **self.token_failure[1])
        try:
            claims = jwt.decode(
                form["assertion"],
                PRIVATE_KEY.public_key(),
                algorithms=["RS256"],
                # The development server has its own address, so any is accepted.
                options={"verify_aud": False},
            )
        except jwt.PyJWTError:
            return _json(400, error="invalid_grant", error_description="Bad key.")
        assert claims["iss"] == EMAIL
        assert claims["aud"].endswith(TOKEN_PATH)
        assert claims["exp"] - claims["iat"] == 3600
        self.tokens += 1
        return _json(access_token=f"made-up-{self.tokens}", expires_in=3600)

    def _list(self, query: Mapping[str, str]) -> Reply:
        self.requests.append("list")
        assert query["q"] == f"'{FOLDER_ID}' in parents and trashed = false"
        if not self.shared:
            return _error(404, "notFound")
        listed = self._current_list()
        if self._old_list and time.monotonic() - self._old_list[0] < self.lag:
            listed = self._old_list[1]
        match = re.search(r"files\((.*)\)", query["fields"])
        assert match
        start = int(query.get("pageToken", 0))
        end = start + self.page_size
        body: dict[str, Any] = {
            "files": [_pick(meta, match[1]) for meta in listed[start:end]]
        }
        if end < len(listed):
            body["nextPageToken"] = str(end)
        return _json(**body)

    def _get(self, file_id: str, query: Mapping[str, str]) -> Reply:
        if file_id == FOLDER_ID:
            self.requests.append("folder")
            return _json(**self.folder) if self.shared else _error(404, "notFound")
        if query.get("alt") == "media":
            if file_id in self.broken_downloads:
                return _error(*self.broken_downloads[file_id])
            if file_id not in self.files or not self.shared:
                return _error(404, "notFound")
            self.downloads.append(file_id)
            return Reply(body=self.files[file_id].data)
        self.requests.append("metadata")
        if file_id not in self.files or not self.shared:
            return _error(404, "notFound")
        return _json(**_pick(self._meta(file_id), query.get("fields", DEFAULT_FIELDS)))

    def _upload(self, file_id: str, query: Mapping[str, str], body: Any) -> Reply:
        assert query["uploadType"] == "media"
        if file_id not in self.files or not self.shared:
            return _error(404, "notFound")
        if not self.files[file_id].can_edit:
            return _error(403, "insufficientFilePermissions")
        # Like Drive, this also accepts a file that is in the trash.
        self.edit(file_id, bytes(body))
        self.uploads.append(file_id)
        if self.lose_upload_replies:
            self.lose_upload_replies -= 1
            raise ConnectionLost
        return _json(**_pick(self._meta(file_id), query.get("fields", DEFAULT_FIELDS)))

    # State

    def _before_change(self) -> None:
        """Remember the list for as long as it lags behind."""
        now = time.monotonic()
        if not self._old_list or now - self._old_list[0] >= self.lag:
            self._old_list = (now, self._current_list()) if self.lag else None

    def _current_list(self) -> list[dict[str, Any]]:
        if self.folder["trashed"]:
            return []
        return [
            self._meta(file_id)
            for file_id, file in self.files.items()
            if file.in_folder and not file.trashed
        ]

    def _meta(self, file_id: str) -> dict[str, Any]:
        file = self.files[file_id]
        meta = {
            "id": file_id,
            "name": file.name,
            "mimeType": "text/markdown",
            "modifiedTime": file.modified,
            "trashed": file.trashed,
            "parents": [FOLDER_ID if file.in_folder else OTHER_FOLDER_ID],
            "capabilities": {"canEdit": file.can_edit},
        }
        if file.google_doc:
            meta["mimeType"] = "application/vnd.google-apps.document"
        else:
            meta["md5Checksum"] = hashlib.md5(file.data).hexdigest()
            meta["size"] = str(len(file.data))
        return meta


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


# The development server

PROBLEMS: dict[str, dict[str, Any]] = {
    "none": {},
    "offline": {"failure": "network"},
    "server error": {"failure": (503, "backendError")},
    "rate limit": {"failure": (429, "rateLimitExceeded")},
    "key rejected": {
        "failure": (401, "authError"),
        "token_failure": (400, {"error": "invalid_grant"}),
    },
    "folder not shared": {"shared": False},
}
FILE_STATES: dict[str, dict[str, bool]] = {
    "trash": {"trashed": True},
    "restore": {"trashed": False},
    "move out": {"in_folder": False},
    "move back": {"in_folder": True},
    "make view-only": {"can_edit": False},
    "make editable": {"can_edit": True},
}


class DevServer:
    """Serves the fake Drive and its control page."""

    def __init__(self, google: FakeGoogle) -> None:
        self.google = google
        self.problem = "none"
        self.delay = 0.0
        self.app = web.Application()
        self.app.router.add_get("/", self._page)
        self.app.router.add_post("/control", self._control)
        self.app.router.add_route("*", "/{path:.+}", self._drive)

    async def _drive(self, request: web.Request) -> web.StreamResponse:
        body = (
            await request.post() if request.path == TOKEN_PATH else await request.read()
        )
        await asyncio.sleep(self.delay)
        token = request.headers.get("Authorization", "").removeprefix("Bearer ")
        try:
            reply = self.google.handle(
                request.method, request.path, request.query, body, token
            )
        except ConnectionLost:
            if request.transport:
                request.transport.close()
            return web.Response()
        return web.Response(status=reply.status, body=reply.body)

    async def _control(self, request: web.Request) -> web.StreamResponse:
        """Apply one form of the control page. Scripts can post the same fields."""
        form = await request.post()
        action = str(form.get("action", ""))
        file_id = str(form.get("file", ""))
        # Browsers send line breaks in forms as CRLF.
        text = str(form.get("text", ""))
        if "crlf" not in form:
            text = text.replace("\r\n", "\n")
        try:
            if action == "settings":
                self._set_problem(str(form["problem"]))
                self.google.lag = float(str(form["lag"]))
                self.delay = float(str(form["delay"]))
                self.google.lose_upload_replies = int(str(form["lose"]))
            elif action == "add":
                new_id = f"file_made_up_{len(self.google.files) + 1}"
                self.google.add(new_id, str(form["name"]), text, modified=_now())
            elif action == "save":
                self.google.edit(file_id, text)
            elif action == "replace":
                self.google.replace(file_id, text)
            else:
                self.google.set_state(file_id, **FILE_STATES[action])
        except (KeyError, ValueError) as err:
            raise web.HTTPBadRequest(text=f"Unknown or missing value: {err}") from err
        raise web.HTTPSeeOther("/")

    def _set_problem(self, name: str) -> None:
        settings = PROBLEMS[name]
        self.problem = name
        self.google.failure = settings.get("failure")
        self.google.token_failure = settings.get("token_failure")
        self.google.shared = settings.get("shared", True)

    async def _page(self, request: web.Request) -> web.Response:
        google = self.google
        options = "".join(
            f"<option{' selected' if name == self.problem else ''}>{name}</option>"
            for name in PROBLEMS
        )
        parts = [
            "<!doctype html><meta charset=utf-8><title>Fake Drive</title>",
            "<style>body{font:15px sans-serif;max-width:50em;margin:2em auto}",
            "textarea{width:100%;height:9em}form{margin:0 0 2em}</style>",
            "<h1>Fake Drive</h1><form method=post action=/control>",
            f"<p>Problem: <select name=problem>{options}</select>",
            f"<p>File list lags by <input name=lag size=4 value={google.lag:g}> s",
            f"<p>Every answer takes <input name=delay size=4 value={self.delay:g}> s",
            "<p>Save the next uploads but lose the answer: "
            + f"<input name=lose size=4 value={google.lose_upload_replies}>",
            "<p><button name=action value=settings>Apply</button></form>",
        ]
        for file_id, file in google.files.items():
            states = [
                name
                for name, active in (
                    ("in the trash", file.trashed),
                    ("moved out", not file.in_folder),
                    ("view-only", not file.can_edit),
                )
                if active
            ]
            buttons = "".join(
                f"<button name=action value='{name}'>{name}</button> "
                for name in ("save", "replace", *FILE_STATES)
            )
            crlf = " checked" if b"\r\n" in file.data else ""
            parts.append(
                f"<h3>{html.escape(file.name)}</h3>"
                f"<p>{html.escape(file_id)} {', '.join(states)}"
                "<form method=post action=/control>"
                f"<input type=hidden name=file value='{html.escape(file_id)}'>"
                # The parser drops one line break right after the opening tag.
                f"<textarea name=text>\n{html.escape(file.data.decode(errors='replace'))}"
                f"</textarea><label><input type=checkbox name=crlf{crlf}> "
                f"Windows line endings</label><br>{buttons}</form>"
            )
        parts.append(
            "<h3>New file</h3><form method=post action=/control>"
            "<input name=name value='New Note.md'><textarea name=text></textarea>"
            "<button name=action value=add>add</button></form>"
        )
        return web.Response(text="".join(parts), content_type="text/html")
