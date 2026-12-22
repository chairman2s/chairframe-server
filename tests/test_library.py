import os

from fakes import add, make_config

from chairframe.library import scan


def test_folders_are_albums_and_loose_files_are_unsorted(tmp_path):
    c = make_config(tmp_path)
    add(c, "Christmas/tree.jpg")
    add(c, "Christmas/2024/snow.mp4")  # subfolders belong to the album
    add(c, "loose.webp")
    found = {sf.rel: sf.album for sf in scan(c.photos_dir)}
    assert found == {
        "Christmas/2024/snow.mp4": "Christmas",
        "Christmas/tree.jpg": "Christmas",
        "loose.webp": "Unsorted",
    }


def test_skips_hidden_nas_and_unknown_files(tmp_path):
    c = make_config(tmp_path)
    add(c, "A/ok.jpg")
    add(c, "A/.hidden.jpg")
    add(c, "A/._ok.jpg")  # macOS AppleDouble
    add(c, "A/@eaDir/ok.jpg")
    add(c, ".Trash-1000/x.jpg")
    add(c, "#recycle/y.jpg")
    add(c, "A/notes.txt")
    assert [sf.rel for sf in scan(c.photos_dir)] == ["A/ok.jpg"]


def test_does_not_follow_symlinks(tmp_path):
    c = make_config(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "x.jpg").write_bytes(b"x")
    (c.photos_dir / "Linked").symlink_to(outside)
    assert scan(c.photos_dir) == []


def test_missing_library_is_empty(tmp_path):
    assert scan(tmp_path / "nope") == []


def test_title_from_filename():
    from chairframe.models import SourceFile

    assert SourceFile("A/Snow_at_night.jpg", "A", 1, 1).title == "Snow at night"
    assert SourceFile("A/b.c.mp4", "A", 1, 1).title == "b.c"


def test_key_changes_with_the_file():
    from chairframe.models import SourceFile

    a = SourceFile("A/x.jpg", "A", 10, 1)
    assert a.key == SourceFile("A/x.jpg", "A", 10, 1).key
    assert a.key != SourceFile("A/x.jpg", "A", 11, 1).key
    assert a.key != SourceFile("A/x.jpg", "A", 10, 2).key
    assert len(a.key) == 20


def test_skips_names_that_are_not_utf8(tmp_path):
    c = make_config(tmp_path)
    add(c, "A/ok.jpg")
    (c.photos_dir / "A").joinpath(os.fsdecode(b"Fo\xe9.jpg")).write_bytes(b"x")  # Latin-1 from an old share
    found = scan(c.photos_dir)
    assert [sf.rel for sf in found] == ["A/ok.jpg"]
    assert found.complete  # skipped on purpose, not unreadable
