"""Main entry point for the custom Discord server bot."""

import asyncio
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import traceback

_ROOT = Path(__file__).resolve().parent
# Fix Windows-backslash filenames if a web uploader created flat "dir\\file" entries on Linux
for _entry in list(_ROOT.iterdir()):
    if "\\" in _entry.name and _entry.is_file():
        _target = _ROOT / _entry.name.replace("\\", "/")
        _target.parent.mkdir(parents=True, exist_ok=True)
        _entry.rename(_target)

sys.path.insert(0, str(_ROOT))

# Ensure newly added music/voice dependencies are installed on hosts that don't auto-reinstall requirements.txt
_REQUIRED_MODS = ("yt_dlp", "nacl", "davey")
if any(importlib.util.find_spec(m) is None for m in _REQUIRED_MODS):
    req_file = _ROOT / "requirements.txt"
    if req_file.exists():
        print("Installing missing packages from requirements.txt...")
        try:
            subprocess.check_call([sys.executable, "-m", "pip", "install", "--no-cache-dir", "-q", "-r", str(req_file)])
        except Exception as _pip_exc:
            print(f"[Startup Pip Warning] {_pip_exc}")

import discord
from discord import app_commands
from discord.ext import commands
from dotenv import load_dotenv
from cogs.community import GiveawayView
from cogs.voice import TempVCControlView
from utils.db import get_guild_settings, init_db
from utils.helpers import make_embed

load_dotenv()

COGS = [
    "cogs.utility",
    "cogs.moderation",
    "cogs.security",
    "cogs.fun",
    "cogs.games",
    "cogs.community",
    "cogs.chat",
    "cogs.voice",
    "cogs.music",
    "cogs.quote",
    "cogs.automod_panel",
    "cogs.stats",
]


async def _get_prefix(bot: commands.Bot, message: discord.Message) -> list[str]:
    if message.guild:
        settings = await get_guild_settings(message.guild.id)
        prefix = settings.get("command_prefix") or "!"
    else:
        prefix = "!"
    return commands.when_mentioned_or(prefix)(bot, message)


class ServerBot(commands.Bot):
    """Modular Discord bot with utility, moderation, security, and fun cogs."""

    def __init__(self) -> None:
        intents = discord.Intents.default()
        intents.members = True
        intents.message_content = True
        self.start_time = discord.utils.utcnow()
        super().__init__(command_prefix=_get_prefix, intents=intents, help_command=None)

    async def setup_hook(self) -> None:
        await init_db()
        self.add_view(GiveawayView())
        self.add_view(TempVCControlView())

        for ext in COGS:
            try:
                await self.load_extension(ext)
            except Exception as exc:
                print(f"[Cog Load Error] Failed to load {ext}: {exc}")
                traceback.print_exc()

        guild_id = os.getenv("GUILD_ID", "").strip()
        if guild_id.isdigit():
            guild = discord.Object(id=int(guild_id))
            self.tree.copy_global_to(guild=guild)
            await self.tree.sync(guild=guild)
            print(f"Synced slash commands to dev guild {guild_id}.")
        else:
            await self.tree.sync()
            print("Synced global slash commands.")

    async def on_ready(self) -> None:
        print(f"Logged in as {self.user} (ID: {self.user.id if self.user else 'unknown'})")
        await self.change_presence(
            activity=discord.Activity(type=discord.ActivityType.watching, name="the server | /help")
        )


bot = ServerBot()


@bot.event
async def on_command_error(ctx: commands.Context, error: commands.CommandError) -> None:
    """Handle text-prefix command errors cleanly and show the correct format."""
    if isinstance(error, commands.CommandNotFound):
        return
    if isinstance(error, (commands.MissingRequiredArgument, commands.BadArgument, commands.RangeError)):
        prefix = ctx.prefix or "!"
        cmd = ctx.command
        if cmd:
            params = []
            for name, param in cmd.clean_params.items():
                params.append(f"<{name}>" if param.default is param.empty else f"[{name}]")
            usage = f"{prefix}{cmd.name}" + (f" {' '.join(params)}" if params else "")
            slash_hint = f"/{cmd.name}"
        else:
            usage = f"{prefix}help"
            slash_hint = "/help"
        embed = make_embed(
            "❗ Incorrect Command Format",
            f"**Correct Usage:** `{usage}`\n**Slash Equivalent:** `{slash_hint}`",
            discord.Color.orange(),
        )
        await ctx.reply(embed=embed, mention_author=False, delete_after=12)
    elif isinstance(error, commands.CheckFailure):
        await ctx.reply("You don't have permission to use this command.", delete_after=8)
    else:
        await ctx.reply(f"Error: `{error}`", delete_after=8)


@bot.tree.error
async def on_app_command_error(interaction: discord.Interaction, error: app_commands.AppCommandError) -> None:
    """Handle common slash command permission and validation errors cleanly."""
    if isinstance(error, app_commands.CheckFailure) and interaction.response.is_done():
        return
    if isinstance(error, app_commands.MissingPermissions):
        msg = "You do not have permission to use this command."
    elif isinstance(error, app_commands.BotMissingPermissions):
        msg = "I am missing the required permissions to perform this action."
    else:
        msg = f"Something went wrong: `{error}`"

    if interaction.response.is_done():
        await interaction.followup.send(msg, ephemeral=True)
    else:
        await interaction.response.send_message(msg, ephemeral=True)


async def main() -> None:
    token = os.getenv("DISCORD_TOKEN", "").strip()
    if not token or token == "your_bot_token_here":
        raise RuntimeError("Missing DISCORD_TOKEN in .env file.")

    async with bot:
        await bot.start(token)


if __name__ == "__main__":
    asyncio.run(main())
