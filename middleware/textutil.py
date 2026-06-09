"""Small helpers for sending Discord messages safely (2000-char cap)."""

DISCORD_LIMIT = 2000


def split_for_discord(text, limit=1990):
    """Split text into chunks no longer than `limit`. Always returns >=1 chunk."""
    if not text:
        return [""]
    return [text[i:i + limit] for i in range(0, len(text), limit)]


async def send_chunked(message, text, limit=1990):
    """Reply with `text`, splitting into several messages if it exceeds the limit."""
    parts = split_for_discord(text, limit)
    await message.reply(parts[0], mention_author=False)
    for chunk in parts[1:]:
        await message.channel.send(chunk)
