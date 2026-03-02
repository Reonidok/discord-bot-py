# Discord Translation Bot (Reaction-based)

A simple Discord bot that automatically translates messages when users react with country flag emojis 🇺🇸🇷🇺🇯🇵 etc.

Translation is powered by **GoogleTranslator** from `deep-translator`.

---

## ✨ Features

- 🌍 Translate messages by reacting with flag emojis
- ⚡ Instant reply with translated text
- 🚫 Prevents duplicate translations per language
- ✅ Adds a checkmark reaction after successful translation
- 🤖 Ignores bot reactions automatically

---

## 🧠 How it works

1. A user reacts to a message with a **flag emoji**
2. The bot detects the emoji
3. The emoji is mapped to a target language
4. The message is translated automatically
5. The bot replies with the translated text

No databases, no JSON files, no external storage required.

---

## 📦 Requirements

- Python **3.9+**
- Discord Bot Token
- Libraries:
  - `discord.py`
  - `deep-translator`

Install dependencies:
```bash
pip install -r requirements.txt