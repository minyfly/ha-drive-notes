"""The fake Drive must act like the real one where saving depends on it."""

import json

import jwt
import pytest
from fake_drive import (
    EMAIL,
    FILES_PATH,
    FOLDER_ID,
    TOKEN_PATH,
    UPLOAD_PATH,
    ConnectionLost,
    FakeGoogle,
)

LIST = {
    "q": f"'{FOLDER_ID}' in parents and trashed = false",
    "fields": "nextPageToken,files(id,name,md5Checksum)",
}
MEDIA = {"uploadType": "media", "fields": "id,md5Checksum"}


@pytest.fixture
def drive():
    google = FakeGoogle()
    google.add("menu_1", "Weekly Menu.md", "old")
    google.tokens = 1
    return google


def send(google, method, path, query=None, body=None, token="made-up-1"):
    reply = google.handle(method, path, query or {}, body, token)
    return reply.status, json.loads(reply.body)


def listed(google):
    return send(google, "GET", FILES_PATH, LIST)[1]["files"]


def test_upload_keeps_the_id_and_returns_the_new_checksum(drive):
    before = listed(drive)[0]
    status, meta = send(drive, "PATCH", f"{UPLOAD_PATH}/menu_1", MEDIA, b"new")
    assert status == 200
    assert meta["id"] == "menu_1"
    assert meta["md5Checksum"] != before["md5Checksum"]
    assert drive.files["menu_1"].data == b"new"
    assert listed(drive)[0]["md5Checksum"] == meta["md5Checksum"]


def test_only_requested_fields_are_returned(drive):
    path = f"{FILES_PATH}/menu_1"
    assert set(send(drive, "GET", path)[1]) == {"id", "name", "mimeType"}
    fields = {"fields": "trashed,parents,capabilities/canEdit"}
    assert send(drive, "GET", path, fields)[1] == {
        "trashed": False,
        "parents": [FOLDER_ID],
        "capabilities": {"canEdit": True},
    }


def test_view_only_file_refuses_an_upload(drive):
    drive.set_state("menu_1", can_edit=False)
    assert send(drive, "PATCH", f"{UPLOAD_PATH}/menu_1", MEDIA, b"new")[0] == 403
    assert drive.files["menu_1"].data == b"old"


def test_trashed_file_is_not_listed_but_accepts_an_upload(drive):
    drive.set_state("menu_1", trashed=True)
    assert listed(drive) == []
    assert send(drive, "PATCH", f"{UPLOAD_PATH}/menu_1", MEDIA, b"new")[0] == 200


def test_moved_file_is_not_listed_and_names_its_new_folder(drive):
    drive.set_state("menu_1", in_folder=False)
    assert listed(drive) == []
    meta = send(drive, "GET", f"{FILES_PATH}/menu_1", {"fields": "parents"})[1]
    assert meta["parents"] != [FOLDER_ID]


def test_replaced_file_gets_a_new_id_and_keeps_its_name(drive):
    new_id = drive.replace("menu_1", "new")
    assert [(file["id"], file["name"]) for file in listed(drive)] == [
        (new_id, "Weekly Menu.md")
    ]


def test_lost_reply_still_saves(drive):
    drive.lose_upload_replies = 1
    with pytest.raises(ConnectionLost):
        send(drive, "PATCH", f"{UPLOAD_PATH}/menu_1", MEDIA, b"new")
    assert drive.files["menu_1"].data == b"new"
    assert send(drive, "PATCH", f"{UPLOAD_PATH}/menu_1", MEDIA, b"newer")[0] == 200


def test_list_lags_behind_a_change(drive, monkeypatch):
    now = 1000.0
    monkeypatch.setattr("fake_drive.time.monotonic", lambda: now)
    drive.lag = 30
    old = listed(drive)
    drive.edit("menu_1", "new")
    assert listed(drive) == old
    now += 31
    assert listed(drive) != old


def test_unknown_token_is_refused(drive):
    assert send(drive, "GET", FILES_PATH, LIST, token="other")[0] == 401


def test_wrong_key_is_refused(drive):
    form = {"assertion": jwt.encode({"iss": EMAIL}, "x" * 32, algorithm="HS256")}
    status, body = send(drive, "POST", TOKEN_PATH, body=form)
    assert (status, body["error"]) == (400, "invalid_grant")
