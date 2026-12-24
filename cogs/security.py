"""Security, anti-spam, invite filtering, and audit logging."""

from collections import defaultdict, deque
from datetime import timedelta
import re
import time
import discord
from discord import app_commands
from discord.ext import commands
from cogs.chat import generate_custom_ai
from utils.db import (
    add_harmful_role,
    add_harmful_whitelist,
    get_guild_settings,
    get_harmful_roles,
    get_harmful_whitelist,
    get_quarantined_user_ids,
    pop_quarantine,
    remove_harmful_role,
    remove_harmful_whitelist,
    save_quarantine,
    update_guild_setting,
)
from utils.helpers import (
    ALERT_DM_USER_ID,
    PURGEABLE_CHANNEL_TYPES,
    can_moderate,
    check_mod_access,
    check_prefix_mod_access,
    make_embed,
    pad_lines,
    send_mod_log,
    send_owner_dm,
)

INVITE_RE = re.compile(r"(discord\.gg/|discord\.com/invite/|discordapp\.com/invite/)", re.IGNORECASE)
SPAM_LIMIT = 6
SPAM_WINDOW_SEC = 2.0
RAID_BURST_LIMIT = 3
RAID_BURST_WINDOW_SEC = 10.0
CROSS_SPAM_WINDOW_SEC = 15.0
NUKE_WINDOW_SEC = 10.0
NUKE_CHANNEL_LIMIT = 2
NUKE_ROLE_LIMIT = 2
NUKE_MOD_LIMIT = 3
DEFAULT_QUARANTINE_ROLE_ID = 1487183524216705116
HARMFUL_CONFIG_ROLE_ID = 1452680100586979530
PREFIX_ROLE_ID = 1452268840544243742


class BanQuarantinedConfirmView(discord.ui.View):
    """Confirmation prompt before banning all currently quarantined members."""

    def __init__(self, targets: list[discord.Member], q_role_id: int, author_id: int) -> None:
        super().__init__(timeout=60)
        self.targets = targets
        self.q_role_id = q_role_id
        self.author_id = author_id

    @discord.ui.button(label="Confirm Ban All", emoji="🔨", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if interaction.user.id != self.author_id or not interaction.guild:
            await interaction.response.send_message("Only the command requester can confirm this.", ephemeral=True)
            return

        await interaction.response.defer()
        banned = 0
        failed = 0
        for member in self.targets:
            try:
                await pop_quarantine(interaction.guild.id, member.id)
                await member.ban(reason=f"Mass-ban quarantined members by {interaction.user}", delete_message_days=1)
                banned += 1
            except discord.HTTPException:
                failed += 1

        for item in self.children:
            if isinstance(item, discord.ui.Button):
                item.disabled = True
        self.stop()

        desc = f"🔨 Banned **{banned}** quarantined {'member' if banned == 1 else 'members'}."
        if failed:
            desc += f"\n⚠️ Could not ban **{failed}** (role hierarchy or missing permissions)."
        embed = make_embed("🔨 Quarantined Members Banned", desc, discord.Color.red())
        embed.set_footer(text=f"Executed by {interaction.user.name}", icon_url=interaction.user.display_avatar.url)
        embed.timestamp = discord.utils.utcnow()
        await interaction.edit_original_response(embed=embed, view=self)
        await send_mod_log(interaction.guild, embed)
        await send_owner_dm(interaction.client, embed)  # type: ignore[arg-type]

    @discord.ui.button(label="Cancel", emoji="✖️", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message("Only the command requester can cancel.", ephemeral=True)
            return
        for item in self.children:
            if isinstance(item, discord.ui.Button):
                item.disabled = True
        self.stop()
        await interaction.response.edit_message(
            embed=make_embed("Cancelled", "No quarantined members were banned.", discord.Color.dark_grey()),
            view=self,
        )


def _build_server_audit_context(
    guild: discord.Guild,
    settings: dict,
    harmful_ids: list[int],
    whitelist_ids: list[int],
) -> str:
    """Build a compact snapshot of server roles, permissions, channels, and security config."""
    dangerous_flags = (
        ("administrator", "Admin"),
        ("manage_guild", "ManageServer"),
        ("manage_roles", "ManageRoles"),
        ("manage_channels", "ManageChannels"),
        ("ban_members", "Ban"),
        ("kick_members", "Kick"),
        ("moderate_members", "Timeout"),
        ("manage_messages", "ManageMsgs"),
        ("mention_everyone", "PingEveryone"),
    )

    role_lines = []
    for r in reversed(guild.roles):
        if r.is_default():
            continue
        perms = [label for attr, label in dangerous_flags if getattr(r.permissions, attr, False)]
        perm_str = ", ".join(perms) if perms else "Basic"
        tag = " [HARMFUL]" if r.id in harmful_ids else ""
        role_lines.append(f"- {r.name} (ID:{r.id}, {len(r.members)} members{tag}): {perm_str}")

    admin_bots = [
        f"{m.display_name} (ID:{m.id})"
        for m in guild.members
        if m.bot and m.guild_permissions.administrator
    ]

    locked_channels = []
    public_channels = []
    for ch in guild.text_channels:
        ow = ch.overwrites_for(guild.default_role)
        if ow.send_messages is False or ow.view_channel is False:
            locked_channels.append(f"#{ch.name}")
        else:
            public_channels.append(f"#{ch.name}")

    humans = sum(1 for m in guild.members if not m.bot)
    bots = sum(1 for m in guild.members if m.bot)

    return (
        f"Server: {guild.name} (ID: {guild.id})\n"
        f"Owner: <@{guild.owner_id}> | Humans: {humans}, Bots: {bots}, Boost Level: {guild.premium_tier} ({guild.premium_subscription_count} boosts)\n"
        f"Verification Level: {guild.verification_level.name}\n"
        f"Security Settings: AutoMod={'ON' if settings.get('automod_enabled', 1) else 'OFF'}, "
        f"ModLogChannel={settings.get('mod_log_channel_id')}, ModRole={settings.get('mod_role_id')}, "
        f"QuarantineRole={settings.get('quarantine_role_id') or DEFAULT_QUARANTINE_ROLE_ID}, "
        f"HarmfulWhitelistIDs={whitelist_ids}\n"
        f"Admin Bots ({len(admin_bots)}): {', '.join(admin_bots) or 'None'}\n"
        f"Public Text Channels ({len(public_channels)}): {', '.join(public_channels[:25])}\n"
        f"Restricted/Locked Channels ({len(locked_channels)}): {', '.join(locked_channels[:25])}\n"
        f"Roles (highest to lowest):\n" + "\n".join(role_lines[:60])
    )


class WhitelistUserSelect(discord.ui.UserSelect):
    """Searchable multi-select member dropdown for the harmful-role whitelist."""

    def __init__(self, mode: str, author_id: int) -> None:
        self.mode = mode
        self.author_id = author_id
        verb = "whitelist" if mode == "add" else "remove from whitelist"
        super().__init__(
            placeholder=f"Search and select members to {verb} (up to 25)...",
            min_values=1,
            max_values=25,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.author_id or not interaction.guild:
            await interaction.response.send_message("Run `/harmful_whitelist` yourself to manage the whitelist.", ephemeral=True)
            return

        selected = self.values
        if self.mode == "add":
            for user in selected:
                await add_harmful_whitelist(interaction.guild.id, user.id)
            mentions = ", ".join(u.mention for u in selected)
            embed = make_embed(
                "🛡️ Whitelist Updated",
                f"Added **{len(selected)}** member(s) to the harmful-role whitelist:\n{mentions}",
                discord.Color.green(),
            )
        else:
            removed = []
            for user in selected:
                if await remove_harmful_whitelist(interaction.guild.id, user.id):
                    removed.append(user.mention)
            desc = (
                f"Removed **{len(removed)}** member(s) from the whitelist:\n{', '.join(removed)}"
                if removed
                else "None of the selected members were whitelisted."
            )
            embed = make_embed("🛡️ Whitelist Updated", desc, discord.Color.orange() if removed else discord.Color.dark_grey())

        self.disabled = True
        if self.view:
            self.view.stop()
        embed.set_footer(text=f"Updated by {interaction.user.name}", icon_url=interaction.user.display_avatar.url)
        embed.timestamp = discord.utils.utcnow()
        await interaction.response.edit_message(embed=embed, view=self.view)


class WhitelistSelectView(discord.ui.View):
    """View wrapping the searchable multi-select member dropdown."""

    def __init__(self, mode: str, author_id: int) -> None:
        super().__init__(timeout=120)
        self.add_item(WhitelistUserSelect(mode, author_id))


class HarmfulRoleDropdown(discord.ui.Select):
    """Multi-select dropdown of server roles ordered from highest to lowest hierarchy."""

    def __init__(self, roles: list[discord.Role], start_idx: int, mode: str) -> None:
        self.mode = mode
        verb = "add as harmful" if mode == "add" else "remove from harmful"
        options = [
            discord.SelectOption(
                label=f"{start_idx + i + 1}. {r.name}"[:100],
                value=str(r.id),
                description=f"{len(r.members)} members  •  ID: {r.id}"[:100],
            )
            for i, r in enumerate(roles)
        ]
        super().__init__(
            placeholder=f"Select roles to {verb} (highest → lowest)...",
            min_values=1,
            max_values=len(options),
            options=options,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view: HarmfulRoleSelectView = self.view  # type: ignore[assignment]
        if interaction.user.id != view.author_id or not interaction.guild:
            await interaction.response.send_message("Run `/harmful_roles` yourself to manage roles.", ephemeral=True)
            return

        selected_roles = [
            r for val in self.values if (r := interaction.guild.get_role(int(val))) is not None
        ]
        if self.mode == "add":
            for role in selected_roles:
                await add_harmful_role(interaction.guild.id, role.id)
            mentions = ", ".join(r.mention for r in selected_roles)
            embed = make_embed(
                "☣️ Harmful Roles Added",
                f"Protected **{len(selected_roles)}** role(s):\n{mentions}\n\n"
                f"Anyone without <@&{HARMFUL_CONFIG_ROLE_ID}> or whitelist who assigns them will be **auto-quarantined**.",
                discord.Color.red(),
            )
        else:
            removed_roles = []
            for role in selected_roles:
                if await remove_harmful_role(interaction.guild.id, role.id):
                    removed_roles.append(role.mention)
            desc = (
                f"Removed **{len(removed_roles)}** role(s):\n{', '.join(removed_roles)}"
                if removed_roles
                else "None of the selected roles were in the harmful roles list."
            )
            embed = make_embed("☣️ Harmful Roles Removed", desc, discord.Color.green() if removed_roles else discord.Color.dark_grey())

        view.stop()
        for item in view.children:
            if isinstance(item, (discord.ui.Select, discord.ui.Button)):
                item.disabled = True
        embed.set_footer(text=f"Updated by {interaction.user.name}", icon_url=interaction.user.display_avatar.url)
        embed.timestamp = discord.utils.utcnow()
        await interaction.response.edit_message(embed=embed, view=view)


class HarmfulRoleSelectView(discord.ui.View):
    """Paginated hierarchical role selector (25 roles per page, highest → lowest)."""

    def __init__(self, guild: discord.Guild, mode: str, author_id: int, existing_ids: set[int] | None = None) -> None:
        super().__init__(timeout=120)
        self.mode = mode
        self.author_id = author_id
        all_roles = [r for r in reversed(guild.roles) if not r.is_default() and not r.managed]
        if mode == "remove" and existing_ids is not None:
            all_roles = [r for r in all_roles if r.id in existing_ids]
        self.roles = all_roles
        self.page = 0
        self.total_pages = max(1, (len(self.roles) + 24) // 25)
        self._rebuild()

    def _rebuild(self) -> None:
        self.clear_items()
        start = self.page * 25
        chunk = self.roles[start : start + 25]
        if chunk:
            self.add_item(HarmfulRoleDropdown(chunk, start, self.mode))
        if self.total_pages > 1:
            prev_btn = discord.ui.Button(label="Prev", emoji="◀️", style=discord.ButtonStyle.secondary, disabled=self.page == 0, row=1)
            next_btn = discord.ui.Button(label="Next", emoji="▶️", style=discord.ButtonStyle.secondary, disabled=self.page >= self.total_pages - 1, row=1)

            async def _prev(inter: discord.Interaction) -> None:
                if inter.user.id != self.author_id:
                    await inter.response.send_message("Run `/harmful_roles` yourself.", ephemeral=True)
                    return
                self.page = max(0, self.page - 1)
                self._rebuild()
                await inter.response.edit_message(embed=self.build_embed(), view=self)

            async def _next(inter: discord.Interaction) -> None:
                if inter.user.id != self.author_id:
                    await inter.response.send_message("Run `/harmful_roles` yourself.", ephemeral=True)
                    return
                self.page = min(self.total_pages - 1, self.page + 1)
                self._rebuild()
                await inter.response.edit_message(embed=self.build_embed(), view=self)

            prev_btn.callback = _prev  # type: ignore[method-assign]
            next_btn.callback = _next  # type: ignore[method-assign]
            self.add_item(prev_btn)
            self.add_item(next_btn)

    def build_embed(self) -> discord.Embed:
        embed = make_embed(
            f"☣️ Select Harmful Roles to {self.mode.title()}",
            "Roles are listed in **server hierarchy order (highest → lowest)**.\n"
            "Select one or multiple roles from the dropdown below.",
            discord.Color.blurple(),
        )
        embed.set_footer(text=f"Page {self.page + 1} / {self.total_pages}  •  {len(self.roles)} roles")
        return embed


def _build_automod_embed(guild: discord.Guild, settings: dict) -> discord.Embed:
    """Build the interactive Auto-Mod filter & settings dashboard embed."""
    master = bool(settings.get("automod_enabled", 1))
    invite = bool(settings.get("automod_invite_filter", 1))
    spam = bool(settings.get("automod_spam_filter", 1))
    cross = bool(settings.get("automod_cross_spam_filter", 1))
    antinuke = bool(settings.get("automod_antinuke_enabled", 1))
    dm_alerts = bool(settings.get("automod_dm_alerts", 1))

    spam_limit = int(settings.get("automod_spam_limit", SPAM_LIMIT))
    spam_win = int(settings.get("automod_spam_window", int(SPAM_WINDOW_SEC)))
    cross_acc = int(settings.get("automod_cross_spam_accounts", 2))
    cross_win = int(settings.get("automod_cross_spam_window", int(CROSS_SPAM_WINDOW_SEC)))

    def badge(val: bool) -> str:
        return "🟢 **ON**" if val else "🔴 **OFF**"

    embed = make_embed(
        "🛡️  Auto-Mod Interactive Filter",
        f"Configure live protection modules & thresholds for **{guild.name}** without editing code.",
        discord.Color.green() if master else discord.Color.orange(),
    )
    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)
    embed.add_field(
        name="⚡  Protection Modules",
        value=pad_lines(
            f"**Master Auto-Mod:** {badge(master)}",
            f"**Discord Invite Filter:** {badge(invite)}",
            f"**Rapid Spam Filter:** {badge(spam)}",
            f"**Multi-Account Spam:** {badge(cross)}",
            f"**Anti-Nuke Rate Limiter:** {badge(antinuke)}",
            f"**Owner DM Alerts:** {badge(dm_alerts)}",
        ),
        inline=True,
    )
    embed.add_field(
        name="🎛️  Active Thresholds",
        value=pad_lines(
            f"**Rapid Spam:** `{spam_limit}` msgs in `{spam_win}s`",
            f"**Multi-Account:** `{cross_acc}` accounts in `{cross_win}s`",
            f"**Alert Recipient:** <@{ALERT_DM_USER_ID}>",
        ),
        inline=True,
    )
    embed.set_footer(text="Click any button below to toggle a filter or edit thresholds.")
    embed.timestamp = discord.utils.utcnow()
    return embed


class AutoModThresholdsModal(discord.ui.Modal, title="Edit Auto-Mod Thresholds"):
    """Modal for live-editing Auto-Mod spam & multi-account thresholds."""

    spam_limit = discord.ui.TextInput(label="Rapid Spam Message Limit (2-30)", placeholder="6", max_length=2)
    spam_window = discord.ui.TextInput(label="Rapid Spam Window in Seconds (1-60)", placeholder="2", max_length=2)
    cross_accounts = discord.ui.TextInput(label="Multi-Account Spam Accounts (2-15)", placeholder="2", max_length=2)
    cross_window = discord.ui.TextInput(label="Multi-Account Window in Seconds (3-120)", placeholder="15", max_length=3)

    def __init__(self, guild: discord.Guild, settings: dict) -> None:
        super().__init__()
        self.guild = guild
        self.spam_limit.default = str(settings.get("automod_spam_limit", SPAM_LIMIT))
        self.spam_window.default = str(settings.get("automod_spam_window", int(SPAM_WINDOW_SEC)))
        self.cross_accounts.default = str(settings.get("automod_cross_spam_accounts", 2))
        self.cross_window.default = str(settings.get("automod_cross_spam_window", int(CROSS_SPAM_WINDOW_SEC)))

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not await check_mod_access(interaction):
            return
        try:
            s_lim = max(2, min(30, int(self.spam_limit.value.strip())))
            s_win = max(1, min(60, int(self.spam_window.value.strip())))
            c_acc = max(2, min(15, int(self.cross_accounts.value.strip())))
            c_win = max(3, min(120, int(self.cross_window.value.strip())))
        except ValueError:
            await interaction.response.send_message("Please enter valid whole numbers for all thresholds.", ephemeral=True)
            return

        await update_guild_setting(self.guild.id, "automod_spam_limit", s_lim)
        await update_guild_setting(self.guild.id, "automod_spam_window", s_win)
        await update_guild_setting(self.guild.id, "automod_cross_spam_accounts", c_acc)
        await update_guild_setting(self.guild.id, "automod_cross_spam_window", c_win)

        updated = await get_guild_settings(self.guild.id)
        await interaction.response.edit_message(
            embed=_build_automod_embed(self.guild, updated),
            view=AutoModFilterView(self.guild, updated),
        )


class AutoModFilterView(discord.ui.View):
    """Interactive control panel for toggling Auto-Mod filters & thresholds."""

    def __init__(self, guild: discord.Guild, settings: dict) -> None:
        super().__init__(timeout=300)
        self.guild = guild
        self._sync_styles(settings)

    def _sync_styles(self, settings: dict) -> None:
        mapping = {
            "master": ("Master Auto-Mod", bool(settings.get("automod_enabled", 1))),
            "invite": ("Invite Filter", bool(settings.get("automod_invite_filter", 1))),
            "spam": ("Rapid Spam", bool(settings.get("automod_spam_filter", 1))),
            "cross": ("Multi-Account", bool(settings.get("automod_cross_spam_filter", 1))),
            "antinuke": ("Anti-Nuke", bool(settings.get("automod_antinuke_enabled", 1))),
            "dm": ("DM Alerts", bool(settings.get("automod_dm_alerts", 1))),
        }
        for child in self.children:
            if isinstance(child, discord.ui.Button) and child.custom_id in mapping:
                label_base, active = mapping[child.custom_id]
                child.label = f"{label_base}: {'ON' if active else 'OFF'}"
                child.style = discord.ButtonStyle.success if active else discord.ButtonStyle.secondary

    async def _toggle(self, interaction: discord.Interaction, column: str, default: int = 1) -> None:
        if not await check_mod_access(interaction):
            return
        cur = await get_guild_settings(self.guild.id)
        new_val = 0 if cur.get(column, default) else 1
        await update_guild_setting(self.guild.id, column, new_val)
        updated = await get_guild_settings(self.guild.id)
        self._sync_styles(updated)
        await interaction.response.edit_message(embed=_build_automod_embed(self.guild, updated), view=self)

    @discord.ui.button(label="Master Auto-Mod", custom_id="master", emoji="🛡️", row=0)
    async def btn_master(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._toggle(interaction, "automod_enabled")

    @discord.ui.button(label="Invite Filter", custom_id="invite", emoji="🔗", row=0)
    async def btn_invite(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._toggle(interaction, "automod_invite_filter")

    @discord.ui.button(label="Rapid Spam", custom_id="spam", emoji="⚡", row=0)
    async def btn_spam(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._toggle(interaction, "automod_spam_filter")

    @discord.ui.button(label="Multi-Account", custom_id="cross", emoji="👥", row=1)
    async def btn_cross(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._toggle(interaction, "automod_cross_spam_filter")

    @discord.ui.button(label="Anti-Nuke", custom_id="antinuke", emoji="☢️", row=1)
    async def btn_antinuke(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._toggle(interaction, "automod_antinuke_enabled")

    @discord.ui.button(label="DM Alerts", custom_id="dm", emoji="📩", row=1)
    async def btn_dm(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._toggle(interaction, "automod_dm_alerts")

    @discord.ui.button(label="Edit Thresholds", style=discord.ButtonStyle.primary, emoji="⚙️", row=2)
    async def btn_thresholds(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await check_mod_access(interaction):
            return
        cur = await get_guild_settings(self.guild.id)
        await interaction.response.send_modal(AutoModThresholdsModal(self.guild, cur))


class Security(commands.Cog):
    """Server security, auto-moderation, quarantine, and audit logging."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self._msg_times: dict[tuple[int, int], deque[tuple[float, str]]] = defaultdict(lambda: deque(maxlen=50))
        self._recent_joins: dict[int, deque[tuple[float, discord.Member]]] = defaultdict(lambda: deque(maxlen=20))
        self._dup_msgs: dict[tuple[int, str], deque[tuple[float, int, str]]] = defaultdict(lambda: deque(maxlen=50))
        self._nuke_actions: dict[tuple[int, int, str], deque[float]] = defaultdict(lambda: deque(maxlen=10))
        self._deleted_channels: dict[int, deque[tuple[float, discord.abc.GuildChannel]]] = defaultdict(lambda: deque(maxlen=10))
        self._deleted_roles: dict[int, deque[tuple[float, discord.Role, set[int]]]] = defaultdict(lambda: deque(maxlen=10))
        self._role_members: dict[int, set[int]] = defaultdict(set)
        self._recent_bans: dict[int, deque[tuple[float, discord.User | discord.Member]]] = defaultdict(lambda: deque(maxlen=10))

    async def cog_load(self) -> None:
        if self.bot.is_ready():
            self._snapshot_all_roles()

    @commands.Cog.listener()
    async def on_ready(self) -> None:
        self._snapshot_all_roles()

    def _snapshot_all_roles(self) -> None:
        """Cache member IDs per role so deleted roles can be restored to their members."""
        for guild in self.bot.guilds:
            for role in guild.roles:
                if not role.is_default() and not role.managed:
                    self._role_members[role.id] = {m.id for m in role.members}

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.command and interaction.command.name in (
            "set_mod_role",
            "harmful_roles",
            "harmful_whitelist",
            "setup_quarantine",
            "ban_quarantined",
            "set_prefix",
        ):
            return True
        return await check_mod_access(interaction, admin_fallback=True)

    async def _check_harmful_config_access(self, interaction: discord.Interaction) -> bool:
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return False
        if interaction.user.id == interaction.guild.owner_id or any(r.id == HARMFUL_CONFIG_ROLE_ID for r in interaction.user.roles):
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

    async def _get_quarantine_role(self, guild: discord.Guild) -> discord.Role | None:
        settings = await get_guild_settings(guild.id)
        role_id = settings.get("quarantine_role_id") or DEFAULT_QUARANTINE_ROLE_ID
        return guild.get_role(role_id)

    async def _apply_quarantine(self, member: discord.Member, reason: str, actor: discord.abc.User) -> tuple[bool, str]:
        q_role = await self._get_quarantine_role(member.guild)
        if not q_role:
            return False, f"Quarantine role (`{DEFAULT_QUARANTINE_ROLE_ID}`) was not found in this server. Use `/setup_quarantine`."

        removable = [r for r in member.roles if not r.is_default() and not r.managed and r.id != q_role.id and r < member.guild.me.top_role]
        saved_ids = [r.id for r in removable]
        await save_quarantine(member.guild.id, member.id, saved_ids, reason)

        try:
            if removable:
                await member.remove_roles(*removable, reason=f"Quarantined by {actor}: {reason}")
            if q_role not in member.roles:
                await member.add_roles(q_role, reason=f"Quarantined by {actor}: {reason}")
        except discord.Forbidden:
            return False, "I lack permission or role hierarchy to quarantine this member."

        if not member.bot:
            dm = make_embed(
                "☣️ Moderation Notice — Quarantined",
                f"You have been **quarantined** in **{member.guild.name}**.",
                discord.Color.red(),
            )
            dm.add_field(name="Moderator", value=f"{actor.mention} (`{actor}`)", inline=True)
            dm.add_field(name="Reason", value=reason, inline=False)
            dm.timestamp = discord.utils.utcnow()
            try:
                await member.send(embed=dm)
            except (discord.Forbidden, discord.HTTPException):
                pass
        return True, f"Stripped **{len(saved_ids)}** roles and assigned {q_role.mention}."

    @app_commands.command(name="set_mod_role", description="Restrict all moderation & security commands to one role (leave empty to reset).")
    @app_commands.describe(role="The role allowed to use moderation & security commands (omit to clear)")
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(administrator=True)
    async def set_mod_role(self, interaction: discord.Interaction, role: discord.Role | None = None) -> None:
        if not interaction.guild:
            return
        await update_guild_setting(interaction.guild.id, "mod_role_id", role.id if role else None)
        if role:
            desc = f"Only members with {role.mention} (and the server owner) can now use **Moderation** & **Security** commands."
            color = discord.Color.green()
        else:
            desc = "Role restriction cleared. Moderation & Security commands now use default Discord permissions."
            color = discord.Color.orange()

        embed = make_embed("🔑 Mod Role Updated", desc, color)
        embed.set_footer(text=f"Updated by {interaction.user.name}", icon_url=interaction.user.display_avatar.url)
        embed.timestamp = discord.utils.utcnow()
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="setup_logs", description="Set the channel for moderation and security logs.")
    @app_commands.describe(channel="The text channel where mod and security logs will be sent")
    @app_commands.guild_only()
    async def setup_logs(self, interaction: discord.Interaction, channel: discord.TextChannel) -> None:
        if not interaction.guild:
            return
        await update_guild_setting(interaction.guild.id, "mod_log_channel_id", channel.id)
        embed = make_embed(
            "📋 Mod Logs Configured",
            f"All moderation and security events will now be logged in {channel.mention}.",
            discord.Color.green(),
        )
        embed.set_footer(text=f"Configured by {interaction.user.name}", icon_url=interaction.user.display_avatar.url)
        embed.timestamp = discord.utils.utcnow()
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="set_prefix", description="Change the server's text prefix to a special character (e.g. ?, ., $, ~).")
    @app_commands.describe(prefix="1-3 special characters (no letters/numbers/spaces, e.g. ?, ., $, !)")
    @app_commands.guild_only()
    async def set_prefix(self, interaction: discord.Interaction, prefix: str) -> None:
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return
        if interaction.user.id != interaction.guild.owner_id and not any(r.id == PREFIX_ROLE_ID for r in interaction.user.roles):
            await interaction.response.send_message(
                embed=make_embed(
                    "🔒 Access Denied",
                    "You are ineligible to use this command.",
                    discord.Color.red(),
                ),
                ephemeral=True,
            )
            return

        cleaned = prefix.strip()
        if not cleaned or len(cleaned) > 3 or any(ch.isalnum() or ch.isspace() for ch in cleaned):
            await interaction.response.send_message(
                "Please enter **1–3 special characters** only (e.g., `?`, `.`, `$`, `!`, `~`, `-`) — no letters, numbers, or spaces.",
                ephemeral=True,
            )
            return

        await update_guild_setting(interaction.guild.id, "command_prefix", cleaned)
        embed = make_embed(
            "⚙️ Prefix Updated",
            f"Server prefix has been changed to **`{cleaned}`**.",
            discord.Color.green(),
        )
        embed.set_footer(text=f"Updated by {interaction.user.name}", icon_url=interaction.user.display_avatar.url)
        embed.timestamp = discord.utils.utcnow()
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="setup_quarantine", description="Set the quarantine role for this server.")
    @app_commands.describe(role="The role assigned to quarantined members")
    @app_commands.guild_only()
    async def setup_quarantine(self, interaction: discord.Interaction, role: discord.Role) -> None:
        if not await self._check_harmful_config_access(interaction) or not interaction.guild:
            return
        await update_guild_setting(interaction.guild.id, "quarantine_role_id", role.id)
        embed = make_embed("☣️ Quarantine Role Updated", f"Quarantine role set to {role.mention} (`{role.id}`).", discord.Color.green())
        embed.set_footer(text=f"Updated by {interaction.user.name}", icon_url=interaction.user.display_avatar.url)
        embed.timestamp = discord.utils.utcnow()
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="harmful_roles", description="Add, remove, or list harmful roles guarded by Wick-style auto-quarantine.")
    @app_commands.describe(
        action="Choose whether to add, remove, or list harmful roles",
        role="The role to add or remove (not needed for 'list')",
    )
    @app_commands.choices(
        action=[
            app_commands.Choice(name="Add harmful role", value="add"),
            app_commands.Choice(name="Remove harmful role", value="remove"),
            app_commands.Choice(name="List harmful roles", value="list"),
        ]
    )
    @app_commands.guild_only()
    async def harmful_roles(
        self,
        interaction: discord.Interaction,
        action: app_commands.Choice[str],
        role: discord.Role | None = None,
    ) -> None:
        if not await self._check_harmful_config_access(interaction) or not interaction.guild:
            return

        if action.value == "list":
            role_ids = await get_harmful_roles(interaction.guild.id)
            desc = "\n".join(f"• <@&{rid}> (`{rid}`)" for rid in role_ids) if role_ids else "No harmful roles configured yet."
            embed = make_embed("☣️ Configured Harmful Roles", desc, discord.Color.orange())
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        if not role:
            existing = set(await get_harmful_roles(interaction.guild.id)) if action.value == "remove" else None
            view = HarmfulRoleSelectView(interaction.guild, action.value, interaction.user.id, existing)
            if not view.roles:
                await interaction.response.send_message("No matching roles available.", ephemeral=True)
                return
            await interaction.response.send_message(embed=view.build_embed(), view=view, ephemeral=True)
            return

        if action.value == "add":
            await add_harmful_role(interaction.guild.id, role.id)
            embed = make_embed(
                "☣️ Harmful Role Added",
                f"{role.mention} is now protected. Anyone without <@&{HARMFUL_CONFIG_ROLE_ID}> who assigns it will be **auto-quarantined**.",
                discord.Color.red(),
            )
        else:
            removed = await remove_harmful_role(interaction.guild.id, role.id)
            desc = f"Removed {role.mention} from harmful roles." if removed else f"{role.mention} was not in the harmful roles list."
            embed = make_embed("☣️ Harmful Role Removed", desc, discord.Color.green() if removed else discord.Color.dark_grey())

        embed.set_footer(text=f"Updated by {interaction.user.name}", icon_url=interaction.user.display_avatar.url)
        embed.timestamp = discord.utils.utcnow()
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="harmful_whitelist", description="Whitelist members allowed to assign harmful roles without auto-quarantine.")
    @app_commands.describe(
        action="Choose whether to add, remove, or list whitelisted members",
        member="The member to add or remove (not needed for 'list')",
    )
    @app_commands.choices(
        action=[
            app_commands.Choice(name="Add member to whitelist", value="add"),
            app_commands.Choice(name="Remove member from whitelist", value="remove"),
            app_commands.Choice(name="List whitelisted members", value="list"),
        ]
    )
    @app_commands.guild_only()
    async def harmful_whitelist(
        self,
        interaction: discord.Interaction,
        action: app_commands.Choice[str],
        member: discord.Member | None = None,
    ) -> None:
        if not await self._check_harmful_config_access(interaction) or not interaction.guild:
            return

        if action.value == "list":
            user_ids = await get_harmful_whitelist(interaction.guild.id)
            desc = "\n".join(f"• <@{uid}> (`{uid}`)" for uid in user_ids) if user_ids else "No whitelisted members yet."
            embed = make_embed("🛡️ Harmful-Role Whitelist", desc, discord.Color.green())
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        if not member:
            embed = make_embed(
                f"🛡️ Select Members to {'Whitelist' if action.value == 'add' else 'Remove from Whitelist'}",
                "Use the searchable dropdown below to pick **one or multiple members** (up to 25 at once).",
                discord.Color.blurple(),
            )
            await interaction.response.send_message(
                embed=embed,
                view=WhitelistSelectView(action.value, interaction.user.id),
                ephemeral=True,
            )
            return

        if action.value == "add":
            await add_harmful_whitelist(interaction.guild.id, member.id)
            embed = make_embed(
                "🛡️ Whitelist Updated",
                f"{member.mention} can now assign protected harmful roles without triggering auto-quarantine.",
                discord.Color.green(),
            )
        else:
            removed = await remove_harmful_whitelist(interaction.guild.id, member.id)
            desc = f"Removed {member.mention} from the harmful-role whitelist." if removed else f"{member.mention} was not whitelisted."
            embed = make_embed("🛡️ Whitelist Updated", desc, discord.Color.orange() if removed else discord.Color.dark_grey())

        embed.set_footer(text=f"Updated by {interaction.user.name}", icon_url=interaction.user.display_avatar.url)
        embed.timestamp = discord.utils.utcnow()
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="quarantine", description="Strip a member's roles and place them in quarantine.")
    @app_commands.describe(member="The member to quarantine", reason="Why this member is being quarantined")
    @app_commands.guild_only()
    async def quarantine(
        self,
        interaction: discord.Interaction,
        member: discord.Member,
        reason: str = "No reason provided",
    ) -> None:
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return
        if err := can_moderate(interaction.user, member):
            await interaction.response.send_message(err, ephemeral=True)
            return

        await interaction.response.defer()
        ok, info = await self._apply_quarantine(member, reason, interaction.user)
        if not ok:
            await interaction.followup.send(info, ephemeral=True)
            return

        embed = make_embed("☣️ Member Quarantined", info, discord.Color.red())
        embed.add_field(name="Target", value=member.mention, inline=True)
        embed.add_field(name="Moderator", value=interaction.user.mention, inline=True)
        embed.add_field(name="Reason", value=reason, inline=False)
        embed.set_thumbnail(url=member.display_avatar.url)
        embed.set_footer(text=f"Action by {interaction.user.name}", icon_url=interaction.user.display_avatar.url)
        embed.timestamp = discord.utils.utcnow()
        await interaction.followup.send(embed=embed)
        await send_mod_log(interaction.guild, embed)
        await send_owner_dm(self.bot, embed)

    @app_commands.command(name="unquarantine", description="Remove quarantine and restore a member's previous roles.")
    @app_commands.describe(member="The member to unquarantine", reason="Reason for releasing from quarantine")
    @app_commands.guild_only()
    async def unquarantine(
        self,
        interaction: discord.Interaction,
        member: discord.Member,
        reason: str = "Quarantine lifted",
    ) -> None:
        if not interaction.guild:
            return
        await interaction.response.defer()

        q_role = await self._get_quarantine_role(interaction.guild)
        saved_ids = await pop_quarantine(interaction.guild.id, member.id)
        if saved_ids is None and (not q_role or q_role not in member.roles):
            await interaction.followup.send(f"{member.mention} is not currently quarantined.", ephemeral=True)
            return

        restored = 0
        try:
            if q_role and q_role in member.roles:
                await member.remove_roles(q_role, reason=f"Unquarantined by {interaction.user}: {reason}")
            if saved_ids:
                roles_to_add = [
                    r for rid in saved_ids
                    if (r := interaction.guild.get_role(rid)) and r < interaction.guild.me.top_role and not r.managed
                ]
                if roles_to_add:
                    await member.add_roles(*roles_to_add, reason=f"Unquarantined by {interaction.user}: {reason}")
                    restored = len(roles_to_add)
        except discord.Forbidden:
            await interaction.followup.send("I lack permission or role hierarchy to restore their roles.", ephemeral=True)
            return

        embed = make_embed(
            "✅ Member Unquarantined",
            f"Removed quarantine and restored **{restored}** previous roles.",
            discord.Color.green(),
        )
        embed.add_field(name="Target", value=member.mention, inline=True)
        embed.add_field(name="Moderator", value=interaction.user.mention, inline=True)
        embed.add_field(name="Reason", value=reason, inline=False)
        embed.set_thumbnail(url=member.display_avatar.url)
        embed.set_footer(text=f"Action by {interaction.user.name}", icon_url=interaction.user.display_avatar.url)
        embed.timestamp = discord.utils.utcnow()
        await interaction.followup.send(embed=embed)
        await send_mod_log(interaction.guild, embed)
        await send_owner_dm(self.bot, embed)

    async def _unquarantine_all_impl(
        self,
        guild: discord.Guild,
        actor: discord.abc.User,
        reason: str,
        channel: discord.abc.Messageable | None = None,
    ) -> tuple[bool, discord.Embed | str]:
        """Release all quarantined members and restore their saved roles."""
        q_role = await self._get_quarantine_role(guild)
        db_ids = set(await get_quarantined_user_ids(guild.id))
        role_ids = {m.id for m in q_role.members} if q_role else set()
        all_ids = db_ids | role_ids

        targets = [m for uid in all_ids if (m := guild.get_member(uid)) is not None]
        if not targets:
            # Clean up any stale DB rows for members who left
            for uid in db_ids:
                await pop_quarantine(guild.id, uid)
            return False, "There are no quarantined members to release."

        released: list[discord.Member] = []
        failed: list[discord.Member] = []
        recovered_roles: dict[int, list[str]] = {}
        total_roles_restored = 0

        for member in targets:
            saved_ids = await pop_quarantine(guild.id, member.id)
            try:
                if q_role and q_role in member.roles:
                    await member.remove_roles(q_role, reason=f"Unquarantine all by {actor}: {reason}")
                restored_names: list[str] = []
                if saved_ids:
                    roles_to_add = [
                        r for rid in saved_ids
                        if (r := guild.get_role(rid)) and r < guild.me.top_role and not r.managed
                    ]
                    if roles_to_add:
                        await member.add_roles(*roles_to_add, reason=f"Unquarantine all by {actor}: {reason}")
                        total_roles_restored += len(roles_to_add)
                        restored_names = [r.name for r in roles_to_add]
                recovered_roles[member.id] = restored_names
                released.append(member)
            except (discord.Forbidden, discord.HTTPException):
                failed.append(member)

        # Clear any remaining stale DB entries for departed users
        for uid in db_ids - {m.id for m in targets}:
            await pop_quarantine(guild.id, uid)

        released_lines: list[str] = []
        for m in released[:20]:
            rnames = recovered_roles.get(m.id, [])
            if rnames:
                shown = ", ".join(f"`{rn}`" for rn in rnames[:8])
                extra = f" *+{len(rnames) - 8} more*" if len(rnames) > 8 else ""
                role_txt = f"Recovered ({len(rnames)}): {shown}{extra}"
            else:
                role_txt = "Recovered: *None*"
            released_lines.append(f"• {m.mention} (**{m.display_name}** • `{m}`)\n  ↳ {role_txt}")
        if len(released) > 20:
            released_lines.append(f"*...and {len(released) - 20} more*")
        released_text = "\n".join(released_lines) if released_lines else "None"

        embed = make_embed(
            "✅  All Quarantined Members Released",
            pad_lines(
                f"**Released:** **{len(released)}** member{'s' if len(released) != 1 else ''}"
                + (f"   •   **Failed:** **{len(failed)}**" if failed else ""),
                f"**Roles Restored:** **{total_roles_restored}**",
                f"**Moderator:** {actor.mention}",
                f"**Reason:** {reason}",
            ),
            discord.Color.green() if released else discord.Color.red(),
        )
        embed.add_field(name=f"👥  Unquarantined ({len(released)})", value=released_text[:1024], inline=False)
        if failed:
            embed.add_field(name=f"⚠️  Failed ({len(failed)})", value=", ".join(m.mention for m in failed[:15])[:1024], inline=False)
        embed.set_footer(text=f"Action by {actor.name}", icon_url=actor.display_avatar.url)
        embed.timestamp = discord.utils.utcnow()

        await send_mod_log(guild, embed)
        await send_owner_dm(self.bot, embed)
        return True, embed

    @app_commands.command(name="unquarantine_all", description="Remove quarantine from all quarantined members and restore their roles.")
    @app_commands.describe(reason="Reason for releasing everyone from quarantine")
    @app_commands.guild_only()
    async def unquarantine_all(
        self,
        interaction: discord.Interaction,
        reason: str = "Mass quarantine lifted",
    ) -> None:
        if not interaction.guild:
            return
        await interaction.response.defer()
        ok, res = await self._unquarantine_all_impl(interaction.guild, interaction.user, reason, interaction.channel)
        if not ok:
            await interaction.followup.send(str(res), ephemeral=True)
            return
        await interaction.followup.send(embed=res)  # type: ignore[arg-type]

    @app_commands.command(name="ban_quarantined", description="Ban all members currently in quarantine.")
    @app_commands.guild_only()
    async def ban_quarantined(self, interaction: discord.Interaction) -> None:
        if not await self._check_harmful_config_access(interaction) or not interaction.guild:
            return
        q_role = await self._get_quarantine_role(interaction.guild)
        if not q_role:
            await interaction.response.send_message("Quarantine role not found in this server.", ephemeral=True)
            return

        targets = [
            m for m in q_role.members
            if not m.bot and m.id != interaction.guild.owner_id and m.top_role < interaction.guild.me.top_role
        ]
        if not targets:
            await interaction.response.send_message("There are no quarantined members to ban.", ephemeral=True)
            return

        preview = ", ".join(m.mention for m in targets[:15])
        if len(targets) > 15:
            preview += f" (+{len(targets) - 15} more)"
        embed = make_embed(
            f"⚠️ Ban All Quarantined Members ({len(targets)})",
            f"Are you sure you want to **ban** all **{len(targets)}** quarantined members?\n\n{preview}",
            discord.Color.red(),
        )
        await interaction.response.send_message(
            embed=embed,
            view=BanQuarantinedConfirmView(targets, q_role.id, interaction.user.id),
            ephemeral=True,
        )

        if not member.bot:
            dm = make_embed(
                "✅ Quarantine Lifted",
                f"Your quarantine in **{interaction.guild.name}** has been removed and **{restored}** roles were restored.",
                discord.Color.green(),
            )
            dm.add_field(name="Moderator", value=f"{interaction.user.mention} (`{interaction.user}`)", inline=True)
            dm.add_field(name="Reason", value=reason, inline=False)
            dm.timestamp = discord.utils.utcnow()
            try:
                await member.send(embed=dm)
            except (discord.Forbidden, discord.HTTPException):
                pass

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member) -> None:
        for r in after.roles:
            if not r.is_default() and not r.managed:
                self._role_members[r.id].add(after.id)
        for r in before.roles:
            if r not in after.roles:
                self._role_members[r.id].discard(after.id)

        added_roles = [r for r in after.roles if r not in before.roles]
        if not added_roles:
            return

        harmful_ids = set(await get_harmful_roles(after.guild.id))
        triggered = [r for r in added_roles if r.id in harmful_ids]
        if not triggered:
            return

        actor: discord.Member | discord.User | None = None
        try:
            async for entry in after.guild.audit_logs(limit=5, action=discord.AuditLogAction.member_role_update):
                if entry.target and entry.target.id == after.id:
                    actor = entry.user  # type: ignore[assignment]
                    break
        except discord.Forbidden:
            return

        if not actor or (self.bot.user and actor.id == self.bot.user.id) or actor.id == after.guild.owner_id:
            return
        if isinstance(actor, discord.Member) and any(r.id == HARMFUL_CONFIG_ROLE_ID for r in actor.roles):
            return
        if actor.id in set(await get_harmful_whitelist(after.guild.id)):
            return

        # Strip harmful role(s) first so they aren't saved in the receiver's restore list
        try:
            await after.remove_roles(*triggered, reason="Wick-style Protection: Unauthorized harmful role assignment")
        except discord.Forbidden:
            pass

        reason = f"Unauthorized harmful role assignment ({', '.join(r.name for r in triggered)})"
        bot_actor = self.bot.user or actor

        # Quarantine the receiver
        await self._apply_quarantine(after, f"Received protected harmful role: {reason}", bot_actor)

        # Quarantine the giver (if different from receiver)
        if isinstance(actor, discord.Member) and actor.id != after.id:
            await self._apply_quarantine(actor, f"Assigned protected harmful role: {reason}", bot_actor)

        role_details = ", ".join(f"**{r.name}** (`{r.id}`)" for r in triggered)
        alert = make_embed(
            "🚨 Auto-Quarantine Triggered",
            pad_lines(
                f"**Server:** {after.guild.name} (`{after.guild.id}`)",
                f"**Harmful Role(s) Assigned:** {role_details}",
                "**Action Taken:** Stripped harmful role(s) and quarantined both giver and receiver.",
            ),
            discord.Color.red(),
        )
        alert.add_field(
            name="Giver (Quarantined)",
            value=f"{actor.mention}\n**{actor.display_name}** (`{actor}` • `{actor.id}`)",
            inline=True,
        )
        alert.add_field(
            name="Receiver (Quarantined)",
            value=f"{after.mention}\n**{after.display_name}** (`{after}` • `{after.id}`)",
            inline=True,
        )
        alert.timestamp = discord.utils.utcnow()
        await send_mod_log(after.guild, alert)
        harm_settings = await get_guild_settings(after.guild.id)
        if harm_settings.get("automod_dm_alerts", 1):
            await send_owner_dm(self.bot, alert)

    async def _check_nuke_rate(
        self,
        guild: discord.Guild,
        audit_action: discord.AuditLogAction,
        target_id: int,
        category: str,
        limit: int,
    ) -> None:
        """Watch destructive actions and auto-quarantine rogue admins/bots exceeding thresholds."""
        settings = await get_guild_settings(guild.id)
        if not settings.get("automod_antinuke_enabled", 1):
            return
        actor: discord.Member | discord.User | None = None
        try:
            async for entry in guild.audit_logs(limit=5, action=audit_action):
                if entry.target and entry.target.id == target_id:
                    actor = entry.user  # type: ignore[assignment]
                    break
        except discord.Forbidden:
            return

        if not actor or (self.bot.user and actor.id == self.bot.user.id) or actor.id == guild.owner_id:
            return
        if isinstance(actor, discord.Member) and any(r.id == HARMFUL_CONFIG_ROLE_ID for r in actor.roles):
            return
        if actor.id in set(await get_harmful_whitelist(guild.id)):
            return

        now = time.monotonic()
        bucket = self._nuke_actions[(guild.id, actor.id, category)]
        bucket.append(now)
        recent = [ts for ts in bucket if (now - ts) <= NUKE_WINDOW_SEC]
        if len(recent) < limit:
            return

        bucket.clear()
        status_note = "Executor is not a guild member."
        if isinstance(actor, discord.Member):
            ok, info = await self._apply_quarantine(
                actor,
                f"Anti-Nuke: {category} ({limit}+ actions in {int(NUKE_WINDOW_SEC)}s)",
                self.bot.user or actor,
            )
            status_note = info if ok else f"Could not fully quarantine ({info})"

        recovered_note = await self._recover_nuke_damage(guild, category, exclude_user_id=actor.id)

        alert = make_embed(
            "🚨 ANTI-NUKE TRIGGERED",
            f"Detected rapid **{category}** (`{limit}+` in `{int(NUKE_WINDOW_SEC)}s`).",
            discord.Color.red(),
        )
        alert.add_field(name="Rogue Actor", value=f"{actor.mention} (`{actor.id}`)", inline=True)
        alert.add_field(name="Action Taken", value=status_note, inline=True)
        if recovered_note:
            alert.add_field(name="♻️ Auto-Recovery", value=recovered_note, inline=False)
        alert.timestamp = discord.utils.utcnow()
        await send_mod_log(guild, alert)
        if settings.get("automod_dm_alerts", 1):
            await send_owner_dm(self.bot, alert)

    async def _recover_nuke_damage(self, guild: discord.Guild, category: str, exclude_user_id: int | None = None) -> str:
        """Recreate recently deleted channels/roles or unban mass-banned victims."""
        now = time.monotonic()
        recovered: list[str] = []

        if category == "Channel Deletion":
            items = [ch for ts, ch in self._deleted_channels[guild.id] if (now - ts) <= NUKE_WINDOW_SEC + 5]
            self._deleted_channels[guild.id].clear()
            for ch in items:
                try:
                    if isinstance(ch, discord.TextChannel):
                        new_ch = await guild.create_text_channel(
                            name=ch.name,
                            category=ch.category,
                            topic=ch.topic,
                            slowmode_delay=ch.slowmode_delay,
                            nsfw=ch.nsfw,
                            overwrites=ch.overwrites,
                            reason="Anti-Nuke Auto-Recovery",
                        )
                        recovered.append(new_ch.mention)
                    elif isinstance(ch, discord.VoiceChannel):
                        new_ch = await guild.create_voice_channel(
                            name=ch.name,
                            category=ch.category,
                            bitrate=min(ch.bitrate, guild.bitrate_limit),
                            user_limit=ch.user_limit,
                            overwrites=ch.overwrites,
                            reason="Anti-Nuke Auto-Recovery",
                        )
                        recovered.append(f"🔊 {new_ch.name}")
                    elif isinstance(ch, discord.CategoryChannel):
                        new_cat = await guild.create_category(
                            name=ch.name,
                            overwrites=ch.overwrites,
                            reason="Anti-Nuke Auto-Recovery",
                        )
                        recovered.append(f"📁 {new_cat.name}")
                except discord.HTTPException:
                    pass
            return f"Restored **{len(recovered)}** channel(s): {', '.join(recovered)}" if recovered else ""

        if category == "Role Deletion":
            items = [(r, mids) for ts, r, mids in self._deleted_roles[guild.id] if (now - ts) <= NUKE_WINDOW_SEC + 5]
            self._deleted_roles[guild.id].clear()
            for r, member_ids in items:
                try:
                    new_role = await guild.create_role(
                        name=r.name,
                        permissions=r.permissions,
                        color=r.color,
                        hoist=r.hoist,
                        mentionable=r.mentionable,
                        reason="Anti-Nuke Auto-Recovery",
                    )
                    restored_count = 0
                    for uid in member_ids:
                        if uid == exclude_user_id:
                            continue
                        member = guild.get_member(uid)
                        if member:
                            try:
                                await member.add_roles(new_role, reason="Anti-Nuke Auto-Recovery: Restored deleted role")
                                self._role_members[new_role.id].add(uid)
                                restored_count += 1
                            except discord.HTTPException:
                                pass
                    recovered.append(f"{new_role.mention} ({restored_count} members)")
                except discord.HTTPException:
                    pass
            return f"Restored **{len(recovered)}** role(s): {', '.join(recovered)}" if recovered else ""

        if category == "Mass Ban":
            users = [u for ts, u in self._recent_bans[guild.id] if (now - ts) <= NUKE_WINDOW_SEC + 5]
            self._recent_bans[guild.id].clear()
            for u in users:
                try:
                    await guild.unban(u, reason="Anti-Nuke Auto-Recovery")
                    recovered.append(f"<@{u.id}>")
                except discord.HTTPException:
                    pass
            return f"Unbanned **{len(recovered)}** user(s): {', '.join(recovered)}" if recovered else ""

        return ""

    @commands.Cog.listener()
    async def on_guild_channel_delete(self, channel: discord.abc.GuildChannel) -> None:
        self._deleted_channels[channel.guild.id].append((time.monotonic(), channel))
        await self._check_nuke_rate(channel.guild, discord.AuditLogAction.channel_delete, channel.id, "Channel Deletion", NUKE_CHANNEL_LIMIT)

    @commands.Cog.listener()
    async def on_guild_role_delete(self, role: discord.Role) -> None:
        member_ids = self._role_members.pop(role.id, set()) | {m.id for m in role.members}
        self._deleted_roles[role.guild.id].append((time.monotonic(), role, member_ids))
        await self._check_nuke_rate(role.guild, discord.AuditLogAction.role_delete, role.id, "Role Deletion", NUKE_ROLE_LIMIT)

    @commands.Cog.listener()
    async def on_member_ban(self, guild: discord.Guild, user: discord.User | discord.Member) -> None:
        self._recent_bans[guild.id].append((time.monotonic(), user))
        await self._check_nuke_rate(guild, discord.AuditLogAction.ban, user.id, "Mass Ban", NUKE_MOD_LIMIT)

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member) -> None:
        await self._check_nuke_rate(member.guild, discord.AuditLogAction.kick, member.id, "Mass Kick", NUKE_MOD_LIMIT)

    @app_commands.command(name="automod", description="Open the interactive Auto-Mod filter & settings panel.")
    @app_commands.describe(enabled="Optional quick toggle (True = ON, False = OFF)")
    @app_commands.guild_only()
    async def automod(self, interaction: discord.Interaction, enabled: bool | None = None) -> None:
        if not interaction.guild:
            return
        if enabled is not None:
            await update_guild_setting(interaction.guild.id, "automod_enabled", int(enabled))
        settings = await get_guild_settings(interaction.guild.id)
        await interaction.response.send_message(
            embed=_build_automod_embed(interaction.guild, settings),
            view=AutoModFilterView(interaction.guild, settings),
            ephemeral=True,
        )

    @commands.command(name="automod", aliases=["am"])
    @commands.guild_only()
    async def prefix_automod(self, ctx: commands.Context) -> None:
        if not await check_prefix_mod_access(ctx) or not ctx.guild:
            return
        settings = await get_guild_settings(ctx.guild.id)
        await ctx.reply(
            embed=_build_automod_embed(ctx.guild, settings),
            view=AutoModFilterView(ctx.guild, settings),
            mention_author=False,
        )

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or not message.guild or not isinstance(message.author, discord.Member):
            return

        # Skip auto-mod for moderators
        if message.author.guild_permissions.manage_messages:
            return

        settings = await get_guild_settings(message.guild.id)
        if not settings.get("automod_enabled", 1):
            return

        # 1. Discord invite blocker
        if settings.get("automod_invite_filter", 1) and INVITE_RE.search(message.content):
            snippet = (message.content or "[No text]")[:350]
            try:
                await message.delete()
                await message.channel.send(
                    f"🛡️ {message.author.mention}, posting Discord invite links is not allowed here.",
                    delete_after=5,
                )
                log_embed = make_embed(
                    "🛡️ Auto-Mod Triggered — Invite Blocked",
                    pad_lines(
                        "**Reason:** Unauthorized Discord invite link",
                        f"**User:** {message.author.mention} (`{message.author}` • `{message.author.id}`)",
                        f"**Channel:** {message.channel.mention}",
                        f"**Message:**\n```{snippet}```",
                    ),
                    discord.Color.orange(),
                )
                await send_mod_log(message.guild, log_embed)
                if settings.get("automod_dm_alerts", 1):
                    await send_owner_dm(self.bot, log_embed)
            except discord.Forbidden:
                pass
            return

        # 2. Rapid spam -> purge & quarantine (never ban)
        now = time.monotonic()
        spam_limit = max(2, int(settings.get("automod_spam_limit", SPAM_LIMIT)))
        spam_win = max(1, int(settings.get("automod_spam_window", int(SPAM_WINDOW_SEC))))
        if settings.get("automod_spam_filter", 1):
            bucket = self._msg_times[(message.guild.id, message.author.id)]
            bucket.append((now, message.content or "[Attachment / Embed]"))
            recent_msgs = [(ts, txt) for ts, txt in bucket if (now - ts) <= spam_win]
            if len(recent_msgs) >= spam_limit:
                bucket.clear()
                sample = recent_msgs[-1][1]
                await self._quarantine_spammers(
                    message.guild,
                    message.channel,
                    [message.author],
                    f"Rapid message spam ({len(recent_msgs)} messages in {spam_win}s)",
                    spam_samples=[(message.author, sample)],
                    dm_alerts=bool(settings.get("automod_dm_alerts", 1)),
                )
                return

        # 3. Cross-account identical message spam -> purge & quarantine
        if settings.get("automod_cross_spam_filter", 1):
            cross_accounts = max(2, int(settings.get("automod_cross_spam_accounts", 2)))
            cross_win = max(3, int(settings.get("automod_cross_spam_window", int(CROSS_SPAM_WINDOW_SEC))))
            norm = " ".join(message.content.lower().split())
            if len(norm) >= 6:
                dup_bucket = self._dup_msgs[(message.guild.id, norm)]
                dup_bucket.append((now, message.author.id, message.content))
                recent = [(ts, uid, raw) for ts, uid, raw in dup_bucket if (now - ts) <= cross_win]
                unique_uids = {uid for _, uid, _ in recent}
                if len(unique_uids) >= cross_accounts:
                    dup_bucket.clear()
                    offenders = [
                        m for uid in unique_uids
                        if (m := message.guild.get_member(uid)) is not None and not m.guild_permissions.manage_messages
                    ]
                    if offenders:
                        msg_by_uid: dict[int, str] = {}
                        for _, uid, raw in recent:
                            msg_by_uid.setdefault(uid, raw)
                        samples = [(m, msg_by_uid.get(m.id, message.content)) for m in offenders]
                        await self._quarantine_spammers(
                            message.guild,
                            message.channel,
                            offenders,
                            f"Coordinated multi-account spam ({len(offenders)} accounts within {cross_win}s)",
                            spam_samples=samples,
                            dm_alerts=bool(settings.get("automod_dm_alerts", 1)),
                        )

    async def _quarantine_spammers(
        self,
        guild: discord.Guild,
        channel: discord.abc.Messageable,
        members: list[discord.Member],
        reason: str,
        *,
        spam_samples: list[tuple[discord.Member, str]] | None = None,
        dm_alerts: bool = True,
    ) -> None:
        """Delete spam messages and quarantine offending accounts (never ban)."""
        offender_ids = {m.id for m in members}
        if isinstance(channel, PURGEABLE_CHANNEL_TYPES):
            try:
                await channel.purge(limit=30, check=lambda m: m.author.id in offender_ids)
            except discord.Forbidden:
                pass

        bot_actor = self.bot.user or members[0]
        for member in members:
            await self._apply_quarantine(member, reason, bot_actor)

        mentions = ", ".join(m.mention for m in members)
        account_lines = "\n".join(f"• {m.mention} — `{m}` (`{m.id}`)" for m in members)
        sample_text = ""
        if spam_samples:
            sample_preview = (spam_samples[0][1] or "[No text]")[:400]
            sample_text = f"\n\n**Spammed Message:**\n```{sample_preview}```"

        try:
            await channel.send(
                embed=make_embed(
                    "☣️  Auto-Mod Triggered — Accounts Quarantined",
                    pad_lines(
                        f"**Reason:** {reason}",
                        f"**Accounts:** {mentions}{sample_text}",
                    ),
                    discord.Color.red(),
                ),
                delete_after=12,
            )
        except discord.HTTPException:
            pass

        ch_mention = channel.mention if hasattr(channel, "mention") else f"#{channel}"
        alert_embed = make_embed(
            "🚨  Auto-Mod Triggered — Spam Quarantine",
            pad_lines(
                f"**Server:** {guild.name} (`{guild.id}`)",
                f"**Channel:** {ch_mention}",
                f"**Trigger Reason:** {reason}",
                f"**Offending Accounts ({len(members)}):**\n{account_lines}",
                f"**Action Taken:** Messages purged & accounts quarantined{sample_text}",
            ),
            discord.Color.red(),
        )
        alert_embed.timestamp = discord.utils.utcnow()
        await send_mod_log(guild, alert_embed)
        if dm_alerts:
            await send_owner_dm(self.bot, alert_embed)

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        if member.bot:
            return
        settings = await get_guild_settings(member.guild.id)
        if not settings.get("automod_enabled", 1):
            return

        now = time.monotonic()
        joins = self._recent_joins[member.guild.id]
        joins.append((now, member))
        burst = [m for ts, m in joins if (now - ts) <= RAID_BURST_WINDOW_SEC]
        if len(burst) >= RAID_BURST_LIMIT:
            joins.clear()
            bot_actor = self.bot.user or member
            quarantined: list[str] = []
            for m in burst:
                ok, _ = await self._apply_quarantine(
                    m,
                    f"Join-burst raid detection ({RAID_BURST_LIMIT}+ joins in {int(RAID_BURST_WINDOW_SEC)}s)",
                    bot_actor,
                )
                if ok:
                    quarantined.append(f"{m.mention} (`{m.id}`)")

            if quarantined:
                raid_embed = make_embed(
                    "🚨 Raid Burst — Accounts Quarantined",
                    f"Detected **{len(burst)} joins** within **{int(RAID_BURST_WINDOW_SEC)}s** and quarantined:\n"
                    + "\n".join(f"• {q}" for q in quarantined),
                    discord.Color.red(),
                )
                await send_mod_log(member.guild, raid_embed)
                if settings.get("automod_dm_alerts", 1):
                    await send_owner_dm(self.bot, raid_embed)

    @commands.Cog.listener()
    async def on_message_delete(self, message: discord.Message) -> None:
        if message.author.bot or not message.guild:
            return
        content = message.content[:900] if message.content else "*[No text content]*"
        embed = make_embed("Message Deleted", color=discord.Color.dark_grey())
        embed.add_field(name="Author", value=f"{message.author.mention} (`{message.author.id}`)", inline=True)
        embed.add_field(name="Channel", value=message.channel.mention, inline=True)
        embed.add_field(name="Content", value=content, inline=False)
        await send_mod_log(message.guild, embed)

    @commands.Cog.listener()
    async def on_message_edit(self, before: discord.Message, after: discord.Message) -> None:
        if before.author.bot or not before.guild or before.content == after.content:
            return
        embed = make_embed("Message Edited", color=discord.Color.blue())
        embed.add_field(name="Author", value=before.author.mention, inline=True)
        embed.add_field(name="Channel", value=before.channel.mention, inline=True)
        embed.add_field(name="Before", value=(before.content or "*empty*")[:500], inline=False)
        embed.add_field(name="After", value=(after.content or "*empty*")[:500], inline=False)
        await send_mod_log(before.guild, embed)

    async def _run_server_ask(self, guild: discord.Guild, question: str) -> str:
        settings = await get_guild_settings(guild.id)
        harmful_ids = await get_harmful_roles(guild.id)
        whitelist_ids = await get_harmful_whitelist(guild.id)
        snapshot = _build_server_audit_context(guild, settings, harmful_ids, whitelist_ids)

        system_prompt = (
            "You are Evermore's Server Security & Structure Analyst. Answer the admin's question accurately "
            "using ONLY the provided live server snapshot. Highlight security risks clearly if asked. "
            "Be concise, structured with bullet points, and accurate."
        )
        answer = await generate_custom_ai(
            system_prompt,
            f"Server Snapshot:\n{snapshot}\n\nQuestion: {question}",
        )
        return answer or "AI analysis is temporarily unavailable—please try again in a moment."

    @app_commands.command(name="ask", description="Ask Evermore to analyze your server's roles, permissions, or security.")
    @app_commands.describe(question="What do you want to know about your server's roles, permissions, or channels?")
    @app_commands.guild_only()
    async def ask_server(self, interaction: discord.Interaction, question: str) -> None:
        if not interaction.guild:
            return
        await interaction.response.defer(ephemeral=True)
        answer = await self._run_server_ask(interaction.guild, question)
        embed = make_embed("🔎 Server Analysis", answer[:4000], discord.Color.teal())
        embed.set_footer(text=f"Asked by {interaction.user.name}", icon_url=interaction.user.display_avatar.url)
        embed.timestamp = discord.utils.utcnow()
        await interaction.followup.send(embed=embed, ephemeral=True)

    @commands.command(name="ask", aliases=["audit"])
    @commands.guild_only()
    async def prefix_ask(self, ctx: commands.Context, *, question: str) -> None:
        if not await check_prefix_mod_access(ctx) or not ctx.guild:
            return
        async with ctx.typing():
            answer = await self._run_server_ask(ctx.guild, question)
        embed = make_embed("🔎 Server Analysis", answer[:4000], discord.Color.teal())
        embed.set_footer(text=f"Asked by {ctx.author.name}", icon_url=ctx.author.display_avatar.url)
        embed.timestamp = discord.utils.utcnow()
        await ctx.reply(embed=embed, mention_author=False)

    @commands.command(name="set_prefix", aliases=["prefix"])
    @commands.guild_only()
    async def prefix_set_prefix(self, ctx: commands.Context, prefix: str) -> None:
        if not ctx.guild or not isinstance(ctx.author, discord.Member):
            return
        if ctx.author.id != ctx.guild.owner_id and not any(r.id == PREFIX_ROLE_ID for r in ctx.author.roles):
            await ctx.reply("You are ineligible to use this command.", delete_after=8)
            return
        cleaned = prefix.strip()
        if not cleaned or len(cleaned) > 3 or any(ch.isalnum() or ch.isspace() for ch in cleaned):
            await ctx.reply("Please enter **1–3 special characters** only (e.g., `?`, `.`, `$`, `!`, `~`, `-`).", delete_after=8)
            return
        await update_guild_setting(ctx.guild.id, "command_prefix", cleaned)
        await ctx.reply(embed=make_embed("⚙️ Prefix Updated", f"Server prefix has been changed to **`{cleaned}`**.", discord.Color.green()), mention_author=False)

    @commands.command(name="quarantine", aliases=["q"])
    @commands.guild_only()
    async def prefix_quarantine(self, ctx: commands.Context, member: discord.Member, *, reason: str = "No reason provided") -> None:
        if not await check_prefix_mod_access(ctx) or not ctx.guild or not isinstance(ctx.author, discord.Member):
            return
        if err := can_moderate(ctx.author, member):
            await ctx.reply(err, delete_after=8)
            return
        ok, info = await self._apply_quarantine(member, reason, ctx.author)
        if not ok:
            await ctx.reply(info, delete_after=8)
            return
        embed = make_embed("☣️ Member Quarantined", info, discord.Color.red())
        embed.add_field(name="Target", value=member.mention, inline=True)
        embed.add_field(name="Moderator", value=ctx.author.mention, inline=True)
        embed.add_field(name="Reason", value=reason, inline=False)
        await ctx.reply(embed=embed, mention_author=False)
        await send_mod_log(ctx.guild, embed)
        await send_owner_dm(self.bot, embed)

    @commands.command(name="unquarantine", aliases=["uq"])
    @commands.guild_only()
    async def prefix_unquarantine(self, ctx: commands.Context, member: discord.Member, *, reason: str = "Quarantine lifted") -> None:
        if not await check_prefix_mod_access(ctx) or not ctx.guild:
            return
        q_role = await self._get_quarantine_role(ctx.guild)
        saved_ids = await pop_quarantine(ctx.guild.id, member.id)
        if saved_ids is None and (not q_role or q_role not in member.roles):
            await ctx.reply(f"{member.mention} is not currently quarantined.", delete_after=6)
            return
        restored = 0
        if q_role and q_role in member.roles:
            await member.remove_roles(q_role, reason=f"Unquarantined by {ctx.author}: {reason}")
        if saved_ids:
            roles_to_add = [r for rid in saved_ids if (r := ctx.guild.get_role(rid)) and r < ctx.guild.me.top_role and not r.managed]
            if roles_to_add:
                await member.add_roles(*roles_to_add, reason=f"Unquarantined by {ctx.author}: {reason}")
                restored = len(roles_to_add)
        embed = make_embed("✅ Member Unquarantined", f"Removed quarantine and restored **{restored}** previous roles.", discord.Color.green())
        embed.add_field(name="Target", value=member.mention, inline=True)
        embed.add_field(name="Moderator", value=ctx.author.mention, inline=True)
        embed.add_field(name="Reason", value=reason, inline=False)
        await ctx.reply(embed=embed, mention_author=False)
        await send_mod_log(ctx.guild, embed)
        await send_owner_dm(self.bot, embed)

    @commands.command(name="unquarantine_all", aliases=["uqall", "unquarantineall"])
    @commands.guild_only()
    async def prefix_unquarantine_all(self, ctx: commands.Context, *, reason: str = "Mass quarantine lifted") -> None:
        if not await check_prefix_mod_access(ctx) or not ctx.guild:
            return
        ok, res = await self._unquarantine_all_impl(ctx.guild, ctx.author, reason, ctx.channel)
        if not ok:
            await ctx.reply(str(res), delete_after=8, mention_author=False)
            return
        await ctx.reply(embed=res, mention_author=False)  # type: ignore[arg-type]


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Security(bot))
