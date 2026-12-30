"""Clips whose colour tags Remotion cannot convert (gym29: 18 renders lost) reach it with the tags corrected, same pixels."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from pipeline import etiquetas_color, render
from pipeline.context import RunContext

ROOT = Path(__file__).resolve().parents[1]
COMPOSITOR = ROOT / "node_modules" / "@remotion" / "renderer" / "dist" / "compositor" / "compositor.js"


def clip(path, primaries, transfer, matrix):
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=0.3", "-vf",
                    f"setparams=color_primaries={primaries}:color_trc={transfer}:colorspace={matrix},format=yuv420p",
                    "-c:v", "libx264", "-preset", "ultrafast", "-color_primaries", primaries, "-color_trc", transfer,
                    "-colorspace", matrix, str(path)], check=True)
    return path


def pixels(path):
    return subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-f", "rawvideo", "-"], capture_output=True,
                          check=True).stdout


def remotion_reads(path):
    code = ("const {startCompositor}=require(process.argv[1]);(async()=>{const c=startCompositor({type:"
            "'StartLongRunningProcess',payload:{concurrency:1,maximum_frame_cache_size_in_bytes:1e8,verbose:false},"
            "logLevel:'error',indent:false,binariesDirectory:null,extraThreads:1});try{await c.executeCommand("
            "'ExtractFrame',{src:process.argv[2],original_src:'x',time:0,transparent:false,tone_mapped:true});"
            "console.log('LEIDO')}catch(e){console.log(e.message)}process.exit(0)})()")
    return "LEIDO" in subprocess.run(["node", "-e", code, str(COMPOSITOR), str(path)], capture_output=True, text=True,
                                     timeout=60).stdout


@pytest.mark.parametrize("found", [("bt2020", "bt2020-10", "unknown"), ("bt709", "linear", "unknown"),
                                   ("bt2020", "unknown", "unknown")])
def test_unreadable_tags_are_corrected_with_the_same_pixels(tmp_path, found):
    source, target = clip(tmp_path / "a.mp4", *found), tmp_path / "b.mp4"
    assert etiquetas_color.for_remotion(source, target)
    assert etiquetas_color.readable(*etiquetas_color.tags(target)[1:]) and pixels(source) == pixels(target)
    if COMPOSITOR.is_file():
        assert not remotion_reads(source) and remotion_reads(target)      # the very error of gym29, and without it


@pytest.mark.parametrize("found", [("bt709", "bt709", "bt709"), ("unknown", "unknown", "unknown"),
                                   ("bt2020", "smpte2084", "bt2020nc")])
def test_the_usual_clips_and_whole_hdr_are_left_alone(tmp_path, found):
    assert not etiquetas_color.for_remotion(clip(tmp_path / "a.mp4", *found), tmp_path / "b.mp4")
    assert not (tmp_path / "b.mp4").exists()


def test_hdr_stays_hdr_and_a_broken_file_goes_as_it_is(tmp_path):
    assert etiquetas_color.corrected("smpte2084", "unknown") == (9, 16, 9)
    (tmp_path / "x.mp4").write_bytes(b"no es un video")
    assert not etiquetas_color.for_remotion(tmp_path / "x.mp4", tmp_path / "b.mp4")


def test_every_remotion_job_gets_the_corrected_copy_and_the_original_stays(tmp_path, monkeypatch):
    (tmp_path / "config.yaml").write_text("{}\n")
    ctx = RunContext.create("v1", root=tmp_path)
    source = clip(ctx.work_dir / "media" / "s1.mp4", "bt709", "linear", "unknown")
    before = source.read_bytes()
    r = render.Renderer(ctx)
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    monkeypatch.setattr(r, "_shared_bundle", lambda: bundle)
    given = r._job_bundle({"media/s1.mp4"}, "A") / "public" / "media" / "s1.mp4"
    assert etiquetas_color.tags(given)[1:] == ("bt709", "bt709", "bt709") and source.read_bytes() == before
