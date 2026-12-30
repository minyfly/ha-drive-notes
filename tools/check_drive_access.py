# /// script
# requires-python = ">=3.11"
# dependencies = ["pyjwt[crypto]>=2.8"]
# ///
"""Stage 0: prove a Google service account can read and update notes in Drive.

Standalone; not part of the integration. Run it with uv:

    uv run tools/check_drive_access.py list
    uv run tools/check_drive_access.py read
    uv run tools/check_drive_access.py update
    uv run tools/check_drive_access.py outside FILE_LINK_OR_ID
    uv run tools/check_drive_access.py watch

Environment variables:

    DRIVE_NOTES_KEY_FILE    path to the service account JSON key (outside the repo)
    DRIVE_NOTES_FOLDER_ID   ID or link of the shared folder

Output shows only the last 6 characters of file IDs, so it is safe to share.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path

import jwt

TOKEN_URL = "https://oauth2.googleapis.com/token"
FILES_URL = "https://www.googleapis.com/drive/v3/files"
UPLOAD_URL = "https://www.googleapis.com/upload/drive/v3/files"
SCOPE = "https://www.googleapis.com/auth/drive"
FOLDER_MIME = "application/vnd.google-apps.folder"
FILE_FIELDS = (
    "id,name,mimeType,md5Checksum,headRevisionId,modifiedTime,size,"
    "parents,capabilities/canEdit"
)
TEST_FILE = "Stage0 Test.md"
MARKER = re.compile(r"stage0-saved (\d{10})")
REPO_ROOT = Path(__file__).resolve().parent.parent


class CheckError(Exception):
    """A failure with a message meant for the person running the check."""


class ApiError(CheckError):
    """An HTTP error returned by Google."""

    def __init__(self, status: int, reason: str, message: str) -> None:
        super().__init__(f"HTTP {status} {reason}: {message}")
        self.status = status
        self.reason = reason


def http(method: str, url: str, headers: dict, body: bytes | None = None):
    """Send one request. Return (body, headers)."""
    request = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.read(), response.headers
    except urllib.error.HTTPError as err:
        raise parse_error(err.code, err.read()) from None
    except (urllib.error.URLError, TimeoutError) as err:
        raise CheckError(f"Network error: {getattr(err, 'reason', err)}") from None


def parse_error(status: int, body: bytes) -> ApiError:
    """Understand both the token endpoint's and the Drive API's error formats."""
    try:
        data = json.loads(body)
        error = data["error"]
        if isinstance(error, str):
            return ApiError(status, error, data.get("error_description", ""))
        reason = (error.get("errors") or [{}])[0].get("reason", "")
        return ApiError(status, reason, error.get("message", ""))
    except (ValueError, KeyError, TypeError, AttributeError):
        return ApiError(status, "", "unreadable error response")


def explain(err: ApiError) -> str:
    """Suggest what to fix."""
    if err.reason == "accessNotConfigured":
        return "Enable the Google Drive API in the key's Google Cloud project."
    if err.reason == "invalid_grant":
        return "Google rejected the key. It may be deleted, or this computer's clock is wrong."
    if err.status == 404:
        return "Not found, or not shared with the service account."
    if err.status == 403:
        return "Access refused. Check that the folder is shared as Editor."
    return ""


def load_key(path_text: str) -> dict:
    path = Path(path_text).expanduser().resolve()
    if path.is_relative_to(REPO_ROOT):
        raise CheckError("The key file is inside the repo folder. Move it out first.")
    try:
        key = json.loads(path.read_text(encoding="utf-8"))
    except OSError as err:
        raise CheckError(f"Can't read the key file: {err.strerror}") from None
    except ValueError:
        raise CheckError("The key file is not valid JSON.") from None
    if (
        not isinstance(key, dict)
        or key.get("type") != "service_account"
        or not key.get("client_email")
        or not key.get("private_key")
    ):
        raise CheckError("That file is not a service account JSON key.")
    return key


def extract_id(text: str) -> str:
    """Accept a bare ID or a Drive link."""
    match = re.search(r"/(?:folders|d)/([\w-]+)|[?&]id=([\w-]+)", text)
    found = (match.group(1) or match.group(2)) if match else text.strip()
    if not re.fullmatch(r"[\w-]{10,}", found):
        raise CheckError("That does not look like a Drive ID or link.")
    return found


def short(file_id: str) -> str:
    return f"...{file_id[-6:]}"


class Drive:
    def __init__(self, key: dict, folder_id: str) -> None:
        self.key = key
        self.folder_id = folder_id
        self._token = ""
        self._expires = 0.0
        self.clock_offset = 0.0  # Google's clock minus this computer's clock

    def token(self) -> str:
        if time.time() < self._expires - 60:
            return self._token
        now = int(time.time())
        claims = {
            "iss": self.key["client_email"],
            "scope": SCOPE,
            "aud": TOKEN_URL,
            "iat": now,
            "exp": now + 3600,
        }
        try:
            assertion = jwt.encode(claims, self.key["private_key"], algorithm="RS256")
        except (ValueError, TypeError, jwt.PyJWTError):
            raise CheckError("The private key in the key file is damaged.") from None
        body = urllib.parse.urlencode(
            {
                "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                "assertion": assertion,
            }
        ).encode()
        raw, headers = http(
            "POST",
            TOKEN_URL,
            {"Content-Type": "application/x-www-form-urlencoded"},
            body,
        )
        data = json.loads(raw)
        self._token = data["access_token"]
        self._expires = now + data["expires_in"]
        if headers.get("Date"):
            google_now = parsedate_to_datetime(headers["Date"]).timestamp()
            self.clock_offset = google_now - time.time()
        return self._token

    def call(self, method: str, url: str, params: dict, body: bytes | None = None) -> bytes:
        headers = {"Authorization": f"Bearer {self.token()}"}
        if body is not None:
            headers["Content-Type"] = "text/markdown; charset=utf-8"
        return http(method, f"{url}?{urllib.parse.urlencode(params)}", headers, body)[0]

    def metadata(self, file_id: str) -> dict:
        return json.loads(
            self.call("GET", f"{FILES_URL}/{file_id}", {"fields": FILE_FIELDS})
        )

    def list_files(self, query: str) -> list[dict]:
        files: list[dict] = []
        params = {
            "q": query,
            "pageSize": 1000,
            "fields": f"nextPageToken,files({FILE_FIELDS})",
        }
        while True:
            page = json.loads(self.call("GET", FILES_URL, params))
            files += page.get("files", [])
            if not page.get("nextPageToken"):
                return files
            params["pageToken"] = page["nextPageToken"]

    def folder_files(self) -> list[dict]:
        return self.list_files(f"'{self.folder_id}' in parents and trashed = false")

    def read(self, file_id: str) -> bytes:
        return self.call("GET", f"{FILES_URL}/{file_id}", {"alt": "media"})

    def update(self, file_id: str, content: bytes) -> dict:
        params = {"uploadType": "media", "fields": FILE_FIELDS}
        return json.loads(
            self.call("PATCH", f"{UPLOAD_URL}/{file_id}", params, content)
        )

    def test_file(self) -> dict:
        matches = [f for f in self.folder_files() if f["name"] == TEST_FILE]
        if len(matches) != 1:
            raise CheckError(
                f"Expected exactly one '{TEST_FILE}' in the folder, found {len(matches)}."
            )
        return matches[0]


def cmd_list(drive: Drive, args: argparse.Namespace) -> None:
    folder = drive.metadata(drive.folder_id)
    if folder["mimeType"] != FOLDER_MIME:
        raise CheckError("That ID is a file, not a folder.")
    can_edit = folder.get("capabilities", {}).get("canEdit", False)
    print(f"Folder reachable: '{folder['name']}', editable: {can_edit}")
    files = drive.folder_files()
    for file in files:
        print(
            f"  {file['name']}  id {short(file['id'])}  {file.get('size', '-')} bytes"
            f"  editable: {file.get('capabilities', {}).get('canEdit', False)}"
        )
    print(f"PASS: listed {len(files)} item(s).")
    if not can_edit:
        raise CheckError("The folder is view-only. Share it as Editor.")


def cmd_read(drive: Drive, args: argparse.Namespace) -> None:
    text = drive.read(drive.test_file()["id"]).decode("utf-8")
    print(f"--- {TEST_FILE}\n{text}\n---\nPASS: read {len(text)} characters.")


def cmd_update(drive: Drive, args: argparse.Namespace) -> None:
    before = drive.test_file()
    old = drive.read(before["id"])
    stamp = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S")
    line = f"Updated by the service account at {stamp}"
    new = old.rstrip(b"\r\n") + f"\n\n{line}\n".encode()
    after = drive.update(before["id"], new)
    if drive.read(before["id"]) != new:
        raise CheckError("The update was accepted but the text read back is different.")
    if after["id"] != before["id"] or after["md5Checksum"] == before["md5Checksum"]:
        raise CheckError("The update did not change the file as expected.")
    print(f"Added line: {line}")
    print("PASS: saved and read back, same file ID.")
    print("Now check that you can see that line in Drive and on the Mac.")


def cmd_outside(drive: Drive, args: argparse.Namespace) -> None:
    outside_id = extract_id(args.file)
    if outside_id == drive.folder_id or any(
        f["id"] == outside_id for f in drive.folder_files()
    ):
        raise CheckError("That file is in the shared folder. Pick one outside it.")
    for action, attempt in (("open", drive.metadata), ("read", drive.read)):
        try:
            attempt(outside_id)
        except ApiError as err:
            if err.status != 404:
                raise
            print(f"Could not {action} the outside file (404), as intended.")
        else:
            raise CheckError(f"FAIL: the service account could {action} the outside file.")
    strays = [
        f
        for f in drive.list_files("trashed = false")
        if f["id"] != drive.folder_id and drive.folder_id not in f.get("parents", [])
    ]
    if strays:
        names = ", ".join(f"'{f['name']}'" for f in strays[:10])
        raise CheckError(
            f"The service account can also see {len(strays)} item(s) not directly"
            f" in the folder: {names}"
        )
    print("PASS: the service account sees nothing outside the shared folder.")


def cmd_watch(drive: Drive, args: argparse.Namespace) -> None:
    """Report each change to the test file: same ID or not, and how long it took."""
    known = drive.test_file()
    if abs(drive.clock_offset) > 2:
        print(f"Note: this computer's clock is off by about {drive.clock_offset:+.0f} s.")
    print(f"Watching '{TEST_FILE}', id {short(known['id'])}, every {args.interval:g} s.")
    print("Edit it on the Mac now. Press Ctrl+C to stop.")
    missing = False
    while True:
        time.sleep(args.interval)
        try:
            matches = [f for f in drive.folder_files() if f["name"] == TEST_FILE]
            seen_at = time.time() + drive.clock_offset
            if not matches:
                if not missing:
                    print("  File is missing from the folder.")
                missing = True
                continue
            missing = False
            if len(matches) > 1:
                print(f"  {len(matches)} files share this name.")
            current = next(
                (f for f in matches if f["id"] != known["id"]), matches[0]
            )
            if (current["id"], current["md5Checksum"]) == (
                known["id"],
                known["md5Checksum"],
            ):
                continue
            text = drive.read(current["id"]).decode("utf-8", "replace")
        except ApiError as err:
            if err.status not in (403, 404, 429) and err.status < 500:
                raise
            print(f"  {err}")
            continue
        same = "SAME ID" if current["id"] == known["id"] else "NEW ID"
        print(
            f"  {datetime.now():%H:%M:%S}  {same} {short(current['id'])}"
            f"  {describe_delay(text, current['modifiedTime'], seen_at)}"
        )
        known = current


def describe_delay(text: str, modified: str, seen_at: float) -> str:
    """Use the marker the Mac wrote if there is one; otherwise estimate."""
    markers = MARKER.findall(text)
    if markers and 0 <= (delay := seen_at - int(markers[-1])) < 600:
        return f"{delay:.0f} s after the save (from marker)"
    saved = datetime.fromisoformat(modified).astimezone(UTC).timestamp()
    return f"about {seen_at - saved:.0f} s after Drive's modified time (estimate)"


def main() -> int:
    parser = argparse.ArgumentParser(description="Check service account access to Drive.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="check the folder and list it").set_defaults(run=cmd_list)
    commands.add_parser("read", help=f"read '{TEST_FILE}'").set_defaults(run=cmd_read)
    commands.add_parser("update", help=f"add a line to '{TEST_FILE}'").set_defaults(run=cmd_update)
    outside = commands.add_parser("outside", help="confirm other files are unreachable")
    outside.add_argument("file", help="link or ID of a private file outside the folder")
    outside.set_defaults(run=cmd_outside)
    watch = commands.add_parser("watch", help="time edits and compare file IDs")
    watch.add_argument("--interval", type=float, default=2.0, help="seconds between checks")
    watch.set_defaults(run=cmd_watch)
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)

    try:
        key_file = os.environ.get("DRIVE_NOTES_KEY_FILE")
        folder = os.environ.get("DRIVE_NOTES_FOLDER_ID")
        if not key_file or not folder:
            raise CheckError("Set DRIVE_NOTES_KEY_FILE and DRIVE_NOTES_FOLDER_ID first.")
        args.run(Drive(load_key(key_file), extract_id(folder)), args)
    except CheckError as err:
        print(f"FAILED: {err}", file=sys.stderr)
        if isinstance(err, ApiError) and (hint := explain(err)):
            print(hint, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Stopped.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
