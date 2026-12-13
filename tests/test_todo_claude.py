"""13-12-2026: everything that looks at frames goes to Claude like the judge. gpt-5-mini was retired on 11-12 and
the scene index forced it, the cold open's check and the QA review sent the judge's model (now claude-…) to OpenAI;
and the server's config.local.yaml kept the judge on gpt-6-luna without a word. Imperfect data: a scene missing from
the reply, a reply that breaks the schema, a refused schema, a local override with sections that are not maps."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from pipeline import claude
from tests.test_claude import config_prices
from tests.test_claude_vision import BadRequestError, FakeClient, reply


def _no_openai(*args, **kwargs):
    raise AssertionError("una llamada de visión con modelo claude-… no puede ir a OpenAI")


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A context with the judge on Claude, Claude's prices, the costs written down and OpenAI forbidden."""

    import openai

    recorded: list[dict] = []
    monkeypatch.setattr(claude, "record_cost", lambda ctx, **kw: recorded.append(kw))
    monkeypatch.setattr("pipeline.budget.before_paid_call", lambda ctx: None)
    monkeypatch.setattr(openai, "OpenAI", _no_openai)
    sections = {"judge": {"model": "claude-haiku-5-5", "usd_per_mtok": {"input": 0.25, "output": 2.0}},
                "anthropic": config_prices(), "qa": {}, "indice": {}}
    ctx = SimpleNamespace(cache_dir=tmp_path / "cache", work_dir=tmp_path / "work", recorded=recorded,
                          section=lambda name: sections.get(name, {}), env=lambda name, required=True: "k")
    clients: list[FakeClient] = []

    def answer(*replies):
        fake = FakeClient(*replies)
        clients.append(fake)
        monkeypatch.setattr("anthropic.Anthropic", lambda **kw: fake)
        return fake

    return SimpleNamespace(ctx=ctx, sections=sections, answer=answer, recorded=recorded)


def _images(sent):
    return [b for b in sent["messages"][0]["content"] if b["type"] == "image"]


def test_the_scene_index_goes_to_claude_and_a_missing_scene_stays_empty(world):
    from pipeline import indice

    tiles = [np.full((90, 160, 3), n * 40, np.uint8) for n in range(3)]
    # scene 2 is missing and scene 9 does not exist: the index keeps three rows, the second one empty
    fake = world.answer(reply(json.dumps({"scenes": [{"n": 1, "en": "red car on a beach road", "es": "coche, playa"},
                                                     {"n": 9, "en": "?", "es": "?"},
                                                     {"n": 3, "en": "title card", "es": "rótulo"}]})))
    rows = indice.describe(world.ctx, tiles)
    assert [r["en"] for r in rows] == ["red car on a beach road", "", "title card"]
    how, sent = fake.sent[0]
    assert sent["model"] == "claude-haiku-5-5" and len(_images(sent)) == 1
    assert sent["thinking"] == {"type": "disabled"} and sent["output_config"]["effort"] == "low"
    assert sent["output_config"]["format"]["type"] == "json_schema"          # the index's own schema
    assert world.recorded and world.recorded[0]["provider"] == "anthropic"
    # Claude's price (0.10 / 0.50), never the judge's gpt price (0.25 / 2.0)
    assert world.recorded[0]["usd"] == pytest.approx((1200 * 0.10 + 300 * 0.50) / 1e6)


def test_a_gpt_judge_keeps_the_index_on_openai(world, monkeypatch):
    from pipeline import indice

    world.sections["judge"]["model"] = "gpt-6-luna"
    calls = []

    class Fake:
        def __init__(self, **kw):
            self.responses = SimpleNamespace(create=self._create)

        def _create(self, **kw):
            calls.append(kw["model"])
            return SimpleNamespace(usage=SimpleNamespace(input_tokens=10, output_tokens=5),
                                   output_text='{"scenes": []}')

    monkeypatch.setattr("openai.OpenAI", Fake)
    monkeypatch.setattr("pipeline.costs.record_cost", lambda ctx, **kw: None)
    assert indice.describe(world.ctx, [np.zeros((90, 160, 3), np.uint8)]) == [{"en": "", "es": ""}]
    assert calls == ["gpt-6-luna"]                       # no longer forced to the retired gpt-5-mini


def test_the_cold_open_check_goes_to_claude(world, tmp_path):
    from pipeline import coldopen

    clip = tmp_path / "clip.mp4"
    writer = cv2.VideoWriter(str(clip), cv2.VideoWriter_fourcc(*"mp4v"), 25, (320, 180))
    for n in range(30):
        writer.write(np.full((180, 320, 3), n * 8, np.uint8))
    writer.release()
    # the first reply breaks the schema («competition» missing): it counts as one attempt, the second one is good
    fake = world.answer(reply('{"why": "podium"}'), reply('{"competition": true, "why": "landing on the floor"}'))
    assert coldopen.is_competition(world.ctx, clip, "Carlos Yulo") is True
    assert len(fake.sent) == 2 and len(_images(fake.sent[0][1])) == 1
    assert "Carlos Yulo" in fake.sent[0][1]["messages"][0]["content"][0]["text"]


def test_the_qa_review_goes_to_claude_with_its_images_in_order(world):
    from pipeline import revision

    # the API refuses the schema: asked again with the schema in words, and the reply checked here
    fake = world.answer(BadRequestError("output_config.format: schema not supported"),
                        reply('{"problems": [{"n": 2, "kind": "persona", "reason": "otra gimnasta"}]}'))
    result = revision.ask(world.ctx, "Video topic: Yulo", [("Sheet of tiles:", b"\xff\xd8\xff sheet"),
                                                          ("Reference photo: Carlos Yulo", b"\x89PNG\r\n\x1a\n p")])
    assert result["problems"][0]["kind"] == "persona"
    blocks = fake.sent[1][1]["messages"][0]["content"]
    assert [b["type"] for b in blocks] == ["text", "text", "image", "text", "image"]
    assert blocks[2]["source"]["media_type"] == "image/jpeg" and blocks[4]["source"]["media_type"] == "image/png"
    assert "format" not in fake.sent[1][1]["output_config"]
    assert "esquema JSON" in fake.sent[1][1]["system"][0]["text"]
    # cached: a second look does not pay again
    assert revision.ask(world.ctx, "Video topic: Yulo", [("Sheet of tiles:", b"\xff\xd8\xff sheet"),
                                                        ("Reference photo: Carlos Yulo", b"\x89PNG\r\n\x1a\n p")]) == result
    assert len(fake.sent) == 2


def test_a_reply_outside_the_enum_is_not_accepted(world):
    from pipeline import revision

    world.answer(reply('{"problems": [{"n": 1, "kind": "otra cosa", "reason": "?"}]}'),
                 reply('{"problems": [{"n": "1", "kind": "tema", "reason": "?"}]}'))
    with pytest.raises(claude.ClaudeError, match="sin JSON válido en 2 intentos"):
        revision.ask(world.ctx, "x", [("Sheet of tiles:", b"\xff\xd8\xff")])


def test_the_qa_review_needs_the_key_of_its_model(world):
    from pipeline import revision

    keys = {"ANTHROPIC_API_KEY": ""}
    world.ctx.env = lambda name, required=True: keys.get(name, "k")
    rows = [{"_frame": np.zeros((10, 10, 3), np.uint8), "media": "x.mp4", "text": "a"}]
    assert revision.review(world.ctx, rows) == []        # no Anthropic key: no review, not an OpenAI call
    assert revision.review_model(world.ctx) == "claude-haiku-5-5"
    world.sections["qa"]["review_model"] = "gpt-6-luna"
    assert revision.review_model(world.ctx) == "gpt-6-luna"


def test_the_judge_key_follows_its_model():
    from pipeline.llm import vision_key

    assert vision_key({"judge": {"model": "claude-haiku-5-5"}}) == "ANTHROPIC_API_KEY"
    assert vision_key({"judge": {"model": "gpt-6-luna"}}) == "OPENAI_API_KEY"
    assert vision_key({"judge": None}) == "ANTHROPIC_API_KEY"          # the code's default is Claude now


def test_a_local_config_that_changes_a_model_is_said_once():
    from pipeline import context

    base = {"judge": {"model": "claude-haiku-5-5"}, "revisor": {}, "guion": {"model": "claude-sonnet-5-5"}}
    local = {"judge": {"model": "gpt-6-luna", "model_literal": "gpt-5-mini", "parallel": 4},
             "guion": {"model": "claude-sonnet-5-5"},                       # the same: nothing to say
             "revisor": {"model": "claude-haiku-5-5"}, "paths": "no es un mapa", "youtube": {"cookies_file": "c.txt"}}
    lines = context.local_model_overrides(base, local)
    assert lines == ["judge.model = gpt-6-luna (config.yaml: claude-haiku-5-5)",
                     "judge.model_literal = gpt-5-mini (config.yaml: sin fijar)",
                     "revisor.model = claude-haiku-5-5 (config.yaml: sin fijar)"]
    context._WARNED.clear()
    said: list[str] = []
    assert len(context.warn_local_models(base, local, said.append)) == 3
    assert context.warn_local_models(base, local, said.append) == []       # once per process
    assert len(said) == 3 and said[0].startswith("Aviso: config.local.yaml cambia el modelo: judge.model")


def test_the_doctor_shows_the_local_override(tmp_path):
    from pipeline import chequeo

    (tmp_path / "config.yaml").write_text("judge:\n  model: claude-haiku-5-5\nplanner:\n  model: claude-haiku-5-5\n",
                                          encoding="utf-8")
    (tmp_path / "config.local.yaml").write_text("judge:\n  model: gpt-6-luna\n", encoding="utf-8")
    rows = chequeo.keys(tmp_path)
    assert any(r.get("area") == "modelos" and "gpt-6-luna" in r.get("text", "") for r in rows)
    texts = " ".join(r.get("text", "") for r in rows)
    assert "ANTHROPIC_API_KEY" in texts                    # the judge's key is Anthropic's with a Claude judge
