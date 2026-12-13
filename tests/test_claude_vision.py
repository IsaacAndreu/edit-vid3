"""13-12-2026: gpt-5-mini retired; the judge (vision) and the planner go to Claude Haiku. A fake client stands in for
the Anthropic SDK: the same text and images in the same order, thinking off, effort low, the verdict through
`beta.messages.parse` with the Pydantic model, a text fallback when the schema is refused, twice the room after a
cut, at most two requests, and every dollar at Claude's own prices from config.yaml."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from pydantic import BaseModel

from pipeline import claude
from tests.test_claude import config_prices


class Small(BaseModel):
    ranking: list[str]
    score: float


def usage(fresh=1200, out=300, read=0, written=0):
    return SimpleNamespace(input_tokens=fresh, output_tokens=out, cache_read_input_tokens=read,
                           cache_creation_input_tokens=written)


def reply(text, stop="end_turn", parsed=None, model="claude-haiku-5-5", use=None):
    block = SimpleNamespace(type="text", text=text, parsed_output=parsed)
    message = SimpleNamespace(model=model, usage=use or usage(), stop_reason=stop, stop_details=None, content=[block])
    message.parsed_output = parsed
    return message


class FakeClient:
    """Answers each request with the next of `answers` (a reply or an exception) and records what it was sent."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.sent = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(parse=self._parse, create=self._create))

    def _next(self, how, kwargs):
        self.sent.append((how, kwargs))
        answer = self.answers.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        return answer

    def _parse(self, **kwargs):
        return self._next("parse", kwargs)

    def _create(self, **kwargs):
        return self._next("create", kwargs)


class BadRequestError(Exception):          # the SDK's name: claude._schema_refused goes by it
    pass


@pytest.fixture
def ctx(monkeypatch):
    recorded = []
    monkeypatch.setattr(claude, "record_cost", lambda ctx, **kw: recorded.append(kw))
    monkeypatch.setattr("pipeline.budget.before_paid_call", lambda ctx: None)
    return SimpleNamespace(recorded=recorded, env=lambda name, required=True: "x",
                           section=lambda name: config_prices() if name == "anthropic" else {})


def content():
    return [{"type": "text", "text": "Shot: a gymnast on beam"}, claude.image_block(b"\xff\xd8\xff jpeg sheet"),
            {"type": "text", "text": "Reference photo: Simone Biles"}, claude.image_block(b"\x89PNG\r\n\x1a\n png")]


def test_the_images_arrive_in_order_and_thinking_is_off(ctx):
    fake = FakeClient(reply('{"ranking": ["A"], "score": 0.7}', parsed=Small(ranking=["A"], score=0.7)))
    data, usd = claude.ask_json(ctx, stage="judge", system="rules", content=content(), output=Small,
                                cfg={"model": "claude-haiku-5-5"}, client=fake)
    assert data == {"ranking": ["A"], "score": 0.7}
    how, sent = fake.sent[0]
    assert how == "parse" and sent["output_format"] is Small
    assert sent["thinking"] == {"type": "disabled"} and sent["output_config"] == {"effort": "low"}
    assert sent["max_tokens"] == 8000
    parts = sent["messages"][0]["content"]
    assert [p["type"] for p in parts] == ["text", "image", "text", "image"]           # each text before its image
    assert parts[1]["source"]["media_type"] == "image/jpeg" and parts[3]["source"]["media_type"] == "image/png"
    assert usd == pytest.approx((1200 * 0.10 + 300 * 0.50) / 1e6)
    assert ctx.recorded[0]["provider"] == "anthropic" and ctx.recorded[0]["operation"] == "claude-haiku-5-5"


def test_thinking_and_effort_follow_the_section():
    assert claude.request_options({"claude_thinking": "true", "claude_effort": "Medium "}) == {
        "thinking": {"type": "adaptive"}, "output_config": {"effort": "medium"}}
    assert claude.request_options({"claude_thinking": None, "claude_effort": ""})["thinking"] == {"type": "disabled"}


def test_a_refused_schema_falls_back_to_text_checked_here(ctx):
    fake = FakeClient(BadRequestError("Error code: 400 - output_format: schema not supported"),
                      reply('Claro:\n```json\n{"ranking": ["B"], "score": 0.4,}\n```'))
    data, _ = claude.ask_json(ctx, stage="judge", system="rules", content=content(), output=Small,
                              cfg={"model": "claude-haiku-5-5"}, client=fake)
    assert data == {"ranking": ["B"], "score": 0.4}
    assert [how for how, _ in fake.sent] == ["parse", "create"]
    assert "ranking" in fake.sent[1][1]["system"][0]["text"]                           # the schema, in words


def test_a_cut_reply_gets_twice_the_room_and_two_requests_at_most(ctx):
    fake = FakeClient(reply('{"ranking": ["A"', stop="max_tokens"), reply('{"ranking": [', stop="max_tokens"))
    with pytest.raises(claude.ClaudeError, match="2 intentos"):
        claude.ask_json(ctx, stage="planner", system="s", content="frases", cfg={"model": "claude-haiku-5-5"},
                        max_tokens=4000, client=fake)
    assert [sent["max_tokens"] for _, sent in fake.sent] == [4000, 8000]
    assert len(ctx.recorded) == 2                                                     # both cut replies were paid


def test_invalid_json_twice_fails_without_a_third_request(ctx):
    fake = FakeClient(reply("no es JSON"), reply('{"ranking": "A"}'), reply("{}"))
    with pytest.raises(claude.ClaudeError):
        claude.ask_json(ctx, stage="judge", system="s", content="x", output=Small,
                        cfg={"model": "claude-haiku-5-5"}, client=fake)
    assert len(fake.sent) == 2


def test_the_client_has_a_600_s_timeout_and_one_retry(ctx, monkeypatch):
    import anthropic

    made = {}

    def fake_client(**kwargs):
        made.update(kwargs)
        return FakeClient(reply('{"a": 1}'))

    monkeypatch.setattr(anthropic, "Anthropic", fake_client)
    data, _ = claude.ask_json(ctx, stage="planner", system="s", content="x", cfg={"model": "claude-haiku-5-5"})
    assert data == {"a": 1} and made["timeout"] == 600.0 and made["max_retries"] == 1


def test_claude_is_charged_at_claudes_price_never_openais(ctx):
    """The judge section still holds gpt-5-mini's prices (0.25 / 2.0): Claude's call goes at Haiku's."""

    fake = FakeClient(reply('{"a": 1}', use=usage(fresh=10_000, out=1_000, read=50_000, written=2_000)))
    _, usd = claude.ask_json(ctx, stage="judge", system="s", content="x",
                             cfg={"model": "claude-haiku-5-5", "usd_per_mtok": None}, client=fake)
    assert usd == pytest.approx((10_000 * 0.10 + 2_000 * 0.125 + 50_000 * 0.01 + 1_000 * 0.50) / 1e6)
    assert ctx.recorded[0]["details"]["cachedTokens"] == 50_000


def test_past_100k_tokens_of_prompt_the_long_context_prices_apply(ctx):
    prices = claude.prices_for(ctx, "claude-haiku-5-5")
    long = usage(fresh=90_000, out=1_000, read=20_000)                                # 110 000 in the prompt
    assert claude.cost("claude-haiku-5-5", long, prices) == pytest.approx((90_000 * 0.5 + 20_000 * 0.05 + 1_000 * 2.5) / 1e6)
    short = usage(fresh=99_000, out=1_000)
    assert claude.cost("claude-haiku-5-5", short, prices) == pytest.approx((99_000 * 0.1 + 1_000 * 0.5) / 1e6)


def test_a_model_without_a_price_goes_down_at_zero_marked(ctx):
    fake = FakeClient(reply('{"a": 1}', model="claude-haiku-9-9"))
    _, usd = claude.ask_json(ctx, stage="judge", system="s", content="x", cfg={"model": "claude-haiku-9-9"}, client=fake)
    assert usd == 0 and ctx.recorded[0]["usd"] == 0
    assert ctx.recorded[0]["details"]["sinPrecio"] is True and "sin precio" in ctx.recorded[0]["operation"]


def test_a_refusal_raises_after_being_paid(ctx):
    fake = FakeClient(reply("", stop="refusal"))
    with pytest.raises(claude.ClaudeError, match="no quiso"):
        claude.ask_json(ctx, stage="judge", system="s", content="x", cfg={"model": "claude-haiku-5-5"}, client=fake)
    assert len(ctx.recorded) == 1


def test_the_old_cache_keys_stay_while_the_options_are_commented(tmp_path, monkeypatch):
    """claude_thinking / claude_effort commented in the YAML: the planner's cache key is the one it always was."""

    from pipeline import llm

    calls = []
    monkeypatch.setattr(claude, "ask_json", lambda ctx, **kw: (calls.append(kw), ({"ok": 1}, 0.0))[1])
    section = {"model": "claude-haiku-5-5", "thinking": False}
    fake_ctx = SimpleNamespace(section=lambda name: section, cache_dir=tmp_path)
    llm.complete_json(fake_ctx, stage="planner", system="S", user="U", section="planner", max_tokens=600)
    saved = json.loads(next((tmp_path / "llm").glob("*.json")).read_text())
    assert "claude" not in saved["request"] and calls[0]["max_tokens"] == 4000        # 4000 at least
    import hashlib

    old_key = hashlib.sha256(json.dumps({"model": "claude-haiku-5-5", "thinking": False, "system": "S", "user": "U",
                                         "max_tokens": 600}, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    assert (tmp_path / "llm" / f"{old_key}.json").is_file()
    section["claude_effort"] = "medium"                                               # set: a new key, asked again
    llm.complete_json(fake_ctx, stage="planner", system="S", user="U", section="planner", max_tokens=600)
    assert len(calls) == 2 and len(list((tmp_path / "llm").glob("*.json"))) == 2
