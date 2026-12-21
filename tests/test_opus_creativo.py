"""21-12: Opus 5.6 writes what decides the click (`creativo`: ideas, titles, thumbnail texts, the hook's review) and the
scripts; the planner and the judge stay on Haiku. Opus 5.6 rejects thinking «disabled» and can end a 200 without meeting
the schema."""

import re
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from pipeline import claude, llm

ROOT = Path(__file__).resolve().parents[1]
CONFIG = yaml.safe_load((ROOT / "config.yaml").read_text("utf-8"))


def test_the_config_puts_opus_only_where_the_click_is_decided():
    assert llm.text_section(CONFIG, "creativo")["model"] == "claude-opus-5-6"
    assert llm.text_section(CONFIG, "guion")["model"] == "claude-opus-5-6"
    for section in ("planner", "factcheck", "judge"):
        assert CONFIG[section]["model"] == "claude-haiku-5-5"
    assert {"input", "output", "cache_read", "cache_write"} <= set(CONFIG["anthropic"]["prices"]["claude-opus-5-6"])


def test_without_a_model_creativo_is_the_planners():
    assert llm.text_section({"planner": {"model": "claude-haiku-5-5", "effort": "none"}}, "creativo") == {
        "model": "claude-haiku-5-5", "effort": "none"}


@pytest.mark.parametrize("name", ["ideas", "package", "hook", "niche_ideas", "autopilot", "temas", "organizar"])
def test_the_calls_that_decide_the_click_use_it(name):
    assert re.search(r'section="creativo"', (ROOT / "pipeline" / f"{name}.py").read_text("utf-8"))


def test_thinking_is_never_sent_off_to_a_model_that_rejects_it():
    for model in ("claude-opus-5-6", "claude-opus-5-5", "claude-sonnet-5-6", "claude-sonnet-5-5", "claude-fable-5-2"):
        assert claude.request_options({"model": model})["thinking"] == {"type": "adaptive"}
    assert claude.request_options({"model": "claude-haiku-5-5"})["thinking"] == {"type": "disabled"}


class _Client:
    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    def _create(self, **request):
        self.calls.append(request)
        stop, text = self.replies.pop(0)
        return SimpleNamespace(stop_reason=stop, stop_details=None, model=request["model"],
                               content=[SimpleNamespace(type="text", text=text)],
                               usage=SimpleNamespace(input_tokens=10, output_tokens=10, cache_read_input_tokens=0,
                                                     cache_creation_input_tokens=0))


def test_a_reply_that_never_met_the_schema_is_not_used(monkeypatch):
    monkeypatch.setattr("pipeline.budget.before_paid_call", lambda ctx: None)
    monkeypatch.setattr(claude, "charge", lambda *a, **k: 0.01)
    schema = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]}
    # the first one parses on its own, and still must not count
    client = _Client(("schema_enforcement_failed", '{"ok": false}'), ("end_turn", '{"ok": true}'))
    data, usd = claude.ask_json(SimpleNamespace(), stage="t", system="s", content="c", schema=schema, client=client,
                                cfg={"model": "claude-opus-5-6"}, max_tokens=4000)
    assert data == {"ok": True} and usd == pytest.approx(0.02)          # both are paid
    assert client.calls[0]["max_tokens"] == claude.THINKING_ROOM        # the thinking counts towards the limit


def test_the_titles_reach_opus_with_their_effort(tmp_path, monkeypatch):
    from pipeline.context import RunContext

    seen = {}

    def ask(ctx, **kw):
        seen.update(kw)
        return '{"titles": ["A"]}', 0.01

    monkeypatch.setattr(claude, "ask", ask)
    monkeypatch.setattr("pipeline.budget.before_paid_call", lambda ctx: None)
    ctx = RunContext.create("v", root=tmp_path, config={k: CONFIG[k] for k in ("planner", "creativo", "anthropic")})
    assert llm.complete_json(ctx, stage="package", section="creativo", system="s", user="u") == {"titles": ["A"]}
    assert (seen["cfg"]["model"], seen["cfg"]["effort"]) == ("claude-opus-5-6", "medium")
    assert claude.prices_for(ctx, "claude-opus-5-6", seen["cfg"]["usd_per_mtok"])["output"] == 20.0
