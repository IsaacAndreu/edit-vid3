from pipeline import niche_ideas


def test_a_video_without_its_multiple_says_nothing_of_it(tmp_path):
    seed = {"kind": "video", "title": "The Thing", "author": "Strange Deep", "views": 7_900_000, "ratio": None}
    what, _ = niche_ideas.evidence(tmp_path, seed)
    assert "None" not in what and "(Strange Deep)" in what
    assert "(Strange Deep, 2.5x su canal)" in niche_ideas.evidence(tmp_path, {**seed, "ratio": 2.5})[0]
