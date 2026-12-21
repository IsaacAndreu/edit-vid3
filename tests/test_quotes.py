"""Real statements: find where the quoted sentence is said in a video's captions, and cut it in with subtitles."""

from pathlib import Path

from pipeline.quotes import best_match, parse_vtt, timed_words
from pipeline.schemas import Timeline

# YouTube's automatic captions repeat each line while the next one is typed in
VTT = """WEBVTT
Kind: captions
Language: en

00:01:10.000 --> 00:01:12.500
so we we have been very clear with

00:01:12.500 --> 00:01:12.510
so we we have been very clear with

00:01:12.510 --> 00:01:15.000
so we we have been very clear with
Boeing they are fully aware of the

00:01:15.000 --> 00:01:18.000
Boeing they are fully aware of the
damage it has caused Emirates and

00:01:18.000 --> 00:01:21.000
damage it has caused Emirates and
we expect them to fix it
"""


def test_rolling_captions_become_one_clean_transcript():
    text = " ".join(t for _, _, t in parse_vtt(VTT))
    assert text == "so we we have been very clear with Boeing they are fully aware of the damage it has caused Emirates and we expect them to fix it"


def test_the_quote_is_found_where_it_is_said():
    words = timed_words(parse_vtt(VTT))
    start, end, score, original = best_match(words, "Boeing is fully aware of the damage it has caused Emirates")
    assert 72.5 <= start <= 75.5 and 76 <= end <= 19.5 * 60 and score >= 0.7
    assert original.startswith("Boeing") and "Emirates" in original
    assert best_match(words, "The A380 was the best aircraft ever built by Airbus")[2] < 0.55


def test_a_statement_pauses_the_narration_and_carries_its_subtitles(tmp_path):
    from types import SimpleNamespace

    from pipeline.context import RunContext
    from pipeline.timeline import with_quotes

    ctx = RunContext.create("t", root=tmp_path, config={})
    shot = lambda i: {"id": f"s{i:03d}", "type": "broll", "from": i * 60, "durationInFrames": 60, "text": "x",  # noqa: E731
                      "media": {"src": "a.mp4", "kind": "video", "source": "youtube", "credit": "Fuente: X"}}
    timeline = Timeline.model_validate({"slug": "t", "title": "T", "fps": 30, "width": 1920, "height": 1080,
                                        "durationInFrames": 240, "shots": [shot(i) for i in range(4)], "groups": [],
                                        "audio": {"voice": "audio/voz.mp3", "speech": [(0, 230)]}})
    quote = SimpleNamespace(path=str(ctx.work_dir / "coldopen" / "q01.mp4"), afterSeconds=4.0, durationSeconds=6.0,
                            credit="Fuente: CNBC", width=1920, height=1080, speaker="Tim Clark", role="presidente de Emirates",
                            subtitles=[SimpleNamespace(text="Boeing es plenamente consciente", from_=0.3, to=3.0),
                                       SimpleNamespace(text="del daño que ha causado a Emirates", from_=3.0, to=5.8)])
    out = with_quotes(timeline, [quote], ctx, 30)
    clip = next(s for s in out.shots if s.coldOpen)
    assert clip.from_ == 120 and clip.durationInFrames == 180 and out.durationInFrames == 420
    group = next(g for g in out.groups if g.graphic and g.graphic["type"] == "quote")
    assert group.from_ == 120 and group.graphic["speaker"] == "Tim Clark"
    assert group.graphic["lines"][1] == {"text": "del daño que ha causado a Emirates", "from": 90, "to": 174}
    assert out.audio.voiceGaps == [(120, 180)]


def test_subtitle_files_do_not_replace_the_caption_cues_the_analysis_reads():
    import inspect

    from pipeline.sourcing.youtube import YouTubeSource

    assert "language" not in inspect.signature(YouTubeSource.captions).parameters      # analysis: list of cues
    assert "language" in inspect.signature(YouTubeSource.subtitle_file).parameters     # quotes: a .vtt file


def test_sound_passages_take_the_marked_shot_once_per_event_and_only_from_youtube():
    from types import SimpleNamespace as NS

    from pipeline.quotes import passage_plan

    def shot(i, event, sound, end=10.0):
        cover = NS(event=event, sound=sound, role="comentario", name="gol") if event else None
        return NS(id=i, coverage=cover, end=end)

    def sel(source="youtube", cid="yt:abc", start=30.0, end=33.0):
        return NS(status="selected", source=source, kind="video", start=start, end=end, candidateId=cid)

    shots = [shot("s1", "k1", False), shot("s2", "k1", True), shot("s3", "k1", True),
             shot("s4", "k2", True), shot("s5", "k3", True), shot("s6", None, True)]
    sels = {"s2": sel(), "s3": sel(), "s4": sel(source="pexels", cid="px:1"), "s5": sel(end=60.0), "s6": sel()}
    plan = passage_plan(shots, sels, replaced=set(), limit=3, longest=7.0)
    assert [p[0].id for p in plan] == ["s2", "s5"]          # k1 once, k2 not from YouTube, unmarked never
    assert plan[0][2] == 5.0 and plan[1][2] == 7.0           # the clip plus 2 s, capped at passage_seconds
    assert passage_plan(shots, sels, replaced={"s2"}, limit=1, longest=7.0)[0][0].id == "s3"


def _long_timeline():
    shot = lambda i: {"id": f"s{i:03d}", "type": "broll", "from": i * 60, "durationInFrames": 60, "text": "x",  # noqa: E731
                      "media": {"src": "a.mp4", "kind": "video", "source": "youtube", "credit": "Fuente: X"}}
    return Timeline.model_validate({"slug": "t", "title": "T", "fps": 30, "width": 1920, "height": 1080,
                                    "durationInFrames": 2400, "shots": [shot(i) for i in range(40)], "groups": [],
                                    "audio": {"voice": "voz.mp3", "speech": [(0, 2400)]}})


def test_a_statement_between_two_moments_goes_after_its_own_sentence():
    from pipeline.timeline import with_moments

    clip = lambda src, at: (src, at, 4.0, "Fuente: X", 1920, 1080)  # noqa: E731
    out = with_moments(_long_timeline(), [clip("m1", 20), clip("m2", 60)], 30)
    out = with_moments(out, [clip("q", 40)], 30)
    before = next(a for a, b in zip(out.shots, out.shots[1:]) if b.media.src == "q")
    assert before.id == "s019"                                                       # voice second 40, not 48
    assert out.audio.voiceGaps == [(600, 120), (1200, 120), (1800, 120)]             # in order: the voice stays in sync


def _quote(ctx, at, language, src="q.mp4"):
    from types import SimpleNamespace

    return SimpleNamespace(path=str(ctx.work_dir / src), afterSeconds=at, durationSeconds=4.0, credit="Fuente: X", width=1920,
                           height=1080, speaker="Ana", role=None, language=language,
                           subtitles=[SimpleNamespace(text="hola", from_=0.0, to=2.0)])


def test_only_another_language_is_subtitled_and_each_dub_decides_again(tmp_path):
    from pipeline.context import RunContext
    from pipeline.dub import quote_subtitles
    from pipeline.timeline import with_quotes

    ctx = RunContext.create("t", root=tmp_path, config={"align": {"language": "es"}})
    quotes = [_quote(ctx, 20, "en", "a.mp4"), _quote(ctx, 40, "es", "b.mp4"), _quote(ctx, 60, None, "c.mp4")]
    out = with_quotes(_long_timeline(), quotes, ctx, 30).model_dump(by_alias=True)
    shown = lambda t: [g["graphic"]["subtitled"] for g in t["groups"]]  # noqa: E731
    assert shown(out) == [True, False, True]                                         # not known: subtitled, to be safe
    quote_subtitles(out, "pt")
    assert shown(out) == [True, True, True]
    quote_subtitles(out, "en")
    assert shown(out) == [False, True, True]
    always = RunContext.create("t", root=tmp_path, config={"align": {"language": "es"}, "quotes": {"subtitles": "always"}})
    assert shown(with_quotes(_long_timeline(), quotes, always, 30).model_dump(by_alias=True)) == [True, True, True]


def test_with_a_panel_on_screen_it_waits_for_the_next_sentence(tmp_path):
    from pipeline.context import RunContext
    from pipeline.schemas import TimelineGroup
    from pipeline.timeline import with_quotes

    ctx = RunContext.create("t", root=tmp_path, config={})
    word = lambda t, a, b: {"text": t, "start": a, "end": b}  # noqa: E731
    ctx.write_json("words.json", {"words": [word("Uno.", 0, 40), word("Dos.", 40, 46), word("Tres.", 46, 70)]})
    timeline = _long_timeline()
    timeline.groups = [TimelineGroup.model_validate({"id": "g", "kind": "graphic", "from": 1100, "durationInFrames": 220,
                                                     "graphic": {"type": "chart"}})]
    out = with_quotes(timeline, [_quote(ctx, 40, "en")], ctx, 30)
    assert out.audio.voiceGaps == [(1380, 120)]


def test_the_middle_comes_first_and_a_testimony_fills_in(tmp_path, monkeypatch):
    import pipeline.apertura as apertura
    import pipeline.quotes as quotes
    from pipeline.context import RunContext

    ctx = RunContext.create("t", root=tmp_path, config={"quotes": {"count": 2}, "align": {"language": "es"}})
    ctx.write_json("words.json", {"words": [{"text": f"Frase{i}.", "start": i * 30, "end": i * 30 + 29} for i in range(10)]})

    def model(ctx, *, system, user, **_):
        if "documentalista" in system:
            assert "testimonio" in system and "Máximo 4" in system
            base = {"speaker": "Tim Clark", "language": "en", "search": "clark"}
            return {"quotes": [
                {**base, "kind": "cita", "sentence": 0, "said_original": "Boeing is fully aware of the damage it has caused Emirates"},
                {**base, "kind": "testimonio", "sentence": 5, "said_original": "", "about": "lo que espera de Boeing"},
                {**base, "kind": "cita", "sentence": 9, "said_original": "we have been very clear with Boeing"}]}
        if "montador" in system:
            return {"found": True, "start": 75.0, "end": 80.0}
        return {"lines": [f"ES {l}" for l in user.split("\n")]}

    class YouTube:
        def search(self, q):
            return [{"id": "aaaaaaaaaaa", "title": "Tim Clark interview", "channel": "CNBC", "duration": 300}]

        def info(self, vid):
            return {"language": "en-US"}

    monkeypatch.setattr(quotes, "complete_json", model)
    monkeypatch.setattr(apertura, "complete_json", model)
    monkeypatch.setattr(quotes, "transcript", lambda *a: timed_words(parse_vtt(VTT)))
    monkeypatch.setattr(quotes, "fetch", lambda yt, vid, a, length, target: {"duration": length, "width": 1920, "height": 1080})
    out = quotes.pick_quotes(ctx, YouTube(), tmp_path)
    assert [round(q["afterSeconds"]) for q in out] == [179, 29]                      # the middle one first; two at most
    assert out[0]["match"] is None and out[0]["language"] == "en" and 74 < out[0]["start"] < 75
    assert all(s["text"].startswith("ES ") for q in out for s in q["subtitles"])
    ctx.config["quotes"]["testimonies"] = False
    assert quotes.testimonies(ctx) is False
