"""Model transport: text, vision and image calls on the configured backends.

- text + vision: the LiteLLM gateway, the NVIDIA NIM model chains (per-role
  fallback, key rotation, one deadline per call), Gemini or Cloudflare Workers AI
- images: OpenAI, fal.ai, Cloudflare FLUX.2 (`cf_image`) or the gateway's chat
  image model

`parse_json_reply` is the one parser for model answers that should be JSON.
"""
import base64
import functools
import itertools
import json
import logging
import mimetypes
import os
import re
import threading
import time
from pathlib import Path

from openai import OpenAI

from . import config, qwen_bridge
from .imutil import ensure_raster
from .logs import timed

log = logging.getLogger("ica.llm")

_client = None

_IMG_SYS = (
    "You are an image generator inside an ad-creation pipeline. "
    "Output ONLY the generated image — no commentary, no markdown text besides the image."
)


def client() -> OpenAI:
    global _client
    if _client is None:
        _client = OpenAI(base_url=config.LLM_BASE, api_key=config.LITELLM_KEY or "no-key", timeout=300.0)
    return _client


# --- backwards-compatible accessors -----------------------------------------
def pro():
    return client()


def flash():
    return client()


def _b64(path: str | Path) -> tuple[str, str]:
    p = Path(path)
    mime = mimetypes.guess_type(p.name)[0] or "image/png"
    return mime, base64.b64encode(p.read_bytes()).decode()


def img_part(path: str | Path, detail: str = "high") -> dict:
    mime, data = _b64(path)
    return {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{data}", "detail": detail}}


_THINK = re.compile(r"<think>[\s\S]*?</think>", re.I)
_FENCE = re.compile(r"^```(?:json)?\s*|```\s*$", re.M)


def _first_object(text: str) -> str | None:
    """The first balanced {...} in text (braces inside strings do not count)."""
    start = text.find("{")
    while start >= 0:
        depth, in_str, esc = 0, False, False
        for i in range(start, len(text)):
            ch = text[i]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
                continue
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return text[start: i + 1]
        start = text.find("{", start + 1)
    return None


def _loads_dict(blob: str) -> dict | None:
    try:
        data = json.loads(blob)
    except ValueError:
        return None  # not JSON: the caller looks further
    return data if isinstance(data, dict) else None


def parse_json_reply(text: str | None) -> dict:
    """A model's JSON answer: <think> blocks and code fences stripped, the first
    balanced object parsed. Raises ValueError when the reply holds no object."""
    body = _FENCE.sub("", _THINK.sub("", text or "")).strip()
    whole = _loads_dict(body)
    if whole is not None:
        return whole
    rest = body
    while (blob := _first_object(rest)) is not None:
        data = _loads_dict(blob)
        if data is not None:
            return data
        rest = rest[rest.find(blob) + 1:]  # a malformed object: try the next one
    raise ValueError(f"no JSON object in the reply: {body[:80]!r}")


def _retry(fn, attempts: int = 4):
    delay = 2.0
    for i in range(attempts):
        try:
            return fn()
        except Exception as e:
            if i == attempts - 1:
                raise
            msg = str(e)
            if "429" in msg or "rate" in msg.lower() or "timeout" in msg.lower() or "503" in msg or "502" in msg:
                time.sleep(delay + i * 2)
                continue
            raise


_ALIASES = ("flash", "thinking", "pro", "")


def _resolve_model(model: str) -> str:
    # "flash"/"thinking"/"pro" are legacy aliases for the configured default
    return config.LLM_MODEL if model in _ALIASES else model


# --- NVIDIA NIM (OpenAI-compatible) -------------------------------------------
_nv_clients: dict = {}
NV_SDK_RETRIES = 0  # retries are ours (rate-limit waits + the model chain); the SDK's would multiply the timeout
NV_RATE_RETRIES = 3  # a model every key rate-limits is waited out this many times
# one call (every model, key and wait of the chain) gives up after this long
NV_CALL_DEADLINE_S = float(os.getenv("NVIDIA_CALL_DEADLINE_S", "480"))
# each model after the one being tried keeps this much of the deadline (at most
# a quarter of it), so a model that hangs cannot starve the rest of the chain
NV_MODEL_RESERVE_S = float(os.getenv("NVIDIA_MODEL_RESERVE_S", "90"))
NV_MIN_SLOT_S = 30.0
# vision calls (judges, placement) are short looks: a chain that cannot answer
# in this long hands over to Cloudflare vision instead of stalling the job
NV_VISION_DEADLINE_S = float(os.getenv("NVIDIA_VISION_DEADLINE_S", "120"))
# a model that just had an outage (5xx, timeout) is skipped for this long, so
# the next call does not wait it out again
NV_COOLDOWN_S = float(os.getenv("NVIDIA_MODEL_COOLDOWN_S", "300"))
_nv_cooling: dict[str, float] = {}
_nv_cooling_lock = threading.Lock()
_nv_counter = itertools.count()
_nv_counter_lock = threading.Lock()


def _nv_turn() -> int:
    """A rising number per call: calls start at different keys (round robin)."""
    with _nv_counter_lock:
        return next(_nv_counter)


def reset_model_cooldowns() -> None:
    with _nv_cooling_lock:
        _nv_cooling.clear()


def _cool(model: str) -> None:
    with _nv_cooling_lock:
        _nv_cooling[model] = time.monotonic() + NV_COOLDOWN_S


def _cooling(model: str) -> bool:
    with _nv_cooling_lock:
        return _nv_cooling.get(model, 0.0) > time.monotonic()


def _nv_outage(e: Exception) -> bool:
    """The model itself is down or hung (not a bad reply): cool it down."""
    s = str(e).lower()
    # NIM answers 400 "DEGRADED function cannot be invoked" for a model that is down
    return any(k in s for k in ("timed out", "timeout", "error code: 5", "content safety", "degraded function"))


def _nv_client(key: str) -> OpenAI:
    if key not in _nv_clients:
        _nv_clients[key] = OpenAI(
            base_url=config.NVIDIA_BASE, api_key=key, timeout=config.NVIDIA_TIMEOUT_S, max_retries=NV_SDK_RETRIES
        )
    return _nv_clients[key]


def _use_nvidia() -> bool:
    return config.resolve_text_backend() == "nvidia" and bool(config.NVIDIA_API_KEYS)


def _nv_models(role: str, model: str) -> list[str]:
    """An explicit NIM model id ("vendor/model") is used as is; an alias or a
    gateway-only name such as "kimi-latest" picks the role's chain."""
    if model not in _ALIASES and "/" in model:
        return [model]
    return config.NVIDIA_VISION_MODELS if role == "vision" else config.NVIDIA_TEXT_MODELS


def _nv_transient(e: Exception) -> bool:
    """Errors the whole platform throws for a while: waiting beats switching
    models (they all fail the same way) and beats falling back to templates."""
    s = str(e)
    # a 503 'queue max_wait_ms' is one busy model: hand over instead (not here)
    return "429" in s or "Connection error" in s or ("Error code: 503" in s and "temporarily unavailable" in s)


def _nv_unusable(r) -> str:
    """Why a reply cannot be used ('' when it can): no content and no tool
    call, or cut off at max_tokens (half a JSON object parses as nothing)."""
    choice = r.choices[0]
    if getattr(choice, "finish_reason", None) == "length":
        return "reply cut off at max_tokens"
    msg = choice.message
    if not (msg.content or getattr(msg, "tool_calls", None)):
        return "empty reply"
    return ""


class _Deadline:
    def __init__(self, seconds: float):
        self.end = time.monotonic() + seconds

    def left(self) -> float:
        return self.end - time.monotonic()


def _nv_extra(role: str, m: str) -> dict:
    if role == "vision" and not config.NVIDIA_VISION_THINKING and "nemotron" in m:
        # nemotron reasons before answering: 400+ hidden tokens (and empty content
        # when max_tokens is small) per judge call; looking needs no long thought
        return {"extra_body": {"chat_template_kwargs": {"enable_thinking": False}}}
    return {}


def _nv_waits_out(role: str, e: Exception) -> bool:
    """Text waits a platform outage out (it has no other provider); vision
    hands the model over at once: the next model (and, for chat_vision,
    Cloudflare) answers, and a judge that stalls for minutes stalls the job."""
    if role == "vision" and "content safety" in str(e).lower():
        return False
    return _nv_transient(e)


def _nv_try_model(m: str, keys: list[str], role: str, kwargs: dict, deadline: _Deadline, reserve: float = 0.0):
    """One model on every key: a rate-limited key hands over to the next key;
    only when every key is rate-limited does the call wait. Returns the reply,
    or raises the error that sends the chain to the next model. `reserve`
    seconds of the deadline are left for the models after this one."""
    cap = float(kwargs["timeout"])
    for wait in range(NV_RATE_RETRIES + 1):
        limited: Exception | None = None
        for key in keys:
            left = deadline.left()
            if left <= 0:
                raise TimeoutError(f"nvidia call deadline ({NV_CALL_DEADLINE_S:.0f}s) passed")
            try:
                slot = max(left - reserve, min(left, NV_MIN_SLOT_S))
                r = _nv_client(key).chat.completions.create(
                    model=m, **{**kwargs, "timeout": min(cap, slot)}, **_nv_extra(role, m))
            except Exception as e:  # noqa: BLE001 - every SDK error is judged below
                if not _nv_waits_out(role, e):
                    raise
                limited = e
                continue
            why = _nv_unusable(r)
            if why:
                raise RuntimeError(why)
            return r
        if wait == NV_RATE_RETRIES:
            raise limited
        # every key is rate limited (parallel jobs) or the platform hiccups
        time.sleep(min(config.NVIDIA_RATE_WAIT_S * (wait + 1), max(0.0, deadline.left())))
    raise RuntimeError("unreachable")


def _nv_complete(role: str, model: str, has_fallback: bool = False, **kwargs):
    """Try each model of the role's chain until one answers, within one
    deadline for the whole call. Each call starts at the next key.
    `has_fallback`: the caller can ask another provider (chat_vision asks
    Cloudflare), so a short deadline and cooled-down models apply."""
    cap = config.NVIDIA_TEXT_TIMEOUT_S if role == "text" else config.NVIDIA_TIMEOUT_S
    kwargs["timeout"] = min(float(kwargs.get("timeout") or cap), cap)
    keys = list(config.NVIDIA_API_KEYS)
    turn = _nv_turn() % len(keys)
    keys = keys[turn:] + keys[:turn]
    limit = NV_VISION_DEADLINE_S if has_fallback else NV_CALL_DEADLINE_S
    deadline = _Deadline(limit)
    last: Exception | None = None
    chain = _nv_models(role, model)
    # a model that just had an outage is skipped. When every model is cooling,
    # a caller with another provider (chat_vision asks Cloudflare) hands over;
    # text and the edit agent have none, so they try the whole chain again.
    live = [m for m in chain if not _cooling(m)]
    if not live:
        if has_fallback:
            raise RuntimeError(f"all NVIDIA models for {role} are cooling down after recent outages: {chain}")
        live = chain
    share = min(NV_MODEL_RESERVE_S, limit / 4)
    for i, m in enumerate(live):
        if deadline.left() <= 0:
            break
        try:
            # the later models together never take more than half the deadline
            reserve = min(share * (len(live) - i - 1), limit / 2)
            return _nv_try_model(m, keys, role, kwargs, deadline, reserve=reserve)
        except TimeoutError as e:
            last = e
            _cool(m)
            break
        except Exception as e:  # noqa: BLE001 - busy, timed out or unusable: next model
            last = e
            if has_fallback and "content safety screening" in str(e).lower():
                # NVIDIA's image screening is shared by every vision model: the
                # rest of the chain fails the same way, so hand over at once
                for other in chain:
                    _cool(other)
                break
            if _nv_outage(e):
                _cool(m)
            log.warning("nvidia %s failed (%s); trying the next model", m, str(e)[:120])
    if deadline.left() <= 0 and not isinstance(last, TimeoutError):
        last = TimeoutError(f"nvidia call deadline ({limit:.0f}s) passed after: {last}")
    raise RuntimeError(f"all NVIDIA models failed for {role}: {last}")


_cf_clients: dict = {}


def _cf_client() -> OpenAI:
    """Cloudflare Workers AI through its OpenAI-compatible endpoint (tool calls
    work there; the native /ai/run endpoint is used for plain text and vision)."""
    key = (config.CLOUDFLARE_ACCOUNT_ID, config.CLOUDFLARE_API_TOKEN)
    if key not in _cf_clients:
        _cf_clients[key] = OpenAI(
            base_url=f"https://api.cloudflare.com/client/v4/accounts/{config.CLOUDFLARE_ACCOUNT_ID}/ai/v1",
            api_key=config.CLOUDFLARE_API_TOKEN, timeout=240.0, max_retries=0,
        )
    return _cf_clients[key]


_gemini_clients: dict = {}


def _gemini_client() -> OpenAI:
    """Gemini through Google's OpenAI-compatible endpoint (tool calls work there)."""
    if config.GEMINI_KEY not in _gemini_clients:
        _gemini_clients[config.GEMINI_KEY] = OpenAI(
            base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
            api_key=config.GEMINI_KEY, timeout=240.0, max_retries=0,
        )
    return _gemini_clients[config.GEMINI_KEY]


def _gemini_complete(role: str, **kwargs):
    from .llm_messages import for_gemini

    kwargs.pop("cf_model", None)
    kwargs["model"] = config.GEMINI_AGENT_MODEL
    kwargs["messages"] = for_gemini(kwargs["messages"])
    with timed(log, f"{role} call (gemini, {kwargs['model']})"):
        return _gemini_client().chat.completions.create(**kwargs)


def _complete(role: str, model: str, has_fallback: bool = False, **kwargs):
    """One chat completion on the configured backend (litellm gateway, NVIDIA
    or Cloudflare)."""
    from .llm_messages import for_openai

    cf_model = kwargs.pop("cf_model", "")
    if config.resolve_text_backend() == "gemini" and config.GEMINI_KEY:
        return _gemini_complete(role, **kwargs)
    kwargs["messages"] = for_openai(kwargs["messages"])
    if config.resolve_text_backend() == "cloudflare" and _use_cf():
        kwargs["model"] = cf_model or (config.CF_LLM_VISION_MODEL if role == "vision" else config.CF_LLM_TEXT_MODEL)
        with timed(log, f"{role} call (cloudflare, {kwargs['model']})"):
            return _cf_client().chat.completions.create(**kwargs)
    if _use_nvidia():
        with timed(log, f"{role} call (nvidia, {model})"):
            return _nv_complete(role, model, has_fallback=has_fallback, **kwargs)
    kwargs["model"] = _resolve_model(model)
    if kwargs["model"].startswith("open"):
        kwargs["reasoning_effort"] = "none"
    with timed(log, f"{role} call ({kwargs['model']})"):
        return client().chat.completions.create(**kwargs)


def _has(provider: str) -> bool:
    """The provider has credentials."""
    return {
        "nvidia": bool(config.NVIDIA_API_KEYS),
        "gemini": bool(config.GEMINI_KEY),
        "cloudflare": _use_cf(),
        "litellm": bool(config.LITELLM_KEY),
        "qwen": qwen_bridge.available(),
    }.get(provider, False)


def _provider_order() -> list[str]:
    """The configured backend first, then LLM_FALLBACKS, each only with credentials."""
    primary = config.resolve_text_backend()
    order = [primary] + [p for p in config.LLM_FALLBACKS if p != primary]
    return [p for p in order if _has(p)] or [primary]


def _ask(provider: str, role: str, system: str, user, model: str, json_mode: bool, temperature: float,
         timeout: float, attempts: int, has_fallback: bool) -> str:
    """One text or vision question to one provider; raises when it cannot answer."""
    vision = role == "vision"
    if provider == "gemini":
        return _gemini_ask(system, user, json_mode=json_mode, vision=vision, temperature=temperature)
    if provider == "cloudflare":
        return _cf_ask(system, user, json_mode=json_mode, vision=vision)
    if provider == "qwen":
        with timed(log, f"{role} call (qwen bridge)"):
            return qwen_bridge.ask(system, user, json_mode=json_mode)
    msgs = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": user}]
    kwargs = dict(messages=msgs, temperature=temperature, timeout=timeout, max_tokens=8192)
    if json_mode:
        kwargs["response_format"] = {"type": "json_object"}
    if provider == "nvidia":
        if not vision:
            kwargs["max_tokens"] = config.NVIDIA_TEXT_MAX_TOKENS
        # the NVIDIA chain has its own key rotation, waits and deadline
        with timed(log, f"{role} call (nvidia, {model})"):
            r = _nv_complete(role, model, has_fallback=has_fallback, **kwargs)
        return r.choices[0].message.content or ""

    def run():  # the litellm gateway
        kw = {**kwargs, "model": _resolve_model(model)}
        if kw["model"].startswith("open"):
            kw["reasoning_effort"] = "none"
        with timed(log, f"{role} call ({kw['model']})"):
            return client().chat.completions.create(**kw)

    return _retry(run, attempts=attempts).choices[0].message.content or ""


def _ask_in_order(role: str, system: str, user, model: str, json_mode: bool, temperature: float,
                  timeout: float, attempts: int) -> str:
    """Each provider in turn until one answers (a provider that is down, out of
    quota or out of models hands over to the next); the last error otherwise."""
    order = _provider_order()
    last: Exception | None = None
    for i, provider in enumerate(order):
        more = i < len(order) - 1
        try:
            # a vision call with somewhere else to go gives NVIDIA a short deadline
            return _ask(provider, role, system, user, model, json_mode, temperature, timeout, attempts,
                        has_fallback=more and role == "vision")
        except Exception as e:  # noqa: BLE001 - any failure hands over to the next provider
            last = e
            if more:
                log.warning("%s %s unavailable (%s); using %s", provider, role, str(e)[:160], order[i + 1])
    raise last if last else RuntimeError(f"no {role} provider configured")


def chat_text(system: str, user: str, model: str = "flash", json_mode: bool = False, timeout: float = 300.0, attempts: int = 4, temperature: float = 0.4) -> str:
    return _ask_in_order("text", system, user, model, json_mode, temperature, timeout, attempts)


def chat_vision(system: str, parts: list[dict], model: str = "flash", json_mode: bool = False, timeout: float = 300.0, attempts: int = 4) -> str:
    return _ask_in_order("vision", system, parts, model, json_mode, 0.3, timeout, attempts)


def _tool_call_entry(tc) -> dict:
    """A tool call as it goes back to the model next round. Provider extras ride
    along: Gemini 3 refuses (400) a tool call returned without its
    extra_content.google.thought_signature."""
    entry = {"id": tc.id, "type": "function", "function": {"name": tc.function.name, "arguments": tc.function.arguments or "{}"}}
    extra = getattr(tc, "extra_content", None)
    if extra:
        entry["extra_content"] = extra
    return entry


def chat_agent(
    system: str,
    user: str,
    tools: list[dict],
    dispatch,  # (name: str, args: dict) -> str
    model: str = "pro",
    max_rounds: int = 8,
    timeout: float = 300.0,
    should_stop=None,  # () -> bool, checked after each round of tool calls
) -> str:
    """One-off tool-calling loop on a single user message; returns the final
    assistant text (see run_agent)."""
    answer, _ = run_agent(system, [{"role": "user", "content": user}], tools, dispatch, model=model,
                          max_rounds=max_rounds, timeout=timeout, should_stop=should_stop)
    return answer


def _agent_round(msgs: list[dict], tools: list[dict], model: str, timeout: float, last: bool):
    kwargs = dict(messages=msgs, temperature=0.4, max_tokens=8192, timeout=timeout)
    if tools:
        kwargs["tools"] = tools
        if last:
            kwargs["tool_choice"] = "none"
    try:
        # its tools hand back asset images, so the agent needs a vision model
        run = lambda: _complete("vision", model, cf_model=config.CF_LLM_AGENT_MODEL, **kwargs)  # noqa: E731
        return run() if _use_nvidia() else _retry(run, attempts=3)
    except Exception as e:  # noqa: BLE001 - the primary is down: Gemini calls the tools instead
        if not config.GEMINI_KEY or config.resolve_text_backend() == "gemini" or "gemini" not in config.LLM_FALLBACKS:
            raise
        log.warning("agent model unavailable (%s); using gemini", str(e)[:160])
        return _gemini_complete("agent", **kwargs)


def run_agent(
    system: str,
    history: list[dict],
    tools: list[dict],
    dispatch,  # (name: str, args: dict) -> str | list (content parts)
    model: str = "pro",
    max_rounds: int = 8,
    timeout: float = 300.0,
    should_stop=None,  # () -> bool, checked after each round of tool calls
) -> tuple[str, list[dict]]:
    """Tool-calling loop over a conversation (OpenAI-format messages, see
    llm_messages). The model calls tools and finishes with its answer; the last
    round forces a plain answer so browsing never starves the conclusion.
    Returns (final text, the messages this turn added: tool calls, results and
    the answer) so the caller can keep the conversation."""
    head = [{"role": "system", "content": system}] if system else []
    added: list[dict] = []
    rounds = max(1, max_rounds)
    for i in range(rounds):
        r = _agent_round([*head, *history, *added], tools, model, timeout, last=i == rounds - 1)
        m = r.choices[0].message
        if not m.tool_calls:
            answer = m.content or ""
            added.append({"role": "assistant", "content": answer})
            return answer, added
        added.append({"role": "assistant", "content": m.content or "", "tool_calls": [_tool_call_entry(tc) for tc in m.tool_calls]})
        for tc in m.tool_calls:
            try:
                args = json.loads(tc.function.arguments or "{}")
            except (TypeError, ValueError):
                args = {}
            try:
                result = dispatch(tc.function.name, args)
            except Exception as e:  # noqa: BLE001 - the model sees the failure and can recover
                result = f"tool error: {e}"
            if isinstance(result, list):
                # content parts (e.g. an asset image) — tool ack + a user turn carrying them
                added.append({"role": "tool", "tool_call_id": tc.id, "content": "(see the attached image)"})
                added.append({"role": "user", "content": result})
            else:
                added.append({"role": "tool", "tool_call_id": tc.id, "content": str(result)})
        if should_stop is not None and should_stop():
            return "", added  # a tool ended the turn (e.g. a question now waits for the user)
    return "", added


# --- text+vision backends ----------------------------------------------------
def _cf_json_fields(payload) -> str:
    """Worker AI /ai/run/<chat-model> returns {'result': {'response': '...'}}."""
    res = payload.get("result") or {}
    txt = res.get("response") or res.get("text") or ""
    if not isinstance(txt, str):
        # JSON mode hands the object back already parsed: send it on as JSON
        # (str() gave a Python repr with single quotes that no parser reads)
        txt = json.dumps(txt)
    return txt


def _cf_text_call(model: str, messages: list[dict], max_tokens: int = 4096, temperature: float = 0.4, json_mode: bool = False) -> str:
    import json as _json

    import httpx

    url = f"https://api.cloudflare.com/client/v4/accounts/{config.CLOUDFLARE_ACCOUNT_ID}/ai/run/{model}"
    headers = {"Authorization": f"Bearer {config.CLOUDFLARE_API_TOKEN}", "Content-Type": "application/json"}
    body: dict = {"messages": messages, "max_tokens": max_tokens, "temperature": temperature}
    if json_mode:
        body["response_format"] = {"type": "json_object"}

    def run():
        r = httpx.post(url, headers=headers, json=body, timeout=240.0)
        if r.status_code == 429 or r.status_code >= 500:
            raise RuntimeError(f"cf transient {r.status_code}: {r.text[:120]}")
        if r.status_code != 200:
            raise RuntimeError(f"cf {r.status_code}: {r.text[:300]}")
        return _cf_json_fields(r.json())

    return _retry(run, attempts=3)


def _cf_ask(system: str, user, size_notes: str = "", json_mode: bool = False, vision: bool = False) -> str:
    """CF Workers AI text/vision call. `user` may be a string or a content-parts list
    ({"type": "text"|"image_url", ...}); image parts are flattened to messages."""
    model = config.CF_LLM_VISION_MODEL if vision else config.CF_LLM_TEXT_MODEL
    user_txt_parts: list[str] = []
    extra_imgs: list[dict] = []
    if isinstance(user, str):
        user_txt_parts.append(user)
    else:
        for p in user:
            if not isinstance(p, dict):
                user_txt_parts.append(str(p))
                continue
            if p.get("type") == "text":
                user_txt_parts.append((p.get("text") or ""))
            elif p.get("type") == "image_url":
                extra_imgs.append(p)
    msgs: list[dict] = []
    if system:
        msgs.append({"role": "system", "content": system})
    # CF vision endpoints accept image_url parts directly, so assemble OpenAI-style content
    if extra_imgs and vision:
        content: list[dict] = [{"type": "text", "text": "\n".join(t for t in user_txt_parts if t) + (f"\n{size_notes}" if size_notes else "")}]
        content.extend(extra_imgs)
        msgs.append({"role": "user", "content": content})
    else:
        txt = "\n".join(t for t in user_txt_parts if t)
        if size_notes:
            txt += f"\n{size_notes}"
        msgs.append({"role": "user", "content": txt})
    return _cf_text_call(model, msgs, json_mode=json_mode)


def _gemini_text_call(model: str, parts: list[dict], system: str = "", json_mode: bool = False,
                      temperature: float = 0.4) -> str:
    """Gemini generateContent: parts are {"text": str} or {"inline_data": {"mime_type", "data"}}."""
    import base64
    import json as _json

    import httpx

    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    headers = {"x-goog-api-key": config.GEMINI_KEY, "Content-Type": "application/json"}
    body: dict = {"contents": [{"role": "user", "parts": parts}]}
    if system:
        body["systemInstruction"] = {"parts": [{"text": system}]}
    # thinking models reason before answering: leave room for the answer
    gc: dict = {"maxOutputTokens": config.NVIDIA_TEXT_MAX_TOKENS, "temperature": temperature}
    if json_mode:
        gc["responseMimeType"] = "application/json"
    body["generationConfig"] = gc

    def run():
        r = httpx.post(url, headers=headers, json=body, timeout=240.0)
        if r.status_code == 429 and _DAILY_QUOTA in r.text:
            raise GeminiSpent(f"gemini {model} quota spent for today")
        if r.status_code == 429 or r.status_code >= 500:
            raise RuntimeError(f"gemini transient {r.status_code}: {r.text[:140]}")
        if r.status_code != 200:
            raise RuntimeError(f"gemini {r.status_code}: {r.text[:300]}")
        data = r.json()
        cand = (data.get("candidates") or [{}])[0]
        out = "".join(p.get("text", "") for p in ((cand.get("content") or {}).get("parts") or []))
        if not out:
            raise RuntimeError(f"gemini empty: {str(data)[:220]}")
        return out

    return _retry(run, attempts=3)


_DAILY_QUOTA = "exceeded your current quota"
_GEMINI_SPENT: set[str] = set()  # models whose daily quota ran out in this process


class GeminiSpent(RuntimeError):
    """A Gemini model's daily quota is used up: retrying it today is pointless."""


def _gemini_ask(system: str, user, json_mode: bool = False, vision: bool = False,
                temperature: float = 0.4) -> str:
    parts: list[dict] = []
    if isinstance(user, str):
        parts.append({"text": user})
    else:
        for p in user:
            if not isinstance(p, dict):
                parts.append({"text": str(p)})
            elif p.get("type") == "text":
                if p.get("text"):
                    parts.append({"text": p["text"]})
            elif p.get("type") == "image_url":
                src = p.get("image_url", {}).get("url", "")
                m = re.match(r"^data:([^;]+);base64,(.+)$", src, re.S)
                if m:
                    parts.append({"inline_data": {"mime_type": m.group(1), "data": m.group(2)}})
    models = [m for m in (config.GEMINI_VISION_MODELS if vision else config.GEMINI_TEXT_MODELS)
              if m not in _GEMINI_SPENT]
    if not models:
        raise RuntimeError("every gemini text model has spent its quota for today")
    for i, model in enumerate(models):
        try:
            return _gemini_text_call(model, parts, system=system, json_mode=json_mode, temperature=temperature)
        except GeminiSpent as e:
            _GEMINI_SPENT.add(model)
            log.warning("%s", e)
            if i == len(models) - 1:
                raise RuntimeError(f"every gemini text model has spent its quota for today ({e})") from e
        except RuntimeError as e:  # busy or failing: the next model answers this question
            if i == len(models) - 1:
                raise
            log.warning("gemini %s unavailable (%s); trying %s", model, str(e)[:80], models[i + 1])
    raise RuntimeError("no gemini text model answered")


# --- image generation through chat ------------------------------------------
_B64_RE = re.compile(r"data:image/[a-zA-Z+]+;base64,([A-Za-z0-9+/=\s]{64,})")
_MD_RE = re.compile(r"!\[[^\]]*\]\((data:image/[a-zA-Z+]+;base64,([A-Za-z0-9+/=\s]{64,}))\)")
_RAW_B64_RE = re.compile(r"^([A-Za-z0-9+/]{512,}={0,2})$")


def _decode_b64(s: str) -> bytes:
    return base64.b64decode(re.sub(r"\s+", "", s))


def _extract_image(msg) -> bytes:
    """Pull image bytes out of a chat reply — LiteLLM/gemini serve them in
    several shapes (message.images, content parts, or markdown data URIs)."""
    # 1) litellm-style message.images
    for im in getattr(msg, "images", None) or []:
        if isinstance(im, dict):
            url = (im.get("image_url") or {}).get("url") if isinstance(im.get("image_url"), dict) else im.get("image_url") or im.get("url") or im.get("b64_json") or ""
        else:
            url = getattr(im, "url", "") or ""
        s = str(url)
        if "base64," in s:
            return _decode_b64(s.split("base64,", 1)[1])
        if s.startswith("http"):
            import urllib.request

            return urllib.request.urlopen(s, timeout=120).read()

    content = msg.content
    # 2) structured content parts
    if isinstance(content, list):
        for part in content:
            p = part if isinstance(part, dict) else getattr(part, "model_dump", lambda: {})()
            t = p.get("type", "")
            if t in ("image_url", "image", "input_image"):
                url = p.get("image_url", {})
                s = url.get("url", "") if isinstance(url, dict) else str(url or p.get("url") or "")
                if "base64," in s:
                    return _decode_b64(s.split("base64,", 1)[1])
            if t in ("text", "") and isinstance(p.get("text"), str):
                b = _extract_image_from_text(p["text"])
                if b:
                    return b
        raise ValueError("no image in structured content parts")

    # 3) text with embedded data URI / markdown / raw b64
    b = _extract_image_from_text(str(content or ""))
    if b:
        return b
    raise ValueError("model reply carried no image")


def _extract_image_from_text(text: str) -> bytes | None:
    m = _MD_RE.search(text) or _B64_RE.search(text)
    if m:
        try:
            return _decode_b64(m.group(2) if m.lastindex and m.lastindex >= 2 and m.group(2) else m.group(1))
        except Exception:
            pass
    stripped = text.strip().strip("`")
    m = _RAW_B64_RE.match(stripped)
    if m:
        try:
            return _decode_b64(m.group(1))
        except Exception:
            pass
    return None


def _chat_image(prompt: str, ref_paths: list[str | Path] | None = None, size: str = "", system: str = _IMG_SYS) -> bytes:
    content: list[dict] = [{"type": "text", "text": (prompt + (f"\n\nCanvas size: {size} px." if size else "")).strip()}]
    for p in ref_paths or []:
        try:
            content.append(img_part(p))
        except Exception:
            continue

    def run():
        r = client().chat.completions.create(
            model=config.IMAGE_MODEL,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": content}],
            temperature=0.7,
            max_tokens=8192,
        )
        return _extract_image(r.choices[0].message)

    return _retry(run, attempts=3)


# --- fal.ai queue API (image backend) ---------------------------------------
def _fal_run(model: str, body: dict, timeout: float = 300.0) -> bytes:
    """fal queue: submit → poll → fetch result → download first image."""
    import httpx

    key = config.FAL_KEY
    if not key:
        raise RuntimeError("FAL_KEY not configured")
    poll = 1.0
    url = f"https://queue.fal.run/{model}"
    headers = {"Authorization": f"Key {key}", "Content-Type": "application/json"}

    def run():
        r = httpx.post(url, headers=headers, json=body, timeout=timeout)
        if r.status_code in (429, 500, 502, 503):
            raise RuntimeError(f"fal transient {r.status_code}: {r.text[:120]}")
        if r.status_code not in (200, 201, 202):
            raise RuntimeError(f"fal submit {r.status_code}: {r.text[:400]}")
        j = r.json()
        rid = j.get("request_id", "")
        status_url = j.get("status_url") or f"https://queue.fal.run/{model}/requests/{rid}/status"
        response_url = j.get("response_url") or f"https://queue.fal.run/{model}/requests/{rid}"
        t0 = time.time()
        while True:
            s = httpx.get(status_url, headers={"Authorization": f"Key {key}"}, timeout=30.0)
            st_code = s.status_code
            if st_code in (429, 500, 502, 503):
                if time.time() - t0 > 240:
                    raise RuntimeError(f"fal status timeout: {st_code}")
                time.sleep(3.0)
                continue
            if st_code not in (200, 202):
                raise RuntimeError(f"fal status {st_code}: {s.text[:300]}")
            st = s.json().get("status", "")
            if st == "COMPLETED":
                break
            if st == "FAILED" or time.time() - t0 > 420:
                raise RuntimeError(f"fal request {st.lower()} after {time.time() - t0:.0f}s")
            time.sleep(poll)
        g = httpx.get(response_url, headers={"Authorization": f"Key {key}"}, timeout=60.0)
        if g.status_code != 200:
            raise RuntimeError(f"fal result {g.status_code}: {g.text[:300]}")
        imgs = g.json().get("images") or []
        if not imgs:
            raise RuntimeError(f"fal result carried no image: {str(g.json())[:300]}")
        src = imgs[0].get("url") or ""
        if src.startswith("data:"):
            return base64.b64decode(src.split("base64,", 1)[1])
        img = httpx.get(src, timeout=120.0)
        if img.status_code != 200:
            raise RuntimeError(f"fal image download {img.status_code}")
        return img.content

    return _retry(run, attempts=3)


def _fal_data_uri(path: str | Path) -> str:
    mime, data = _b64(path)
    return f"data:{mime};base64,{data}"


def _fal_size(size: str) -> dict:
    """1024x1024 → {"width":1024,"height":1024} (models snap to their grids)."""
    try:
        w, h = size.lower().split("x")
        return {"width": max(256, int(w)), "height": max(256, int(h))}
    except Exception:
        return {"width": 1024, "height": 1024}


_FAL_AR = {"1:1": "1:1", "4:5": "4:5", "3:4": "3:4", "9:16": "9:16", "16:9": "16:9", "2:3": "2:3", "3:2": "3:2", "5:4": "5:4"}


_GPT_IMG_SIZE_MAP = {
    # fal gpt-image-1/edit-image only supports 3 fixed sizes + "auto"
    # pick the nearest supported value by area
    "1024x1024": "1024x1024",
    "1024x1280": "1024x1536",  # 4:5 → nearest portrait
    "1024x1536": "1024x1536",  # 9:16
    "1536x1024": "1536x1024",  # 16:9
    "1280x1024": "1536x1024",
}


def _gpt_img_size(size: str) -> str:
    """Map any WxH string to the nearest size gpt-image-1/edit-image accepts."""
    return _GPT_IMG_SIZE_MAP.get(size.lower(), "1024x1024")


def _fal_body_gpt_edit(prompt: str, src: str, size: str) -> dict:
    """Body for fal-ai/gpt-image-1/edit-image: opaque bg, low quality.
    Wireframe reference is sent so the model knows where elements are placed."""
    return {
        "prompt": prompt,
        "image_urls": [_fal_data_uri(src)],
        "image_size": _gpt_img_size(size),
        "quality": "low",
        "background": "opaque",   # transparent caused alpha≈0; opaque returns full scene
        "output_format": "png",
    }


def _fal_body_edit(model: str, prompt: str, src: str, size: str, strength: float | None = None) -> dict:
    """Map the pipeline's edit_image call onto the chosen fal edit endpoint."""
    data = _fal_data_uri(src)
    if "gpt-image-1" in model:  # OpenAI gpt-image-1 via fal — low quality, transparent bg
        return _fal_body_gpt_edit(prompt, src, size)
    if "/edit-image" in model:  # blackforestlabs flux-3 (klein) edit
        return {
            "prompt": prompt,
            "image_urls": [data],
            "image_size": _fal_size(size),
            "enable_prompt_expansion": False,
            "output_format": "png",
        }
    if "z-image" in model and "image-to-image" in model:  # diffusion i2i w/ strength
        return {
            "prompt": prompt,
            "image_url": data,
            "image_size": _fal_size(size),
            "num_inference_steps": 8,
            "strength": strength if strength is not None else 0.6,
            "output_format": "png",
        }
    if "seedream" in model:  # bytedance v4/v5 edit — exact custom size
        return {"prompt": prompt, "image_urls": [data], "image_size": _fal_size(size), "max_images": 1}
    if "nano-banana" in model:  # gemini image — aspect-ratio enum only
        w, h = (int(v) for v in size.lower().split("x"))
        from math import gcd

        g = gcd(w, h)
        ar = f"{w // g}:{h // g}"
        return {"prompt": prompt, "image_urls": [data], "aspect_ratio": _FAL_AR.get(ar, "auto"), "output_format": "png"}
    if "kontext" in model:  # flux kontext — instruction editor
        return {"prompt": prompt, "image_url": data, "image_size": _fal_size(size)}
    if "qwen" in model and "edit" in model:  # qwen image edit family (v3 takes image_urls)
        return {"prompt": prompt, "image_urls": [data], "image_size": _fal_size(size)}
    # unknown edit endpoint — try the common shape and let it fail loudly
    return {"prompt": prompt, "image_urls": [data], "image_size": _fal_size(size)}


def _fal_body_t2i(model: str, prompt: str, size: str) -> dict:
    if "gpt-image-1" in model:
        return {
            "prompt": prompt,
            "image_size": _gpt_img_size(size),
            "quality": "low",
            "background": "opaque",   # t2i fill = full scene, not transparent cutout
            "output_format": "png",
        }
    if "z-image" in model:
        return {"prompt": prompt, "image_size": _fal_size(size), "num_inference_steps": 8, "output_format": "png"}
    return {"prompt": prompt, "image_size": _fal_size(size)}


def _use_cf() -> bool:
    return bool(config.CLOUDFLARE_ACCOUNT_ID) and bool(config.CLOUDFLARE_API_TOKEN)


def _use_fal() -> bool:
    return config.IMAGE_BACKEND == "fal" and bool(config.FAL_KEY)


def _backend_of(backend: str | None) -> str:
    """Call-scoped backend override; None → the configured IMAGE_BACKEND."""
    return backend or config.IMAGE_BACKEND


def _edit_model_of(backend: str, model: str | None) -> str:
    if backend == "fal":
        return model or config.FAL_IMAGE_MODEL
    return model or config.CF_I2I_MODEL


def _logged_image(kind: str):
    """Time every image call in the terminal: backend, size, seconds."""
    def wrap(fn):
        @functools.wraps(fn)
        def inner(*args, **kwargs):
            be = _backend_of(kwargs.get("backend"))
            if be == "openai":
                be = f"openai {config.OPENAI_IMAGE_MODEL} {config.OPENAI_IMAGE_MODE}"
            with timed(log, f"image {kind} via {be} {kwargs.get('size', '')}".rstrip()):
                return fn(*args, **kwargs)
        return inner
    return wrap


@_logged_image("generate")
def generate_image(
    prompt: str,
    ref_paths: list[str | Path] | None = None,
    size: str = "1024x1024",
    model: str | None = None,
    background: str | None = None,
    output_format: str | None = None,
    quality: str | None = None,
    backend: str | None = None,
) -> bytes:
    safe_refs: list[str] = []
    for p in ref_paths or []:
        try:
            safe_refs.append(ensure_raster(p))
        except Exception:
            continue
    be = _backend_of(backend)
    if be == "fal" and config.FAL_KEY:
        return _fal_run(model or config.FAL_T2I_MODEL, _fal_body_t2i(model or config.FAL_T2I_MODEL, prompt, size))
    if be == "openai":
        from . import openai_image

        return openai_image.generate(prompt, size=size, refs=safe_refs, quality=quality, background=background)
    if be == "qwen":
        return qwen_bridge.generate(prompt, size=size, refs=safe_refs)
    if be == "cloudflare" and _use_cf():
        from . import cf_image

        # FLUX.2 [klein]: at most one reference
        return cf_image.generate(prompt, size=size, ref=safe_refs[0] if safe_refs else None)
    return _chat_image(prompt, safe_refs, size=size)


@_logged_image("edit")
def edit_image(
    prompt: str,
    src_path: str | Path,
    size: str = "1024x1024",
    mask_path: str | Path | None = None,
    strength: float | None = None,
    model: str | None = None,
    background: str | None = None,
    output_format: str | None = None,
    quality: str | None = None,
    backend: str | None = None,
) -> bytes:
    src = ensure_raster(src_path)
    be = _backend_of(backend)
    if be == "fal" and config.FAL_KEY:
        selected_model = _edit_model_of(be, model)
        return _fal_run(
            selected_model,
            _fal_body_edit(selected_model, prompt, src, size, strength=strength),
        )
    if be == "openai":
        from . import openai_image

        return openai_image.edit(prompt, src, size=size, mask_path=mask_path, quality=quality, background=background)
    if be == "qwen":
        return qwen_bridge.edit(prompt, src, size=size)
    if be == "cloudflare" and _use_cf():
        from . import cf_image

        return cf_image.edit(prompt, src, size=size, mask_path=mask_path)
    refs: list[str | Path] = [src]
    p = prompt
    if mask_path and Path(mask_path).exists():
        refs.append(mask_path)
        p += (
            "\n\nA second image is attached: the edit mask (white = keep exactly as-is, "
            "black = editable region). Change pixels ONLY inside the editable region."
        )
    p += "\nRecreate the full canvas, preserving everything outside the edited region exactly."
    return _chat_image(p, refs, size=size)
