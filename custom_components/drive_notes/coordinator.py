"""Polls the Drive folder and keeps the notes up to date."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import (
    DriveAuthError,
    DriveClient,
    DriveError,
    DriveNotFoundError,
    DriveRateLimitError,
)
from .const import (
    CONF_FOLDER_ID,
    CONF_KEY,
    CONF_POLL_INTERVAL,
    DEFAULT_POLL_INTERVAL,
    DOMAIN,
    MAX_BACKOFF,
)
from .notes import NoteBook, NoteView
from .store import NoteStore

_LOGGER = logging.getLogger(__name__)

type DriveNotesConfigEntry = ConfigEntry[DriveNotesCoordinator]


@dataclass(frozen=True, slots=True)
class Snapshot:
    """What the entities show after a poll."""

    notes: dict[str, NoteView]
    # Why Drive can't be read, or None while connected.
    unreachable: str | None


class DriveNotesCoordinator(DataUpdateCoordinator[Snapshot]):
    """Polls Drive.

    Once there are notes to show, a failed poll returns them as stale instead of
    raising: an error would make the entities unavailable and hide the text.
    """

    config_entry: DriveNotesConfigEntry

    def __init__(self, hass: HomeAssistant, entry: DriveNotesConfigEntry) -> None:
        self._poll_interval = entry.options.get(
            CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL
        )
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(seconds=self._poll_interval),
            always_update=False,
        )
        self._client = DriveClient(async_get_clientsession(hass), entry.data[CONF_KEY])
        self._folder_id: str = entry.data[CONF_FOLDER_ID]
        self._store = NoteStore(hass, entry.entry_id)
        self._book = NoteBook()
        self._has_data = False
        self._failures = 0
        self._auth_failed = False
        self.last_good: datetime | None = None

    async def _async_setup(self) -> None:
        """Load the cache."""
        if saved := await self._store.load():
            self._book = NoteBook(saved["notes"])
            self.last_good = datetime.fromisoformat(saved["last_good"])
            self._has_data = True

    def _saved_data(self) -> dict[str, Any]:
        assert self.last_good is not None
        return {"last_good": self.last_good.isoformat(), "notes": self._book.as_list()}

    async def save(self) -> None:
        """Write the cache now."""
        if self._has_data:
            await self._store.save(self._saved_data())

    async def _async_update_data(self) -> Snapshot:
        before = self._book.as_list()
        try:
            await self._poll()
        except DriveError as err:
            return await self._handle_failure(err)

        if self._failures:
            _LOGGER.info("Google Drive can be reached again")
        self._failures = 0
        self.update_interval = timedelta(seconds=self._poll_interval)
        if self._auth_failed:
            self._auth_failed = False
            self._dismiss_reauth()

        self.last_good = dt_util.utcnow()
        first = not self._has_data
        self._has_data = True
        if first or self._book.as_list() != before:
            await self.save()
        else:
            self._store.save_at_shutdown(self._saved_data)
        return Snapshot(self._book.views(None, self.last_good), None)

    async def _poll(self) -> None:
        files = await self._client.list_files(self._folder_id)
        if self._book.needs_folder_check(files):
            await self._client.get_folder(self._folder_id)

        now = dt_util.utcnow()
        changes = self._book.update(files, now)
        for name in changes.new_duplicates:
            _LOGGER.warning(
                "More than one file is named %s; each is shown as its own note", name
            )
        for note, file in changes.download:
            try:
                data = await self._client.download(file.id)
            except DriveAuthError, DriveRateLimitError:
                raise
            except DriveError as err:
                # One bad file must not stop the others. It is retried every poll.
                if self._book.set_download_failed(note, self.last_good or now):
                    _LOGGER.warning("Couldn't download %s: %s", file.name, err)
            else:
                self._book.set_content(note, file, data)

    async def _handle_failure(self, err: DriveError) -> Snapshot:
        self._failures += 1
        # The exponent is capped only to keep the number small.
        delay = self._poll_interval * 2 ** min(self._failures, 6)
        self.update_interval = timedelta(
            seconds=max(self._poll_interval, min(delay, MAX_BACKOFF))
        )

        if not self._has_data:
            if isinstance(err, DriveAuthError):
                raise ConfigEntryAuthFailed(str(err)) from err
            raise UpdateFailed(str(err)) from err

        if self._failures == 1:
            _LOGGER.warning("%s Showing the last saved notes", err)
            await self.save()
        if isinstance(err, DriveAuthError) and not self._auth_failed:
            self._auth_failed = True
            self.config_entry.async_start_reauth(self.hass)

        reason = (
            "The Drive folder can't be found or is no longer shared."
            if isinstance(err, DriveNotFoundError)
            else str(err)
        )
        return Snapshot(self._book.views(reason, self.last_good), reason)

    def _dismiss_reauth(self) -> None:
        """The key works after all, so stop asking for a new one."""
        for flow in list(
            self.config_entry.async_get_active_flows(self.hass, {SOURCE_REAUTH})
        ):
            self.hass.config_entries.flow.async_abort(flow["flow_id"])
