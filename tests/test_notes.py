"""The note rules, without Home Assistant."""

from datetime import UTC, datetime, timedelta
from hashlib import md5

import pytest

from custom_components.drive_notes.api import DriveFile
from custom_components.drive_notes.notes import NoteBook, is_note

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


def file(
    file_id, name="Menu.md", data=b"text", modified="2026-01-01T08:00:00Z", size=None
):
    return DriveFile(
        id=file_id,
        name=name,
        md5=md5(data).hexdigest(),
        size=len(data) if size is None else size,
        modified=modified,
        can_edit=True,
    )


def sync(book, *files, data=b"text", now=NOW):
    """One poll in which every download works."""
    changes = book.update(list(files), now)
    for note, changed in changes.download:
        book.set_content(note, changed, data)
    return changes


def only(book):
    (note,) = book.notes.values()
    return note


def view(book, unreachable=None):
    (result,) = book.views(unreachable, NOW).values()
    return result


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Weekly Menu.md", True),
        ("LOUD.MD", True),
        ("Menu.txt", False),
        ("Menu.md.tmp", False),
        ("Menu", False),
        (".hidden.md", False),
        ("_draft.md", False),
        ("README.md", False),
        ("CLAUDE.md", False),
        ("claude.MD", False),
    ],
)
def test_which_files_count(name, expected):
    assert is_note(name) is expected


def test_downloads_only_changes():
    book = NoteBook()
    assert len(sync(book, file("a")).download) == 1
    assert not sync(book, file("a")).download
    assert len(sync(book, file("a", data=b"new"), data=b"new").download) == 1
    assert only(book).text == "new"


def test_rename_keeps_the_note():
    book = NoteBook()
    sync(book, file("a"))
    key = only(book).key
    assert not sync(book, file("a", name="Dinner.md")).download
    assert only(book).key == key
    assert view(book).name == "Dinner"


def test_replaced_file_keeps_the_note():
    book = NoteBook()
    sync(book, file("a"))
    key = only(book).key
    changes = sync(book, file("b", data=b"new"), data=b"new")
    assert only(book).key == key
    assert only(book).file_id == "b"
    assert only(book).text == "new"
    assert not changes.new_duplicates


def test_replacement_seen_beside_the_old_file_for_one_poll():
    book = NoteBook()
    sync(book, file("a"))
    key = only(book).key
    sync(book, file("a"), file("b"))
    assert only(book).file_id == "a"
    sync(book, file("b"))
    assert (only(book).key, only(book).file_id) == (key, "b")


def test_editor_backup_by_rename_keeps_the_note():
    """The old file becomes a backup that is not a note; a new file takes its name."""
    book = NoteBook()
    sync(book, file("a"))
    key = only(book).key
    sync(book, file("a", name="Menu.md~"), file("b"))
    assert (only(book).key, only(book).file_id) == (key, "b")


def test_lasting_duplicate_becomes_its_own_note_with_one_warning():
    book = NoteBook()
    sync(book, file("a"))
    assert not sync(book, file("a"), file("b")).new_duplicates
    assert sync(book, file("a"), file("b")).new_duplicates == ["Menu.md"]
    assert len(book.notes) == 2
    assert not sync(book, file("a"), file("b")).new_duplicates


def test_duplicate_must_be_seen_in_polls_in_a_row():
    book = NoteBook()
    sync(book, file("a"))
    sync(book, file("a"), file("b"))
    sync(book, file("a"))
    sync(book, file("a"), file("b"))
    assert len(book.notes) == 1


def test_removed_after_two_polls_and_returns():
    book = NoteBook()
    sync(book, file("a"))
    key = only(book).key
    sync(book)
    assert view(book).status == "ok"
    sync(book)
    assert view(book).status == "removed"
    assert "removed" in view(book).content
    assert not view(book).can_edit
    # A file made again under the old name has a new ID.
    sync(book, file("b"))
    assert only(book).key == key
    assert (view(book).status, view(book).content) == ("ok", "text")


def test_one_missed_poll_is_forgotten():
    book = NoteBook()
    sync(book, file("a"))
    for _ in range(3):
        sync(book)
        sync(book, file("a"))
    assert view(book).status == "ok"


def test_removed_note_is_dropped_after_seven_days():
    book = NoteBook()
    sync(book, file("a"))
    sync(book)
    sync(book)
    sync(book, now=NOW + timedelta(days=6, hours=23))
    assert len(book.notes) == 1
    sync(book, now=NOW + timedelta(days=7))
    assert not book.notes


def test_folder_check_only_when_needed():
    book = NoteBook()
    assert book.needs_folder_check([])
    sync(book, file("a"), file("b", name="Other.md"))
    assert not book.needs_folder_check([file("a"), file("b", name="Other.md")])
    assert book.needs_folder_check([file("a")])
    sync(book, file("a"))
    sync(book, file("a"))
    assert not book.needs_folder_check([file("a")])


def test_large_file_is_not_downloaded_and_keeps_old_text():
    book = NoteBook()
    assert not sync(book, file("a", size=64 * 1024 + 1)).download
    assert view(book).status == "error"
    assert "64 KB" in view(book).content
    sync(book, file("a", data=b"small"), data=b"small")
    assert (view(book).status, view(book).content) == ("ok", "small")
    sync(book, file("a", data=b"big", size=64 * 1024 + 1))
    assert (view(book).status, view(book).content) == ("error", "small")


def test_exactly_64_kb_is_allowed():
    data = b"x" * 64 * 1024
    book = NoteBook()
    sync(book, file("a", data=data), data=data)
    assert view(book).status == "ok"


def test_invalid_utf8():
    book = NoteBook()
    sync(book, file("a", data=b"\xff\xfe"), data=b"\xff\xfe")
    assert view(book).status == "error"
    assert "UTF-8" in view(book).content
    assert not sync(book, file("a", data=b"\xff\xfe")).download


def test_byte_order_mark_is_dropped():
    book = NoteBook()
    sync(book, file("a", data=b"\xef\xbb\xbfhi"), data=b"\xef\xbb\xbfhi")
    assert view(book).content == "hi"


def test_unreachable_is_stale_but_removed_stays_removed():
    book = NoteBook()
    sync(book, file("a"))
    stale = view(book, "No network.")
    assert (stale.status, stale.content, stale.stale_since) == ("stale", "text", NOW)
    assert not stale.can_edit
    sync(book)
    sync(book)
    assert view(book, "No network.").status == "removed"


def test_saved_notes_load_again():
    book = NoteBook()
    sync(book, file("a"))
    saved = book.as_list()
    assert NoteBook([{**saved[0], "from_a_newer_version": 1}]).as_list() == saved
