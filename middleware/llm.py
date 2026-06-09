"""LLM providers and fallback orchestration.

SDKs are lazy-imported inside the call functions so the bot still runs for
translation-only if `anthropic`/`openai` aren't installed.
"""
import time

from . import config

# Paid providers: when one of their keys errors, it goes on a cooldown (in memory)
# and is skipped until the cooldown expires — so we fall through to free Gemini
# instead of hammering a broken/billed key. Resets on restart (by design).
_PAID = {"anthropic", "openai"}
_cooldowns = {}  # api_key -> time.monotonic() of last failure


def _in_cooldown(key):
    failed_at = _cooldowns.get(key)
    return failed_at is not None and (time.monotonic() - failed_at) < config.PAID_COOLDOWN_SECONDS


def _is_reasoning_model(model):
    return model.startswith(("gpt-5", "o1", "o3", "o4"))


def _keys_for(provider):
    return {
        "anthropic": config.ANTHROPIC_KEYS,
        "openai": config.OPENAI_KEYS,
        "gemini": config.GEMINI_KEYS,
    }.get(provider, [])


def _attempts():
    """Ordered (provider, key) list following config.PROVIDER_ORDER; every key per provider."""
    attempts = []
    for provider in config.PROVIDER_ORDER:
        attempts += [(provider, key) for key in _keys_for(provider)]
    return attempts


def _openai_style_content(user_text, images):
    """Content blocks shared by the OpenAI and Gemini (OpenAI-compatible) calls."""
    content = [{"type": "text", "text": user_text}]
    for media_type, b64 in images:
        content.append({
            "type": "image_url",
            "image_url": {"url": f"data:{media_type};base64,{b64}"},
        })
    return content


def has_providers():
    return bool(_attempts())


def provider_summary():
    """Human-readable list of configured providers, in attempt order (for startup logs)."""
    labels = {
        "anthropic": f"Anthropic×{len(config.ANTHROPIC_KEYS)} ({config.ANTHROPIC_MODEL})",
        "openai": f"OpenAI×{len(config.OPENAI_KEYS)} ({config.OPENAI_MODEL})",
        "gemini": f"Gemini×{len(config.GEMINI_KEYS)} ({config.GEMINI_MODEL}, free)",
    }
    seen, out = set(), []
    for provider, _ in _attempts():
        if provider not in seen:
            seen.add(provider)
            out.append(labels.get(provider, provider))
    return out


async def _call_anthropic(api_key, system, user_text, images):
    import anthropic

    client = anthropic.AsyncAnthropic(api_key=api_key)
    content = [{"type": "text", "text": user_text}]
    for media_type, b64 in images:
        content.append({
            "type": "image",
            "source": {"type": "base64", "media_type": media_type, "data": b64},
        })
    resp = await client.messages.create(
        model=config.ANTHROPIC_MODEL,
        max_tokens=config.MAX_OUTPUT_TOKENS,
        system=system,
        messages=[{"role": "user", "content": content}],
    )
    text = "".join(block.text for block in resp.content if getattr(block, "type", None) == "text")
    tokens = (resp.usage.input_tokens or 0) + (resp.usage.output_tokens or 0)
    return text.strip(), tokens


def _usage_tokens(resp):
    usage = resp.usage
    return ((usage.prompt_tokens or 0) + (usage.completion_tokens or 0)) if usage else 0


async def _call_openai(api_key, system, user_text, images):
    import openai

    client = openai.AsyncOpenAI(api_key=api_key)
    kwargs = dict(
        model=config.OPENAI_MODEL,
        max_completion_tokens=config.OPENAI_MAX_OUTPUT_TOKENS,
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": _openai_style_content(user_text, images)},
        ],
    )
    # Keep reasoning cheap for short explanations; only reasoning models accept it.
    if _is_reasoning_model(config.OPENAI_MODEL) and config.OPENAI_REASONING_EFFORT:
        kwargs["reasoning_effort"] = config.OPENAI_REASONING_EFFORT
    resp = await client.chat.completions.create(**kwargs)
    choice = resp.choices[0]
    text = (choice.message.content or "").strip()
    if not text and getattr(choice, "finish_reason", None) == "length":
        # Budget went entirely to reasoning; treat as a failed attempt so we fall back.
        raise RuntimeError("OpenAI response truncated before any visible output")
    return text, _usage_tokens(resp)


async def _call_gemini(api_key, system, user_text, images):
    # Gemini's OpenAI-compatible endpoint — reuse the OpenAI SDK with a custom base_url.
    import openai

    client = openai.AsyncOpenAI(api_key=api_key, base_url=config.GEMINI_BASE_URL)
    kwargs = dict(
        model=config.GEMINI_MODEL,
        max_tokens=config.GEMINI_MAX_OUTPUT_TOKENS,
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": _openai_style_content(user_text, images)},
        ],
    )
    # Cap "thinking" so it doesn't eat the whole output budget and return an empty reply.
    if config.GEMINI_REASONING_EFFORT:
        kwargs["reasoning_effort"] = config.GEMINI_REASONING_EFFORT
    resp = await client.chat.completions.create(**kwargs)
    choice = resp.choices[0]
    text = (choice.message.content or "").strip()
    if not text and getattr(choice, "finish_reason", None) == "length":
        raise RuntimeError("Gemini response truncated before any visible output")
    return text, _usage_tokens(resp)


async def _run(system, user_text, images):
    """Try each configured key in PROVIDER_ORDER; return (text, tokens). Raise if all fail.

    Paid keys that errored recently are skipped until their cooldown expires, so we
    fall straight through to free Gemini instead of retrying a broken paid key.
    """
    last_error = None
    for provider, key in _attempts():
        if provider in _PAID and _in_cooldown(key):
            print(f"[llm] skipping '{provider}' — on cooldown after a recent failure")
            continue
        try:
            if provider == "anthropic":
                return await _call_anthropic(key, system, user_text, images)
            if provider == "openai":
                return await _call_openai(key, system, user_text, images)
            if provider == "gemini":
                return await _call_gemini(key, system, user_text, images)
            continue  # unknown provider name in PROVIDER_ORDER
        except Exception as e:
            last_error = e
            if provider in _PAID:
                _cooldowns[key] = time.monotonic()
                print(f"[llm] provider '{provider}' failed: {type(e).__name__}: {e} "
                      f"— paused for {config.PAID_COOLDOWN_HOURS}h")
            else:
                print(f"[llm] provider '{provider}' failed: {type(e).__name__}: {e}")
    raise last_error or RuntimeError("No LLM providers available")


async def explain(user_text, images):
    """LLM explanation of a message's text and/or images. Returns (text, tokens)."""
    return await _run(config.SYSTEM_PROMPT, user_text, images)


def _translate_system(lang):
    return (
        f"You are a translation engine. Translate the user's message into the language "
        f"with ISO code '{lang}'. Output ONLY the translation — no quotes, no notes, no "
        f"original text, no language labels."
    )


async def translate(text, lang):
    """LLM translation of `text` into ISO `lang`. Returns (translation, tokens)."""
    return await _run(_translate_system(lang), text, [])
