"""Discord bot entry point: wires up the client and dispatches each event to the
right middleware handler based on the input.

- a country-flag reaction        -> middleware.translate (translate the message)
- a message starting with /explain -> middleware.explain (LLM explanation of the reply)

All logic lives in the `middleware/` package.
"""
import re

import discord
from discord.ext import commands

from middleware import config, llm
from middleware.explain import handle as handle_explain
from middleware.translate import handle_flag_reaction

intents = discord.Intents.default()
intents.message_content = True
intents.reactions = True

bot = commands.Bot(command_prefix=config.PREFIX, intents=intents, help_command=None)

_EXPLAIN_RE = re.compile(r"^\s*/explain\b(.*)$", re.IGNORECASE | re.DOTALL)


@bot.event
async def on_reaction_add(reaction, user):
    await handle_flag_reaction(reaction, user)


@bot.event
async def on_message(message):
    if message.author.bot:
        return
    match = _EXPLAIN_RE.match(message.content or "")
    if match:
        await handle_explain(bot, message, match.group(1).strip())
        return
    await bot.process_commands(message)


@bot.event
async def on_ready():
    print(f"✅ Bot {bot.user} is online and ready to translate via flags!")
    if llm.has_providers():
        print(f"🧠 /explain enabled — {' → '.join(llm.provider_summary())}; "
              f"daily budget {config.DAILY_TOKEN_LIMIT} tokens")
    else:
        print("⚠️ /explain disabled — set GEMINI_API_KEY (free), ANTHROPIC_API_KEY and/or OPENAI_API_KEY")


bot.run(config.DISCORD_TOKEN)
