"""User-facing helper / refusal messages.

These must never leak any detail about the LLM provider or API — only that the
explanation limit ran out (with a GitHub link) or that it generally failed.
Language is picked by a Cyrillic heuristic, because when the limit is hit the LLM
can't be called to detect language.
"""
import re

from . import config

_CYRILLIC = re.compile(r"[Ѐ-ӿ]")


def lang_for(text):
    """ru if the text contains Cyrillic, otherwise en (image-only/empty -> en)."""
    return "ru" if text and _CYRILLIC.search(text) else "en"


def limit(lang):
    if lang == "ru":
        return f"⛔ Лимит пояснений на сегодня исчерпан. Попробуй позже.\n{config.GITHUB_URL}"
    return f"⛔ The daily explanation limit has been reached. Try again later.\n{config.GITHUB_URL}"


def fail(lang):
    if lang == "ru":
        return "⚠️ Не удалось получить пояснение. Попробуй ещё раз позже."
    return "⚠️ Couldn't get an explanation. Please try again later."


def usage(lang):
    if lang == "ru":
        return "ℹ️ Ответь (reply) на сообщение и напиши `!explain`."
    return "ℹ️ Reply to a message and type `!explain`."


def nothing(lang):
    if lang == "ru":
        return "🤔 В этом сообщении нет ни текста, ни картинки для пояснения."
    return "🤔 There's nothing to explain in that message."
