"""The rules that turn a folder listing into notes. No Home Assistant imports."""

from __future__ import annotations

import codecs
import hashlib
from dataclasses import asdict, dataclass, fields
from datetime import datetime
from typing import Any
from uuid import uuid4

from .api import DriveFile
from .const import (
    KEEP_REMOVED,
    LISTING_LAG,
    MAX_NOTE_BYTES,
    POLLS_UNTIL_DUPLICATE,
    POLLS_UNTIL_REMOVED,
)

IGNORED_NAMES = {"readme.md", "claude.md"}

STATUS_OK = "ok"
STATUS_STALE = "stale"
STATUS_REMOVED = "removed"
STATUS_ERROR = "error"

PROBLEM_TOO_LARGE = "too_large"
PROBLEM_NOT_UTF8 = "not_utf8"
PROBLEM_DOWNLOAD = "download_failed"

PROBLEM_MESSAGES = {
    PROBLEM_TOO_LARGE: f"This file is over {MAX_NOTE_BYTES // 1024} KB, so it can't be shown.",
    PROBLEM_NOT_UTF8: "This file is not UTF-8 text, so it can't be shown.",
    PROBLEM_DOWNLOAD: "The latest version of this note couldn't be downloaded.",
}
REMOVED_MESSAGE = "This note was removed from Google Drive."


def is_note(name: str) -> bool:
    """Decide by name whether a file is a note."""
    lower = name.lower()
    return (
        lower.endswith(".md")
        and not lower.startswith((".", "_"))
        and lower not in IGNORED_NAMES
    )


def checksum(data: bytes) -> str:
    """Return the same checksum that Drive reports for a file."""
    return hashlib.md5(data, usedforsecurity=False).hexdigest()


def decode(data: bytes) -> str:
    """Return a file's text, without the invisible mark some editors put first."""
    return data.decode("utf-8-sig")


def encode_like(text: str, original: bytes) -> bytes:
    """Encode edited text with the line endings and the mark of the original file.

    Text boxes in browsers turn every line ending into a plain line feed.
    """
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    windows = original.count(b"\r\n")
    if windows * 2 > original.count(b"\n"):
        text = text.replace("\n", "\r\n")
    mark = codecs.BOM_UTF8 if original.startswith(codecs.BOM_UTF8) else b""
    return mark + text.encode()


@dataclass(slots=True)
class Note:
    """One note, as saved in the cache."""

    key: str
    file_id: str
    filename: str
    can_edit: bool = False
    modified: str | None = None
    md5: str | None = None
    text: str | None = None
    problem: str | None = None
    problem_since: str | None = None
    missing_polls: int = 0
    removed_at: str | None = None


@dataclass(frozen=True, slots=True)
class NoteView:
    """What an entity shows. Compared between polls to skip needless updates."""

    name: str
    filename: str
    modified: datetime | None
    content: str
    status: str
    status_message: str | None
    stale_since: datetime | None
    can_edit: bool


@dataclass(slots=True)
class Changes:
    """The result of comparing a listing with the known notes."""

    download: list[tuple[Note, DriveFile]]
    new_duplicates: list[str]


class NoteBook:
    """All known notes."""

    def __init__(self, notes: list[dict[str, Any]] | None = None) -> None:
        known = {field.name for field in fields(Note)}
        loaded = (
            Note(**{k: v for k, v in data.items() if k in known})
            for data in notes or []
        )
        self.notes: dict[str, Note] = {note.key: note for note in loaded}
        self._pending_duplicates: dict[str, int] = {}
        # Per file ID: the checksums from before a save, and until when to skip them.
        self._outdated: dict[str, dict[str, datetime]] = {}

    def as_list(self) -> list[dict[str, Any]]:
        """Return the notes in a form that can be saved."""
        return [asdict(note) for note in self.notes.values()]

    def needs_folder_check(self, files: list[DriveFile]) -> bool:
        """Return True if the listing alone can't be trusted.

        An unshared or trashed folder can look like an empty one.
        """
        listed = {file.id for file in files}
        return not files or any(
            note.removed_at is None and note.file_id not in listed
            for note in self.notes.values()
        )

    def update(self, files: list[DriveFile], now: datetime) -> Changes:
        """Apply a complete folder listing."""
        changes = Changes(download=[], new_duplicates=[])
        unmatched = {file.id: file for file in files if is_note(file.name)}
        present: list[tuple[Note, DriveFile]] = []

        # The Drive ID decides first, so a renamed file keeps its note.
        absent: list[Note] = []
        for note in self.notes.values():
            if file := unmatched.pop(note.file_id, None):
                present.append((note, file))
            else:
                absent.append(note)

        # Some editors replace the file on save: same name, new ID.
        absent.sort(key=lambda note: note.removed_at is not None)
        still_absent: list[Note] = []
        for note in absent:
            same_name = [f for f in unmatched.values() if f.name == note.filename]
            if same_name:
                file = max(same_name, key=lambda f: f.modified)
                del unmatched[file.id]
                present.append((note, file))
            else:
                still_absent.append(note)

        present += self._add_new(unmatched, present, changes)

        for note, file in present:
            note.file_id = file.id
            note.filename = file.name
            note.can_edit = file.can_edit
            note.missing_polls = 0
            note.removed_at = None
            if note.md5 == file.md5:
                note.modified = file.modified
                if note.problem == PROBLEM_DOWNLOAD:
                    note.problem = note.problem_since = None
            elif self._is_outdated(file, now):
                pass
            elif file.size > MAX_NOTE_BYTES:
                self._set_problem(note, file, file.md5, PROBLEM_TOO_LARGE)
            else:
                changes.download.append((note, file))

        for note in still_absent:
            note.missing_polls += 1
            if note.removed_at is None and note.missing_polls >= POLLS_UNTIL_REMOVED:
                note.removed_at = now.isoformat()
        self._forget_old(now)
        return changes

    def _add_new(
        self,
        unmatched: dict[str, DriveFile],
        present: list[tuple[Note, DriveFile]],
        changes: Changes,
    ) -> list[tuple[Note, DriveFile]]:
        """Create notes for new files, but wait a poll before accepting a duplicate name."""
        names = {file.name for _, file in present}
        pending: dict[str, int] = {}
        added: list[tuple[Note, DriveFile]] = []
        for file in unmatched.values():
            if file.name in names:
                seen = self._pending_duplicates.get(file.id, 0) + 1
                if seen < POLLS_UNTIL_DUPLICATE:
                    pending[file.id] = seen
                    continue
                changes.new_duplicates.append(file.name)
            names.add(file.name)
            note = Note(key=uuid4().hex, file_id=file.id, filename=file.name)
            self.notes[note.key] = note
            added.append((note, file))
        self._pending_duplicates = pending
        return added

    def _is_outdated(self, file: DriveFile, now: datetime) -> bool:
        """Return True if the listing still shows a file as it was before a save."""
        until = self._outdated.get(file.id, {}).get(file.md5)
        return until is not None and now < until

    def set_saved(
        self, note: Note, file: DriveFile, data: bytes, replaced: str, now: datetime
    ) -> None:
        """Store what was just saved. `replaced` is the checksum from before."""
        outdated = self._outdated.setdefault(file.id, {})
        outdated[replaced] = now + LISTING_LAG
        note.file_id = file.id
        note.filename = file.name
        note.can_edit = file.can_edit
        note.missing_polls = 0
        note.removed_at = None
        self.set_content(note, file, data)
        assert note.md5 is not None
        outdated.pop(note.md5, None)

    def _forget_old(self, now: datetime) -> None:
        for file_id, checksums in list(self._outdated.items()):
            if all(until <= now for until in checksums.values()):
                del self._outdated[file_id]
        for note in list(self.notes.values()):
            if (
                note.removed_at is not None
                and now - datetime.fromisoformat(note.removed_at) >= KEEP_REMOVED
            ):
                del self.notes[note.key]

    @staticmethod
    def _set_problem(note: Note, file: DriveFile, md5: str, problem: str) -> None:
        note.md5 = md5
        note.modified = file.modified
        note.problem = problem
        note.problem_since = None

    def set_content(self, note: Note, file: DriveFile, data: bytes) -> None:
        """Store downloaded content."""
        # Hash the download itself: the file may have changed since the listing.
        md5 = checksum(data)
        if len(data) > MAX_NOTE_BYTES:
            self._set_problem(note, file, md5, PROBLEM_TOO_LARGE)
            return
        try:
            text = decode(data)
        except UnicodeDecodeError:
            self._set_problem(note, file, md5, PROBLEM_NOT_UTF8)
            return
        note.md5 = md5
        note.modified = file.modified
        note.text = text
        note.problem = note.problem_since = None

    def set_download_failed(self, note: Note, last_good: datetime) -> bool:
        """Keep the old text after a failed download. Return True the first time."""
        if note.problem == PROBLEM_DOWNLOAD:
            return False
        note.problem = PROBLEM_DOWNLOAD
        note.problem_since = last_good.isoformat()
        return True

    def views(
        self, unreachable: str | None, last_good: datetime | None
    ) -> dict[str, NoteView]:
        """Describe every note. `unreachable` says why Drive can't be read, if it can't."""
        return {
            key: _view(note, unreachable, last_good) for key, note in self.notes.items()
        }


def _view(note: Note, unreachable: str | None, last_good: datetime | None) -> NoteView:
    status, message, stale_since = STATUS_OK, None, None
    if note.removed_at is not None:
        status, message = STATUS_REMOVED, REMOVED_MESSAGE
    elif note.problem == PROBLEM_DOWNLOAD and note.text is not None:
        status = STATUS_STALE
        message = (
            f"{PROBLEM_MESSAGES[PROBLEM_DOWNLOAD]} Showing the last saved version."
        )
        if note.problem_since:
            stale_since = datetime.fromisoformat(note.problem_since)
    elif note.problem is not None:
        status, message = STATUS_ERROR, PROBLEM_MESSAGES[note.problem]
    elif unreachable is not None:
        status, stale_since = STATUS_STALE, last_good
        message = f"{unreachable} Showing the last saved version."

    if status == STATUS_REMOVED or note.text is None:
        content = message or ""
    else:
        content = note.text
    return NoteView(
        name=note.filename[: -len(".md")],
        filename=note.filename,
        modified=datetime.fromisoformat(note.modified) if note.modified else None,
        content=content,
        status=status,
        status_message=message,
        stale_since=stale_since,
        can_edit=note.can_edit and status == STATUS_OK,
    )
