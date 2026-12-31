# Drive Notes for Home Assistant

Shows markdown notes from one Google Drive folder on a Home Assistant dashboard, and lets you edit them there.

- Each `.md` file in the folder is one note and one sensor. To add a note, add a file and a card.
- An edit in Drive normally shows on the dashboard in under a minute.
- Home Assistant only makes outgoing connections. No public URL is needed.
- If Google Drive can't be reached, the last text stays on the dashboard, even after a restart.

**Status: beta.** Editing is new in the 0.2.0 betas. Version 0.1.0 only shows notes.

## Google setup (once)

1. In [Google Cloud](https://console.cloud.google.com/), create a project and enable the **Google Drive API**.
2. Under **IAM & Admin > Service Accounts**, create a service account. Give it no project roles.
3. Open the service account, then **Keys > Add key > Create new key > JSON**. Keep the downloaded file private and out of any synced folder.
4. In Google Drive, create a folder for your notes, such as `HA Notes`. Share it with the service account's email address as **Editor**.

The service account can only reach what is shared with it, so use a folder that holds nothing but notes.

If Google blocks step 3 or 4, an organization policy is probably the reason. Stop there; don't loosen the policy for this.

## Install

Needs Home Assistant 2026.10 or newer. From 2026.11 on, install it from the built-in [Marketplace](https://www.home-assistant.io/integrations/marketplace/), which replaced HACS.

1. Go to **Settings > Marketplace** and select **Add from link**. Enter `https://github.com/minyfly/ha-drive-notes` and select **Add**. If you haven't connected a GitHub account yet, Home Assistant asks you to.
2. Open **Drive Notes** in the list and select **Install**. Restart Home Assistant if it asks you to.
3. Go to **Settings > Devices & services > Add integration** and select **Drive Notes**.
4. Upload the JSON key file, then paste the link of your notes folder.
5. Delete the downloaded key file.

On Home Assistant 2026.10, use [HACS](https://www.hacs.xyz/) for steps 1 and 2: add the same address under **Custom repositories** with the type **Integration**, download **Drive Notes** and restart Home Assistant.

To get beta versions, open **Drive Notes** in the Marketplace and select **Include pre-releases** in the three-dot menu. That also checks for new versions right away. Otherwise Home Assistant checks only every 48 hours; **Refresh information** in the same menu checks now.

## Show a note

`Weekly Menu.md` becomes `sensor.drive_notes_weekly_menu`. On your dashboard, select **Add card** and pick **Drive Notes**, or use YAML:

```yaml
type: custom:drive-notes-card
entity: sensor.drive_notes_weekly_menu
title: Weekly Menu      # optional, the note's name by default; "" hides it
show_updated: true      # optional, shows when the note was last changed
editable: true          # optional, false hides the Edit button
```

The card comes with the integration, so there is nothing else to download or add. If a dashboard says the card doesn't exist right after an update, reload the page or restart the app.

A standard Markdown card can show a note too, but not edit it:

```yaml
type: markdown
title: Weekly Menu
content: |
  {{ state_attr('sensor.drive_notes_weekly_menu', 'content') }}
```

Templates inside a note are shown as written; Home Assistant doesn't run them.

### Edit a note

Select **Edit** on the card. The editor opens with the newest text from Drive, and **Save** writes it back to the same file.

- If the file changed in Drive while you were editing, nothing is overwritten. You see both versions and choose: copy your text, load the latest one, or save yours anyway.
- Unsaved text is kept in that browser or app until you save or discard it, also after a failed save, the back button or a reload. The card then shows **Continue editing**.
- Notes of up to 64 KB can be saved. Line endings stay as they were in the file.
- There is no Edit button while Drive can't be reached, or if the service account can only view the file.

`editable: false` only hides the button on that card, for example on a wall display. It is not a security setting: every Home Assistant user who is allowed to control the note's sensor can change the note.

### Which files count

- Files directly in the folder whose name ends in `.md`, as UTF-8 text of up to 64 KB.
- Not shown: names that start with `.` or `_`, `README.md`, `CLAUDE.md`, subfolders and Google Docs.

### Sensor details

The state is the time the file was last changed. The attributes are:

| Attribute | Meaning |
|---|---|
| `content` | The text to show. It is not saved in the history database |
| `status` | `ok`, `stale`, `removed` or `error` |
| `status_message` | What is wrong when the status is not `ok` |
| `stale_since` | The last time the note was known to be current. Only there while stale |
| `filename` | The name of the file in Drive |
| `can_edit` | Whether the file could be edited right now |

- Renaming a file changes the sensor's name but keeps its entity ID.
- Deleting a file shows a "removed" message. If the file isn't back within 7 days, the sensor is deleted.
- `binary_sensor.drive_notes_connected` is off while the folder can't be read.

### Check for changes now

Drive is checked every 15 seconds. You can change that in the integration's options, from 10 to 300 seconds. The action `drive_notes.refresh` checks right away.

## Your key and your notes

- Home Assistant stores the key in its own configuration, so the key is also in your Home Assistant backups. The same goes for the last copy of each note.
- If the key leaks, delete it in Google Cloud. Home Assistant then asks for a new one, and your notes and sensors stay as they are.
- Everyone who can sign in to your Home Assistant can read the notes, and normally also edit them.
- Note text is not stored in Home Assistant's history database.
- The diagnostics download leaves out the key, the account's email address, folder and file IDs, file names and note text.

## Development

Needs [uv](https://docs.astral.sh/uv/) on macOS or Linux; Home Assistant's test tools don't run on Windows.

```sh
uv run pytest -n auto
uv run ruff check .
```

`tools/check_drive_access.py` checks a service account's access without Home Assistant. Create a throwaway file named `Stage0 Test.md` in the folder first; the check only ever changes that file. Set `DRIVE_NOTES_KEY_FILE` to the key's path and `DRIVE_NOTES_FOLDER_ID` to the folder's link or ID, then run:

| Command | What it proves |
|---|---|
| `uv run tools/check_drive_access.py list` | The folder can be listed |
| `uv run tools/check_drive_access.py read` | The test file can be read |
| `uv run tools/check_drive_access.py update` | The test file can be changed |
| `uv run tools/check_drive_access.py outside FILE_LINK` | A private file outside the folder can't be opened |
| `uv run tools/check_drive_access.py watch` | Whether edits keep the file ID, and how long they take to arrive |

## License

MIT
