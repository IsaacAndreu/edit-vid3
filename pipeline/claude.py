"""Claude (Anthropic) as a second provider: script drafts (`guion.model`) and the revisor (`revisor.model`), whenever
the configured model is a `claude-…` one. Off unless you name one: every other call stays on its own provider.

A second point of view on purpose: the judge that picks the footage is OpenAI's, so a Claude revisor does not share
its blind spots. The key is ANTHROPIC_API_KEY (.env); its spending goes to the same costs log, provider «anthropic».
"""

from __future__ import annotations

import base64
import json
import re
import time
from types import SimpleNamespace
from typing import Any

from .context import RunContext
from .costs import record_cost
from .llm import LLMError, _within

DEFAULT_MODEL = "claude-opus-5-5"
# prices: config.yaml → anthropic.prices.<model> (prices_for); a section's claude_usd_per_mtok overrides them
FALLBACK_BETA = "server-side-fallback-2026-07-01"


class ClaudeError(LLMError):
    """A decline, a reply cut short or no reply in time: a text-model failure like any other (the planner retries)."""


TRANSIENT_TYPES = {"RemoteProtocolError", "ReadError", "ReadTimeout", "WriteError", "ConnectError", "ConnectTimeout",
                   "PoolTimeout", "APIConnectionError", "APITimeoutError", "InternalServerError", "OverloadedError",
                   "ServiceUnavailableError", "RateLimitError"}
TRANSIENT_TEXT = re.compile(r"peer closed connection|incomplete chunked read|connection reset|overloaded|"
                            r"Error code: (?:429|500|502|503|504|529)\b", re.I)


def transient(error: BaseException) -> bool:
    """A failure of the connection or a busy Claude, not of the request: asking again usually works."""

    return type(error).__name__ in TRANSIENT_TYPES or bool(TRANSIENT_TEXT.search(f"{type(error).__name__}: {error}"))


def is_claude(model: str | None) -> bool:
    return str(model or "").startswith("claude-")


# ---- prices: from config.yaml (anthropic.prices), never made up ------------------------------------------------------

LONG_CONTEXT_TOKENS = 100_000


def prices_for(ctx: Any, model: str, override: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """$/million tokens of `model` from config.yaml (anthropic.prices.<model>), with the section's own
    `claude_usd_per_mtok` on top. None when the config has no price for it: the call is written down at 0 $ as
    «sin precio», never at another model's price."""

    table: Any = {}
    try:
        table = (ctx.section("anthropic") or {}).get("prices") or {}
    except Exception:                    # a light context (tests, tools) without sections
        table = {}
    found = table.get(model) if isinstance(table, dict) else None
    found = dict(found) if isinstance(found, dict) else {}
    if isinstance(override, dict) and override:
        found.update(override)
    if "input_cache_hit" in found and "cache_read" not in found:      # the older key of claude_usd_per_mtok
        found["cache_read"] = found["input_cache_hit"]
    return found if "input" in found and "output" in found else None


def cost(model: str, usage: Any, prices: dict[str, Any] | None = None) -> float:
    """Dollars of one reply from its usage and `prices` (prices_for): fresh input, cache writes, cache reads and
    output each at their price; past `long_context.above_tokens` (100 000) of prompt, the long-context prices.
    0 without prices (the caller marks it «sin precio»)."""

    if not prices:
        return 0.0
    read = int(getattr(usage, "cache_read_input_tokens", 0) or 0)
    written = int(getattr(usage, "cache_creation_input_tokens", 0) or 0)
    fresh = int(getattr(usage, "input_tokens", 0) or 0)
    out = int(getattr(usage, "output_tokens", 0) or 0)
    p = dict(prices)
    long = p.get("long_context")
    if isinstance(long, dict) and fresh + read + written > int(long.get("above_tokens", LONG_CONTEXT_TOKENS)):
        p.update({k: v for k, v in long.items() if k != "above_tokens"})
    price_in = float(p["input"])
    return (fresh * price_in + written * float(p.get("cache_write", price_in * 1.25))
            + read * float(p.get("cache_read", price_in / 10)) + out * float(p["output"])) / 1e6


UNSUPPORTED = {"minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "multipleOf", "minLength", "maxLength",
               "pattern", "format", "minItems", "maxItems"}


def plain_schema(schema: Any) -> Any:
    """The schema without the constraints structured outputs may refuse (numeric ranges, lengths…): the judge's asks
    for a score between 0 and 1, which the prompt already says and `usable` checks."""

    if isinstance(schema, dict):
        return {k: plain_schema(v) for k, v in schema.items() if k not in UNSUPPORTED}
    if isinstance(schema, list):
        return [plain_schema(v) for v in schema]
    return schema


def image_block(data: bytes) -> dict[str, Any]:
    """An image for Claude, in base64: PNG when the bytes are a PNG, JPEG otherwise (the sheets and portraits)."""

    media = "image/png" if data[:8] == b"\x89PNG\r\n\x1a\n" else "image/jpeg"
    return {"type": "image", "source": {"type": "base64", "media_type": media,
                                        "data": base64.standard_b64encode(data).decode()}}


def charge(ctx: Any, stage: str, model: str, usage: Any, override: dict[str, Any] | None = None,
           extra: dict[str, Any] | None = None) -> float:
    """Write one reply's spending to costs.json at Claude's own prices (never OpenAI's or DeepSeek's). A model with
    no price in config.yaml (anthropic.prices) goes down at 0 $ marked «sin precio»: no made-up figure."""

    prices = prices_for(ctx, model, override)
    usd = cost(model, usage, prices)
    details = {"inputTokens": int(getattr(usage, "input_tokens", 0) or 0),
               "cachedTokens": int(getattr(usage, "cache_read_input_tokens", 0) or 0),
               "cacheWriteTokens": int(getattr(usage, "cache_creation_input_tokens", 0) or 0),
               "outputTokens": int(getattr(usage, "output_tokens", 0) or 0), **(extra or {})}
    if prices is None:
        details["sinPrecio"] = True
        print(f"   Claude: {model} no tiene precio en config.yaml (anthropic.prices): su gasto se apunta a 0 $")
    record_cost(ctx, stage=stage, provider="anthropic", operation=model if prices else f"{model} (sin precio)",
                usd=usd, details=details)
    return usd


def _charge_cut(ctx: RunContext, stage: str, model: str, stream: Any, cfg: dict[str, Any]) -> None:
    """A reply that died halfway is billed up to where it got: its input and the text that arrived (about 4
    characters a token), written down as an estimate. Nothing when it died before Claude started answering."""

    try:
        snapshot = getattr(stream, "current_message_snapshot", None)
        usage = getattr(snapshot, "usage", None)
        if usage is None:
            return
        got = sum(len(str(getattr(b, "text", "") or getattr(b, "thinking", "") or ""))
                  for b in getattr(snapshot, "content", None) or [])
        out = max(int(getattr(usage, "output_tokens", 0) or 0), got // 4)
        estimate = SimpleNamespace(input_tokens=int(getattr(usage, "input_tokens", 0) or 0), output_tokens=out,
                                   cache_read_input_tokens=int(getattr(usage, "cache_read_input_tokens", 0) or 0),
                                   cache_creation_input_tokens=int(getattr(usage, "cache_creation_input_tokens", 0) or 0))
        served = str(getattr(snapshot, "model", model) or model)
        usd = cost(served, estimate, prices_for(ctx, served, cfg.get("usd_per_mtok")))
        record_cost(ctx, stage=stage, provider="anthropic", operation=f"{model} (cortada)", usd=usd,
                    details={"inputTokens": estimate.input_tokens, "outputTokens": out, "estimated": True})
    except Exception as error:                           # the note of what was spent never hides the real failure
        print(f"   Claude: no pude apuntar el gasto de la respuesta cortada ({type(error).__name__})")


def ask(ctx: RunContext, *, stage: str, system: str, content: str | list[dict[str, Any]], cfg: dict[str, Any],
        max_tokens: int = 16000, schema: dict[str, Any] | None = None,
        client: Any = None) -> tuple[str, float]:
    """One request to Claude, streamed (long scripts never hit the HTTP timeout): (the reply's text, its dollars).
    `schema`: the reply is JSON that meets it (structured outputs). On a policy decline the API retries the same
    request on another model by itself (server-side fallbacks); a reply cut short or declined in the end raises."""

    model = str(cfg.get("model") or DEFAULT_MODEL)
    from .budget import before_paid_call

    before_paid_call(ctx)
    if client is None:
        import anthropic

        client = anthropic.Anthropic(api_key=ctx.env("ANTHROPIC_API_KEY"), max_retries=2)
    effort = cfg.get("effort", "high")
    # effort «none»: not sent at all (Haiku, 27-11: a model that does not take it would fail every request)
    output: dict[str, Any] = {} if str(effort).lower() in ("none", "", "false") or effort is None else {"effort": str(effort)}
    if schema is not None:
        output["format"] = {"type": "json_schema", "schema": plain_schema(schema)}
    attempts = max(1, int(cfg.get("network_retries", 3)) + 1)
    # all the attempts together: a streamed reply kept alive never trips the HTTP timeout (27-11: two hours)
    deadline = time.monotonic() + float(cfg.get("deadline_seconds", 1800))

    def one() -> Any:
        with client.beta.messages.stream(
            model=model, max_tokens=max_tokens, betas=[FALLBACK_BETA], fallbacks="default",
            system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],   # the same rules
            messages=[{"role": "user", "content": content}], **({"output_config": output} if output else {}),
        ) as stream:
            try:
                return stream.get_final_message()
            except Exception:
                _charge_cut(ctx, stage, model, stream, cfg)
                raise

    for attempt in range(attempts):
        left = deadline - time.monotonic()
        try:
            if left <= 0:
                raise TimeoutError
            reply = _within(left, one)
            break
        except TimeoutError:
            raise ClaudeError(f"{model} no respondió a tiempo ({cfg.get('deadline_seconds', 1800)} s)") from None
        except Exception as error:
            # 27-11: «peer closed connection without sending complete message body» in the middle of a streamed
            # reply failed three videos in a row and paused the queue: a cut connection is asked again
            if attempt + 1 >= attempts or not transient(error):
                raise
            wait = float(cfg.get("network_wait_seconds", 10)) * (attempt + 1)
            print(f"   Claude: conexión cortada ({type(error).__name__}); otra vez en {wait:.0f} s")
            time.sleep(wait)
    usd = charge(ctx, stage, str(getattr(reply, "model", model) or model), reply.usage, cfg.get("usd_per_mtok"))
    if reply.stop_reason == "refusal":
        raise ClaudeError(f"{model} no quiso responder ({getattr(reply.stop_details, 'category', None) or 'sin motivo'})")
    if reply.stop_reason == "max_tokens":
        raise ClaudeError(f"{model} cortó la respuesta (max_tokens={max_tokens})")
    if reply.stop_reason == "schema_enforcement_failed":     # a 200 whose JSON never met the schema: not to be used
        raise ClaudeError(f"{model} no cumplió el esquema JSON")
    text = "".join(block.text for block in reply.content if block.type == "text").strip()
    if not text:
        raise ClaudeError(f"{model} respondió sin texto")
    return text, usd


def _on(value: Any) -> bool:
    return str(value).strip().lower() in ("1", "true", "yes", "si", "sí", "on")


# models that answer 400 to thinking «disabled»: they always think, and only the effort says how much
ALWAYS_THINK = re.compile(r"^claude-(?:opus-5-[5-9]|sonnet-5-[5-9]|fable-|mythos-)")
THINKING_ROOM = 16000                # max_tokens counts the thinking too: 4000 would cut the answer


def always_thinks(model: Any) -> bool:
    return bool(ALWAYS_THINK.match(str(model or "")))


def request_options(cfg: dict[str, Any]) -> dict[str, Any]:
    """thinking and effort of the vision and planner calls: thinking off and effort low unless the section says
    otherwise (claude_thinking, claude_effort). Haiku 5.5 takes thinking off only at effort high or below; the models
    that cannot turn it off (always_thinks) are asked with it on."""

    on = _on(cfg.get("claude_thinking", False)) or always_thinks(cfg.get("model"))
    thinking = {"type": "adaptive"} if on else {"type": "disabled"}
    effort = str(cfg.get("claude_effort") or "low").strip().lower()
    return {"thinking": thinking, "output_config": {"effort": effort}}


def cache_tag(cfg: dict[str, Any]) -> list[Any]:
    """What of claude_thinking / claude_effort goes into a cache key: only what the config sets, so the answers
    cached before these options existed are still found (and not paid again)."""

    return [[k, cfg[k]] for k in ("claude_thinking", "claude_effort") if cfg.get(k) is not None]


def _schema_refused(error: BaseException) -> bool:
    text = f"{type(error).__name__}: {error}".lower()
    return type(error).__name__ == "BadRequestError" and any(w in text for w in ("schema", "output_format", "format"))


ATTEMPTS = 2


def _check(data: Any, schema: dict[str, Any], where: str = "") -> None:
    """The JSON schema's own rules (type, required, enum, items) on a reply: a ValueError when it does not hold
    (counted as one of the ATTEMPTS, like a reply that is not JSON)."""

    kind = schema.get("type")
    types_ = {"object": dict, "array": list, "string": str, "boolean": bool, "integer": int, "number": (int, float)}
    if kind in types_ and (not isinstance(data, types_[kind]) or (kind in ("integer", "number") and isinstance(data, bool))):
        raise ValueError(f"{where or 'respuesta'}: no es {kind}")
    if "enum" in schema and data not in schema["enum"]:
        raise ValueError(f"{where or 'respuesta'}: {data!r} fuera de {schema['enum']}")
    if kind == "object":
        for name in schema.get("required") or []:
            if name not in data:
                raise ValueError(f"{where or 'respuesta'}: falta «{name}»")
        for name, sub in (schema.get("properties") or {}).items():
            if name in data:
                _check(data[name], sub, f"{where}.{name}" if where else name)
    if kind == "array" and isinstance(schema.get("items"), dict):
        for n, item in enumerate(data):
            _check(item, schema["items"], f"{where}[{n}]")


def ask_json(ctx: Any, *, stage: str, system: str, content: str | list[dict[str, Any]], cfg: dict[str, Any],
             output: Any = None, max_tokens: int = 8000, client: Any = None,
             schema: dict[str, Any] | None = None) -> tuple[dict[str, Any], float]:
    """One JSON answer from Claude for the judge (vision) and the planner: (the parsed object, its dollars).

    `content`: the same text and images, in the same order, as the OpenAI request (each text right before its
    image). `output`: a Pydantic model → `beta.messages.parse` with it as `output_format`; if the API refuses the
    schema, the JSON is asked as text and validated here. `schema` (a JSON schema, for the calls that have no Pydantic
    model: the scene index, the cold open's check, the QA review): structured output with it; if refused, the schema
    goes in words. Without either, JSON as text. Thinking off and effort
    low (request_options). A reply cut at max_tokens is asked again with twice the room. At most ATTEMPTS (2)
    requests; the client: 600 s timeout and one retry of its own for network errors."""

    from pydantic import ValidationError

    from .budget import before_paid_call
    from .llm import parse_json_reply

    model = str(cfg.get("model") or DEFAULT_MODEL)
    before_paid_call(ctx)
    if client is None:
        import anthropic

        client = anthropic.Anthropic(api_key=ctx.env("ANTHROPIC_API_KEY"), timeout=600.0, max_retries=1)
    options = request_options({**cfg, "model": model})
    structured = output is not None
    formatted = schema is not None and output is None        # the JSON schema sent as output_config.format
    tokens = max(int(max_tokens), THINKING_ROOM) if always_thinks(model) else int(max_tokens)
    spent = 0.0
    problem = "sin respuesta"
    for _ in range(ATTEMPTS):
        rules = system
        if output is not None and not structured:          # the schema refused: asked in words, checked here
            rules += ("\n\nDevuelve SOLO un objeto JSON que cumpla este esquema JSON, sin nada más:\n"
                      + json.dumps(output.model_json_schema(), ensure_ascii=False))
        elif schema is not None and output is None and not formatted:
            rules += ("\n\nDevuelve SOLO un objeto JSON que cumpla este esquema JSON, sin nada más:\n"
                      + json.dumps(schema, ensure_ascii=False))
        elif output is None and schema is None:
            rules += "\n\nDevuelve SOLO el objeto JSON, sin nada más."
        extra = dict(options)
        if formatted:
            extra["output_config"] = {**options["output_config"],
                                      "format": {"type": "json_schema", "schema": plain_schema(schema)}}
        request = dict(model=model, max_tokens=tokens, messages=[{"role": "user", "content": content}],
                       system=[{"type": "text", "text": rules, "cache_control": {"type": "ephemeral"}}], **extra)
        try:
            reply = (client.beta.messages.parse(output_format=output, **request) if structured
                     else client.beta.messages.create(**request))
        except ValidationError as error:                   # parse() checks the reply against the model
            problem = f"JSON que no cumple el esquema: {str(error)[:200]}"
            continue
        except Exception as error:
            if structured and _schema_refused(error):
                structured, problem = False, f"esquema no aceptado ({str(error)[:200]})"
                continue
            if formatted and _schema_refused(error):
                formatted, problem = False, f"esquema no aceptado ({str(error)[:200]})"
                continue
            raise
        spent += charge(ctx, stage, str(getattr(reply, "model", model) or model), reply.usage, cfg.get("usd_per_mtok"))
        if reply.stop_reason == "refusal":
            raise ClaudeError(f"{model} no quiso responder ({getattr(reply.stop_details, 'category', None) or 'sin motivo'})")
        if reply.stop_reason == "max_tokens":
            problem = f"respuesta cortada (max_tokens={tokens})"
            tokens *= 2
            continue
        if reply.stop_reason == "schema_enforcement_failed":     # a 200 whose JSON never met the schema: asked again
            problem = "JSON que no cumple el esquema (schema_enforcement_failed)"
            continue
        parsed = getattr(reply, "parsed_output", None) if structured else None
        if parsed is not None:
            return parsed.model_dump(), spent
        text = "".join(getattr(b, "text", "") for b in reply.content if getattr(b, "type", "") == "text").strip()
        try:
            data = parse_json_reply(text)
            if output is not None:
                data = output.model_validate(data).model_dump()
            elif schema is not None:
                _check(data, schema)
        except (ValueError, ValidationError) as error:      # json.JSONDecodeError is a ValueError
            problem = f"JSON inválido: {str(error)[:200]}"
            continue
        if not isinstance(data, dict):
            problem = "JSON que no es un objeto"
            continue
        return data, spent
    raise ClaudeError(f"{model}: sin JSON válido en {ATTEMPTS} intentos ({problem})")


def vision_json(ctx: Any, *, stage: str, model: str, system: str, parts: list[str | bytes], schema: dict[str, Any],
                cfg: dict[str, Any], max_tokens: int = 4000) -> tuple[dict[str, Any], float]:
    """The smaller vision calls (scene index, cold open's check, QA review) on Claude: `parts` are texts and JPEG/PNG
    bytes in the order the OpenAI request had them. Thinking off, effort low; Claude's prices (anthropic.prices,
    or the section's claude_usd_per_mtok)."""

    content = [image_block(p) if isinstance(p, (bytes, bytearray)) else {"type": "text", "text": str(p)} for p in parts]
    options = {"model": model, "claude_thinking": cfg.get("claude_thinking"), "claude_effort": cfg.get("claude_effort"),
               "usd_per_mtok": cfg.get("claude_usd_per_mtok")}
    return ask_json(ctx, stage=stage, system=system, content=content, cfg=options, schema=schema,
                    max_tokens=int(cfg.get("claude_max_tokens", max_tokens)))
