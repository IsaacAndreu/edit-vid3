"""Text LLM calls (DeepSeek, OpenAI-compatible) with JSON output, disk cache and cost logging.

Responses are cached in cache/llm/<sha256 of request>.json, so re-running a stage after a
crash, or after a later batch failed validation, never pays twice for the same prompt.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from openai import OpenAI

from .context import RunContext
from .costs import record_cost


DEEPSEEK_BASE_URL = "https://api.deepseek.com"


class LLMError(RuntimeError):
    pass


def _within(seconds: float, call):
    """The call, or TimeoutError after `seconds` of wall clock. The API keeps a slow request alive by sending blank
    lines, so the client's read timeout never fires: a planner call once hung for six hours."""

    import queue
    import threading

    box: "queue.Queue[tuple[bool, Any]]" = queue.Queue()

    def run() -> None:
        try:
            box.put((True, call()))
        except BaseException as error:          # handed back to the caller
            box.put((False, error))

    threading.Thread(target=run, daemon=True).start()
    try:
        ok, value = box.get(timeout=seconds)
    except queue.Empty:
        raise TimeoutError from None
    if not ok:
        raise value
    return value


def parse_json_reply(text: str) -> Any:
    """The JSON of a model's reply, repairing what models get wrong and the meaning survives: a ```json fence, words
    before or after the object, raw line breaks or tabs inside strings, a trailing comma before } or ]. A planner
    run died on 17-11 with «JSON inválido» in every attempt; most such replies are one of these. Raises
    json.JSONDecodeError when it still does not parse."""

    import re

    try:
        return json.loads(text)
    except json.JSONDecodeError as first:
        error = first
    body = text.strip()
    fenced = re.search(r"```(?:json)?\s*(.*?)```", body, re.S)
    if fenced:
        body = fenced.group(1).strip()
    start, end = body.find("{"), body.rfind("}")
    if start != -1 and end > start:
        body = body[start:end + 1]
    for candidate in (body, re.sub(r",\s*([}\]])", r"\1", body)):
        try:
            return json.loads(candidate, strict=False)          # strict=False: control characters inside strings
        except json.JSONDecodeError:
            continue
    raise error


# creativo: what decides the click (ideas, titles, thumbnail texts, the hook's review); without a model, the planner's
TEXT_SECTIONS = ("planner", "factcheck", "guion", "atlas_guion", "creativo")
PROVIDER = ("model", "effort", "thinking", "claude_usd_per_mtok", "network_retries", "network_wait_seconds")


def text_section(config: dict[str, Any], section: str) -> dict[str, Any]:
    """A text section as complete_json reads it: one without a model of its own takes the planner's (model, effort…)
    instead of DeepSeek (27-11: atlas_guion had none and every Atlas video stayed on DeepSeek without balance)."""

    cfg = dict(config.get(section) or {}) if isinstance(config.get(section), dict) else {}
    if not cfg.get("model") and section != "planner":
        planner = config.get("planner") if isinstance(config.get("planner"), dict) else {}
        cfg = {**{k: v for k, v in planner.items() if k in PROVIDER}, **{k: v for k, v in cfg.items() if v is not None}}
    return cfg


def keys_needed(config: dict[str, Any]) -> set[str]:
    """Which model keys the text sections really use: ANTHROPIC_API_KEY for Claude, LLM_API_KEY for DeepSeek."""

    needed = set()
    for section in TEXT_SECTIONS:
        model = str(text_section(config, section).get("model") or "deepseek-flash")
        needed.add("ANTHROPIC_API_KEY" if model.startswith("claude-") else "LLM_API_KEY")
    return needed


def vision_key(config: dict[str, Any]) -> str:
    """The key the vision judge needs (and the scene index, the cold open's check and the QA review, which follow it):
    ANTHROPIC_API_KEY for claude-… (since 13-12), OPENAI_API_KEY for gpt-…."""

    model = str((config.get("judge") or {}).get("model") or "claude-haiku-5-5")
    return "ANTHROPIC_API_KEY" if model.startswith("claude-") else "OPENAI_API_KEY"


def complete_json(
    ctx: RunContext,
    *,
    stage: str,
    system: str,
    user: str,
    section: str,
    max_tokens: int = 8000,
    use_cache: bool = True,
) -> dict[str, Any]:
    config = getattr(ctx, "config", None)
    if not isinstance(config, dict):                 # a context that only answers section() (tests, light callers)
        config = {name: ctx.section(name) for name in (section, "planner")}
    cfg = text_section(config, section)
    model = str(cfg.get("model") or "deepseek-flash")
    thinking = bool(cfg.get("thinking", False))
    request = {"model": model, "thinking": thinking, "system": system, "user": user, "max_tokens": max_tokens}
    from .claude import cache_tag

    if cache_tag(cfg):                 # only when set: the answers cached before these options are still found
        request["claude"] = cache_tag(cfg)
    key = hashlib.sha256(json.dumps(request, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    cache_path = ctx.cache_dir / "llm" / f"{key}.json"
    if use_cache and cache_path.is_file():
        try:
            return json.loads(cache_path.read_text(encoding="utf-8"))["parsed"]
        except (OSError, json.JSONDecodeError, KeyError):
            pass

    from . import budget, claude

    try:
        return _ask(ctx, cfg, model, thinking, request, cache_path, stage=stage, system=system, user=user,
                    section=section, max_tokens=max_tokens)
    except budget.ModelRetired:
        raise
    except Exception as error:
        gone = budget.retired_text(error)
        if gone:                             # a retired model is not asked again: the config has to change
            raise budget.ModelRetired(budget.retired_message(gone, f"{section}.model")) from error
        raise


def _ask(ctx: RunContext, cfg: dict[str, Any], model: str, thinking: bool, request: dict[str, Any], cache_path: Any,
         *, stage: str, system: str, user: str, section: str, max_tokens: int) -> dict[str, Any]:
    from . import budget, claude

    budget.before_paid_call(ctx)                 # the video's caps before each paid request (27-11: 6 $ in one stage)
    if claude.is_claude(model) and section == "planner":
        # the planner (13-12): thinking off, effort low (planner.claude_thinking / claude_effort), JSON checked here,
        # 2 attempts at most, twice the room when a reply is cut; its own prices (anthropic.prices in config.yaml)
        parsed, _ = claude.ask_json(ctx, stage=stage, system=system, content=user,
                                    max_tokens=max(int(cfg.get("claude_max_tokens", 4000)), int(max_tokens)),
                                    cfg={**{k: v for k, v in cfg.items() if k != "usd_per_mtok"},
                                         "usd_per_mtok": cfg.get("claude_usd_per_mtok")})
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps({"request": request, "parsed": parsed}, ensure_ascii=False) + "\n",
                              encoding="utf-8")
        return parsed
    if claude.is_claude(model):                  # guion.model / atlas_guion…: claude-… (pipeline/claude.py)
        text, _ = claude.ask(ctx, stage=stage, system=system + "\n\nDevuelve SOLO el objeto JSON, sin nada más.",
                             content=user, max_tokens=max(max_tokens, 16000),
                             # the section's usd_per_mtok are the old provider's (DeepSeek: 7× cheaper): Claude's own
                             # prices, or `claude_usd_per_mtok` when you set them
                             cfg={**{k: v for k, v in cfg.items() if k != "usd_per_mtok"},
                                  "usd_per_mtok": cfg.get("claude_usd_per_mtok")})
        try:
            parsed = parse_json_reply(text)
        except json.JSONDecodeError as error:
            raise LLMError(f"{model} devolvió JSON inválido: {error}") from error
        if not isinstance(parsed, dict):
            raise LLMError(f"{model} devolvió JSON que no es un objeto.")
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps({"request": request, "parsed": parsed}, ensure_ascii=False) + "\n",
                              encoding="utf-8")
        return parsed

    client = OpenAI(api_key=ctx.env("LLM_API_KEY"), base_url=str(cfg.get("base_url", DEEPSEEK_BASE_URL)),
                    timeout=120, max_retries=1)
    deadline = float(cfg.get("timeout_seconds", 420))
    response = None
    for attempt in range(int(cfg.get("deadline_retries", 2)) + 1):
        try:
            response = _within(deadline, lambda: client.chat.completions.create(
                model=model,
                messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
                response_format={"type": "json_object"},
                max_tokens=max_tokens,
                extra_body={"thinking": {"type": "enabled" if thinking else "disabled"}},
            ))
            break
        except TimeoutError:
            print(f"   {model} no terminó en {deadline:.0f} s (intento {attempt + 1}); repito la petición")
    if response is None:
        raise LLMError(f"{model} no respondió a tiempo ({deadline:.0f} s, varias veces): el servicio va saturado")
    usage = response.usage
    if usage is not None:
        prices = cfg.get("usd_per_mtok", {})
        cached_tokens = int(getattr(usage, "prompt_cache_hit_tokens", 0) or 0)
        miss_tokens = max(0, int(usage.prompt_tokens) - cached_tokens)
        usd = (
            cached_tokens * float(prices.get("input_cache_hit", 0.0))
            + miss_tokens * float(prices.get("input", 0.0))
            + int(usage.completion_tokens) * float(prices.get("output", 0.0))
        ) / 1_000_000
        record_cost(
            ctx,
            stage=stage,
            provider="deepseek",
            operation=model,
            usd=usd,
            details={"inputTokens": usage.prompt_tokens, "cachedTokens": cached_tokens, "outputTokens": usage.completion_tokens},
        )

    choice = response.choices[0]
    if choice.finish_reason == "length":
        raise LLMError(f"{model} truncó la respuesta (max_tokens={max_tokens}).")
    try:
        parsed = parse_json_reply(choice.message.content or "")
    except json.JSONDecodeError as error:
        raise LLMError(f"{model} devolvió JSON inválido: {error}") from error
    if not isinstance(parsed, dict):
        raise LLMError(f"{model} devolvió JSON que no es un objeto.")
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(json.dumps({"request": request, "parsed": parsed}, ensure_ascii=False) + "\n", encoding="utf-8")
    return parsed
