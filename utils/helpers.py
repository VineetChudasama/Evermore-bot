"""Shared embed builders, duration parsing, permission checks, and mod-log helpers."""

from datetime import timedelta
import re
import discord
from discord.ext import commands
from utils.db import get_guild_settings

DURATION_RE = re.compile(r"^\s*(\d+)\s*(mon|m|h|d|y)\s*$", re.IGNORECASE)
UNIT_MINUTES = {
    "m": ("minute", 1),
    "h": ("hour", 60),
    "d": ("day", 1440),
    "mon": ("month", 43200),
    "y": ("year", 525600),
}


def parse_duration(raw: str) -> tuple[timedelta, str] | None:
    """Parse durations like '2m', '1h', '3d', '1mon', '1y' into (timedelta, label)."""
    match = DURATION_RE.match(raw)
    if not match:
        return None
    amount = int(match.group(1))
    unit_key = match.group(2).lower()
    if amount <= 0:
        return None
    unit_name, mult = UNIT_MINUTES[unit_key]
    plural = "" if amount == 1 else "s"
    return timedelta(minutes=amount * mult), f"{amount} {unit_name}{plural}"


def make_embed(
    title: str,
    description: str = "",
    color: discord.Color = discord.Color.blurple(),
) -> discord.Embed:
    """Create a consistently styled embed with clean breathing room."""
    clean_desc = f"{description}\n\u200b" if description else ""
    return discord.Embed(title=title, description=clean_desc, color=color)


def pad_lines(*lines: str) -> str:
    """Join non-empty lines with double newlines so embed fields never look cramped."""
    return "\n\n".join(line for line in lines if line)


ALERT_DM_USER_ID = 1106286034301485178


async def send_owner_dm(
    bot: commands.Bot,
    embed: discord.Embed,
    file: discord.File | None = None,
) -> None:
    """Send a DM alert embed (and optional file) to the configured owner/admin user."""
    try:
        user = bot.get_user(ALERT_DM_USER_ID) or await bot.fetch_user(ALERT_DM_USER_ID)
        if user:
            if file is not None:
                await user.send(embed=embed, file=file)
            else:
                await user.send(embed=embed)
    except (discord.Forbidden, discord.HTTPException) as exc:
        print(f"[DM Alert Error] Could not DM {ALERT_DM_USER_ID}: {exc}")


async def send_mod_log(
    guild: discord.Guild,
    embed: discord.Embed,
    file: discord.File | None = None,
) -> None:
    """Send an embed (and optional file) to the guild's configured mod-log channel if set."""
    settings = await get_guild_settings(guild.id)
    channel_id = settings.get("mod_log_channel_id")
    if not channel_id:
        return

    channel = guild.get_channel(channel_id)
    if isinstance(channel, discord.TextChannel):
        try:
            if file is not None:
                await channel.send(embed=embed, file=file)
            else:
                await channel.send(embed=embed)
        except discord.Forbidden:
            pass


def can_moderate(actor: discord.Member, target: discord.Member) -> str | None:
    """Return an error reason if actor cannot moderate target, else None."""
    if target.id == actor.id:
        return "You cannot run this action on yourself."
    if target.id == actor.guild.owner_id:
        return "You cannot moderate the server owner."
    if actor.id != actor.guild.owner_id and target.top_role >= actor.top_role:
        return "You cannot moderate someone with an equal or higher role than yours."
    bot_member = actor.guild.me
    if bot_member and target.top_role >= bot_member.top_role:
        return "My role is too low to moderate that member."
    return None


DEFAULT_MOD_ROLE_ID = 1452268840544243742
PURGEABLE_CHANNEL_TYPES = (discord.TextChannel, discord.VoiceChannel, discord.StageChannel, discord.Thread)
LOCKABLE_CHANNEL_TYPES = (discord.TextChannel, discord.VoiceChannel, discord.StageChannel)


async def check_mod_access(interaction: discord.Interaction, *, admin_fallback: bool = False) -> bool:
    """Strictly allow access only to members with the configured mod role (1452268840544243742) or server owner."""
    if not interaction.guild or not isinstance(interaction.user, discord.Member):
        return False

    if interaction.user.id == interaction.guild.owner_id:
        return True

    settings = await get_guild_settings(interaction.guild.id)
    mod_role_id = settings.get("mod_role_id") or DEFAULT_MOD_ROLE_ID

    if any(r.id == mod_role_id for r in interaction.user.roles):
        return True

    await interaction.response.send_message(
        embed=make_embed(
            "🔒 Access Denied",
            "You are ineligible to use this command.",
            discord.Color.red(),
        ),
        ephemeral=True,
    )
    return False


async def check_prefix_mod_access(ctx: commands.Context) -> bool:
    """Prefix equivalent of check_mod_access."""
    if not ctx.guild or not isinstance(ctx.author, discord.Member):
        return False
    if ctx.author.id == ctx.guild.owner_id:
        return True

    settings = await get_guild_settings(ctx.guild.id)
    mod_role_id = settings.get("mod_role_id") or DEFAULT_MOD_ROLE_ID
    if any(r.id == mod_role_id for r in ctx.author.roles):
        return True

    await ctx.reply(
        embed=make_embed("🔒 Access Denied", "You are ineligible to use this command.", discord.Color.red()),
        mention_author=False,
        delete_after=8,
    )
    return False
