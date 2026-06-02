"""Flag-reaction translation: react to a message with a country flag and the bot
replies with the message translated into that flag's language.
"""
from deep_translator import GoogleTranslator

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


async def handle_flag_reaction(reaction, user):
    # Ignore bot reactions
    if user.bot:
        return

    emoji = str(reaction.emoji)
    message = reaction.message
    # Get language from the emoji
    lang_to = FLAG_TO_LANG.get(emoji)
    if not lang_to:
        print(f"Flag {emoji} ({emoji}) exists, but language not found in dictionary")
        return
    # Check if the message has text
    if not message.content:
        print(f"Message {message.id} is empty, skipping translation")
        return
    # Check if this message has already been translated to this language
    cache_key = (message.id, lang_to)
    if cache_key in translated_cache:
        print(f"Message {message.id} already translated to {lang_to}, skipping")
        return
    try:
        # Perform translation
        translated_text = GoogleTranslator(source='auto', target=lang_to).translate(message.content)
        # Reply with the translated text
        await message.reply(
            f"**Translation ({lang_to}) {emoji}:** {translated_text}",
            mention_author=False
        )
        # Mark as translated
        translated_cache[cache_key] = True
        # React to show successful translation
        await reaction.message.add_reaction("✅")
        # Log success
        print(f"Message {message.id} translated by {user}: ({lang_to}) {emoji} => {translated_text}")

    except Exception as e:
        # Reply and log any errors
        await message.reply(f"Translation error: {e}", mention_author=False)
        print(f"Translation error for message {message.id} by {user}: ({lang_to}) {emoji} | {e}")
