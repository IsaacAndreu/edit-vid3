"""«puntos» (N of M, one dot per thing) and the opportunity of the weekly radar's niches (radar.semanal_huecos)."""

from datetime import timedelta

from pipeline import radar_semanal as rs
from pipeline.graphics import clean
from pipeline.timeline import graphic_cues
from test_radar_semanal import GROUPS, NOW, FakeAPI, root  # noqa: F401


def test_a_part_of_a_total_said_in_the_script():
    text = "Aquella noche se vendieron 412 de las 500 plazas del pabellón."
    g = clean("puntos", {"value": 412, "total": 500, "label": "plazas del pabellón", "title": "Entradas agotadas en Tokio"}, text, None, set())
    assert g == {"type": "puntos", "title": None, "value": 412, "total": 500, "percent": False,
                 "label": "plazas del pabellón", "locale": "es"}                 # the invented title is dropped
    assert graphic_cues(g, 150) == [("pop", 18), ("impact", 96)]
    assert graphic_cues(g, 90) == [("pop", 18), ("impact", 66)]                  # a short one lands sooner, as Puntos.tsx


def test_words_and_percentages():
    assert clean("puntos", {"value": 9, "total": 10}, "Nueve de cada diez se caen.", None, set())["total"] == 10
    assert clean("puntos", {"value": 83, "percent": True}, "Falla el 83 % de los intentos.", None, set())["total"] == 100
    assert clean("puntos", {"value": 83, "percent": True}, "Hizo 83 intentos.", None, set()) is None


def test_figures_not_said_or_impossible_are_dropped():
    text = "Se vendieron 412 de las 500 plazas."
    for data in ({"value": 410, "total": 500}, {"value": 412, "total": 600}, {"value": 500, "total": 412}, {"value": None, "total": 500}):
        assert clean("puntos", data, text, None, set()) is None


def _measure(calls, api, **over):
    def measure(root, topic, _api):
        calls.append(topic)
        api._spend(400)
        return {"name": topic, "query_es": "animales prehistóricos", "score": 7.0, "verdict": "hueco", "demand": 90_000, "recent": 6,
                "bigShare": 0.2, "smallWins": 3, "englishGap": 5.0, "fit": 9, "ideas": ["Un título"], **over}
    return measure


def _on(root):
    (root / "config.yaml").write_text("radar:\n  semanal: true\n  semanal_busquedas: 2\n  keep_for_queue: 100\n  semanal_huecos: 3\n", "utf-8")
    rs.import_text(root, "UCfossil0000000000000000", now=NOW)


def test_the_best_niches_are_measured_in_spanish(root):  # noqa: F811
    _on(root)
    api, calls = FakeAPI(), []
    state = rs.run(root, api=api, ask=lambda **kw: GROUPS, now=NOW, measure=_measure(calls, api))
    assert state["done"] and calls == ["fauna marina prehistórica"]
    niche = state["niches"][0]
    assert niche["gap"]["verdict"] == "hueco" and niche["opportunity"] > 6
    assert state["units"] == api.used                                            # what the gaps cost counts for the week
    niche["gap"]["verdict"] = "saturado"
    assert rs.opportunity(niche) == 4.0


def test_off_by_default_nothing_is_measured(root):  # noqa: F811
    rs.import_text(root, "UCfossil0000000000000000", now=NOW)
    state = rs.run(root, api=FakeAPI(), ask=lambda **kw: GROUPS, now=NOW, measure=lambda *a: 1 / 0)
    assert state["done"] and "gap" not in state["niches"][0]


def test_without_quota_it_goes_on_the_next_night(root):  # noqa: F811
    _on(root)
    api, calls = FakeAPI(left=500), []
    first = rs.run(root, api=api, ask=lambda **kw: GROUPS, now=NOW, measure=_measure(calls, api))
    assert first["left"] == 0 and first["gapsLeft"] == 1 and not first["done"] and calls == []
    assert rs.report(root)["week"]["niches"]                                     # the list is already shown
    api.left = 10_000
    second = rs.run(root, api=api, ask=lambda **kw: GROUPS, now=NOW + timedelta(hours=24), measure=_measure(calls, api))
    assert second["done"] and len(calls) == 1 and second["niches"][0]["opportunity"]
