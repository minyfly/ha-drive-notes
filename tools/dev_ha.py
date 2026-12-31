# /// script
# requires-python = ">=3.14.2"
# dependencies = [
#     "homeassistant==2026.12.3",
#     "home-assistant-frontend==20261125.7",
#     "SQLAlchemy==2.1.9",
#     "fnv-hash-fast==2.0.3",
#     "psutil-home-assistant==0.0.1",
#     "Pillow==13.0.0",
# ]
# ///
"""Run a real Home Assistant with this integration and a fake Google Drive.

    uv run tools/dev_ha.py

Everything is made up, listens on this computer only and is deleted at the end.
Restarting Home Assistant from its own menu works and keeps its data.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import runpy
import signal
import sys
import tempfile
from pathlib import Path

import aiohttp
from aiohttp import web
from fake_drive import FOLDER_ID, KEY_FILE, DevServer, FakeGoogle

HOST = "127.0.0.1"
REPO = Path(__file__).resolve().parent.parent
RESTART_EXIT_CODE = 100
# Only reachable from this computer, and gone when the script ends.
LOGIN = {"username": "dev", "password": "dev"}

CONFIGURATION = """
homeassistant:
  name: Drive Notes test
  auth_providers:
    - type: trusted_networks
      trusted_networks: [127.0.0.1]
      allow_bypass_login: true
    - type: homeassistant
http:
  server_host: 127.0.0.1
  server_port: {port}
frontend:
config:
history:
logbook:
recorder:
  commit_interval: 1
lovelace:
  dashboards:
    dev-notes:
      mode: yaml
      title: Notes
      icon: mdi:note-text
      show_in_sidebar: true
      filename: notes.yaml
"""

CARD = """
      - type: custom:drive-notes-card
        entity: {entity}
"""

# The other card options, and HA's own Markdown card to compare with.
MORE_VIEWS = """
  - title: Sections
    type: sections
    sections:
      - cards:
          - type: custom:drive-notes-card
            entity: sensor.drive_notes_long_note
            title: Fixed height
            grid_options: {{columns: 12, rows: 4}}
          - type: custom:drive-notes-card
            entity: sensor.drive_notes_weekly_menu
            title: ""
            show_updated: false
            grid_options: {{columns: 6}}
          - type: custom:drive-notes-card
            entity: sensor.drive_notes_checklist
            title: No Edit button
            editable: false
          - type: custom:drive-notes-card
            entity: sensor.drive_notes_does_not_exist
            grid_options: {{columns: 6}}
          - type: markdown
            title: HA's Markdown card
            content: |
              {{{{ state_attr('sensor.drive_notes_weekly_menu', 'content') }}}}
"""

NOTES: dict[str, str | bytes] = {
    "Weekly Menu.md": "- **Mon:** Soup  \n- **Tue:** Rice  \n- **Wed:** Pancakes\n",
    "Checklist.md": "# Trip\n\n- [ ] Tickets\n- [x] Bags\n",
    "Template Test.md": "Must stay as written: {{ 1 + 1 }}\n",
    "Windows Lines.md": "First line\r\n\r\nSecond line\r\n",
    "Long Note.md": "\n\n".join(f"## Part {n}\n\n" + "Words. " * 40 for n in range(30)),
    "View Only.md": "This one can't be edited.\n",
    "Too Large.md": b"x" * 70_000,
}


def make_drive() -> FakeGoogle:
    """Fill the fake Drive."""
    google = FakeGoogle(page_size=1000)
    for number, (name, text) in enumerate(NOTES.items(), 1):
        google.add(
            f"file_made_up_{number}", name, text, can_edit=name != "View Only.md"
        )
    return google


def make_config(config: Path, port: int) -> None:
    """Write Home Assistant's configuration."""
    (config / "custom_components").mkdir()
    (config / "custom_components" / "drive_notes").symlink_to(
        REPO / "custom_components" / "drive_notes"
    )
    (config / "configuration.yaml").write_text(CONFIGURATION.format(port=port))
    cards = "".join(
        CARD.format(
            entity="sensor.drive_notes_"
            + name.removesuffix(".md").lower().replace(" ", "_"),
        )
        for name in NOTES
    )
    (config / "notes.yaml").write_text(
        f"title: Notes\nviews:\n  - title: Notes\n    cards:{cards}{MORE_VIEWS.format()}"
    )


def run_home_assistant(config: str, drive_url: str) -> None:
    """Become Home Assistant, with Google's addresses pointing at the fake Drive."""
    sys.path.insert(0, config)
    from custom_components.drive_notes import api

    for name, value in list(vars(api).items()):
        if isinstance(value, str) and name.endswith("_URL"):
            for host in ("https://oauth2.googleapis.com", "https://www.googleapis.com"):
                value = value.replace(host, drive_url)
            if not value.startswith(drive_url):
                sys.exit(f"{name} would leave this computer")
            setattr(api, name, value)
    sys.argv = ["hass", "--config", config]
    runpy.run_module("homeassistant", run_name="__main__")


async def set_up(base: str) -> None:
    """Create the user and add the integration, through the same API the app uses."""
    async with aiohttp.ClientSession(base, raise_for_status=True) as session:
        for _ in range(600):
            with contextlib.suppress(aiohttp.ClientError):
                async with session.get("/api/onboarding"):
                    break
            await asyncio.sleep(0.5)
        else:
            raise TimeoutError("Home Assistant didn't start")

        async def post(path: str, **kwargs) -> dict:
            async with session.post(path, **kwargs) as response:
                return await response.json()

        client = f"{base}/"
        user = {"client_id": client, "name": "Dev", "language": "en", **LOGIN}
        code = (await post("/api/onboarding/users", json=user))["auth_code"]
        grant = {"client_id": client, "grant_type": "authorization_code", "code": code}
        token = (await post("/auth/token", data=grant))["access_token"]
        session.headers["Authorization"] = f"Bearer {token}"
        await post("/api/onboarding/core_config")
        await post("/api/onboarding/analytics")
        await post(
            "/api/onboarding/integration",
            json={"client_id": client, "redirect_uri": client},
        )

        # Unconfirmed, HA drops the 127.0.0.1 limit after 5 minutes and restarts.
        async with session.ws_connect("/api/websocket") as socket:
            await socket.receive_json()
            await socket.send_json({"type": "auth", "access_token": token})
            await socket.receive_json()
            await socket.send_json({"id": 1, "type": "http/config/promote"})
            if not (await socket.receive_json()).get("success"):
                raise RuntimeError("Couldn't confirm the listening address")

        form = aiohttp.FormData()
        form.add_field("file", KEY_FILE, filename="key.json")
        key_file = (await post("/api/file_upload", data=form))["file_id"]
        flows = "/api/config/config_entries/flow"
        flow = await post(flows, json={"handler": "drive_notes"})
        step = f"{flows}/{flow['flow_id']}"
        await post(step, json={"key_file": key_file})
        result = await post(step, json={"folder": FOLDER_ID})
        if result["type"] != "create_entry":
            raise RuntimeError(f"Setup stopped: {result}")


async def main(port: int, drive_port: int) -> None:
    """Run both until Ctrl+C."""
    drive_url = f"http://{HOST}:{drive_port}"
    base = f"http://{HOST}:{port}"
    runner = web.AppRunner(DevServer(make_drive()).app, access_log=None)
    await runner.setup()
    await web.TCPSite(runner, HOST, drive_port).start()

    stop = asyncio.Event()
    for name in (signal.SIGINT, signal.SIGTERM):
        asyncio.get_running_loop().add_signal_handler(name, stop.set)

    with tempfile.TemporaryDirectory(prefix="drive-notes-") as folder:
        make_config(Path(folder), port)

        async def start() -> asyncio.subprocess.Process:
            return await asyncio.create_subprocess_exec(
                sys.executable,
                __file__,
                "--run",
                folder,
                drive_url,
                # Ctrl+C goes to this script, which then stops Home Assistant.
                start_new_session=True,
            )

        async def keep_running() -> None:
            nonlocal process
            while await process.wait() == RESTART_EXIT_CODE:
                process = await start()

        process = await start()
        running = asyncio.create_task(keep_running())
        stopping = asyncio.create_task(stop.wait())
        ready = asyncio.create_task(set_up(base))
        try:
            await asyncio.wait(
                {running, stopping, ready}, return_when=asyncio.FIRST_COMPLETED
            )
            if ready.done():
                ready.result()
                print(
                    f"\nReady. Notes: {base}/dev-notes  Fake Drive: {drive_url}\n"
                    f"Files: {folder}\nCtrl+C stops everything.\n",
                    flush=True,
                )
                await asyncio.wait(
                    {running, stopping}, return_when=asyncio.FIRST_COMPLETED
                )
        finally:
            for task in (running, stopping, ready):
                task.cancel()
            if process.returncode is None:
                process.terminate()
                await process.wait()
            await runner.cleanup()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Home Assistant with a fake Drive")
    parser.add_argument("--port", type=int, default=8123)
    parser.add_argument("--drive-port", type=int, default=8124)
    parser.add_argument("--run", nargs=2, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.run:
        run_home_assistant(*args.run)
    else:
        asyncio.run(main(args.port, args.drive_port))
