"""High-quality VC music player powered by Lavalink (wavelink) with Spotify-inspired UI."""

import asyncio
from collections import deque
from dataclasses import dataclass, field
import json
import os
import random
import re
import time
import xml.etree.ElementTree as ET
import aiohttp
import discord
from discord import app_commands
from discord.ext import commands, tasks
import wavelink
from utils.helpers import make_embed

EMPTY_VC_TIMEOUT_SEC = 60
PROGRESS_UPDATE_INTERVAL_SEC = 10

ACCENT_PLAYING = discord.Color(0x9146FF)
ACCENT_PAUSED = discord.Color(0x6C4ACB)
ACCENT_IDLE = discord.Color(0x292442)
VC_STATUS_EMOJI = "<a:Madira_musicvibe:1584579687588298883>"

DEFAULT_LAVALINK_NODES: list[tuple[str, str]] = [
    ("https://lavalinkv4.serenetia.com:443", "https://seretia.link/discord"),
    ("https://lavalink-v4.triniumhost.com:443", "free"),
    ("https://lava-v4.millohost.my.id:443", "https://discord.gg/mjS5J2K3ep"),
]


def _format_duration(seconds: int | float | None) -> str:
    if not seconds or seconds <= 0:
        return "Live"
    total = int(seconds)
    hrs, rem = divmod(total, 3600)
    mins, secs = divmod(rem, 60)
    if hrs:
        return f"{hrs}:{mins:02d}:{secs:02d}"
    return f"{mins:02d}:{secs:02d}"


@dataclass
class Track:
    title: str
    webpage_url: str
    requester_id: int
    duration: int | None = None
    uploader: str = "Unknown"
    thumbnail: str | None = None
    playable: wavelink.Playable | None = None
    fallback_tried: bool = False


@dataclass
class GuildMusicState:
    guild_id: int
    queue: deque[Track] = field(default_factory=deque)
    current: Track | None = None
    volume: float = 1.0
    loop_mode: str = "off"  # "off" | "track" | "queue"
    shuffle_enabled: bool = False
    panel_message: discord.Message | None = None
    text_channel: discord.abc.Messageable | None = None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    empty_task: asyncio.Task | None = None
    progress_task: asyncio.Task | None = None
    last_vc_status: str | None = None
    suppress_next_end: bool = False


def _playable_to_track(playable: wavelink.Playable, requester_id: int) -> Track:
    """Convert a wavelink.Playable into our Track dataclass."""
    duration_sec = None if playable.is_stream else max(0, int((playable.length or 0) // 1000))
    return Track(
        title=(playable.title or "Unknown Track")[:120],
        webpage_url=playable.uri or "https://www.youtube.com",
        requester_id=requester_id,
        duration=duration_sec,
        uploader=(playable.author or "Unknown")[:60],
        thumbnail=playable.artwork,
        playable=playable,
    )


def _get_playback_position(state: GuildMusicState, player: wavelink.Player | None) -> int:
    """Return current elapsed playback position in seconds from Lavalink."""
    if not state.current or not player:
        return 0
    secs = max(0, int((player.position or 0) // 1000))
    if state.current.duration and state.current.duration > 0:
        secs = min(secs, int(state.current.duration))
    return secs


def _build_progress_bar(elapsed: int, duration: int | None, width: int = 12) -> str:
    """Render a clean Spotify-inspired Unicode progress bar with timestamps."""
    if not duration or duration <= 0:
        bar = "▰" * width
        return f"{bar}\n`{_format_duration(elapsed)}`                 `LIVE`"
    ratio = max(0.0, min(1.0, elapsed / duration))
    filled = int(round(ratio * width))
    if elapsed > 0 and filled == 0:
        filled = 1
    bar = ("▰" * filled) + ("▱" * (width - filled))
    return f"{bar}\n`{_format_duration(elapsed)}`                 `{_format_duration(duration)}`"


def _build_player_embed(state: GuildMusicState, player: wavelink.Player | None) -> discord.Embed:
    """Build the Spotify-inspired dark-purple Now Playing embed."""
    track = state.current
    if not track:
        embed = discord.Embed(
            title="🎵 NOW PLAYING",
            description="No track is currently playing.\nUse `/play` or click **➕ Add Song** below to start listening.",
            color=ACCENT_IDLE,
        )
        embed.add_field(name="✦ UP NEXT", value="Nothing queued.", inline=False)
        embed.set_footer(text="Evermore Music • Auto-leaves after 1m when VC is empty")
        return embed

    is_paused = bool(player and player.paused)
    elapsed = _get_playback_position(state, player)
    progress = _build_progress_bar(elapsed, track.duration)
    loop_labels = {"off": "Off", "track": "Track", "queue": "Queue"}

    embed = discord.Embed(
        title="⏸️ PAUSED" if is_paused else "🎵 NOW PLAYING",
        description=(
            f"**[{track.title}]({track.webpage_url})**\n"
            f"{track.uploader}\n\n"
            f"{progress}"
        ),
        color=ACCENT_PAUSED if is_paused else ACCENT_PLAYING,
    )
    if track.thumbnail:
        embed.set_thumbnail(url=track.thumbnail)

    embed.add_field(name="🔊 Volume", value=f"`{int(round(state.volume * 100))}%`", inline=True)
    embed.add_field(name="🔁 Loop", value=f"`{loop_labels.get(state.loop_mode, 'Off')}`", inline=True)
    embed.add_field(name="🔀 Shuffle", value=f"`{'On' if state.shuffle_enabled else 'Off'}`", inline=True)

    embed.add_field(name="👤 Requested by", value=f"<@{track.requester_id}>", inline=True)
    embed.add_field(name="📋 Queue", value=f"`{len(state.queue)} song(s)`", inline=True)
    ch_val = player.channel.mention if (player and player.connected and player.channel) else "`Disconnected`"
    embed.add_field(name="🎙️ Channel", value=ch_val, inline=True)

    if state.queue:
        nxt = state.queue[0]
        up_next_val = f"**{nxt.title[:55]}** • {nxt.uploader} (`{_format_duration(nxt.duration)}`)"
    else:
        up_next_val = "Nothing queued."
    embed.add_field(name="✦ UP NEXT", value=up_next_val, inline=False)

    embed.set_footer(text="Evermore Music • Auto-leaves after 1m when VC is empty")
    return embed


class QueueView(discord.ui.View):
    """Ephemeral paginated queue viewer."""

    PER_PAGE = 8

    def __init__(self, state: GuildMusicState, page: int = 0, cog: "Music | None" = None) -> None:
        super().__init__(timeout=120)
        self.state = state
        self.page = page
        self.cog = cog
        self._sync_buttons()

    def _total_pages(self) -> int:
        return max(1, (len(self.state.queue) + self.PER_PAGE - 1) // self.PER_PAGE)

    def _sync_buttons(self) -> None:
        total = self._total_pages()
        self.page = max(0, min(self.page, total - 1))
        self.btn_prev.disabled = self.page <= 0
        self.btn_next.disabled = self.page >= total - 1
        self.btn_clear.disabled = len(self.state.queue) == 0

    def build_embed(self) -> discord.Embed:
        total = self._total_pages()
        lines: list[str] = []
        if self.state.current:
            cur = self.state.current
            lines.append(
                f"🎵 **Now Playing**\n"
                f"**[{cur.title[:65]}]({cur.webpage_url})** • {cur.uploader} "
                f"(`{_format_duration(cur.duration)}`) — <@{cur.requester_id}>\n"
            )
        items = list(self.state.queue)
        if items:
            start = self.page * self.PER_PAGE
            chunk = items[start : start + self.PER_PAGE]
            lines.append("✦ **UP NEXT**")
            for idx, tr in enumerate(chunk, start=start + 1):
                lines.append(
                    f"`{idx}.` **[{tr.title[:55]}]({tr.webpage_url})** • {tr.uploader} "
                    f"(`{_format_duration(tr.duration)}`) — <@{tr.requester_id}>"
                )
        elif not self.state.current:
            lines.append("The queue is currently empty. Use `/play` or **➕ Add Song** to add tracks!")
        else:
            lines.append("✦ **UP NEXT**\nNothing queued.")

        embed = discord.Embed(
            title=f"📋 Music Queue ({len(items)} upcoming)",
            description="\n".join(lines),
            color=ACCENT_PLAYING,
        )
        embed.set_footer(text=f"Page {self.page + 1}/{total}")
        return embed

    @discord.ui.button(emoji="◀", label="Prev", style=discord.ButtonStyle.secondary)
    async def btn_prev(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        self.page = max(0, self.page - 1)
        self._sync_buttons()
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    @discord.ui.button(emoji="▶", label="Next", style=discord.ButtonStyle.secondary)
    async def btn_next(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        self.page = min(self._total_pages() - 1, self.page + 1)
        self._sync_buttons()
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    @discord.ui.button(emoji="🗑️", label="Clear Queue", style=discord.ButtonStyle.danger)
    async def btn_clear(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if interaction.guild and isinstance(interaction.user, discord.Member):
            player = interaction.guild.voice_client
            if isinstance(player, wavelink.Player) and player.connected and player.channel:
                if not interaction.user.voice or interaction.user.voice.channel != player.channel:
                    await interaction.response.send_message(
                        f"Join {player.channel.mention} to clear the queue.", ephemeral=True
                    )
                    return
        self.state.queue.clear()
        self._sync_buttons()
        await interaction.response.edit_message(embed=self.build_embed(), view=self)
        if self.cog and interaction.guild:
            player = interaction.guild.voice_client
            if isinstance(player, wavelink.Player):
                await self.cog._update_panel(self.state, player)


class AddSongModal(discord.ui.Modal, title="Add Song to Queue"):
    query = discord.ui.TextInput(label="Song Name or URL", placeholder="e.g. Blinding Lights or YouTube/SoundCloud link", max_length=200)

    def __init__(self, cog: "Music") -> None:
        super().__init__()
        self.cog = cog

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self.cog._handle_play_interaction(interaction, self.query.value.strip())


class MusicPlayerView(discord.ui.View):
    """Spotify-inspired 3-row interactive VC music player controls."""

    def __init__(self, cog: "Music", guild_id: int, is_paused: bool = False, shuffle_enabled: bool = False) -> None:
        super().__init__(timeout=None)
        self.cog = cog
        self.guild_id = guild_id
        self.btn_toggle.emoji = "▶️" if is_paused else "⏸️"
        self.btn_toggle.label = "Resume" if is_paused else "Pause"
        self.btn_shuffle.style = discord.ButtonStyle.primary if shuffle_enabled else discord.ButtonStyle.secondary

    async def _check_same_vc(self, interaction: discord.Interaction) -> wavelink.Player | None:
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return None
        player = interaction.guild.voice_client
        if not isinstance(player, wavelink.Player) or not player.connected:
            await interaction.response.send_message("I am not connected to a voice channel.", ephemeral=True)
            return None
        if not interaction.user.voice or interaction.user.voice.channel != player.channel:
            await interaction.response.send_message(
                f"Join {player.channel.mention} to control the music player.",
                ephemeral=True,
            )
            return None
        return player

    def _sync_view(self, state: GuildMusicState, player: wavelink.Player | None) -> "MusicPlayerView":
        return MusicPlayerView(
            self.cog,
            self.guild_id,
            is_paused=bool(player and player.paused),
            shuffle_enabled=state.shuffle_enabled,
        )

    @discord.ui.button(emoji="⏸️", label="Pause", style=discord.ButtonStyle.primary, custom_id="evermore_music_toggle", row=0)
    async def btn_toggle(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        player = await self._check_same_vc(interaction)
        if not player:
            return
        state = self.cog._get_state(self.guild_id)
        if player.paused:
            await player.pause(False)
        elif player.playing:
            await player.pause(True)
        else:
            await interaction.response.send_message("Nothing is currently playing.", ephemeral=True)
            return
        await interaction.response.edit_message(
            embed=_build_player_embed(state, player),
            view=self._sync_view(state, player),
        )
        await self.cog._update_vc_status(state, player)

    @discord.ui.button(emoji="⏭️", label="Skip", style=discord.ButtonStyle.secondary, custom_id="evermore_music_skip", row=0)
    async def btn_skip(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        player = await self._check_same_vc(interaction)
        if not player:
            return
        state = self.cog._get_state(self.guild_id)
        if state.loop_mode == "track":
            state.loop_mode = "off"
        if player.playing or player.paused:
            await player.skip(force=True)
            await interaction.response.send_message("⏭️ Skipped to the next track.", ephemeral=True)
        else:
            await interaction.response.send_message("Nothing is playing to skip.", ephemeral=True)

    @discord.ui.button(emoji="⏹️", label="Stop", style=discord.ButtonStyle.danger, custom_id="evermore_music_stop", row=0)
    async def btn_stop(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        player = await self._check_same_vc(interaction)
        if not player:
            return
        state = self.cog._get_state(self.guild_id)
        if state.progress_task and not state.progress_task.done():
            state.progress_task.cancel()
        state.queue.clear()
        state.current = None
        state.loop_mode = "off"
        state.suppress_next_end = True
        await player.stop()
        await interaction.response.edit_message(
            embed=_build_player_embed(state, player),
            view=self._sync_view(state, player),
        )
        await self.cog._update_vc_status(state, player)
        await self.cog._update_vc_status(state, player)

    @discord.ui.button(emoji="🔁", label="Loop", style=discord.ButtonStyle.secondary, custom_id="evermore_music_loop", row=0)
    async def btn_loop(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        player = await self._check_same_vc(interaction)
        if not player:
            return
        state = self.cog._get_state(self.guild_id)
        order = ("off", "track", "queue")
        state.loop_mode = order[(order.index(state.loop_mode) + 1) % len(order)]
        await interaction.response.edit_message(
            embed=_build_player_embed(state, player),
            view=self._sync_view(state, player),
        )
        await self.cog._update_vc_status(state, player)

    @discord.ui.button(emoji="🔀", label="Shuffle", style=discord.ButtonStyle.secondary, custom_id="evermore_music_shuffle", row=0)
    async def btn_shuffle(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        player = await self._check_same_vc(interaction)
        if not player:
            return
        state = self.cog._get_state(self.guild_id)
        state.shuffle_enabled = not state.shuffle_enabled
        if state.shuffle_enabled and len(state.queue) >= 2:
            items = list(state.queue)
            random.shuffle(items)
            state.queue = deque(items)
        await interaction.response.edit_message(
            embed=_build_player_embed(state, player),
            view=self._sync_view(state, player),
        )
        await self.cog._update_vc_status(state, player)

    @discord.ui.button(emoji="🔉", label="Volume -", style=discord.ButtonStyle.secondary, custom_id="evermore_music_voldown", row=1)
    async def btn_voldown(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        player = await self._check_same_vc(interaction)
        if not player:
            return
        state = self.cog._get_state(self.guild_id)
        state.volume = max(0.1, round(state.volume - 0.1, 2))
        await player.set_volume(int(round(state.volume * 100)))
        await interaction.response.edit_message(
            embed=_build_player_embed(state, player),
            view=self._sync_view(state, player),
        )
        await self.cog._update_vc_status(state, player)

    @discord.ui.button(emoji="🔊", label="Volume +", style=discord.ButtonStyle.secondary, custom_id="evermore_music_volup", row=1)
    async def btn_volup(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        player = await self._check_same_vc(interaction)
        if not player:
            return
        state = self.cog._get_state(self.guild_id)
        state.volume = min(1.5, round(state.volume + 0.1, 2))
        await player.set_volume(int(round(state.volume * 100)))
        await interaction.response.edit_message(
            embed=_build_player_embed(state, player),
            view=self._sync_view(state, player),
        )
        await self.cog._update_vc_status(state, player)

    @discord.ui.button(emoji="📋", label="Queue", style=discord.ButtonStyle.secondary, custom_id="evermore_music_queue", row=1)
    async def btn_queue(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        state = self.cog._get_state(self.guild_id)
        qv = QueueView(state, cog=self.cog)
        await interaction.response.send_message(embed=qv.build_embed(), view=qv, ephemeral=True)

    @discord.ui.button(emoji="➕", label="Add Song", style=discord.ButtonStyle.success, custom_id="evermore_music_add", row=1)
    async def btn_add(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._check_same_vc(interaction):
            return
        await interaction.response.send_modal(AddSongModal(self.cog))

    @discord.ui.button(emoji="🚪", label="Leave", style=discord.ButtonStyle.danger, custom_id="evermore_music_leave", row=2)
    async def btn_leave(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        player = await self._check_same_vc(interaction)
        if not player:
            return
        await self.cog._cleanup_guild(self.guild_id, player)
        await interaction.response.send_message("🚪 Disconnected from voice channel.", ephemeral=True)


class Music(commands.Cog):
    """High-quality VC music player powered by Lavalink."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self._states: dict[int, GuildMusicState] = {}
        self._nodes_task: asyncio.Task | None = None

    async def cog_load(self) -> None:
        self._nodes_task = asyncio.create_task(self._connect_lavalink_nodes())
        if not self._empty_vc_watchdog.is_running():
            self._empty_vc_watchdog.start()

    async def cog_unload(self) -> None:
        if self._empty_vc_watchdog.is_running():
            self._empty_vc_watchdog.cancel()
        if self._nodes_task and not self._nodes_task.done():
            self._nodes_task.cancel()

    @tasks.loop(seconds=30)
    async def _empty_vc_watchdog(self) -> None:
        for guild in list(self.bot.guilds):
            me_voice = guild.me.voice if guild.me else None
            ch = me_voice.channel if me_voice else None
            if not isinstance(ch, discord.VoiceChannel):
                continue
            if any(not m.bot for m in ch.members):
                continue
            state = self._get_state(guild.id)
            if state.empty_task is None or state.empty_task.done():
                self._schedule_empty_disconnect(guild.id)

    @_empty_vc_watchdog.before_loop
    async def _before_empty_vc_watchdog(self) -> None:
        await self.bot.wait_until_ready()

    async def _discover_node_configs(self) -> list[tuple[str, str]]:
        """Return custom env node if set, otherwise probe & rank live v4 SSL nodes by lowest load."""
        env_uri = os.getenv("LAVALINK_URI", "").strip()
        env_pw = os.getenv("LAVALINK_PASSWORD", "").strip()
        if env_uri and env_pw:
            return [(env_uri, env_pw)]

        candidates: list[tuple[str, str]] = list(DEFAULT_LAVALINK_NODES)
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5)) as session:
                async with session.get("https://lavalink-list.ajieblogs.eu.org/SSL") as resp:
                    if resp.status == 200:
                        data = await resp.json(content_type=None)
                        for item in data:
                            if str(item.get("version", "")).startswith("v4"):
                                host = item.get("host")
                                port = item.get("port", 443)
                                pw = item.get("password")
                                if host and pw:
                                    pair = (f"https://{host}:{port}", pw)
                                    if pair not in candidates:
                                        candidates.append(pair)
        except Exception:
            pass

        scored: list[tuple[tuple[bool, bool, float, int, float], str, str]] = []
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=4)) as session:
            for uri, pw in candidates[:12]:
                try:
                    t0 = time.monotonic()
                    async with session.get(f"{uri}/v4/info", headers={"Authorization": pw}) as resp:
                        if resp.status != 200:
                            continue
                    latency = time.monotonic() - t0
                    playing_players = 0
                    lava_load = 0.0
                    sc_ok = False
                    async with session.get(f"{uri}/v4/stats", headers={"Authorization": pw}) as sresp:
                        if sresp.status == 200:
                            st = await sresp.json()
                            playing_players = int(st.get("playingPlayers") or 0)
                            lava_load = float((st.get("cpu") or {}).get("lavalinkLoad") or 0.0)
                    async with session.get(
                        f"{uri}/v4/loadtracks",
                        params={"identifier": "scsearch:love"},
                        headers={"Authorization": pw},
                    ) as sc_resp:
                        if sc_resp.status == 200:
                            sc_data = await sc_resp.json()
                            sc_ok = sc_data.get("loadType") == "search"
                    score = (not sc_ok, playing_players >= 200, round(lava_load, 2), playing_players, latency)
                    scored.append((score, uri, pw))
                except Exception:
                    continue

        sc_capable = [item for item in scored if not item[0][0]]
        pool_list = sc_capable if sc_capable else scored
        pool_list.sort(key=lambda item: item[0])
        if pool_list:
            return [(uri, pw) for _, uri, pw in pool_list[:3]]
        return DEFAULT_LAVALINK_NODES

    async def _connect_lavalink_nodes(self) -> None:
        await self.bot.wait_until_ready()
        if any(n.status == wavelink.NodeStatus.CONNECTED for n in wavelink.Pool.nodes.values()):
            return
        if wavelink.Pool.nodes:
            try:
                await wavelink.Pool.close()
            except Exception:
                pass
        configs = await self._discover_node_configs()
        nodes = [
            wavelink.Node(identifier=f"evermore-{idx}", uri=uri, password=pw, retries=None)
            for idx, (uri, pw) in enumerate(configs, start=1)
        ]
        try:
            await wavelink.Pool.connect(nodes=nodes, client=self.bot)
            for _ in range(20):
                if any(n.status == wavelink.NodeStatus.CONNECTED for n in wavelink.Pool.nodes.values()):
                    break
                await asyncio.sleep(0.25)
            print(f"[Music] Connected Lavalink pool ({len(nodes)} node(s)): {[c[0] for c in configs]}")
        except Exception as exc:
            print(f"[Music] Lavalink Pool connect error: {exc}")

    async def _ensure_nodes_ready(self) -> bool:
        if any(n.status == wavelink.NodeStatus.CONNECTED for n in wavelink.Pool.nodes.values()):
            return True
        await self._connect_lavalink_nodes()
        return any(n.status == wavelink.NodeStatus.CONNECTED for n in wavelink.Pool.nodes.values())

    def _get_state(self, guild_id: int) -> GuildMusicState:
        if guild_id not in self._states:
            self._states[guild_id] = GuildMusicState(guild_id=guild_id)
        return self._states[guild_id]

    async def _cleanup_guild(self, guild_id: int, player: wavelink.Player | None = None) -> None:
        state = self._states.get(guild_id)
        if state:
            if state.progress_task and not state.progress_task.done():
                state.progress_task.cancel()
            if state.empty_task and not state.empty_task.done():
                state.empty_task.cancel()
            state.queue.clear()
            state.current = None
            state.loop_mode = "off"
            state.shuffle_enabled = False
            state.suppress_next_end = True
            try:
                await self._update_vc_status(state, player)
            except Exception:
                pass
            if state.panel_message:
                try:
                    await state.panel_message.edit(embed=_build_player_embed(state, None), view=None)
                except discord.HTTPException:
                    pass
                state.panel_message = None
        if player and player.connected:
            try:
                await player.disconnect(force=True)
            except Exception:
                pass
        guild = self.bot.get_guild(guild_id)
        if guild and guild.me and guild.me.voice and guild.me.voice.channel:
            try:
                await guild.change_voice_state(channel=None)
            except Exception:
                pass

    def _start_progress_loop(self, guild_id: int) -> None:
        state = self._get_state(guild_id)
        if state.progress_task and not state.progress_task.done():
            state.progress_task.cancel()

        async def _tick() -> None:
            try:
                while True:
                    await asyncio.sleep(PROGRESS_UPDATE_INTERVAL_SEC)
                    guild = self.bot.get_guild(guild_id)
                    player = guild.voice_client if guild else None
                    if (
                        not state.current
                        or not state.panel_message
                        or not isinstance(player, wavelink.Player)
                        or not player.connected
                    ):
                        break
                    if player.paused or not player.playing:
                        continue
                    try:
                        await state.panel_message.edit(
                            embed=_build_player_embed(state, player),
                            view=MusicPlayerView(
                                self,
                                guild_id,
                                is_paused=player.paused,
                                shuffle_enabled=state.shuffle_enabled,
                            ),
                        )
                    except discord.NotFound:
                        state.panel_message = None
                        break
                    except discord.HTTPException:
                        pass
            except asyncio.CancelledError:
                pass

        state.progress_task = asyncio.create_task(_tick())

    async def _yt_playlist_rss_fallback(self, query: str, requester_id: int, nodes: list[wavelink.Node]) -> list[Track]:
        """Fallback for YouTube playlist URLs when Lavalink playlist loading fails."""
        m = re.search(r"[?&]list=([A-Za-z0-9_-]+)", query)
        if not m:
            return []
        list_id = m.group(1)
        entries: list[tuple[str, str]] = []
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=6)) as session:
                async with session.get(f"https://www.youtube.com/feeds/videos.xml?playlist_id={list_id}") as resp:
                    if resp.status != 200:
                        return []
                    xml_text = await resp.text()
            root = ET.fromstring(xml_text)
            ns = {"atom": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015"}
            for entry in root.findall("atom:entry", ns)[:25]:
                vid_el = entry.find("yt:videoId", ns)
                title_el = entry.find("atom:title", ns)
                if vid_el is not None and vid_el.text:
                    entries.append((f"https://www.youtube.com/watch?v={vid_el.text.strip()}", (title_el.text or "").strip() if title_el is not None else ""))
        except Exception:
            return []

        tracks: list[Track] = []
        for url, title in entries:
            resolved: Track | None = None
            for node in nodes:
                for q, src in ((url, None), (title, wavelink.TrackSource.YouTubeMusic), (title, wavelink.TrackSource.SoundCloud)):
                    if not q:
                        continue
                    try:
                        res = await wavelink.Playable.search(q, node=node) if src is None else await wavelink.Playable.search(q, source=src, node=node)
                        if res and not isinstance(res, wavelink.Playlist):
                            resolved = _playable_to_track(res[0], requester_id)
                            break
                    except Exception:
                        continue
                if resolved:
                    break
            if resolved:
                tracks.append(resolved)
        return tracks

    async def _extract_spotify_queries(self, url: str) -> list[str]:
        """Extract 'Title Artist' search queries from a Spotify playlist/album/track embed page."""
        m = re.search(r"open\.spotify\.com/(?:intl-[a-z-]+/)?(playlist|album|track)/([A-Za-z0-9]+)", url)
        if not m:
            return []
        kind, sp_id = m.group(1), m.group(2)
        embed_url = f"https://open.spotify.com/embed/{kind}/{sp_id}"
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=8)) as session:
                async with session.get(embed_url, headers={"User-Agent": "Mozilla/5.0"}) as resp:
                    if resp.status != 200:
                        return []
                    html = await resp.text()
            idx = html.find("__NEXT_DATA__")
            if idx == -1:
                return []
            start = html.find(">", idx) + 1
            end = html.find("</script>", start)
            data = json.loads(html[start:end])
            entity = data.get("props", {}).get("pageProps", {}).get("state", {}).get("data", {}).get("entity", {})
            if kind == "track":
                title = (entity.get("name") or entity.get("title") or "").strip()
                artists = ", ".join(a.get("name", "") for a in entity.get("artists", []) if a.get("name")) or entity.get("subtitle", "")
                q = f"{title} {artists}".strip()
                return [q] if q else []
            queries: list[str] = []
            for item in (entity.get("trackList") or [])[:50]:
                t = (item.get("title") or "").strip()
                sub = (item.get("subtitle") or "").strip()
                if t:
                    queries.append(f"{t} {sub}".strip())
            return queries
        except Exception:
            return []

    async def _resolve_single_query(
        self,
        q: str,
        requester_id: int,
        nodes: list[wavelink.Node],
    ) -> Track | None:
        for src in (wavelink.TrackSource.YouTubeMusic, wavelink.TrackSource.YouTube, wavelink.TrackSource.SoundCloud):
            for node in nodes:
                try:
                    res = await wavelink.Playable.search(q, source=src, node=node)
                    if res and not isinstance(res, wavelink.Playlist):
                        return _playable_to_track(res[0], requester_id)
                except Exception:
                    continue
        return None

    async def _queue_spotify_rest(
        self,
        guild_id: int,
        queries: list[str],
        requester_id: int,
        nodes: list[wavelink.Node],
    ) -> None:
        state = self._get_state(guild_id)
        added = 0
        for q in queries:
            guild = self.bot.get_guild(guild_id)
            player = guild.voice_client if guild else None
            if not isinstance(player, wavelink.Player) or not player.connected:
                break
            tr = await self._resolve_single_query(q, requester_id, nodes)
            if tr:
                state.queue.append(tr)
                added += 1
        if added:
            guild = self.bot.get_guild(guild_id)
            player = guild.voice_client if guild else None
            if isinstance(player, wavelink.Player) and player.connected:
                await self._update_panel(state, player)

    async def _search_tracks(
        self,
        query: str,
        requester_id: int,
        preferred_node: wavelink.Node | None = None,
        guild_id: int | None = None,
    ) -> list[Track]:
        """Search across connected Lavalink nodes (supports Spotify links, YT playlists, and text)."""
        is_url = query.startswith(("http://", "https://"))
        connected_nodes = [n for n in wavelink.Pool.nodes.values() if n.status == wavelink.NodeStatus.CONNECTED]
        if not connected_nodes:
            connected_nodes = list(wavelink.Pool.nodes.values())
        if preferred_node and preferred_node in connected_nodes:
            connected_nodes.remove(preferred_node)
            connected_nodes.insert(0, preferred_node)

        if is_url and "open.spotify.com/" in query:
            sp_queries = await self._extract_spotify_queries(query)
            if sp_queries:
                first_track: Track | None = None
                first_idx = 0
                for idx, sq in enumerate(sp_queries):
                    first_track = await self._resolve_single_query(sq, requester_id, connected_nodes)
                    if first_track:
                        first_idx = idx
                        break
                if first_track:
                    remaining = sp_queries[first_idx + 1 :]
                    if remaining and guild_id is not None:
                        asyncio.create_task(self._queue_spotify_rest(guild_id, remaining, requester_id, connected_nodes))
                    return [first_track]

        sources = [None] if is_url else [wavelink.TrackSource.YouTubeMusic, wavelink.TrackSource.YouTube, wavelink.TrackSource.SoundCloud]
        last_exc: Exception | None = None

        for src in sources:
            for node in connected_nodes:
                try:
                    results = (
                        await wavelink.Playable.search(query, node=node)
                        if src is None
                        else await wavelink.Playable.search(query, source=src, node=node)
                    )
                except Exception as exc:
                    last_exc = exc
                    continue
                if not results:
                    continue
                if isinstance(results, wavelink.Playlist):
                    return [_playable_to_track(p, requester_id) for p in results.tracks[:50]]
                return [_playable_to_track(results[0], requester_id)]

        if not is_url:
            for node in connected_nodes:
                try:
                    results = await wavelink.Playable.search(f"jssearch:{query}", node=node)
                    if results and not isinstance(results, wavelink.Playlist):
                        return [_playable_to_track(results[0], requester_id)]
                except Exception as exc:
                    last_exc = exc
                    continue

        if is_url and "list=" in query and connected_nodes:
            rss_tracks = await self._yt_playlist_rss_fallback(query, requester_id, connected_nodes)
            if rss_tracks:
                return rss_tracks

        if last_exc:
            raise last_exc
        return []

    async def _play_next(self, guild_id: int) -> None:
        state = self._get_state(guild_id)
        async with state.lock:
            guild = self.bot.get_guild(guild_id)
            player = guild.voice_client if guild else None
            if not isinstance(player, wavelink.Player) or not player.connected:
                state.current = None
                return

            if state.loop_mode == "track" and state.current:
                next_track = state.current
            else:
                if state.loop_mode == "queue" and state.current:
                    state.queue.append(state.current)
                if not state.queue:
                    if state.progress_task and not state.progress_task.done():
                        state.progress_task.cancel()
                    state.current = None
                    await self._update_panel(state, player)
                    return
                next_track = state.queue.popleft()

            if not next_track.playable:
                asyncio.create_task(self._play_next(guild_id))
                return

            state.current = next_track
            try:
                await player.play(next_track.playable, volume=int(round(state.volume * 100)))
            except Exception as exc:
                if state.text_channel:
                    try:
                        await state.text_channel.send(
                            f"⚠️ Skipped **{next_track.title}** (`{exc}`).",
                            delete_after=10,
                        )
                    except discord.HTTPException:
                        pass
                state.current = None
                asyncio.create_task(self._play_next(guild_id))
                return

            await self._update_panel(state, player)
            self._start_progress_loop(guild_id)

    @commands.Cog.listener()
    async def on_wavelink_track_exception(self, payload: wavelink.TrackExceptionEventPayload) -> None:
        player = payload.player
        if not player or not player.guild:
            return
        print(f"[Music Track Exception] guild={player.guild.id} node={player.node.identifier}: {payload.exception}")

    @commands.Cog.listener()
    async def on_wavelink_websocket_closed(self, payload: wavelink.WebsocketClosedEventPayload) -> None:
        player = payload.player
        if not player or not player.guild:
            return
        code_val = getattr(payload.code, "value", payload.code)
        print(f"[Music WS Closed] guild={player.guild.id} node={player.node.identifier} code={code_val} remote={payload.by_remote} reason={payload.reason}")
        if payload.by_remote and code_val not in (1000, 4014):
            state = self._get_state(player.guild.id)
            if state.text_channel:
                try:
                    await state.text_channel.send(
                        f"⚠️ Voice connection closed by Discord (`{code_val}: {payload.reason}`) on `{player.node.identifier}`.",
                        delete_after=12,
                    )
                except discord.HTTPException:
                    pass

    @commands.Cog.listener()
    async def on_wavelink_track_end(self, payload: wavelink.TrackEndEventPayload) -> None:
        player = payload.player
        if not player or not player.guild:
            return
        state = self._get_state(player.guild.id)
        if state.suppress_next_end:
            state.suppress_next_end = False
            return
        if payload.reason in ("replaced", "cleanup"):
            return
        if payload.reason == "loadFailed" and state.current and not state.current.fallback_tried:
            cur = state.current
            cur.fallback_tried = True
            clean_title = re.sub(r"\s*[\(\[].*?[\)\]]", "", cur.title).split("|")[0].strip() or cur.title
            for fb_query, fb_src in (
                (clean_title, wavelink.TrackSource.SoundCloud),
                (f"jssearch:{clean_title}", None),
            ):
                try:
                    res = (
                        await wavelink.Playable.search(fb_query, node=player.node)
                        if fb_src is None
                        else await wavelink.Playable.search(fb_query, source=fb_src, node=player.node)
                    )
                    if res and not isinstance(res, wavelink.Playlist):
                        fb_track = _playable_to_track(res[0], cur.requester_id)
                        fb_track.fallback_tried = True
                        state.current = fb_track
                        await player.play(fb_track.playable, volume=int(round(state.volume * 100)))  # type: ignore[arg-type]
                        await self._update_panel(state, player)
                        return
                except Exception:
                    continue

            # If current node failed completely, switch VC player to another connected node and retry
            other_nodes = sorted(
                (n for n in wavelink.Pool.nodes.values() if n.status == wavelink.NodeStatus.CONNECTED and n != player.node),
                key=lambda n: n.identifier,
            )
            if other_nodes and player.channel:
                ch = player.channel
                for alt_node in other_nodes:
                    try:
                        res = await wavelink.Playable.search(clean_title, source=wavelink.TrackSource.SoundCloud, node=alt_node)
                        if not res or isinstance(res, wavelink.Playlist):
                            res = await wavelink.Playable.search(clean_title, source=wavelink.TrackSource.YouTubeMusic, node=alt_node)
                        if res and not isinstance(res, wavelink.Playlist):
                            await player.disconnect()
                            await asyncio.sleep(0.5)
                            new_player = await ch.connect(
                                cls=lambda c, vc_ch, _n=alt_node: wavelink.Player(c, vc_ch, nodes=[_n]),  # type: ignore[arg-type]
                                self_deaf=True,
                            )
                            new_player.autoplay = wavelink.AutoPlayMode.disabled
                            fb_track = _playable_to_track(res[0], cur.requester_id)
                            fb_track.fallback_tried = True
                            state.current = fb_track
                            await new_player.play(fb_track.playable, volume=int(round(state.volume * 100)))  # type: ignore[arg-type]
                            await self._update_panel(state, new_player)
                            return
                    except Exception:
                        continue

            if state.text_channel:
                try:
                    await state.text_channel.send(
                        f"⚠️ Could not stream **{cur.title}** on `{player.node.identifier}` — skipping.",
                        delete_after=10,
                    )
                except discord.HTTPException:
                    pass
        await self._play_next(player.guild.id)

    async def _update_vc_status(self, state: GuildMusicState, player: wavelink.Player | None) -> None:
        if not player or not player.connected or not player.channel:
            return
        if state.current:
            status_label = "Paused" if player.paused else "Playing"
            text = f"{VC_STATUS_EMOJI} {status_label}: {state.current.title}"[:490]
        else:
            text = ""
        if state.last_vc_status == text:
            return
        state.last_vc_status = text
        try:
            await self.bot.http.request(
                discord.http.Route("PUT", "/channels/{channel_id}/voice-status", channel_id=player.channel.id),
                json={"status": text},
            )
        except discord.HTTPException:
            pass

    async def _update_panel(self, state: GuildMusicState, player: wavelink.Player | None) -> None:
        await self._update_vc_status(state, player)
        embed = _build_player_embed(state, player)
        view = MusicPlayerView(
            self,
            state.guild_id,
            is_paused=bool(player and player.paused),
            shuffle_enabled=state.shuffle_enabled,
        )
        if state.panel_message:
            try:
                await state.panel_message.edit(embed=embed, view=view)
                return
            except discord.HTTPException:
                state.panel_message = None
        if state.text_channel and state.current:
            try:
                state.panel_message = await state.text_channel.send(embed=embed, view=view)
            except discord.HTTPException:
                pass

    async def _ensure_vc(
        self,
        guild: discord.Guild,
        member: discord.Member,
    ) -> tuple[wavelink.Player | None, str | None]:
        if not member.voice or not member.voice.channel:
            return None, "Join a voice channel first!"
        if not await self._ensure_nodes_ready():
            return None, "Music server is currently reconnecting — please try again in a few seconds."
        target_vc = member.voice.channel
        player = guild.voice_client
        if isinstance(player, wavelink.Player) and player.connected:
            if player.channel != target_vc:
                return None, f"Join {player.channel.mention} to add songs to the queue!"
            return player, None
        try:
            ordered_nodes = sorted(
                (n for n in wavelink.Pool.nodes.values() if n.status == wavelink.NodeStatus.CONNECTED),
                key=lambda n: n.identifier,
            )
            if ordered_nodes:
                player = await target_vc.connect(
                    cls=lambda c, vc_ch: wavelink.Player(c, vc_ch, nodes=ordered_nodes),  # type: ignore[arg-type]
                    self_deaf=True,
                )
            else:
                player = await target_vc.connect(cls=wavelink.Player, self_deaf=True)
            player.autoplay = wavelink.AutoPlayMode.disabled
            return player, None
        except Exception as exc:
            return None, f"Voice connection error: `{exc}`"

    async def _handle_play_interaction(self, interaction: discord.Interaction, query: str) -> None:
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return
        try:
            await interaction.response.defer(ephemeral=True)
        except discord.NotFound:
            return

        player, err = await self._ensure_vc(interaction.guild, interaction.user)
        if not player:
            await interaction.followup.send(err or "Could not join VC.", ephemeral=True)
            return

        state = self._get_state(interaction.guild.id)
        if interaction.channel and hasattr(interaction.channel, "send"):
            state.text_channel = interaction.channel

        try:
            tracks = await self._search_tracks(query, interaction.user.id, preferred_node=player.node, guild_id=interaction.guild.id)
        except Exception as exc:
            await interaction.followup.send(f"Could not load `{query}`: `{exc}`", ephemeral=True)
            return

        if not tracks:
            await interaction.followup.send(f"No results found for `{query}`.", ephemeral=True)
            return

        for tr in tracks:
            state.queue.append(tr)

        if not player.playing and not player.paused:
            await self._play_next(interaction.guild.id)
            if len(tracks) > 1:
                await interaction.followup.send(f"🎶 Queued **{len(tracks)}** tracks and started playing!", ephemeral=True)
            else:
                await interaction.followup.send(f"🎶 Now playing **{tracks[0].title}**!", ephemeral=True)
        else:
            await self._update_panel(state, player)
            if len(tracks) > 1:
                await interaction.followup.send(f"➕ Added **{len(tracks)}** tracks to the queue.", ephemeral=True)
            else:
                await interaction.followup.send(f"➕ Added **{tracks[0].title}** to the queue (`#{len(state.queue)}`).", ephemeral=True)

    def _schedule_empty_disconnect(self, guild_id: int) -> None:
        state = self._get_state(guild_id)
        if state.empty_task and not state.empty_task.done():
            state.empty_task.cancel()

        async def _wait_and_leave() -> None:
            await asyncio.sleep(EMPTY_VC_TIMEOUT_SEC)
            guild = self.bot.get_guild(guild_id)
            if not guild:
                return
            player = guild.voice_client
            wl_player = player if isinstance(player, wavelink.Player) else None
            ch = (wl_player.channel if wl_player and wl_player.channel else None) or (
                guild.me.voice.channel if guild.me and guild.me.voice else None
            )
            if ch and not any(not m.bot for m in ch.members):
                await self._cleanup_guild(guild_id, wl_player)

        state.empty_task = asyncio.create_task(_wait_and_leave())

    def _cancel_empty_disconnect(self, guild_id: int) -> None:
        state = self._states.get(guild_id)
        if state and state.empty_task and not state.empty_task.done():
            state.empty_task.cancel()

    def _check_empty_vc(self, guild_id: int, player: wavelink.Player | None) -> None:
        guild = self.bot.get_guild(guild_id)
        ch = (player.channel if isinstance(player, wavelink.Player) and player.channel else None) or (
            guild.me.voice.channel if guild and guild.me and guild.me.voice else None
        )
        if ch:
            if any(not m.bot for m in ch.members):
                self._cancel_empty_disconnect(guild_id)
            else:
                self._schedule_empty_disconnect(guild_id)

    @commands.Cog.listener()
    async def on_voice_state_update(
        self,
        member: discord.Member,
        before: discord.VoiceState,
        after: discord.VoiceState,
    ) -> None:
        player = member.guild.voice_client
        wl_player = player if isinstance(player, wavelink.Player) else None
        ch = (wl_player.channel if wl_player and wl_player.channel else None) or (
            member.guild.me.voice.channel if member.guild.me and member.guild.me.voice else None
        )
        if not ch:
            return
        if (before.channel and before.channel.id == ch.id) or (after.channel and after.channel.id == ch.id):
            self._check_empty_vc(member.guild.id, wl_player)

    # ------------------------------------------------------------------
    # Slash Commands
    # ------------------------------------------------------------------

    @app_commands.command(name="connect", description="Connect Evermore to the voice channel you are currently in.")
    @app_commands.guild_only()
    async def connect(self, interaction: discord.Interaction) -> None:
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return
        await interaction.response.defer(ephemeral=True)
        player, err = await self._ensure_vc(interaction.guild, interaction.user)
        if not player:
            await interaction.followup.send(err or "Join a voice channel first!", ephemeral=True)
            return
        self._cancel_empty_disconnect(interaction.guild.id)
        state = self._get_state(interaction.guild.id)
        if interaction.channel and hasattr(interaction.channel, "send"):
            state.text_channel = interaction.channel
        await interaction.followup.send(
            embed=make_embed("🎙️  Connected to Voice", f"Joined {player.channel.mention} and ready to play!", discord.Color.teal()),
            ephemeral=True,
        )

    @app_commands.command(name="play", description="Play a song or playlist in your current voice channel.")
    @app_commands.describe(query="Song name or YouTube/SoundCloud URL")
    @app_commands.guild_only()
    async def play(self, interaction: discord.Interaction, query: str) -> None:
        await self._handle_play_interaction(interaction, query)

    @app_commands.command(name="pause", description="Pause the currently playing track.")
    @app_commands.guild_only()
    async def pause(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            return
        player = interaction.guild.voice_client
        state = self._get_state(interaction.guild.id)
        if isinstance(player, wavelink.Player) and player.playing and not player.paused:
            await player.pause(True)
            await self._update_panel(state, player)
            await interaction.response.send_message("⏸️ Playback paused.", ephemeral=True)
        else:
            await interaction.response.send_message("Nothing is playing.", ephemeral=True)

    @app_commands.command(name="resume", description="Resume paused playback.")
    @app_commands.guild_only()
    async def resume(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            return
        player = interaction.guild.voice_client
        state = self._get_state(interaction.guild.id)
        if isinstance(player, wavelink.Player) and player.paused:
            await player.pause(False)
            await self._update_panel(state, player)
            await interaction.response.send_message("▶️ Playback resumed.", ephemeral=True)
        else:
            await interaction.response.send_message("Playback is not paused.", ephemeral=True)

    @app_commands.command(name="skip", description="Skip to the next song in the queue.")
    @app_commands.guild_only()
    async def skip(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            return
        player = interaction.guild.voice_client
        state = self._get_state(interaction.guild.id)
        if state.loop_mode == "track":
            state.loop_mode = "off"
        if isinstance(player, wavelink.Player) and (player.playing or player.paused):
            await player.skip(force=True)
            await interaction.response.send_message("⏭️ Skipped track.", ephemeral=True)
        else:
            await interaction.response.send_message("Nothing is playing to skip.", ephemeral=True)

    @app_commands.command(name="skipall", description="Skip the current song and clear the entire queue.")
    @app_commands.guild_only()
    async def skipall(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            return
        player = interaction.guild.voice_client
        state = self._get_state(interaction.guild.id)
        cleared = len(state.queue)
        had_current = state.current is not None
        if not had_current and cleared == 0:
            await interaction.response.send_message("Nothing is playing or queued.", ephemeral=True)
            return
        if state.progress_task and not state.progress_task.done():
            state.progress_task.cancel()
        state.queue.clear()
        state.current = None
        state.loop_mode = "off"
        if isinstance(player, wavelink.Player):
            state.suppress_next_end = True
            await player.stop()
            await self._update_panel(state, player)
        await interaction.response.send_message(
            f"⏭️ Skipped all (**{cleared}** queued track(s) cleared).",
            ephemeral=True,
        )

    @app_commands.command(name="clearqueue", description="Clear all upcoming songs in the queue (keeps current song playing).")
    @app_commands.guild_only()
    async def clearqueue(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            return
        state = self._get_state(interaction.guild.id)
        cleared = len(state.queue)
        if cleared == 0:
            await interaction.response.send_message("The queue is already empty.", ephemeral=True)
            return
        state.queue.clear()
        player = interaction.guild.voice_client
        if isinstance(player, wavelink.Player):
            await self._update_panel(state, player)
        await interaction.response.send_message(f"🗑️ Cleared **{cleared}** track(s) from the queue.", ephemeral=True)

    @app_commands.command(name="stop", description="Stop playback and clear the music queue.")
    @app_commands.guild_only()
    async def stop(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            return
        player = interaction.guild.voice_client
        state = self._get_state(interaction.guild.id)
        if state.progress_task and not state.progress_task.done():
            state.progress_task.cancel()
        state.queue.clear()
        state.current = None
        state.loop_mode = "off"
        if isinstance(player, wavelink.Player):
            state.suppress_next_end = True
            await player.stop()
            await self._update_panel(state, player)
        await interaction.response.send_message("⏹️ Stopped playback and cleared the queue.", ephemeral=True)

    @app_commands.command(name="leave", description="Disconnect the bot from voice channel.")
    @app_commands.guild_only()
    async def leave(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            return
        player = interaction.guild.voice_client
        if isinstance(player, wavelink.Player) and player.connected:
            await self._cleanup_guild(interaction.guild.id, player)
            await interaction.response.send_message("👋 Left the voice channel.", ephemeral=True)
        else:
            await interaction.response.send_message("I am not in a voice channel.", ephemeral=True)

    @app_commands.command(name="queue", description="View upcoming songs in the music queue.")
    @app_commands.guild_only()
    async def queue(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            return
        qv = QueueView(self._get_state(interaction.guild.id), cog=self)
        await interaction.response.send_message(embed=qv.build_embed(), view=qv, ephemeral=True)

    @app_commands.command(name="nowplaying", description="Show the interactive music player panel.")
    @app_commands.guild_only()
    async def nowplaying(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            return
        state = self._get_state(interaction.guild.id)
        player = interaction.guild.voice_client if isinstance(interaction.guild.voice_client, wavelink.Player) else None
        view = MusicPlayerView(
            self,
            interaction.guild.id,
            is_paused=bool(player and player.paused),
            shuffle_enabled=state.shuffle_enabled,
        )
        await interaction.response.send_message(embed=_build_player_embed(state, player), view=view)
        state.panel_message = await interaction.original_response()

    @app_commands.command(name="player", description="Post the interactive music player panel in this chat.")
    @app_commands.guild_only()
    async def player_cmd(self, interaction: discord.Interaction) -> None:
        if not interaction.guild or not interaction.channel or not hasattr(interaction.channel, "send"):
            return
        state = self._get_state(interaction.guild.id)
        player = interaction.guild.voice_client if isinstance(interaction.guild.voice_client, wavelink.Player) else None
        view = MusicPlayerView(
            self,
            interaction.guild.id,
            is_paused=bool(player and player.paused),
            shuffle_enabled=state.shuffle_enabled,
        )
        old_msg = state.panel_message
        if old_msg:
            try:
                await old_msg.edit(view=None)
            except discord.HTTPException:
                pass
        await interaction.response.send_message(embed=_build_player_embed(state, player), view=view)
        state.panel_message = await interaction.original_response()
        state.text_channel = interaction.channel

    @app_commands.command(name="replay", description="Replay the current song from the beginning.")
    @app_commands.guild_only()
    async def replay_cmd(self, interaction: discord.Interaction) -> None:
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return
        player = interaction.guild.voice_client
        state = self._get_state(interaction.guild.id)
        if not isinstance(player, wavelink.Player) or not player.connected or not state.current or not state.current.playable:
            await interaction.response.send_message("Nothing is currently playing to replay.", ephemeral=True)
            return
        if not interaction.user.voice or interaction.user.voice.channel != player.channel:
            await interaction.response.send_message(f"Join {player.channel.mention} to control the music player.", ephemeral=True)
            return
        state.suppress_next_end = True
        await player.play(state.current.playable, start=0, volume=int(round(state.volume * 100)))
        await self._update_panel(state, player)
        await interaction.response.send_message(f"🔂 Replaying **{state.current.title}**.", ephemeral=True)

    @app_commands.command(name="volume", description="Set playback volume (10-150%).")
    @app_commands.describe(percent="Volume percentage from 10 to 150")
    @app_commands.guild_only()
    async def volume(self, interaction: discord.Interaction, percent: app_commands.Range[int, 10, 150]) -> None:
        if not interaction.guild:
            return
        state = self._get_state(interaction.guild.id)
        state.volume = percent / 100.0
        player = interaction.guild.voice_client
        if isinstance(player, wavelink.Player) and player.connected:
            await player.set_volume(percent)
            await self._update_panel(state, player)
        await interaction.response.send_message(f"🔊 Volume set to **{percent}%**.", ephemeral=True)

    @app_commands.command(name="loop", description="Set loop mode: off, track, or queue.")
    @app_commands.choices(mode=[
        app_commands.Choice(name="Off", value="off"),
        app_commands.Choice(name="Track", value="track"),
        app_commands.Choice(name="Queue", value="queue"),
    ])
    @app_commands.guild_only()
    async def loop(self, interaction: discord.Interaction, mode: app_commands.Choice[str]) -> None:
        if not interaction.guild:
            return
        state = self._get_state(interaction.guild.id)
        state.loop_mode = mode.value
        player = interaction.guild.voice_client
        if isinstance(player, wavelink.Player):
            await self._update_panel(state, player)
        await interaction.response.send_message(f"🔁 Loop mode set to **{mode.name}**.", ephemeral=True)

    @app_commands.command(
        name="loopqueue",
        description="Toggle queue repeat (adds finished songs to the end until disabled).",
    )
    @app_commands.describe(enabled="Optional: True to enable, False to disable (omitted toggles).")
    @app_commands.guild_only()
    async def loopqueue(self, interaction: discord.Interaction, enabled: bool | None = None) -> None:
        if not interaction.guild:
            return
        state = self._get_state(interaction.guild.id)
        target_on = (state.loop_mode != "queue") if enabled is None else enabled
        state.loop_mode = "queue" if target_on else "off"
        player = interaction.guild.voice_client
        if isinstance(player, wavelink.Player):
            await self._update_panel(state, player)
        await interaction.response.send_message(
            "🔁 Queue loop **enabled** — finished songs will be added to the end of the queue until disabled."
            if target_on
            else "🔁 Queue loop **disabled**.",
            ephemeral=True,
        )

    @app_commands.command(name="shuffle", description="Shuffle the music queue.")
    @app_commands.guild_only()
    async def shuffle(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            return
        state = self._get_state(interaction.guild.id)
        state.shuffle_enabled = not state.shuffle_enabled
        if state.shuffle_enabled and len(state.queue) >= 2:
            items = list(state.queue)
            random.shuffle(items)
            state.queue = deque(items)
        if isinstance(interaction.guild.voice_client, wavelink.Player):
            await self._update_panel(state, interaction.guild.voice_client)
        await interaction.response.send_message(
            f"🔀 Shuffle **{'enabled' if state.shuffle_enabled else 'disabled'}** (`{len(state.queue)}` queued).",
            ephemeral=True,
        )

    @app_commands.command(name="remove", description="Remove a track from the queue by position.")
    @app_commands.describe(position="Queue position (1, 2, ...)")
    @app_commands.guild_only()
    async def remove(self, interaction: discord.Interaction, position: int) -> None:
        if not interaction.guild:
            return
        state = self._get_state(interaction.guild.id)
        if position < 1 or position > len(state.queue):
            await interaction.response.send_message("Invalid queue position.", ephemeral=True)
            return
        items = list(state.queue)
        removed = items.pop(position - 1)
        state.queue = deque(items)
        if isinstance(interaction.guild.voice_client, wavelink.Player):
            await self._update_panel(state, interaction.guild.voice_client)
        await interaction.response.send_message(f"🗑️ Removed **{removed.title}** from the queue.", ephemeral=True)

    # ------------------------------------------------------------------
    # Prefix Commands
    # ------------------------------------------------------------------

    @commands.command(name="connect", aliases=["join", "j"])
    @commands.guild_only()
    async def prefix_connect(self, ctx: commands.Context) -> None:
        if not ctx.guild or not isinstance(ctx.author, discord.Member):
            return
        player, err = await self._ensure_vc(ctx.guild, ctx.author)
        if not player:
            await ctx.reply(err or "Join a voice channel first!", delete_after=8, mention_author=False)
            return
        self._cancel_empty_disconnect(ctx.guild.id)
        state = self._get_state(ctx.guild.id)
        state.text_channel = ctx.channel
        await ctx.reply(
            embed=make_embed("🎙️  Connected to Voice", f"Joined {player.channel.mention} and ready to play!", discord.Color.teal()),
            mention_author=False,
        )

    @commands.command(name="play", aliases=["p"])
    @commands.guild_only()
    async def prefix_play(self, ctx: commands.Context, *, query: str) -> None:
        if not ctx.guild or not isinstance(ctx.author, discord.Member):
            return
        player, err = await self._ensure_vc(ctx.guild, ctx.author)
        if not player:
            await ctx.reply(err or "Join a voice channel first!", delete_after=8, mention_author=False)
            return
        state = self._get_state(ctx.guild.id)
        state.text_channel = ctx.channel

        async with ctx.typing():
            try:
                tracks = await self._search_tracks(query, ctx.author.id, preferred_node=player.node, guild_id=ctx.guild.id)
            except Exception as exc:
                await ctx.reply(f"Could not load `{query}`: `{exc}`", delete_after=10, mention_author=False)
                return

        if not tracks:
            await ctx.reply(f"No results found for `{query}`.", delete_after=8, mention_author=False)
            return

        for tr in tracks:
            state.queue.append(tr)

        if not player.playing and not player.paused:
            await self._play_next(ctx.guild.id)
            if len(tracks) > 1:
                await ctx.reply(f"🎶 Queued **{len(tracks)}** tracks!", delete_after=6, mention_author=False)
        else:
            await self._update_panel(state, player)
            if len(tracks) > 1:
                await ctx.reply(f"➕ Added **{len(tracks)}** tracks to the queue.", delete_after=6, mention_author=False)
            else:
                await ctx.reply(f"➕ Added **{tracks[0].title}** (`#{len(state.queue)}` in queue).", delete_after=6, mention_author=False)

    @commands.command(name="skip", aliases=["s"])
    @commands.guild_only()
    async def prefix_skip(self, ctx: commands.Context) -> None:
        if not ctx.guild:
            return
        player = ctx.guild.voice_client
        state = self._get_state(ctx.guild.id)
        if state.loop_mode == "track":
            state.loop_mode = "off"
        if isinstance(player, wavelink.Player) and (player.playing or player.paused):
            await player.skip(force=True)
            await ctx.reply("⏭️ Skipped.", delete_after=5, mention_author=False)

    @commands.command(name="skipall", aliases=["sa", "clearall"])
    @commands.guild_only()
    async def prefix_skipall(self, ctx: commands.Context) -> None:
        if not ctx.guild:
            return
        state = self._get_state(ctx.guild.id)
        cleared = len(state.queue)
        had_current = state.current is not None
        if not had_current and cleared == 0:
            await ctx.reply("Nothing is playing or queued.", delete_after=5, mention_author=False)
            return
        if state.progress_task and not state.progress_task.done():
            state.progress_task.cancel()
        state.queue.clear()
        state.current = None
        state.loop_mode = "off"
        player = ctx.guild.voice_client
        if isinstance(player, wavelink.Player):
            state.suppress_next_end = True
            await player.stop()
            await self._update_panel(state, player)
        await ctx.reply(f"⏭️ Skipped all (**{cleared}** queued track(s) cleared).", delete_after=6, mention_author=False)

    @commands.command(name="clearqueue", aliases=["cq", "clearq", "emptyqueue"])
    @commands.guild_only()
    async def prefix_clearqueue(self, ctx: commands.Context) -> None:
        if not ctx.guild:
            return
        state = self._get_state(ctx.guild.id)
        cleared = len(state.queue)
        if cleared == 0:
            await ctx.reply("The queue is already empty.", delete_after=5, mention_author=False)
            return
        state.queue.clear()
        player = ctx.guild.voice_client
        if isinstance(player, wavelink.Player):
            await self._update_panel(state, player)
        await ctx.reply(f"🗑️ Cleared **{cleared}** track(s) from the queue.", delete_after=6, mention_author=False)

    @commands.command(name="pause")
    @commands.guild_only()
    async def prefix_pause(self, ctx: commands.Context) -> None:
        if not ctx.guild:
            return
        player = ctx.guild.voice_client
        state = self._get_state(ctx.guild.id)
        if isinstance(player, wavelink.Player) and player.playing and not player.paused:
            await player.pause(True)
            await self._update_panel(state, player)
            await ctx.reply("⏸️ Paused.", delete_after=5, mention_author=False)

    @commands.command(name="resume")
    @commands.guild_only()
    async def prefix_resume(self, ctx: commands.Context) -> None:
        if not ctx.guild:
            return
        player = ctx.guild.voice_client
        state = self._get_state(ctx.guild.id)
        if isinstance(player, wavelink.Player) and player.paused:
            await player.pause(False)
            await self._update_panel(state, player)
            await ctx.reply("▶️ Resumed.", delete_after=5, mention_author=False)

    @commands.command(name="stop")
    @commands.guild_only()
    async def prefix_stop(self, ctx: commands.Context) -> None:
        if not ctx.guild:
            return
        state = self._get_state(ctx.guild.id)
        if state.progress_task and not state.progress_task.done():
            state.progress_task.cancel()
        state.queue.clear()
        state.current = None
        state.loop_mode = "off"
        player = ctx.guild.voice_client
        if isinstance(player, wavelink.Player):
            state.suppress_next_end = True
            await player.stop()
            await self._update_panel(state, player)
        await ctx.reply("⏹️ Stopped and cleared queue.", delete_after=5, mention_author=False)

    @commands.command(name="leave", aliases=["dc", "disconnect"])
    @commands.guild_only()
    async def prefix_leave(self, ctx: commands.Context) -> None:
        if not ctx.guild:
            return
        player = ctx.guild.voice_client
        if isinstance(player, wavelink.Player) and player.connected:
            await self._cleanup_guild(ctx.guild.id, player)
            await ctx.reply("👋 Disconnected.", delete_after=5, mention_author=False)

    @commands.command(name="queue", aliases=["mq", "mqueue"])
    @commands.guild_only()
    async def prefix_queue(self, ctx: commands.Context) -> None:
        if not ctx.guild:
            return
        qv = QueueView(self._get_state(ctx.guild.id))
        await ctx.reply(embed=qv.build_embed(), view=qv, mention_author=False)

    @commands.command(name="nowplaying", aliases=["np"])
    @commands.guild_only()
    async def prefix_nowplaying(self, ctx: commands.Context) -> None:
        if not ctx.guild:
            return
        state = self._get_state(ctx.guild.id)
        player = ctx.guild.voice_client if isinstance(ctx.guild.voice_client, wavelink.Player) else None
        view = MusicPlayerView(
            self,
            ctx.guild.id,
            is_paused=bool(player and player.paused),
            shuffle_enabled=state.shuffle_enabled,
        )
        state.panel_message = await ctx.reply(embed=_build_player_embed(state, player), view=view, mention_author=False)

    @commands.command(name="player", aliases=["panel"])
    @commands.guild_only()
    async def prefix_player(self, ctx: commands.Context) -> None:
        if not ctx.guild:
            return
        state = self._get_state(ctx.guild.id)
        player = ctx.guild.voice_client if isinstance(ctx.guild.voice_client, wavelink.Player) else None
        view = MusicPlayerView(
            self,
            ctx.guild.id,
            is_paused=bool(player and player.paused),
            shuffle_enabled=state.shuffle_enabled,
        )
        if state.panel_message:
            try:
                await state.panel_message.edit(view=None)
            except discord.HTTPException:
                pass
        state.text_channel = ctx.channel
        state.panel_message = await ctx.reply(embed=_build_player_embed(state, player), view=view, mention_author=False)

    @commands.command(name="replay", aliases=["restart"])
    @commands.guild_only()
    async def prefix_replay(self, ctx: commands.Context) -> None:
        if not ctx.guild or not isinstance(ctx.author, discord.Member):
            return
        player = ctx.guild.voice_client
        state = self._get_state(ctx.guild.id)
        if not isinstance(player, wavelink.Player) or not player.connected or not state.current or not state.current.playable:
            await ctx.reply("Nothing is currently playing to replay.", delete_after=6, mention_author=False)
            return
        if not ctx.author.voice or ctx.author.voice.channel != player.channel:
            await ctx.reply(f"Join {player.channel.mention} to control the music player.", delete_after=6, mention_author=False)
            return
        state.suppress_next_end = True
        await player.play(state.current.playable, start=0, volume=int(round(state.volume * 100)))
        await self._update_panel(state, player)
        await ctx.reply(f"🔂 Replaying **{state.current.title}**.", delete_after=6, mention_author=False)

    @commands.command(name="volume", aliases=["vol"])
    @commands.guild_only()
    async def prefix_volume(self, ctx: commands.Context, percent: commands.Range[int, 10, 150]) -> None:
        if not ctx.guild:
            return
        state = self._get_state(ctx.guild.id)
        state.volume = percent / 100.0
        player = ctx.guild.voice_client
        if isinstance(player, wavelink.Player) and player.connected:
            await player.set_volume(percent)
            await self._update_panel(state, player)
        await ctx.reply(f"🔊 Volume set to **{percent}%**.", delete_after=5, mention_author=False)

    @commands.command(name="loop", aliases=["repeat"])
    @commands.guild_only()
    async def prefix_loop(self, ctx: commands.Context, mode: str | None = None) -> None:
        if not ctx.guild:
            return
        state = self._get_state(ctx.guild.id)
        if mode is None:
            order = ("off", "track", "queue")
            state.loop_mode = order[(order.index(state.loop_mode) + 1) % len(order)]
        else:
            m = mode.strip().lower()
            if m in ("off", "disable", "disabled", "none", "stop"):
                state.loop_mode = "off"
            elif m in ("track", "song", "single", "one"):
                state.loop_mode = "track"
            elif m in ("queue", "playlist", "all", "on", "enable", "enabled"):
                state.loop_mode = "queue"
            else:
                await ctx.reply("Usage: `.loop [off|track|queue]`", delete_after=6, mention_author=False)
                return
        player = ctx.guild.voice_client
        if isinstance(player, wavelink.Player):
            await self._update_panel(state, player)
        labels = {"off": "Off", "track": "Track", "queue": "Queue"}
        await ctx.reply(f"🔁 Loop mode set to **{labels[state.loop_mode]}**.", delete_after=6, mention_author=False)

    @commands.command(
        name="loopqueue",
        aliases=["lq", "repeatqueue", "rq", "loopplaylist", "lp", "repeatplaylist"],
    )
    @commands.guild_only()
    async def prefix_loopqueue(self, ctx: commands.Context, mode: str | None = None) -> None:
        if not ctx.guild:
            return
        state = self._get_state(ctx.guild.id)
        if mode is None:
            target_on = state.loop_mode != "queue"
        else:
            m = mode.strip().lower()
            if m in ("on", "enable", "enabled", "true", "start", "yes"):
                target_on = True
            elif m in ("off", "disable", "disabled", "false", "stop", "no"):
                target_on = False
            else:
                await ctx.reply("Usage: `.loopqueue [on|off]`", delete_after=6, mention_author=False)
                return
        state.loop_mode = "queue" if target_on else "off"
        player = ctx.guild.voice_client
        if isinstance(player, wavelink.Player):
            await self._update_panel(state, player)
        await ctx.reply(
            "🔁 Queue loop **enabled** — finished songs will be added to the end of the queue until disabled."
            if target_on
            else "🔁 Queue loop **disabled**.",
            delete_after=8,
            mention_author=False,
        )

    @commands.command(name="music_debug", aliases=["mdebug"])
    @commands.guild_only()
    async def prefix_music_debug(self, ctx: commands.Context) -> None:
        if not ctx.guild:
            return
        player = ctx.guild.voice_client
        state = self._get_state(ctx.guild.id)
        node_lines = [f"{n.identifier}: {n.status.name} ({n.uri})" for n in wavelink.Pool.nodes.values()]
        lines = [
            f"• `wavelink`: `{wavelink.__version__}` | `nodes`: `{len(node_lines)}`",
            f"• `node_status`: `{', '.join(node_lines) or 'None'}`",
            f"• `connected`: `{bool(isinstance(player, wavelink.Player) and player.connected)}` | `playing`: `{bool(isinstance(player, wavelink.Player) and player.playing)}` | `paused`: `{bool(isinstance(player, wavelink.Player) and player.paused)}`",
            f"• `current`: `{state.current.title if state.current else None}` | `volume`: `{int(round(state.volume * 100))}%`",
        ]
        await ctx.reply(embed=make_embed("🛠️  Lavalink Music Diagnostics", "\n".join(lines), ACCENT_PLAYING), mention_author=False)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Music(bot))
