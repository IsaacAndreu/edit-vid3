"""A video about two people (format «rivalidad», `subject` blank) is a video about people: their footage, no anonymous
stock. gym29, 22-12: 39 % of Pexels on screen in Simone Biles against Jonathan Owens."""

from __future__ import annotations

import json
from types import SimpleNamespace

from pipeline.fallback import main_people, people_file_names, person_for
from pipeline.schemas import Shot


def _shot(n: int, text: str, entities: list[str], event: str = "", label: str | None = None) -> Shot:
    return Shot.model_validate({
        "id": f"s{n:03d}", "type": "broll", "startWord": n, "endWord": n, "start": n * 3.0, "end": n * 3.0 + 3, "text": text,
        "chapter": 0, **({"label": {"kind": "name", "text": label}} if label else {}),
        "broll": {"visualIntent": "escena", "queriesEn": ["a b", "c d", "e f"], "queriesEs": ["x"], "entities": entities,
                  "mustContain": [], "avoid": [], "preferredShot": "medium", **({"event": event} if event else {})}})


BOTH = "Simone Biles Jonathan Owens rope climb challenge"
DUEL = [_shot(0, "Simone Biles y su marido", ["Simone Biles"], BOTH), _shot(1, "Jonathan Owens,", ["Jonathan Owens"], BOTH),
        _shot(2, "se quedó a tres cuartos", [], BOTH), _shot(3, "Simone llegó arriba", [], BOTH),
        _shot(4, "una aplicación de citas", ["Raya"])]
ROLES = {"Simone Biles": "Gimnasta", "Jonathan Owens": "Jugador de la NFL"}


def _story(shots, roles=None, subject=""):
    return SimpleNamespace(subject=subject, roles=roles or {}, shots=shots)


def test_both_of_a_rivalry_are_its_people():
    assert set(main_people(_story(DUEL, ROLES))) == {"Simone Biles", "Jonathan Owens"}


def test_each_shot_is_about_the_one_it_names_or_the_last_one_named():
    story = _story(DUEL, ROLES)
    assert [person_for(story, s) for s in DUEL] == ["Simone Biles", "Jonathan Owens", "Jonathan Owens", "Simone Biles", "Simone Biles"]


def test_someone_mentioned_once_does_not_make_it_a_video_about_people():
    shots = [_shot(n, "Un avión despega", ["Boeing 737"]) for n in range(9)] + [_shot(9, "El capitán", ["Ana Ruiz"])]
    assert main_people(_story(shots, {"Ana Ruiz": "Capitana"})) == []


def test_a_place_named_all_along_is_not_a_person():
    assert main_people(_story([_shot(n, "El cañón", ["Grand Canyon"]) for n in range(4)])) == []


def test_two_who_share_a_surname_are_told_apart_by_the_first_name():
    shots = [_shot(0, "Venus saca", ["Venus Williams"]), _shot(1, "Serena resta", ["Serena Williams"]), _shot(2, "Williams gana", [])]
    story = _story(shots, {"Venus Williams": "", "Serena Williams": ""})
    assert [person_for(story, s) for s in shots] == ["Venus Williams", "Serena Williams", "Serena Williams"]


def test_a_video_with_one_protagonist_stays_as_it_was():
    story = _story(DUEL, ROLES, "Simone Biles · artistic gymnastics")
    assert {person_for(story, s) for s in DUEL} == {"Simone Biles"}


def test_people_without_a_usable_photo_count_too(tmp_path):
    (tmp_path / "people.json").write_text(json.dumps({"people": [{"name": "Simone Biles"}], "unseen": ["Jonathan Owens"]}))
    names = people_file_names(SimpleNamespace(work_dir=tmp_path))
    assert names == ["Simone Biles", "Jonathan Owens"]
    assert set(main_people(_story(DUEL), names)) == set(names)
