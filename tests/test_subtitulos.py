"""pipeline/subtitulos.py: trozos de la voz como subtítulos y su archivo de libass."""

from pipeline import subtitulos


def words(text, step=0.3):
    return [{"text": t, "start": 0.3 + step * i, "end": 0.55 + step * i} for i, t in enumerate(text.split())]


def test_phrases_split_at_punctuation_and_long_ones_into_even_pieces():
    cues = subtitulos.cues(words("Tras ser sentenciado, los agentes lograron someter al agresor en la sala del tribunal."),
                           lambda t: round(t * 30), 30)
    assert [c["text"] for c in cues] == ["Tras ser sentenciado,", "los agentes lograron someter al agresor",
                                         "en la sala del tribunal."]
    assert all(a["from"] + a["durationInFrames"] <= b["from"] for a, b in zip(cues, cues[1:]))


def test_no_subtitles_over_a_question_panel_and_the_key_word_is_marked():
    w = words("Uno dos tres. Cuatro cinco seis.")
    cues = subtitulos.cues(w, lambda t: round(t * 30), 30, blocked=[(0, 30)])
    assert [c["text"] for c in cues] == ["Cuatro cinco seis."]
    text = subtitulos.ass([{"from": 0, "durationInFrames": 30, "text": "murieron 2.000 personas"}], 30, 1920, 1080)
    assert "{\\c&H00D4FF&}2.000{\\c&HFFFFFF&}" in text and "Style: Sub," in text


def test_a_subtitle_that_repeats_the_board_or_the_chapter_title_is_dropped():
    """newideas 8:40: voice, board «SECRETO 11: TIENE TDAH Y NO LO ESCONDE» and the subtitle saying it at once."""

    w = words("Secreto once. Tiene TDAH y no lo esconde. Y entrena cada día.", step=0.4)
    shown = [(0, 120, "SECRETO 11"), (0, 200, "TIENE TDAH Y NO LO ESCONDE")]
    cues = subtitulos.cues(w, lambda t: round(t * 30), 30, shown=shown)
    texts = [c["text"] for c in cues]
    assert "Tiene TDAH y no lo esconde." not in texts and "Y entrena cada día." in texts
    assert "Secreto once." in texts           # «once» is not «11»: the title words only half match, it stays
    assert subtitulos.repeats("Secreto 11", "SECRETO 11") and not subtitulos.repeats("Y entrena cada día", "TDAH")


def test_the_key_word_takes_the_channels_colour():
    cue = [{"from": 0, "durationInFrames": 30, "text": "murieron 2.000 personas"}]
    assert "{\\c&H4A6BFF&}2.000{\\c&HFFFFFF&}" in subtitulos.ass(cue, 30, 1920, 1080, accent="#ff6b4a")     # libass: BGR
    for odd in (None, "", "coral", "rgba(255,0,0,1)", "#fff"):                       # not a #rrggbb: the usual yellow
        assert "{\\c&H00D4FF&}2.000" in subtitulos.ass(cue, 30, 1920, 1080, accent=odd)
