"""/explain orchestration: resolve the replied-to message, gather its text and
images, enforce the budget, call the LLM, and reply.
"""
import base64

import discord

from . import budget, config, consent, llm
from . import messages as msg


async def _extract_images(source):
    """Return a list of (media_type, base64_data) for image attachments on a
    Message or MessageSnapshot (both expose `.attachments`)."""
    images = []
    for att in source.attachments:
        ctype = (att.content_type or "").split(";")[0].strip().lower()
        if not ctype.startswith("image/"):
            continue
        if ctype not in config.ALLOWED_IMAGE_TYPES:
            ctype = "image/png"
        try:
            data = await att.read()
        except Exception as e:
            print(f"[explain] failed to read attachment {att.filename}: {e}")
            continue
        images.append((ctype, base64.standard_b64encode(data).decode("ascii")))
        if len(images) >= config.MAX_IMAGES:
            break
    return images


def _build_user_text(replied_text, question, has_image):
    parts = []
    if question:
        parts.append(f"User's request (follow this exactly, including which language to answer in): {question}")
    if replied_text:
        parts.append(f"Message to explain:\n{replied_text}")
    elif has_image:
        parts.append("Explain what is shown in the attached image(s).")
    return "\n\n".join(parts) if parts else "Explain this."


async def _resolve_replied(bot, message):
    """Fetch the replied-to Message (handles cross-channel forwards/crossposts)."""
    ref = message.reference
    if isinstance(ref.resolved, discord.Message):
        return ref.resolved
    if ref.channel_id and ref.channel_id != message.channel.id:
        channel = bot.get_channel(ref.channel_id) or await bot.fetch_channel(ref.channel_id)
    else:
        channel = message.channel
    return await channel.fetch_message(ref.message_id)


async def _gather_content(replied):
    """Text + images from the message, falling back to a forward snapshot."""
    text = replied.content or ""
    images = await _extract_images(replied)
    if not text and not images:
        # Forwarded messages carry their payload on a snapshot (discord.py 2.5+).
        snapshots = getattr(replied, "message_snapshots", None) or []
        if snapshots:
            snap = snapshots[0]
            text = getattr(snap, "content", "") or ""
            images = await _extract_images(snap)
    return text, images


async def _send_long_reply(message, text):
    """Reply, splitting into <=2000 char chunks (the first chunk is the reply)."""
    chunks = [text[i:i + config.MAX_REPLY_CHARS]
              for i in range(0, len(text), config.MAX_REPLY_CHARS)] or [text]
    await message.reply(chunks[0], mention_author=False)
    for chunk in chunks[1:]:
        await message.channel.send(chunk)


async def handle(bot, message, question):
    """Entry point for a `/explain` command sent as a reply to another message."""
    ref = message.reference
    if not ref or not ref.message_id:
        await message.reply(msg.usage(msg.lang_for(question or message.content)), mention_author=False)
        return

    try:
        replied = await _resolve_replied(bot, message)
    except Exception as e:
        print(f"[explain] could not fetch replied message {ref.message_id}: {e}")
        await message.reply(msg.fail(msg.lang_for(question)), mention_author=False)
        return

    replied_text, images = await _gather_content(replied)
    if not replied_text and not images:
        await message.reply(msg.nothing(msg.lang_for(question)), mention_author=False)
        return

    # Language for refusal/error messages: image-only -> en, text -> by Cyrillic heuristic.
    lang = msg.lang_for(replied_text)

    if not llm.has_providers():
        print("[explain] no API keys configured; set ANTHROPIC_API_KEY and/or OPENAI_API_KEY")
        await message.reply(msg.fail(lang), mention_author=False)
        return

    # Consent: warn that the content will be sent to an external AI, before sending it.
    if config.EXPLAIN_REQUIRE_CONSENT and not await consent.confirm(message):
        return

    user_text = _build_user_text(replied_text, question, bool(images))

    # Reserve a worst-case estimate atomically; refuse if the daily cap is reached.
    max_out = max(config.OPENAI_MAX_OUTPUT_TOKENS, config.GEMINI_MAX_OUTPUT_TOKENS, config.MAX_OUTPUT_TOKENS)
    estimate = max_out + len(user_text) // 3 + len(images) * 1700
    if not await budget.reserve(estimate):
        await message.reply(msg.limit(lang), mention_author=False)
        return

    try:
        async with message.channel.typing():
            answer, used_tokens = await llm.explain(user_text, images)
    except Exception as e:
        print(f"[explain] all providers failed for message {message.id}: {e}")
        await budget.settle(estimate, 0)  # release the reservation
        await message.reply(msg.fail(lang), mention_author=False)
        return

    total = await budget.settle(estimate, used_tokens)
    print(f"[explain] message {message.id} explained for {message.author}; "
          f"used {used_tokens} tokens (today: {total}/{config.DAILY_TOKEN_LIMIT})")

    if not answer:
        await message.reply(msg.fail(lang), mention_author=False)
        return

    await _send_long_reply(message, answer)
