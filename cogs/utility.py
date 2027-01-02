"""Utility commands: help panel, avatar, banner, userinfo, serverinfo, ping, poll."""

import platform
import time
import discord
from discord import app_commands
from discord.ext import commands
from utils.db import get_guild_settings
from utils.helpers import make_embed, pad_lines

CATEGORY_META = {
    "Utility": ("<:tools:1577265706192470158>", "Utility", "Everyday tools, profiles & polls", discord.Color.blurple()),
    "Moderation": ("<a:Shielddd:1577266240777486386>", "Moderation", "Keep the server clean & orderly", discord.Color.orange()),
    "Security": ("<a:Checklock:1577266560806948904>", "Security", "Auto-mod & audit logging", discord.Color.red()),
    "Fun": ("<a:game_xd:1577266925954797599>", "1v1 & Duel Games", "RPS, Tic-Tac-Toe, Connect 4 & Duel", discord.Color.gold()),
    "Games": ("🕹️", "Party & Strategy", "Wordle, Trivia, Checkers, Mines & Imposter", discord.Color.purple()),
    "Community": ("🎁", "Community", "Giveaways & server role directory", discord.Color.magenta()),
    "Chat": ("<:1chat:1581658769769758730>", "Chat", "English & Hinglish conversation settings", discord.Color.green()),
    "Voice": ("🎙️", "Temp VC", "Custom VC panel & Join-to-Create", discord.Color.teal()),
    "Music": ("<a:rd_musicop_imp:1582667957975130275>", "Music", "High-quality VC music player & queue", discord.Color.purple()),
    "AutoModPanel": ("🛡️", "AutoMod & Logging", "Modular AutoMod rules, special channels & log routing", discord.Color.blurple()),
    "Quote": ("🖼️", "Quote Generator", "Reply 'quote' to turn messages into quote cards/GIFs", discord.Color.dark_grey()),
    "Stats": ("📊", "Stats & Analytics", "30-day message & voice activity cards and leaderboards", discord.Color.purple()),
}


def _format_cmd_signature(cmd: app_commands.Command | app_commands.Group) -> str:
    """Format a slash command or group with its required <arg> and optional [arg] parameters."""
    if isinstance(cmd, app_commands.Group):
        return f"/{cmd.name} <action>"
    params = [
        f"<{p.name}>" if p.required else f"[{p.name}]"
        for p in cmd.parameters
    ]
    return f"/{cmd.name}" + (f" {' '.join(params)}" if params else "")


def _build_help_embed(bot: commands.Bot, category: str | None = None) -> discord.Embed:
    """Build a clean, well-formatted command panel embed."""
    grouped: dict[str, list[app_commands.Command | app_commands.Group]] = {name: [] for name in CATEGORY_META}
    for cmd in sorted(bot.tree.get_commands(), key=lambda c: c.name):
        if not isinstance(cmd, (app_commands.Command, app_commands.Group)):
            continue
        binding = getattr(cmd, "binding", None)
        cog_name = binding.__class__.__name__ if binding else ("Voice" if cmd.name == "vc" else "Utility")
        grouped.setdefault(cog_name, []).append(cmd)

    if category and category in CATEGORY_META:
        emoji, title, subtitle, color = CATEGORY_META[category]
        cmds = grouped.get(category, [])
        lines = [
            f"<a:arrow_nc:1457455994438287505> **`{_format_cmd_signature(c)}`**\n\u3000{c.description}"
            for c in cmds
        ] or ["No commands available."]
        embed = make_embed(
            f"{emoji} {title}  •  {len(cmds)} commands",
            f"*{subtitle}*\n\u200b\n" + "\n\n".join(lines) + "\n\u200b",
            color,
        )
        embed.set_footer(text="<required>   •   [optional]   •   Use the dropdown below to switch categories")
    else:
        total = sum(len(v) for v in grouped.values())
        sections = (
            ("## 🛡️  Server & Safety", ("Utility", "Moderation", "Security")),
            ("## <a:dil_Music:1582667477161345147>  Voice & Community", ("Music", "Voice", "Community", "Chat")),
            ("## <:sp_gamer:1582669166664745132>  Games & Fun", ("Fun", "Games")),
        )
        blocks = [
            f"Your all-in-one server companion crafted by **@lowkey.kanha** — **{total}** slash commands across **9** modules.",
            "──────────────────",
        ]
        for sec_title, keys in sections:
            lines = []
            for key in keys:
                emoji, title, subtitle, _ = CATEGORY_META[key]
                count = len(grouped.get(key, []))
                lines.append(f"{emoji}  **{title}** (`{count}`)\n\u3000*{subtitle}*")
            blocks.append(f"{sec_title}\n\u200b\n" + "\n\n".join(lines))

        blocks.append(
            "## 📖  How to Browse\n\u200b\n"
            "Use the **dropdown below** to view commands & parameters, or `/info <command>` for full details."
        )
        embed = make_embed(
            "✨  Welcome to Evermore",
            "\n\n".join(blocks),
            discord.Color.teal(),
        )
        embed.set_footer(text="Evermore  •  Prefix & Slash commands supported")

    if bot.user:
        embed.set_thumbnail(url=bot.user.display_avatar.url)
    return embed


class CategorySelect(discord.ui.Select):
    """Dropdown menu to switch between command categories."""

    def __init__(self, bot: commands.Bot, author_id: int, active: str = "Overview") -> None:
        self.bot = bot
        self.author_id = author_id
        options = [
            discord.SelectOption(
                label="Overview",
                value="Overview",
                emoji="🏠",
                description="Welcome page & all command categories",
                default=(active == "Overview"),
            )
        ]
        options.extend(
            discord.SelectOption(
                label=title,
                value=key,
                emoji=emoji,
                description=subtitle,
                default=(key == active),
            )
            for key, (emoji, title, subtitle, _) in CATEGORY_META.items()
        )
        super().__init__(placeholder="Select a category...", min_values=1, max_values=1, options=options)

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message("Run `/help` to open your own command panel.", ephemeral=True)
            return

        selected = self.values[0]
        for opt in self.options:
            opt.default = opt.value == selected

        await interaction.response.edit_message(
            embed=_build_help_embed(self.bot, selected),
            view=self.view,
        )


class HelpView(discord.ui.View):
    """Interactive dropdown view for the /help command panel."""

    def __init__(self, bot: commands.Bot, author_id: int, active: str = "Overview") -> None:
        super().__init__(timeout=120)
        self.add_item(CategorySelect(bot, author_id, active))


POLL_EMOJIS = ["1️⃣", "2️⃣", "3️⃣", "4️⃣"]


def _build_poll_embed(
    question: str,
    options: list[str],
    votes: dict[int, int],
    author: discord.abc.User,
) -> discord.Embed:
    """Render a clean poll embed with live progress bars and vote counts."""
    total = len(votes)
    counts = [sum(1 for v in votes.values() if v == i) for i in range(len(options))]
    blocks: list[str] = []

    for i, opt in enumerate(options):
        count = counts[i]
        pct = round((count / total) * 100) if total else 0
        filled = round((pct / 100) * 12)
        bar = "█" * filled + "░" * (12 - filled)
        vote_word = "vote" if count == 1 else "votes"
        blocks.append(
            f"{POLL_EMOJIS[i]}  **{opt}**\n"
            f"`{bar}`  **{pct}%**  ({count} {vote_word})"
        )

    embed = make_embed(
        f"📊  {question}",
        "\u200b\n" + "\n\n".join(blocks) + "\n\u200b",
        discord.Color.gold(),
    )
    total_word = "vote" if total == 1 else "votes"
    embed.set_footer(
        text=f"Poll by {author.display_name}   •   {total} total {total_word}   •   Click a button to vote",
        icon_url=author.display_avatar.url,
    )
    return embed


class PollButton(discord.ui.Button):
    """Button for a single poll option."""

    def __init__(self, index: int, label_text: str) -> None:
        super().__init__(
            label=label_text[:45],
            emoji=POLL_EMOJIS[index],
            style=discord.ButtonStyle.secondary,
        )
        self.index = index

    async def callback(self, interaction: discord.Interaction) -> None:
        view: PollView = self.view  # type: ignore[assignment]
        uid = interaction.user.id
        if view.votes.get(uid) == self.index:
            del view.votes[uid]
        else:
            view.votes[uid] = self.index

        embed = _build_poll_embed(view.question, view.options, view.votes, view.author)
        await interaction.response.edit_message(embed=embed, view=view)


class ViewVotersButton(discord.ui.Button):
    """Ephemeral breakdown showing who voted for each option."""

    def __init__(self) -> None:
        super().__init__(
            label="View Voters",
            emoji="👥",
            style=discord.ButtonStyle.primary,
            row=1,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view: PollView = self.view  # type: ignore[assignment]
        if not view.votes:
            await interaction.response.send_message("No votes have been cast yet.", ephemeral=True)
            return

        embed = make_embed(f"👥  Voters — {view.question}", "", discord.Color.blurple())
        for i, opt in enumerate(view.options):
            voters = [f"<@{uid}>" for uid, choice in view.votes.items() if choice == i]
            if voters:
                shown = ", ".join(voters[:20])
                if len(voters) > 20:
                    shown += f" (+{len(voters) - 20} more)"
                value = shown
            else:
                value = "*No votes*"
            embed.add_field(name=f"{POLL_EMOJIS[i]}  {opt} ({len(voters)})", value=value, inline=False)

        await interaction.response.send_message(embed=embed, ephemeral=True)


class PollView(discord.ui.View):
    """Interactive button-based poll with live vote tracking."""

    def __init__(self, question: str, options: list[str], author: discord.abc.User) -> None:
        super().__init__(timeout=3600)
        self.question = question
        self.options = options
        self.author = author
        self.votes: dict[int, int] = {}
        for i, opt in enumerate(options):
            self.add_item(PollButton(i, opt))
        self.add_item(ViewVotersButton())


class ProfileMediaView(discord.ui.View):
    """Toggle between a member's Server Profile and Main Profile avatar/banner."""

    def __init__(
        self,
        *,
        kind: str,
        display_name: str,
        tag_str: str,
        author_icon: str,
        requester_name: str,
        requester_icon: str,
        color: discord.Color,
        server_url: str | None,
        main_url: str | None,
        initial_mode: str,
    ) -> None:
        super().__init__(timeout=180)
        self.kind = kind
        self.display_name = display_name
        self.tag_str = tag_str
        self.author_icon = author_icon
        self.requester_name = requester_name
        self.requester_icon = requester_icon
        self.color = color
        self.server_url = server_url
        self.main_url = main_url
        self.mode = initial_mode
        self._sync_buttons()

    def _sync_buttons(self) -> None:
        noun = "Avatar" if self.kind == "avatar" else "Banner"
        self.server_btn.label = f"Server {noun}"
        self.main_btn.label = f"Main {noun}"
        self.server_btn.disabled = self.server_url is None
        self.main_btn.disabled = self.main_url is None
        self.server_btn.style = (
            discord.ButtonStyle.primary if self.mode == "server" else discord.ButtonStyle.secondary
        )
        self.main_btn.style = (
            discord.ButtonStyle.primary if self.mode == "main" else discord.ButtonStyle.secondary
        )

    def build_embed(self) -> discord.Embed:
        is_av = self.kind == "avatar"
        emoji = "🖼️" if is_av else "🎨"
        noun = "Avatar" if is_av else "Banner"
        scope_label = "Server Profile" if self.mode == "server" else "Main Profile"
        url = self.server_url if self.mode == "server" else self.main_url

        links: list[str] = []
        if self.server_url:
            links.append(f"[Server {noun}]({self.server_url})")
        if self.main_url:
            links.append(f"[Main {noun}]({self.main_url})")

        embed = make_embed(
            f"{emoji} {self.display_name}'s {scope_label} {noun}",
            "  •  ".join(links) if links else "",
            self.color,
        )
        embed.set_author(name=self.tag_str, icon_url=self.author_icon)
        if url:
            embed.set_image(url=url)
        embed.set_footer(text=f"Requested by {self.requester_name}", icon_url=self.requester_icon)
        embed.timestamp = discord.utils.utcnow()
        return embed

    @discord.ui.button(label="Server", emoji="🏠", style=discord.ButtonStyle.secondary)
    async def server_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not self.server_url:
            await interaction.response.send_message("This user has no server-specific profile media.", ephemeral=True)
            return
        self.mode = "server"
        self._sync_buttons()
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    @discord.ui.button(label="Main", emoji="🌐", style=discord.ButtonStyle.secondary)
    async def main_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not self.main_url:
            await interaction.response.send_message("This user has no main profile media.", ephemeral=True)
            return
        self.mode = "main"
        self._sync_buttons()
        await interaction.response.edit_message(embed=self.build_embed(), view=self)


class Utility(commands.Cog):
    """Server and user utility slash commands."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @app_commands.command(name="help", description="Open the command panel listing all commands.")
    async def help_panel(self, interaction: discord.Interaction) -> None:
        embed = _build_help_embed(self.bot, "Overview")
        await interaction.response.send_message(embed=embed, view=HelpView(self.bot, interaction.user.id, "Overview"))

    def _build_cmd_info_embed(self, cmd_name: str, prefix: str, requester: discord.abc.User) -> discord.Embed | None:
        clean = cmd_name.lstrip("/.!").lower().strip()
        slash_cmd = next(
            (c for c in self.bot.tree.get_commands() if isinstance(c, (app_commands.Command, app_commands.Group)) and c.name == clean),
            None,
        )
        prefix_cmd = self.bot.get_command(clean)
        if not slash_cmd and not prefix_cmd:
            return None

        display_name = slash_cmd.name if slash_cmd else prefix_cmd.name  # type: ignore[union-attr]
        slash_binding = getattr(slash_cmd, "binding", None) if slash_cmd else None
        cog_name = (
            slash_binding.__class__.__name__
            if slash_binding
            else (prefix_cmd.cog.__class__.__name__ if prefix_cmd and prefix_cmd.cog else "Utility")
        )
        emoji, cat_title, _, color = CATEGORY_META.get(cog_name, ("✨", cog_name, "", discord.Color.blurple()))
        description = slash_cmd.description if slash_cmd else (prefix_cmd.help or "No description.")  # type: ignore[union-attr]

        embed = make_embed(f"{emoji} Command Info — `/{display_name}`", description, color)
        embed.add_field(name="📂 Category", value=f"{emoji} {cat_title}", inline=True)

        if slash_cmd:
            embed.add_field(name="⚡ Slash Syntax", value=f"`{_format_cmd_signature(slash_cmd)}`", inline=True)
        if prefix_cmd:
            alias_str = f" (aliases: {', '.join(f'`{prefix}{a}`' for a in prefix_cmd.aliases)})" if prefix_cmd.aliases else ""
            params_sig = _format_cmd_signature(slash_cmd).split(" ", 1)[1] if (slash_cmd and " " in _format_cmd_signature(slash_cmd)) else ""
            p_usage = f"{prefix}{prefix_cmd.name}" + (f" {params_sig}" if params_sig else "")
            embed.add_field(name="⌨️ Prefix Syntax", value=f"`{p_usage}`{alias_str}", inline=False)

        if isinstance(slash_cmd, app_commands.Command) and slash_cmd.parameters:
            param_lines = [
                f"<a:arrow_nc:1457455994438287505> **`{p.name}`** (*{'Required' if p.required else 'Optional'}*) — {p.description or 'No details'}"
                for p in slash_cmd.parameters
            ]
            embed.add_field(name="🧩 Parameters", value="\n".join(param_lines)[:1024], inline=False)

        if self.bot.user:
            embed.set_thumbnail(url=self.bot.user.display_avatar.url)
        embed.set_footer(text=f"Requested by {requester.name}", icon_url=requester.display_avatar.url)
        embed.timestamp = discord.utils.utcnow()
        return embed

    @app_commands.command(name="info", description="View detailed usage, syntax, and parameters for any command.")
    @app_commands.describe(command="The command name to inspect (e.g. ban, timeout, ship, help)")
    async def cmd_info(self, interaction: discord.Interaction, command: str) -> None:
        prefix = "!"
        if interaction.guild:
            settings = await get_guild_settings(interaction.guild.id)
            prefix = settings.get("command_prefix") or "!"
        embed = self._build_cmd_info_embed(command, prefix, interaction.user)
        if not embed:
            await interaction.response.send_message(f"Command `{command}` not found. Check `/help` for all commands.", ephemeral=True)
            return
        await interaction.response.send_message(embed=embed)

    @cmd_info.autocomplete("command")
    async def cmd_info_autocomplete(self, interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
        cur = current.lstrip("/").lower()
        matches = [c.name for c in sorted(self.bot.tree.get_commands(), key=lambda x: x.name) if cur in c.name]
        return [app_commands.Choice(name=f"/{name}", value=name) for name in matches[:25]]

    @commands.command(name="info", aliases=["cmdinfo"])
    async def prefix_cmd_info(self, ctx: commands.Context, command: str) -> None:
        prefix = ctx.prefix or "!"
        embed = self._build_cmd_info_embed(command, prefix, ctx.author)
        if not embed:
            await ctx.reply(f"Command `{command}` not found. Check `{prefix}help`.", delete_after=8)
            return
        await ctx.reply(embed=embed, mention_author=False)

    @commands.command(name="help", aliases=["cmds", "commands"])
    async def prefix_help(self, ctx: commands.Context) -> None:
        embed = _build_help_embed(self.bot, "Overview")
        await ctx.reply(embed=embed, view=HelpView(self.bot, ctx.author.id, "Overview"), mention_author=False)

    def _build_ping_embed(self, requester: discord.abc.User, ws_ms: int, resp_ms: int) -> discord.Embed:
        status = "🟢 Excellent" if ws_ms < 100 else "🟡 Good" if ws_ms < 200 else "🔴 High"
        color = discord.Color.green() if ws_ms < 100 else discord.Color.gold() if ws_ms < 200 else discord.Color.red()
        embed = make_embed("🏓  Pong!", "Live gateway & API response health.", color=color)
        embed.add_field(
            name="📡  Latency Stats",
            value=pad_lines(
                f"**WebSocket Latency:** `{ws_ms} ms`",
                f"**Response Time (API):** `{resp_ms} ms`",
                f"**Connection:** {status}",
            ),
            inline=False,
        )
        embed.set_footer(text=f"Requested by {requester.name}", icon_url=requester.display_avatar.url)
        embed.timestamp = discord.utils.utcnow()
        return embed

    @commands.command(name="ping")
    async def prefix_ping(self, ctx: commands.Context) -> None:
        ws_ms = round(self.bot.latency * 1000)
        t0 = time.perf_counter()
        msg = await ctx.reply(embed=self._build_ping_embed(ctx.author, ws_ms, 0), mention_author=False)
        resp_ms = round((time.perf_counter() - t0) * 1000)
        await msg.edit(embed=self._build_ping_embed(ctx.author, ws_ms, resp_ms))

    async def _build_avatar_view(
        self,
        guild: discord.Guild | None,
        target: discord.User | discord.Member,
        requester: discord.abc.User,
        scope: str | None = None,
    ) -> ProfileMediaView:
        member = target if isinstance(target, discord.Member) else (guild.get_member(target.id) if guild else None)
        if member is None and guild is not None:
            try:
                member = await guild.fetch_member(target.id)
            except discord.HTTPException:
                member = None
        server_url = member.guild_avatar.with_size(1024).url if (member and member.guild_avatar) else None
        main_asset = target.avatar or target.default_avatar
        main_url = main_asset.with_size(1024).url if main_asset else None
        color = member.color if (member and member.color.value != 0) else discord.Color.blurple()
        if scope == "server" and server_url:
            mode = "server"
        elif scope == "main" and main_url:
            mode = "main"
        else:
            mode = "server" if server_url else "main"
        return ProfileMediaView(
            kind="avatar",
            display_name=(member or target).display_name,
            tag_str=str(target),
            author_icon=(member or target).display_avatar.url,
            requester_name=requester.name,
            requester_icon=requester.display_avatar.url,
            color=color,
            server_url=server_url,
            main_url=main_url,
            initial_mode=mode,
        )

    async def _build_banner_view(
        self,
        guild: discord.Guild | None,
        target: discord.User | discord.Member,
        requester: discord.abc.User,
        scope: str | None = None,
    ) -> tuple[ProfileMediaView | None, str]:
        member = target if isinstance(target, discord.Member) else (guild.get_member(target.id) if guild else None)
        if guild is not None:
            try:
                member = await guild.fetch_member(target.id)
            except discord.HTTPException:
                pass
        fetched = await self.bot.fetch_user(target.id)
        server_url = member.guild_banner.with_size(1024).url if (member and member.guild_banner) else None
        main_url = fetched.banner.with_size(1024).url if fetched.banner else None
        if not server_url and not main_url:
            return None, fetched.display_name
        if scope == "server":
            if not server_url:
                return None, f"{fetched.display_name} does not have a server-specific banner."
            mode = "server"
        elif scope == "main":
            if not main_url:
                return None, f"{fetched.display_name} does not have a main profile banner."
            mode = "main"
        else:
            mode = "server" if server_url else "main"
        color = member.color if (member and member.color.value != 0) else discord.Color.blurple()
        return (
            ProfileMediaView(
                kind="banner",
                display_name=(member or fetched).display_name,
                tag_str=str(fetched),
                author_icon=(member or fetched).display_avatar.url,
                requester_name=requester.name,
                requester_icon=requester.display_avatar.url,
                color=color,
                server_url=server_url,
                main_url=main_url,
                initial_mode=mode,
            ),
            "",
        )

    @commands.command(name="avatar", aliases=["av", "pfp"])
    async def prefix_avatar(
        self,
        ctx: commands.Context,
        user: discord.Member | discord.User | None = None,
        scope: str | None = None,
    ) -> None:
        target = user or ctx.author
        sc = scope.lower() if scope and scope.lower() in ("server", "main") else None
        view = await self._build_avatar_view(ctx.guild, target, ctx.author, sc)
        await ctx.reply(embed=view.build_embed(), view=view, mention_author=False)

    @commands.command(name="banner")
    async def prefix_banner(
        self,
        ctx: commands.Context,
        user: discord.Member | discord.User | None = None,
        scope: str | None = None,
    ) -> None:
        target = user or ctx.author
        sc = scope.lower() if scope and scope.lower() in ("server", "main") else None
        view, err = await self._build_banner_view(ctx.guild, target, ctx.author, sc)
        if not view:
            msg = err if "does not have" in err else f"**{err}** does not have a server or main profile banner."
            await ctx.reply(embed=make_embed("No Banner Found", msg, discord.Color.dark_grey()), mention_author=False)
            return
        await ctx.reply(embed=view.build_embed(), view=view, mention_author=False)

    @commands.command(name="membercount", aliases=["mc"])
    @commands.guild_only()
    async def prefix_membercount(self, ctx: commands.Context) -> None:
        if not ctx.guild:
            return
        humans = sum(1 for m in ctx.guild.members if not m.bot)
        bots = sum(1 for m in ctx.guild.members if m.bot)
        total = ctx.guild.member_count or len(ctx.guild.members)
        embed = make_embed(
            f"👥  {ctx.guild.name} — Member Count",
            f"**Members:** {humans:,}\n**Bots:** {bots:,}\n**Total:** {total:,}",
            discord.Color.teal(),
        )
        if ctx.guild.icon:
            embed.set_thumbnail(url=ctx.guild.icon.url)
        embed.set_footer(text=f"Requested by {ctx.author.name}", icon_url=ctx.author.display_avatar.url)
        embed.timestamp = discord.utils.utcnow()
        await ctx.reply(embed=embed, mention_author=False)

    def _build_botinfo_embed(self, requester: discord.abc.User, prefix: str) -> discord.Embed:
        """Build a well-padded Bot Info embed."""
        bot_user = self.bot.user
        total_members = sum(g.member_count or 0 for g in self.bot.guilds)
        total_cmds = len(self.bot.tree.get_commands())
        latency_ms = round(self.bot.latency * 1000)
        start_time = getattr(self.bot, "start_time", discord.utils.utcnow())

        embed = make_embed(
            "✨  Evermore — Bot Information",
            "Custom-built all-in-one server companion crafted by **@lowkey.kanha**.",
            discord.Color.teal(),
        )
        if bot_user:
            embed.set_author(name=bot_user.name, icon_url=bot_user.display_avatar.url)
            embed.set_thumbnail(url=bot_user.display_avatar.url)

        embed.add_field(
            name="🤖  Bot Identity",
            value=pad_lines(
                f"**Name:** {bot_user.mention if bot_user else 'Evermore'}   •   **ID:** `{bot_user.id if bot_user else 'Unknown'}`",
                f"**Creator:** `@lowkey.kanha`   •   **Prefix:** `{prefix}`  &  `/`",
            ),
            inline=False,
        )
        embed.add_field(
            name="📊  Live Stats",
            value=pad_lines(
                f"**Servers:** `{len(self.bot.guilds)}`   •   **Users:** `{total_members:,}`",
                f"**Commands:** `{total_cmds}`   •   **Ping:** `{latency_ms} ms`",
            ),
            inline=False,
        )
        embed.add_field(
            name="⚙️  System & Runtime",
            value=pad_lines(
                f"**Online Since:** {discord.utils.format_dt(start_time, style='R')}",
                f"**Python:** `{platform.python_version()}`   •   **discord.py:** `{discord.__version__}`",
            ),
            inline=False,
        )
        embed.set_footer(text=f"Requested by {requester.name}", icon_url=requester.display_avatar.url)
        embed.timestamp = discord.utils.utcnow()
        return embed

    @commands.command(name="botinfo", aliases=["bi"])
    async def prefix_botinfo(self, ctx: commands.Context) -> None:
        prefix = "!"
        if ctx.guild:
            settings = await get_guild_settings(ctx.guild.id)
            prefix = settings.get("command_prefix") or "!"
        await ctx.reply(embed=self._build_botinfo_embed(ctx.author, prefix), mention_author=False)

    @app_commands.command(name="ping", description="Check the bot's gateway & API response latency.")
    async def ping(self, interaction: discord.Interaction) -> None:
        ws_ms = round(self.bot.latency * 1000)
        t0 = time.perf_counter()
        await interaction.response.defer(ephemeral=True)
        resp_ms = round((time.perf_counter() - t0) * 1000)
        await interaction.followup.send(embed=self._build_ping_embed(interaction.user, ws_ms, resp_ms), ephemeral=True)

    @app_commands.command(name="botinfo", description="View information and live stats about Evermore.")
    async def botinfo(self, interaction: discord.Interaction) -> None:
        prefix = "!"
        if interaction.guild:
            settings = await get_guild_settings(interaction.guild.id)
            prefix = settings.get("command_prefix") or "!"
        await interaction.response.send_message(embed=self._build_botinfo_embed(interaction.user, prefix))

    @app_commands.command(name="avatar", description="View a user's server or main profile picture.")
    @app_commands.describe(
        user="The member whose avatar you want to view",
        scope="Show Server Profile or Main Profile avatar",
    )
    @app_commands.choices(
        scope=[
            app_commands.Choice(name="Server Profile", value="server"),
            app_commands.Choice(name="Main Profile", value="main"),
        ]
    )
    async def avatar(
        self,
        interaction: discord.Interaction,
        user: discord.Member | None = None,
        scope: app_commands.Choice[str] | None = None,
    ) -> None:
        target = user or interaction.user
        view = await self._build_avatar_view(
            interaction.guild,
            target,
            interaction.user,
            scope.value if scope else None,
        )
        await interaction.response.send_message(embed=view.build_embed(), view=view)

    @app_commands.command(name="banner", description="View a user's server or main profile banner.")
    @app_commands.describe(
        user="The user whose banner you want to view",
        scope="Show Server Profile or Main Profile banner",
    )
    @app_commands.choices(
        scope=[
            app_commands.Choice(name="Server Profile", value="server"),
            app_commands.Choice(name="Main Profile", value="main"),
        ]
    )
    async def banner(
        self,
        interaction: discord.Interaction,
        user: discord.User | None = None,
        scope: app_commands.Choice[str] | None = None,
    ) -> None:
        target = user or interaction.user
        await interaction.response.defer()
        view, err = await self._build_banner_view(
            interaction.guild,
            target,
            interaction.user,
            scope.value if scope else None,
        )
        if not view:
            msg = err if "does not have" in err else f"**{err}** does not have a server or main profile banner."
            await interaction.followup.send(
                embed=make_embed("No Banner Found", msg, discord.Color.dark_grey()),
                ephemeral=True,
            )
            return
        await interaction.followup.send(embed=view.build_embed(), view=view)

    @app_commands.command(name="userinfo", description="View detailed info about a member.")
    @app_commands.describe(user="The member to inspect")
    async def userinfo(
        self,
        interaction: discord.Interaction,
        user: discord.Member | None = None,
    ) -> None:
        target = user or interaction.user
        color = (
            target.color
            if isinstance(target, discord.Member) and target.color.value != 0
            else discord.Color.blurple()
        )
        embed = make_embed(
            f"🔍 User Info: {target.name}",
            f"Details about {target.mention}",
            color,
        )
        embed.set_thumbnail(url=target.display_avatar.url)

        embed.add_field(
            name="🧾  Basic Info",
            value=pad_lines(
                f"**ID:** `{target.id}`",
                f"**Username:** `{target.name}`",
                f"**Display Name:** {target.display_name}",
                f"**Bot:** {'Yes' if target.bot else 'No'}",
            ),
            inline=False,
        )

        created_rel = discord.utils.format_dt(target.created_at, style="R")
        created_full = discord.utils.format_dt(target.created_at, style="f")
        ts_lines = []
        if isinstance(target, discord.Member) and target.joined_at:
            joined_rel = discord.utils.format_dt(target.joined_at, style="R")
            joined_full = discord.utils.format_dt(target.joined_at, style="f")
            ts_lines.append(f"**Joined:** {joined_rel}  •  {joined_full}")
        ts_lines.append(f"**Created:** {created_rel}  •  {created_full}")
        embed.add_field(name="📅  Timestamps", value=pad_lines(*ts_lines), inline=False)

        if isinstance(target, discord.Member):
            boosting = (
                f"Since {discord.utils.format_dt(target.premium_since, style='R')}"
                if target.premium_since
                else "No"
            )
            embed.add_field(name="⚡ Boosting", value=boosting, inline=False)

            roles = [r.mention for r in target.roles if not r.is_default()]
            if roles:
                role_text = ""
                shown = 0
                for mention in roles:
                    candidate = f"{role_text} {mention}".strip()
                    if len(candidate) > 980:
                        role_text += f" (+{len(roles) - shown} more)"
                        break
                    role_text = candidate
                    shown += 1
            else:
                role_text = "None"
            embed.add_field(name=f"🎭 Roles [{len(roles)}]", value=role_text, inline=False)

            top_role = target.top_role.mention if not target.top_role.is_default() else "None"
            embed.add_field(name="🏆 Top Role", value=top_role, inline=False)

        embed.set_footer(
            text=f"Requested by {interaction.user.name}",
            icon_url=interaction.user.display_avatar.url,
        )
        embed.timestamp = discord.utils.utcnow()
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="serverinfo", description="View information about this server.")
    @app_commands.guild_only()
    async def serverinfo(self, interaction: discord.Interaction) -> None:
        guild = interaction.guild
        if not guild:
            return

        description = guild.description or (
            f"🌙 Welcome to **{guild.name}**, a place where friendships flourish and creativity finds a home. ✨"
        )
        embed = make_embed("📊 Server Information", description, discord.Color.teal())
        icon_url = guild.icon.url if guild.icon else None
        embed.set_author(name=guild.name, icon_url=icon_url)
        if icon_url:
            embed.set_thumbnail(url=icon_url)

        created_rel = discord.utils.format_dt(guild.created_at, style="R")
        created_full = discord.utils.format_dt(guild.created_at, style="f")
        embed.add_field(
            name="📜  General Info",
            value=pad_lines(
                f"**Name:** {guild.name}",
                f"**Server ID:** `{guild.id}`",
                f"**Owner:** <@{guild.owner_id}>",
                f"**Created:** {created_rel}  •  {created_full}",
            ),
            inline=False,
        )
        embed.add_field(
            name="👥  Members & Roles",
            value=pad_lines(
                f"**Members:** `{guild.member_count or 'Unknown'}`   •   **Roles:** `{len(guild.roles)}`",
                f"**Verification:** `{guild.verification_level.name}`",
            ),
            inline=False,
        )
        embed.add_field(
            name="💎  Boost Status",
            value=pad_lines(
                f"**Level:** `{guild.premium_tier}`   •   **Boosts:** `{guild.premium_subscription_count}`",
                f"**AFK Timeout:** `{guild.afk_timeout} sec`",
            ),
            inline=False,
        )
        embed.add_field(
            name="📁  Channels",
            value=pad_lines(
                f"**Text:** `{len(guild.text_channels)}`   •   **Voice:** `{len(guild.voice_channels)}`   •   **Categories:** `{len(guild.categories)}`",
            ),
            inline=False,
        )
        embed.set_footer(
            text=f"Requested by {interaction.user.name}",
            icon_url=interaction.user.display_avatar.url,
        )
        embed.timestamp = discord.utils.utcnow()
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="membercount", description="View the server's member count excluding bots.")
    @app_commands.guild_only()
    async def membercount(self, interaction: discord.Interaction) -> None:
        guild = interaction.guild
        if not guild:
            return

        humans = sum(1 for m in guild.members if not m.bot)
        bots = sum(1 for m in guild.members if m.bot)
        total = guild.member_count or len(guild.members)

        embed = make_embed(
            f"👥  {guild.name} — Member Count",
            pad_lines(
                f"**Members:** `{humans:,}`",
                f"**Bots:** `{bots:,}`",
                f"**Total:** `{total:,}`",
            ),
            discord.Color.teal(),
        )
        if guild.icon:
            embed.set_thumbnail(url=guild.icon.url)
        embed.set_footer(
            text=f"Requested by {interaction.user.name}",
            icon_url=interaction.user.display_avatar.url,
        )
        embed.timestamp = discord.utils.utcnow()
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="poll", description="Create a quick poll with up to 4 options.")
    @app_commands.describe(
        question="Poll question",
        option1="First option",
        option2="Second option",
        option3="Optional third option",
        option4="Optional fourth option",
    )
    async def poll(
        self,
        interaction: discord.Interaction,
        question: str,
        option1: str,
        option2: str,
        option3: str | None = None,
        option4: str | None = None,
    ) -> None:
        options = [opt for opt in (option1, option2, option3, option4) if opt]
        view = PollView(question, options, interaction.user)
        embed = _build_poll_embed(question, options, view.votes, interaction.user)
        await interaction.response.send_message(embed=embed, view=view)

    @commands.command(name="userinfo", aliases=["ui"])
    async def prefix_userinfo(self, ctx: commands.Context, user: discord.Member | None = None) -> None:
        target = user or ctx.author
        color = target.color if isinstance(target, discord.Member) and target.color.value != 0 else discord.Color.blurple()
        embed = make_embed(f"🔍 User Info: {target.name}", f"Details about {target.mention}", color)
        embed.set_thumbnail(url=target.display_avatar.url)
        embed.add_field(
            name="🧾  Basic Info",
            value=pad_lines(
                f"**ID:** `{target.id}`",
                f"**Username:** `{target.name}`",
                f"**Display Name:** {target.display_name}",
                f"**Bot:** {'Yes' if target.bot else 'No'}",
            ),
            inline=False,
        )
        created_rel = discord.utils.format_dt(target.created_at, style="R")
        created_full = discord.utils.format_dt(target.created_at, style="f")
        ts_lines = []
        if isinstance(target, discord.Member) and target.joined_at:
            ts_lines.append(f"**Joined:** {discord.utils.format_dt(target.joined_at, style='R')}  •  {discord.utils.format_dt(target.joined_at, style='f')}")
        ts_lines.append(f"**Created:** {created_rel}  •  {created_full}")
        embed.add_field(name="📅  Timestamps", value=pad_lines(*ts_lines), inline=False)
        if isinstance(target, discord.Member):
            boosting = f"Since {discord.utils.format_dt(target.premium_since, style='R')}" if target.premium_since else "No"
            embed.add_field(name="⚡ Boosting", value=boosting, inline=False)
            roles = [r.mention for r in target.roles if not r.is_default()]
            role_text = " ".join(roles[:20]) + (f" (+{len(roles) - 20} more)" if len(roles) > 20 else "") if roles else "None"
            embed.add_field(name=f"🎭 Roles [{len(roles)}]", value=role_text[:1024], inline=False)
            embed.add_field(name="🏆 Top Role", value=target.top_role.mention if not target.top_role.is_default() else "None", inline=False)
        embed.set_footer(text=f"Requested by {ctx.author.name}", icon_url=ctx.author.display_avatar.url)
        embed.timestamp = discord.utils.utcnow()
        await ctx.reply(embed=embed, mention_author=False)

    @commands.command(name="serverinfo", aliases=["si"])
    @commands.guild_only()
    async def prefix_serverinfo(self, ctx: commands.Context) -> None:
        guild = ctx.guild
        if not guild:
            return
        desc = guild.description or f"🌙 Welcome to **{guild.name}**, a place where friendships flourish and creativity finds a home. ✨"
        embed = make_embed("📊 Server Information", desc, discord.Color.teal())
        icon_url = guild.icon.url if guild.icon else None
        embed.set_author(name=guild.name, icon_url=icon_url)
        if icon_url:
            embed.set_thumbnail(url=icon_url)
        embed.add_field(
            name="📜  General Info",
            value=pad_lines(
                f"**Name:** {guild.name}",
                f"**Server ID:** `{guild.id}`",
                f"**Owner:** <@{guild.owner_id}>",
                f"**Created:** {discord.utils.format_dt(guild.created_at, style='R')}  •  {discord.utils.format_dt(guild.created_at, style='f')}",
            ),
            inline=False,
        )
        embed.add_field(
            name="👥  Members & Roles",
            value=pad_lines(
                f"**Members:** `{guild.member_count or 'Unknown'}`   •   **Roles:** `{len(guild.roles)}`",
                f"**Verification:** `{guild.verification_level.name}`",
            ),
            inline=False,
        )
        embed.add_field(
            name="💎  Boost Status",
            value=pad_lines(
                f"**Level:** `{guild.premium_tier}`   •   **Boosts:** `{guild.premium_subscription_count}`",
                f"**AFK Timeout:** `{guild.afk_timeout} sec`",
            ),
            inline=False,
        )
        embed.add_field(
            name="📁  Channels",
            value=pad_lines(
                f"**Text:** `{len(guild.text_channels)}`   •   **Voice:** `{len(guild.voice_channels)}`   •   **Categories:** `{len(guild.categories)}`",
            ),
            inline=False,
        )
        embed.set_footer(text=f"Requested by {ctx.author.name}", icon_url=ctx.author.display_avatar.url)
        embed.timestamp = discord.utils.utcnow()
        await ctx.reply(embed=embed, mention_author=False)

    @commands.command(name="poll")
    async def prefix_poll(self, ctx: commands.Context, *, raw: str) -> None:
        parts = [p.strip() for p in raw.split("|") if p.strip()]
        if len(parts) < 3:
            await ctx.reply(f"Format: `{ctx.prefix}poll Question | Option 1 | Option 2 [| Option 3 | Option 4]`", delete_after=10)
            return
        question, options = parts[0], parts[1:5]
        view = PollView(question, options, ctx.author)
        embed = _build_poll_embed(question, options, view.votes, ctx.author)
        await ctx.reply(embed=embed, view=view, mention_author=False)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Utility(bot))
