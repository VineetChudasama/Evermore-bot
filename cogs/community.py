"""Community features: Giveaways (/giveaway, /reroll) and Server Role List (/roles)."""

import asyncio
from collections import deque
import io
from pathlib import Path
import random
import re
import time
import aiohttp
import discord
from discord import app_commands
from discord.ext import commands
from cogs.chat import generate_custom_ai
from utils.db import (
    add_afk_mention,
    add_giveaway_entry,
    create_giveaway,
    get_active_giveaways,
    get_active_tracking_giveaways,
    get_afk,
    get_all_module_configs,
    get_autoreactor_mentions,
    get_autoreactors,
    get_giveaway,
    get_giveaway_entries,
    get_giveaway_stats,
    get_guild_settings,
    get_invite_leaderboard,
    get_inviter_members,
    get_latest_giveaway,
    get_member_invite,
    get_member_message_count,
    get_message_leaderboard,
    get_ongoing_giveaways,
    increment_giveaway_stat,
    increment_member_message,
    link_giveaway_tracking,
    mark_giveaway_ended,
    pop_afk,
    remove_giveaway_entry,
    reset_member_invites,
    reset_member_messages,
    save_member_invite,
    save_module_config,
    set_afk,
    set_autoreactor,
    set_autoreactor_mention,
    set_giveaway_channel_config,
    set_giveaway_track_mode,
    update_guild_setting,
)
from utils.helpers import DEFAULT_MOD_ROLE_ID, check_mod_access, check_prefix_mod_access, make_embed, pad_lines, parse_duration

EMOJI_ADD_ROLE_IDS = {1451964825016996032, DEFAULT_MOD_ROLE_ID}
CUSTOM_EMOJI_RE = re.compile(r"<(a?):([a-zA-Z0-9_]+):(\d+)>")
GIVEAWAY_BANNER_PATH = Path(__file__).resolve().parent.parent / "assets" / "giveaway_banner.jpg"


def _can_add_assets(member: discord.Member) -> bool:
    return member.id == member.guild.owner_id or any(r.id in EMOJI_ADD_ROLE_IDS for r in member.roles)


class AddEmojiView(discord.ui.View):
    """Step-by-step confirmation prompt to add external custom emojis one by one."""

    def __init__(self, emojis: list[tuple[bool, str, int]], author_id: int) -> None:
        super().__init__(timeout=120)
        self.emojis = emojis
        self.author_id = author_id
        self.index = 0
        self.added: list[str] = []
        self.skipped: int = 0
        self.failed: list[str] = []

    def build_prompt_embed(self, guild_name: str) -> discord.Embed:
        anim, name, eid = self.emojis[self.index]
        ext = "gif" if anim else "png"
        emoji_tag = f"<{'a' if anim else ''}:{name}:{eid}>"
        embed = make_embed(
            f"✨ Add External Emoji ({self.index + 1}/{len(self.emojis)})",
            f"{emoji_tag}  **`:{name}:`**\n\nAdd this emoji to **{guild_name}**?",
            discord.Color.blurple(),
        )
        embed.set_thumbnail(url=f"https://cdn.discordapp.com/emojis/{eid}.{ext}")
        if self.added:
            embed.set_footer(text=f"Added so far: {len(self.added)}")
        return embed

    def _build_summary_embed(self, user: discord.abc.User, stopped: bool = False) -> discord.Embed:
        lines = []
        if self.added:
            lines.append(f"**Added ({len(self.added)}):** {' '.join(self.added)}")
        if self.skipped:
            lines.append(f"**Skipped:** {self.skipped}")
        if self.failed:
            lines.append("**Failed:** " + ", ".join(self.failed))

        title = "🛑 Emoji Import Stopped" if stopped else ("✅ Emoji Import Complete" if self.added else "Done")
        color = discord.Color.green() if self.added else discord.Color.dark_grey()
        embed = make_embed(title, "\n".join(lines) or "No emojis were added.", color)
        embed.set_footer(text=f"Handled by {user.name}", icon_url=user.display_avatar.url)
        embed.timestamp = discord.utils.utcnow()
        return embed

    async def _advance(self, interaction: discord.Interaction, *, edit_original: bool) -> None:
        self.index += 1
        if self.index >= len(self.emojis):
            for item in self.children:
                if isinstance(item, discord.ui.Button):
                    item.disabled = True
            self.stop()
            embed = self._build_summary_embed(interaction.user)
        else:
            assert interaction.guild is not None
            embed = self.build_prompt_embed(interaction.guild.name)

        if edit_original:
            if interaction.message:
                await interaction.message.edit(embed=embed, view=self)
            else:
                await interaction.edit_original_response(embed=embed, view=self)
        else:
            await interaction.response.edit_message(embed=embed, view=self)

    @discord.ui.button(label="Add This", emoji="➕", style=discord.ButtonStyle.success)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return
        if interaction.user.id != self.author_id and not _can_add_assets(interaction.user):
            await interaction.response.send_message(
                "You are ineligible to add emojis.",
                ephemeral=True,
            )
            return

        await interaction.response.defer()
        anim, name, eid = self.emojis[self.index]
        ext = "gif" if anim else "png"
        url = f"https://cdn.discordapp.com/emojis/{eid}.{ext}"
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as session:
                async with session.get(url) as resp:
                    if resp.status != 200:
                        self.failed.append(f"`:{name}:` (download failed)")
                    else:
                        img_bytes = await resp.read()
                        new_emoji = await interaction.guild.create_custom_emoji(
                            name=name[:32],
                            image=img_bytes,
                            reason=f"Added by {interaction.user}",
                        )
                        self.added.append(str(new_emoji))
        except discord.HTTPException as exc:
            self.failed.append(f"`:{name}:` ({exc.text[:40]})")
        except Exception as exc:
            self.failed.append(f"`:{name}:` ({str(exc)[:40]})")

        await self._advance(interaction, edit_original=True)

    @discord.ui.button(label="Skip", emoji="⏭️", style=discord.ButtonStyle.secondary)
    async def skip(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if interaction.user.id != self.author_id and not _can_add_assets(interaction.user):
            await interaction.response.send_message("Only the requester can skip.", ephemeral=True)
            return
        self.skipped += 1
        await self._advance(interaction, edit_original=False)

    @discord.ui.button(label="Stop", emoji="✖️", style=discord.ButtonStyle.danger)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message("Only the requester can stop this.", ephemeral=True)
            return
        for item in self.children:
            if isinstance(item, discord.ui.Button):
                item.disabled = True
        self.stop()
        await interaction.response.edit_message(
            embed=self._build_summary_embed(interaction.user, stopped=True),
            view=self,
        )


class AddStickerView(discord.ui.View):
    """Confirmation prompt to add a sticker to the server."""

    def __init__(self, sticker: discord.StickerItem, author_id: int) -> None:
        super().__init__(timeout=60)
        self.sticker = sticker
        self.author_id = author_id

    @discord.ui.button(label="Add Sticker to Server", emoji="➕", style=discord.ButtonStyle.success)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return
        if interaction.user.id != self.author_id and not _can_add_assets(interaction.user):
            await interaction.response.send_message(
                "You are ineligible to add stickers.",
                ephemeral=True,
            )
            return

        if self.sticker.format == discord.StickerFormatType.lottie:
            await interaction.response.send_message(
                "Lottie (`.json`) stickers cannot be uploaded by Discord bots—only PNG/APNG/GIF stickers are supported.",
                ephemeral=True,
            )
            return

        await interaction.response.defer()
        ext = "gif" if self.sticker.format == discord.StickerFormatType.gif else "png"
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as session:
                async with session.get(self.sticker.url) as resp:
                    if resp.status != 200:
                        await interaction.followup.send("Failed to download sticker image.", ephemeral=True)
                        return
                    img_bytes = await resp.read()

            created = await interaction.guild.create_sticker(
                name=self.sticker.name[:30],
                description=f"Added by {interaction.user.name}",
                emoji="✨",
                file=discord.File(io.BytesIO(img_bytes), filename=f"sticker.{ext}"),
                reason=f"Added by {interaction.user}",
            )
            for item in self.children:
                if isinstance(item, discord.ui.Button):
                    item.disabled = True
            self.stop()

            embed = make_embed(
                "✅ Sticker Added",
                f"Added sticker **`{created.name}`** to **{interaction.guild.name}**!",
                discord.Color.green(),
            )
            embed.set_thumbnail(url=created.url)
            embed.set_footer(text=f"Added by {interaction.user.name}", icon_url=interaction.user.display_avatar.url)
            embed.timestamp = discord.utils.utcnow()
            if interaction.message:
                await interaction.message.edit(embed=embed, view=self)
            else:
                await interaction.edit_original_response(embed=embed, view=self)
        except discord.HTTPException as exc:
            await interaction.followup.send(f"Could not add sticker: `{exc.text}`", ephemeral=True)

    @discord.ui.button(label="Cancel", emoji="✖️", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message("Only the requester can cancel this.", ephemeral=True)
            return
        for item in self.children:
            if isinstance(item, discord.ui.Button):
                item.disabled = True
        self.stop()
        await interaction.response.edit_message(
            embed=make_embed("Cancelled", "No sticker was added.", discord.Color.dark_grey()),
            view=self,
        )


class GiveawayView(discord.ui.View):
    """Persistent giveaway entry, leave, and participants buttons."""

    def __init__(self) -> None:
        super().__init__(timeout=None)

    async def _update_entries_field(self, message: discord.Message, total: int) -> None:
        if not message.embeds:
            return
        embed = message.embeds[0]
        for i, field in enumerate(embed.fields):
            if field.name == "🎟️ Entries":
                embed.set_field_at(i, name="🎟️ Entries", value=f"**{total}**", inline=False)
                break
        try:
            await message.edit(embed=embed, view=self)
        except discord.HTTPException:
            pass

    @discord.ui.button(label="Enter Giveaway", emoji="🎉", style=discord.ButtonStyle.primary, custom_id="evermore_giveaway_enter")
    async def enter_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not interaction.message:
            return
        await interaction.response.defer(ephemeral=True)
        record = await get_giveaway(interaction.message.id)
        if not record or record.get("ended"):
            await interaction.followup.send("This giveaway has already ended!", ephemeral=True)
            return

        newly_added, total = await add_giveaway_entry(interaction.message.id, interaction.user.id)
        if not newly_added:
            await interaction.followup.send(
                "✅ You have **already enrolled** in this giveaway! Click **🚪 Leave Giveaway** if you want to withdraw.",
                ephemeral=True,
            )
            return

        await self._update_entries_field(interaction.message, total)
        await interaction.followup.send("🎉 You entered the giveaway! Good luck!", ephemeral=True)

    @discord.ui.button(label="Leave Giveaway", emoji="🚪", style=discord.ButtonStyle.danger, custom_id="evermore_giveaway_leave")
    async def leave_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not interaction.message:
            return
        await interaction.response.defer(ephemeral=True)
        record = await get_giveaway(interaction.message.id)
        if not record or record.get("ended"):
            await interaction.followup.send("This giveaway has already ended!", ephemeral=True)
            return

        removed, total = await remove_giveaway_entry(interaction.message.id, interaction.user.id)
        if not removed:
            await interaction.followup.send("You are not currently entered in this giveaway.", ephemeral=True)
            return

        await self._update_entries_field(interaction.message, total)
        await interaction.followup.send("🚪 You have left the giveaway.", ephemeral=True)

    @discord.ui.button(label="Members", emoji="👥", style=discord.ButtonStyle.secondary, custom_id="evermore_giveaway_members")
    async def members_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not interaction.message:
            return
        await interaction.response.defer(ephemeral=True)
        entries = await get_giveaway_entries(interaction.message.id)
        if not entries:
            await interaction.followup.send("No one has entered this giveaway yet.", ephemeral=True)
            return

        shown = entries[:40]
        lines = [f"`{idx}.` <@{uid}>" for idx, uid in enumerate(shown, start=1)]
        if len(entries) > 40:
            lines.append(f"\n*...and **{len(entries) - 40}** more participants*")

        embed = make_embed(
            f"👥 Giveaway Participants ({len(entries)})",
            "\n".join(lines),
            discord.Color.magenta(),
        )
        await interaction.followup.send(embed=embed, ephemeral=True)


class MemberListPaginator(discord.ui.View):
    """Reusable paginated list for /rolemembers and /bots."""

    def __init__(
        self,
        title: str,
        lines: list[str],
        color: discord.Color,
        thumbnail_url: str | None,
        author_id: int,
        hint: str,
        page_size: int = 20,
    ) -> None:
        super().__init__(timeout=120)
        self.title = title
        self.lines = lines
        self.color = color
        self.thumbnail_url = thumbnail_url
        self.author_id = author_id
        self.hint = hint
        self.page_size = page_size
        self.page = 0
        self.total_pages = max(1, (len(lines) + page_size - 1) // page_size)
        self._sync_buttons()

    def _sync_buttons(self) -> None:
        if self.total_pages <= 1:
            self.clear_items()
            return
        self.prev_btn.disabled = self.page == 0
        self.next_btn.disabled = self.page >= self.total_pages - 1

    def build_embed(self) -> discord.Embed:
        if not self.lines:
            return make_embed(self.title, "None found.", discord.Color.dark_grey())
        start = self.page * self.page_size
        chunk = self.lines[start : start + self.page_size]
        embed = make_embed(self.title, "\n".join(chunk), self.color)
        if self.thumbnail_url:
            embed.set_thumbnail(url=self.thumbnail_url)
        embed.set_footer(text=f"Page {self.page + 1} / {self.total_pages}  •  Total: {len(self.lines)}")
        return embed

    @discord.ui.button(label="Prev", emoji="◀️", style=discord.ButtonStyle.secondary)
    async def prev_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(f"Run `{self.hint}` to browse on your own!", ephemeral=True)
            return
        self.page = max(0, self.page - 1)
        self._sync_buttons()
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    @discord.ui.button(label="Next", emoji="▶️", style=discord.ButtonStyle.secondary)
    async def next_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(f"Run `{self.hint}` to browse on your own!", ephemeral=True)
            return
        self.page = min(self.total_pages - 1, self.page + 1)
        self._sync_buttons()
        await interaction.response.edit_message(embed=self.build_embed(), view=self)


class RolesPaginator(discord.ui.View):
    """Paginated server roles list."""

    def __init__(self, guild: discord.Guild, author_id: int, page_size: int = 15) -> None:
        super().__init__(timeout=120)
        self.guild = guild
        self.author_id = author_id
        self.roles = [r for r in reversed(guild.roles) if not r.is_default()]
        self.page_size = page_size
        self.page = 0
        self.total_pages = max(1, (len(self.roles) + page_size - 1) // page_size)
        self._sync_buttons()

    def _sync_buttons(self) -> None:
        self.prev_btn.disabled = self.page == 0
        self.next_btn.disabled = self.page >= self.total_pages - 1

    def build_embed(self) -> discord.Embed:
        if not self.roles:
            return make_embed(f"🎭 Roles — {self.guild.name}", "This server has no custom roles.", discord.Color.dark_grey())

        start = self.page * self.page_size
        chunk = self.roles[start : start + self.page_size]
        lines = [
            f"`{start + idx + 1:>2}.` {role.mention} — **{len(role.members)}** {'member' if len(role.members) == 1 else 'members'}"
            for idx, role in enumerate(chunk)
        ]
        embed = make_embed(
            f"🎭 Server Roles — {self.guild.name} ({len(self.roles)})",
            "\n".join(lines),
            discord.Color.teal(),
        )
        if self.guild.icon:
            embed.set_thumbnail(url=self.guild.icon.url)
        embed.set_footer(text=f"Page {self.page + 1} / {self.total_pages}")
        return embed

    @discord.ui.button(label="Prev", emoji="◀️", style=discord.ButtonStyle.secondary)
    async def prev_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message("Run `/roles` to browse on your own!", ephemeral=True)
            return
        self.page = max(0, self.page - 1)
        self._sync_buttons()
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    @discord.ui.button(label="Next", emoji="▶️", style=discord.ButtonStyle.secondary)
    async def next_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message("Run `/roles` to browse on your own!", ephemeral=True)
            return
        self.page = min(self.total_pages - 1, self.page + 1)
        self._sync_buttons()
        await interaction.response.edit_message(embed=self.build_embed(), view=self)


WELCOME_FALLBACKS = [
    "A wild {mention} just spawned in **{server}**—everyone act normal! ✨",
    "Look who finally made it! Welcome to **{server}**, {mention} 🌟",
    "Roll out the red carpet—{mention} has arrived in **{server}**! 🎉",
    "The stars aligned and brought {mention} to **{server}**. Make yourself at home! 🌙",
    "Swagat hai {mention}! **{server}** just got a whole lot cooler 🔥",
    "Fresh energy alert: {mention} just landed in **{server}**! 🚀",
    "Hey {mention}, glad you dropped by **{server}**—grab a seat and vibe with us! 🎧",
    "Plot twist: {mention} just joined **{server}** and raised the server's IQ by 10 points ✨",
    "Arre {mention} aa gaya! Welcome to **{server}**, let the fun begin 🥳",
    "Door's open, vibes are high—welcome to **{server}**, {mention}! 💫",
    "New challenger approaches: {mention} has entered **{server}**! ⚔️",
    "Someone check the guest list—oh wait, {mention} is VIP! Welcome to **{server}** 👑",
]


class MessageTrackingView(discord.ui.View):
    """Interactive panel to configure message tracking channels & mode."""

    def __init__(self, cog: "Community", guild: discord.Guild, author_id: int, cfg: dict) -> None:
        super().__init__(timeout=180)
        self.cog = cog
        self.guild = guild
        self.author_id = author_id
        self.cfg = dict(cfg)
        self._rebuild()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message("Open your own panel with `/msgtracking`.", ephemeral=True)
            return False
        return True

    def _rebuild(self) -> None:
        self.clear_items()
        enabled = self.cfg.get("enabled", True)
        mode = self.cfg.get("mode", "exclude")

        btn_toggle = discord.ui.Button(
            label="Tracking: ON" if enabled else "Tracking: OFF",
            emoji="🟢" if enabled else "🔴",
            style=discord.ButtonStyle.success if enabled else discord.ButtonStyle.danger,
            row=0,
        )
        btn_toggle.callback = self._on_toggle  # type: ignore[method-assign]
        self.add_item(btn_toggle)

        btn_mode = discord.ui.Button(
            label="Mode: Exclude Channels" if mode == "exclude" else "Mode: Count Only Selected",
            emoji="🚫" if mode == "exclude" else "✅",
            style=discord.ButtonStyle.primary,
            row=0,
        )
        btn_mode.callback = self._on_mode  # type: ignore[method-assign]
        self.add_item(btn_mode)

        btn_clear = discord.ui.Button(label="Clear Channels", emoji="🗑️", style=discord.ButtonStyle.secondary, row=0)
        btn_clear.callback = self._on_clear  # type: ignore[method-assign]
        self.add_item(btn_clear)

        ch_sel = discord.ui.ChannelSelect(
            placeholder="Add channels to list...",
            channel_types=[discord.ChannelType.text, discord.ChannelType.voice, discord.ChannelType.forum, discord.ChannelType.news],
            min_values=1,
            max_values=15,
            row=1,
        )
        ch_sel.callback = self._on_pick_channels  # type: ignore[method-assign]
        self.add_item(ch_sel)

    async def _save_and_refresh(self, interaction: discord.Interaction) -> None:
        await self.cog._save_msg_tracking_cfg(self.guild.id, self.cfg)
        self._rebuild()
        await interaction.response.edit_message(embed=self.cog._build_msg_tracking_embed(self.cfg), view=self)

    async def _on_toggle(self, interaction: discord.Interaction) -> None:
        self.cfg["enabled"] = not self.cfg.get("enabled", True)
        await self._save_and_refresh(interaction)

    async def _on_mode(self, interaction: discord.Interaction) -> None:
        self.cfg["mode"] = "include" if self.cfg.get("mode", "exclude") == "exclude" else "exclude"
        await self._save_and_refresh(interaction)

    async def _on_clear(self, interaction: discord.Interaction) -> None:
        self.cfg["channel_ids"] = []
        await self._save_and_refresh(interaction)

    async def _on_pick_channels(self, interaction: discord.Interaction) -> None:
        picked = [int(v) for v in interaction.data.get("values", [])]  # type: ignore[union-attr]
        existing = self.cfg.get("channel_ids", [])
        self.cfg["channel_ids"] = list(dict.fromkeys([*existing, *picked]))
        await self._save_and_refresh(interaction)


class GiveawayLBSelectView(discord.ui.View):
    """Dropdown to pick an ongoing giveaway and view its live message/invite leaderboard."""

    def __init__(self, cog: "Community", guild: discord.Guild, giveaways: list[dict], viewer_id: int) -> None:
        super().__init__(timeout=180)
        self.cog = cog
        self.guild = guild
        self.viewer_id = viewer_id

        options = []
        for g in giveaways[:25]:
            prize = str(g.get("prize") or "Giveaway")[:80]
            tracked = "Tracked" if float(g.get("track_end") or 0) > 0 else "Not linked"
            options.append(
                discord.SelectOption(
                    label=prize,
                    value=str(g["message_id"]),
                    description=f"ID: {g['message_id']} • {tracked}"[:100],
                    emoji="🎁",
                )
            )
        sel = discord.ui.Select(placeholder="Select an ongoing giveaway...", options=options)
        sel.callback = self._on_select  # type: ignore[method-assign]
        self.add_item(sel)

    async def _on_select(self, interaction: discord.Interaction) -> None:
        mid = int(interaction.data["values"][0])  # type: ignore[index]
        record = await get_giveaway(mid)
        if not record or record.get("guild_id") != self.guild.id:
            await interaction.response.send_message("Giveaway not found.", ephemeral=True)
            return
        entries = await get_giveaway_entries(mid)
        embed = await self.cog._build_giveaway_lb_embed(self.guild, record, entries, interaction.user.id)
        await interaction.response.edit_message(embed=embed, view=self)


class GiveawayTrackingConfigView(discord.ui.View):
    """Interactive channel & tracking-type config panel for a specific giveaway."""

    MODE_ORDER = ("inherit", "include", "exclude")
    MODE_LABELS = {
        "inherit": "🌐 Server Default",
        "include": "✅ Count Only Selected",
        "exclude": "🚫 Exclude Selected",
    }
    TRACK_ORDER = ("both", "messages", "invites")
    TRACK_LABELS = {
        "both": "📊 Both (Msgs & Invites)",
        "messages": "💬 Messages Only",
        "invites": "📩 Invites Only",
    }

    def __init__(self, cog: "Community", guild: discord.Guild, record: dict, author_id: int) -> None:
        super().__init__(timeout=180)
        import json

        self.cog = cog
        self.guild = guild
        self.record = dict(record)
        self.author_id = author_id
        self.track_mode = str(record.get("track_mode") or "both")
        self.channel_mode = str(record.get("track_channel_mode") or "inherit")
        try:
            self.channel_ids = [int(x) for x in json.loads(record.get("track_channel_ids") or "[]")]
        except Exception:
            self.channel_ids = []
        self._rebuild()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message("Open your own panel with `/gwy_config`.", ephemeral=True)
            return False
        return True

    def _rebuild(self) -> None:
        self.clear_items()
        btn_track = discord.ui.Button(
            label=f"Tracking: {self.TRACK_LABELS.get(self.track_mode, self.track_mode)}",
            style=discord.ButtonStyle.success,
            row=0,
        )
        btn_track.callback = self._on_cycle_track  # type: ignore[method-assign]
        self.add_item(btn_track)

        btn_mode = discord.ui.Button(
            label=f"Channel Mode: {self.MODE_LABELS.get(self.channel_mode, self.channel_mode)}",
            style=discord.ButtonStyle.primary,
            row=0,
        )
        btn_mode.callback = self._on_cycle_mode  # type: ignore[method-assign]
        self.add_item(btn_mode)

        btn_clear = discord.ui.Button(label="Clear Channels", emoji="🗑️", style=discord.ButtonStyle.danger, row=0)
        btn_clear.callback = self._on_clear  # type: ignore[method-assign]
        self.add_item(btn_clear)

        ch_sel = discord.ui.ChannelSelect(
            placeholder="Add channels for this giveaway...",
            channel_types=[discord.ChannelType.text, discord.ChannelType.voice, discord.ChannelType.forum, discord.ChannelType.news],
            min_values=1,
            max_values=15,
            row=1,
        )
        ch_sel.callback = self._on_pick_channels  # type: ignore[method-assign]
        self.add_item(ch_sel)

    def build_embed(self) -> discord.Embed:
        ch_txt = ", ".join(f"<#{cid}>" for cid in self.channel_ids) if self.channel_ids else "`None`"
        if self.channel_mode == "include" and not self.channel_ids:
            ch_txt = "`None` *(pick channels below — using Server Default until selected)*"
        embed = make_embed(
            f"⚙️  Giveaway Tracking Config  •  {self.record['prize']}",
            pad_lines(
                f"🆔 **Giveaway ID:** `{self.record['message_id']}`",
                f"📊 **Tracking:** **{self.TRACK_LABELS.get(self.track_mode, self.track_mode)}**",
                f"📡 **Channel Mode:** **{self.MODE_LABELS.get(self.channel_mode, self.channel_mode)}**",
            ),
            discord.Color.teal(),
        )
        embed.add_field(name=f"Selected Channels ({len(self.channel_ids)})", value=ch_txt[:1000], inline=False)
        embed.set_footer(text="Server Default uses /tracking_config. Include counts ONLY selected channels; Exclude skips them.")
        return embed

    async def _save_and_refresh(self, interaction: discord.Interaction) -> None:
        await set_giveaway_channel_config(self.record["message_id"], self.channel_mode, self.channel_ids)
        self._rebuild()
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    async def _on_cycle_track(self, interaction: discord.Interaction) -> None:
        idx = self.TRACK_ORDER.index(self.track_mode) if self.track_mode in self.TRACK_ORDER else 0
        self.track_mode = self.TRACK_ORDER[(idx + 1) % len(self.TRACK_ORDER)]
        await set_giveaway_track_mode(self.record["message_id"], self.track_mode, time.time())
        self._rebuild()
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    async def _on_cycle_mode(self, interaction: discord.Interaction) -> None:
        idx = self.MODE_ORDER.index(self.channel_mode) if self.channel_mode in self.MODE_ORDER else 0
        self.channel_mode = self.MODE_ORDER[(idx + 1) % len(self.MODE_ORDER)]
        await self._save_and_refresh(interaction)

    async def _on_clear(self, interaction: discord.Interaction) -> None:
        self.channel_ids = []
        await self._save_and_refresh(interaction)

    async def _on_pick_channels(self, interaction: discord.Interaction) -> None:
        picked = [int(v) for v in interaction.data.get("values", [])]  # type: ignore[union-attr]
        self.channel_ids = list(dict.fromkeys([*self.channel_ids, *picked]))
        if self.channel_mode == "inherit":
            self.channel_mode = "include"
        await self._save_and_refresh(interaction)


class GiveawayConfigPickerView(discord.ui.View):
    """Dropdown to pick an ongoing giveaway before opening its channel tracking config."""

    def __init__(self, cog: "Community", guild: discord.Guild, giveaways: list[dict], author_id: int) -> None:
        super().__init__(timeout=180)
        self.cog = cog
        self.guild = guild
        self.author_id = author_id
        options = [
            discord.SelectOption(
                label=str(g.get("prize") or "Giveaway")[:80],
                value=str(g["message_id"]),
                description=f"ID: {g['message_id']} • Mode: {g.get('track_channel_mode') or 'inherit'}"[:100],
                emoji="⚙️",
            )
            for g in giveaways[:25]
        ]
        sel = discord.ui.Select(placeholder="Select a giveaway to configure...", options=options)
        sel.callback = self._on_pick  # type: ignore[method-assign]
        self.add_item(sel)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message("Open your own panel with `/gwy_config`.", ephemeral=True)
            return False
        return True

    async def _on_pick(self, interaction: discord.Interaction) -> None:
        mid = int(interaction.data["values"][0])  # type: ignore[index]
        record = await get_giveaway(mid)
        if not record or record.get("guild_id") != self.guild.id:
            await interaction.response.send_message("Giveaway not found.", ephemeral=True)
            return
        view = GiveawayTrackingConfigView(self.cog, self.guild, record, self.author_id)
        await interaction.response.edit_message(embed=view.build_embed(), view=view)


class AutoReactorEmojisModal(discord.ui.Modal, title="Set Auto-Reaction Emojis"):
    emojis_input = discord.ui.TextInput(
        label="Emojis (space or comma separated)",
        placeholder="e.g. 🔥 ❤️ 😂 <:custom:123456789>",
        max_length=300,
    )

    def __init__(self, view: "AutoReactorView", target_kind: str, target_id: int, current_emojis: list[str]) -> None:
        super().__init__()
        self.ar_view = view
        self.target_kind = target_kind
        self.target_id = target_id
        if current_emojis:
            self.emojis_input.default = " ".join(current_emojis)[:300]

    async def on_submit(self, interaction: discord.Interaction) -> None:
        raw = self.emojis_input.value.replace(",", " ").split()
        emojis = [e.strip() for e in raw if e.strip()][:10]
        if not emojis:
            await interaction.response.send_message("Please enter at least one emoji.", ephemeral=True)
            return
        inaccessible: list[str] = []
        for em in emojis:
            m = CUSTOM_EMOJI_RE.fullmatch(em)
            if m and self.ar_view.cog.bot.get_emoji(int(m.group(3))) is None:
                inaccessible.append(em)
        if inaccessible:
            await interaction.response.send_message(
                f"❌ I don't have access to: {' '.join(inaccessible)}\n"
                "Discord only lets bots react with standard Unicode emojis or custom emojis from servers the bot is in.",
                ephemeral=True,
            )
            return
        if self.target_kind == "mention":
            await set_autoreactor_mention(self.ar_view.guild.id, self.target_id, emojis)
            await self.ar_view.cog.reload_autoreact_mention_cache(self.ar_view.guild.id)
        else:
            await set_autoreactor(self.ar_view.guild.id, self.target_id, emojis)
            await self.ar_view.cog.reload_autoreact_cache(self.ar_view.guild.id)
        await self.ar_view.refresh(interaction)


class AutoReactorView(discord.ui.View):
    """Interactive setup panel for channel and tag/mention auto-reactions."""

    def __init__(self, cog: "Community", guild: discord.Guild, author_id: int, selected_channel_id: int | None = None) -> None:
        super().__init__(timeout=180)
        self.cog = cog
        self.guild = guild
        self.author_id = author_id
        self.target_kind: str = "channel"
        self.target_id: int | None = selected_channel_id
        self._routes: dict[int, list[str]] = {}
        self._mention_routes: dict[int, list[str]] = {}

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message("Open your own panel with `/autoreactor`.", ephemeral=True)
            return False
        return True

    async def load(self) -> None:
        self._routes = await self.cog._get_autoreactors(self.guild.id)
        self._mention_routes = await self.cog._get_autoreactor_mentions(self.guild.id)
        if self.target_id is None:
            if self._routes:
                self.target_kind = "channel"
                self.target_id = next(iter(self._routes))
            elif self._mention_routes:
                self.target_kind = "mention"
                self.target_id = next(iter(self._mention_routes))
        self._rebuild()

    def _rebuild(self) -> None:
        self.clear_items()
        ch_sel = discord.ui.ChannelSelect(
            placeholder="Select a channel to configure auto-reactions...",
            channel_types=[discord.ChannelType.text, discord.ChannelType.news, discord.ChannelType.forum],
            min_values=1,
            max_values=1,
            row=0,
        )
        ch_sel.callback = self._on_pick_channel  # type: ignore[method-assign]
        self.add_item(ch_sel)

        usr_sel = discord.ui.UserSelect(
            placeholder="Or select a member to react when they are tagged...",
            min_values=1,
            max_values=1,
            row=1,
        )
        usr_sel.callback = self._on_pick_user  # type: ignore[method-assign]
        self.add_item(usr_sel)

        btn_all = discord.ui.Button(
            label="All Channels",
            emoji="🌐",
            style=discord.ButtonStyle.secondary,
            row=2,
        )
        btn_all.callback = self._on_pick_all_channels  # type: ignore[method-assign]
        self.add_item(btn_all)

        btn_me = discord.ui.Button(
            label="My Tag",
            emoji="🏷️",
            style=discord.ButtonStyle.secondary,
            row=2,
        )
        btn_me.callback = self._on_pick_my_tag  # type: ignore[method-assign]
        self.add_item(btn_me)

        btn_set = discord.ui.Button(
            label="Set / Edit Emojis",
            emoji="✨",
            style=discord.ButtonStyle.primary,
            disabled=(self.target_id is None),
            row=2,
        )
        btn_set.callback = self._on_set_emojis  # type: ignore[method-assign]
        self.add_item(btn_set)

        has_rule = (
            self.target_id is not None
            and (
                (self.target_kind == "mention" and self.target_id in self._mention_routes)
                or (self.target_kind == "channel" and self.target_id in self._routes)
            )
        )
        btn_del = discord.ui.Button(
            label="Remove",
            emoji="🗑️",
            style=discord.ButtonStyle.danger,
            disabled=not has_rule,
            row=2,
        )
        btn_del.callback = self._on_remove  # type: ignore[method-assign]
        self.add_item(btn_del)

    def build_embed(self) -> discord.Embed:
        sections: list[str] = []
        if self._routes:
            ch_lines = []
            for cid, ems in self._routes.items():
                marker = "👉 " if (self.target_kind == "channel" and cid == self.target_id) else "• "
                ch_lbl = "🌐 **All Channels**" if cid == 0 else f"<#{cid}>"
                ch_lines.append(f"{marker}{ch_lbl} → {' '.join(ems)}")
            sections.append("**Channels**\n" + "\n".join(ch_lines[:15]))
        if self._mention_routes:
            tag_lines = []
            for uid, ems in self._mention_routes.items():
                marker = "👉 " if (self.target_kind == "mention" and uid == self.target_id) else "• "
                tag_lines.append(f"{marker}<@{uid}> (when tagged) → {' '.join(ems)}")
            sections.append("**Tag / Mention Triggers**\n" + "\n".join(tag_lines[:15]))

        desc = (
            "\n\n".join(sections)
            if sections
            else "*No auto-reactor rules configured yet. Select a channel, click **All Channels**, or pick a member / **My Tag** and click **Set / Edit Emojis**.*"
        )

        if self.target_kind == "mention" and self.target_id is not None:
            sel_txt = f"🏷️ <@{self.target_id}> *(when tagged)*"
        elif self.target_id == 0:
            sel_txt = "🌐 **All Channels**"
        elif self.target_id:
            sel_txt = f"<#{self.target_id}>"
        else:
            sel_txt = "`None`"

        embed = make_embed(
            "⚡  AutoReactor Setup",
            f"Automatically react to messages in selected channels or when a member is tagged.\n\n**Selected Target:** {sel_txt}\n\n{desc}",
            discord.Color.purple(),
        )
        embed.set_footer(text="Supports standard Unicode emojis and custom server emojis (up to 10 per rule).")
        return embed

    async def refresh(self, interaction: discord.Interaction) -> None:
        await self.load()
        if interaction.response.is_done():
            await interaction.edit_original_response(embed=self.build_embed(), view=self)
        else:
            await interaction.response.edit_message(embed=self.build_embed(), view=self)

    async def _on_pick_channel(self, interaction: discord.Interaction) -> None:
        self.target_kind = "channel"
        self.target_id = int(interaction.data["values"][0])  # type: ignore[index]
        await self.refresh(interaction)

    async def _on_pick_user(self, interaction: discord.Interaction) -> None:
        self.target_kind = "mention"
        self.target_id = int(interaction.data["values"][0])  # type: ignore[index]
        await self.refresh(interaction)

    async def _on_pick_all_channels(self, interaction: discord.Interaction) -> None:
        self.target_kind = "channel"
        self.target_id = 0
        await self.refresh(interaction)

    async def _on_pick_my_tag(self, interaction: discord.Interaction) -> None:
        self.target_kind = "mention"
        self.target_id = interaction.user.id
        await self.refresh(interaction)

    async def _on_set_emojis(self, interaction: discord.Interaction) -> None:
        if self.target_id is None:
            return
        pool = self._mention_routes if self.target_kind == "mention" else self._routes
        cur = pool.get(self.target_id, [])
        await interaction.response.send_modal(AutoReactorEmojisModal(self, self.target_kind, self.target_id, cur))

    async def _on_remove(self, interaction: discord.Interaction) -> None:
        if self.target_id is None:
            return
        if self.target_kind == "mention":
            await set_autoreactor_mention(self.guild.id, self.target_id, [])
            await self.cog.reload_autoreact_mention_cache(self.guild.id)
        else:
            await set_autoreactor(self.guild.id, self.target_id, [])
            await self.cog.reload_autoreact_cache(self.guild.id)
        await self.refresh(interaction)


class Community(commands.Cog):
    """Giveaways, server role directory, welcome greetings, and emoji/sticker tools."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self._tasks: dict[int, asyncio.Task] = {}
        self._recent_welcomes: deque[int] = deque(maxlen=6)
        self._invite_cache: dict[int, dict[str, int]] = {}
        self._vanity_cache: dict[int, tuple[str | None, int]] = {}
        self._msg_cfg_cache: dict[int, dict] = {}
        self._autoreact_cache: dict[int, dict[int, list[str]]] = {}
        self._autoreact_mention_cache: dict[int, dict[int, list[str]]] = {}

    async def cog_load(self) -> None:
        for record in await get_active_giveaways():
            self._schedule_giveaway(record)
        if self.bot.is_ready():
            for guild in self.bot.guilds:
                await self._cache_guild_invites(guild)

    @commands.Cog.listener()
    async def on_ready(self) -> None:
        for guild in self.bot.guilds:
            await self._cache_guild_invites(guild)

    async def _cache_guild_invites(self, guild: discord.Guild) -> None:
        """Snapshot invite uses and vanity invite uses for a guild."""
        try:
            invites = await guild.invites()
            self._invite_cache[guild.id] = {inv.code: (inv.uses or 0) for inv in invites}
        except (discord.Forbidden, discord.HTTPException):
            pass
        try:
            vanity = await guild.vanity_invite()
            if vanity:
                self._vanity_cache[guild.id] = (vanity.code, vanity.uses or 0)
        except (discord.Forbidden, discord.HTTPException):
            pass

    @commands.Cog.listener()
    async def on_invite_create(self, invite: discord.Invite) -> None:
        if invite.guild and isinstance(invite.guild, discord.Guild):
            cache = self._invite_cache.setdefault(invite.guild.id, {})
            cache[invite.code] = invite.uses or 0

    @commands.Cog.listener()
    async def on_invite_delete(self, invite: discord.Invite) -> None:
        if invite.guild and isinstance(invite.guild, discord.Guild):
            cache = self._invite_cache.get(invite.guild.id)
            if cache:
                cache.pop(invite.code, None)

    async def _track_member_invite(self, member: discord.Member) -> None:
        """Determine which invite or vanity URL a new member used and persist it."""
        guild = member.guild
        prev_invites = self._invite_cache.get(guild.id, {})
        inviter_id: int | None = None
        invite_code: str | None = None
        join_source = "unknown"

        try:
            current_invites = await guild.invites()
            for inv in current_invites:
                prev_uses = prev_invites.get(inv.code, 0)
                cur_uses = inv.uses or 0
                if cur_uses > prev_uses or (inv.code not in prev_invites and cur_uses >= 1):
                    inviter_id = inv.inviter.id if inv.inviter else None
                    invite_code = inv.code
                    join_source = "invite"
                    break
            self._invite_cache[guild.id] = {inv.code: (inv.uses or 0) for inv in current_invites}
        except (discord.Forbidden, discord.HTTPException):
            pass

        if join_source == "unknown":
            prev_v_code, prev_v_uses = self._vanity_cache.get(guild.id, (None, 0))
            try:
                vanity = await guild.vanity_invite()
                if vanity:
                    cur_v_uses = vanity.uses or 0
                    if cur_v_uses > prev_v_uses or (prev_v_code == vanity.code and cur_v_uses > prev_v_uses):
                        invite_code = vanity.code
                        join_source = "vanity"
                    self._vanity_cache[guild.id] = (vanity.code, cur_v_uses)
            except (discord.Forbidden, discord.HTTPException):
                pass

        now_ts = time.time()
        await save_member_invite(guild.id, member.id, inviter_id, invite_code, join_source, now_ts)
        if join_source == "invite" and inviter_id:
            for gwy in await get_active_tracking_giveaways(guild.id, now_ts, kind="invites"):
                await increment_giveaway_stat(gwy["message_id"], guild.id, inviter_id, invites=1)

    def _schedule_giveaway(self, record: dict) -> None:
        msg_id = record["message_id"]
        delay = max(0.0, record["ends_at"] - time.time())

        async def _runner() -> None:
            await asyncio.sleep(delay)
            await self._finish_giveaway(msg_id)

        self._tasks[msg_id] = asyncio.create_task(_runner())

    async def _finish_giveaway(self, message_id: int) -> None:
        record = await get_giveaway(message_id)
        if not record or record.get("ended"):
            return
        await mark_giveaway_ended(message_id)

        channel = self.bot.get_channel(record["channel_id"])
        if not isinstance(channel, discord.TextChannel):
            return

        entries = await get_giveaway_entries(message_id)
        winners_count = min(record["winners_count"], len(entries))
        winners = random.sample(entries, winners_count) if winners_count > 0 else []
        winner_text = ", ".join(f"<@{uid}>" for uid in winners) if winners else "No valid entries."

        try:
            msg = await channel.fetch_message(message_id)
            embed = make_embed(
                "<a:Delhi_Gift:1580113346500362292>  Giveaway Ended",
                pad_lines(
                    f"# <a:Delhi_Gift:1580113346500362292>  {record['prize']}",
                    f"**🏆 Winners:** {winner_text}",
                    "──────────────────",
                ),
                discord.Color.dark_grey(),
            )
            embed.add_field(
                name="📋  Summary",
                value=pad_lines(
                    f"<:bluecrown:1580113392826458153>  **Host:** <@{record['host_id']}>",
                    f"🎟️  **Total Entries:** **{len(entries)}**",
                    "<a:IND_Pin:1580113410605977620>  **Status:** 🔒 **Ended**",
                ),
                inline=False,
            )
            disabled_view = GiveawayView()
            for item in disabled_view.children:
                if isinstance(item, discord.ui.Button):
                    item.disabled = True
            await msg.edit(embed=embed, view=disabled_view)
        except discord.HTTPException:
            pass

        if winners:
            await channel.send(f"🎉 Congratulations {winner_text}! You won **{record['prize']}**!")
        else:
            await channel.send(f"<a:Delhi_Gift:1580113346500362292> Giveaway for **{record['prize']}** ended with no entries.")

        report_embed = await self._build_giveaway_report_embed(channel.guild, record, entries, winners)
        try:
            await channel.send(embed=report_embed)
        except discord.HTTPException:
            pass

    @staticmethod
    def _format_counting_window(t_start: float, t_end: float) -> str:
        if t_start <= 0 or t_end <= 0:
            return "Not linked"
        secs = max(0, int(t_end - t_start))
        days, rem = divmod(secs, 86400)
        hrs, rem = divmod(rem, 3600)
        mins, _ = divmod(rem, 60)
        dur_parts = []
        if days:
            dur_parts.append(f"{days}d")
        if hrs:
            dur_parts.append(f"{hrs}h")
        if mins or not dur_parts:
            dur_parts.append(f"{mins}m")
        dur_str = " ".join(dur_parts)
        rel_verb = "ended" if time.time() >= t_end else "ends"
        return f"<t:{int(t_start)}:f> → <t:{int(t_end)}:f> (`{dur_str}` • {rel_verb} <t:{int(t_end)}:R>)"

    async def _build_giveaway_report_embed(
        self,
        guild: discord.Guild,
        record: dict,
        entries: list[int],
        winners: list[int] | None = None,
    ) -> discord.Embed:
        stats = await get_giveaway_stats(record["message_id"])
        part_stats = stats
        by_user = {s["user_id"]: s for s in stats}

        total_msgs = sum(s["messages_count"] for s in part_stats)
        total_invs = sum(s["invites_count"] for s in part_stats)
        t_start = float(record.get("track_start") or 0)
        t_end = float(record.get("track_end") or record.get("ends_at") or 0)
        track_mode = str(record.get("track_mode") or "both")
        window_str = (
            self._format_counting_window(t_start, t_end)
            if t_start > 0 and t_end > 0
            else "Giveaway duration"
        )
        summary_parts = [f"🎟️ **Participants:** **{len(entries)}**"]
        if track_mode in ("both", "messages"):
            summary_parts.append(f"💬 **Messages:** **{total_msgs:,}**")
        if track_mode in ("both", "invites"):
            summary_parts.append(f"📩 **Invites:** **{total_invs:,}**")

        embed = make_embed(
            f"📊  Giveaway Activity Report  •  {record['prize']}",
            pad_lines(
                f"🆔 **Giveaway ID:** `{record['message_id']}`",
                f"⏱️ **Counting Window:** {window_str}",
                "   •   ".join(summary_parts),
            ),
            discord.Color.blurple(),
        )

        if winners:
            win_lines = []
            for uid in winners:
                st = by_user.get(uid, {"messages_count": 0, "invites_count": 0})
                if track_mode == "messages":
                    stat_txt = f"**{st['messages_count']:,}** msgs"
                elif track_mode == "invites":
                    stat_txt = f"**{st['invites_count']:,}** invites"
                else:
                    stat_txt = f"**{st['messages_count']:,}** msgs • **{st['invites_count']:,}** invites"
                win_lines.append(f"🏆 <@{uid}> — {stat_txt}")
            embed.add_field(name="Winner Stats (During Giveaway)", value="\n".join(win_lines), inline=False)

        top_msgs = (
            sorted((s for s in part_stats if s["messages_count"] > 0), key=lambda s: s["messages_count"], reverse=True)[:5]
            if track_mode in ("both", "messages")
            else []
        )
        if top_msgs:
            embed.add_field(
                name="💬 Top Participants (Messages)",
                value="\n".join(f"`{i}.` <@{s['user_id']}> — **{s['messages_count']:,}**" for i, s in enumerate(top_msgs, 1)),
                inline=True,
            )

        top_invs = (
            sorted((s for s in part_stats if s["invites_count"] > 0), key=lambda s: s["invites_count"], reverse=True)[:5]
            if track_mode in ("both", "invites")
            else []
        )
        if top_invs:
            embed.add_field(
                name="📩 Top Participants (Invites)",
                value="\n".join(f"`{i}.` <@{s['user_id']}> — **{s['invites_count']:,}**" for i, s in enumerate(top_invs, 1)),
                inline=True,
            )

        if not top_msgs and not top_invs:
            embed.add_field(name="Activity", value="*No participant messages or invites recorded during this window.*", inline=False)

        status_note = "🔒 Ended" if record.get("ended") else "🟢 Tracking Still Active"
        embed.set_footer(text=f"Server: {guild.name} • {status_note}")
        return embed

    @app_commands.command(name="giveaway", description="Start an interactive giveaway (e.g. 10m, 2h, 1d).")
    @app_commands.describe(
        duration="Format: m=minutes, h=hours, d=days, mon=months, y=years (e.g. 10m, 2h, 1d)",
        winners="Number of winners (1-10)",
        prize="What you are giving away",
        track_duration="Optional custom counting window (e.g. 30m, 1h). Defaults to giveaway duration.",
    )
    @app_commands.guild_only()
    async def giveaway(
        self,
        interaction: discord.Interaction,
        duration: str,
        winners: app_commands.Range[int, 1, 10],
        prize: str,
        track_duration: str | None = None,
    ) -> None:
        if not await check_mod_access(interaction):
            return
        if not interaction.guild or not isinstance(interaction.channel, discord.TextChannel):
            return

        parsed = parse_duration(duration)
        if not parsed:
            await interaction.response.send_message(
                "Invalid duration. Use `m`, `h`, `d`, `mon`, or `y` — e.g. `10m`, `2h`, `1d`.",
                ephemeral=True,
            )
            return

        delta, label = parsed
        now_dt = discord.utils.utcnow()
        now_ts = now_dt.timestamp()
        end_dt = now_dt + delta
        ends_ts = end_dt.timestamp()

        if track_duration:
            t_parsed = parse_duration(track_duration)
            if not t_parsed:
                await interaction.response.send_message(
                    "Invalid `track_duration`. Use `m`, `h`, `d` — e.g. `30m`, `1h`.",
                    ephemeral=True,
                )
                return
            t_delta, t_label = t_parsed
            track_end_dt = now_dt + t_delta
            track_end_ts = track_end_dt.timestamp()
            track_str = f"{discord.utils.format_dt(track_end_dt, style='R')} ({t_label})"
        else:
            track_end_ts = ends_ts
            track_str = f"Full giveaway duration ({label})"

        embed = make_embed(
            "<a:Delhi_Gift:1580113346500362292>  EVERMORE GIVEAWAY",
            pad_lines(
                f"# <a:Delhi_Gift:1580113346500362292>  {prize}",
                "<a:GF_Stars:1580113374908391426>  Click **🎉 Enter Giveaway** below to join!",
                "──────────────────",
            ),
            discord.Color.magenta(),
        )
        if interaction.guild.icon:
            embed.set_thumbnail(url=interaction.guild.icon.url)
        embed.add_field(
            name="📋  Giveaway Details",
            value=pad_lines(
                f"🏆  **Winners:** **{winners}**",
                f"⏱️  **Ends:** {discord.utils.format_dt(end_dt, style='R')} ({label})",
                f"📊  **Activity Count:** {track_str}",
                f"<:bluecrown:1580113392826458153>  **Hosted By:** {interaction.user.mention}",
                "<a:IND_Pin:1580113410605977620>  **Status:** 🟢 **Open**\n\u200b",
            ),
            inline=False,
        )
        embed.add_field(name="🎟️ Entries", value="**0**", inline=False)
        embed.set_footer(text=f"Hosted by {interaction.user.name}", icon_url=interaction.user.display_avatar.url)
        embed.timestamp = end_dt

        await interaction.response.send_message(embed=embed, view=GiveawayView())
        msg = await interaction.original_response()
        await create_giveaway(
            msg.id,
            interaction.guild.id,
            interaction.channel.id,
            interaction.user.id,
            prize,
            winners,
            ends_ts,
            track_start=now_ts,
            track_end=track_end_ts,
        )
        self._schedule_giveaway(
            {
                "message_id": msg.id,
                "channel_id": interaction.channel.id,
                "ends_at": ends_ts,
            }
        )

    @app_commands.command(name="gwy_report", description="View the linked message & invite counting report for a giveaway.")
    @app_commands.describe(message_id="The message ID of the giveaway")
    @app_commands.guild_only()
    async def gwy_report(self, interaction: discord.Interaction, message_id: str) -> None:
        if not interaction.guild or not await check_mod_access(interaction):
            return
        try:
            mid = int(message_id.strip())
        except ValueError:
            await interaction.response.send_message("Please provide a valid numeric giveaway message ID.", ephemeral=True)
            return
        record = await get_giveaway(mid)
        if not record or record.get("guild_id") != interaction.guild.id:
            await interaction.response.send_message("Giveaway not found for this server.", ephemeral=True)
            return
        entries = await get_giveaway_entries(mid)
        await interaction.response.send_message(embed=await self._build_giveaway_report_embed(interaction.guild, record, entries))

    @commands.command(name="gwyreport", aliases=["gwy_report", "giveawayreport"])
    @commands.guild_only()
    async def prefix_gwyreport(self, ctx: commands.Context, message_id: int) -> None:
        if not ctx.guild or not await check_prefix_mod_access(ctx):
            return
        record = await get_giveaway(message_id)
        if not record or record.get("guild_id") != ctx.guild.id:
            await ctx.reply("Giveaway not found for this server.", delete_after=6, mention_author=False)
            return
        entries = await get_giveaway_entries(message_id)
        await ctx.reply(embed=await self._build_giveaway_report_embed(ctx.guild, record, entries), mention_author=False)

    @app_commands.command(name="gwy_link", description="Link message and/or invite tracking to an already ongoing giveaway.")
    @app_commands.describe(
        message_id="The message ID of the ongoing giveaway",
        track_type="What to track for this giveaway (Messages Only, Invites Only, or Both)",
        track_duration="Optional custom counting window from now (e.g. 30m, 1h). Defaults to giveaway's end time.",
    )
    @app_commands.choices(
        track_type=[
            app_commands.Choice(name="Both (Messages & Invites)", value="both"),
            app_commands.Choice(name="Messages Only", value="messages"),
            app_commands.Choice(name="Invites Only", value="invites"),
        ]
    )
    @app_commands.guild_only()
    async def gwy_link(
        self,
        interaction: discord.Interaction,
        message_id: str,
        track_type: app_commands.Choice[str] | None = None,
        track_duration: str | None = None,
    ) -> None:
        if not interaction.guild or not await check_mod_access(interaction):
            return
        try:
            mid = int(message_id.strip())
        except ValueError:
            await interaction.response.send_message("Please provide a valid numeric giveaway message ID.", ephemeral=True)
            return
        record = await get_giveaway(mid)
        if not record or record.get("guild_id") != interaction.guild.id:
            await interaction.response.send_message("Giveaway not found for this server.", ephemeral=True)
            return
        if record.get("ended"):
            await interaction.response.send_message("That giveaway has already ended.", ephemeral=True)
            return

        mode_val = track_type.value if track_type else "both"
        mode_label = {"both": "Messages & Invites", "messages": "Messages Only", "invites": "Invites Only"}[mode_val]

        now_ts = time.time()
        if track_duration:
            parsed = parse_duration(track_duration)
            if not parsed:
                await interaction.response.send_message("Invalid `track_duration`. Use `m`, `h`, or `d` (e.g. `30m`, `1h`).", ephemeral=True)
                return
            delta, label = parsed
            track_end = now_ts + delta.total_seconds()
            win_label = f"for **{label}** (<t:{int(track_end)}:R>)"
        else:
            track_end = float(record["ends_at"])
            win_label = f"until giveaway ends (<t:{int(track_end)}:R>)"

        await link_giveaway_tracking(mid, now_ts, track_end, mode_val)
        await interaction.response.send_message(
            f"📊 Linked **{mode_label}** tracking to giveaway **{record['prize']}** (`{mid}`) {win_label}.",
            ephemeral=True,
        )

    @commands.command(name="gwylink", aliases=["gwy_link", "linkgwy"])
    @commands.guild_only()
    async def prefix_gwylink(
        self,
        ctx: commands.Context,
        message_id: int,
        track_type: str = "both",
        track_duration: str | None = None,
    ) -> None:
        if not ctx.guild or not await check_prefix_mod_access(ctx):
            return
        record = await get_giveaway(message_id)
        if not record or record.get("guild_id") != ctx.guild.id:
            await ctx.reply("Giveaway not found for this server.", delete_after=6, mention_author=False)
            return
        if record.get("ended"):
            await ctx.reply("That giveaway has already ended.", delete_after=6, mention_author=False)
            return

        t_low = track_type.strip().lower()
        if t_low in ("msg", "msgs", "message", "messages"):
            mode_val = "messages"
        elif t_low in ("inv", "invs", "invite", "invites"):
            mode_val = "invites"
        elif t_low in ("both", "all"):
            mode_val = "both"
        elif parse_duration(track_type):
            mode_val = "both"
            track_duration = track_type
        else:
            await ctx.reply("Invalid `track_type`. Use `messages`, `invites`, or `both`.", delete_after=6, mention_author=False)
            return

        mode_label = {"both": "Messages & Invites", "messages": "Messages Only", "invites": "Invites Only"}[mode_val]
        now_ts = time.time()
        if track_duration:
            parsed = parse_duration(track_duration)
            if not parsed:
                await ctx.reply("Invalid `track_duration`. Use `m`, `h`, or `d` (e.g. `30m`, `1h`).", delete_after=6, mention_author=False)
                return
            delta, label = parsed
            track_end = now_ts + delta.total_seconds()
            win_label = f"for **{label}** (<t:{int(track_end)}:R>)"
        else:
            track_end = float(record["ends_at"])
            win_label = f"until giveaway ends (<t:{int(track_end)}:R>)"

        await link_giveaway_tracking(message_id, now_ts, track_end, mode_val)
        await ctx.reply(
            f"📊 Linked **{mode_label}** tracking to giveaway **{record['prize']}** (`{message_id}`) {win_label}.",
            mention_author=False,
        )

    @app_commands.command(name="gwy_config", description="Configure which channels to include or exclude for a specific giveaway.")
    @app_commands.describe(message_id="Optional giveaway message ID (omit to pick from ongoing giveaways)")
    @app_commands.guild_only()
    async def gwy_config(self, interaction: discord.Interaction, message_id: str | None = None) -> None:
        if not interaction.guild or not await check_mod_access(interaction):
            return
        if message_id:
            try:
                mid = int(message_id.strip())
            except ValueError:
                await interaction.response.send_message("Please provide a valid numeric giveaway message ID.", ephemeral=True)
                return
            record = await get_giveaway(mid)
            if not record or record.get("guild_id") != interaction.guild.id:
                await interaction.response.send_message("Giveaway not found for this server.", ephemeral=True)
                return
            view = GiveawayTrackingConfigView(self, interaction.guild, record, interaction.user.id)
            await interaction.response.send_message(embed=view.build_embed(), view=view, ephemeral=True)
            return

        ongoing = await get_ongoing_giveaways(interaction.guild.id)
        if not ongoing:
            await interaction.response.send_message("No ongoing giveaways found in this server.", ephemeral=True)
            return
        picker = GiveawayConfigPickerView(self, interaction.guild, ongoing, interaction.user.id)
        embed = make_embed(
            "⚙️  Giveaway Channel Config",
            "Select an ongoing giveaway below to configure its tracked channels.",
            discord.Color.teal(),
        )
        await interaction.response.send_message(embed=embed, view=picker, ephemeral=True)

    @commands.command(name="gwyconfig", aliases=["gwy_config", "gwytracking", "gwytrackconfig"])
    @commands.guild_only()
    async def prefix_gwyconfig(self, ctx: commands.Context, message_id: int | None = None) -> None:
        if not ctx.guild or not await check_prefix_mod_access(ctx):
            return
        if message_id:
            record = await get_giveaway(message_id)
            if not record or record.get("guild_id") != ctx.guild.id:
                await ctx.reply("Giveaway not found for this server.", delete_after=6, mention_author=False)
                return
            view = GiveawayTrackingConfigView(self, ctx.guild, record, ctx.author.id)
            await ctx.reply(embed=view.build_embed(), view=view, mention_author=False)
            return

        ongoing = await get_ongoing_giveaways(ctx.guild.id)
        if not ongoing:
            await ctx.reply("No ongoing giveaways found in this server.", delete_after=6, mention_author=False)
            return
        picker = GiveawayConfigPickerView(self, ctx.guild, ongoing, ctx.author.id)
        embed = make_embed(
            "⚙️  Giveaway Channel Config",
            "Select an ongoing giveaway below to configure its tracked channels.",
            discord.Color.teal(),
        )
        await ctx.reply(embed=embed, view=picker, mention_author=False)

    async def _build_giveaway_lb_embed(
        self,
        guild: discord.Guild,
        record: dict,
        entries: list[int],
        viewer_id: int,
    ) -> discord.Embed:
        stats = await get_giveaway_stats(record["message_id"])
        entry_set = set(entries)
        track_mode = str(record.get("track_mode") or "both")

        if track_mode == "messages":
            part_stats = sorted(
                (s for s in stats if s["messages_count"] > 0),
                key=lambda s: s["messages_count"],
                reverse=True,
            )
        elif track_mode == "invites":
            part_stats = sorted(
                (s for s in stats if s["invites_count"] > 0),
                key=lambda s: s["invites_count"],
                reverse=True,
            )
        else:
            part_stats = sorted(
                (s for s in stats if (s["messages_count"] > 0 or s["invites_count"] > 0)),
                key=lambda s: (s["messages_count"], s["invites_count"]),
                reverse=True,
            )

        medals = ["🥇", "🥈", "🥉"]
        if part_stats:
            lines = []
            for i, s in enumerate(part_stats[:15]):
                prefix = medals[i] if i < 3 else f"`{i + 1}.`"
                if track_mode == "messages":
                    stat_txt = f"**{s['messages_count']:,}** msgs"
                elif track_mode == "invites":
                    stat_txt = f"**{s['invites_count']:,}** invites"
                else:
                    stat_txt = f"**{s['messages_count']:,}** msgs • **{s['invites_count']:,}** invites"
                lines.append(f"{prefix}  <@{s['user_id']}> — {stat_txt}")
            desc_lb = "\n".join(lines)
        else:
            desc_lb = "*No tracked activity recorded yet for this giveaway window.*"

        t_start = float(record.get("track_start") or 0)
        t_end = float(record.get("track_end") or record.get("ends_at") or 0)
        win_str = self._format_counting_window(t_start, t_end)
        status_str = "🔒 Ended" if record.get("ended") else "🟢 Active"
        mode_label = {"both": "Messages & Invites", "messages": "Messages Only", "invites": "Invites Only"}[track_mode]

        embed = make_embed(
            f"🏆  Giveaway Leaderboard  •  {record['prize']}",
            pad_lines(
                f"🆔 **Giveaway ID:** `{record['message_id']}`   •   **Tracking:** `{mode_label}`   •   **Status:** {status_str}",
                f"⏱️ **Counting Window:** {win_str}   •   🎟️ **Participants:** **{len(entries)}**",
                "",
                desc_lb,
            ),
            discord.Color.gold(),
        )

        by_user = {s["user_id"]: s for s in stats}
        viewer_st = by_user.get(viewer_id, {"messages_count": 0, "invites_count": 0})
        rank_idx = next((i + 1 for i, s in enumerate(part_stats) if s["user_id"] == viewer_id), None)
        rank_txt = f"#{rank_idx}" if rank_idx else ("Entered (0)" if viewer_id in entry_set else "Not Entered")
        if track_mode == "messages":
            v_txt = f"{viewer_st['messages_count']:,} msgs"
        elif track_mode == "invites":
            v_txt = f"{viewer_st['invites_count']:,} invites"
        else:
            v_txt = f"{viewer_st['messages_count']:,} msgs • {viewer_st['invites_count']:,} invites"
        embed.set_footer(text=f"Your Stats ({rank_txt}): {v_txt}")
        return embed

    @app_commands.command(name="gwy_lb", description="Select an ongoing giveaway to view its message & invite leaderboard.")
    @app_commands.describe(message_id="Optional giveaway message ID (omit to pick from ongoing giveaways)")
    @app_commands.guild_only()
    async def gwy_lb(self, interaction: discord.Interaction, message_id: str | None = None) -> None:
        if not interaction.guild:
            return
        if message_id:
            try:
                mid = int(message_id.strip())
            except ValueError:
                await interaction.response.send_message("Please provide a valid numeric giveaway message ID.", ephemeral=True)
                return
            record = await get_giveaway(mid)
            if not record or record.get("guild_id") != interaction.guild.id:
                await interaction.response.send_message("Giveaway not found for this server.", ephemeral=True)
                return
            entries = await get_giveaway_entries(record["message_id"])
            embed = await self._build_giveaway_lb_embed(interaction.guild, record, entries, interaction.user.id)
            await interaction.response.send_message(embed=embed)
            return

        ongoing = await get_ongoing_giveaways(interaction.guild.id)
        if not ongoing:
            latest = await get_latest_giveaway(interaction.guild.id)
            if not latest:
                await interaction.response.send_message("No ongoing giveaways found in this server.", ephemeral=True)
                return
            entries = await get_giveaway_entries(latest["message_id"])
            embed = await self._build_giveaway_lb_embed(interaction.guild, latest, entries, interaction.user.id)
            await interaction.response.send_message(embed=embed)
            return

        view = GiveawayLBSelectView(self, interaction.guild, ongoing, interaction.user.id)
        prompt_embed = make_embed(
            "🏆  Select an Ongoing Giveaway",
            f"Found **{len(ongoing)}** ongoing giveaway(s). Choose one from the dropdown below to view its live message & invite leaderboard.",
            discord.Color.gold(),
        )
        await interaction.response.send_message(embed=prompt_embed, view=view)

    @commands.command(name="gwylb", aliases=["gwy_lb", "gwystats", "gwymsgs", "giveawaylb"])
    @commands.guild_only()
    async def prefix_gwylb(self, ctx: commands.Context, message_id: int | None = None) -> None:
        if not ctx.guild:
            return
        if message_id:
            record = await get_giveaway(message_id)
            if not record or record.get("guild_id") != ctx.guild.id:
                await ctx.reply("Giveaway not found for this server.", delete_after=6, mention_author=False)
                return
            entries = await get_giveaway_entries(record["message_id"])
            embed = await self._build_giveaway_lb_embed(ctx.guild, record, entries, ctx.author.id)
            await ctx.reply(embed=embed, mention_author=False)
            return

        ongoing = await get_ongoing_giveaways(ctx.guild.id)
        if not ongoing:
            latest = await get_latest_giveaway(ctx.guild.id)
            if not latest:
                await ctx.reply("No ongoing giveaways found in this server.", delete_after=6, mention_author=False)
                return
            entries = await get_giveaway_entries(latest["message_id"])
            embed = await self._build_giveaway_lb_embed(ctx.guild, latest, entries, ctx.author.id)
            await ctx.reply(embed=embed, mention_author=False)
            return

        view = GiveawayLBSelectView(self, ctx.guild, ongoing, ctx.author.id)
        prompt_embed = make_embed(
            "🏆  Select an Ongoing Giveaway",
            f"Found **{len(ongoing)}** ongoing giveaway(s). Choose one from the dropdown below to view its live message & invite leaderboard.",
            discord.Color.gold(),
        )
        await ctx.reply(embed=prompt_embed, view=view, mention_author=False)

    @app_commands.command(name="reroll", description="Pick a new winner for an ended giveaway by message ID.")
    @app_commands.describe(message_id="The message ID of the giveaway")
    @app_commands.guild_only()
    async def reroll(self, interaction: discord.Interaction, message_id: str) -> None:
        if not await check_mod_access(interaction):
            return
        try:
            mid = int(message_id)
        except ValueError:
            await interaction.response.send_message("Please provide a valid numeric message ID.", ephemeral=True)
            return

        record = await get_giveaway(mid)
        if not record:
            await interaction.response.send_message("Giveaway not found.", ephemeral=True)
            return
        entries = await get_giveaway_entries(mid)
        if not entries:
            await interaction.response.send_message("No entries found for that giveaway.", ephemeral=True)
            return

        winner_id = random.choice(entries)
        await interaction.response.send_message(f"🎉 New winner for **{record['prize']}**: <@{winner_id}>!")

    @app_commands.command(name="roles", description="View a paginated list of all roles in this server.")
    @app_commands.guild_only()
    async def roles_list(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            return
        view = RolesPaginator(interaction.guild, interaction.user.id)
        await interaction.response.send_message(embed=view.build_embed(), view=view)

    @commands.command(name="roles", aliases=["rolelist"])
    @commands.guild_only()
    async def prefix_roles(self, ctx: commands.Context) -> None:
        if not ctx.guild:
            return
        view = RolesPaginator(ctx.guild, ctx.author.id)
        await ctx.reply(embed=view.build_embed(), view=view, mention_author=False)

    def _build_rolemembers_view(self, guild: discord.Guild, role: discord.Role, author_id: int) -> MemberListPaginator:
        members = sorted(role.members, key=lambda m: m.display_name.lower())
        lines = [
            f"<a:arrow_nc:1457455994438287505> {m.mention} (`{m.name}`)"
            for m in members
        ]
        color = role.color if role.color.value != 0 else discord.Color.teal()
        thumb = guild.icon.url if guild.icon else None
        return MemberListPaginator(
            f"👥 Members with @{role.name} ({len(members)})",
            lines,
            color,
            thumb,
            author_id,
            "/rolemembers",
        )

    @app_commands.command(name="rolemembers", description="List all members who have a specific role.")
    @app_commands.describe(role="The role whose members you want to list")
    @app_commands.guild_only()
    async def rolemembers(self, interaction: discord.Interaction, role: discord.Role) -> None:
        if not interaction.guild:
            return
        view = self._build_rolemembers_view(interaction.guild, role, interaction.user.id)
        await interaction.response.send_message(embed=view.build_embed(), view=view)

    @commands.command(name="rolemembers", aliases=["rm", "inrole"])
    @commands.guild_only()
    async def prefix_rolemembers(self, ctx: commands.Context, *, role: discord.Role) -> None:
        if not ctx.guild:
            return
        view = self._build_rolemembers_view(ctx.guild, role, ctx.author.id)
        await ctx.reply(embed=view.build_embed(), view=view, mention_author=False)

    def _build_bots_view(self, guild: discord.Guild, author_id: int) -> MemberListPaginator:
        bots = sorted((m for m in guild.members if m.bot), key=lambda m: m.display_name.lower())
        lines = [
            f"<a:arrow_nc:1457455994438287505> {b.mention} (`{b.id}`)"
            for b in bots
        ]
        thumb = guild.icon.url if guild.icon else None
        return MemberListPaginator(
            f"🤖 Bots in {guild.name} ({len(bots)})",
            lines,
            discord.Color.blurple(),
            thumb,
            author_id,
            "/bots",
        )

    @app_commands.command(name="bots", description="List all bots present in this server.")
    @app_commands.guild_only()
    async def bots_list(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            return
        view = self._build_bots_view(interaction.guild, interaction.user.id)
        await interaction.response.send_message(embed=view.build_embed(), view=view)

    @commands.command(name="bots", aliases=["botlist"])
    @commands.guild_only()
    async def prefix_bots(self, ctx: commands.Context) -> None:
        if not ctx.guild:
            return
        view = self._build_bots_view(ctx.guild, ctx.author.id)
        await ctx.reply(embed=view.build_embed(), view=view, mention_author=False)

    @app_commands.command(name="afk", description="Set your AFK status and message when tagged or replied to.")
    @app_commands.describe(reason="Optional AFK message shown when someone pings you")
    @app_commands.guild_only()
    async def afk(self, interaction: discord.Interaction, reason: str = "AFK") -> None:
        if not interaction.guild:
            return
        clean_reason = reason.strip()[:200] or "AFK"
        await set_afk(interaction.guild.id, interaction.user.id, clean_reason, time.time())
        embed = make_embed(
            "💤 You are now AFK",
            f"**Message:** {clean_reason}\nAnyone who tags or replies to you will see this.",
            discord.Color.blurple(),
        )
        embed.set_thumbnail(url=interaction.user.display_avatar.url)
        await interaction.response.send_message(embed=embed)

    @commands.command(name="afk")
    @commands.guild_only()
    async def prefix_afk(self, ctx: commands.Context, *, reason: str = "AFK") -> None:
        if not ctx.guild:
            return
        clean_reason = reason.strip()[:200] or "AFK"
        await set_afk(ctx.guild.id, ctx.author.id, clean_reason, time.time())
        embed = make_embed(
            "💤 You are now AFK",
            f"**Message:** {clean_reason}\nAnyone who tags or replies to you will see this.",
            discord.Color.blurple(),
        )
        embed.set_thumbnail(url=ctx.author.display_avatar.url)
        await ctx.reply(embed=embed, mention_author=False)

    @app_commands.command(name="setup_welcome", description="Set the channel for unique member welcome messages (leave empty to disable).")
    @app_commands.describe(channel="Channel where new members will be welcomed (omit to turn off)")
    @app_commands.guild_only()
    async def setup_welcome(self, interaction: discord.Interaction, channel: discord.TextChannel | None = None) -> None:
        if not await check_mod_access(interaction) or not interaction.guild:
            return
        await update_guild_setting(interaction.guild.id, "welcome_channel_id", channel.id if channel else None)
        desc = (
            f"New members will now receive unique welcome greetings in {channel.mention}!"
            if channel
            else "Welcome messages have been disabled."
        )
        embed = make_embed("👋 Welcome Channel Updated", desc, discord.Color.green() if channel else discord.Color.orange())
        embed.set_footer(text=f"Updated by {interaction.user.name}", icon_url=interaction.user.display_avatar.url)
        embed.timestamp = discord.utils.utcnow()
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @commands.command(name="setup_welcome", aliases=["welcome"])
    @commands.guild_only()
    async def prefix_setup_welcome(self, ctx: commands.Context, channel: discord.TextChannel | None = None) -> None:
        if not await check_prefix_mod_access(ctx) or not ctx.guild:
            return
        await update_guild_setting(ctx.guild.id, "welcome_channel_id", channel.id if channel else None)
        desc = (
            f"New members will now receive unique welcome greetings in {channel.mention}!"
            if channel
            else "Welcome messages have been disabled."
        )
        embed = make_embed("👋 Welcome Channel Updated", desc, discord.Color.green() if channel else discord.Color.orange())
        embed.set_footer(text=f"Updated by {ctx.author.name}", icon_url=ctx.author.display_avatar.url)
        embed.timestamp = discord.utils.utcnow()
        await ctx.reply(embed=embed, mention_author=False)

    async def _build_invitedby_embed(self, guild: discord.Guild, target: discord.Member) -> discord.Embed:
        rec = await get_member_invite(guild.id, target.id)
        if not rec:
            source_text = "*No join record found (joined before invite tracking was enabled).*"
            code_text = "`N/A`"
            joined_text = discord.utils.format_dt(target.joined_at, style="R") if target.joined_at else "`Unknown`"
        elif rec["join_source"] == "vanity":
            vanity_code = rec.get("invite_code") or guild.vanity_url_code or "vanity"
            source_text = f"✨ **Joined by Vanity URL** (`discord.gg/{vanity_code}`)"
            code_text = f"`{vanity_code}` (Vanity)"
            joined_text = f"<t:{int(rec['joined_at'])}:R>  •  <t:{int(rec['joined_at'])}:f>"
        elif rec["join_source"] == "invite" and rec.get("inviter_id"):
            inviter_id = rec["inviter_id"]
            source_text = f"<@{inviter_id}> (`{inviter_id}`)"
            code_text = f"`{rec.get('invite_code') or 'Unknown'}`"
            joined_text = f"<t:{int(rec['joined_at'])}:R>  •  <t:{int(rec['joined_at'])}:f>"
        else:
            source_text = "*Unknown / Direct / Discovery*"
            code_text = "`N/A`"
            joined_text = f"<t:{int(rec['joined_at'])}:R>  •  <t:{int(rec['joined_at'])}:f>"

        embed = make_embed(
            f"📩  Invite Info  •  {target.display_name}",
            pad_lines(
                f"👤 **Member:** {target.mention} (`{target.id}`)",
                f"🔗 **Invited By:** {source_text}",
                f"🏷️ **Invite Code:** {code_text}",
                f"📅 **Joined:** {joined_text}",
            ),
            discord.Color.teal(),
        )
        embed.set_thumbnail(url=target.display_avatar.url)
        embed.set_footer(text=f"Server: {guild.name}")
        embed.timestamp = discord.utils.utcnow()
        return embed

    async def _build_invites_embed(self, guild: discord.Guild, target: discord.Member) -> discord.Embed:
        rows = await get_inviter_members(guild.id, target.id)
        if rows:
            lines = [
                f"`{idx}.` <@{r['member_id']}> — <t:{int(r['joined_at'])}:R> (`{r['invite_code'] or 'invite'}`)"
                for idx, r in enumerate(rows[:20], start=1)
            ]
            if len(rows) > 20:
                lines.append(f"\n*...and **{len(rows) - 20}** more members*")
            list_text = "\n".join(lines)
        else:
            list_text = "*No tracked invites recorded for this member yet.*"

        embed = make_embed(
            f"🎟️  Invites  •  {target.display_name}",
            pad_lines(
                f"👤 **Inviter:** {target.mention}",
                f"📊 **Total Tracked Invites:** **{len(rows)}**",
                f"**Invited Members:**\n{list_text}",
            ),
            discord.Color.blurple(),
        )
        embed.set_thumbnail(url=target.display_avatar.url)
        embed.set_footer(text=f"Server: {guild.name}")
        embed.timestamp = discord.utils.utcnow()
        return embed

    async def _build_invite_lb_embed(self, guild: discord.Guild) -> discord.Embed:
        rows = await get_invite_leaderboard(guild.id, limit=15)
        medals = ("🥇", "🥈", "🥉")
        if rows:
            lines = [
                f"{medals[i] if i < 3 else f'`{i + 1}.`'}  <@{uid}> — **{cnt}** {'invite' if cnt == 1 else 'invites'}"
                for i, (uid, cnt) in enumerate(rows)
            ]
            desc = "\n\n".join(lines)
        else:
            desc = "*No tracked invites recorded yet.*"
        embed = make_embed(f"🏆  Invite Leaderboard  •  {guild.name}", desc, discord.Color.gold())
        if guild.icon:
            embed.set_thumbnail(url=guild.icon.url)
        embed.timestamp = discord.utils.utcnow()
        return embed

    @app_commands.command(name="invitedby", description="Check who invited a member (or if they joined by vanity URL).")
    @app_commands.describe(member="Member to check (defaults to yourself)")
    @app_commands.guild_only()
    async def invitedby(self, interaction: discord.Interaction, member: discord.Member | None = None) -> None:
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return
        target = member or interaction.user
        await interaction.response.send_message(embed=await self._build_invitedby_embed(interaction.guild, target))

    @commands.command(name="invitedby", aliases=["inviter", "whoinvited"])
    @commands.guild_only()
    async def prefix_invitedby(self, ctx: commands.Context, member: discord.Member | None = None) -> None:
        if not ctx.guild or not isinstance(ctx.author, discord.Member):
            return
        target = member or ctx.author
        await ctx.reply(embed=await self._build_invitedby_embed(ctx.guild, target), mention_author=False)

    @app_commands.command(name="invites", description="See all members invited by a user.")
    @app_commands.describe(member="Member whose invites to view (defaults to yourself)")
    @app_commands.guild_only()
    async def invites(self, interaction: discord.Interaction, member: discord.Member | None = None) -> None:
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return
        target = member or interaction.user
        await interaction.response.send_message(embed=await self._build_invites_embed(interaction.guild, target))

    @commands.command(name="invites")
    @commands.guild_only()
    async def prefix_invites(self, ctx: commands.Context, member: discord.Member | None = None) -> None:
        if not ctx.guild or not isinstance(ctx.author, discord.Member):
            return
        target = member or ctx.author
        await ctx.reply(embed=await self._build_invites_embed(ctx.guild, target), mention_author=False)

    @app_commands.command(name="invite_leaderboard", description="View the server's top inviters leaderboard.")
    @app_commands.guild_only()
    async def invite_leaderboard(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            return
        await interaction.response.send_message(embed=await self._build_invite_lb_embed(interaction.guild))

    @commands.command(name="invite_leaderboard", aliases=["inviteboard", "ilb", "topinvites"])
    @commands.guild_only()
    async def prefix_invite_leaderboard(self, ctx: commands.Context) -> None:
        if not ctx.guild:
            return
        await ctx.reply(embed=await self._build_invite_lb_embed(ctx.guild), mention_author=False)

    # ── Message Tracking & Resets ─────────────────────────────────────────

    async def _get_msg_tracking_cfg(self, guild_id: int) -> dict:
        if guild_id not in self._msg_cfg_cache:
            cfgs = await get_all_module_configs(guild_id)
            rec = cfgs.get("message_tracking")
            if rec:
                cfg = rec.get("config", {})
                self._msg_cfg_cache[guild_id] = {
                    "enabled": bool(rec.get("enabled", True)),
                    "mode": cfg.get("mode", "exclude"),
                    "channel_ids": [int(x) for x in cfg.get("channel_ids", [])],
                }
            else:
                self._msg_cfg_cache[guild_id] = {"enabled": True, "mode": "exclude", "channel_ids": []}
        return self._msg_cfg_cache[guild_id]

    async def _save_msg_tracking_cfg(self, guild_id: int, cfg: dict) -> None:
        self._msg_cfg_cache[guild_id] = cfg
        await save_module_config(
            guild_id,
            "message_tracking",
            bool(cfg.get("enabled", True)),
            {"mode": cfg.get("mode", "exclude"), "channel_ids": cfg.get("channel_ids", [])},
        )

    def _build_msg_tracking_embed(self, cfg: dict) -> discord.Embed:
        enabled = cfg.get("enabled", True)
        mode = cfg.get("mode", "exclude")
        cids = cfg.get("channel_ids", [])
        mode_text = "🚫 Exclude Selected Channels" if mode == "exclude" else "✅ Count Only Selected Channels"
        ch_text = ", ".join(f"<#{cid}>" for cid in cids) if cids else "`None`"
        embed = make_embed(
            "📊  Tracking Config Panel",
            "Choose which channels are included or excluded for **server message tracking** (`/messages`) and **giveaway tracking** (`/gwy_lb`).",
            discord.Color.green() if enabled else discord.Color.dark_grey(),
        )
        embed.add_field(name="Status", value="🟢 Enabled" if enabled else "🔴 Disabled", inline=True)
        embed.add_field(name="Tracking Mode", value=mode_text, inline=True)
        embed.add_field(name=f"Selected Channels ({len(cids)})", value=ch_text[:1000], inline=False)
        embed.set_footer(text="Exclude mode tracks all channels except listed ones. Include mode tracks ONLY listed channels.")
        return embed

    async def _build_messages_embed(self, guild: discord.Guild, target: discord.Member) -> discord.Embed:
        count, rank = await get_member_message_count(guild.id, target.id)
        rank_text = f"`#{rank}`" if rank else "`Unranked`"
        embed = make_embed(
            f"💬  Messages  •  {target.display_name}",
            pad_lines(
                f"👤 **Member:** {target.mention}",
                f"📨 **Total Messages:** **{count:,}**",
                f"🏆 **Server Rank:** {rank_text}",
            ),
            discord.Color.blurple(),
        )
        embed.set_thumbnail(url=target.display_avatar.url)
        return embed

    async def _build_message_lb_embed(self, guild: discord.Guild) -> discord.Embed:
        rows = await get_message_leaderboard(guild.id, limit=15)
        if rows:
            medals = ["🥇", "🥈", "🥉"]
            lines = [
                f"{medals[i] if i < 3 else f'`{i + 1}.`'}  <@{uid}> — **{cnt:,}** {'message' if cnt == 1 else 'messages'}"
                for i, (uid, cnt) in enumerate(rows)
            ]
            desc = "\n".join(lines)
        else:
            desc = "*No tracked messages recorded yet.*"
        embed = make_embed(f"🏆  Message Leaderboard  •  {guild.name}", desc, discord.Color.blurple())
        if guild.icon:
            embed.set_thumbnail(url=guild.icon.url)
        return embed

    @app_commands.command(name="messages", description="Check how many messages a member has sent.")
    @app_commands.describe(member="Member to check (defaults to yourself)")
    @app_commands.guild_only()
    async def messages(self, interaction: discord.Interaction, member: discord.Member | None = None) -> None:
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return
        target = member or interaction.user
        await interaction.response.send_message(embed=await self._build_messages_embed(interaction.guild, target))

    @commands.command(name="messages", aliases=["msgs", "msgcount", "mcount"])
    @commands.guild_only()
    async def prefix_messages(self, ctx: commands.Context, member: discord.Member | None = None) -> None:
        if not ctx.guild or not isinstance(ctx.author, discord.Member):
            return
        target = member or ctx.author
        await ctx.reply(embed=await self._build_messages_embed(ctx.guild, target), mention_author=False)

    @app_commands.command(name="message_leaderboard", description="View the server's most active members by message count.")
    @app_commands.guild_only()
    async def message_leaderboard(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            return
        await interaction.response.send_message(embed=await self._build_message_lb_embed(interaction.guild))

    @commands.command(name="message_leaderboard", aliases=["msgboard", "mlb", "topmsgs", "msgtop"])
    @commands.guild_only()
    async def prefix_message_leaderboard(self, ctx: commands.Context) -> None:
        if not ctx.guild:
            return
        await ctx.reply(embed=await self._build_message_lb_embed(ctx.guild), mention_author=False)

    @app_commands.command(name="msgtracking", description="Open the tracking config panel to choose channels to include or exclude.")
    @app_commands.guild_only()
    async def msgtracking(self, interaction: discord.Interaction) -> None:
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return
        if not (interaction.user.guild_permissions.administrator or interaction.user.guild_permissions.manage_guild):
            await interaction.response.send_message("Manage Server or Administrator permission is required.", ephemeral=True)
            return
        cfg = await self._get_msg_tracking_cfg(interaction.guild.id)
        view = MessageTrackingView(self, interaction.guild, interaction.user.id, cfg)
        await interaction.response.send_message(embed=self._build_msg_tracking_embed(cfg), view=view, ephemeral=True)

    @commands.command(
        name="msgtracking",
        aliases=["trackmessages", "msgconfig", "msgsettings", "trackingconfig", "trackconfig", "tracking"],
    )
    @commands.guild_only()
    async def prefix_msgtracking(self, ctx: commands.Context) -> None:
        if not ctx.guild or not isinstance(ctx.author, discord.Member):
            return
        if not (ctx.author.guild_permissions.administrator or ctx.author.guild_permissions.manage_guild):
            await ctx.reply("Manage Server or Administrator permission is required.", delete_after=6, mention_author=False)
            return
        cfg = await self._get_msg_tracking_cfg(ctx.guild.id)
        view = MessageTrackingView(self, ctx.guild, ctx.author.id, cfg)
        await ctx.reply(embed=self._build_msg_tracking_embed(cfg), view=view, mention_author=False)

    # ── AutoReactor ───────────────────────────────────────────────────────

    async def _get_autoreactors(self, guild_id: int) -> dict[int, list[str]]:
        if guild_id not in self._autoreact_cache:
            self._autoreact_cache[guild_id] = await get_autoreactors(guild_id)
        return self._autoreact_cache[guild_id]

    async def reload_autoreact_cache(self, guild_id: int) -> None:
        self._autoreact_cache[guild_id] = await get_autoreactors(guild_id)

    async def _get_autoreactor_mentions(self, guild_id: int) -> dict[int, list[str]]:
        if guild_id not in self._autoreact_mention_cache:
            self._autoreact_mention_cache[guild_id] = await get_autoreactor_mentions(guild_id)
        return self._autoreact_mention_cache[guild_id]

    async def reload_autoreact_mention_cache(self, guild_id: int) -> None:
        self._autoreact_mention_cache[guild_id] = await get_autoreactor_mentions(guild_id)

    @app_commands.command(name="autoreactor", description="Setup or manage automatic emoji reactions for channels.")
    @app_commands.describe(
        channel="Optional channel to configure directly",
        emojis="Space/comma-separated emojis to auto-react with (leave empty to open panel or remove)",
        action="Set emojis, remove channel, or open the interactive panel",
    )
    @app_commands.choices(
        action=[
            app_commands.Choice(name="Panel (Interactive)", value="panel"),
            app_commands.Choice(name="Set Emojis", value="set"),
            app_commands.Choice(name="Remove Channel", value="remove"),
        ]
    )
    @app_commands.guild_only()
    async def autoreactor(
        self,
        interaction: discord.Interaction,
        channel: discord.TextChannel | None = None,
        emojis: str | None = None,
        action: app_commands.Choice[str] | None = None,
    ) -> None:
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return
        if not (interaction.user.guild_permissions.administrator or interaction.user.guild_permissions.manage_guild):
            await interaction.response.send_message("Manage Server or Administrator permission is required.", ephemeral=True)
            return

        act = action.value if action else ("set" if (channel and emojis) else "panel")
        if act == "remove":
            if not channel:
                await interaction.response.send_message("Select a `channel` to remove auto-reactions from.", ephemeral=True)
                return
            await set_autoreactor(interaction.guild.id, channel.id, [])
            await self.reload_autoreact_cache(interaction.guild.id)
            await interaction.response.send_message(f"🗑️ Removed auto-reactions from {channel.mention}.", ephemeral=True)
            return

        if act == "set" and channel and emojis:
            parsed = [e.strip() for e in emojis.replace(",", " ").split() if e.strip()][:10]
            if not parsed:
                await interaction.response.send_message("Provide at least one valid emoji.", ephemeral=True)
                return
            await set_autoreactor(interaction.guild.id, channel.id, parsed)
            await self.reload_autoreact_cache(interaction.guild.id)
            await interaction.response.send_message(
                f"⚡ AutoReactor set for {channel.mention}: {' '.join(parsed)}",
                ephemeral=True,
            )
            return

        view = AutoReactorView(self, interaction.guild, interaction.user.id, channel.id if channel else None)
        await view.load()
        await interaction.response.send_message(embed=view.build_embed(), view=view, ephemeral=True)

    @commands.command(name="autoreactor", aliases=["autoreact", "ar"])
    @commands.guild_only()
    async def prefix_autoreactor(
        self,
        ctx: commands.Context,
        channel: discord.TextChannel | None = None,
        *,
        emojis: str | None = None,
    ) -> None:
        if not ctx.guild or not isinstance(ctx.author, discord.Member):
            return
        if not (ctx.author.guild_permissions.administrator or ctx.author.guild_permissions.manage_guild):
            await ctx.reply("Manage Server or Administrator permission is required.", delete_after=6, mention_author=False)
            return
        if channel and emojis:
            if emojis.strip().lower() in ("remove", "clear", "off", "delete"):
                await set_autoreactor(ctx.guild.id, channel.id, [])
                await self.reload_autoreact_cache(ctx.guild.id)
                await ctx.reply(f"🗑️ Removed auto-reactions from {channel.mention}.", mention_author=False)
                return
            parsed = [e.strip() for e in emojis.replace(",", " ").split() if e.strip()][:10]
            if parsed:
                await set_autoreactor(ctx.guild.id, channel.id, parsed)
                await self.reload_autoreact_cache(ctx.guild.id)
                await ctx.reply(f"⚡ AutoReactor set for {channel.mention}: {' '.join(parsed)}", mention_author=False)
                return

        view = AutoReactorView(self, ctx.guild, ctx.author.id, channel.id if channel else None)
        await view.load()
        await ctx.reply(embed=view.build_embed(), view=view, mention_author=False)

    @app_commands.command(name="reset_messages", description="Reset message count to 0 for a member or everyone.")
    @app_commands.describe(member="Member to reset (leave empty to reset everyone)")
    @app_commands.guild_only()
    async def reset_messages(self, interaction: discord.Interaction, member: discord.Member | None = None) -> None:
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return
        if not (interaction.user.guild_permissions.administrator or interaction.user.guild_permissions.manage_guild):
            await interaction.response.send_message("Manage Server or Administrator permission is required.", ephemeral=True)
            return
        await reset_member_messages(interaction.guild.id, member.id if member else None)
        msg = (
            f"🔄 Reset message count to **0** for {member.mention}."
            if member
            else "🔄 Reset message counts to **0** for **everyone** in this server."
        )
        await interaction.response.send_message(msg)

    @commands.command(name="resetmessages", aliases=["reset_messages", "resetmsgs", "clearmsgs"])
    @commands.guild_only()
    async def prefix_resetmessages(self, ctx: commands.Context, member: discord.Member | None = None) -> None:
        if not ctx.guild or not isinstance(ctx.author, discord.Member):
            return
        if not (ctx.author.guild_permissions.administrator or ctx.author.guild_permissions.manage_guild):
            await ctx.reply("Manage Server or Administrator permission is required.", delete_after=6, mention_author=False)
            return
        await reset_member_messages(ctx.guild.id, member.id if member else None)
        msg = (
            f"🔄 Reset message count to **0** for {member.mention}."
            if member
            else "🔄 Reset message counts to **0** for **everyone** in this server."
        )
        await ctx.reply(msg, mention_author=False)

    @app_commands.command(name="reset_invites", description="Reset invite tracking to 0 for a member or everyone.")
    @app_commands.describe(member="Member whose invites to reset (leave empty to reset everyone)")
    @app_commands.guild_only()
    async def reset_invites(self, interaction: discord.Interaction, member: discord.Member | None = None) -> None:
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return
        if not (interaction.user.guild_permissions.administrator or interaction.user.guild_permissions.manage_guild):
            await interaction.response.send_message("Manage Server or Administrator permission is required.", ephemeral=True)
            return
        await reset_member_invites(interaction.guild.id, member.id if member else None)
        msg = (
            f"🔄 Reset invite count to **0** for {member.mention}."
            if member
            else "🔄 Reset invite tracking to **0** for **everyone** in this server."
        )
        await interaction.response.send_message(msg)

    @commands.command(name="resetinvites", aliases=["reset_invites", "clearinvites"])
    @commands.guild_only()
    async def prefix_resetinvites(self, ctx: commands.Context, member: discord.Member | None = None) -> None:
        if not ctx.guild or not isinstance(ctx.author, discord.Member):
            return
        if not (ctx.author.guild_permissions.administrator or ctx.author.guild_permissions.manage_guild):
            await ctx.reply("Manage Server or Administrator permission is required.", delete_after=6, mention_author=False)
            return
        await reset_member_invites(ctx.guild.id, member.id if member else None)
        msg = (
            f"🔄 Reset invite count to **0** for {member.mention}."
            if member
            else "🔄 Reset invite tracking to **0** for **everyone** in this server."
        )
        await ctx.reply(msg, mention_author=False)

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        if member.bot:
            return
        await self._track_member_invite(member)
        settings = await get_guild_settings(member.guild.id)
        channel_id = settings.get("welcome_channel_id")
        if not channel_id:
            return
        channel = member.guild.get_channel(channel_id)
        if not isinstance(channel, discord.TextChannel):
            return

        ai_line = await generate_custom_ai(
            "You are Evermore, a warm, witty Discord server bot. Write ONE unique, creative, friendly 1-sentence welcome greeting "
            f"for a new member joining '{member.guild.name}'. Include their exact mention <@{member.id}> naturally. "
            "Vary your style every time (playful, cosmic, cozy, or hyped) so no two welcomes sound the same.",
            f"Welcome {member.display_name} (<@{member.id}>), member #{member.guild.member_count or '?'}!",
        )
        if ai_line and f"<@{member.id}>" not in ai_line:
            ai_line = f"{member.mention} — {ai_line}"

        if not ai_line:
            choices = [i for i in range(len(WELCOME_FALLBACKS)) if i not in self._recent_welcomes]
            idx = random.choice(choices or list(range(len(WELCOME_FALLBACKS))))
            self._recent_welcomes.append(idx)
            ai_line = WELCOME_FALLBACKS[idx].format(mention=member.mention, server=member.guild.name)

        try:
            await channel.send(ai_line)
        except discord.HTTPException:
            pass

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or not message.guild or not isinstance(message.author, discord.Member):
            return

        # AutoReactor: react to messages in configured channels (All Channels = 0) and explicit @user tags (not reply-pings)
        ar_routes = await self._get_autoreactors(message.guild.id)
        react_emojis: list[str] = [*ar_routes.get(0, []), *ar_routes.get(message.channel.id, [])]
        mentioned_ids = {u.id for u in message.mentions} | set(message.raw_mentions)
        explicit_mentions = {int(uid) for uid in re.findall(r"<@!?(\d+)>", message.content or "")}
        tagged_ids = mentioned_ids & explicit_mentions
        if tagged_ids:
            mention_routes = await self._get_autoreactor_mentions(message.guild.id)
            for uid in tagged_ids:
                if uid in mention_routes:
                    react_emojis.extend(mention_routes[uid])
        for em in dict.fromkeys(react_emojis):
            try:
                await message.add_reaction(em)
            except (discord.Forbidden, discord.HTTPException) as exc:
                print(f"[AutoReactor] Failed to react with {em!r} in #{message.channel.id}: {exc}")

        # 0. Track message count respecting server-wide and per-giveaway channel settings
        msg_cfg = await self._get_msg_tracking_cfg(message.guild.id)
        ch_id = message.channel.id
        parent_id = getattr(message.channel, "parent_id", None)

        global_counted = False
        if msg_cfg.get("enabled", True):
            listed = set(msg_cfg.get("channel_ids", []))
            in_list = (ch_id in listed) or (parent_id is not None and parent_id in listed)
            mode = msg_cfg.get("mode", "exclude")
            if (mode == "exclude" and not in_list) or (mode == "include" and in_list):
                global_counted = True
                await increment_member_message(message.guild.id, message.author.id)

        now_ts = time.time()
        for gwy in await get_active_tracking_giveaways(message.guild.id, now_ts, kind="messages"):
            g_mode = gwy["track_channel_mode"]
            g_listed = set(gwy["track_channel_ids"])
            if g_mode == "inherit" or (g_mode == "include" and not g_listed):
                should_count = global_counted
            else:
                in_g = (ch_id in g_listed) or (parent_id is not None and parent_id in g_listed)
                should_count = (g_mode == "include" and in_g) or (g_mode == "exclude" and not in_g)
            if should_count:
                await increment_giveaway_stat(gwy["message_id"], message.guild.id, message.author.id, messages=1)

        # 1. Check if the message author just returned from AFK
        existing_afk = await get_afk(message.guild.id, message.author.id)
        if existing_afk and (time.time() - existing_afk["since_ts"]) >= 2.0:
            popped = await pop_afk(message.guild.id, message.author.id)
            if popped:
                record, mentions = popped
                since_str = f"<t:{int(record['since_ts'])}:R>"
                if mentions:
                    lines = [
                        f"<a:arrow_nc:1457455994438287505> <@{m['author_id']}> — *\"{m['preview']}\"* • [Jump to Message]({m['jump_url']})"
                        for m in mentions[-10:]
                    ]
                    extra = f"\n*...and {len(mentions) - 10} earlier mentions*" if len(mentions) > 10 else ""
                    desc = (
                        f"Welcome back {message.author.mention}! You went AFK {since_str}.\n\n"
                        f"**Missed Mentions ({len(mentions)}):**\n" + "\n".join(lines) + extra
                    )
                else:
                    desc = f"Welcome back {message.author.mention}! You went AFK {since_str} (no missed mentions)."

                wb_embed = make_embed("👋 Welcome Back!", desc[:4000], discord.Color.green())
                wb_embed.set_thumbnail(url=message.author.display_avatar.url)
                try:
                    await message.reply(embed=wb_embed, mention_author=False, delete_after=30 if not mentions else None)
                except discord.HTTPException:
                    pass

        # 2. Check if any mentioned or replied-to user is AFK
        targets_to_check: dict[int, discord.abc.User] = {
            u.id: u for u in message.mentions if not u.bot and u.id != message.author.id
        }
        if message.reference and message.reference.message_id:
            ref_msg = message.reference.resolved
            if not isinstance(ref_msg, discord.Message):
                try:
                    ref_msg = await message.channel.fetch_message(message.reference.message_id)
                except discord.HTTPException:
                    ref_msg = None
            if isinstance(ref_msg, discord.Message) and not ref_msg.author.bot and ref_msg.author.id != message.author.id:
                targets_to_check[ref_msg.author.id] = ref_msg.author

        if targets_to_check:
            snippet = " ".join(message.content.split())[:60] or "[Attachment/Embed]"
            afk_notices: list[str] = []
            for uid, target_user in targets_to_check.items():
                afk_rec = await get_afk(message.guild.id, uid)
                if afk_rec:
                    await add_afk_mention(
                        message.guild.id,
                        uid,
                        message.author.id,
                        message.jump_url,
                        snippet,
                        time.time(),
                    )
                    afk_notices.append(
                        f"💤 They are currently AFK: **{afk_rec['reason']}** *(since <t:{int(afk_rec['since_ts'])}:R>)*"
                    )
            if afk_notices:
                try:
                    await message.reply("\n".join(afk_notices), mention_author=False, delete_after=12)
                except discord.HTTPException:
                    pass

        if not message.reference or not message.reference.message_id:
            return

        low = message.content.lower().strip()
        # Strip leading bot mention or prefix if any
        if self.bot.user:
            low = low.replace(f"<@{self.bot.user.id}>", "").replace(f"<@!{self.bot.user.id}>", "").strip()
        low = low.lstrip("!.?~$-").strip()

        wants_emoji = low in ("add emoji", "add emojis", "steal emoji", "steal emojis")
        wants_sticker = low in ("add sticker", "add stickers", "steal sticker", "steal stickers")
        if not (wants_emoji or wants_sticker):
            return

        if not _can_add_assets(message.author):
            await message.reply(
                embed=make_embed(
                    "🔒 Access Denied",
                    "You are ineligible to add emojis or stickers to this server.",
                    discord.Color.red(),
                ),
                delete_after=8,
            )
            return

        try:
            ref_msg = message.reference.resolved
            if not isinstance(ref_msg, discord.Message):
                ref_msg = await message.channel.fetch_message(message.reference.message_id)
        except discord.HTTPException:
            return

        if wants_sticker:
            if not ref_msg.stickers:
                await message.reply("That message doesn't contain any sticker.", delete_after=6)
                return
            sticker = ref_msg.stickers[0]
            embed = make_embed(
                "✨ Add Sticker to Server?",
                f"Found sticker **`{sticker.name}`** (`{sticker.format.name}`).\nClick **Add Sticker to Server** below to add it!",
                discord.Color.blurple(),
            )
            embed.set_thumbnail(url=sticker.url)
            await message.reply(embed=embed, view=AddStickerView(sticker, message.author.id))
            return

        # wants_emoji: find external custom emojis not already in this server
        server_emoji_ids = {e.id for e in message.guild.emojis}
        seen_ids: set[int] = set()
        external: list[tuple[bool, str, int]] = []
        for anim_str, name, id_str in CUSTOM_EMOJI_RE.findall(ref_msg.content):
            eid = int(id_str)
            if eid not in server_emoji_ids and eid not in seen_ids:
                seen_ids.add(eid)
                external.append((bool(anim_str), name, eid))

        if not external:
            await message.reply(
                "No external custom emojis found in that message (or they are already in this server).",
                delete_after=6,
            )
            return

        view = AddEmojiView(external, message.author.id)
        await message.reply(embed=view.build_prompt_embed(message.guild.name), view=view)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Community(bot))
