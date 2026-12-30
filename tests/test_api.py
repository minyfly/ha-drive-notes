"""The Drive client."""

import pytest
from fake_drive import EMAIL, FOLDER_ID, KEY, KEY_FILE
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from custom_components.drive_notes import api


@pytest.fixture
def client(hass, google):
    return api.DriveClient(async_get_clientsession(hass), KEY)


async def test_list_follows_pages_and_skips_google_docs(client, google):
    for number in range(5):
        google.add(f"file_{number}", f"{number}.md")
    google.add("doc", "Doc.md", google_doc=True)
    files = await client.list_files(FOLDER_ID)
    assert [f.name for f in files] == ["0.md", "1.md", "2.md", "3.md", "4.md"]
    assert google.requests == ["list"] * 3
    assert google.tokens == 1


async def test_token_is_sent_and_renewed(client, google, freezer, aioclient_mock):
    await client.list_files(FOLDER_ID)
    assert aioclient_mock.mock_calls[-1][3] == {"Authorization": "Bearer made-up-1"}
    freezer.tick(3000)
    await client.list_files(FOLDER_ID)
    assert google.tokens == 1
    freezer.tick(560)
    await client.list_files(FOLDER_ID)
    assert google.tokens == 2


async def test_token_ended_early_is_replaced_once(client, google):
    await client.list_files(FOLDER_ID)
    google.reject_tokens = 1
    await client.list_files(FOLDER_ID)
    assert google.tokens == 2
    google.reject_tokens = 5
    with pytest.raises(api.DriveAuthError):
        await client.list_files(FOLDER_ID)
    assert google.tokens == 3


@pytest.mark.parametrize(
    ("failure", "expected"),
    [
        ("network", api.DriveUnavailableError),
        ((500, "backendError"), api.DriveUnavailableError),
        ((429, "rateLimitExceeded"), api.DriveRateLimitError),
        ((403, "userRateLimitExceeded"), api.DriveRateLimitError),
        ((403, "accessNotConfigured"), api.DriveApiDisabledError),
        ((403, "insufficientFilePermissions"), api.DriveError),
        ((404, "notFound"), api.DriveNotFoundError),
        ((401, "authError"), api.DriveAuthError),
    ],
)
async def test_errors_are_sorted(client, google, failure, expected):
    google.failure = failure
    with pytest.raises(api.DriveError) as caught:
        await client.list_files(FOLDER_ID)
    assert type(caught.value) is expected


async def test_deleted_key(client, google):
    google.token_failure = (
        400,
        {"error": "invalid_grant", "error_description": "Invalid JWT Signature."},
    )
    with pytest.raises(api.DriveAuthError):
        await client.authenticate()


async def test_wrong_clock_does_not_blame_the_key(client, google):
    google.token_failure = (
        400,
        {
            "error": "invalid_grant",
            "error_description": "Token must be in a reasonable timeframe.",
        },
    )
    with pytest.raises(api.DriveUnavailableError, match="clock"):
        await client.authenticate()


async def test_damaged_private_key(hass, google):
    client = api.DriveClient(
        async_get_clientsession(hass), {**KEY, "private_key": "nonsense"}
    )
    with pytest.raises(api.DriveAuthError, match="damaged"):
        await client.authenticate()


async def test_folder_check(client, google):
    assert (await client.get_folder(FOLDER_ID)).can_edit
    google.folder["trashed"] = True
    with pytest.raises(api.DriveFolderTrashedError):
        await client.get_folder(FOLDER_ID)
    google.folder["mimeType"] = "text/markdown"
    with pytest.raises(api.DriveNotAFolderError):
        await client.get_folder(FOLDER_ID)


def test_error_in_googles_newer_format():
    body = b'{"error":{"details":[{"reason":"SERVICE_DISABLED"}]}}'
    assert isinstance(api._error(403, body), api.DriveApiDisabledError)
    assert isinstance(api._error(502, b"<html>"), api.DriveUnavailableError)


def test_key_file_keeps_only_what_is_needed():
    assert api.parse_key(KEY_FILE) == KEY
    assert api.parse_key(KEY_FILE)["client_email"] == EMAIL


@pytest.mark.parametrize(
    "text", ["", "nope", "[]", "{}", '{"type": "authorized_user"}', b"\xff\xfe\x00"]
)
def test_wrong_key_files(text):
    with pytest.raises(api.InvalidKeyError):
        api.parse_key(text)


@pytest.mark.parametrize(
    "text",
    [
        "abc_DEF-1234567",
        " abc_DEF-1234567\n",
        "https://drive.google.com/drive/folders/abc_DEF-1234567?usp=sharing",
        "https://drive.google.com/drive/u/0/folders/abc_DEF-1234567",
        "https://drive.google.com/open?id=abc_DEF-1234567",
    ],
)
def test_folder_links(text):
    assert api.parse_folder(text) == "abc_DEF-1234567"


@pytest.mark.parametrize(
    "text", ["", "HA Notes", "https://example.invalid/", "a'b" * 9]
)
def test_not_a_folder_link(text):
    with pytest.raises(api.InvalidFolderError):
        api.parse_folder(text)
