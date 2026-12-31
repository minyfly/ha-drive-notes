# Drive Notes: developer notes

A Home Assistant custom integration that shows markdown notes from one Google Drive folder and lets you edit them. See `README.md` for what it does and how to set it up.

## Layout

In `custom_components/drive_notes/`:

- `api.py`: Google Drive client. Keep it free of Home Assistant logic.
- `notes.py`: the rules that turn a folder listing into notes. No Home Assistant imports, so it can be tested on its own.
- `coordinator.py` and `store.py`: polling, and the saved copy that survives a restart without Drive.
- `sensor.py`, `binary_sensor.py` and `services.py`: entities and actions.
- `websocket.py`: the commands the card uses to read and save a note. Not actions, because Home Assistant stores the data of every action call in its history database.
- `card.py` and `frontend/drive-notes-card.js`: the dashboard card, in plain JavaScript with no build step. Restart Home Assistant after changing it.
- `config_flow.py` and `diagnostics.py`: setup screens and the diagnostics download.

Tests use the fake Google Drive in `tools/fake_drive.py` and never contact Google.

## Commands

```sh
uv sync --locked
uv run pytest -n auto
uv run ruff check .
```

To try changes in a real Home Assistant with the same fake Drive:

```sh
uv run tools/dev_ha.py
```

It prints two addresses: the notes dashboard, and a control page for editing notes and causing problems (offline, slow, lagging file list, trashed or replaced files). Everything in it is made up and deleted when it stops.

Both checks must pass before a commit. Home Assistant's test tools need macOS or Linux.

## Rules

- This repo is public. Never commit keys, tokens, email addresses, Drive file or folder IDs, or real note text. Use made-up values in tests.
- Never put the key, tokens, IDs or note text in logs, error messages or diagnostics.
- Never overwrite a version in Drive that the user hasn't seen. Check the file right before every save.
- Text in a note is shown as written. Never run templates in it.
- When Drive can't be reached, keep showing the last text and mark it `stale`.
