# Drive Notes for Home Assistant

Shows markdown notes from one Google Drive folder on a Home Assistant dashboard.

**Status: not usable yet.** Only the Google access check exists so far.

## Google setup (once)

1. In [Google Cloud](https://console.cloud.google.com/), create a project and enable the **Google Drive API**.
2. Under **IAM & Admin > Service Accounts**, create a service account. Give it no project roles.
3. Open the service account, then **Keys > Add key > Create new key > JSON**. Keep the downloaded file private and out of this repo and out of any synced folder.
4. In Google Drive, create a folder named `HA Notes`. Share it with the service account's email address as **Editor**.

If Google blocks step 3 or 4, an organization policy is probably the reason. Stop there; don't loosen the policy for this.

## Check access

Needs [uv](https://docs.astral.sh/uv/). Create a throwaway file named `Stage0 Test.md` in the folder first. The check only ever changes that file.

Set `DRIVE_NOTES_KEY_FILE` to the key's path and `DRIVE_NOTES_FOLDER_ID` to the folder's link or ID, then run:

| Command | What it proves |
|---|---|
| `uv run tools/check_drive_access.py list` | The folder can be listed |
| `uv run tools/check_drive_access.py read` | The test file can be read |
| `uv run tools/check_drive_access.py update` | The test file can be changed |
| `uv run tools/check_drive_access.py outside FILE_LINK` | A private file outside the folder can't be opened |
| `uv run tools/check_drive_access.py watch` | Whether edits keep the file ID, and how long they take to arrive |

To time a save exactly while `watch` runs, add a time marker from the Mac:

```sh
echo "stage0-saved $(date +%s)" >> "/path/to/HA Notes/Stage0 Test.md"
```

## Tests

```sh
uv run --no-project --with pytest --with "pyjwt[crypto]" pytest
```

## License

MIT
