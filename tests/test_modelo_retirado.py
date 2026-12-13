"""11-12-2026: OpenAI retired gpt-5-mini and every call answered 404 «… has been deprecated … model_not_found». A
retired model is not a passing failure: nothing asks it again, the job fails at the first attempt and the notice
says which model to change. The judge used to send every shot to CLIP's order in silence instead."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from pipeline import budget, reintentos

OPENAI_404 = ("Error code: 404 - {'error': {'message': 'The model `gpt-5-mini` has been deprecated, see "
              "https://platform.openai.com/docs/deprecations', 'type': 'invalid_request_error', 'param': None, "
              "'code': 'model_not_found'}}")


@pytest.mark.parametrize("text, model", [
    (OPENAI_404, "gpt-5-mini"),
    ("The model gpt-4o-mini-2099 does not exist or you do not have access to it.", "gpt-4o-mini-2099"),
    ("Error code: 404 - {'type': 'error', 'error': {'type': 'not_found_error', 'message': 'model: claude-x-1'}}",
     "claude-x-1"),
    ("…truncated… 'code': 'model_not_found'}}", "?"),                     # the name was cut off: still retired
])
def test_a_retired_model_is_recognised_and_named(text, model):
    assert budget.retired_model(text) == model


@pytest.mark.parametrize("text", ["Request timed out.", "Error code: 503 servicio caído", "Error code: 404 - not found",
                                  "peer closed connection", ""])
def test_other_failures_are_not_a_retired_model(text):
    assert budget.retired_model(text) is None


def test_the_cause_chain_is_read():
    try:
        try:
            raise RuntimeError(OPENAI_404)
        except RuntimeError as inner:
            raise ValueError("el planner falló") from inner
    except ValueError as outer:
        assert budget.retired_text(outer) == "gpt-5-mini"


def test_the_judge_does_not_ask_a_retired_model_again(monkeypatch):
    from pipeline import judge

    calls = []

    def call():
        calls.append(1)
        raise RuntimeError(OPENAI_404)

    monkeypatch.setattr(judge.time, "sleep", lambda s: None)
    with pytest.raises(RuntimeError):
        judge._judge_with_retry(call, {"error_retries": 3})
    assert len(calls) == 1
    flaky = []

    def passing():                           # a passing failure keeps its retry
        flaky.append(1)
        if len(flaky) == 1:
            raise RuntimeError("Request timed out.")
        return {"ranking": []}

    assert judge._judge_with_retry(passing, {"error_retries": 1}) == {"ranking": []} and len(flaky) == 2


def test_the_planner_call_fails_once_with_the_key_to_change(monkeypatch, tmp_path):
    from pipeline import claude, llm

    asked = []

    def gone(ctx, **kw):
        asked.append(1)
        raise RuntimeError(OPENAI_404.replace("gpt-5-mini", "claude-haiku-0"))

    monkeypatch.setattr(claude, "ask", gone)
    monkeypatch.setattr(claude, "ask_json", gone, raising=False)
    fake_ctx = SimpleNamespace(section=lambda name: {"model": "claude-haiku-0"}, cache_dir=tmp_path)
    with pytest.raises(budget.ModelRetired) as error:
        llm.complete_json(fake_ctx, stage="planner", system="S", user="U", section="planner", use_cache=False)
    assert "planner.model" in str(error.value) and "claude-haiku-0" in str(error.value) and len(asked) == 1


def test_the_queue_holds_it_instead_of_retrying_in_a_minute():
    watch = {"retry_now": 2, "retry_minutes": 1, "retry_hours": 6}
    entry = reintentos.record(None, 1.0, reintentos.RETIRED, "abc", now=1000.0)
    assert entry["final"] is True
    assert reintentos.held(watch, entry, 1.0, now=1000.0 + 7 * 3600)          # not after a minute, nor after 6 h
    assert not reintentos.held(watch, entry, 2.0, now=1001.0)                  # new materials: tried at once
    passing = reintentos.record(None, 1.0, "ERROR", "abc", now=1000.0)
    assert "final" not in passing and not reintentos.held(watch, passing, 1.0, now=1000.0 + 61)


def test_the_slug_process_exit_code_is_the_retired_status(tmp_path):
    import main

    assert main.exit_status(tmp_path, "v", main.RETIRED_EXIT, ["✗ El modelo gpt-5-mini está retirado"], None, 0) \
        == reintentos.RETIRED
    assert reintentos.RETIRED not in main.WAITING                              # a failure, not a wait


def test_the_failure_notice_says_it_is_not_retried(tmp_path):
    from pipeline import aviso_fallo

    ctx = SimpleNamespace(root=tmp_path, slug="v", section=lambda name: {}, work_dir=tmp_path / "w")
    message = aviso_fallo.text(ctx, budget.ModelRetired(budget.retired_message("gpt-5-mini", "judge.model")),
                               started=None)
    assert "judge.model" in message and "No se reintenta solo" in message
