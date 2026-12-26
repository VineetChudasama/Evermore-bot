"""Temp Voice Channel creator, auto-panel in VC chat, and interactive VC controls."""

import asyncio
import discord
from discord import app_commands
from discord.ext import commands
from utils.db import (
    add_temp_vc_hub,
    clear_temp_vc_hubs,
    delete_temp_vc,
    get_guild_settings,
    get_temp_vc,
    get_temp_vc_hubs,
    remove_temp_vc_hub,
    save_temp_vc,
    update_temp_vc_owner,
)
from utils.helpers import check_mod_access, check_prefix_mod_access, make_embed, pad_lines

DEMO_PANEL_ROLE_ID = 1452268840544243742

BUTTON_GUIDE = (
    "<:1rename:1581659134493720576> **Name** — Rename this voice channel\n\n"
    "<:1limit:1581659056269959178> **Limit** — Set max members (`0` = unlimited)\n\n"
    "<:1lock:1581658968864985200> **Lock** — Lock or unlock joining for `@everyone`\n\n"
    "<:1hide:1581658855279038464> **Hide** — Hide or show this VC from `@everyone`\n\n"
    "<:1chat:1581658769769758730> **Chat** — Lock or unlock text chat in this VC\n\n"
    "<:1trust:1581658675414565045> **Trust** — Allow a member even when locked/hidden\n\n"
    "<:1untrust:1581658574260670656> **Untrust** — Remove trust access from a trusted member\n\n"
    "<:1block:1581659385820876820> **Block** — Block & disconnect a member from VC\n\n"
    "<:1unblock:1581659306594406470> **Unblock** — Remove block for a member\n\n"
    "<:1kick:1581659242274889859> **Kick** — Disconnect a member from this VC\n\n"
    "<:1invite:1581658490768720133> **Invite** — Send a VC invite link to a member\n\n"
    "<:1region:1581658402835275847> **Region** — Switch VC voice server region\n\n"
    "<:bluecrown:1580113392826458153> **Claim** — Claim VC if creator left\n\n"
    "<:1transfer:1581658066200428705> **Transfer** — Give VC ownership to another member\n\n"
    "<:1delete:1581657979197989075> **Delete** — Delete this voice channel"
)


def _build_vc_panel_embed(channel: discord.VoiceChannel, owner_id: int) -> discord.Embed:
    """Build a clean, spacious VC interface embed."""
    default_ow = channel.overwrites_for(channel.guild.default_role)
    locked = default_ow.connect is False
    hidden = default_ow.view_channel is False
    chat_locked = default_ow.send_messages is False
    limit_text = f"`{channel.user_limit}`" if channel.user_limit > 0 else "`Unlimited`"

    embed = make_embed(
        f"🎙️  Evermore VC Interface  •  {channel.name}",
        pad_lines(
            "This **interface** can be used to manage your voice channel.",
            f"👑 **Owner:** <@{owner_id}>\n"
            f"👥 **Limit:** {limit_text}   •   🔒 **Join:** {'Locked' if locked else 'Open'}\n"
            f"👁️ **Visibility:** {'Hidden' if hidden else 'Visible'}   •   💬 **Chat:** {'Locked' if chat_locked else 'Open'}",
            "<:1rename:1581659134493720576> `NAME`   <:1limit:1581659056269959178> `LIMIT`   <:1lock:1581658968864985200> `LOCK`   <:1hide:1581658855279038464> `HIDE`\n\n"
            "<:1chat:1581658769769758730> `CHAT`   <:1trust:1581658675414565045> `TRUST`   <:1untrust:1581658574260670656> `UNTRUST`   <:1block:1581659385820876820> `BLOCK`\n\n"
            "<:1unblock:1581659306594406470> `UNBLOCK`   <:1kick:1581659242274889859> `KICK`   <:1invite:1581658490768720133> `INVITE`   <:1region:1581658402835275847> `REGION`\n\n"
            "<:bluecrown:1580113392826458153> `CLAIM`   <:1transfer:1581658066200428705> `TRANSFER`   <:1delete:1581657979197989075> `DELETE`",
            "**Press the buttons below to use the interface**",
        ),
        discord.Color.red(),
    )
    embed.set_footer(text="Only the VC creator can use these buttons (Claim unlocks if they leave).")
    return embed


def _build_vc_guide_embed() -> discord.Embed:
    """Build the 1-line button guide embed sent below the VC interface."""
    return make_embed("📖  VC Button Guide", BUTTON_GUIDE, discord.Color.dark_grey())


def _build_demo_vc_panel_embed(author_id: int) -> discord.Embed:
    """Build a demo preview of the Evermore VC interface for any text or voice channel."""
    embed = make_embed(
        "🎙️  Evermore VC Interface  •  Demo VC",
        pad_lines(
            "This **interface** can be used to manage your voice channel.",
            f"👑 **Owner:** <@{author_id}>\n"
            "👥 **Limit:** `Unlimited`   •   🔒 **Join:** Open\n"
            "👁️ **Visibility:** Visible   •   💬 **Chat:** Open",
            "<:1rename:1581659134493720576> `NAME`   <:1limit:1581659056269959178> `LIMIT`   <:1lock:1581658968864985200> `LOCK`   <:1hide:1581658855279038464> `HIDE`\n\n"
            "<:1chat:1581658769769758730> `CHAT`   <:1trust:1581658675414565045> `TRUST`   <:1untrust:1581658574260670656> `UNTRUST`   <:1block:1581659385820876820> `BLOCK`\n\n"
            "<:1unblock:1581659306594406470> `UNBLOCK`   <:1kick:1581659242274889859> `KICK`   <:1invite:1581658490768720133> `INVITE`   <:1region:1581658402835275847> `REGION`\n\n"
            "<:bluecrown:1580113392826458153> `CLAIM`   <:1transfer:1581658066200428705> `TRANSFER`   <:1delete:1581657979197989075> `DELETE`",
            "**Press the buttons below to use the interface**",
        ),
        discord.Color.red(),
    )
    embed.set_footer(text="Demo preview — Only the VC creator can use these buttons in a live VC.")
    return embed


async def _resolve_vc_and_owner(
    interaction: discord.Interaction,
    *,
    allow_claim: bool = False,
) -> tuple[discord.VoiceChannel, int] | tuple[None, None]:
    """Verify the interaction is in a VoiceChannel and the user owns it."""
    if not interaction.guild or not isinstance(interaction.channel, discord.VoiceChannel):
        await interaction.response.send_message("This panel can only be used inside a voice channel chat.", ephemeral=True)
        return None, None

    channel = interaction.channel
    rec = await get_temp_vc(channel.id)
    owner_id: int | None = rec["owner_id"] if rec else None

    if owner_id is None and interaction.message and interaction.message.mentions:
        owner_id = interaction.message.mentions[0].id
        await save_temp_vc(channel.id, interaction.guild.id, owner_id, is_auto_created=False)

    if owner_id is None:
        await interaction.response.send_message("Could not determine the creator of this VC.", ephemeral=True)
        return None, None

    if allow_claim:
        return channel, owner_id

    if interaction.user.id != owner_id:
        await interaction.response.send_message(
            f"🔒 Only the VC creator (<@{owner_id}>) can interact with this panel.",
            ephemeral=True,
        )
        return None, None

    return channel, owner_id


async def _grant_in_vc_chat(channel: discord.VoiceChannel, member: discord.Member) -> None:
    """Allow a member currently inside the VC to see, chat, and send media in its chat."""
    ow = channel.overwrites_for(member)
    if ow.connect is False:
        return
    if (
        ow.view_channel is True
        and ow.send_messages is True
        and ow.read_message_history is True
        and ow.attach_files is True
        and ow.embed_links is True
    ):
        return
    ow.view_channel = True
    ow.send_messages = True
    ow.read_message_history = True
    ow.attach_files = True
    ow.embed_links = True
    try:
        await channel.set_permissions(member, overwrite=ow, reason="Present in VC chat access")
    except (discord.Forbidden, discord.HTTPException):
        pass


async def _refresh_panel_message(panel_msg: discord.Message | None, channel: discord.VoiceChannel, owner_id: int) -> None:
    if not panel_msg:
        return
    try:
        await panel_msg.edit(
            content=f"<@{owner_id}> — Manage your VC using the buttons below:",
            embed=_build_vc_panel_embed(channel, owner_id),
            view=TempVCControlView(),
        )
    except discord.HTTPException:
        pass


async def _find_and_refresh_panel(channel: discord.VoiceChannel, owner_id: int, bot_id: int | None) -> None:
    """Find the most recent VC control panel in channel chat and refresh its embed."""
    if not bot_id:
        return
    try:
        async for msg in channel.history(limit=20):
            if msg.author.id == bot_id and msg.components and "Manage your VC" in (msg.content or ""):
                await _refresh_panel_message(msg, channel, owner_id)
                break
    except (discord.Forbidden, discord.HTTPException):
        pass


async def _resolve_vc_for_command(
    guild: discord.Guild,
    channel: discord.abc.GuildChannel | discord.Thread | None,
    member: discord.Member,
    *,
    require_temp: bool = True,
    require_owner: bool = True,
) -> tuple[discord.VoiceChannel | None, int | None, str | None]:
    """Resolve the target VoiceChannel and owner for a prefix or slash command."""
    target_vc: discord.VoiceChannel | None = None
    if isinstance(channel, discord.VoiceChannel):
        target_vc = channel
    elif member.voice and isinstance(member.voice.channel, discord.VoiceChannel):
        target_vc = member.voice.channel

    if not target_vc:
        return None, None, "Join a voice channel or run this command inside a VC chat."

    rec = await get_temp_vc(target_vc.id)
    owner_id: int | None = rec["owner_id"] if rec else None

    if require_temp and owner_id is None:
        return None, None, "This is not a managed temporary voice channel."

    if require_owner and owner_id is not None and member.id != owner_id:
        return None, None, f"🔒 Only the VC creator (<@{owner_id}>) can manage this VC."

    return target_vc, owner_id, None


async def _vc_apply_lock(
    channel: discord.VoiceChannel,
    actor: discord.Member,
    lock: bool | None = None,
) -> tuple[bool, str]:
    ow = channel.overwrites_for(channel.guild.default_role)
    locking = (ow.connect is not False) if lock is None else lock
    ow.connect = False if locking else None
    await channel.set_permissions(channel.guild.default_role, overwrite=ow, reason=f"VC lock set by {actor}")
    if locking:
        for m in channel.members:
            if not m.bot:
                await _grant_in_vc_chat(channel, m)
    return locking, ("🔒 VC is now **locked** (`@everyone` cannot join)." if locking else "🔓 VC is now **unlocked**.")


async def _vc_apply_hide(
    channel: discord.VoiceChannel,
    actor: discord.Member,
    hide: bool | None = None,
) -> tuple[bool, str]:
    ow = channel.overwrites_for(channel.guild.default_role)
    hiding = (ow.view_channel is not False) if hide is None else hide
    ow.view_channel = False if hiding else None
    await channel.set_permissions(channel.guild.default_role, overwrite=ow, reason=f"VC visibility set by {actor}")
    if hiding:
        for m in channel.members:
            if not m.bot:
                await _grant_in_vc_chat(channel, m)
    return hiding, ("👁️ VC is now **hidden** from `@everyone`." if hiding else "👁️ VC is now **visible** to `@everyone`.")


async def _vc_apply_chat(
    channel: discord.VoiceChannel,
    actor: discord.Member,
    lock: bool | None = None,
) -> tuple[bool, str]:
    ow = channel.overwrites_for(channel.guild.default_role)
    locking = (ow.send_messages is not False) if lock is None else lock
    ow.send_messages = False if locking else None
    await channel.set_permissions(channel.guild.default_role, overwrite=ow, reason=f"VC chat lock set by {actor}")
    return locking, ("🔇 VC text chat is now **locked**." if locking else "💬 VC text chat is now **open**.")


async def _vc_apply_member_action(
    channel: discord.VoiceChannel,
    owner_id: int,
    actor: discord.Member,
    member: discord.Member,
    action: str,
) -> tuple[bool, str, int]:
    """Apply trust/untrust/block/unblock/kick/invite/transfer. Returns (ok, message, new_owner_id)."""
    if member.id == owner_id and action in ("block", "kick", "transfer"):
        return False, "You cannot target yourself for this action.", owner_id

    if action == "trust":
        ow = channel.overwrites_for(member)
        ow.connect = True
        ow.view_channel = True
        ow.send_messages = True
        ow.read_message_history = True
        ow.attach_files = True
        ow.embed_links = True
        await channel.set_permissions(member, overwrite=ow, reason=f"Trusted by VC owner {actor}")
        return True, f"✅ {member.mention} can now join, view, and chat in {channel.mention} even when locked/hidden.", owner_id

    if action == "untrust":
        await channel.set_permissions(member, overwrite=None, reason=f"Untrusted by VC owner {actor}")
        return True, f"➖ Removed trust permissions for {member.mention}.", owner_id

    if action == "block":
        ow = channel.overwrites_for(member)
        ow.connect = False
        await channel.set_permissions(member, overwrite=ow, reason=f"Blocked by VC owner {actor}")
        if member.voice and member.voice.channel and member.voice.channel.id == channel.id:
            try:
                await member.move_to(None, reason=f"Blocked from VC by {actor}")
            except discord.HTTPException:
                pass
        return True, f"🚫 Blocked {member.mention} from {channel.mention}.", owner_id

    if action == "unblock":
        await channel.set_permissions(member, overwrite=None, reason=f"Unblocked by VC owner {actor}")
        return True, f"🔓 Removed VC restrictions for {member.mention}.", owner_id

    if action == "kick":
        if not member.voice or not member.voice.channel or member.voice.channel.id != channel.id:
            return False, f"{member.mention} is not in {channel.mention}.", owner_id
        await member.move_to(None, reason=f"Kicked from VC by {actor}")
        return True, f"👢 Disconnected {member.mention} from {channel.mention}.", owner_id

    if action == "invite":
        ow = channel.overwrites_for(member)
        ow.connect = True
        ow.view_channel = True
        ow.send_messages = True
        ow.read_message_history = True
        ow.attach_files = True
        ow.embed_links = True
        await channel.set_permissions(member, overwrite=ow, reason=f"Invited by VC owner {actor}")
        try:
            invite = await channel.create_invite(max_age=600, max_uses=5, reason=f"VC invite by {actor}")
            await member.send(
                f"📩 **{actor.display_name}** invited you to join **{channel.name}** in **{channel.guild.name}**:\n{invite.url}"
            )
            return True, f"📩 Sent a VC invite to {member.mention} via DM (and granted them access).", owner_id
        except (discord.Forbidden, discord.HTTPException):
            return True, f"✅ Granted {member.mention} access to {channel.mention} (could not DM them).", owner_id

    if action == "transfer":
        await update_temp_vc_owner(channel.id, member.id)
        return True, f"🔁 Transferred VC ownership to {member.mention}.", member.id

    return False, "Unknown VC action.", owner_id


def _build_vc_status_embed(channel: discord.VoiceChannel, owner_id: int | None) -> discord.Embed:
    """Build a short, scannable status summary embed for a voice channel."""
    default_ow = channel.overwrites_for(channel.guild.default_role)
    locked = default_ow.connect is False
    hidden = default_ow.view_channel is False
    chat_locked = default_ow.send_messages is False
    human_count = sum(1 for m in channel.members if not m.bot)
    limit_str = f"{human_count}/{channel.user_limit}" if channel.user_limit > 0 else f"{human_count}/Unlimited"
    region_str = str(channel.rtc_region).title() if channel.rtc_region else "Auto"

    trusted = [
        target.mention
        for target, ow in channel.overwrites.items()
        if isinstance(target, discord.Member) and target.id != owner_id and not target.bot and ow.connect is True
    ]
    blocked = [
        target.mention
        for target, ow in channel.overwrites.items()
        if isinstance(target, discord.Member) and not target.bot and ow.connect is False
    ]

    lines = [
        f"**Join:** {'🔒 Locked' if locked else '🔓 Open'}   •   **Visibility:** {'👁️ Hidden' if hidden else '👁️ Visible'}",
        f"**Chat:** {'🔇 Locked' if chat_locked else '💬 Open'}   •   **Limit:** `{limit_str}`   •   **Region:** `{region_str}`",
    ]
    if owner_id is not None:
        lines.append(f"**Owner:** <@{owner_id}>")
    if trusted:
        lines.append(f"**Trusted ({len(trusted)}):** {', '.join(trusted[:8])}{' …' if len(trusted) > 8 else ''}")
    if blocked:
        lines.append(f"**Blocked ({len(blocked)}):** {', '.join(blocked[:8])}{' …' if len(blocked) > 8 else ''}")

    return make_embed(
        f"🎙️  VC Status  •  {channel.name}",
        "\n".join(lines),
        discord.Color.red() if (locked or hidden) else discord.Color.blurple(),
    )


class RenameVCModal(discord.ui.Modal, title="Rename Voice Channel"):
    vc_name = discord.ui.TextInput(label="New VC Name", placeholder="e.g. Chill Lounge", max_length=60)

    def __init__(self, channel: discord.VoiceChannel, owner_id: int, panel_msg: discord.Message | None) -> None:
        super().__init__()
        self.channel = channel
        self.owner_id = owner_id
        self.panel_msg = panel_msg
        self.vc_name.default = channel.name[:60]

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Only the VC creator can rename this channel.", ephemeral=True)
            return
        new_name = self.vc_name.value.strip()
        if not new_name:
            await interaction.response.send_message("VC name cannot be empty.", ephemeral=True)
            return
        try:
            await self.channel.edit(name=new_name, reason=f"Renamed by VC owner {interaction.user}")
        except discord.HTTPException as exc:
            await interaction.response.send_message(f"Could not rename VC: `{exc}`", ephemeral=True)
            return
        await _refresh_panel_message(self.panel_msg, self.channel, self.owner_id)
        await interaction.response.send_message(f"✏️ Renamed VC to **{new_name}**.", ephemeral=True)


class LimitVCModal(discord.ui.Modal, title="Set VC Member Limit"):
    limit = discord.ui.TextInput(label="Max Members (0 = Unlimited, 1-99)", placeholder="0", max_length=2)

    def __init__(self, channel: discord.VoiceChannel, owner_id: int, panel_msg: discord.Message | None) -> None:
        super().__init__()
        self.channel = channel
        self.owner_id = owner_id
        self.panel_msg = panel_msg
        self.limit.default = str(channel.user_limit)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Only the VC creator can change the limit.", ephemeral=True)
            return
        try:
            val = int(self.limit.value.strip())
            if not (0 <= val <= 99):
                raise ValueError
        except ValueError:
            await interaction.response.send_message("Enter a number between `0` (unlimited) and `99`.", ephemeral=True)
            return
        try:
            await self.channel.edit(user_limit=val, reason=f"Limit updated by VC owner {interaction.user}")
        except discord.HTTPException as exc:
            await interaction.response.send_message(f"Could not update limit: `{exc}`", ephemeral=True)
            return
        await _refresh_panel_message(self.panel_msg, self.channel, self.owner_id)
        label = "Unlimited" if val == 0 else f"**{val}** members"
        await interaction.response.send_message(f"👥 VC member limit set to {label}.", ephemeral=True)


class VCUserActionView(discord.ui.View):
    """Ephemeral member selector for Trust, Block, Unblock, Kick, Invite, or Transfer."""

    def __init__(
        self,
        action: str,
        channel: discord.VoiceChannel,
        owner_id: int,
        panel_msg: discord.Message | None,
    ) -> None:
        super().__init__(timeout=60)
        self.action = action
        self.channel = channel
        self.owner_id = owner_id
        self.panel_msg = panel_msg

        placeholders = {
            "trust": "Select a member to trust (allow join/view)...",
            "untrust": "Select a trusted member to untrust...",
            "block": "Select a member to block & disconnect...",
            "unblock": "Select a member to unblock...",
            "kick": "Select a VC member to disconnect...",
            "invite": "Select a member to invite via DM...",
            "transfer": "Select a VC member to transfer ownership to...",
        }
        if action in ("kick", "transfer"):
            target_members = [m for m in channel.members if m.id != owner_id][:25]
            options = [
                discord.SelectOption(
                    label=m.display_name[:100],
                    description=f"@{m.name} ({m.id})"[:100],
                    value=str(m.id),
                )
                for m in target_members
            ]
            select: discord.ui.Item = discord.ui.Select(placeholder=placeholders[action], options=options)
        elif action == "untrust":
            trusted_members = [
                target
                for target, ow in channel.overwrites.items()
                if isinstance(target, discord.Member)
                and target.id != owner_id
                and not target.bot
                and ow.connect is True
            ][:25]
            options = [
                discord.SelectOption(
                    label=m.display_name[:100],
                    description=f"@{m.name} ({m.id})"[:100],
                    value=str(m.id),
                )
                for m in trusted_members
            ]
            select = discord.ui.Select(placeholder=placeholders[action], options=options)
        else:
            select = discord.ui.UserSelect(placeholder=placeholders[action], min_values=1, max_values=1)
        select.callback = self._on_select  # type: ignore[attr-defined]
        self.add_item(select)

    async def _on_select(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Only the VC creator can use this.", ephemeral=True)
            return
        selected = interaction.data["values"][0]  # type: ignore[index]
        uid = int(selected)
        member = self.channel.guild.get_member(uid)
        if not member:
            await interaction.response.send_message("Member not found in this server.", ephemeral=True)
            return

        if member.id == self.owner_id and self.action in ("block", "kick", "transfer"):
            await interaction.response.send_message("You cannot target yourself for this action.", ephemeral=True)
            return

        if self.action == "trust":
            ow = self.channel.overwrites_for(member)
            ow.connect = True
            ow.view_channel = True
            ow.send_messages = True
            ow.read_message_history = True
            ow.attach_files = True
            ow.embed_links = True
            await self.channel.set_permissions(member, overwrite=ow, reason=f"Trusted by VC owner {interaction.user}")
            msg = f"✅ {member.mention} can now join, view, and chat in {self.channel.mention} even when locked/hidden."
        elif self.action == "untrust":
            await self.channel.set_permissions(member, overwrite=None, reason=f"Untrusted by VC owner {interaction.user}")
            msg = f"➖ Removed trust permissions for {member.mention}."
        elif self.action == "block":
            ow = self.channel.overwrites_for(member)
            ow.connect = False
            await self.channel.set_permissions(member, overwrite=ow, reason=f"Blocked by VC owner {interaction.user}")
            if member.voice and member.voice.channel and member.voice.channel.id == self.channel.id:
                try:
                    await member.move_to(None, reason=f"Blocked from VC by {interaction.user}")
                except discord.HTTPException:
                    pass
            msg = f"🚫 Blocked {member.mention} from {self.channel.mention}."
        elif self.action == "unblock":
            await self.channel.set_permissions(member, overwrite=None, reason=f"Unblocked by VC owner {interaction.user}")
            msg = f"🔓 Removed VC restrictions for {member.mention}."
        elif self.action == "kick":
            if not member.voice or not member.voice.channel or member.voice.channel.id != self.channel.id:
                await interaction.response.send_message(f"{member.mention} is not in {self.channel.mention}.", ephemeral=True)
                return
            await member.move_to(None, reason=f"Kicked from VC by {interaction.user}")
            msg = f"👢 Disconnected {member.mention} from {self.channel.mention}."
        elif self.action == "invite":
            ow = self.channel.overwrites_for(member)
            ow.connect = True
            ow.view_channel = True
            ow.send_messages = True
            ow.read_message_history = True
            ow.attach_files = True
            ow.embed_links = True
            await self.channel.set_permissions(member, overwrite=ow, reason=f"Invited by VC owner {interaction.user}")
            try:
                invite = await self.channel.create_invite(max_age=600, max_uses=5, reason=f"VC invite by {interaction.user}")
                await member.send(
                    f"📩 **{interaction.user.display_name}** invited you to join **{self.channel.name}** in **{self.channel.guild.name}**:\n{invite.url}"
                )
                msg = f"📩 Sent a VC invite to {member.mention} via DM (and granted them access)."
            except (discord.Forbidden, discord.HTTPException):
                msg = f"✅ Granted {member.mention} access to {self.channel.mention} (could not DM them)."
        elif self.action == "transfer":
            await update_temp_vc_owner(self.channel.id, member.id)
            await _refresh_panel_message(self.panel_msg, self.channel, member.id)
            msg = f"🔁 Transferred VC ownership to {member.mention}."
        else:
            msg = "Done."

        await interaction.response.edit_message(content=msg, view=None)


class VCRegionView(discord.ui.View):
    """Ephemeral dropdown to change VC voice region."""

    REGIONS = [
        ("Automatic", "auto"),
        ("India", "india"),
        ("Singapore", "singapore"),
        ("Japan", "japan"),
        ("Europe (Rotterdam)", "rotterdam"),
        ("US East", "us-east"),
        ("US West", "us-west"),
        ("Sydney", "sydney"),
    ]

    def __init__(self, channel: discord.VoiceChannel, owner_id: int, panel_msg: discord.Message | None) -> None:
        super().__init__(timeout=60)
        self.channel = channel
        self.owner_id = owner_id
        self.panel_msg = panel_msg
        options = [discord.SelectOption(label=label, value=val) for label, val in self.REGIONS]
        select = discord.ui.Select(placeholder="Choose a voice region...", options=options)
        select.callback = self._on_select
        self.add_item(select)

    async def _on_select(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Only the VC creator can change the region.", ephemeral=True)
            return
        val = interaction.data["values"][0]  # type: ignore[index]
        rtc = None if val == "auto" else val
        try:
            await self.channel.edit(rtc_region=rtc, reason=f"Region changed by VC owner {interaction.user}")
        except discord.HTTPException as exc:
            await interaction.response.send_message(f"Could not change region: `{exc}`", ephemeral=True)
            return
        await _refresh_panel_message(self.panel_msg, self.channel, self.owner_id)
        await interaction.response.edit_message(content=f"🌍 VC region set to **{val.title()}**.", view=None)


class TempVCControlView(discord.ui.View):
    """Persistent VC control panel posted inside newly created voice channels."""

    def __init__(self) -> None:
        super().__init__(timeout=None)

    # Row 0: Core Settings (emoji-only grid)
    @discord.ui.button(emoji="<:1rename:1581659134493720576>", style=discord.ButtonStyle.secondary, custom_id="evermore_vc_rename", row=0)
    async def btn_rename(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        channel, owner_id = await _resolve_vc_and_owner(interaction)
        if not channel or not owner_id:
            return
        await interaction.response.send_modal(RenameVCModal(channel, owner_id, interaction.message))

    @discord.ui.button(emoji="<:1limit:1581659056269959178>", style=discord.ButtonStyle.secondary, custom_id="evermore_vc_limit", row=0)
    async def btn_limit(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        channel, owner_id = await _resolve_vc_and_owner(interaction)
        if not channel or not owner_id:
            return
        await interaction.response.send_modal(LimitVCModal(channel, owner_id, interaction.message))

    @discord.ui.button(emoji="<:1lock:1581658968864985200>", style=discord.ButtonStyle.secondary, custom_id="evermore_vc_lock", row=0)
    async def btn_lock(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        channel, owner_id = await _resolve_vc_and_owner(interaction)
        if not channel or not owner_id:
            return
        ow = channel.overwrites_for(channel.guild.default_role)
        locking = ow.connect is not False
        ow.connect = False if locking else None
        await channel.set_permissions(channel.guild.default_role, overwrite=ow, reason=f"VC lock toggled by {interaction.user}")
        if locking:
            for m in channel.members:
                if not m.bot:
                    await _grant_in_vc_chat(channel, m)
        await _refresh_panel_message(interaction.message, channel, owner_id)
        await interaction.response.send_message(
            "🔒 VC is now **locked** (`@everyone` cannot join)." if locking else "🔓 VC is now **unlocked**.",
            ephemeral=True,
        )

    @discord.ui.button(emoji="<:1hide:1581658855279038464>", style=discord.ButtonStyle.secondary, custom_id="evermore_vc_hide", row=0)
    async def btn_hide(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        channel, owner_id = await _resolve_vc_and_owner(interaction)
        if not channel or not owner_id:
            return
        ow = channel.overwrites_for(channel.guild.default_role)
        hiding = ow.view_channel is not False
        ow.view_channel = False if hiding else None
        await channel.set_permissions(channel.guild.default_role, overwrite=ow, reason=f"VC visibility toggled by {interaction.user}")
        if hiding:
            for m in channel.members:
                if not m.bot:
                    await _grant_in_vc_chat(channel, m)
        await _refresh_panel_message(interaction.message, channel, owner_id)
        await interaction.response.send_message(
            "👁️ VC is now **hidden** from `@everyone`." if hiding else "👁️ VC is now **visible** to `@everyone`.",
            ephemeral=True,
        )

    @discord.ui.button(emoji="<:1chat:1581658769769758730>", style=discord.ButtonStyle.secondary, custom_id="evermore_vc_chat", row=0)
    async def btn_chat(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        channel, owner_id = await _resolve_vc_and_owner(interaction)
        if not channel or not owner_id:
            return
        ow = channel.overwrites_for(channel.guild.default_role)
        locking = ow.send_messages is not False
        ow.send_messages = False if locking else None
        await channel.set_permissions(channel.guild.default_role, overwrite=ow, reason=f"VC chat lock toggled by {interaction.user}")
        await _refresh_panel_message(interaction.message, channel, owner_id)
        await interaction.response.send_message(
            "🔇 VC text chat is now **locked**." if locking else "💬 VC text chat is now **open**.",
            ephemeral=True,
        )

    # Row 1: Member Controls
    @discord.ui.button(emoji="<:1trust:1581658675414565045>", style=discord.ButtonStyle.secondary, custom_id="evermore_vc_trust", row=1)
    async def btn_trust(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        channel, owner_id = await _resolve_vc_and_owner(interaction)
        if not channel or not owner_id:
            return
        await interaction.response.send_message(
            "Select a member to trust:",
            view=VCUserActionView("trust", channel, owner_id, interaction.message),
            ephemeral=True,
        )

    @discord.ui.button(emoji="<:1untrust:1581658574260670656>", style=discord.ButtonStyle.secondary, custom_id="evermore_vc_untrust", row=1)
    async def btn_untrust(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        channel, owner_id = await _resolve_vc_and_owner(interaction)
        if not channel or not owner_id:
            return
        has_trusted = any(
            isinstance(target, discord.Member) and target.id != owner_id and not target.bot and ow.connect is True
            for target, ow in channel.overwrites.items()
        )
        if not has_trusted:
            await interaction.response.send_message("You haven't trusted any members in this VC yet.", ephemeral=True)
            return
        await interaction.response.send_message(
            "Select a trusted member to untrust:",
            view=VCUserActionView("untrust", channel, owner_id, interaction.message),
            ephemeral=True,
        )

    @discord.ui.button(emoji="<:1block:1581659385820876820>", style=discord.ButtonStyle.secondary, custom_id="evermore_vc_block", row=1)
    async def btn_block(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        channel, owner_id = await _resolve_vc_and_owner(interaction)
        if not channel or not owner_id:
            return
        await interaction.response.send_message(
            "Select a member to block from this VC:",
            view=VCUserActionView("block", channel, owner_id, interaction.message),
            ephemeral=True,
        )

    @discord.ui.button(emoji="<:1unblock:1581659306594406470>", style=discord.ButtonStyle.secondary, custom_id="evermore_vc_unblock", row=1)
    async def btn_unblock(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        channel, owner_id = await _resolve_vc_and_owner(interaction)
        if not channel or not owner_id:
            return
        await interaction.response.send_message(
            "Select a member to unblock:",
            view=VCUserActionView("unblock", channel, owner_id, interaction.message),
            ephemeral=True,
        )

    @discord.ui.button(emoji="<:1kick:1581659242274889859>", style=discord.ButtonStyle.secondary, custom_id="evermore_vc_kick", row=1)
    async def btn_kick(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        channel, owner_id = await _resolve_vc_and_owner(interaction)
        if not channel or not owner_id:
            return
        if not any(m.id != owner_id for m in channel.members):
            await interaction.response.send_message("There are no other members in this VC to kick.", ephemeral=True)
            return
        await interaction.response.send_message(
            "Select a member currently in this VC to disconnect:",
            view=VCUserActionView("kick", channel, owner_id, interaction.message),
            ephemeral=True,
        )

    # Row 2: Invite, Region, Ownership & Delete
    @discord.ui.button(emoji="<:1invite:1581658490768720133>", style=discord.ButtonStyle.secondary, custom_id="evermore_vc_invite", row=2)
    async def btn_invite(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        channel, owner_id = await _resolve_vc_and_owner(interaction)
        if not channel or not owner_id:
            return
        await interaction.response.send_message(
            "Select a member to invite:",
            view=VCUserActionView("invite", channel, owner_id, interaction.message),
            ephemeral=True,
        )

    # Row 2: Region, Ownership & Delete
    @discord.ui.button(emoji="<:1region:1581658402835275847>", style=discord.ButtonStyle.secondary, custom_id="evermore_vc_region", row=2)
    async def btn_region(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        channel, owner_id = await _resolve_vc_and_owner(interaction)
        if not channel or not owner_id:
            return
        await interaction.response.send_message(
            "Select a voice region:",
            view=VCRegionView(channel, owner_id, interaction.message),
            ephemeral=True,
        )

    @discord.ui.button(emoji="<:bluecrown:1580113392826458153>", style=discord.ButtonStyle.secondary, custom_id="evermore_vc_claim", row=2)
    async def btn_claim(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        channel, owner_id = await _resolve_vc_and_owner(interaction, allow_claim=True)
        if not channel or not owner_id:
            return
        if interaction.user.id == owner_id:
            await interaction.response.send_message("You already own this VC!", ephemeral=True)
            return
        if any(m.id == owner_id for m in channel.members):
            await interaction.response.send_message(
                f"Cannot claim: the creator (<@{owner_id}>) is still in this VC.",
                ephemeral=True,
            )
            return
        if not any(m.id == interaction.user.id for m in channel.members):
            await interaction.response.send_message("Join the VC first to claim ownership.", ephemeral=True)
            return
        await update_temp_vc_owner(channel.id, interaction.user.id)
        await _refresh_panel_message(interaction.message, channel, interaction.user.id)
        await interaction.response.send_message(f"👑 You are now the owner of {channel.mention}!", ephemeral=True)

    @discord.ui.button(emoji="<:1transfer:1581658066200428705>", style=discord.ButtonStyle.secondary, custom_id="evermore_vc_transfer", row=2)
    async def btn_transfer(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        channel, owner_id = await _resolve_vc_and_owner(interaction)
        if not channel or not owner_id:
            return
        if not any(m.id != owner_id for m in channel.members):
            await interaction.response.send_message("There are no other members in this VC to transfer ownership to.", ephemeral=True)
            return
        await interaction.response.send_message(
            "Select a member currently in this VC to transfer ownership to:",
            view=VCUserActionView("transfer", channel, owner_id, interaction.message),
            ephemeral=True,
        )

    @discord.ui.button(emoji="<:1delete:1581657979197989075>", style=discord.ButtonStyle.secondary, custom_id="evermore_vc_delete", row=2)
    async def btn_delete(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        channel, owner_id = await _resolve_vc_and_owner(interaction)
        if not channel or not owner_id:
            return
        await interaction.response.send_message("🗑️ Deleting voice channel...", ephemeral=True)
        await delete_temp_vc(channel.id)
        try:
            await channel.delete(reason=f"Deleted via VC panel by {interaction.user}")
        except discord.HTTPException:
            pass


class Voice(commands.Cog):
    """Temp VC Join-to-Create and automatic VC chat control panels."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self._evermore_created: set[int] = set()
        self._creating_users: set[int] = set()

    async def _post_vc_panel(self, channel: discord.VoiceChannel, owner: discord.Member | discord.User) -> None:
        try:
            await channel.send(
                content=f"{owner.mention} — Manage your VC using the buttons below:",
                embed=_build_vc_panel_embed(channel, owner.id),
                view=TempVCControlView(),
            )
            await channel.send(embed=_build_vc_guide_embed())
        except (discord.Forbidden, discord.HTTPException) as exc:
            print(f"[TempVC Panel Error] guild={channel.guild.id} channel={channel.id}: {exc}")

    @commands.Cog.listener()
    async def on_guild_channel_create(self, channel: discord.abc.GuildChannel) -> None:
        if not isinstance(channel, discord.VoiceChannel):
            return
        # Small delay so Evermore's own Join-to-Create or external bots (like TempVoice) finish moving the creator in
        await asyncio.sleep(1.5)
        if channel.id in self._evermore_created:
            return

        if channel.id in await get_temp_vc_hubs(channel.guild.id):
            return

        owner: discord.Member | discord.User | None = None
        human_members = [m for m in channel.members if not m.bot]
        if human_members:
            owner = human_members[0]
        else:
            try:
                async for entry in channel.guild.audit_logs(limit=5, action=discord.AuditLogAction.channel_create):
                    if entry.target and entry.target.id == channel.id and entry.user and not entry.user.bot:
                        owner = entry.user
                        break
            except (discord.Forbidden, discord.HTTPException):
                pass

        if owner is None:
            for target, ow in channel.overwrites.items():
                if isinstance(target, discord.Member) and not target.bot and (ow.manage_channels or ow.connect):
                    owner = target
                    break

        if owner is None:
            return

        await save_temp_vc(channel.id, channel.guild.id, owner.id, is_auto_created=False)
        await self._post_vc_panel(channel, owner)

    @commands.Cog.listener()
    async def on_guild_channel_delete(self, channel: discord.abc.GuildChannel) -> None:
        if isinstance(channel, discord.VoiceChannel):
            self._evermore_created.discard(channel.id)
            await delete_temp_vc(channel.id)

    @commands.Cog.listener()
    async def on_voice_state_update(
        self,
        member: discord.Member,
        before: discord.VoiceState,
        after: discord.VoiceState,
    ) -> None:
        # Auto-delete empty Evermore-created temp VCs (including when the bot itself leaves),
        # or clear temporary in-VC chat access when a human leaves.
        if before.channel and isinstance(before.channel, discord.VoiceChannel) and before.channel != after.channel:
            rec = await get_temp_vc(before.channel.id)
            if rec and rec.get("is_auto_created"):
                has_humans = any(not m.bot for m in before.channel.members)
                bot_still_inside = bool(before.channel.guild.me and before.channel.guild.me in before.channel.members)
                if not has_humans and not bot_still_inside:
                    await delete_temp_vc(before.channel.id)
                    try:
                        await before.channel.delete(reason="Temp VC is empty")
                    except (discord.Forbidden, discord.HTTPException):
                        pass
                    if member.bot:
                        return
            if not member.bot:
                ow = before.channel.overwrites_for(member)
                is_owner = rec is not None and rec.get("owner_id") == member.id
                if not is_owner and ow.connect is None:
                    try:
                        await before.channel.set_permissions(member, overwrite=None, reason="Left VC chat access cleanup")
                    except (discord.Forbidden, discord.HTTPException):
                        pass

        if member.bot:
            return

        # Join-to-Create trigger & grant VC chat access to members inside any VC
        if after.channel and isinstance(after.channel, discord.VoiceChannel) and after.channel != before.channel:
            hub_ids = await get_temp_vc_hubs(member.guild.id)
            if after.channel.id in hub_ids:
                if member.id not in self._creating_users:
                    self._creating_users.add(member.id)
                    try:
                        overwrites = dict(after.channel.overwrites)
                        ow = overwrites.get(member, discord.PermissionOverwrite())
                        ow.connect = True
                        ow.view_channel = True
                        ow.send_messages = True
                        ow.read_message_history = True
                        ow.attach_files = True
                        ow.embed_links = True
                        overwrites[member] = ow
                        if member.guild.me:
                            bot_ow = overwrites.get(member.guild.me, discord.PermissionOverwrite())
                            bot_ow.view_channel = True
                            bot_ow.connect = True
                            bot_ow.manage_channels = True
                            bot_ow.move_members = True
                            bot_ow.send_messages = True
                            bot_ow.embed_links = True
                            overwrites[member.guild.me] = bot_ow

                        if after.channel.category:
                            new_vc = await after.channel.category.create_voice_channel(
                                name=f"🔊 {member.display_name}'s VC",
                                overwrites=overwrites,
                                reason=f"Temp VC created for {member}",
                            )
                        else:
                            new_vc = await member.guild.create_voice_channel(
                                name=f"🔊 {member.display_name}'s VC",
                                overwrites=overwrites,
                                reason=f"Temp VC created for {member}",
                            )
                        self._evermore_created.add(new_vc.id)
                        await save_temp_vc(new_vc.id, member.guild.id, member.id, is_auto_created=True)
                        await member.move_to(new_vc, reason="Moved to newly created Temp VC")
                        await self._post_vc_panel(new_vc, member)
                    except (discord.Forbidden, discord.HTTPException):
                        pass
                    finally:
                        self._creating_users.discard(member.id)
            else:
                await _grant_in_vc_chat(after.channel, member)

    @staticmethod
    def _format_hub_list(guild: discord.Guild, hub_ids: list[int]) -> str:
        if not hub_ids:
            return "*None configured.*"
        lines = []
        for cid in hub_ids:
            ch = guild.get_channel(cid)
            lines.append(f"• {ch.mention if ch else f'<#{cid}>'}")
        return "\n".join(lines)

    @app_commands.command(name="setup_tempvc", description="Add, remove, list, or clear 'Create your VC' voice channels.")
    @app_commands.describe(
        channel="Voice channel to add or remove as a Join-to-Create hub",
        action="Action to perform (defaults to Add when a channel is provided, or List when omitted)",
    )
    @app_commands.choices(action=[
        app_commands.Choice(name="Add Channel", value="add"),
        app_commands.Choice(name="Remove Channel", value="remove"),
        app_commands.Choice(name="List Channels", value="list"),
        app_commands.Choice(name="Clear All", value="clear"),
    ])
    @app_commands.guild_only()
    async def setup_tempvc(
        self,
        interaction: discord.Interaction,
        channel: discord.VoiceChannel | None = None,
        action: app_commands.Choice[str] | None = None,
    ) -> None:
        if not await check_mod_access(interaction) or not interaction.guild:
            return
        act = action.value if action else ("add" if channel else "list")

        if act == "clear":
            await clear_temp_vc_hubs(interaction.guild.id)
            embed = make_embed(
                "🎙️ Temp VC Hubs Cleared",
                "All Join-to-Create Temp VC channels have been removed (panels still post on newly created VCs).",
                discord.Color.orange(),
            )
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        if act == "remove":
            if not channel:
                await interaction.response.send_message("Please select a voice channel to remove.", ephemeral=True)
                return
            await remove_temp_vc_hub(interaction.guild.id, channel.id)
            hubs = await get_temp_vc_hubs(interaction.guild.id)
            embed = make_embed(
                "🎙️ Temp VC Hub Removed",
                f"Removed {channel.mention}.\n\n**Active Temp VC Hubs:**\n{self._format_hub_list(interaction.guild, hubs)}",
                discord.Color.orange(),
            )
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        if act == "add" and channel:
            await add_temp_vc_hub(interaction.guild.id, channel.id)
            hubs = await get_temp_vc_hubs(interaction.guild.id)
            embed = make_embed(
                "🎙️ Temp VC Hub Added",
                f"Joining {channel.mention} will now create a personal VC with the control panel!\n\n"
                f"**Active Temp VC Hubs ({len(hubs)}):**\n{self._format_hub_list(interaction.guild, hubs)}",
                discord.Color.green(),
            )
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        hubs = await get_temp_vc_hubs(interaction.guild.id)
        embed = make_embed(
            "🎙️ Temp VC Hubs",
            f"**Active Temp VC Hubs ({len(hubs)}):**\n{self._format_hub_list(interaction.guild, hubs)}\n\n"
            "Use `/setup_tempvc channel:<vc>` to add more channels, or `action:Remove Channel` / `action:Clear All`.",
            discord.Color.blurple(),
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @commands.command(name="setup_tempvc", aliases=["setuptempvc"])
    @commands.guild_only()
    async def prefix_setup_tempvc(
        self,
        ctx: commands.Context,
        channel: discord.VoiceChannel | None = None,
        mode: str | None = None,
    ) -> None:
        if not await check_prefix_mod_access(ctx) or not ctx.guild:
            return
        if channel is None and mode is None:
            # Check if user typed `.setup_tempvc clear`
            raw_parts = ctx.message.content.split()
            if len(raw_parts) > 1 and raw_parts[1].lower() in ("clear", "reset", "off"):
                await clear_temp_vc_hubs(ctx.guild.id)
                await ctx.reply(
                    embed=make_embed("🎙️ Temp VC Hubs Cleared", "All Join-to-Create Temp VC channels have been cleared.", discord.Color.orange()),
                    mention_author=False,
                )
                return
            hubs = await get_temp_vc_hubs(ctx.guild.id)
            await ctx.reply(
                embed=make_embed(
                    "🎙️ Temp VC Hubs",
                    f"**Active Temp VC Hubs ({len(hubs)}):**\n{self._format_hub_list(ctx.guild, hubs)}\n\n"
                    "Use `.setup_tempvc <#vc>` to add/toggle a hub, or `.setup_tempvc clear` to remove all.",
                    discord.Color.blurple(),
                ),
                mention_author=False,
            )
            return

        if channel:
            hubs = await get_temp_vc_hubs(ctx.guild.id)
            if channel.id in hubs or (mode and mode.lower() in ("remove", "del", "delete")):
                await remove_temp_vc_hub(ctx.guild.id, channel.id)
                hubs = await get_temp_vc_hubs(ctx.guild.id)
                desc = f"Removed {channel.mention}.\n\n**Active Temp VC Hubs ({len(hubs)}):**\n{self._format_hub_list(ctx.guild, hubs)}"
                color = discord.Color.orange()
                title = "🎙️ Temp VC Hub Removed"
            else:
                await add_temp_vc_hub(ctx.guild.id, channel.id)
                hubs = await get_temp_vc_hubs(ctx.guild.id)
                desc = f"Added {channel.mention}!\n\n**Active Temp VC Hubs ({len(hubs)}):**\n{self._format_hub_list(ctx.guild, hubs)}"
                color = discord.Color.green()
                title = "🎙️ Temp VC Hub Added"
            await ctx.reply(embed=make_embed(title, desc, color), mention_author=False)

    @staticmethod
    def _has_demo_role(member: discord.Member) -> bool:
        return any(r.id == DEMO_PANEL_ROLE_ID for r in member.roles)

    @app_commands.command(name="demo_vc_panel", description="Display a demo Temp VC control panel in this chat.")
    @app_commands.guild_only()
    async def demo_vc_panel(self, interaction: discord.Interaction) -> None:
        if not interaction.guild or not isinstance(interaction.user, discord.Member) or not self._has_demo_role(interaction.user):
            await interaction.response.send_message("You are ineligible to use this command.", ephemeral=True)
            return
        if not interaction.channel or not hasattr(interaction.channel, "send"):
            return
        await interaction.response.send_message("Posted demo VC panel below.", ephemeral=True)
        await interaction.channel.send(  # type: ignore[union-attr]
            content=f"{interaction.user.mention} — Manage your VC using the buttons below:",
            embed=_build_demo_vc_panel_embed(interaction.user.id),
            view=TempVCControlView(),
        )
        await interaction.channel.send(embed=_build_vc_guide_embed())  # type: ignore[union-attr]

    @commands.command(name="demo_vc_panel", aliases=["demovc", "vcpanel_demo"])
    @commands.guild_only()
    async def prefix_demo_vc_panel(self, ctx: commands.Context) -> None:
        if not ctx.guild or not isinstance(ctx.author, discord.Member) or not self._has_demo_role(ctx.author):
            await ctx.reply("You are ineligible to use this command.", delete_after=6, mention_author=False)
            return
        await ctx.send(
            content=f"{ctx.author.mention} — Manage your VC using the buttons below:",
            embed=_build_demo_vc_panel_embed(ctx.author.id),
            view=TempVCControlView(),
        )
        await ctx.send(embed=_build_vc_guide_embed())

    # ── Shared VC Command Dispatchers ──────────────────────────────────────

    async def _cmd_reply(self, ctx_or_inter: commands.Context | discord.Interaction, msg: str | None = None, *, embed: discord.Embed | None = None, ephemeral: bool = True) -> None:
        if isinstance(ctx_or_inter, discord.Interaction):
            if ctx_or_inter.response.is_done():
                await ctx_or_inter.followup.send(content=msg, embed=embed, ephemeral=ephemeral)
            else:
                await ctx_or_inter.response.send_message(content=msg, embed=embed, ephemeral=ephemeral)
        else:
            await ctx_or_inter.reply(content=msg, embed=embed, mention_author=False)

    async def _handle_toggle(
        self,
        ctx_or_inter: commands.Context | discord.Interaction,
        kind: str,
        explicit: bool | None = None,
    ) -> None:
        guild = ctx_or_inter.guild
        actor = ctx_or_inter.user if isinstance(ctx_or_inter, discord.Interaction) else ctx_or_inter.author
        if not guild or not isinstance(actor, discord.Member):
            return
        channel, owner_id, err = await _resolve_vc_for_command(guild, ctx_or_inter.channel, actor)
        if err or not channel or owner_id is None:
            await self._cmd_reply(ctx_or_inter, err or "Could not find VC.")
            return
        if kind == "lock":
            _, msg = await _vc_apply_lock(channel, actor, explicit)
        elif kind == "hide":
            _, msg = await _vc_apply_hide(channel, actor, explicit)
        else:
            _, msg = await _vc_apply_chat(channel, actor, explicit)
        await _find_and_refresh_panel(channel, owner_id, self.bot.user.id if self.bot.user else None)
        await self._cmd_reply(ctx_or_inter, msg)

    async def _handle_member_action(
        self,
        ctx_or_inter: commands.Context | discord.Interaction,
        member: discord.Member,
        action: str,
    ) -> None:
        guild = ctx_or_inter.guild
        actor = ctx_or_inter.user if isinstance(ctx_or_inter, discord.Interaction) else ctx_or_inter.author
        if not guild or not isinstance(actor, discord.Member):
            return
        channel, owner_id, err = await _resolve_vc_for_command(guild, ctx_or_inter.channel, actor)
        if err or not channel or owner_id is None:
            await self._cmd_reply(ctx_or_inter, err or "Could not find VC.")
            return
        _, msg, new_owner_id = await _vc_apply_member_action(channel, owner_id, actor, member, action)
        if action == "transfer":
            await _find_and_refresh_panel(channel, new_owner_id, self.bot.user.id if self.bot.user else None)
        await self._cmd_reply(ctx_or_inter, msg)

    async def _handle_rename(self, ctx_or_inter: commands.Context | discord.Interaction, name: str) -> None:
        guild = ctx_or_inter.guild
        actor = ctx_or_inter.user if isinstance(ctx_or_inter, discord.Interaction) else ctx_or_inter.author
        if not guild or not isinstance(actor, discord.Member):
            return
        channel, owner_id, err = await _resolve_vc_for_command(guild, ctx_or_inter.channel, actor)
        if err or not channel or owner_id is None:
            await self._cmd_reply(ctx_or_inter, err or "Could not find VC.")
            return
        clean = name.strip()[:90]
        if not clean:
            await self._cmd_reply(ctx_or_inter, "Channel name cannot be empty.")
            return
        await channel.edit(name=clean, reason=f"VC renamed by {actor}")
        await _find_and_refresh_panel(channel, owner_id, self.bot.user.id if self.bot.user else None)
        await self._cmd_reply(ctx_or_inter, f"✏️ Renamed VC to **{clean}**.")

    async def _handle_limit(self, ctx_or_inter: commands.Context | discord.Interaction, limit: int) -> None:
        guild = ctx_or_inter.guild
        actor = ctx_or_inter.user if isinstance(ctx_or_inter, discord.Interaction) else ctx_or_inter.author
        if not guild or not isinstance(actor, discord.Member):
            return
        if not 0 <= limit <= 99:
            await self._cmd_reply(ctx_or_inter, "Please enter a limit between `0` (unlimited) and `99`.")
            return
        channel, owner_id, err = await _resolve_vc_for_command(guild, ctx_or_inter.channel, actor)
        if err or not channel or owner_id is None:
            await self._cmd_reply(ctx_or_inter, err or "Could not find VC.")
            return
        await channel.edit(user_limit=limit, reason=f"VC limit set by {actor}")
        await _find_and_refresh_panel(channel, owner_id, self.bot.user.id if self.bot.user else None)
        label = "Unlimited" if limit == 0 else str(limit)
        await self._cmd_reply(ctx_or_inter, f"👥 VC member limit set to **{label}**.")

    async def _handle_claim(self, ctx_or_inter: commands.Context | discord.Interaction) -> None:
        guild = ctx_or_inter.guild
        actor = ctx_or_inter.user if isinstance(ctx_or_inter, discord.Interaction) else ctx_or_inter.author
        if not guild or not isinstance(actor, discord.Member):
            return
        channel, owner_id, err = await _resolve_vc_for_command(
            guild, ctx_or_inter.channel, actor, require_temp=True, require_owner=False
        )
        if err or not channel or owner_id is None:
            await self._cmd_reply(ctx_or_inter, err or "Could not find VC.")
            return
        if actor.id == owner_id:
            await self._cmd_reply(ctx_or_inter, "You already own this VC!")
            return
        if any(m.id == owner_id for m in channel.members):
            await self._cmd_reply(ctx_or_inter, f"Cannot claim: the creator (<@{owner_id}>) is still in this VC.")
            return
        if not any(m.id == actor.id for m in channel.members):
            await self._cmd_reply(ctx_or_inter, "Join the VC first to claim ownership.")
            return
        await update_temp_vc_owner(channel.id, actor.id)
        await _find_and_refresh_panel(channel, actor.id, self.bot.user.id if self.bot.user else None)
        await self._cmd_reply(ctx_or_inter, f"👑 You are now the owner of {channel.mention}!")

    async def _handle_region(self, ctx_or_inter: commands.Context | discord.Interaction, region: str) -> None:
        guild = ctx_or_inter.guild
        actor = ctx_or_inter.user if isinstance(ctx_or_inter, discord.Interaction) else ctx_or_inter.author
        if not guild or not isinstance(actor, discord.Member):
            return
        channel, owner_id, err = await _resolve_vc_for_command(guild, ctx_or_inter.channel, actor)
        if err or not channel or owner_id is None:
            await self._cmd_reply(ctx_or_inter, err or "Could not find VC.")
            return
        valid = {val: label for label, val in VCRegionView.REGIONS}
        key = region.strip().lower()
        if key not in valid:
            await self._cmd_reply(ctx_or_inter, f"Invalid region. Choose one of: `{'`, `'.join(valid.keys())}`")
            return
        rtc_region = None if key == "auto" else key
        await channel.edit(rtc_region=rtc_region, reason=f"VC region changed by {actor}")
        await self._cmd_reply(ctx_or_inter, f"🌍 Voice region set to **{valid[key]}**.")

    async def _handle_delete(self, ctx_or_inter: commands.Context | discord.Interaction) -> None:
        guild = ctx_or_inter.guild
        actor = ctx_or_inter.user if isinstance(ctx_or_inter, discord.Interaction) else ctx_or_inter.author
        if not guild or not isinstance(actor, discord.Member):
            return
        channel, _, err = await _resolve_vc_for_command(guild, ctx_or_inter.channel, actor)
        if err or not channel:
            await self._cmd_reply(ctx_or_inter, err or "Could not find VC.")
            return
        await self._cmd_reply(ctx_or_inter, "🗑️ Deleting voice channel...")
        await delete_temp_vc(channel.id)
        try:
            await channel.delete(reason=f"Deleted via VC command by {actor}")
        except discord.HTTPException:
            pass

    async def _handle_status(self, ctx_or_inter: commands.Context | discord.Interaction) -> None:
        guild = ctx_or_inter.guild
        actor = ctx_or_inter.user if isinstance(ctx_or_inter, discord.Interaction) else ctx_or_inter.author
        if not guild or not isinstance(actor, discord.Member):
            return
        channel, owner_id, err = await _resolve_vc_for_command(
            guild, ctx_or_inter.channel, actor, require_temp=False, require_owner=False
        )
        if err or not channel:
            await self._cmd_reply(ctx_or_inter, err or "Could not find VC.")
            return
        await self._cmd_reply(ctx_or_inter, embed=_build_vc_status_embed(channel, owner_id), ephemeral=False)

    # ── Top-level Prefix VC Commands ───────────────────────────────────────

    @commands.command(name="hide")
    @commands.guild_only()
    async def prefix_vc_hide(self, ctx: commands.Context) -> None:
        await self._handle_toggle(ctx, "hide", True)

    @commands.command(name="visible", aliases=["unhide", "show"])
    @commands.guild_only()
    async def prefix_vc_visible(self, ctx: commands.Context) -> None:
        await self._handle_toggle(ctx, "hide", False)

    @commands.command(name="vclock")
    @commands.guild_only()
    async def prefix_vc_lock(self, ctx: commands.Context) -> None:
        await self._handle_toggle(ctx, "lock", True)

    @commands.command(name="vcunlock")
    @commands.guild_only()
    async def prefix_vc_unlock(self, ctx: commands.Context) -> None:
        await self._handle_toggle(ctx, "lock", False)

    @commands.command(name="vcchat")
    @commands.guild_only()
    async def prefix_vc_chat(self, ctx: commands.Context) -> None:
        await self._handle_toggle(ctx, "chat", None)

    @commands.command(name="trust")
    @commands.guild_only()
    async def prefix_vc_trust(self, ctx: commands.Context, member: discord.Member) -> None:
        await self._handle_member_action(ctx, member, "trust")

    @commands.command(name="untrust")
    @commands.guild_only()
    async def prefix_vc_untrust(self, ctx: commands.Context, member: discord.Member) -> None:
        await self._handle_member_action(ctx, member, "untrust")

    @commands.command(name="block", aliases=["vcblock"])
    @commands.guild_only()
    async def prefix_vc_block(self, ctx: commands.Context, member: discord.Member) -> None:
        await self._handle_member_action(ctx, member, "block")

    @commands.command(name="unblock", aliases=["vcunblock"])
    @commands.guild_only()
    async def prefix_vc_unblock(self, ctx: commands.Context, member: discord.Member) -> None:
        await self._handle_member_action(ctx, member, "unblock")

    @commands.command(name="vckick")
    @commands.guild_only()
    async def prefix_vc_kick(self, ctx: commands.Context, member: discord.Member) -> None:
        await self._handle_member_action(ctx, member, "kick")

    @commands.command(name="invite", aliases=["vcinvite"])
    @commands.guild_only()
    async def prefix_vc_invite(self, ctx: commands.Context, member: discord.Member) -> None:
        await self._handle_member_action(ctx, member, "invite")

    @commands.command(name="transfer", aliases=["vctransfer"])
    @commands.guild_only()
    async def prefix_vc_transfer(self, ctx: commands.Context, member: discord.Member) -> None:
        await self._handle_member_action(ctx, member, "transfer")

    @commands.command(name="rename", aliases=["vcrename"])
    @commands.guild_only()
    async def prefix_vc_rename(self, ctx: commands.Context, *, name: str) -> None:
        await self._handle_rename(ctx, name)

    @commands.command(name="limit", aliases=["vclimit"])
    @commands.guild_only()
    async def prefix_vc_limit(self, ctx: commands.Context, limit: int) -> None:
        await self._handle_limit(ctx, limit)

    @commands.command(name="claim", aliases=["vcclaim"])
    @commands.guild_only()
    async def prefix_vc_claim(self, ctx: commands.Context) -> None:
        await self._handle_claim(ctx)

    @commands.command(name="vcregion")
    @commands.guild_only()
    async def prefix_vc_region(self, ctx: commands.Context, region: str) -> None:
        await self._handle_region(ctx, region)

    @commands.command(name="vcdelete")
    @commands.guild_only()
    async def prefix_vc_delete(self, ctx: commands.Context) -> None:
        await self._handle_delete(ctx)

    @commands.command(name="vcstatus", aliases=["vcinfo"])
    @commands.guild_only()
    async def prefix_vc_status(self, ctx: commands.Context) -> None:
        await self._handle_status(ctx)

    # ── `.vc <action>` Prefix Group (supports .vc lock, .vc kick, .vc status, etc.) ──

    @commands.group(name="vc", invoke_without_command=True)
    @commands.guild_only()
    async def prefix_vc_group(self, ctx: commands.Context) -> None:
        await self._handle_status(ctx)

    @prefix_vc_group.command(name="status", aliases=["info"])
    async def vc_sub_status(self, ctx: commands.Context) -> None:
        await self._handle_status(ctx)

    @prefix_vc_group.command(name="hide")
    async def vc_sub_hide(self, ctx: commands.Context) -> None:
        await self._handle_toggle(ctx, "hide", True)

    @prefix_vc_group.command(name="visible", aliases=["unhide", "show"])
    async def vc_sub_visible(self, ctx: commands.Context) -> None:
        await self._handle_toggle(ctx, "hide", False)

    @prefix_vc_group.command(name="lock")
    async def vc_sub_lock(self, ctx: commands.Context) -> None:
        await self._handle_toggle(ctx, "lock", True)

    @prefix_vc_group.command(name="unlock", aliases=["open"])
    async def vc_sub_unlock(self, ctx: commands.Context) -> None:
        await self._handle_toggle(ctx, "lock", False)

    @prefix_vc_group.command(name="chat")
    async def vc_sub_chat(self, ctx: commands.Context) -> None:
        await self._handle_toggle(ctx, "chat", None)

    @prefix_vc_group.command(name="trust")
    async def vc_sub_trust(self, ctx: commands.Context, member: discord.Member) -> None:
        await self._handle_member_action(ctx, member, "trust")

    @prefix_vc_group.command(name="untrust")
    async def vc_sub_untrust(self, ctx: commands.Context, member: discord.Member) -> None:
        await self._handle_member_action(ctx, member, "untrust")

    @prefix_vc_group.command(name="block")
    async def vc_sub_block(self, ctx: commands.Context, member: discord.Member) -> None:
        await self._handle_member_action(ctx, member, "block")

    @prefix_vc_group.command(name="unblock")
    async def vc_sub_unblock(self, ctx: commands.Context, member: discord.Member) -> None:
        await self._handle_member_action(ctx, member, "unblock")

    @prefix_vc_group.command(name="kick")
    async def vc_sub_kick(self, ctx: commands.Context, member: discord.Member) -> None:
        await self._handle_member_action(ctx, member, "kick")

    @prefix_vc_group.command(name="invite")
    async def vc_sub_invite(self, ctx: commands.Context, member: discord.Member) -> None:
        await self._handle_member_action(ctx, member, "invite")

    @prefix_vc_group.command(name="transfer")
    async def vc_sub_transfer(self, ctx: commands.Context, member: discord.Member) -> None:
        await self._handle_member_action(ctx, member, "transfer")

    @prefix_vc_group.command(name="rename")
    async def vc_sub_rename(self, ctx: commands.Context, *, name: str) -> None:
        await self._handle_rename(ctx, name)

    @prefix_vc_group.command(name="limit")
    async def vc_sub_limit(self, ctx: commands.Context, limit: int) -> None:
        await self._handle_limit(ctx, limit)

    @prefix_vc_group.command(name="claim")
    async def vc_sub_claim(self, ctx: commands.Context) -> None:
        await self._handle_claim(ctx)

    @prefix_vc_group.command(name="region")
    async def vc_sub_region(self, ctx: commands.Context, region: str) -> None:
        await self._handle_region(ctx, region)

    @prefix_vc_group.command(name="delete")
    async def vc_sub_delete(self, ctx: commands.Context) -> None:
        await self._handle_delete(ctx)

    # ── Slash VC Commands ──────────────────────────────────────────────────

    @app_commands.command(name="hide", description="Hide your temporary voice channel from @everyone.")
    @app_commands.guild_only()
    async def slash_vc_hide(self, interaction: discord.Interaction) -> None:
        await self._handle_toggle(interaction, "hide", True)

    @app_commands.command(name="visible", description="Make your temporary voice channel visible to @everyone.")
    @app_commands.guild_only()
    async def slash_vc_visible(self, interaction: discord.Interaction) -> None:
        await self._handle_toggle(interaction, "hide", False)

    @app_commands.command(name="vclock", description="Lock your temporary voice channel so @everyone cannot join.")
    @app_commands.guild_only()
    async def slash_vc_lock(self, interaction: discord.Interaction) -> None:
        await self._handle_toggle(interaction, "lock", True)

    @app_commands.command(name="vcunlock", description="Unlock your temporary voice channel.")
    @app_commands.guild_only()
    async def slash_vc_unlock(self, interaction: discord.Interaction) -> None:
        await self._handle_toggle(interaction, "lock", False)

    @app_commands.command(name="vcchat", description="Toggle locking or opening text chat in your temporary VC.")
    @app_commands.guild_only()
    async def slash_vc_chat(self, interaction: discord.Interaction) -> None:
        await self._handle_toggle(interaction, "chat", None)

    @app_commands.command(name="trust", description="Allow a member to join, view, and chat in your temporary VC.")
    @app_commands.guild_only()
    async def slash_vc_trust(self, interaction: discord.Interaction, member: discord.Member) -> None:
        await self._handle_member_action(interaction, member, "trust")

    @app_commands.command(name="untrust", description="Remove trust permissions for a member in your temporary VC.")
    @app_commands.guild_only()
    async def slash_vc_untrust(self, interaction: discord.Interaction, member: discord.Member) -> None:
        await self._handle_member_action(interaction, member, "untrust")

    @app_commands.command(name="block", description="Block and disconnect a member from your temporary VC.")
    @app_commands.guild_only()
    async def slash_vc_block(self, interaction: discord.Interaction, member: discord.Member) -> None:
        await self._handle_member_action(interaction, member, "block")

    @app_commands.command(name="unblock", description="Unblock a member from your temporary VC.")
    @app_commands.guild_only()
    async def slash_vc_unblock(self, interaction: discord.Interaction, member: discord.Member) -> None:
        await self._handle_member_action(interaction, member, "unblock")

    @app_commands.command(name="vckick", description="Disconnect a member from your temporary VC.")
    @app_commands.guild_only()
    async def slash_vc_kick(self, interaction: discord.Interaction, member: discord.Member) -> None:
        await self._handle_member_action(interaction, member, "kick")

    @app_commands.command(name="invite", description="Send a temporary VC invite to a member and grant access.")
    @app_commands.guild_only()
    async def slash_vc_invite(self, interaction: discord.Interaction, member: discord.Member) -> None:
        await self._handle_member_action(interaction, member, "invite")

    @app_commands.command(name="transfer", description="Transfer ownership of your temporary VC to another member.")
    @app_commands.guild_only()
    async def slash_vc_transfer(self, interaction: discord.Interaction, member: discord.Member) -> None:
        await self._handle_member_action(interaction, member, "transfer")

    @app_commands.command(name="rename", description="Rename your temporary voice channel.")
    @app_commands.guild_only()
    async def slash_vc_rename(self, interaction: discord.Interaction, name: str) -> None:
        await self._handle_rename(interaction, name)

    @app_commands.command(name="limit", description="Set the member limit (0 = unlimited) for your temporary VC.")
    @app_commands.guild_only()
    async def slash_vc_limit(self, interaction: discord.Interaction, limit: app_commands.Range[int, 0, 99]) -> None:
        await self._handle_limit(interaction, limit)

    @app_commands.command(name="claim", description="Claim ownership of an abandoned temporary VC.")
    @app_commands.guild_only()
    async def slash_vc_claim(self, interaction: discord.Interaction) -> None:
        await self._handle_claim(interaction)

    @app_commands.command(name="vcregion", description="Change the voice server region of your temporary VC.")
    @app_commands.choices(region=[
        app_commands.Choice(name=label, value=val)
        for label, val in VCRegionView.REGIONS
    ])
    @app_commands.guild_only()
    async def slash_vc_region(self, interaction: discord.Interaction, region: app_commands.Choice[str]) -> None:
        await self._handle_region(interaction, region.value)

    @app_commands.command(name="vcdelete", description="Delete your temporary voice channel.")
    @app_commands.guild_only()
    async def slash_vc_delete(self, interaction: discord.Interaction) -> None:
        await self._handle_delete(interaction)

    @app_commands.command(name="vcstatus", description="Show whether your VC is hidden/visible, locked/open, and its limit.")
    @app_commands.guild_only()
    async def slash_vc_status(self, interaction: discord.Interaction) -> None:
        await self._handle_status(interaction)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Voice(bot))
