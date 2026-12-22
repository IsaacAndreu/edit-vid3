"""Key cuts by context, the build-up of a reveal, sounds that vary and music that never starts the same track again."""

from pathlib import Path

import numpy as np

from pipeline import sfx_synth, timeline as tl
from pipeline.render import DROP_FLOOR, LIFT, music_drops
from pipeline.schemas import Timeline, TimelineGroup, TimelineSfx


def _timeline(shots, groups=()):
    return Timeline.model_validate({
        "slug": "v", "title": "V", "fps": 30, "width": 1920, "height": 1080,
        "durationInFrames": shots[-1]["from"] + shots[-1]["durationInFrames"], "shots": shots, "groups": list(groups),
        "audio": {"voice": "voz.mp3"}})


def _shot(i, kind="video", **extra):
    return {"id": f"s{i}", "type": "broll", "from": i * 90, "durationInFrames": 90, "text": "",
            "media": {"src": f"m{i}.mp4", "kind": kind, "source": "youtube", "credit": "Fuente: x"}, **extra}


def test_each_cut_moves_for_what_changes_there():
    shots = [_shot(0), _shot(1), _shot(2), _shot(3), _shot(4, "image"), _shot(5), _shot(6), _shot(7), _shot(8)]
    graphic = {"id": "g", "kind": "graphic", "from": 180, "durationInFrames": 90, "graphic": {"type": "chart"}}
    out = tl.key_cuts(_timeline(shots, [graphic]), [90 * i for i in range(1, 9)], hook_seconds=4)
    assert [t.kind for t in out] == ["punch", "zoom", "pull", "flash", "whip", "whip", "whip", "whip"]
    assert [t.dir for t in out[4:]] == ["right", "left", "up", "right"]
    assert all(t.from_ + t.durationInFrames // 2 == 90 * (i + 1) for i, t in enumerate(out))      # centred on its cut


def test_the_original_sound_comes_in_from_black():
    out = tl.key_cuts(_timeline([_shot(0), _shot(1, coldOpen=True), _shot(2)]), [90, 180])
    assert [t.kind for t in out] == ["black", "whip"]


def _group(at, kind="graphic", graphic="kinetic"):
    return TimelineGroup.model_validate({"id": f"g{at}", "kind": kind, "from": at, "durationInFrames": 120, "graphic": {"type": graphic}})


def test_reveals_are_few_spaced_and_the_big_figures_first():
    groups = [_group(60), _group(3000), _group(3600, graphic="score"), _group(9000), _group(9300)]
    cues = [("impact", g.from_ + 20) for g in groups] + [("pop", 5000)]
    out = tl.reveals(cues, groups, 30, 2, 60)
    assert out == [3020, 9320]                              # not the opening's, not two close together
    assert tl.reveals(cues, groups, 30, 0, 60) == []
    assert tl.reveals([("pop", 5000)], groups, 30, 4, 60) == []


def test_sounds_climb_take_turns_and_the_reveal_has_its_own():
    volumes = {"pop": 0.25, "impact": 0.2, "reveal": 0.3, "riser": 0.1}
    cues = [("pop", 10), ("pop", 15), ("pop", 20), ("pop", 300), ("impact", 400), ("impact", 500), ("impact", 600)]
    out = tl.cue_sounds(cues, ["p0", "p1"], ["i0", "i1"], [500], "hit", "riser", volumes, 48)
    assert [(s.src, s.from_) for s in out] == [("p0", 10), ("p1", 15), ("p1", 20), ("p0", 300), ("i0", 400),
                                              ("riser", 452), ("hit", 500), ("i1", 600)]
    assert out[0].volume > out[1].volume > out[2].volume and out[3].volume == 0.25


def test_the_music_goes_out_before_the_hit_and_comes_back_stronger():
    assert music_drops([{"src": "audio/pop.mp3", "from": 30}], 30, 300) is None
    gain = music_drops([{"src": f"audio/{tl.REVEAL_HIT}.wav", "from": 150}], 30, 600)
    assert gain[3000] == 1 and gain[4900] == DROP_FLOOR and abs(gain[5000] - LIFT) < 0.01 and gain[-1] == 1
    assert np.all(np.diff(gain[5000:8000]) <= 0)            # it settles, never jumps


def test_a_long_chapter_goes_on_with_another_track_on_a_cut():
    part = {"src": "a", "from": 0, "durationInFrames": 30 * 200, "mood": "intriga"}
    out = tl.relay([part], {"intriga": ["a", "b"]}, {"a": 100, "b": 150}, [0, 2700, 2820, 2900, 5000], 30)
    assert [(p["src"], p["from"], p["durationInFrames"]) for p in out] == [("a", 0, 2820), ("b", 2820, 3180)]
    assert tl.relay([part], {"intriga": ["a"]}, {"a": 100}, [0, 2700], 30) == [part]              # a single track: it loops
    assert tl.relay([{**part, "durationInFrames": 2900}], {"intriga": ["a", "b"]}, {"a": 100, "b": 9}, [0, 2700], 30)[0]["src"] == "a"


def test_a_shifted_sound_keeps_its_name_and_changes_its_pitch(tmp_path):
    source = tmp_path / "impact-x.wav"
    sfx_synth.write(source, sfx_synth._sine(440, 1.0))
    up = sfx_synth.shifted(tmp_path, source, 12)
    assert "impact" in up.name and sfx_synth.shifted(tmp_path, source, 0) == source
    import wave

    with wave.open(str(up)) as w:
        x = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(float)[:16384]
        assert w.getframerate() == sfx_synth.SR
    assert abs(np.argmax(np.abs(np.fft.rfft(x))) * sfx_synth.SR / 16384 - 880) < 6


def test_whooshes_vary(tmp_path):
    source = tmp_path / "whoosh-a.wav"
    sfx_synth.write(source, sfx_synth._sine(440, 0.2))
    files = [TimelineSfx.model_validate({"src": "audio/whoosh-a.wav", "from": i * 100, "volume": 0.2}) for i in range(3)]
    out = tl.varied(files, {"audio/whoosh-a.wav": source}, tmp_path, lambda p: f"audio/{Path(p).name}")
    assert len({s.src for s in out}) == 3 and all("whoosh" in s.src for s in out)


def test_the_render_mixes_the_silence_before_a_reveal(tmp_path):
    from pipeline.context import RunContext
    from pipeline.render import Renderer

    ctx = RunContext.create("v", root=tmp_path, config={})
    for name, x in (("voz", np.zeros(sfx_synth.SR * 10)), ("musica", sfx_synth._sine(300, 10.0) * 0.5),
                    (tl.REVEAL_HIT, sfx_synth.reveal_hit())):
        sfx_synth.write(ctx.work_dir / f"{name}.wav", x)
    timeline = {"durationInFrames": 300, "audio": {
        "voice": "voz.wav", "music": "musica.wav", "musicVolume": 0.2, "duckedVolume": 0.05,
        "sfx": [{"src": f"{tl.REVEAL_HIT}.wav", "from": 150, "volume": 0.3}]}}
    out = Renderer(ctx).audio(timeline, "music")
    import subprocess

    y = np.frombuffer(subprocess.run(["ffmpeg", "-v", "error", "-i", str(out), "-ac", "1", "-f", "f32le", "-"],
                                     capture_output=True, check=True).stdout, np.float32)
    level = lambda a, b: float(np.sqrt((y[int(a * 48000):int(b * 48000)] ** 2).mean()))  # noqa: E731
    assert level(4, 4.9) < 0.1 * level(2, 3) and level(5, 5.4) > 1.4 * level(2, 3)
