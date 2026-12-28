"""A shot without footage never repeats the clip right next to it, a clip is lent a bounded number of times over the
whole edit (not per pass), a longer donor lends its other seconds, and QA adds up a run of the same file."""

from __future__ import annotations

from pipeline.schemas import TimelineShot
from pipeline.timeline import fill_empty_shots


def _shot(i, src=None, frames=90):
    return TimelineShot.model_validate({
        "id": f"s{i:03d}", "type": "broll", "from": i * 90, "durationInFrames": frames, "text": "una frase cualquiera",
        "media": {"src": src, "kind": "video", "source": "youtube", "credit": "Fuente: X"} if src else None})


def _passes(shots):
    """The three passes of build_timeline: 2 uses, then 5, then 6."""
    fill_empty_shots(shots, [], 30)
    fill_empty_shots(shots, [], 30, max_uses=5, words=False)
    fill_empty_shots(shots, [], 30, max_uses=6, words=False, partial=True)


def test_one_clip_and_ten_gaps_never_shows_the_same_file_twice_in_a_row():
    shots = [_shot(0, "media/a.mp4")] + [_shot(i) for i in range(1, 11)]
    _passes(shots)
    srcs = [s.media.src if s.media else None for s in shots]
    assert all(not (a and a == b) for a, b in zip(srcs, srcs[1:])), srcs
    assert srcs.count("media/a.mp4") <= 7                      # 1 + at most 6 lent over the three passes


def test_the_uses_of_a_clip_add_up_over_the_passes():
    shots = [_shot(0, "media/a.mp4"), _shot(1, "media/b.mp4")] + [_shot(i) for i in range(2, 30)]
    _passes(shots)
    srcs = [s.media.src for s in shots if s.media]
    assert srcs.count("media/a.mp4") <= 7 and srcs.count("media/b.mp4") <= 7


def test_a_longer_donor_lends_its_other_seconds():
    # donor shows 6 s of its 6 s file … a 3 s gap two shots away gets its LAST 3 s, not the same first 3 s
    shots = [_shot(0, "media/a.mp4", frames=180), _shot(1, "media/b.mp4"), _shot(2, frames=90)]
    shots[1] = shots[1].model_copy(update={"from_": 180})
    shots[2] = shots[2].model_copy(update={"from_": 270})
    fill_empty_shots(shots, [], 30)
    lent = shots[2].media
    assert lent is not None and lent.src == "media/a.mp4" and lent.start == 3.0


def test_qa_adds_up_a_run_of_the_same_file():
    from pipeline.qa import same_file_runs

    shots = [_shot(0, "media/a.mp4", frames=360), _shot(1, "media/a.mp4", frames=270), _shot(2, "media/b.mp4")]
    shots[1] = shots[1].model_copy(update={"from_": 360})
    shots[2] = shots[2].model_copy(update={"from_": 630})
    runs = same_file_runs(shots, 30)
    assert runs == [("media/a.mp4", "s000", "s001", 21.0)]


def test_a_file_shorter_than_its_shot_lends_only_what_it_has():
    """28-12: s014 «pide 4.00 s de un clip de 2.17 s» blocked the render on every retry and paused the queue."""

    from pipeline.timeline import limit_text, past_the_end

    def edit(gap):
        shots = [_shot(0, "media/a.mp4", frames=120), _shot(1, "media/b.mp4"), _shot(2, frames=gap)]
        shots[1] = shots[1].model_copy(update={"from_": 120})
        shots[2] = shots[2].model_copy(update={"from_": 210})
        return shots

    lengths = {"media/a.mp4": 2.17, "media/b.mp4": 3.0}
    before = edit(60)
    fill_empty_shots(before, [], 30)
    assert past_the_end(before[2], 2.17, 30)                       # the bug: seconds 2.0-4.0 of a 2.17 s file
    after = edit(60)
    fill_empty_shots(after, [], 30, lengths=lengths)
    assert after[2].media.src == "media/a.mp4" and not past_the_end(after[2], 2.17, 30)
    long_gap = edit(120)                                           # 2.17 s cannot fill 4 s at 0.6x or faster
    fill_empty_shots(long_gap, [], 30, lengths=lengths)
    assert long_gap[2].media is None
    limit_text(long_gap, [], 30, {}, {}, share=0.0, hook_seconds=0, lengths=lengths)
    assert long_gap[2].media is None or long_gap[2].media.src != "media/a.mp4"


def test_an_edit_that_asks_past_the_end_of_a_clip_is_made_again(tmp_path):
    import subprocess

    from pipeline import timeline as tl
    from pipeline.schemas import Timeline, TimelineAudio

    class Ctx:
        work_dir = tmp_path
        shots: list = []

        def read_json(self, _name):
            return Timeline(slug="v", title="t", fps=30, width=1920, height=1080, durationInFrames=60, shots=self.shots,
                            groups=[], labels=[], audio=TimelineAudio(voice="audio/voz.mp3", music=None, musicVolume=0.2,
                                                                      duckedVolume=0.1, speech=[], sfx=[]),
                            locale=tl.locale_for("es")).model_dump(by_alias=True)

    (tmp_path / "media").mkdir()
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=red:s=64x36:r=30:d=2.17",
                    str(tmp_path / "media" / "a.mp4")], check=True)
    ctx = Ctx()
    shot = _shot(0, "media/a.mp4", frames=60)
    ctx.shots = [shot]
    assert tl.validate(ctx)
    ctx.shots = [shot.model_copy(update={"media": shot.media.model_copy(update={"start": 2.0})})]
    assert not tl.validate(ctx)
