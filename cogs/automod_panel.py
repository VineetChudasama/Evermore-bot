"""Modular Sapphire-style AutoMod, Special Channels, Multi-Channel Logging & In-Discord Control Panel."""

from __future__ import annotations

import asyncio
from collections import defaultdict, deque
from copy import deepcopy
from datetime import timedelta
import re
import time
import unicodedata
import discord
from discord import app_commands
from discord.ext import commands
from utils.db import (
    add_warning,
    get_all_module_configs,
    get_log_routes,
    get_warnings,
    save_module_config,
    set_log_route,
)
from utils.helpers import make_embed

# ── Registry of All AutoMod Modules (easy to extend or tune defaults) ─────

ACTION_LABELS: dict[str, str] = {
    "delete": "Delete Message",
    "warn": "Warn User",
    "delete_warn": "Delete + Warn",
    "timeout": "Timeout User",
    "delete_timeout": "Delete + Timeout",
    "kick": "Kick User",
    "ban": "Ban User",
}

MODULE_DEFS: dict[str, dict] = {
    "spam": {
        "name": "Spam",
        "emoji": "⚡",
        "desc": "Take actions when a user sends messages too fast.",
        "fields": [("count", "Max Messages", int), ("window", "Seconds Window", int), ("timeout_sec", "Timeout Seconds", int)],
        "defaults": {"count": 5, "window": 1, "action": "delete_timeout", "timeout_sec": 60, "ignored_roles": [], "ignored_channels": []},
    },
    "channel_spam": {
        "name": "Channel spam",
        "emoji": "🔀",
        "desc": "Take actions when a user sends messages across multiple channels too fast.",
        "fields": [("count", "Max Channels", int), ("window", "Seconds Window", int), ("timeout_sec", "Timeout Seconds", int)],
        "defaults": {"count": 3, "window": 1, "action": "delete_timeout", "timeout_sec": 120, "ignored_roles": [], "ignored_channels": []},
    },
    "repeated": {
        "name": "Repeated messages",
        "emoji": "🔁",
        "desc": "Take actions when a user sends the same message multiple times.",
        "fields": [("count", "Repeat Count", int), ("window", "Seconds Window", int), ("timeout_sec", "Timeout Seconds", int)],
        "defaults": {"count": 3, "window": 10, "action": "delete_warn", "timeout_sec": 60, "ignored_roles": [], "ignored_channels": []},
    },
    "characters": {
        "name": "Characters",
        "emoji": "🔡",
        "desc": "Take actions when a user sends messages with too many characters.",
        "fields": [("max_chars", "Max Characters", int), ("timeout_sec", "Timeout Seconds", int)],
        "defaults": {"max_chars": 1500, "action": "delete_warn", "timeout_sec": 60, "ignored_roles": [], "ignored_channels": []},
    },
    "mentions": {
        "name": "Mentions",
        "emoji": "📢",
        "desc": "Take actions when a user mentions too many users in a short time.",
        "fields": [("count", "Max Mentions", int), ("window", "Seconds Window", int), ("timeout_sec", "Timeout Seconds", int)],
        "defaults": {"count": 6, "window": 5, "action": "delete_timeout", "timeout_sec": 120, "ignored_roles": [], "ignored_channels": []},
    },
    "attachments": {
        "name": "Attachments",
        "emoji": "📎",
        "desc": "Take actions when a user sends too many attachments in a short time.",
        "fields": [("count", "Max Attachments", int), ("window", "Seconds Window", int), ("timeout_sec", "Timeout Seconds", int)],
        "defaults": {"count": 3, "window": 5, "action": "delete", "timeout_sec": 60, "ignored_roles": [], "ignored_channels": []},
    },
    "emojis": {
        "name": "Emojis",
        "emoji": "😀",
        "desc": "Take actions when a user sends too many emojis in a short time.",
        "fields": [("count", "Max Emojis", int), ("window", "Seconds Window", int), ("timeout_sec", "Timeout Seconds", int)],
        "defaults": {"count": 6, "window": 1, "action": "delete", "timeout_sec": 60, "ignored_roles": [], "ignored_channels": []},
    },
    "lines": {
        "name": "Message lines",
        "emoji": "📏",
        "desc": "Take actions when a user sends too many message lines in a short time.",
        "fields": [("count", "Max Lines", int), ("window", "Seconds Window", int), ("timeout_sec", "Timeout Seconds", int)],
        "defaults": {"count": 6, "window": 1, "action": "delete", "timeout_sec": 60, "ignored_roles": [], "ignored_channels": []},
    },
    "caps": {
        "name": "Capitalization",
        "emoji": "🔠",
        "desc": "Take actions when a user's message has too many capitalized letters.",
        "fields": [("min_len", "Min Letters", int), ("percent", "Max Caps % (1-100)", int), ("timeout_sec", "Timeout Seconds", int)],
        "defaults": {"min_len": 12, "percent": 75, "action": "delete", "timeout_sec": 60, "ignored_roles": [], "ignored_channels": []},
    },
    "words": {
        "name": "Words",
        "emoji": "🤬",
        "desc": "Take actions when a user's message includes blocked words.",
        "fields": [("words", "Blocked Words (comma-separated)", list), ("timeout_sec", "Timeout Seconds", int)],
        "defaults": {"words": [], "action": "delete_warn", "timeout_sec": 60, "ignored_roles": [], "ignored_channels": []},
    },
    "links": {
        "name": "Links",
        "emoji": "🔗",
        "desc": "Take actions when a user's message includes links (with domain exceptions).",
        "fields": [("exceptions", "Allowed Domains (comma-separated)", list), ("timeout_sec", "Timeout Seconds", int)],
        "defaults": {"exceptions": [], "action": "delete", "timeout_sec": 60, "ignored_roles": [], "ignored_channels": []},
    },
    "invites": {
        "name": "Invites",
        "emoji": "✉️",
        "desc": "Take actions when a user's message includes a Discord invite.",
        "fields": [("exceptions", "Allowed Invite Codes (comma-separated)", list), ("timeout_sec", "Timeout Seconds", int)],
        "defaults": {"exceptions": [], "action": "delete_warn", "timeout_sec": 60, "ignored_roles": [], "ignored_channels": []},
    },
    "polls": {
        "name": "Polls",
        "emoji": "📊",
        "desc": "Take actions when a user's message includes a native Discord poll.",
        "fields": [("timeout_sec", "Timeout Seconds", int)],
        "defaults": {"action": "delete", "timeout_sec": 60, "ignored_roles": [], "ignored_channels": []},
    },
    "zalgo": {
        "name": "Zalgo",
        "emoji": "👾",
        "desc": "Take actions when a user's message includes Zalgo text.",
        "fields": [("threshold", "Combining Marks Limit", int), ("timeout_sec", "Timeout Seconds", int)],
        "defaults": {"threshold": 12, "action": "delete", "timeout_sec": 60, "ignored_roles": [], "ignored_channels": []},
    },
    "warns": {
        "name": "Warns",
        "emoji": "⚠️",
        "desc": "Take actions when a user gets warned too often.",
        "fields": [("count", "Warn Threshold", int), ("window", "Window Seconds (e.g. 3600)", int), ("timeout_sec", "Timeout Seconds", int)],
        "defaults": {"count": 3, "window": 3600, "action": "timeout", "timeout_sec": 600, "ignored_roles": [], "ignored_channels": []},
    },
}

SPECIAL_MODES: dict[str, str] = {
    "images_videos_audios": "Only Images, Videos, Audios",
    "images_videos": "Only Images, Videos",
    "normal_text_spoilers": "Only Normal text & Text spoilers",
    "only_links": "Only Links",
    "only_emojis": "Only Emojis",
}

LOG_CATEGORIES: list[tuple[str, str, str]] = [
    ("automod", "AutoMod Logs", "AutoMod rule triggers & special-channel deletions"),
    ("mod", "Mod Logs", "Bans, unbans, warns, timeouts, kicks, quarantine"),
    ("delete_edit", "Delete & Edit Logs", "Deleted, bulk-deleted, and edited messages"),
    ("join_leave", "Join & Leave Logs", "Member joins and leaves"),
    ("action", "Action Logs", "Channel and role creations, deletions, and updates"),
    ("role", "Role Logs", "Member role additions and removals"),
    ("voice", "Voice Logs", "Voice joins, leaves, moves, server mute/deaf"),
    ("invite", "Invite Tracker Logs", "Invite tracking joins & vanity joins"),
    ("bot", "Bot Logs", "Bot command errors & system notices"),
]

URL_RE = re.compile(r"https?://([A-Za-z0-9.-]+\.[A-Za-z]{2,})(?:/[^\s]*)?", re.IGNORECASE)
INVITE_RE = re.compile(r"(?:discord\.gg|discord\.com/invite|discordapp\.com/invite)/([A-Za-z0-9-]+)", re.IGNORECASE)
CUSTOM_EMOJI_RE = re.compile(r"<a?:[A-Za-z0-9_]+:\d+>")
UNICODE_EMOJI_RE = re.compile(
    "["
    "\U0001F300-\U0001F9FF"
    "\U0001FA00-\U0001FAFF"
    "\u2600-\u26FF"
    "\u2700-\u27BF"
    "]+"
)


def _format_rule_summary(key: str, cfg: dict) -> str:
    if key in ("spam", "channel_spam", "repeated", "mentions", "attachments", "emojis", "lines"):
        unit = {
            "spam": "msgs",
            "channel_spam": "channels",
            "repeated": "repeats",
            "mentions": "mentions",
            "attachments": "files",
            "emojis": "emojis",
            "lines": "lines",
        }[key]
        return f"≥ {cfg.get('count', 1)} {unit} / {cfg.get('window', 1)}s"
    if key == "characters":
        return f"> {cfg.get('max_chars', 1500)} chars"
    if key == "caps":
        return f"≥ {cfg.get('percent', 75)}% caps (min {cfg.get('min_len', 12)})"
    if key == "words":
        words = cfg.get("words", [])
        return f"{len(words)} blocked word(s)"
    if key == "links":
        exc = cfg.get("exceptions", [])
        return f"All links (except {len(exc)})"
    if key == "invites":
        exc = cfg.get("exceptions", [])
        return f"All invites (except {len(exc)})"
    if key == "polls":
        return "Native Discord polls"
    if key == "zalgo":
        return f"≥ {cfg.get('threshold', 12)} combining marks"
    if key == "warns":
        return f"≥ {cfg.get('count', 3)} warns / {cfg.get('window', 3600)}s"
    return "Configured"


async def dispatch_guild_log(bot: commands.Bot, guild_id: int, log_key: str, embed: discord.Embed) -> None:
    """Send an embed to the configured logging channel for log_key (if set)."""
    routes = await get_log_routes(guild_id)
    ch_id = routes.get(log_key)
    if not ch_id:
        return
    ch = bot.get_channel(ch_id)
    if not isinstance(ch, discord.TextChannel):
        return
    try:
        await ch.send(embed=embed)
    except (discord.Forbidden, discord.HTTPException):
        pass


# ── Interactive Modals & Views ────────────────────────────────────────────


class ModuleValuesModal(discord.ui.Modal):
    def __init__(self, panel_view: "ConfigPanelView", module_key: str, enabled: bool, cfg: dict) -> None:
        meta = MODULE_DEFS[module_key]
        super().__init__(title=f"Edit {meta['name']}"[:45])
        self.panel_view = panel_view
        self.module_key = module_key
        self.enabled = enabled
        self.cfg = deepcopy(cfg)
        self.inputs: list[tuple[str, type, discord.ui.TextInput]] = []

        for field_key, label, ftype in meta["fields"][:5]:
            raw = self.cfg.get(field_key, meta["defaults"].get(field_key, ""))
            default_str = ", ".join(str(x) for x in raw) if isinstance(raw, list) else str(raw)
            inp = discord.ui.TextInput(
                label=label[:45],
                default=default_str[:400],
                required=ftype is not list,
                style=discord.TextStyle.paragraph if ftype is list else discord.TextStyle.short,
                max_length=400,
            )
            self.inputs.append((field_key, ftype, inp))
            self.add_item(inp)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        for field_key, ftype, inp in self.inputs:
            val = inp.value.strip()
            if ftype is int:
                try:
                    num = int(val)
                except ValueError:
                    await interaction.response.send_message(f"`{inp.label}` must be a whole number.", ephemeral=True)
                    return
                if num < 1:
                    await interaction.response.send_message(f"`{inp.label}` must be at least `1`.", ephemeral=True)
                    return
                if field_key == "percent" and num > 100:
                    num = 100
                self.cfg[field_key] = num
            elif ftype is list:
                items = [x.strip().lower() for x in val.split(",") if x.strip()]
                self.cfg[field_key] = items

        await save_module_config(self.panel_view.guild.id, self.module_key, self.enabled, self.cfg)
        await self.panel_view.cog.reload_guild_cache(self.panel_view.guild.id)
        await self.panel_view.refresh(interaction)


class ConfigPanelView(discord.ui.View):
    """Unified in-Discord panel for AutoMod Rules, Special Channels, and Logging Channels."""

    def __init__(self, cog: "AutoModPanel", guild: discord.Guild, author_id: int, tab: str = "automod") -> None:
        super().__init__(timeout=300)
        self.cog = cog
        self.guild = guild
        self.author_id = author_id
        self.tab = tab  # "automod" | "module" | "special" | "logs"
        self.automod_page: int = 0
        self.selected_module: str = "spam"
        self.selected_special_mode: str = "images_videos_audios"
        self.selected_log_key: str = "automod"
        self._configs: dict[str, dict] = {}
        self._log_routes: dict[str, int] = {}

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message("Open your own panel with `/config`.", ephemeral=True)
            return False
        if isinstance(interaction.user, discord.Member) and not (
            interaction.user.guild_permissions.administrator or interaction.user.guild_permissions.manage_guild
        ):
            await interaction.response.send_message("Manage Server or Administrator permission is required.", ephemeral=True)
            return False
        return True

    async def load_state(self) -> None:
        self._configs = await get_all_module_configs(self.guild.id)
        self._log_routes = await get_log_routes(self.guild.id)
        self._rebuild_items()

    def _get_mod_state(self, key: str) -> tuple[bool, dict]:
        meta = MODULE_DEFS[key]
        rec = self._configs.get(key)
        cfg = deepcopy(meta["defaults"])
        if rec:
            cfg.update(rec.get("config", {}))
            return bool(rec.get("enabled", False)), cfg
        return False, cfg

    def _get_special_state(self) -> tuple[bool, dict]:
        rec = self._configs.get("special_channels")
        cfg = {"rules": {}, "ignored_roles": []}
        if rec:
            cfg.update(rec.get("config", {}))
            return bool(rec.get("enabled", True)), cfg
        return True, cfg

    def _rebuild_items(self) -> None:
        self.clear_items()

        # Row 0: Navigation tabs
        for tab_id, label, emoji in (
            ("automod", "AutoMod Rules", "🛡️"),
            ("special", "Special Channels", "📺"),
            ("logs", "Logging Channels", "📜"),
        ):
            style = discord.ButtonStyle.primary if (self.tab == tab_id or (self.tab == "module" and tab_id == "automod")) else discord.ButtonStyle.secondary
            btn = discord.ui.Button(label=label, emoji=emoji, style=style, row=0)
            btn.callback = self._make_tab_cb(tab_id)  # type: ignore[method-assign]
            self.add_item(btn)

        if self.tab == "automod":
            all_keys = list(MODULE_DEFS.keys())
            per_page = 6
            total_pages = max(1, (len(all_keys) + per_page - 1) // per_page)
            self.automod_page = max(0, min(self.automod_page, total_pages - 1))

            options = []
            for key, meta in MODULE_DEFS.items():
                enabled, cfg = self._get_mod_state(key)
                status = "ON" if enabled else "OFF"
                options.append(
                    discord.SelectOption(
                        label=f"{meta['name']} [{status}]",
                        value=key,
                        description=_format_rule_summary(key, cfg)[:100],
                        emoji=meta["emoji"],
                    )
                )
            sel = discord.ui.Select(placeholder="Select an AutoMod rule to configure...", options=options, row=1)
            sel.callback = self._on_pick_module  # type: ignore[method-assign]
            self.add_item(sel)

            btn_prev = discord.ui.Button(label="Prev", emoji="◀️", style=discord.ButtonStyle.secondary, disabled=(self.automod_page <= 0), row=2)
            btn_prev.callback = self._on_automod_prev  # type: ignore[method-assign]
            self.add_item(btn_prev)

            btn_next = discord.ui.Button(label="Next", emoji="▶️", style=discord.ButtonStyle.secondary, disabled=(self.automod_page >= total_pages - 1), row=2)
            btn_next.callback = self._on_automod_next  # type: ignore[method-assign]
            self.add_item(btn_next)

        elif self.tab == "module":
            enabled, cfg = self._get_mod_state(self.selected_module)
            btn_toggle = discord.ui.Button(
                label="Disable Rule" if enabled else "Enable Rule",
                emoji="🔴" if enabled else "🟢",
                style=discord.ButtonStyle.danger if enabled else discord.ButtonStyle.success,
                row=1,
            )
            btn_toggle.callback = self._on_toggle_module  # type: ignore[method-assign]
            self.add_item(btn_toggle)

            btn_edit = discord.ui.Button(label="Edit Values", emoji="⚙️", style=discord.ButtonStyle.primary, row=1)
            btn_edit.callback = self._on_edit_module  # type: ignore[method-assign]
            self.add_item(btn_edit)

            btn_clear_ign = discord.ui.Button(label="Clear Ignored", emoji="🗑️", style=discord.ButtonStyle.secondary, row=1)
            btn_clear_ign.callback = self._on_clear_ignored  # type: ignore[method-assign]
            self.add_item(btn_clear_ign)

            btn_back = discord.ui.Button(label="All Rules", emoji="⬅️", style=discord.ButtonStyle.secondary, row=1)
            btn_back.callback = self._make_tab_cb("automod")  # type: ignore[method-assign]
            self.add_item(btn_back)

            act_opts = [
                discord.SelectOption(label=lbl, value=val, default=(cfg.get("action") == val))
                for val, lbl in ACTION_LABELS.items()
            ]
            sel_act = discord.ui.Select(placeholder="Action on trigger...", options=act_opts, row=2)
            sel_act.callback = self._on_pick_action  # type: ignore[method-assign]
            self.add_item(sel_act)

            role_sel = discord.ui.RoleSelect(
                placeholder="Add ignored roles...",
                min_values=1,
                max_values=10,
                row=3,
            )
            role_sel.callback = self._on_pick_ignored_roles  # type: ignore[method-assign]
            self.add_item(role_sel)

            ch_sel = discord.ui.ChannelSelect(
                placeholder="Add ignored channels...",
                channel_types=[discord.ChannelType.text, discord.ChannelType.voice, discord.ChannelType.public_thread],
                min_values=1,
                max_values=10,
                row=4,
            )
            ch_sel.callback = self._on_pick_ignored_channels  # type: ignore[method-assign]
            self.add_item(ch_sel)

        elif self.tab == "special":
            mode_opts = [
                discord.SelectOption(label=lbl, value=val, default=(self.selected_special_mode == val))
                for val, lbl in SPECIAL_MODES.items()
            ]
            sel_mode = discord.ui.Select(placeholder="Select special channel rule...", options=mode_opts, row=1)
            sel_mode.callback = self._on_pick_special_mode  # type: ignore[method-assign]
            self.add_item(sel_mode)

            ch_sel = discord.ui.ChannelSelect(
                placeholder="Add channels to this rule...",
                channel_types=[discord.ChannelType.text],
                min_values=1,
                max_values=15,
                row=2,
            )
            ch_sel.callback = self._on_pick_special_channels  # type: ignore[method-assign]
            self.add_item(ch_sel)

            role_sel = discord.ui.RoleSelect(
                placeholder="Add bypass roles for special channels...",
                min_values=1,
                max_values=10,
                row=3,
            )
            role_sel.callback = self._on_pick_special_roles  # type: ignore[method-assign]
            self.add_item(role_sel)

            btn_clear = discord.ui.Button(label="Clear Rule Channels", emoji="🗑️", style=discord.ButtonStyle.danger, row=4)
            btn_clear.callback = self._on_clear_special_mode  # type: ignore[method-assign]
            self.add_item(btn_clear)

            btn_clear_roles = discord.ui.Button(label="Clear Bypass Roles", emoji="🗑️", style=discord.ButtonStyle.secondary, row=4)
            btn_clear_roles.callback = self._on_clear_special_roles  # type: ignore[method-assign]
            self.add_item(btn_clear_roles)

        elif self.tab == "logs":
            log_opts = [
                discord.SelectOption(
                    label=f"{label} ({'Set' if self._log_routes.get(k) else 'Not Set'})",
                    value=k,
                    description=desc[:100],
                    default=(self.selected_log_key == k),
                )
                for k, label, desc in LOG_CATEGORIES
            ]
            sel_log = discord.ui.Select(placeholder="Select log category to configure...", options=log_opts, row=1)
            sel_log.callback = self._on_pick_log_key  # type: ignore[method-assign]
            self.add_item(sel_log)

            ch_sel = discord.ui.ChannelSelect(
                placeholder="Pick text channel for this log category...",
                channel_types=[discord.ChannelType.text],
                min_values=1,
                max_values=1,
                row=2,
            )
            ch_sel.callback = self._on_pick_log_channel  # type: ignore[method-assign]
            self.add_item(ch_sel)

            btn_clear = discord.ui.Button(label="Clear Selected Log Channel", emoji="🗑️", style=discord.ButtonStyle.danger, row=3)
            btn_clear.callback = self._on_clear_log_channel  # type: ignore[method-assign]
            self.add_item(btn_clear)

    def build_embed(self) -> discord.Embed:
        if self.tab == "automod":
            all_keys = list(MODULE_DEFS.keys())
            per_page = 6
            total_pages = max(1, (len(all_keys) + per_page - 1) // per_page)
            page = max(0, min(self.automod_page, total_pages - 1))
            chunk = all_keys[page * per_page : (page + 1) * per_page]
            enabled_total = sum(1 for k in all_keys if self._get_mod_state(k)[0])

            embed = make_embed(
                "🛡️  Evermore AutoMod Control Panel",
                "Pick any rule from the dropdown below to toggle it, edit values, or set ignored roles & channels.",
                discord.Color.blurple(),
            )
            for key in chunk:
                meta = MODULE_DEFS[key]
                enabled, cfg = self._get_mod_state(key)
                badge = "🟢" if enabled else "🔴"
                act = ACTION_LABELS.get(cfg.get("action", "delete"), "Delete")
                embed.add_field(
                    name=f"{badge}  {meta['emoji']} {meta['name']}",
                    value=f"`{_format_rule_summary(key, cfg)}`\n*{act}*\n\u200b",
                    inline=True,
                )
            embed.set_footer(text=f"Page {page + 1}/{total_pages}  •  {enabled_total}/{len(all_keys)} rules enabled  •  Saves automatically")
            return embed

        if self.tab == "module":
            meta = MODULE_DEFS[self.selected_module]
            enabled, cfg = self._get_mod_state(self.selected_module)
            roles = [f"<@&{rid}>" for rid in cfg.get("ignored_roles", [])]
            chans = [f"<#{cid}>" for cid in cfg.get("ignored_channels", [])]
            embed = make_embed(
                f"{meta['emoji']}  {meta['name']} Configuration",
                meta["desc"],
                discord.Color.green() if enabled else discord.Color.dark_grey(),
            )
            embed.add_field(name="Status", value="🟢 Enabled" if enabled else "🔴 Disabled", inline=True)
            embed.add_field(name="Condition", value=f"`{_format_rule_summary(self.selected_module, cfg)}`", inline=True)
            embed.add_field(
                name="Action",
                value=f"`{ACTION_LABELS.get(cfg.get('action', 'delete'), 'Delete')}`\nTimeout: `{cfg.get('timeout_sec', 60)}s`",
                inline=True,
            )
            embed.add_field(name="Ignored Roles", value=", ".join(roles) if roles else "`None`", inline=True)
            embed.add_field(name="Ignored Channels", value=", ".join(chans) if chans else "`None`", inline=True)
            if self.selected_module == "words":
                words = cfg.get("words", [])
                embed.add_field(name="Blocked Words", value=f"`{', '.join(words[:15])}`" if words else "`None`", inline=False)
            if self.selected_module in ("links", "invites"):
                exc = cfg.get("exceptions", [])
                embed.add_field(name="Exceptions", value=f"`{', '.join(exc[:15])}`" if exc else "`None`", inline=False)
            return embed

        if self.tab == "special":
            _, cfg = self._get_special_state()
            rules = cfg.get("rules", {})
            embed = make_embed(
                "📺  Special Channels",
                "Restrict specific channels to only allowed content types.",
                discord.Color.teal(),
            )
            for mode_key, mode_label in SPECIAL_MODES.items():
                cids = rules.get(mode_key, [])
                marker = "👉 " if mode_key == self.selected_special_mode else ""
                ch_txt = ", ".join(f"<#{cid}>" for cid in cids) if cids else "`None`"
                embed.add_field(name=f"{marker}{mode_label}", value=f"{ch_txt}\n\u200b", inline=True)
            roles = [f"<@&{rid}>" for rid in cfg.get("ignored_roles", [])]
            embed.add_field(name="🛡️ Bypass Roles", value=", ".join(roles) if roles else "`None`", inline=False)
            return embed

        # logs tab
        embed = make_embed(
            "📜  Multi-Channel Logging Setup",
            "Select a log category below, then pick the text channel where those logs should be sent.",
            discord.Color.gold(),
        )
        for k, label, desc in LOG_CATEGORIES:
            cid = self._log_routes.get(k)
            marker = "👉 " if k == self.selected_log_key else "📌 "
            ch_txt = f"<#{cid}>" if cid else "`Not Set`"
            embed.add_field(
                name=f"{marker}{label}",
                value=f"{ch_txt}\n*{desc}*\n\u200b",
                inline=True,
            )
        return embed

    async def _on_automod_prev(self, interaction: discord.Interaction) -> None:
        self.automod_page = max(0, self.automod_page - 1)
        await self.refresh(interaction)

    async def _on_automod_next(self, interaction: discord.Interaction) -> None:
        self.automod_page += 1
        await self.refresh(interaction)

    async def refresh(self, interaction: discord.Interaction) -> None:
        await self.load_state()
        if interaction.response.is_done():
            await interaction.edit_original_response(embed=self.build_embed(), view=self)
        else:
            await interaction.response.edit_message(embed=self.build_embed(), view=self)

    def _make_tab_cb(self, tab_id: str):
        async def _cb(interaction: discord.Interaction) -> None:
            self.tab = tab_id
            await self.refresh(interaction)
        return _cb

    async def _on_pick_module(self, interaction: discord.Interaction) -> None:
        self.selected_module = interaction.data["values"][0]  # type: ignore[index]
        self.tab = "module"
        await self.refresh(interaction)

    async def _on_toggle_module(self, interaction: discord.Interaction) -> None:
        enabled, cfg = self._get_mod_state(self.selected_module)
        await save_module_config(self.guild.id, self.selected_module, not enabled, cfg)
        await self.cog.reload_guild_cache(self.guild.id)
        await self.refresh(interaction)

    async def _on_edit_module(self, interaction: discord.Interaction) -> None:
        enabled, cfg = self._get_mod_state(self.selected_module)
        await interaction.response.send_modal(ModuleValuesModal(self, self.selected_module, enabled, cfg))

    async def _on_pick_action(self, interaction: discord.Interaction) -> None:
        enabled, cfg = self._get_mod_state(self.selected_module)
        cfg["action"] = interaction.data["values"][0]  # type: ignore[index]
        await save_module_config(self.guild.id, self.selected_module, enabled, cfg)
        await self.cog.reload_guild_cache(self.guild.id)
        await self.refresh(interaction)

    @staticmethod
    def _merge_ids(existing: list[int], picked: list[int]) -> list[int]:
        return list(dict.fromkeys([*existing, *picked]))

    async def _on_clear_ignored(self, interaction: discord.Interaction) -> None:
        enabled, cfg = self._get_mod_state(self.selected_module)
        cfg["ignored_roles"] = []
        cfg["ignored_channels"] = []
        await save_module_config(self.guild.id, self.selected_module, enabled, cfg)
        await self.cog.reload_guild_cache(self.guild.id)
        await self.refresh(interaction)

    async def _on_pick_ignored_roles(self, interaction: discord.Interaction) -> None:
        enabled, cfg = self._get_mod_state(self.selected_module)
        picked = [int(v) for v in interaction.data.get("values", [])]  # type: ignore[union-attr]
        cfg["ignored_roles"] = self._merge_ids(cfg.get("ignored_roles", []), picked)
        await save_module_config(self.guild.id, self.selected_module, enabled, cfg)
        await self.cog.reload_guild_cache(self.guild.id)
        await self.refresh(interaction)

    async def _on_pick_ignored_channels(self, interaction: discord.Interaction) -> None:
        enabled, cfg = self._get_mod_state(self.selected_module)
        picked = [int(v) for v in interaction.data.get("values", [])]  # type: ignore[union-attr]
        cfg["ignored_channels"] = self._merge_ids(cfg.get("ignored_channels", []), picked)
        await save_module_config(self.guild.id, self.selected_module, enabled, cfg)
        await self.cog.reload_guild_cache(self.guild.id)
        await self.refresh(interaction)

    async def _on_pick_special_mode(self, interaction: discord.Interaction) -> None:
        self.selected_special_mode = interaction.data["values"][0]  # type: ignore[index]
        await self.refresh(interaction)

    async def _on_pick_special_channels(self, interaction: discord.Interaction) -> None:
        enabled, cfg = self._get_special_state()
        rules = cfg.setdefault("rules", {})
        picked = [int(v) for v in interaction.data.get("values", [])]  # type: ignore[union-attr]
        rules[self.selected_special_mode] = self._merge_ids(rules.get(self.selected_special_mode, []), picked)
        await save_module_config(self.guild.id, "special_channels", enabled, cfg)
        await self.cog.reload_guild_cache(self.guild.id)
        await self.refresh(interaction)

    async def _on_pick_special_roles(self, interaction: discord.Interaction) -> None:
        enabled, cfg = self._get_special_state()
        picked = [int(v) for v in interaction.data.get("values", [])]  # type: ignore[union-attr]
        cfg["ignored_roles"] = self._merge_ids(cfg.get("ignored_roles", []), picked)
        await save_module_config(self.guild.id, "special_channels", enabled, cfg)
        await self.cog.reload_guild_cache(self.guild.id)
        await self.refresh(interaction)

    async def _on_clear_special_roles(self, interaction: discord.Interaction) -> None:
        enabled, cfg = self._get_special_state()
        cfg["ignored_roles"] = []
        await save_module_config(self.guild.id, "special_channels", enabled, cfg)
        await self.cog.reload_guild_cache(self.guild.id)
        await self.refresh(interaction)
        await self.cog.reload_guild_cache(self.guild.id)
        await self.refresh(interaction)

    async def _on_clear_special_mode(self, interaction: discord.Interaction) -> None:
        enabled, cfg = self._get_special_state()
        cfg.setdefault("rules", {})[self.selected_special_mode] = []
        await save_module_config(self.guild.id, "special_channels", enabled, cfg)
        await self.cog.reload_guild_cache(self.guild.id)
        await self.refresh(interaction)

    async def _on_pick_log_key(self, interaction: discord.Interaction) -> None:
        self.selected_log_key = interaction.data["values"][0]  # type: ignore[index]
        await self.refresh(interaction)

    async def _on_pick_log_channel(self, interaction: discord.Interaction) -> None:
        ch_id = int(interaction.data["values"][0])  # type: ignore[index]
        await set_log_route(self.guild.id, self.selected_log_key, ch_id)
        await self.cog.reload_guild_cache(self.guild.id)
        await self.refresh(interaction)

    async def _on_clear_log_channel(self, interaction: discord.Interaction) -> None:
        await set_log_route(self.guild.id, self.selected_log_key, None)
        await self.cog.reload_guild_cache(self.guild.id)
        await self.refresh(interaction)


# ── Cog: Real-Time Enforcement & Multi-Channel Logging ────────────────────


class AutoModPanel(commands.Cog):
    """Modular AutoMod, Special Channels, Multi-Channel Logging & Control Panel."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self._cfg_cache: dict[int, dict[str, dict]] = {}
        self._log_cache: dict[int, dict[str, int]] = {}
        # Sliding-window trackers: (guild_id, user_id) -> deque[...]
        self._msg_times: dict[tuple[int, int], deque[float]] = defaultdict(deque)
        self._chan_times: dict[tuple[int, int], deque[tuple[float, int]]] = defaultdict(deque)
        self._rep_msgs: dict[tuple[int, int], deque[tuple[float, str]]] = defaultdict(deque)
        self._mention_times: dict[tuple[int, int], deque[tuple[float, int]]] = defaultdict(deque)
        self._attach_times: dict[tuple[int, int], deque[tuple[float, int]]] = defaultdict(deque)
        self._emoji_times: dict[tuple[int, int], deque[tuple[float, int]]] = defaultdict(deque)
        self._line_times: dict[tuple[int, int], deque[tuple[float, int]]] = defaultdict(deque)

    async def reload_guild_cache(self, guild_id: int) -> None:
        self._cfg_cache[guild_id] = await get_all_module_configs(guild_id)
        self._log_cache[guild_id] = await get_log_routes(guild_id)

    async def _get_configs(self, guild_id: int) -> dict[str, dict]:
        if guild_id not in self._cfg_cache:
            await self.reload_guild_cache(guild_id)
        return self._cfg_cache[guild_id]

    async def _send_log(self, guild_id: int, log_key: str, embed: discord.Embed) -> None:
        if guild_id not in self._log_cache:
            await self.reload_guild_cache(guild_id)
        ch_id = self._log_cache[guild_id].get(log_key)
        if not ch_id:
            return
        ch = self.bot.get_channel(ch_id)
        if not isinstance(ch, discord.TextChannel):
            return
        try:
            await ch.send(embed=embed)
        except (discord.Forbidden, discord.HTTPException):
            pass

    @staticmethod
    def _is_ignored(member: discord.Member, channel_id: int, cfg: dict) -> bool:
        if member.guild_permissions.administrator:
            return True
        if channel_id in cfg.get("ignored_channels", []):
            return True
        role_ids = {r.id for r in member.roles}
        return bool(role_ids & set(cfg.get("ignored_roles", [])))

    async def _execute_action(
        self,
        message: discord.Message,
        module_key: str,
        reason_detail: str,
        cfg: dict,
    ) -> None:
        if not message.guild or not isinstance(message.author, discord.Member):
            return
        member = message.author
        action = cfg.get("action", "delete")
        timeout_sec = int(cfg.get("timeout_sec", 60))
        mod_name = MODULE_DEFS[module_key]["name"]

        if "delete" in action:
            try:
                await message.delete()
            except (discord.Forbidden, discord.HTTPException):
                pass

        if "warn" in action and self.bot.user:
            await add_warning(message.guild.id, member.id, self.bot.user.id, f"[AutoMod: {mod_name}] {reason_detail}")
            await self._check_warn_escalation(message.guild, member)

        if "timeout" in action:
            try:
                await member.timeout(timedelta(seconds=timeout_sec), reason=f"AutoMod ({mod_name}): {reason_detail}")
            except (discord.Forbidden, discord.HTTPException):
                pass

        if action == "kick":
            try:
                await member.kick(reason=f"AutoMod ({mod_name}): {reason_detail}")
            except (discord.Forbidden, discord.HTTPException):
                pass
        elif action == "ban":
            try:
                await member.ban(reason=f"AutoMod ({mod_name}): {reason_detail}", delete_message_seconds=60)
            except (discord.Forbidden, discord.HTTPException):
                pass

        embed = make_embed(
            f"🛡️  AutoMod Triggered — {mod_name}",
            f"**User:** {member.mention} (`{member.id}`)\n"
            f"**Channel:** {message.channel.mention}\n"
            f"**Action:** `{ACTION_LABELS.get(action, action)}`\n"
            f"**Reason:** {reason_detail}",
            discord.Color.orange(),
        )
        if message.content:
            embed.add_field(name="Message", value=message.content[:500], inline=False)
        await self._send_log(message.guild.id, "automod", embed)

    async def _check_warn_escalation(self, guild: discord.Guild, member: discord.Member) -> None:
        configs = await self._get_configs(guild.id)
        rec = configs.get("warns")
        if not rec or not rec.get("enabled"):
            return
        cfg = {**MODULE_DEFS["warns"]["defaults"], **rec.get("config", {})}
        if self._is_ignored(member, 0, cfg):
            return
        warns = await get_warnings(guild.id, member.id)
        cutoff = time.time() - int(cfg.get("window", 3600))
        recent = [w for w in warns if float(w.get("created_at", 0)) >= cutoff]
        if len(recent) < int(cfg.get("count", 3)):
            return
        action = cfg.get("action", "timeout")
        timeout_sec = int(cfg.get("timeout_sec", 600))
        if "timeout" in action:
            try:
                await member.timeout(timedelta(seconds=timeout_sec), reason="AutoMod: Warn threshold exceeded")
            except (discord.Forbidden, discord.HTTPException):
                pass
        elif action == "kick":
            try:
                await member.kick(reason="AutoMod: Warn threshold exceeded")
            except (discord.Forbidden, discord.HTTPException):
                pass
        elif action == "ban":
            try:
                await member.ban(reason="AutoMod: Warn threshold exceeded")
            except (discord.Forbidden, discord.HTTPException):
                pass
        await self._send_log(
            guild.id,
            "mod",
            make_embed(
                "⚠️  AutoMod Warn Escalation",
                f"**User:** {member.mention} (`{member.id}`)\n"
                f"**Recent Warns:** `{len(recent)}`\n"
                f"**Action:** `{ACTION_LABELS.get(action, action)}`",
                discord.Color.red(),
            ),
        )

    @staticmethod
    def _matches_special_mode(message: discord.Message, mode: str) -> bool:
        atts = message.attachments
        has_img_vid = any((a.content_type or "").startswith(("image/", "video/")) for a in atts)
        has_aud = any((a.content_type or "").startswith("audio/") for a in atts)
        has_url = bool(URL_RE.search(message.content or ""))
        if mode == "images_videos_audios":
            return has_img_vid or has_aud or has_url
        if mode == "images_videos":
            return has_img_vid or has_url
        if mode == "normal_text_spoilers":
            return not atts and not has_url and not message.stickers and message.poll is None
        if mode == "only_links":
            return has_url
        if mode == "only_emojis":
            stripped = CUSTOM_EMOJI_RE.sub("", UNICODE_EMOJI_RE.sub("", message.content or "")).strip()
            return bool(message.content) and not stripped and not atts
        return True

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if not message.guild or message.author.bot or not isinstance(message.author, discord.Member):
            return

        configs = await self._get_configs(message.guild.id)

        # 1. Special Channels check
        sp_rec = configs.get("special_channels")
        if sp_rec and sp_rec.get("enabled", True):
            sp_cfg = sp_rec.get("config", {})
            bypass_roles = set(sp_cfg.get("ignored_roles", []))
            is_bypassed = message.author.guild_permissions.administrator or bool({r.id for r in message.author.roles} & bypass_roles)
            if not is_bypassed:
                for mode_key, cids in sp_cfg.get("rules", {}).items():
                    if message.channel.id in cids and not self._matches_special_mode(message, mode_key):
                        try:
                            await message.delete()
                            await message.channel.send(
                                f"{message.author.mention}, this channel allows: **{SPECIAL_MODES.get(mode_key, mode_key)}**.",
                                delete_after=5,
                            )
                        except (discord.Forbidden, discord.HTTPException):
                            pass
                        await self._send_log(
                            message.guild.id,
                            "automod",
                            make_embed(
                                "📺  Special Channel Filter",
                                f"**User:** {message.author.mention}\n**Channel:** {message.channel.mention}\n"
                                f"**Rule:** `{SPECIAL_MODES.get(mode_key, mode_key)}`",
                                discord.Color.teal(),
                            ),
                        )
                        return

        now = time.time()
        uid_key = (message.guild.id, message.author.id)
        content = message.content or ""

        def _cfg_for(k: str) -> dict | None:
            rec = configs.get(k)
            if not rec or not rec.get("enabled"):
                return None
            merged = {**MODULE_DEFS[k]["defaults"], **rec.get("config", {})}
            if self._is_ignored(message.author, message.channel.id, merged):  # type: ignore[arg-type]
                return None
            return merged

        # 2. Spam
        if cfg := _cfg_for("spam"):
            dq = self._msg_times[uid_key]
            dq.append(now)
            win = int(cfg["window"])
            while dq and now - dq[0] > win:
                dq.popleft()
            if len(dq) >= int(cfg["count"]):
                dq.clear()
                await self._execute_action(message, "spam", f"Sent ≥ {cfg['count']} messages in {win}s", cfg)
                return

        # 3. Channel spam
        if cfg := _cfg_for("channel_spam"):
            dq_c = self._chan_times[uid_key]
            dq_c.append((now, message.channel.id))
            win = int(cfg["window"])
            while dq_c and now - dq_c[0][0] > win:
                dq_c.popleft()
            if len({cid for _, cid in dq_c}) >= int(cfg["count"]):
                dq_c.clear()
                await self._execute_action(message, "channel_spam", f"Spammed ≥ {cfg['count']} channels in {win}s", cfg)
                return

        # 4. Repeated messages
        if (cfg := _cfg_for("repeated")) and content.strip():
            norm = content.strip().lower()
            dq_r = self._rep_msgs[uid_key]
            dq_r.append((now, norm))
            win = int(cfg["window"])
            while dq_r and now - dq_r[0][0] > win:
                dq_r.popleft()
            if sum(1 for _, txt in dq_r if txt == norm) >= int(cfg["count"]):
                dq_r.clear()
                await self._execute_action(message, "repeated", f"Repeated same message ≥ {cfg['count']} times in {win}s", cfg)
                return

        # 5. Characters
        if (cfg := _cfg_for("characters")) and len(content) > int(cfg["max_chars"]):
            await self._execute_action(message, "characters", f"Message length {len(content)} > {cfg['max_chars']}", cfg)
            return

        # 6. Mentions
        if cfg := _cfg_for("mentions"):
            m_count = len(message.mentions) + len(message.role_mentions) + (1 if message.mention_everyone else 0)
            if m_count > 0:
                dq_m = self._mention_times[uid_key]
                dq_m.append((now, m_count))
                win = int(cfg["window"])
                while dq_m and now - dq_m[0][0] > win:
                    dq_m.popleft()
                total_m = sum(c for _, c in dq_m)
                if total_m >= int(cfg["count"]):
                    dq_m.clear()
                    await self._execute_action(message, "mentions", f"{total_m} mentions in {win}s", cfg)
                    return

        # 7. Attachments
        if (cfg := _cfg_for("attachments")) and message.attachments:
            dq_a = self._attach_times[uid_key]
            dq_a.append((now, len(message.attachments)))
            win = int(cfg["window"])
            while dq_a and now - dq_a[0][0] > win:
                dq_a.popleft()
            total_a = sum(c for _, c in dq_a)
            if total_a >= int(cfg["count"]):
                dq_a.clear()
                await self._execute_action(message, "attachments", f"{total_a} attachments in {win}s", cfg)
                return

        # 8. Emojis
        if (cfg := _cfg_for("emojis")) and content:
            e_count = len(CUSTOM_EMOJI_RE.findall(content)) + len(UNICODE_EMOJI_RE.findall(content))
            if e_count > 0:
                dq_e = self._emoji_times[uid_key]
                dq_e.append((now, e_count))
                win = int(cfg["window"])
                while dq_e and now - dq_e[0][0] > win:
                    dq_e.popleft()
                total_e = sum(c for _, c in dq_e)
                if total_e >= int(cfg["count"]):
                    dq_e.clear()
                    await self._execute_action(message, "emojis", f"{total_e} emojis in {win}s", cfg)
                    return

        # 9. Message lines
        if (cfg := _cfg_for("lines")) and content:
            l_count = content.count("\n") + 1
            if l_count > 1:
                dq_l = self._line_times[uid_key]
                dq_l.append((now, l_count))
                win = int(cfg["window"])
                while dq_l and now - dq_l[0][0] > win:
                    dq_l.popleft()
                total_l = sum(c for _, c in dq_l)
                if total_l >= int(cfg["count"]):
                    dq_l.clear()
                    await self._execute_action(message, "lines", f"{total_l} lines in {win}s", cfg)
                    return

        # 10. Capitalization
        if (cfg := _cfg_for("caps")) and content:
            letters = [c for c in content if c.isalpha()]
            if len(letters) >= int(cfg["min_len"]):
                pct = int((sum(1 for c in letters if c.isupper()) / len(letters)) * 100)
                if pct >= int(cfg["percent"]):
                    await self._execute_action(message, "caps", f"{pct}% uppercase letters", cfg)
                    return

        # 11. Words (exact whole-word matching so "rand" does not trigger on "brand")
        if (cfg := _cfg_for("words")) and cfg.get("words"):
            low = content.lower()
            hit = None
            for w in cfg["words"]:
                if not w:
                    continue
                if "*" in w:
                    pat = r"(?<!\w)" + re.escape(w).replace(r"\*", r"\w*") + r"(?!\w)"
                else:
                    pat = r"(?<!\w)" + re.escape(w) + r"(?!\w)"
                if re.search(pat, low):
                    hit = w
                    break
            if hit:
                await self._execute_action(message, "words", f"Blocked word matched: `{hit}`", cfg)
                return

        # 12. Links
        if (cfg := _cfg_for("links")) and content:
            exc = {d.lower() for d in cfg.get("exceptions", [])}
            for domain in URL_RE.findall(content):
                d_low = domain.lower()
                if not any(d_low == e or d_low.endswith(f".{e}") for e in exc):
                    await self._execute_action(message, "links", f"Disallowed link (`{domain}`)", cfg)
                    return

        # 13. Invites
        if (cfg := _cfg_for("invites")) and content:
            exc = {c.lower() for c in cfg.get("exceptions", [])}
            for code in INVITE_RE.findall(content):
                if code.lower() not in exc:
                    await self._execute_action(message, "invites", f"Discord invite (`{code}`)", cfg)
                    return

        # 14. Polls
        if (cfg := _cfg_for("polls")) and message.poll is not None:
            await self._execute_action(message, "polls", "Native Discord poll", cfg)
            return

        # 15. Zalgo
        if (cfg := _cfg_for("zalgo")) and content:
            marks = sum(1 for ch in content if unicodedata.category(ch) == "Mn")
            if marks >= int(cfg["threshold"]):
                await self._execute_action(message, "zalgo", f"Zalgo text ({marks} combining marks)", cfg)
                return

    # ── Multi-Channel Logging Listeners ───────────────────────────────────

    @staticmethod
    async def _find_audit_actor(
        guild: discord.Guild,
        action: discord.AuditLogAction,
        *,
        target_id: int | None = None,
        channel_id: int | None = None,
        max_age_sec: float = 10.0,
    ) -> tuple[discord.abc.User | None, str | None]:
        """Look up the recent audit log actor for delete/kick/disconnect/move events."""
        await asyncio.sleep(0.6)
        now = discord.utils.utcnow()
        try:
            async for entry in guild.audit_logs(limit=6, action=action):
                if (now - entry.created_at).total_seconds() > max_age_sec:
                    break
                if target_id is not None and (not entry.target or getattr(entry.target, "id", None) != target_id):
                    continue
                if channel_id is not None:
                    extra_ch = getattr(entry.extra, "channel", None)
                    if not extra_ch or getattr(extra_ch, "id", None) != channel_id:
                        continue
                return entry.user, entry.reason
        except (discord.Forbidden, discord.HTTPException):
            pass
        return None, None

    @commands.Cog.listener()
    async def on_message_delete(self, message: discord.Message) -> None:
        if not message.guild or message.author.bot:
            return
        actor, _ = await self._find_audit_actor(
            message.guild,
            discord.AuditLogAction.message_delete,
            target_id=message.author.id,
            channel_id=message.channel.id,
        )
        deleted_by = f"{actor.mention} (`{actor.id}`)" if actor else f"{message.author.mention} *(Author / Self)*"
        embed = make_embed(
            "🗑️  Message Deleted",
            f"**Author:** {message.author.mention} (`{message.author.id}`)\n"
            f"**Deleted By:** {deleted_by}\n"
            f"**Channel:** {message.channel.mention}\n"
            f"**Content:** {message.content[:1000] if message.content else '*No text / Attachment*'}",
            discord.Color.red(),
        )
        await self._send_log(message.guild.id, "delete_edit", embed)

    @commands.Cog.listener()
    async def on_message_edit(self, before: discord.Message, after: discord.Message) -> None:
        if not before.guild or before.author.bot or before.content == after.content:
            return
        embed = make_embed(
            "✏️  Message Edited",
            f"**Author:** {before.author.mention} (`{before.author.id}`)\n"
            f"**Channel:** {before.channel.mention} • [Jump]({after.jump_url})",
            discord.Color.gold(),
        )
        embed.add_field(name="Before", value=(before.content or "*Empty*")[:500], inline=False)
        embed.add_field(name="After", value=(after.content or "*Empty*")[:500], inline=False)
        await self._send_log(before.guild.id, "delete_edit", embed)

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        embed = make_embed(
            "📥  Member Joined",
            f"**Member:** {member.mention} (`{member.id}`)\n"
            f"**Account Created:** <t:{int(member.created_at.timestamp())}:R>\n"
            f"**Member Count:** `{member.guild.member_count}`",
            discord.Color.green(),
        )
        await self._send_log(member.guild.id, "join_leave", embed)

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member) -> None:
        actor, reason = await self._find_audit_actor(
            member.guild,
            discord.AuditLogAction.kick,
            target_id=member.id,
        )
        if actor:
            kick_embed = make_embed(
                "👢  Member Kicked",
                f"**Member:** {member} (`{member.id}`)\n"
                f"**Kicked By:** {actor.mention} (`{actor.id}`)\n"
                f"**Reason:** {reason or 'No reason provided'}\n"
                f"**Member Count:** `{member.guild.member_count}`",
                discord.Color.orange(),
            )
            await self._send_log(member.guild.id, "mod", kick_embed)
            await self._send_log(member.guild.id, "join_leave", kick_embed)
            return

        embed = make_embed(
            "📤  Member Left",
            f"**Member:** {member} (`{member.id}`)\n"
            f"**Member Count:** `{member.guild.member_count}`",
            discord.Color.dark_grey(),
        )
        await self._send_log(member.guild.id, "join_leave", embed)

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member) -> None:
        added = [r for r in after.roles if r not in before.roles]
        removed = [r for r in before.roles if r not in after.roles]
        if not added and not removed:
            return
        parts = [f"**Member:** {after.mention} (`{after.id}`)"]
        if added:
            parts.append("**Added:** " + ", ".join(r.mention for r in added))
        if removed:
            parts.append("**Removed:** " + ", ".join(r.mention for r in removed))
        await self._send_log(after.guild.id, "role", make_embed("🎭  Member Roles Updated", "\n".join(parts), discord.Color.blurple()))

    @commands.Cog.listener()
    async def on_voice_state_update(self, member: discord.Member, before: discord.VoiceState, after: discord.VoiceState) -> None:
        if before.channel == after.channel:
            return
        if not before.channel and after.channel:
            title = "🎙️  Joined Voice Channel"
            desc = f"**Member:** {member.mention} (`{member.id}`)\n**Channel:** {after.channel.mention}"
            color = discord.Color.green()
        elif before.channel and not after.channel:
            actor, _ = await self._find_audit_actor(
                member.guild,
                discord.AuditLogAction.member_disconnect,
                max_age_sec=8.0,
            )
            if actor and actor.id != member.id:
                title = "🔌  Disconnected from Voice"
                desc = (
                    f"**Member:** {member.mention} (`{member.id}`)\n"
                    f"**Channel:** {before.channel.mention}\n"
                    f"**Disconnected By:** {actor.mention} (`{actor.id}`)"
                )
                color = discord.Color.orange()
            else:
                title = "🎙️  Left Voice Channel"
                desc = f"**Member:** {member.mention} (`{member.id}`)\n**Channel:** {before.channel.mention}"
                color = discord.Color.red()
        else:
            actor, _ = await self._find_audit_actor(
                member.guild,
                discord.AuditLogAction.member_move,
                max_age_sec=8.0,
            )
            title = "🔀  Moved Voice Channel"
            desc = f"**Member:** {member.mention} (`{member.id}`)\n**Moved:** {before.channel.mention} → {after.channel.mention}"  # type: ignore[union-attr]
            if actor and actor.id != member.id:
                desc += f"\n**Moved By:** {actor.mention} (`{actor.id}`)"
            color = discord.Color.blurple()
        await self._send_log(member.guild.id, "voice", make_embed(title, desc, color))

    @commands.Cog.listener()
    async def on_command_completion(self, ctx: commands.Context) -> None:
        if not ctx.guild or ctx.author.bot or not ctx.command:
            return
        raw_args = ctx.message.content.split(None, 1)
        arg_str = raw_args[1][:400] if len(raw_args) > 1 else "*None*"
        embed = make_embed(
            "⌨️  Prefix Command Used",
            f"**Command:** `{ctx.prefix}{ctx.command.qualified_name}`\n"
            f"**User:** {ctx.author.mention} (`{ctx.author.id}`)\n"
            f"**Channel:** {ctx.channel.mention}\n"
            f"**Arguments:** `{arg_str}`",
            discord.Color.blurple(),
        )
        await self._send_log(ctx.guild.id, "bot", embed)

    @commands.Cog.listener()
    async def on_app_command_completion(
        self,
        interaction: discord.Interaction,
        command: app_commands.Command | app_commands.ContextMenu,
    ) -> None:
        if not interaction.guild:
            return
        opts = getattr(interaction.namespace, "__dict__", {}) or {}
        if opts:
            fmt_opts = ", ".join(f"{k}: `{str(v)[:60]}`" for k, v in opts.items())
        else:
            fmt_opts = "*None*"
        ch_txt = interaction.channel.mention if hasattr(interaction.channel, "mention") else "`Unknown`"
        embed = make_embed(
            "⚡  Slash Command Used",
            f"**Command:** `/{command.qualified_name}`\n"
            f"**User:** {interaction.user.mention} (`{interaction.user.id}`)\n"
            f"**Channel:** {ch_txt}\n"
            f"**Options:** {fmt_opts[:500]}",
            discord.Color.blurple(),
        )
        await self._send_log(interaction.guild.id, "bot", embed)

    @commands.Cog.listener()
    async def on_guild_channel_create(self, channel: discord.abc.GuildChannel) -> None:
        await self._send_log(channel.guild.id, "action", make_embed("➕  Channel Created", f"**Channel:** {channel.mention} (`{channel.name}`)", discord.Color.green()))

    @commands.Cog.listener()
    async def on_guild_channel_delete(self, channel: discord.abc.GuildChannel) -> None:
        await self._send_log(channel.guild.id, "action", make_embed("➖  Channel Deleted", f"**Channel:** `{channel.name}` (`{channel.id}`)", discord.Color.red()))

    @commands.Cog.listener()
    async def on_guild_role_create(self, role: discord.Role) -> None:
        await self._send_log(role.guild.id, "action", make_embed("🏷️  Role Created", f"**Role:** {role.mention} (`{role.id}`)", discord.Color.green()))

    @commands.Cog.listener()
    async def on_guild_role_delete(self, role: discord.Role) -> None:
        await self._send_log(role.guild.id, "action", make_embed("🏷️  Role Deleted", f"**Role:** `{role.name}` (`{role.id}`)", discord.Color.red()))

    @commands.Cog.listener()
    async def on_member_ban(self, guild: discord.Guild, user: discord.User | discord.Member) -> None:
        await self._send_log(guild.id, "mod", make_embed("🔨  Member Banned", f"**User:** {user} (`{user.id}`)", discord.Color.red()))

    @commands.Cog.listener()
    async def on_member_unban(self, guild: discord.Guild, user: discord.User) -> None:
        await self._send_log(guild.id, "mod", make_embed("🔓  Member Unbanned", f"**User:** {user} (`{user.id}`)", discord.Color.green()))

    # ── Commands to Open the Interactive Panel ────────────────────────────

    async def _open_panel(self, target: discord.Interaction | commands.Context, tab: str) -> None:
        guild = target.guild
        actor = target.user if isinstance(target, discord.Interaction) else target.author
        if not guild or not isinstance(actor, discord.Member):
            return
        if not (actor.guild_permissions.administrator or actor.guild_permissions.manage_guild):
            msg = "You need **Manage Server** or **Administrator** permission to use this panel."
            if isinstance(target, discord.Interaction):
                await target.response.send_message(msg, ephemeral=True)
            else:
                await target.reply(msg, delete_after=6, mention_author=False)
            return

        view = ConfigPanelView(self, guild, actor.id, tab=tab)
        await view.load_state()
        embed = view.build_embed()
        if isinstance(target, discord.Interaction):
            await target.response.send_message(embed=embed, view=view, ephemeral=True)
        else:
            await target.reply(embed=embed, view=view, mention_author=False)

    @app_commands.command(name="config", description="Open the interactive AutoMod, Special Channels & Logging panel.")
    @app_commands.guild_only()
    async def slash_config(self, interaction: discord.Interaction) -> None:
        await self._open_panel(interaction, "automod")

    @commands.command(name="config", aliases=["settings", "ampanel", "setup_panel"])
    @commands.guild_only()
    async def prefix_config(self, ctx: commands.Context) -> None:
        await self._open_panel(ctx, "automod")

    @app_commands.command(name="logs", description="Configure separate logging channels for AutoMod, Mod, Voice, Joins & more.")
    @app_commands.guild_only()
    async def slash_logs(self, interaction: discord.Interaction) -> None:
        await self._open_panel(interaction, "logs")

    @commands.command(name="logs", aliases=["logpanel", "setuplogs"])
    @commands.guild_only()
    async def prefix_logs(self, ctx: commands.Context) -> None:
        await self._open_panel(ctx, "logs")


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(AutoModPanel(bot))
