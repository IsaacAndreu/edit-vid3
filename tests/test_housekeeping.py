"""A server's chores: peak RAM/CPU per stage and cleaning finished videos."""

import os
import time

from pipeline import housekeeping
from pipeline.context import RunContext


def test_the_sampler_reports_the_machines_peak_ram():
    with housekeeping.Sampler(every=0.05) as usage:
        time.sleep(0.3)
    fields = usage.fields()
    assert fields.get("ramPeakGb", 1) > 0


def test_cleanup_keeps_the_video_and_plans_and_drops_heavy_files(tmp_path):
    ctx = RunContext.create("v", root=tmp_path, config={"paths": {}, "cleanup": {"after_video": True, "cache_days": 1}})
    (ctx.work_dir / "render").mkdir(parents=True)
    (ctx.work_dir / "render" / "seg.mp4").write_bytes(b"x" * 100)
    (ctx.work_dir / "timeline.json").write_text("{}")
    housekeeping.after_video(ctx)                        # no final video yet: nothing goes
    assert (ctx.work_dir / "render").is_dir()
    ctx.out_dir.mkdir(parents=True)
    (ctx.out_dir / "video-final.mp4").write_bytes(b"v")
    housekeeping.after_video(ctx)
    assert not (ctx.work_dir / "render").exists() and (ctx.work_dir / "timeline.json").is_file()
    old = ctx.cache_dir / "videos" / "abc" / "full_hd.mp4"
    old.parent.mkdir(parents=True)
    old.write_bytes(b"x")
    os.utime(old, (time.time() - 3 * 86400,) * 2)
    fresh = ctx.cache_dir / "videos" / "abc" / "info.json"
    fresh.write_text("{}")
    meta = ctx.cache_dir / "videos" / "def" / "info.json"          # 10 days old: past cache_days, kept as metadata
    board = ctx.cache_dir / "videos" / "def" / "sb" / "000.jpg"
    clip = ctx.cache_dir / "videos" / "def" / "hd_1_4.mp4"
    board.parent.mkdir(parents=True)
    for path in (meta, board, clip):
        path.write_bytes(b"x")
        os.utime(path, (time.time() - 10 * 86400,) * 2)
    housekeeping.old_cache(ctx)
    assert not old.exists() and fresh.exists()
    assert meta.exists() and board.exists() and not clip.exists()


def test_uploaded_videos_lose_their_heavy_files_but_stay_done(tmp_path):
    import json
    import time

    import main
    from pipeline import housekeeping

    for slug in ("subido", "nuevo"):
        folder = tmp_path / "materiales" / slug
        folder.mkdir(parents=True)
        (folder / "guion.txt").write_text("x")
        (folder / "voz.mp3").write_bytes(b"x")
        out = tmp_path / "out" / slug
        (out / "shorts").mkdir(parents=True)
        (out / "video-final.mp4").write_bytes(b"0" * 1000)
        (out / "shorts" / "short-1.mp4").write_bytes(b"0" * 100)
        (out / "diagnostico.md").write_text("ok")
        (tmp_path / "work" / slug / "render").mkdir(parents=True)
        (tmp_path / "work" / slug / "render" / "seg.mp4").write_bytes(b"0" * 500)
    housekeeping.mark_published(tmp_path, "subido", "https://youtu.be/x")
    data = json.loads((tmp_path / "out" / "subido" / housekeeping.PUBLISHED).read_text())
    data["at"] = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - 8 * 86400))
    (tmp_path / "out" / "subido" / housekeeping.PUBLISHED).write_text(json.dumps(data))
    assert housekeeping.rotate_published(tmp_path, {}) == 0                     # not configured: never by surprise
    cfg = {"cleanup": {"published_days": 7, "min_free_gb": 0}}
    assert housekeeping.rotate_published(tmp_path, cfg) > 0
    out = tmp_path / "out" / "subido"
    assert (out / "video-final.mp4").exists() and not (out / "shorts" / "short-1.mp4").exists()   # kept for a compilation
    (tmp_path / "out" / "_compilaciones.json").write_text(json.dumps({"c1": {"videos": ["subido"]}}))
    assert housekeeping.rotate_published(tmp_path, cfg) > 0                      # compiled: now it goes
    out = tmp_path / "out" / "subido"
    assert not (out / "video-final.mp4").exists() and not (out / "shorts" / "short-1.mp4").exists()
    assert (out / "diagnostico.md").is_file() and (out / housekeeping.REMOVED).is_file()
    assert not (tmp_path / "work" / "subido" / "render").exists()
    assert (tmp_path / "out" / "nuevo" / "video-final.mp4").is_file()           # not uploaded: untouched
    assert main.pending_slugs(tmp_path) == []                                    # cleaned ≠ pending: never made again


def test_upload_found_on_the_channel_by_title():
    from pipeline import housekeeping

    assert housekeeping._same_title("Los Fallos De Gimnasia Que SORPRENDIERON Al Mundo",
                                    "Los fallos de gimnasia que sorprendieron al mundo 😱")
    assert not housekeeping._same_title("Los fallos de gimnasia", "La historia de Carlos Yulo")


def test_a_video_whose_out_folder_is_gone_can_still_be_marked_uploaded(tmp_path):
    import pytest

    (tmp_path / "materiales" / "pati9").mkdir(parents=True)
    (tmp_path / "materiales" / "pati9" / "guion.txt").write_text("x")
    assert housekeeping.mark_published(tmp_path, "pati9")["url"] == ""
    assert housekeeping.published(tmp_path, "pati9")
    with pytest.raises(FileNotFoundError):
        housekeeping.mark_published(tmp_path, "no-existe")


def test_finished_videos_never_uploaded_go_after_cleanup_unpublished_days(tmp_path):
    """29-11: 33 GB free of 519 and finished videos that nobody uploaded for weeks keep their final, clips and render.
    With cleanup.unpublished_days they lose the heavy files like an uploaded one; unset, nothing changes."""
    import json

    old, now = time.time() - 15 * 86400, time.time()

    def video(slug, final_at=None, work=True):
        (tmp_path / "materiales" / slug).mkdir(parents=True)
        (tmp_path / "materiales" / slug / "guion.txt").write_text("x")
        out = tmp_path / "out" / slug
        out.mkdir(parents=True)
        (out / "diagnostico.md").write_text("ok")
        if final_at:
            (out / "video-final.mp4").write_bytes(b"0" * 1000)
            os.utime(out / "video-final.mp4", (final_at, final_at))
        if work:
            (tmp_path / "work" / slug / "media").mkdir(parents=True)
            (tmp_path / "work" / slug / "media" / "s001.mp4").write_bytes(b"0" * 500)
        return out

    stale = video("olvidado", old)                  # finished 15 days ago, never uploaded
    fresh = video("reciente", now - 3 * 86400)      # finished 3 days ago
    half = video("a-medias")                         # no final (paused half way): never touched
    os.utime(tmp_path / "work" / "a-medias" / "media" / "s001.mp4", (old, old))
    gone = video("ya-limpio", old, work=False)      # cleaned before: its marker stays as it was
    (gone / housekeeping.REMOVED).write_text(json.dumps({"gb": 1}))

    assert housekeeping.rotate_published(tmp_path, {"cleanup": {"min_free_gb": 0}}) == 0     # unset: never
    assert (stale / "video-final.mp4").is_file()
    freed = housekeeping.rotate_published(tmp_path, {"cleanup": {"unpublished_days": 14, "min_free_gb": 0}})
    assert freed > 0
    assert not (stale / "video-final.mp4").exists() and not (tmp_path / "work" / "olvidado" / "media").exists()
    assert (stale / "diagnostico.md").is_file()
    assert "sin subir" in json.loads((stale / housekeeping.REMOVED).read_text())["why"]
    assert (fresh / "video-final.mp4").is_file() and (tmp_path / "work" / "reciente" / "media").is_dir()
    assert (tmp_path / "work" / "a-medias" / "media" / "s001.mp4").is_file() and not (half / housekeeping.REMOVED).exists()
    assert json.loads((gone / housekeeping.REMOVED).read_text()) == {"gb": 1}


def test_a_finished_dub_cleans_its_work_files_and_its_originals_when_every_language_is_done(tmp_path, monkeypatch):
    """29-11 server: 93 GB in work/*/render with cleanup.after_video on. A dubbed version (dub.of) went through
    dub.run and never through after_video: its render stayed, and so did its original's clips and audio, which
    after_video frees once every language is done."""
    import main
    from pipeline import dub

    cfg = {"paths": {}, "cleanup": {"after_video": True}, "dubbing": {"enabled": True, "languages": ["pt"]}}
    original = RunContext.create("gym1", root=tmp_path, config=cfg)
    for name in ("media", "audio", "render"):
        (original.work_dir / name).mkdir(parents=True)
        (original.work_dir / name / "x.mp4").write_bytes(b"0" * 100)
    (original.out_dir).mkdir(parents=True)
    (original.out_dir / "video-final.mp4").write_bytes(b"v")
    (tmp_path / "materiales" / "gym1").mkdir(parents=True)
    (tmp_path / "materiales" / "gym1-pt").mkdir(parents=True)
    ctx = RunContext.create("gym1-pt", root=tmp_path, config={**cfg, "dub": {"of": "gym1"}})
    monkeypatch.setattr("pipeline.doblaje.settings", lambda c: {"enabled": True, "languages": ["pt"]})
    monkeypatch.setattr(housekeeping, "is_done", lambda root, slug: (root / "out" / slug / "video-final.mp4").is_file())
    monkeypatch.setattr(RunContext, "create", classmethod(lambda cls, slug, **k: original if slug == "gym1" else ctx))

    def fake_dub(c):
        (c.work_dir / "render").mkdir(parents=True)
        (c.work_dir / "render" / "seg.mp4").write_bytes(b"0" * 100)
        c.out_dir.mkdir(parents=True, exist_ok=True)
        (c.out_dir / "video-final.mp4").write_bytes(b"v")

    monkeypatch.setattr(dub, "run", fake_dub)
    main._run_one(ctx, force=set(), until=None, review=False)
    assert (ctx.out_dir / "video-final.mp4").is_file() and not (ctx.work_dir / "render").exists()
    assert not (original.work_dir / "media").exists() and not (original.work_dir / "audio").exists()
