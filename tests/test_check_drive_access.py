"""Tests for the Stage 0 access check. All Google calls are faked."""

import hashlib
import importlib.util
import json
import urllib.parse
from pathlib import Path
from types import SimpleNamespace

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

SCRIPT = Path(__file__).parent.parent / "tools" / "check_drive_access.py"
spec = importlib.util.spec_from_file_location("check_drive_access", SCRIPT)
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)

FOLDER = "folder_made_up_1"
OUTSIDE = "outside_made_up_1"
PRIVATE_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
KEY = {
    "type": "service_account",
    "client_email": "robot@example.invalid",
    "private_key": PRIVATE_KEY.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode(),
}


class FakeGoogle:
    def __init__(self):
        self.files = {
            FOLDER: {"name": "HA Notes", "mimeType": check.FOLDER_MIME},
            "test_file_id_1": self.note(check.TEST_FILE),
            "other_file_id_1": self.note("Weekly Menu.md"),
        }
        self.text = {"test_file_id_1": b"hello\n", "other_file_id_1": b"menu\n"}

    @staticmethod
    def note(name):
        return {"name": name, "mimeType": "text/markdown", "parents": [FOLDER]}

    def meta(self, file_id):
        return {
            "id": file_id,
            "modifiedTime": "2026-01-01T00:00:00.000Z",
            "md5Checksum": hashlib.md5(self.text.get(file_id, b"")).hexdigest(),
            "capabilities": {"canEdit": True},
            **self.files[file_id],
        }

    def http(self, method, url, headers, body=None):
        if url == check.TOKEN_URL:
            assertion = urllib.parse.parse_qs(body.decode())["assertion"][0]
            claims = jwt.decode(
                assertion,
                PRIVATE_KEY.public_key(),
                algorithms=["RS256"],
                audience=check.TOKEN_URL,
            )
            assert claims["iss"] == KEY["client_email"]
            assert claims["exp"] - claims["iat"] == 3600
            return b'{"access_token": "made-up", "expires_in": 3600}', {}
        assert headers["Authorization"] == "Bearer made-up"
        base, _, query = url.partition("?")
        params = {k: v[0] for k, v in urllib.parse.parse_qs(query).items()}
        if base == check.FILES_URL:  # one file per page, to exercise paging
            found = [
                self.meta(i)
                for i, f in self.files.items()
                if "in parents" not in params["q"] or FOLDER in f.get("parents", [])
            ]
            start = int(params.get("pageToken", 0))
            page = {"files": found[start : start + 1]}
            if start + 1 < len(found):
                page["nextPageToken"] = str(start + 1)
            return json.dumps(page).encode(), {}
        file_id = base.rsplit("/", 1)[1]
        if file_id not in self.files:
            raise check.ApiError(404, "notFound", "File not found")
        if method == "PATCH":
            assert base.startswith(check.UPLOAD_URL)
            self.text[file_id] = body
        elif params.get("alt") == "media":
            return self.text[file_id], {}
        return json.dumps(self.meta(file_id)).encode(), {}


@pytest.fixture
def google(monkeypatch):
    fake = FakeGoogle()
    monkeypatch.setattr(check, "http", fake.http)
    return fake


@pytest.fixture
def drive(google):
    return check.Drive(KEY, FOLDER)


def test_list_follows_pages(drive, capsys):
    check.cmd_list(drive, None)
    assert "listed 2 item(s)" in capsys.readouterr().out


def test_update_changes_only_the_test_file(drive, google):
    check.cmd_update(drive, None)
    assert google.text["test_file_id_1"].startswith(b"hello\n\nUpdated by")
    assert google.text["other_file_id_1"] == b"menu\n"


def test_outside_passes_when_unreachable(drive, capsys):
    check.cmd_outside(drive, SimpleNamespace(file=OUTSIDE))
    assert "PASS" in capsys.readouterr().out


def test_outside_fails_when_reachable(drive, google):
    google.files[OUTSIDE] = {"name": "Private.txt", "mimeType": "text/plain"}
    with pytest.raises(check.CheckError, match="could open"):
        check.cmd_outside(drive, SimpleNamespace(file=OUTSIDE))


def test_outside_fails_when_something_else_is_visible(drive, google):
    google.files["stray_file_id_1"] = {"name": "Stray.txt", "mimeType": "text/plain"}
    with pytest.raises(check.CheckError, match="Stray.txt"):
        check.cmd_outside(drive, SimpleNamespace(file=OUTSIDE))


def test_watch_reports_same_and_new_ids(drive, google, monkeypatch, capsys):
    def edit():
        google.text["test_file_id_1"] = b"edited\n"

    def replace():
        del google.files["test_file_id_1"]
        google.files["test_file_id_2"] = google.note(check.TEST_FILE)
        google.text["test_file_id_2"] = b"replaced\n"

    def stop():
        raise KeyboardInterrupt

    steps = iter([edit, replace, stop])
    monkeypatch.setattr(check.time, "sleep", lambda _: next(steps)())
    with pytest.raises(KeyboardInterrupt):
        check.cmd_watch(drive, SimpleNamespace(interval=2))
    out = capsys.readouterr().out
    assert out.index("SAME ID ...e_id_1") < out.index("NEW ID ...e_id_2")


def test_delay_uses_latest_marker():
    text = "stage0-saved 1700000000\nstage0-saved 1700000100\n"
    assert check.describe_delay(text, "2026-01-01T00:00:00Z", 1700000112).startswith("12 s")


@pytest.mark.parametrize(
    "text",
    [
        "abc_DEF-1234567",
        "https://drive.google.com/drive/folders/abc_DEF-1234567?usp=sharing",
        "https://drive.google.com/drive/u/0/folders/abc_DEF-1234567",
        "https://drive.google.com/file/d/abc_DEF-1234567/view",
        "https://drive.google.com/open?id=abc_DEF-1234567",
    ],
)
def test_extract_id(text):
    assert check.extract_id(text) == "abc_DEF-1234567"


def test_key_inside_repo_is_refused():
    with pytest.raises(check.CheckError, match="inside the repo"):
        check.load_key(str(check.REPO_ROOT / "key.json"))


def test_error_formats():
    token = check.parse_error(400, b'{"error":"invalid_grant","error_description":"x"}')
    api = check.parse_error(
        403, b'{"error":{"message":"m","errors":[{"reason":"accessNotConfigured"}]}}'
    )
    assert "rejected the key" in check.explain(token)
    assert "Enable" in check.explain(api)
    assert check.parse_error(502, b"<html>").status == 502
