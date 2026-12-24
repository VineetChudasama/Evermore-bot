"""Server moderation commands with permission checks and mod-log auditing."""

import asyncio
from collections import Counter
from datetime import timedelta
import io
import re
import discord
from discord import app_commands
from discord.ext import commands
from utils.db import (
    add_warning,
    get_harmful_roles,
    get_harmful_whitelist,
    get_warnings,
    has_lockall_snapshot,
    pop_lockall_snapshot,
    save_lockall_snapshot,
)
from utils.helpers import (
    LOCKABLE_CHANNEL_TYPES,
    PURGEABLE_CHANNEL_TYPES,
    can_moderate,
    check_mod_access,
    check_prefix_mod_access,
    make_embed,
    pad_lines,
    parse_duration,
    send_mod_log,
    send_owner_dm,
)

MAX_TIMEOUT = timedelta(days=28)


class UnbanSearchModal(discord.ui.Modal, title="Search Banned Members"):
    """Modal to filter the banned members dropdown by username or user ID."""

    query = discord.ui.TextInput(
        label="Username, Display Name, or User ID",
        placeholder="Type part of a username or ID...",
        required=True,
        max_length=64,
    )

    def __init__(self, view: "UnbanSelectView") -> None:
        super().__init__()
        self.unban_view = view

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not await check_mod_access(interaction):
            return
        q = self.query.value.strip().lower()
        self.unban_view.apply_filter(q)
        await interaction.response.edit_message(embed=self.unban_view.build_embed(), view=self.unban_view)


class UnbanSelectView(discord.ui.View):
    """Paginated & searchable dropdown of banned members for quick one-click unbanning."""

    def __init__(self, cog: "Moderation", guild: discord.Guild, bans: list[discord.BanEntry], reason: str) -> None:
        super().__init__(timeout=180)
        self.cog = cog
        self.guild = guild
        self.all_bans = bans
        self.bans = list(bans)
        self.filter_query = ""
        self.reason = reason
        self.page = 0
        self.per_page = 25
        self._rebuild()

    def apply_filter(self, query: str) -> None:
        self.filter_query = query
        if not query:
            self.bans = list(self.all_bans)
        else:
            self.bans = [
                b for b in self.all_bans
                if query in b.user.name.lower()
                or query in b.user.display_name.lower()
                or query in str(b.user.id)
                or (b.reason and query in b.reason.lower())
            ]
        self.page = 0
        self._rebuild()

    @property
    def total_pages(self) -> int:
        return max(1, (len(self.bans) + self.per_page - 1) // self.per_page)

    def build_embed(self) -> discord.Embed:
        filter_note = f"\n**Filter:** `{self.filter_query}` ({len(self.bans)} match{'es' if len(self.bans) != 1 else ''})" if self.filter_query else ""
        embed = make_embed(
            f"🔓  Unban Member  ({len(self.bans)} shown / {len(self.all_bans)} banned)",
            pad_lines(
                "Select a banned user from the dropdown below, or click **🔍 Search** to filter by name/ID.",
                f"**Reason:** {self.reason}{filter_note}",
            ),
            discord.Color.green(),
        )
        embed.set_footer(text=f"Page {self.page + 1} / {self.total_pages}  •  {len(self.bans)} shown")
        return embed

    def _rebuild(self) -> None:
        self.clear_items()
        start = self.page * self.per_page
        chunk = self.bans[start : start + self.per_page]
        if chunk:
            options = [
                discord.SelectOption(
                    label=f"{entry.user.name} ({entry.user.id})"[:100],
                    description=(f"Reason: {entry.reason}" if entry.reason else "No ban reason recorded")[:100],
                    value=str(entry.user.id),
                )
                for entry in chunk
            ]
            select = discord.ui.Select(placeholder="Select a banned member to unban...", options=options, row=0)
            select.callback = self._on_select
            self.add_item(select)

        search_btn = discord.ui.Button(label="🔍 Search", style=discord.ButtonStyle.primary, row=1)
        search_btn.callback = self._open_search
        self.add_item(search_btn)

        if self.filter_query:
            reset_btn = discord.ui.Button(label="🔄 Show All", style=discord.ButtonStyle.secondary, row=1)
            reset_btn.callback = self._reset_filter
            self.add_item(reset_btn)

        if self.total_pages > 1:
            prev_btn = discord.ui.Button(label="◀️ Prev", style=discord.ButtonStyle.secondary, disabled=self.page == 0, row=1)
            next_btn = discord.ui.Button(label="Next ▶️", style=discord.ButtonStyle.secondary, disabled=self.page >= self.total_pages - 1, row=1)
            prev_btn.callback = self._prev_page
            next_btn.callback = self._next_page
            self.add_item(prev_btn)
            self.add_item(next_btn)

    async def _open_search(self, interaction: discord.Interaction) -> None:
        if not await check_mod_access(interaction):
            return
        await interaction.response.send_modal(UnbanSearchModal(self))

    async def _reset_filter(self, interaction: discord.Interaction) -> None:
        if not await check_mod_access(interaction):
            return
        self.apply_filter("")
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    async def _prev_page(self, interaction: discord.Interaction) -> None:
        if not await check_mod_access(interaction):
            return
        self.page = max(0, self.page - 1)
        self._rebuild()
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    async def _next_page(self, interaction: discord.Interaction) -> None:
        if not await check_mod_access(interaction):
            return
        self.page = min(self.total_pages - 1, self.page + 1)
        self._rebuild()
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    async def _on_select(self, interaction: discord.Interaction) -> None:
        if not await check_mod_access(interaction):
            return
        uid = int(interaction.data["values"][0])  # type: ignore[index]
        target_entry = next((b for b in self.bans if b.user.id == uid), None)
        target_label = f"{target_entry.user} (`{uid}`)" if target_entry else f"`{uid}`"

        try:
            await self.guild.unban(discord.Object(id=uid), reason=f"{interaction.user}: {self.reason}")
        except discord.NotFound:
            await interaction.response.send_message(f"<@{uid}> is no longer banned.", ephemeral=True)
            return
        except discord.Forbidden:
            await interaction.response.send_message("I do not have permission to unban members.", ephemeral=True)
            return

        self.all_bans = [b for b in self.all_bans if b.user.id != uid]
        self.bans = [b for b in self.bans if b.user.id != uid]
        if self.page >= self.total_pages:
            self.page = max(0, self.total_pages - 1)
        self._rebuild()

        if self.all_bans:
            await interaction.response.edit_message(embed=self.build_embed(), view=self)
        else:
            await interaction.response.edit_message(
                embed=make_embed("✅ All Banned Members Cleared", "No more banned users remain.", discord.Color.green()),
                view=None,
            )

        confirm = make_embed(
            "✅ User Unbanned",
            pad_lines(f"**User:** <@{uid}> (`{uid}`)", f"**Moderator:** {interaction.user.mention}", f"**Reason:** {self.reason}"),
            discord.Color.green(),
        )
        await interaction.followup.send(embed=confirm)
        await send_mod_log(self.guild, confirm)
        await self.cog._notify_owner_mod(
            self.guild,
            interaction.user,
            "Unban",
            target_label,
            self.reason,
            color=discord.Color.green(),
            channel=interaction.channel,
        )


class Moderation(commands.Cog):
    """Moderation slash commands."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self._unlock_tasks: dict[int, asyncio.Task] = {}
        self._unlockall_tasks: dict[int, asyncio.Task] = {}

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return await check_mod_access(interaction)

    async def _notify_owner_mod(
        self,
        guild: discord.Guild,
        moderator: discord.abc.User,
        action: str,
        target: str,
        reason: str,
        color: discord.Color = discord.Color.orange(),
        channel: discord.abc.Messageable | None = None,
        file: discord.File | None = None,
    ) -> None:
        """Send a detailed moderation command alert DM to the server owner/admin."""
        dm_embed = make_embed(
            f"🛡️ Moderation Command Used — {action}",
            f"A moderation action was executed in **{guild.name}** (`{guild.id}`).",
            color,
        )
        if guild.icon:
            dm_embed.set_thumbnail(url=guild.icon.url)
        dm_embed.add_field(
            name="👮 Moderator",
            value=pad_lines(f"{moderator.mention}", f"**Tag:** `{moderator}`", f"**ID:** `{moderator.id}`"),
            inline=False,
        )
        dm_embed.add_field(
            name="🎯 Target",
            value=target,
            inline=False,
        )
        if channel is not None and hasattr(channel, "mention"):
            dm_embed.add_field(name="📍 Channel", value=channel.mention, inline=False)
        dm_embed.add_field(name="📝 Details / Reason", value=reason, inline=False)
        dm_embed.set_footer(text=f"Server: {guild.name}")
        dm_embed.timestamp = discord.utils.utcnow()
        await send_owner_dm(self.bot, dm_embed, file=file)
        if file is None:
            await send_mod_log(guild, dm_embed)

    @staticmethod
    def _build_purge_transcript(
        channel: discord.abc.GuildChannel | discord.Thread,
        moderator: discord.abc.User,
        deleted: list[discord.Message],
    ) -> tuple[bytes, str]:
        """Build a chronological UTF-8 .txt transcript of purged messages."""
        lines = [
            f"Purge Log — #{channel.name} ({channel.id})",
            f"Moderator: {moderator} ({moderator.id})",
            f"Total Deleted: {len(deleted)}",
            "=" * 60,
            "",
        ]
        for msg in reversed(deleted):
            ts = msg.created_at.strftime("%Y-%m-%d %H:%M:%S UTC")
            content = msg.content or "[No text content]"
            if msg.attachments:
                att_urls = ", ".join(a.url for a in msg.attachments)
                content = f"{content} [Attachments: {att_urls}]"
            lines.append(f"[{ts}] {msg.author} ({msg.author.id}): {content}")
        return "\n".join(lines).encode("utf-8"), f"purge-{channel.name}.txt"

    @staticmethod
    def _format_purge_breakdown(deleted: list[discord.Message]) -> str:
        """Format a per-user count breakdown of deleted messages."""
        counts = Counter(msg.author for msg in deleted)
        breakdown_lines = [
            f"• {author.mention} (`{author}`) — **{count}** {'message' if count == 1 else 'messages'}"
            for author, count in counts.most_common(15)
        ]
        if len(counts) > 15:
            breakdown_lines.append(f"*...and {len(counts) - 15} more users*")
        return "\n".join(breakdown_lines) if breakdown_lines else "No messages deleted."

    async def _log_action(
        self,
        interaction: discord.Interaction,
        action: str,
        target: discord.abc.User | str,
        reason: str,
        color: discord.Color = discord.Color.orange(),
    ) -> None:
        if not interaction.guild:
            return
        embed = make_embed(f"Moderation: {action}", color=color)
        embed.add_field(name="Target", value=str(target), inline=False)
        embed.add_field(name="Moderator", value=interaction.user.mention, inline=False)
        embed.add_field(name="Reason", value=reason, inline=False)
        embed.set_footer(text=f"Moderator: {interaction.user.name}", icon_url=interaction.user.display_avatar.url)
        embed.timestamp = discord.utils.utcnow()
        await send_mod_log(interaction.guild, embed)
        await self._notify_owner_mod(
            interaction.guild,
            interaction.user,
            action,
            str(target),
            reason,
            color=color,
            channel=interaction.channel,
        )

    def _mod_embed(
        self,
        interaction: discord.Interaction,
        title: str,
        color: discord.Color,
        *,
        target: discord.abc.User | str | None = None,
        reason: str | None = None,
        extra: tuple[str, str] | None = None,
    ) -> discord.Embed:
        embed = make_embed(title, color=color)
        if target is not None:
            val = target.mention if isinstance(target, discord.abc.User) else target
            embed.add_field(name="Target", value=val, inline=True)
            if isinstance(target, discord.abc.User):
                embed.set_thumbnail(url=target.display_avatar.url)
        embed.add_field(name="Moderator", value=interaction.user.mention, inline=True)
        if extra:
            embed.add_field(name=extra[0], value=extra[1], inline=True)
        if reason is not None:
            embed.add_field(name="Reason", value=reason, inline=False)
        embed.set_footer(text=f"Action by {interaction.user.name}", icon_url=interaction.user.display_avatar.url)
        embed.timestamp = discord.utils.utcnow()
        return embed

    async def _dm_member(
        self,
        interaction: discord.Interaction,
        target: discord.abc.User,
        action: str,
        reason: str,
        color: discord.Color,
        extra: tuple[str, str] | None = None,
    ) -> bool:
        """Best-effort DM to notify a member about a moderation action."""
        if not interaction.guild or target.bot:
            return False
        dm_embed = make_embed(
            f"Moderation Notice — {action}",
            f"You received a **{action.lower()}** in **{interaction.guild.name}**.",
            color,
        )
        if interaction.guild.icon:
            dm_embed.set_thumbnail(url=interaction.guild.icon.url)
        dm_embed.add_field(name="Moderator", value=f"{interaction.user.mention} (`{interaction.user}`)", inline=True)
        if extra:
            dm_embed.add_field(name=extra[0], value=extra[1], inline=True)
        dm_embed.add_field(name="Reason", value=reason, inline=False)
        dm_embed.timestamp = discord.utils.utcnow()
        try:
            await target.send(embed=dm_embed)
            return True
        except (discord.Forbidden, discord.HTTPException):
            return False

    @app_commands.command(name="kick", description="Kick a member from the server.")
    @app_commands.describe(member="The member to kick", reason="Why this member is being kicked")
    @app_commands.guild_only()
    async def kick(
        self,
        interaction: discord.Interaction,
        member: discord.Member,
        reason: str = "No reason provided",
    ) -> None:
        assert isinstance(interaction.user, discord.Member)
        if err := can_moderate(interaction.user, member):
            await interaction.response.send_message(err, ephemeral=True)
            return

        await self._dm_member(interaction, member, "Kick", reason, discord.Color.orange())
        await member.kick(reason=f"{interaction.user}: {reason}")
        embed = self._mod_embed(interaction, "👢 Member Kicked", discord.Color.orange(), target=member, reason=reason)
        await interaction.response.send_message(embed=embed)
        await self._log_action(interaction, "Kick", f"{member} (`{member.id}`)", reason)

    @app_commands.command(name="ban", description="Ban a member from the server.")
    @app_commands.describe(member="The member to ban", reason="Why this member is being banned")
    @app_commands.guild_only()
    async def ban(
        self,
        interaction: discord.Interaction,
        member: discord.Member,
        reason: str = "No reason provided",
    ) -> None:
        assert isinstance(interaction.user, discord.Member)
        if err := can_moderate(interaction.user, member):
            await interaction.response.send_message(err, ephemeral=True)
            return

        await self._dm_member(interaction, member, "Ban", reason, discord.Color.red())
        await member.ban(reason=f"{interaction.user}: {reason}", delete_message_days=1)
        embed = self._mod_embed(interaction, "🔨 Member Banned", discord.Color.red(), target=member, reason=reason)
        await interaction.response.send_message(embed=embed)
        await self._log_action(interaction, "Ban", f"{member} (`{member.id}`)", reason, discord.Color.red())

    @staticmethod
    async def _fetch_unique_bans(guild: discord.Guild) -> list[discord.BanEntry]:
        """Fetch currently banned members from Discord, deduplicated and sorted latest-first."""
        ban_times: dict[int, float] = {}
        try:
            async for log_entry in guild.audit_logs(limit=100, action=discord.AuditLogAction.ban):
                if log_entry.target and log_entry.target.id not in ban_times:
                    ban_times[log_entry.target.id] = log_entry.created_at.timestamp()
        except (discord.Forbidden, discord.HTTPException):
            pass

        seen: set[int] = set()
        unique: list[discord.BanEntry] = []
        async for entry in guild.bans(limit=1000):
            if entry.user.id not in seen:
                seen.add(entry.user.id)
                unique.append(entry)

        unique.sort(key=lambda e: (ban_times.get(e.user.id, 0.0), e.user.id), reverse=True)
        return unique

    @app_commands.command(name="unban", description="Unban a user from a dropdown list or by Discord user ID.")
    @app_commands.describe(user_id="Optional numeric Discord user ID (omit to pick from banned members dropdown)", reason="Why this user is being unbanned")
    @app_commands.guild_only()
    async def unban(
        self,
        interaction: discord.Interaction,
        user_id: str | None = None,
        reason: str = "No reason provided",
    ) -> None:
        if not interaction.guild:
            return
        if not user_id:
            await interaction.response.defer(ephemeral=True)
            bans = await self._fetch_unique_bans(interaction.guild)
            if not bans:
                await interaction.followup.send("No banned members found in this server.", ephemeral=True)
                return
            view = UnbanSelectView(self, interaction.guild, bans, reason)
            await interaction.followup.send(embed=view.build_embed(), view=view, ephemeral=True)
            return

        try:
            uid = int(user_id)
        except ValueError:
            await interaction.response.send_message("Please provide a valid numeric user ID.", ephemeral=True)
            return

        user = discord.Object(id=uid)
        await interaction.guild.unban(user, reason=f"{interaction.user}: {reason}")
        embed = self._mod_embed(interaction, "✅ User Unbanned", discord.Color.green(), target=f"<@{uid}> (`{uid}`)", reason=reason)
        await interaction.response.send_message(embed=embed)
        await self._log_action(interaction, "Unban", f"`{uid}`", reason, discord.Color.green())

    @unban.autocomplete("user_id")
    async def unban_autocomplete(
        self,
        interaction: discord.Interaction,
        current: str,
    ) -> list[app_commands.Choice[str]]:
        if not interaction.guild:
            return []
        q = current.strip().lower()
        bans = await self._fetch_unique_bans(interaction.guild)
        choices: list[app_commands.Choice[str]] = []
        for entry in bans:
            label = f"{entry.user.name} ({entry.user.id})"
            if not q or q in entry.user.name.lower() or q in entry.user.display_name.lower() or q in str(entry.user.id):
                choices.append(app_commands.Choice(name=label[:100], value=str(entry.user.id)))
                if len(choices) >= 25:
                    break
        return choices

    @app_commands.command(name="timeout", description="Timeout (mute) a member (e.g. 2m, 1h, 3d).")
    @app_commands.describe(
        member="The member to timeout",
        duration="Format: m=minutes, h=hours, d=days, mon=months, y=years (e.g. 2m, 1h, 3d)",
        reason="Reason for the timeout",
    )
    @app_commands.guild_only()
    async def timeout(
        self,
        interaction: discord.Interaction,
        member: discord.Member,
        duration: str,
        reason: str = "No reason provided",
    ) -> None:
        assert isinstance(interaction.user, discord.Member)
        if err := can_moderate(interaction.user, member):
            await interaction.response.send_message(err, ephemeral=True)
            return

        parsed = parse_duration(duration)
        if not parsed:
            await interaction.response.send_message(
                "Invalid duration. Use `m` (minutes), `h` (hours), `d` (days), `mon` (months), or `y` (years) — e.g. `2m`, `1h`, `3d`.",
                ephemeral=True,
            )
            return

        delta, label = parsed
        if delta > MAX_TIMEOUT:
            await interaction.response.send_message(
                "Discord limits timeouts to a maximum of **28 days** (`28d`). Use `/ban` for longer punishments.",
                ephemeral=True,
            )
            return

        await member.timeout(delta, reason=f"{interaction.user}: {reason}")
        await self._dm_member(interaction, member, "Timeout", reason, discord.Color.orange(), extra=("Duration", f"**{label}**"))
        embed = self._mod_embed(
            interaction,
            "⏳ Member Timed Out",
            discord.Color.orange(),
            target=member,
            reason=reason,
            extra=("Duration", f"**{label}**"),
        )
        await interaction.response.send_message(embed=embed)
        await self._log_action(interaction, f"Timeout ({label})", f"{member} (`{member.id}`)", reason)

    @app_commands.command(name="rto", description="Remove timeout (unmute) from a member.")
    @app_commands.describe(member="The member to remove timeout from", reason="Why the timeout is being removed")
    @app_commands.guild_only()
    async def remove_timeout(
        self,
        interaction: discord.Interaction,
        member: discord.Member,
        reason: str = "Timeout removed",
    ) -> None:
        if not member.is_timed_out():
            await interaction.response.send_message(f"{member.mention} is not currently timed out.", ephemeral=True)
            return

        await member.timeout(None, reason=f"{interaction.user}: {reason}")
        embed = self._mod_embed(interaction, "✅ Timeout Removed", discord.Color.green(), target=member, reason=reason)
        await interaction.response.send_message(embed=embed)
        await self._log_action(interaction, "Remove Timeout", f"{member} (`{member.id}`)", reason, discord.Color.green())

    @app_commands.command(name="clear", description="Bulk-delete recent messages in this channel.")
    @app_commands.describe(amount="Number of recent messages to delete (1-100)")
    @app_commands.guild_only()
    async def clear(
        self,
        interaction: discord.Interaction,
        amount: app_commands.Range[int, 1, 100],
    ) -> None:
        if not interaction.guild or not isinstance(interaction.channel, PURGEABLE_CHANNEL_TYPES):
            await interaction.response.send_message(
                "This command only works in text, voice, stage, or thread channels.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)
        deleted = await interaction.channel.purge(limit=amount)
        breakdown_text = self._format_purge_breakdown(deleted)

        reply_embed = make_embed(
            "🧹 Messages Deleted",
            pad_lines(
                f"Deleted **{len(deleted)}** {'message' if len(deleted) == 1 else 'messages'} in {interaction.channel.mention}.",
                f"**By User:**\n{breakdown_text}",
            ),
            discord.Color.orange(),
        )
        await interaction.followup.send(embed=reply_embed, ephemeral=True)

        transcript_bytes, filename = self._build_purge_transcript(interaction.channel, interaction.user, deleted)

        log_embed = make_embed("Moderation: Purge", color=discord.Color.orange())
        log_embed.add_field(name="Channel", value=interaction.channel.mention, inline=False)
        log_embed.add_field(name="Moderator", value=interaction.user.mention, inline=False)
        log_embed.add_field(name="Total Deleted", value=str(len(deleted)), inline=False)
        log_embed.add_field(name="By User", value=breakdown_text[:1024], inline=False)
        await send_mod_log(
            interaction.guild,
            log_embed,
            file=discord.File(io.BytesIO(transcript_bytes), filename=filename),
        )
        await self._notify_owner_mod(
            interaction.guild,
            interaction.user,
            "Clear / Purge",
            f"{interaction.channel.mention}",
            pad_lines(f"Deleted **{len(deleted)}** messages.", f"**By User:**\n{breakdown_text}")[:1024],
            color=discord.Color.orange(),
            channel=interaction.channel,
            file=discord.File(io.BytesIO(transcript_bytes), filename=filename),
        )

    def _cancel_task(self, store: dict[int, asyncio.Task], key: int) -> None:
        task = store.pop(key, None)
        if task and not task.done():
            task.cancel()

    @app_commands.command(name="lock", description="Lock this channel so @everyone cannot send messages.")
    @app_commands.describe(duration="Optional auto-unlock: m=minutes, h=hours, d=days, mon=months, y=years (e.g. 10m, 1h)")
    @app_commands.guild_only()
    async def lock(self, interaction: discord.Interaction, duration: str | None = None) -> None:
        await self._set_channel_lock(interaction, locked=True, duration=duration)

    @app_commands.command(name="unlock", description="Unlock this channel so @everyone can send messages.")
    @app_commands.guild_only()
    async def unlock(self, interaction: discord.Interaction) -> None:
        await self._set_channel_lock(interaction, locked=False)

    async def _set_channel_lock(
        self,
        interaction: discord.Interaction,
        locked: bool,
        duration: str | None = None,
    ) -> None:
        if not interaction.guild or not isinstance(interaction.channel, LOCKABLE_CHANNEL_TYPES):
            await interaction.response.send_message(
                "This command only works in text, voice, or stage channels.",
                ephemeral=True,
            )
            return

        delta: timedelta | None = None
        label: str | None = None
        if locked and duration:
            parsed = parse_duration(duration)
            if not parsed:
                await interaction.response.send_message(
                    "Invalid duration. Use `m`, `h`, `d`, `mon`, or `y` — e.g. `10m`, `1h`, `2d`.",
                    ephemeral=True,
                )
                return
            delta, label = parsed

        self._cancel_task(self._unlock_tasks, interaction.channel.id)

        overwrite = interaction.channel.overwrites_for(interaction.guild.default_role)
        overwrite.send_messages = False if locked else None
        await interaction.channel.set_permissions(interaction.guild.default_role, overwrite=overwrite)

        if locked and delta and label:
            desc = f"{interaction.channel.mention} is now locked for **{label}**."
            reason = f"Locked for {label}"
            channel = interaction.channel
            guild = interaction.guild

            async def _auto_unlock() -> None:
                await asyncio.sleep(delta.total_seconds())
                ow = channel.overwrites_for(guild.default_role)
                if ow.send_messages is False:
                    ow.send_messages = None
                    try:
                        await channel.set_permissions(guild.default_role, overwrite=ow, reason="Lock duration expired")
                        await channel.send(
                            embed=make_embed("Channel Unlocked", f"{channel.mention} lock duration expired.", discord.Color.green())
                        )
                    except discord.Forbidden:
                        pass

            self._unlock_tasks[channel.id] = asyncio.create_task(_auto_unlock())
        else:
            state = "Locked" if locked else "Unlocked"
            desc = f"{interaction.channel.mention} is now {state.lower()}."
            reason = "Manual toggle"

        state = "Locked" if locked else "Unlocked"
        emoji = "🔒" if locked else "🔓"
        color = discord.Color.red() if locked else discord.Color.green()
        extra = ("Auto-Unlock", f"In **{label}**") if (locked and label) else None
        embed = self._mod_embed(
            interaction,
            f"{emoji} Channel {state}",
            color,
            target=interaction.channel.mention,
            extra=extra,
        )
        embed.description = desc
        await interaction.response.send_message(embed=embed)
        await self._log_action(interaction, f"Channel {state}", interaction.channel.mention, reason, color)

    @app_commands.command(name="lockall", description="Emergency: lock all unlocked text channels (saves pre-raid state).")
    @app_commands.describe(duration="Optional auto-restore: m=minutes, h=hours, d=days, mon=months, y=years (e.g. 15m, 1h)")
    @app_commands.guild_only()
    async def lockall(self, interaction: discord.Interaction, duration: str | None = None) -> None:
        guild = interaction.guild
        if not guild:
            return

        if await has_lockall_snapshot(guild.id):
            await interaction.response.send_message(
                "An emergency `/lockall` is already active. Run `/unlockall` first to restore the pre-raid state.",
                ephemeral=True,
            )
            return

        delta: timedelta | None = None
        label: str | None = None
        if duration:
            parsed = parse_duration(duration)
            if not parsed:
                await interaction.response.send_message(
                    "Invalid duration. Use `m`, `h`, `d`, `mon`, or `y` — e.g. `15m`, `1h`.",
                    ephemeral=True,
                )
                return
            delta, label = parsed

        await interaction.response.defer()
        snapshot: list[tuple[int, int | None]] = []
        skipped = 0

        for channel in guild.text_channels:
            overwrite = channel.overwrites_for(guild.default_role)
            if overwrite.send_messages is False:
                skipped += 1
                continue
            prev_val = 1 if overwrite.send_messages is True else None
            overwrite.send_messages = False
            try:
                await channel.set_permissions(guild.default_role, overwrite=overwrite, reason=f"Emergency /lockall by {interaction.user}")
                snapshot.append((channel.id, prev_val))
            except discord.Forbidden:
                pass

        await save_lockall_snapshot(guild.id, snapshot)
        self._cancel_task(self._unlockall_tasks, guild.id)

        if delta and label:
            async def _auto_unlockall() -> None:
                await asyncio.sleep(delta.total_seconds())
                restored, _ = await self._restore_lockall(guild, reason="Emergency /lockall duration expired")
                await send_mod_log(
                    guild,
                    make_embed(
                        "Emergency Unlock Completed",
                        f"Restored **{restored}** channels after `{label}`.",
                        discord.Color.green(),
                    ),
                )

            self._unlockall_tasks[guild.id] = asyncio.create_task(_auto_unlockall())

        icon_url = guild.icon.url if guild.icon else None
        lock_embed = make_embed(
            "🚨 Emergency Server Lockdown",
            "All unlocked text channels have been secured.",
            discord.Color.red(),
        )
        lock_embed.set_author(name=guild.name, icon_url=icon_url)
        if icon_url:
            lock_embed.set_thumbnail(url=icon_url)

        lock_word = "channel" if len(snapshot) == 1 else "channels"
        skip_word = "channel" if skipped == 1 else "channels"
        if delta and label:
            unlock_at = discord.utils.utcnow() + delta
            timer_value = f"**{label}** ({discord.utils.format_dt(unlock_at, style='R')})"
        else:
            timer_value = "Manual (`/unlockall`)"

        lock_embed.add_field(name="🔒 Newly Locked", value=f"**{len(snapshot)}** {lock_word}", inline=True)
        lock_embed.add_field(name="🛡️ Already Locked", value=f"**{skipped}** {skip_word} untouched", inline=True)
        lock_embed.add_field(name="⏱️ Auto-Restore", value=timer_value, inline=True)
        lock_embed.add_field(
            name="📋 Next Step",
            value="Run `/unlockall` when the raid is over to restore the exact pre-raid state.",
            inline=False,
        )
        lock_embed.set_footer(
            text=f"Locked by {interaction.user.name}",
            icon_url=interaction.user.display_avatar.url,
        )
        lock_embed.timestamp = discord.utils.utcnow()

        await interaction.followup.send(embed=lock_embed)
        await self._log_action(
            interaction,
            "Emergency Lockall",
            f"{len(snapshot)} channels ({skipped} already locked)",
            f"Duration: {label}" if label else "Manual",
            discord.Color.red(),
        )

    @app_commands.command(name="unlockall", description="Restore channels locked by /lockall back to their pre-raid state.")
    @app_commands.guild_only()
    async def unlockall(self, interaction: discord.Interaction) -> None:
        guild = interaction.guild
        if not guild:
            return

        if not await has_lockall_snapshot(guild.id):
            await interaction.response.send_message("No active `/lockall` lockdown found for this server.", ephemeral=True)
            return

        await interaction.response.defer()
        self._cancel_task(self._unlockall_tasks, guild.id)
        restored, failed = await self._restore_lockall(guild, reason=f"Raid resolved (/unlockall by {interaction.user})")

        icon_url = guild.icon.url if guild.icon else None
        restore_embed = make_embed(
            "✅ Server Lockdown Lifted",
            "The server has been restored to its exact pre-raid permissions.",
            discord.Color.green(),
        )
        restore_embed.set_author(name=guild.name, icon_url=icon_url)
        if icon_url:
            restore_embed.set_thumbnail(url=icon_url)

        restored_word = "channel" if restored == 1 else "channels"
        restore_embed.add_field(name="🔓 Restored", value=f"**{restored}** {restored_word}", inline=True)
        restore_embed.add_field(name="🔒 Preserved", value="Pre-existing locks kept intact", inline=True)
        if failed:
            restore_embed.add_field(name="⚠️ Skipped", value=f"**{failed}** inaccessible", inline=True)
        restore_embed.set_footer(
            text=f"Restored by {interaction.user.name}",
            icon_url=interaction.user.display_avatar.url,
        )
        restore_embed.timestamp = discord.utils.utcnow()

        await interaction.followup.send(embed=restore_embed)
        await self._log_action(interaction, "Emergency Unlockall", f"{restored} channels restored", "Pre-raid state restored", discord.Color.green())

    async def _restore_lockall(self, guild: discord.Guild, reason: str) -> tuple[int, int]:
        entries = await pop_lockall_snapshot(guild.id)
        restored = 0
        failed = 0
        for ch_id, prev_val in entries:
            channel = guild.get_channel(ch_id)
            if not isinstance(channel, discord.TextChannel):
                failed += 1
                continue
            overwrite = channel.overwrites_for(guild.default_role)
            overwrite.send_messages = True if prev_val == 1 else None
            try:
                await channel.set_permissions(guild.default_role, overwrite=overwrite, reason=reason)
                restored += 1
            except discord.Forbidden:
                failed += 1
        return restored, failed

    @app_commands.command(name="slowmode", description="Set channel slowmode delay in seconds (0 to disable).")
    @app_commands.describe(seconds="Cooldown between messages in seconds (0 to turn off, max 21600)")
    @app_commands.guild_only()
    async def slowmode(
        self,
        interaction: discord.Interaction,
        seconds: app_commands.Range[int, 0, 21600],
    ) -> None:
        if not isinstance(interaction.channel, discord.TextChannel):
            await interaction.response.send_message("This command only works in text channels.", ephemeral=True)
            return

        await interaction.channel.edit(slowmode_delay=seconds)
        delay_text = "Disabled (`0s`)" if seconds == 0 else f"**{seconds}s** per message"
        embed = self._mod_embed(
            interaction,
            "🐢 Slowmode Updated",
            discord.Color.blurple() if seconds else discord.Color.green(),
            target=interaction.channel.mention,
            extra=("Delay", delay_text),
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)
        if interaction.guild:
            await self._notify_owner_mod(
                interaction.guild,
                interaction.user,
                "Slowmode",
                interaction.channel.mention,
                f"Slowmode set to **{seconds}s**.",
                color=discord.Color.blurple(),
                channel=interaction.channel,
            )

    @app_commands.command(name="warn", description="Issue a warning to a member.")
    @app_commands.describe(member="The member to warn", reason="Why this member is being warned")
    @app_commands.guild_only()
    async def warn(
        self,
        interaction: discord.Interaction,
        member: discord.Member,
        reason: str,
    ) -> None:
        if not interaction.guild:
            return
        assert isinstance(interaction.user, discord.Member)
        if err := can_moderate(interaction.user, member):
            await interaction.response.send_message(err, ephemeral=True)
            return

        total = await add_warning(interaction.guild.id, member.id, interaction.user.id, reason)
        await self._dm_member(interaction, member, "Warning", reason, discord.Color.orange(), extra=("Total Warnings", f"**#{total}**"))
        embed = self._mod_embed(
            interaction,
            "⚠️ Member Warned",
            discord.Color.orange(),
            target=member,
            reason=reason,
            extra=("Total Warnings", f"**#{total}**"),
        )
        await interaction.response.send_message(embed=embed)
        await self._log_action(interaction, f"Warn (#{total})", f"{member} (`{member.id}`)", reason)

    @app_commands.command(name="warnings", description="View recorded warnings for a member.")
    @app_commands.describe(member="The member whose warnings you want to check")
    @app_commands.guild_only()
    async def warnings(self, interaction: discord.Interaction, member: discord.Member) -> None:
        if not interaction.guild:
            return
        rows = await get_warnings(interaction.guild.id, member.id)
        if not rows:
            await interaction.response.send_message(
                embed=make_embed(
                    f"⚠️ Warnings — {member.display_name}",
                    f"{member.mention} has a clean record (**0** warnings).",
                    discord.Color.green(),
                ),
                ephemeral=True,
            )
            return

        lines = [
            f"<a:arrow_nc:1457455994438287505> **`#{r['id']}`** — {r['reason']}\n\u3000*Issued by <@{r['moderator_id']}>*"
            for r in rows
        ]
        embed = make_embed(
            f"⚠️ Warnings — {member.display_name} ({len(rows)})",
            "\n\n".join(lines),
            discord.Color.orange(),
        )
        embed.set_thumbnail(url=member.display_avatar.url)
        embed.set_footer(text=f"Requested by {interaction.user.name}", icon_url=interaction.user.display_avatar.url)
        embed.timestamp = discord.utils.utcnow()
        await interaction.response.send_message(embed=embed, ephemeral=True)

    async def _toggle_member_role(
        self,
        guild: discord.Guild,
        actor: discord.Member,
        member: discord.Member,
        role: discord.Role,
    ) -> tuple[bool, str, discord.Embed | None]:
        """Validate hierarchy/harmful-role rules and add or remove `role` on `member`."""
        if role.is_default() or role.managed:
            return False, "Cannot assign or remove `@everyone` or bot-managed integration roles.", None
        if role >= guild.me.top_role:
            return False, f"My role is too low to manage {role.mention}.", None
        if actor.id != guild.owner_id and role >= actor.top_role:
            return False, f"You cannot manage {role.mention} because it is equal to or higher than your top role.", None

        harmful_ids = set(await get_harmful_roles(guild.id))
        if role.id in harmful_ids and actor.id != guild.owner_id:
            whitelist = set(await get_harmful_whitelist(guild.id))
            has_config_role = any(r.id == 1452680100586979530 for r in actor.roles)
            if not has_config_role and actor.id not in whitelist:
                return False, f"{role.mention} is a protected **harmful role**. Only authorized users can assign it.", None

        if role in member.roles:
            await member.remove_roles(role, reason=f"Role removed by {actor}")
            title, verb, color = "➖ Role Removed", f"Removed {role.mention} from {member.mention}.", discord.Color.orange()
        else:
            await member.add_roles(role, reason=f"Role added by {actor}")
            title, verb, color = "➕ Role Added", f"Added {role.mention} to {member.mention}.", discord.Color.green()

        embed = make_embed(title, verb, color)
        embed.add_field(name="Member", value=member.mention, inline=True)
        embed.add_field(name="Role", value=role.mention, inline=True)
        embed.add_field(name="Moderator", value=actor.mention, inline=True)
        embed.set_thumbnail(url=member.display_avatar.url)
        embed.set_footer(text=f"Action by {actor.name}", icon_url=actor.display_avatar.url)
        embed.timestamp = discord.utils.utcnow()
        return True, title, embed

    @app_commands.command(name="role", description="Add or remove a role on a member.")
    @app_commands.describe(member="The member to update", role="The role to add (or remove if they already have it)")
    @app_commands.guild_only()
    async def role_cmd(self, interaction: discord.Interaction, member: discord.Member, role: discord.Role) -> None:
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return
        ok, msg, embed = await self._toggle_member_role(interaction.guild, interaction.user, member, role)
        if not ok or not embed:
            await interaction.response.send_message(msg, ephemeral=True)
            return
        await interaction.response.send_message(embed=embed)
        await send_mod_log(interaction.guild, embed)

    # ------------------------------------------------------------------
    # Prefix command wrappers (work with custom server prefix e.g. .clear)
    # ------------------------------------------------------------------

    async def _prefix_mod_check(self, ctx: commands.Context) -> bool:
        return await check_prefix_mod_access(ctx)

    @commands.command(name="clear", aliases=["purge"])
    @commands.guild_only()
    async def prefix_clear(self, ctx: commands.Context, amount: commands.Range[int, 1, 100]) -> None:
        if not await self._prefix_mod_check(ctx) or not isinstance(ctx.channel, PURGEABLE_CHANNEL_TYPES):
            return
        deleted = await ctx.channel.purge(limit=amount + 1)
        purged_msgs = deleted[1:] if len(deleted) > 1 else deleted
        count = max(0, len(deleted) - 1)
        breakdown_text = self._format_purge_breakdown(purged_msgs)
        await ctx.send(
            embed=make_embed(
                "🧹 Messages Deleted",
                pad_lines(
                    f"Deleted **{count}** {'message' if count == 1 else 'messages'} in {ctx.channel.mention}.",
                    f"**By User:**\n{breakdown_text}",
                ),
                discord.Color.orange(),
            ),
            delete_after=8,
        )
        if ctx.guild:
            transcript_bytes, filename = self._build_purge_transcript(ctx.channel, ctx.author, purged_msgs)
            log_embed = make_embed("Moderation: Purge (Prefix)", color=discord.Color.orange())
            log_embed.add_field(name="Channel", value=ctx.channel.mention, inline=False)
            log_embed.add_field(name="Moderator", value=ctx.author.mention, inline=False)
            log_embed.add_field(name="Total Deleted", value=str(count), inline=False)
            log_embed.add_field(name="By User", value=breakdown_text[:1024], inline=False)
            await send_mod_log(
                ctx.guild,
                log_embed,
                file=discord.File(io.BytesIO(transcript_bytes), filename=filename),
            )
            await self._notify_owner_mod(
                ctx.guild,
                ctx.author,
                "Clear / Purge (Prefix)",
                ctx.channel.mention,
                pad_lines(f"Deleted **{count}** messages.", f"**By User:**\n{breakdown_text}")[:1024],
                color=discord.Color.orange(),
                channel=ctx.channel,
                file=discord.File(io.BytesIO(transcript_bytes), filename=filename),
            )

    @commands.command(name="kick")
    @commands.guild_only()
    async def prefix_kick(self, ctx: commands.Context, member: discord.Member, *, reason: str = "No reason provided") -> None:
        if not await self._prefix_mod_check(ctx) or not isinstance(ctx.author, discord.Member):
            return
        if err := can_moderate(ctx.author, member):
            await ctx.reply(err, delete_after=8)
            return
        await member.kick(reason=f"{ctx.author}: {reason}")
        await ctx.reply(embed=make_embed("👢 Member Kicked", pad_lines(f"{member.mention} was kicked.", f"**Reason:** {reason}"), discord.Color.orange()), mention_author=False)
        if ctx.guild:
            await self._notify_owner_mod(ctx.guild, ctx.author, "Kick (Prefix)", f"{member.mention} • **{member.display_name}** (`{member}` • `{member.id}`)", reason, discord.Color.orange(), ctx.channel)

    @commands.command(name="ban")
    @commands.guild_only()
    async def prefix_ban(self, ctx: commands.Context, member: discord.Member, *, reason: str = "No reason provided") -> None:
        if not await self._prefix_mod_check(ctx) or not isinstance(ctx.author, discord.Member):
            return
        if err := can_moderate(ctx.author, member):
            await ctx.reply(err, delete_after=8)
            return
        await member.ban(reason=f"{ctx.author}: {reason}", delete_message_days=1)
        await ctx.reply(embed=make_embed("🔨 Member Banned", pad_lines(f"{member.mention} was banned.", f"**Reason:** {reason}"), discord.Color.red()), mention_author=False)
        if ctx.guild:
            await self._notify_owner_mod(ctx.guild, ctx.author, "Ban (Prefix)", f"{member.mention} • **{member.display_name}** (`{member}` • `{member.id}`)", reason, discord.Color.red(), ctx.channel)

    @commands.command(name="unban")
    @commands.guild_only()
    async def prefix_unban(self, ctx: commands.Context, user_id: int | None = None, *, reason: str = "No reason provided") -> None:
        if not await self._prefix_mod_check(ctx) or not ctx.guild:
            return
        if user_id is None:
            bans = await self._fetch_unique_bans(ctx.guild)
            if not bans:
                await ctx.reply("No banned members found in this server.", delete_after=8, mention_author=False)
                return
            view = UnbanSelectView(self, ctx.guild, bans, reason)
            await ctx.reply(embed=view.build_embed(), view=view, mention_author=False)
            return
        await ctx.guild.unban(discord.Object(id=user_id), reason=f"{ctx.author}: {reason}")
        await ctx.reply(embed=make_embed("✅ User Unbanned", f"Unbanned `<@{user_id}>`.", discord.Color.green()), mention_author=False)
        await self._notify_owner_mod(ctx.guild, ctx.author, "Unban (Prefix)", f"<@{user_id}> (`{user_id}`)", reason, discord.Color.green(), ctx.channel)

    @commands.command(name="timeout", aliases=["mute", "to"])
    @commands.guild_only()
    async def prefix_timeout(self, ctx: commands.Context, member: discord.Member, duration: str, *, reason: str = "No reason provided") -> None:
        if not await self._prefix_mod_check(ctx) or not isinstance(ctx.author, discord.Member):
            return
        if err := can_moderate(ctx.author, member):
            await ctx.reply(err, delete_after=8)
            return
        parsed = parse_duration(duration)
        if not parsed:
            await ctx.reply(f"Invalid duration. Correct format: `{ctx.prefix}to @member <2m|1h|3d> [reason]`", delete_after=10)
            return
        delta, label = parsed
        if delta > MAX_TIMEOUT:
            await ctx.reply("Discord limits timeouts to a maximum of **28 days** (`28d`).", delete_after=8)
            return
        await member.timeout(delta, reason=f"{ctx.author}: {reason}")
        await ctx.reply(embed=make_embed("⏳ Member Timed Out", pad_lines(f"{member.mention} timed out for **{label}**.", f"**Reason:** {reason}"), discord.Color.orange()), mention_author=False)
        if ctx.guild:
            await self._notify_owner_mod(ctx.guild, ctx.author, f"Timeout ({label}) (Prefix)", f"{member.mention} • **{member.display_name}** (`{member}` • `{member.id}`)", reason, discord.Color.orange(), ctx.channel)

    @commands.command(name="rto", aliases=["untimeout", "unmute"])
    @commands.guild_only()
    async def prefix_rto(self, ctx: commands.Context, member: discord.Member, *, reason: str = "Timeout removed") -> None:
        if not await self._prefix_mod_check(ctx):
            return
        if not member.is_timed_out():
            await ctx.reply(f"{member.mention} is not currently timed out.", delete_after=6)
            return
        await member.timeout(None, reason=f"{ctx.author}: {reason}")
        await ctx.reply(embed=make_embed("✅ Timeout Removed", pad_lines(f"Removed timeout from {member.mention}.", f"**Reason:** {reason}"), discord.Color.green()), mention_author=False)
        if ctx.guild:
            await self._notify_owner_mod(ctx.guild, ctx.author, "Remove Timeout (Prefix)", f"{member.mention} • **{member.display_name}** (`{member}` • `{member.id}`)", reason, discord.Color.green(), ctx.channel)

    @commands.command(name="warn", aliases=["w"])
    @commands.guild_only()
    async def prefix_warn(self, ctx: commands.Context, member: discord.Member, *, reason: str) -> None:
        if not await self._prefix_mod_check(ctx) or not ctx.guild or not isinstance(ctx.author, discord.Member):
            return
        if err := can_moderate(ctx.author, member):
            await ctx.reply(err, delete_after=8)
            return
        total = await add_warning(ctx.guild.id, member.id, ctx.author.id, reason)
        await ctx.reply(embed=make_embed("⚠️ Member Warned", pad_lines(f"{member.mention} warned (Total: **#{total}**).", f"**Reason:** {reason}"), discord.Color.orange()), mention_author=False)
        await self._notify_owner_mod(ctx.guild, ctx.author, f"Warn (#{total}) (Prefix)", f"{member.mention} • **{member.display_name}** (`{member}` • `{member.id}`)", reason, discord.Color.orange(), ctx.channel)

    @commands.command(name="warnings", aliases=["warns"])
    @commands.guild_only()
    async def prefix_warnings(self, ctx: commands.Context, member: discord.Member) -> None:
        if not await self._prefix_mod_check(ctx) or not ctx.guild:
            return
        rows = await get_warnings(ctx.guild.id, member.id)
        if not rows:
            await ctx.reply(f"{member.mention} has **0** warnings.", mention_author=False)
            return
        lines = [f"<a:arrow_nc:1457455994438287505> **`#{r['id']}`** — {r['reason']} (*by <@{r['moderator_id']}>*)" for r in rows]
        await ctx.reply(embed=make_embed(f"⚠️ Warnings — {member.display_name} ({len(rows)})", "\n\n".join(lines), discord.Color.orange()), mention_author=False)

    @commands.command(name="slowmode", aliases=["sm"])
    @commands.guild_only()
    async def prefix_slowmode(self, ctx: commands.Context, seconds: commands.Range[int, 0, 21600]) -> None:
        if not await self._prefix_mod_check(ctx) or not isinstance(ctx.channel, discord.TextChannel):
            return
        await ctx.channel.edit(slowmode_delay=seconds)
        await ctx.reply(f"🐢 Slowmode set to **{seconds}s**." if seconds else "🐢 Slowmode disabled.", delete_after=6)
        if ctx.guild:
            await self._notify_owner_mod(ctx.guild, ctx.author, "Slowmode (Prefix)", ctx.channel.mention, f"Slowmode set to **{seconds}s**.", discord.Color.blurple(), ctx.channel)

    @commands.command(name="lock")
    @commands.guild_only()
    async def prefix_lock(self, ctx: commands.Context, duration: str | None = None) -> None:
        if not await self._prefix_mod_check(ctx) or not ctx.guild or not isinstance(ctx.channel, LOCKABLE_CHANNEL_TYPES):
            return
        delta, label = None, None
        if duration:
            parsed = parse_duration(duration)
            if not parsed:
                await ctx.reply(f"Invalid duration. Correct format: `{ctx.prefix}lock [10m|1h|2d]`", delete_after=8)
                return
            delta, label = parsed
        self._cancel_task(self._unlock_tasks, ctx.channel.id)
        ow = ctx.channel.overwrites_for(ctx.guild.default_role)
        ow.send_messages = False
        await ctx.channel.set_permissions(ctx.guild.default_role, overwrite=ow)
        if delta and label:
            channel, guild = ctx.channel, ctx.guild

            async def _auto_unlock() -> None:
                await asyncio.sleep(delta.total_seconds())
                cur = channel.overwrites_for(guild.default_role)
                if cur.send_messages is False:
                    cur.send_messages = None
                    try:
                        await channel.set_permissions(guild.default_role, overwrite=cur, reason="Lock duration expired")
                        await channel.send(embed=make_embed("🔓 Channel Unlocked", f"{channel.mention} lock duration expired.", discord.Color.green()))
                    except discord.Forbidden:
                        pass

            self._unlock_tasks[channel.id] = asyncio.create_task(_auto_unlock())
        desc = f"{ctx.channel.mention} locked for **{label}**." if label else f"{ctx.channel.mention} is now locked."
        await ctx.reply(embed=make_embed("🔒 Channel Locked", desc, discord.Color.red()), mention_author=False)
        await self._notify_owner_mod(ctx.guild, ctx.author, "Lock (Prefix)", ctx.channel.mention, desc, discord.Color.red(), ctx.channel)

    @commands.command(name="unlock")
    @commands.guild_only()
    async def prefix_unlock(self, ctx: commands.Context) -> None:
        if not await self._prefix_mod_check(ctx) or not ctx.guild or not isinstance(ctx.channel, LOCKABLE_CHANNEL_TYPES):
            return
        self._cancel_task(self._unlock_tasks, ctx.channel.id)
        ow = ctx.channel.overwrites_for(ctx.guild.default_role)
        ow.send_messages = None
        await ctx.channel.set_permissions(ctx.guild.default_role, overwrite=ow)
        await ctx.reply(embed=make_embed("🔓 Channel Unlocked", f"{ctx.channel.mention} is now unlocked.", discord.Color.green()), mention_author=False)
        await self._notify_owner_mod(ctx.guild, ctx.author, "Unlock (Prefix)", ctx.channel.mention, "Channel unlocked.", discord.Color.green(), ctx.channel)

    @commands.command(name="role", aliases=["addrole", "r"])
    @commands.guild_only()
    async def prefix_role(self, ctx: commands.Context, member: discord.Member, *, role: discord.Role) -> None:
        if not await self._prefix_mod_check(ctx) or not ctx.guild or not isinstance(ctx.author, discord.Member):
            return
        ok, msg, embed = await self._toggle_member_role(ctx.guild, ctx.author, member, role)
        if not ok or not embed:
            await ctx.reply(msg, delete_after=8)
            return
        await ctx.reply(embed=embed, mention_author=False)
        await send_mod_log(ctx.guild, embed)
        await self._notify_owner_mod(ctx.guild, ctx.author, "Role Update (Prefix)", f"{member} (`{member.id}`)", f"Toggled role **{role.name}** (`{role.id}`)", discord.Color.blurple(), ctx.channel)

    async def _move_vc_members(
        self,
        guild: discord.Guild,
        actor: discord.abc.User,
        source: discord.VoiceChannel | discord.StageChannel,
        target: discord.VoiceChannel | discord.StageChannel,
        text_channel: discord.abc.Messageable | None = None,
    ) -> tuple[bool, discord.Embed | str]:
        """Move all members from source VC to target VC and return (ok, embed_or_error)."""
        if source.id == target.id:
            return False, "Source and destination voice channels cannot be the same."

        members = list(source.members)
        if not members:
            return False, f"No members are currently in {source.mention}."

        moved_members: list[discord.Member] = []
        failed_members: list[discord.Member] = []
        for member in members:
            try:
                await member.move_to(target, reason=f"VC shift by {actor}")
                moved_members.append(member)
            except (discord.Forbidden, discord.HTTPException):
                failed_members.append(member)

        moved = len(moved_members)
        failed = len(failed_members)
        moved_lines = [f"• {m.mention} (`{m}`)" for m in moved_members[:25]]
        if moved > 25:
            moved_lines.append(f"*...and {moved - 25} more*")
        moved_list_text = "\n".join(moved_lines) if moved_lines else "None"

        summary = pad_lines(
            f"**From:** {source.mention}",
            f"**To:** {target.mention}",
            f"**Moved:** **{moved}** member{'s' if moved != 1 else ''}" + (f"   •   **Failed:** **{failed}**" if failed else ""),
        )
        embed = make_embed("🔊  Voice Members Moved", summary, discord.Color.green() if moved else discord.Color.red())
        embed.add_field(name=f"👥  Shifted Members ({moved})", value=moved_list_text[:1024], inline=False)
        if failed_members:
            fail_text = ", ".join(m.mention for m in failed_members[:15])
            embed.add_field(name=f"⚠️  Failed ({failed})", value=fail_text[:1024], inline=False)
        embed.set_footer(text=f"Action by {actor.name}", icon_url=actor.display_avatar.url)
        embed.timestamp = discord.utils.utcnow()

        await send_mod_log(guild, embed)
        dm_details = pad_lines(
            f"Moved **{moved}** member(s)" + (f" ({failed} failed)" if failed else ""),
            f"**Shifted Members:**\n{moved_list_text}",
        )
        await self._notify_owner_mod(
            guild,
            actor,
            "Move VC",
            f"{source.mention} → {target.mention}",
            dm_details[:1024],
            color=discord.Color.green(),
            channel=text_channel,
        )
        return True, embed

    async def _handle_slash_movevc(
        self,
        interaction: discord.Interaction,
        from_channel: discord.VoiceChannel | discord.StageChannel,
        to_channel: discord.VoiceChannel | discord.StageChannel,
    ) -> None:
        if not interaction.guild:
            return
        await interaction.response.defer()
        ok, res = await self._move_vc_members(interaction.guild, interaction.user, from_channel, to_channel, interaction.channel)
        if not ok:
            await interaction.followup.send(str(res), ephemeral=True)
            return
        await interaction.followup.send(embed=res)  # type: ignore[arg-type]

    @app_commands.command(name="movevc", description="Move all members from one voice channel to another.")
    @app_commands.describe(
        from_channel="Source voice channel",
        to_channel="Destination voice channel",
    )
    @app_commands.guild_only()
    async def movevc(
        self,
        interaction: discord.Interaction,
        from_channel: discord.VoiceChannel | discord.StageChannel,
        to_channel: discord.VoiceChannel | discord.StageChannel,
    ) -> None:
        await self._handle_slash_movevc(interaction, from_channel, to_channel)

    @app_commands.command(name="mvc", description="Short alias for /movevc — shift members from one VC to another.")
    @app_commands.describe(
        from_channel="Source voice channel",
        to_channel="Destination voice channel",
    )
    @app_commands.guild_only()
    async def mvc(
        self,
        interaction: discord.Interaction,
        from_channel: discord.VoiceChannel | discord.StageChannel,
        to_channel: discord.VoiceChannel | discord.StageChannel,
    ) -> None:
        await self._handle_slash_movevc(interaction, from_channel, to_channel)

    @commands.command(name="movevc", aliases=["mvc", "vcshift"])
    @commands.guild_only()
    async def prefix_movevc(
        self,
        ctx: commands.Context,
        from_channel: discord.VoiceChannel | discord.StageChannel,
        to_channel: discord.VoiceChannel | discord.StageChannel,
    ) -> None:
        if not await self._prefix_mod_check(ctx) or not ctx.guild:
            return

        ok, res = await self._move_vc_members(ctx.guild, ctx.author, from_channel, to_channel, ctx.channel)
        if not ok:
            await ctx.reply(str(res), delete_after=8, mention_author=False)
            return
        await ctx.reply(embed=res, mention_author=False)  # type: ignore[arg-type]


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Moderation(bot))
