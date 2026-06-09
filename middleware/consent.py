"""Consent prompt shown before !explain sends anything to an external AI.

A bilingual (EN/JP) warning with Agree/Cancel buttons. Only the user who invoked
!explain can press a button. Returns whether they agreed.
"""
import discord

from . import config

CONSENT_TEXT = (
    "⚠️ **!explain** will send this message — and any images — to an external AI service. "
    "On its **free tier the data may be used to improve the AI model.**\n"
    "⚠️ **!explain** はこのメッセージと画像を外部AIに送信します。"
    "**無料枠では、データがモデルの改善に使用される場合があります。**\n\n"
    "Continue? / 続けますか？"
)


class ConsentView(discord.ui.View):
    def __init__(self, author_id, timeout):
        super().__init__(timeout=timeout)
        self.author_id = author_id
        self.agreed = False

    async def interaction_check(self, interaction):
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                "Это подтверждение не для тебя. / This prompt isn't for you.",
                ephemeral=True,
            )
            return False
        return True

    @discord.ui.button(label="Agree / 同意する", emoji="✅", style=discord.ButtonStyle.success)
    async def agree(self, interaction, button):
        self.agreed = True
        await interaction.response.defer()
        self.stop()

    @discord.ui.button(label="Cancel / キャンセル", emoji="✖", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction, button):
        self.agreed = False
        await interaction.response.defer()
        self.stop()


async def confirm(message):
    """Ask the invoking user for consent. Returns True only if they pressed Agree."""
    view = ConsentView(message.author.id, config.CONSENT_TIMEOUT_SECONDS)
    prompt = await message.reply(CONSENT_TEXT, view=view, mention_author=False)
    await view.wait()
    try:
        if view.agreed:
            await prompt.delete()
        else:
            await prompt.edit(content="✖ Cancelled / キャンセルされました", view=None)
    except discord.HTTPException:
        pass
    return view.agreed
