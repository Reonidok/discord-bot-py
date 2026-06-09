"""Flag-reaction translation: react to a message with a country flag and the bot
replies with the message translated into that flag's language.

Two engines, switchable at runtime via the /translator command:
- "api": free GoogleTranslator (deep_translator)
- "llm": the configured LLM providers (falls back to the API translator on failure
  or when the daily token budget is exhausted, so translation never just breaks).
"""
import asyncio

from deep_translator import GoogleTranslator

from . import budget, config, llm, textutil

FLAG_TO_LANG = {
  "🇺🇸": "en",  "🇬🇧": "en",  "🇨🇦": "en",  "🇦🇺": "en",  "🇷🇺": "ru",
  "🇺🇦": "uk",  "🇧🇾": "ru",  "🇰🇿": "ru",  "🇫🇷": "fr",  "🇩🇪": "de",
  "🇪🇸": "es",  "🇪🇦": "es",  "🇮🇹": "it",  "🇵🇹": "pt",  "🇧🇷": "pt",
  "🇨🇳": "zh-CN",  "🇯🇵": "ja",  "🇰🇷": "ko",  "🇸🇦": "ar",  "🇦🇪": "ar",
  "🇹🇷": "tr",  "🇮🇳": "hi",  "🇮🇷": "fa",  "🇮🇱": "he",  "🇹🇭": "th",
  "🇸🇪": "sv",  "🇳🇴": "no",  "🇫🇮": "fi",  "🇩🇰": "da",  "🇵🇱": "pl",
  "🇨🇿": "cs",  "🇸🇰": "sk",  "🇭🇺": "hu",  "🇳🇱": "nl",  "🇧🇪": "nl",
  "🇬🇷": "el",  "🇷🇴": "ro",  "🇧🇬": "bg",  "🇷🇸": "sr",  "🇭🇷": "hr",
  "🇸🇮": "sl",  "🇮🇩": "id",  "🇲🇾": "ms",  "🇵🇭": "tl",  "🇻🇳": "vi",
  "🇿🇦": "af",  "🇪🇬": "ar",  "🇲🇽": "es",  "🇦🇷": "es",  "🇨🇱": "es",
  "🇨🇴": "es",  "🇵🇪": "es",  "🇵🇰": "ur",  "🇧🇩": "bn",  "🇳🇬": "en",
  "🇰🇪": "sw",  "🇳🇿": "en", "🇺🇲": "en"
}

# (message.id, lang) -> True; avoids re-translating the same message into the same
# language. In-memory and unbounded by design (no DB), lost on restart.
translated_cache = {}

VALID_ENGINES = ("api", "llm")
_engine = config.TRANSLATE_ENGINE if config.TRANSLATE_ENGINE in VALID_ENGINES else "api"


def get_engine():
    return _engine


def set_engine(name):
    """Switch the translation engine at runtime. Returns True if the name was valid."""
    global _engine
    name = (name or "").strip().lower()
    if name not in VALID_ENGINES:
        return False
    _engine = name
    return True


def _api_translate(text, lang):
    return GoogleTranslator(source="auto", target=lang).translate(text)


async def translate_text(text, lang):
    """Translate via the current engine. The LLM engine falls back to the free API
    translator on failure or when the daily token budget is exhausted."""
    if _engine == "llm" and llm.has_providers():
        estimate = max(len(text) // 2, 256) + 256
        if await budget.reserve(estimate):
            try:
                translated, used = await llm.translate(text, lang)
                await budget.settle(estimate, used)
                if translated:
                    return translated
            except Exception as e:
                await budget.settle(estimate, 0)
                print(f"[translate] LLM failed, falling back to API: {type(e).__name__}: {e}")
        else:
            print("[translate] daily budget reached — using free API translator")
    # API engine, or LLM unavailable / failed / budget-exhausted.
    return await asyncio.to_thread(_api_translate, text, lang)


async def handle_flag_reaction(reaction, user):
    # Ignore bot reactions
    if user.bot:
        return

    emoji = str(reaction.emoji)
    message = reaction.message
    lang_to = FLAG_TO_LANG.get(emoji)
    if not lang_to:
        print(f"Flag {emoji} ({emoji}) exists, but language not found in dictionary")
        return
    if not message.content:
        print(f"Message {message.id} is empty, skipping translation")
        return
    cache_key = (message.id, lang_to)
    if cache_key in translated_cache:
        print(f"Message {message.id} already translated to {lang_to}, skipping")
        return
    try:
        translated_text = await translate_text(message.content, lang_to)
        await textutil.send_chunked(
            message,
            f"**Translation ({lang_to}) {emoji}:** {translated_text}",
            config.MAX_REPLY_CHARS,
        )
        translated_cache[cache_key] = True
        await reaction.message.add_reaction("✅")
        print(f"Message {message.id} translated by {user}: ({lang_to}) {emoji} => {translated_text}")
    except Exception as e:
        await message.reply(f"Translation error: {e}", mention_author=False)
        print(f"Translation error for message {message.id} by {user}: ({lang_to}) {emoji} | {e}")


async def handle_command(message, arg):
    """`/translator` shows the current engine; `/translator <api|llm>` switches it (admin)."""
    if not arg:
        await message.reply(
            f"🔤 Translation engine: **{_engine}** (`api` | `llm`). "
            f"Switch with `/translator llm` or `/translator api`.",
            mention_author=False,
        )
        return
    perms = getattr(message.author, "guild_permissions", None)
    if not (perms and (perms.administrator or perms.manage_guild)):
        await message.reply("⛔ Only a server admin can switch the translation engine.",
                            mention_author=False)
        return
    if set_engine(arg):
        await message.reply(f"✅ Translation engine switched to **{_engine}**.", mention_author=False)
    else:
        await message.reply("❓ Unknown engine. Use `/translator api` or `/translator llm`.",
                            mention_author=False)
