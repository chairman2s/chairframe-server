import os

import pytest
from fakes import Clock, FakeRender, add, fake_check, fake_probe, make_config

from chairframe.catalog import CACHE_GRACE_SECONDS, Catalog, Status
from chairframe.models import RejectReason


def make(tmp_path, **kw):
    c = make_config(tmp_path)
    render = FakeRender()
    clock = Clock()
    cat = Catalog(c, probe=fake_probe, check=fake_check, render=render, clock=clock, **kw)
    return c, cat, render, clock


def by_rel(cat):
    return {e.source.rel: e for e in cat.entries()}


def test_new_files_wait_then_become_ready(tmp_path):
    c, cat, _, _ = make(tmp_path)
    add(c, "A/one.jpg")
    add(c, "A/two_vid.mp4")
    cat.rescan()
    assert {e.status for e in cat.entries()} == {Status.WAITING}
    cat.run_pending()
    es = by_rel(cat)
    assert es["A/one.jpg"].status is Status.READY
    assert es["A/two_vid.mp4"].rendition.poster
    assert cat.albums() == ["A"]


def test_rejections_with_reasons(tmp_path):
    c, cat, render, _ = make(tmp_path)
    add(c, "A/square.jpg")
    add(c, "A/long.mp4")
    add(c, "A/bad.jpg")
    add(c, "A/huge.mp4")
    cat.rescan()
    cat.run_pending()
    es = by_rel(cat)
    assert es["A/square.jpg"].rejection.reason is RejectReason.SQUARE
    assert es["A/long.mp4"].rejection.reason is RejectReason.TOO_LONG
    assert es["A/bad.jpg"].rejection.reason is RejectReason.UNREADABLE
    huge = es["A/huge.mp4"]
    assert huge.rejection.reason is RejectReason.TOO_LONG and "MB" in huge.rejection.detail
    assert not list((c.cache_dir / "vid").iterdir())  # the oversized rendition is deleted
    assert render.calls == ["huge.mp4"]  # long and square files are never rendered


def test_pictures_are_made_before_videos(tmp_path):
    c, cat, render, _ = make(tmp_path)
    add(c, "A/a_vid.mp4")
    add(c, "A/b.jpg")
    add(c, "A/c_vid.mov")
    add(c, "A/d.png")
    cat.rescan()
    cat.run_pending()
    assert render.calls == ["b.jpg", "d.png", "a_vid.mp4", "c_vid.mov"]


def test_unexpected_errors_reject_one_file_only(tmp_path):
    c = make_config(tmp_path)

    def boom(src, *a, **k):
        if src.name == "x.jpg":
            raise RuntimeError("kaputt")
        return FakeRender()(src, *a, **k)

    cat = Catalog(c, probe=fake_probe, check=fake_check, render=boom)
    add(c, "A/x.jpg")
    add(c, "A/y.jpg")
    cat.rescan()
    cat.run_pending()
    es = by_rel(cat)
    assert es["A/x.jpg"].status is Status.REJECTED and "kaputt" in es["A/x.jpg"].rejection.detail
    assert es["A/y.jpg"].status is Status.READY


def test_removed_and_changed_files(tmp_path):
    c, cat, _, _clock = make(tmp_path)
    p = add(c, "A/x.jpg")
    add(c, "A/y.jpg")
    cat.rescan()
    cat.run_pending()
    old_key = by_rel(cat)["A/x.jpg"].key
    v = cat.version
    (c.photos_dir / "A/y.jpg").unlink()
    p.write_bytes(b"changed!")
    os.utime(p, ns=(1, 1))
    cat.rescan()
    assert cat.version > v
    es = by_rel(cat)
    assert set(es) == {"A/x.jpg"}
    assert es["A/x.jpg"].key != old_key and es["A/x.jpg"].status is Status.WAITING


def test_cache_is_cleaned_after_a_grace_period(tmp_path):
    c, cat, _, clock = make(tmp_path)
    add(c, "A/x.jpg")
    add(c, "A/keep.jpg")
    cat.rescan()
    cat.run_pending()
    key = by_rel(cat)["A/x.jpg"].key
    (c.photos_dir / "A/x.jpg").unlink()
    cat.rescan()
    assert (c.cache_dir / "img" / f"{key}.jpg").exists()  # the frame may still be fetching it
    clock.advance(CACHE_GRACE_SECONDS + 1)
    cat.rescan()
    assert not (c.cache_dir / "img" / f"{key}.jpg").exists()
    assert len(list((c.cache_dir / "img").iterdir())) == 1


def test_missing_library_keeps_the_catalog(tmp_path):
    c, cat, _, _ = make(tmp_path)
    add(c, "A/x.jpg")
    cat.rescan()
    cat.run_pending()
    (c.photos_dir / "A/x.jpg").unlink()
    (c.photos_dir / "A").rmdir()
    c.photos_dir.rmdir()  # an unmounted volume must not wipe everything
    cat.rescan()
    assert len(cat.entries()) == 1


def test_save_and_load(tmp_path):
    c, cat, render, _ = make(tmp_path)
    add(c, "A/x.jpg")
    add(c, "A/square.jpg")
    add(c, "A/gone.jpg")
    cat.rescan()
    cat.run_pending()
    gone_key = by_rel(cat)["A/gone.jpg"].key
    (c.cache_dir / "img" / f"{gone_key}.jpg").unlink()  # its rendition vanished
    cat.save()

    cat2 = Catalog(c, probe=fake_probe, check=fake_check, render=render)
    cat2.load()
    es = by_rel(cat2)
    assert set(es) == {"A/x.jpg", "A/square.jpg"}  # ready at once, without a scan
    assert es["A/square.jpg"].status is Status.REJECTED
    render.calls.clear()
    cat2.rescan()
    cat2.run_pending()
    assert render.calls == ["gone.jpg"]  # only the one without a rendition is made again


def test_rescan_reports_when_busy(tmp_path):
    _c, cat, _, _ = make(tmp_path)
    with cat._scan_lock:
        assert cat.rescan() is False
        assert cat.request_rescan() is False
    assert cat.request_rescan() is True


def test_work_status(tmp_path):
    c, cat, _, _ = make(tmp_path)
    add(c, "A/x.jpg")
    add(c, "A/y.jpg")
    cat.rescan()
    assert cat.work() == (None, 2)
    cat.run_pending()
    assert cat.work() == (None, 0)


def test_background_threads_make_renditions(tmp_path):
    import time

    c, cat, _, _ = make(tmp_path)
    add(c, "A/x.jpg")
    cat.start()
    try:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not any(e.status is Status.READY for e in cat.entries()):
            time.sleep(0.02)
    finally:
        cat.stop()
    assert [e.status for e in cat.entries()] == [Status.READY]
    assert (c.data_dir / "catalog.json").exists()


def test_temporary_failures_are_retried_then_rejected(tmp_path):
    from chairframe.catalog import MAX_ATTEMPTS

    c = make_config(tmp_path)
    attempts = []

    def flaky(path):
        attempts.append(path.name)
        if path.name == "busy.jpg" and len(attempts) == 1:
            raise OSError("Resource temporarily unavailable")
        if path.name == "never.jpg":
            raise OSError("Input/output error")
        return fake_probe(path)

    cat = Catalog(c, probe=flaky, check=fake_check, render=FakeRender())
    add(c, "A/busy.jpg")
    cat.rescan()
    cat.run_pending()
    assert by_rel(cat)["A/busy.jpg"].status is Status.WAITING  # not rejected for a hiccup
    cat.rescan()
    cat.run_pending()
    assert by_rel(cat)["A/busy.jpg"].status is Status.READY

    add(c, "A/never.jpg")
    for _ in range(MAX_ATTEMPTS):
        cat.rescan()
        cat.run_pending()
    e = by_rel(cat)["A/never.jpg"]
    assert e.status is Status.REJECTED and "Input/output error" in e.rejection.detail


def test_an_empty_library_removes_nothing(tmp_path):
    c, cat, _, _ = make(tmp_path)
    add(c, "A/x.jpg")
    cat.rescan()
    cat.run_pending()
    (c.photos_dir / "A/x.jpg").unlink()
    (c.photos_dir / "A").rmdir()  # the folder is there, but empty: a share that is not mounted
    cat.rescan()
    assert [e.status for e in cat.entries()] == [Status.READY]


def test_an_unreadable_folder_removes_nothing(tmp_path, monkeypatch):
    c, cat, _, _ = make(tmp_path)
    add(c, "A/x.jpg")
    add(c, "B/y.jpg")
    cat.rescan()
    cat.run_pending()
    real = os.scandir

    def scandir(path):
        if str(path).endswith("/B"):
            raise PermissionError("no access")
        return real(path)

    monkeypatch.setattr(os, "scandir", scandir)
    add(c, "A/new.jpg")
    cat.rescan()
    assert set(by_rel(cat)) == {"A/x.jpg", "B/y.jpg", "A/new.jpg"}  # B is out of reach, not gone
    assert cat.albums() == ["A", "B"]


def test_render_temp_files_are_not_cleaned_while_rendering(tmp_path):
    c, cat, _, clock = make(tmp_path)
    add(c, "A/x.jpg")
    cat.rescan()
    cat.run_pending()
    tmp = c.cache_dir / "vid" / ".0123456789abcdef0123.ab12.tmp.mp4"
    tmp.parent.mkdir(exist_ok=True)
    tmp.write_bytes(b"half")
    for _ in range(2):
        cat.rescan()
        clock.advance(CACHE_GRACE_SECONDS + 1)
    assert tmp.exists()
    Catalog(c, probe=fake_probe, check=fake_check).load()  # at startup nothing renders: leftovers go
    assert not tmp.exists()


def test_renditions_of_an_older_recipe_are_made_again(tmp_path, monkeypatch):
    from chairframe import models

    c, cat, render, _ = make(tmp_path)
    add(c, "A/x.jpg")
    cat.rescan()
    cat.run_pending()
    cat.save()
    monkeypatch.setattr(models, "RECIPE_VERSION", models.RECIPE_VERSION + 1)
    cat2 = Catalog(c, probe=fake_probe, check=fake_check, render=render)
    cat2.load()
    assert cat2.entries() == []
    render.calls.clear()
    cat2.rescan()
    cat2.run_pending()
    assert render.calls == ["x.jpg"]


def test_a_failed_save_is_tried_again(tmp_path, monkeypatch):
    c, cat, _, _ = make(tmp_path)
    add(c, "A/x.jpg")
    cat.rescan()
    cat.run_pending()

    def full(*_):
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", full)
    with pytest.raises(OSError):
        cat.save()
    assert cat._dirty
