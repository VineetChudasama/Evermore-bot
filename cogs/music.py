"""High-quality VC music player with fast queuing, pre-fetching, and interactive controls."""

import asyncio
from collections import deque
from dataclasses import dataclass, field
import os
import queue
import random
import re
import shutil
import sys
import tempfile
import threading
import time
import uuid
import discord
from discord import app_commands
from discord.ext import commands
import yt_dlp
from utils.helpers import make_embed, pad_lines

try:
    import imageio_ffmpeg
except ImportError:
    imageio_ffmpeg = None  # type: ignore[assignment]

FFMPEG_BEFORE_OPTS = "-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5 -nostdin"
FFMPEG_OPTS = "-vn -threads 1"
EMPTY_VC_TIMEOUT_SEC = 60
PROGRESS_UPDATE_INTERVAL_SEC = 10

ACCENT_PLAYING = discord.Color(0x9146FF)
ACCENT_PAUSED = discord.Color(0x6C4ACB)
ACCENT_IDLE = discord.Color(0x292442)

YDL_SEARCH_OPTS = {
    "format": "bestaudio[ext=webm]/bestaudio[ext=m4a]/bestaudio/best",
    "noplaylist": False,
    "extract_flat": "in_playlist",
    "default_search": "ytsearch",
    "quiet": True,
    "no_warnings": True,
    "noprogress": True,
    "skip_download": True,
    "source_address": "0.0.0.0",
}

YDL_STREAM_OPTS = {
    "format": "bestaudio[ext=webm]/bestaudio[ext=m4a]/bestaudio/best",
    "noplaylist": True,
    "quiet": True,
    "no_warnings": True,
    "noprogress": True,
    "skip_download": True,
    "source_address": "0.0.0.0",
}


def _ydl_opts_with_cookies(opts: dict) -> dict:
    """Attach optional YouTube cookies file if YT_COOKIES_PATH or cookies.txt exists."""
    cookie_path = os.getenv("YT_COOKIES_PATH", "").strip()
    if not cookie_path:
        candidate = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "cookies.txt")
        if os.path.exists(candidate):
            cookie_path = candidate
    if cookie_path and os.path.exists(cookie_path):
        return {**opts, "cookiefile": cookie_path}
    return opts


def _get_ffmpeg_exe() -> str:
    """Return system ffmpeg or bundled imageio-ffmpeg binary (auto-installing only if missing and disk allows)."""
    if sys_ff := shutil.which("ffmpeg"):
        return sys_ff
    if imageio_ffmpeg is not None:
        return imageio_ffmpeg.get_ffmpeg_exe()
    try:
        if shutil.disk_usage(tempfile.gettempdir()).free > 150 * 1024 * 1024:
            import subprocess
            subprocess.run(
                [sys.executable, "-m", "pip", "install", "--no-cache-dir", "-q", "imageio-ffmpeg"],
                check=True,
                timeout=120,
            )
            import importlib
            mod = importlib.import_module("imageio_ffmpeg")
            return mod.get_ffmpeg_exe()
    except Exception:
        pass
    return "ffmpeg"


def _ensure_opus_loaded() -> bool:
    """Try loading libopus on Linux/Windows if not already loaded."""
    if discord.opus.is_loaded():
        return True
    try:
        discord.opus._load_default()
        if discord.opus.is_loaded():
            return True
    except Exception:
        pass
    for lib in ("libopus.so.0", "libopus.so", "opus", "libopus-0.dll"):
        try:
            discord.opus.load_opus(lib)
            if discord.opus.is_loaded():
                return True
        except Exception:
            continue
    return discord.opus.is_loaded()


class BufferedAudioSource(discord.AudioSource):
    """Pre-buffer audio frames in a background thread to prevent glitches and speed-up/slow-down."""

    def __init__(self, inner: discord.AudioSource, max_frames: int = 250) -> None:
        self._inner = inner
        self._q: queue.Queue[bytes] = queue.Queue(maxsize=max_frames)
        self._stop = threading.Event()
        self._eof = threading.Event()
        self._thread = threading.Thread(target=self._reader_loop, daemon=True)
        self._thread.start()

    def _reader_loop(self) -> None:
        try:
            while not self._stop.is_set():
                frame = self._inner.read()
                if not frame:
                    break
                while not self._stop.is_set():
                    try:
                        self._q.put(frame, timeout=0.25)
                        break
                    except queue.Full:
                        continue
        except Exception:
            pass
        finally:
            self._eof.set()
            try:
                self._q.put_nowait(b"")
            except queue.Full:
                pass

    def prime(self, min_frames: int = 50, timeout: float = 1.5) -> None:
        """Wait briefly for initial frames (1s) to buffer before starting playback."""
        deadline = time.monotonic() + timeout
        while not self._eof.is_set() and self._q.qsize() < min_frames and time.monotonic() < deadline:
            time.sleep(0.02)

    def read(self) -> bytes:
        if self._stop.is_set():
            return b""
        try:
            frame = self._q.get(timeout=1.5)
        except queue.Empty:
            return b""
        return frame

    def is_opus(self) -> bool:
        return self._inner.is_opus()

    def cleanup(self) -> None:
        self._stop.set()
        while not self._q.empty():
            try:
                self._q.get_nowait()
            except queue.Empty:
                break
        self._inner.cleanup()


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
    stream_url: str | None = None
    user_agent: str | None = None
    local_path: str | None = None
    raw_query: str | None = None


@dataclass
class GuildMusicState:
    guild_id: int
    queue: deque[Track] = field(default_factory=deque)
    current: Track | None = None
    volume: float = 1.0
    loop_mode: str = "off"  # "off" | "track" | "queue"
    shuffle_enabled: bool = False
    started_at: float | None = None
    paused_at: float | None = None
    paused_total: float = 0.0
    panel_message: discord.Message | None = None
    text_channel: discord.abc.Messageable | None = None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    empty_task: asyncio.Task | None = None
    prefetch_task: asyncio.Task | None = None
    progress_task: asyncio.Task | None = None


def _extract_sync(query: str, requester_id: int) -> list[Track]:
    """Extract track(s) quickly using yt-dlp (flat for playlists), with SoundCloud fallback."""
    is_url = query.startswith(("http://", "https://"))
    search_queries = [query] if is_url else [f"ytsearch1:{query}", f"scsearch1:{query}"]
    tracks: list[Track] = []
    search_opts = _ydl_opts_with_cookies(YDL_SEARCH_OPTS)
    last_exc: Exception | None = None

    for search_query in search_queries:
        try:
            with yt_dlp.YoutubeDL(search_opts) as ydl:
                info = ydl.extract_info(search_query, download=False)
        except Exception as exc:
            last_exc = exc
            continue
        if not info:
            continue
        entries = info.get("entries")
        if entries is not None:
            for entry in entries:
                if not entry:
                    continue
                url = entry.get("webpage_url") or entry.get("url")
                if not url:
                    continue
                if not str(url).startswith("http"):
                    url = f"https://www.youtube.com/watch?v={url}"
                thumbs = entry.get("thumbnails") or []
                thumb = entry.get("thumbnail") or (thumbs[-1].get("url") if thumbs else None)
                tracks.append(
                    Track(
                        title=(entry.get("title") or "Unknown Track")[:120],
                        webpage_url=url,
                        requester_id=requester_id,
                        duration=entry.get("duration"),
                        uploader=(entry.get("uploader") or entry.get("channel") or "YouTube")[:60],
                        thumbnail=thumb,
                        stream_url=entry.get("url") if "acodec" in entry and entry.get("url", "").startswith("http") else None,
                        raw_query=None if is_url else query,
                    )
                )
        else:
            url = info.get("webpage_url") or info.get("original_url") or query
            tracks.append(
                Track(
                    title=(info.get("title") or "Unknown Track")[:120],
                    webpage_url=url,
                    requester_id=requester_id,
                    duration=info.get("duration"),
                    uploader=(info.get("uploader") or info.get("channel") or "YouTube")[:60],
                    thumbnail=info.get("thumbnail"),
                    stream_url=info.get("url"),
                    user_agent=(info.get("http_headers") or {}).get("User-Agent"),
                    raw_query=None if is_url else query,
                )
            )
        if tracks:
            return tracks

    if last_exc:
        raise last_exc
    return tracks


def _clean_yt_error(exc: Exception) -> str:
    """Strip ANSI color codes from yt-dlp exceptions for clean Discord display."""
    cleaned = re.sub(r"\x1b\[[0-9;]*m", "", str(exc)).strip()
    return cleaned[:180]


def _apply_ydl_info(track: Track, info: dict) -> Track:
    """Populate Track metadata and stream URL from a yt-dlp info dict."""
    track.stream_url = info.get("url") or track.stream_url
    track.title = (info.get("title") or track.title)[:120]
    track.duration = info.get("duration") or track.duration
    track.thumbnail = info.get("thumbnail") or track.thumbnail
    track.uploader = (info.get("uploader") or info.get("channel") or track.uploader)[:60]
    headers = info.get("http_headers") or {}
    track.user_agent = headers.get("User-Agent") or track.user_agent
    return track


def _cleanup_local_file(path: str | None) -> None:
    if path:
        try:
            if os.path.exists(path):
                os.remove(path)
        except OSError:
            pass


def _resolve_stream_sync(track: Track) -> Track:
    """Download audio to a temp file (or resolve stream URL) with DRM/client fallbacks."""
    if track.local_path and os.path.exists(track.local_path):
        return track

    tmp_dir = tempfile.gettempdir()
    can_download = True
    try:
        can_download = shutil.disk_usage(tmp_dir).free > 50 * 1024 * 1024
    except OSError:
        can_download = False

    out_tmpl = os.path.join(tmp_dir, f"evermore_{uuid.uuid4().hex}.%(ext)s")
    base_opts = {
        **_ydl_opts_with_cookies(YDL_STREAM_OPTS),
        "skip_download": not can_download,
        "outtmpl": out_tmpl,
        "max_filesize": 35 * 1024 * 1024,
    }
    client_attempts: list[dict] = [
        base_opts,
        {**base_opts, "extractor_args": {"youtube": {"player_client": ["android_vr"]}}},
        {**base_opts, "extractor_args": {"youtube": {"player_client": ["tv_embedded"]}}},
    ]

    last_exc: Exception | None = None
    for opts in client_attempts:
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(track.webpage_url, download=can_download)
                if info:
                    if can_download:
                        fp = ydl.prepare_filename(info)
                        if fp and os.path.exists(fp):
                            track.local_path = fp
                            return _apply_ydl_info(track, info)
                    if info.get("url"):
                        return _apply_ydl_info(track, info)
        except Exception as exc:
            last_exc = exc

    # Last-resort fallback: search SoundCloud using clean query/title if YouTube is blocked/DRM on host IP
    if (track.raw_query or track.title) and ("youtube.com" in track.webpage_url or "youtu.be" in track.webpage_url):
        cleaned_title = re.sub(r"\s*[\(\[].*?[\)\]]", "", track.title).split("|")[0].strip()
        sc_query = track.raw_query or cleaned_title or track.title
        try:
            with yt_dlp.YoutubeDL(base_opts) as ydl:
                sc_info = ydl.extract_info(f"scsearch1:{sc_query}", download=can_download)
                entries = (sc_info or {}).get("entries") or []
                if entries and entries[0]:
                    if can_download:
                        fp = ydl.prepare_filename(entries[0])
                        if fp and os.path.exists(fp):
                            track.local_path = fp
                            return _apply_ydl_info(track, entries[0])
                    if entries[0].get("url"):
                        return _apply_ydl_info(track, entries[0])
        except Exception:
            pass

    if track.stream_url and "manifest" not in track.stream_url:
        return track
    if last_exc:
        raise last_exc
    return track


def _get_playback_position(state: GuildMusicState, vc: discord.VoiceClient | None) -> int:
    """Compute current track elapsed playback position in seconds."""
    if not state.current or state.started_at is None:
        return 0
    if state.paused_at is not None:
        elapsed = state.paused_at - state.started_at - state.paused_total
    else:
        elapsed = time.monotonic() - state.started_at - state.paused_total
    secs = max(0, int(elapsed))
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


def _build_player_embed(state: GuildMusicState, vc: discord.VoiceClient | None) -> discord.Embed:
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

    is_paused = bool(vc and vc.is_paused())
    elapsed = _get_playback_position(state, vc)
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
    ch_val = vc.channel.mention if (vc and vc.is_connected() and vc.channel) else "`Disconnected`"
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

    def __init__(self, state: GuildMusicState, page: int = 0) -> None:
        super().__init__(timeout=120)
        self.state = state
        self.page = page
        self._sync_buttons()

    def _total_pages(self) -> int:
        return max(1, (len(self.state.queue) + self.PER_PAGE - 1) // self.PER_PAGE)

    def _sync_buttons(self) -> None:
        total = self._total_pages()
        self.page = max(0, min(self.page, total - 1))
        self.btn_prev.disabled = self.page <= 0
        self.btn_next.disabled = self.page >= total - 1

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

    async def _check_same_vc(self, interaction: discord.Interaction) -> discord.VoiceClient | None:
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return None
        vc = interaction.guild.voice_client
        if not isinstance(vc, discord.VoiceClient) or not vc.is_connected():
            await interaction.response.send_message("I am not connected to a voice channel.", ephemeral=True)
            return None
        if not interaction.user.voice or interaction.user.voice.channel != vc.channel:
            await interaction.response.send_message(
                f"Join {vc.channel.mention} to control the music player.",
                ephemeral=True,
            )
            return None
        return vc

    def _sync_view(self, state: GuildMusicState, vc: discord.VoiceClient | None) -> "MusicPlayerView":
        return MusicPlayerView(
            self.cog,
            self.guild_id,
            is_paused=bool(vc and vc.is_paused()),
            shuffle_enabled=state.shuffle_enabled,
        )

    @discord.ui.button(emoji="⏸️", label="Pause", style=discord.ButtonStyle.primary, custom_id="evermore_music_toggle", row=0)
    async def btn_toggle(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        vc = await self._check_same_vc(interaction)
        if not vc:
            return
        state = self.cog._get_state(self.guild_id)
        if vc.is_paused():
            vc.resume()
            if state.paused_at is not None:
                state.paused_total += max(0.0, time.monotonic() - state.paused_at)
                state.paused_at = None
        elif vc.is_playing():
            vc.pause()
            state.paused_at = time.monotonic()
        else:
            await interaction.response.send_message("Nothing is currently playing.", ephemeral=True)
            return
        await interaction.response.edit_message(
            embed=_build_player_embed(state, vc),
            view=self._sync_view(state, vc),
        )

    @discord.ui.button(emoji="⏭️", label="Skip", style=discord.ButtonStyle.secondary, custom_id="evermore_music_skip", row=0)
    async def btn_skip(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        vc = await self._check_same_vc(interaction)
        if not vc:
            return
        state = self.cog._get_state(self.guild_id)
        if state.loop_mode == "track":
            state.loop_mode = "off"
        if vc.is_playing() or vc.is_paused():
            vc.stop()
            await interaction.response.send_message("⏭️ Skipped to the next track.", ephemeral=True)
        else:
            await interaction.response.send_message("Nothing is playing to skip.", ephemeral=True)

    @discord.ui.button(emoji="⏹️", label="Stop", style=discord.ButtonStyle.danger, custom_id="evermore_music_stop", row=0)
    async def btn_stop(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        vc = await self._check_same_vc(interaction)
        if not vc:
            return
        state = self.cog._get_state(self.guild_id)
        if state.progress_task and not state.progress_task.done():
            state.progress_task.cancel()
        state.queue.clear()
        state.current = None
        state.loop_mode = "off"
        state.started_at = None
        state.paused_at = None
        state.paused_total = 0.0
        vc.stop()
        await interaction.response.edit_message(
            embed=_build_player_embed(state, vc),
            view=self._sync_view(state, vc),
        )

    @discord.ui.button(emoji="🔁", label="Loop", style=discord.ButtonStyle.secondary, custom_id="evermore_music_loop", row=0)
    async def btn_loop(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        vc = await self._check_same_vc(interaction)
        if not vc:
            return
        state = self.cog._get_state(self.guild_id)
        order = ("off", "track", "queue")
        state.loop_mode = order[(order.index(state.loop_mode) + 1) % len(order)]
        await interaction.response.edit_message(
            embed=_build_player_embed(state, vc),
            view=self._sync_view(state, vc),
        )

    @discord.ui.button(emoji="🔀", label="Shuffle", style=discord.ButtonStyle.secondary, custom_id="evermore_music_shuffle", row=0)
    async def btn_shuffle(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        vc = await self._check_same_vc(interaction)
        if not vc:
            return
        state = self.cog._get_state(self.guild_id)
        state.shuffle_enabled = not state.shuffle_enabled
        if state.shuffle_enabled and len(state.queue) >= 2:
            items = list(state.queue)
            random.shuffle(items)
            state.queue = deque(items)
        await interaction.response.edit_message(
            embed=_build_player_embed(state, vc),
            view=self._sync_view(state, vc),
        )

    @discord.ui.button(emoji="🔉", label="Volume -", style=discord.ButtonStyle.secondary, custom_id="evermore_music_voldown", row=1)
    async def btn_voldown(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        vc = await self._check_same_vc(interaction)
        if not vc:
            return
        state = self.cog._get_state(self.guild_id)
        state.volume = max(0.1, round(state.volume - 0.1, 2))
        if isinstance(vc.source, discord.PCMVolumeTransformer):
            vc.source.volume = state.volume
        await interaction.response.edit_message(
            embed=_build_player_embed(state, vc),
            view=self._sync_view(state, vc),
        )

    @discord.ui.button(emoji="🔊", label="Volume +", style=discord.ButtonStyle.secondary, custom_id="evermore_music_volup", row=1)
    async def btn_volup(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        vc = await self._check_same_vc(interaction)
        if not vc:
            return
        state = self.cog._get_state(self.guild_id)
        state.volume = min(1.5, round(state.volume + 0.1, 2))
        if isinstance(vc.source, discord.PCMVolumeTransformer):
            vc.source.volume = state.volume
        await interaction.response.edit_message(
            embed=_build_player_embed(state, vc),
            view=self._sync_view(state, vc),
        )

    @discord.ui.button(emoji="📋", label="Queue", style=discord.ButtonStyle.secondary, custom_id="evermore_music_queue", row=1)
    async def btn_queue(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        state = self.cog._get_state(self.guild_id)
        qv = QueueView(state)
        await interaction.response.send_message(embed=qv.build_embed(), view=qv, ephemeral=True)

    @discord.ui.button(emoji="➕", label="Add Song", style=discord.ButtonStyle.success, custom_id="evermore_music_add", row=1)
    async def btn_add(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._check_same_vc(interaction):
            return
        await interaction.response.send_modal(AddSongModal(self.cog))

    @discord.ui.button(emoji="🚪", label="Leave", style=discord.ButtonStyle.danger, custom_id="evermore_music_leave", row=2)
    async def btn_leave(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        vc = await self._check_same_vc(interaction)
        if not vc:
            return
        await self.cog._cleanup_guild(self.guild_id, vc)
        await interaction.response.send_message("🚪 Disconnected from voice channel.", ephemeral=True)


class Music(commands.Cog):
    """High-quality VC music player with interactive controls."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self._states: dict[int, GuildMusicState] = {}
        self._ffmpeg_exe = _get_ffmpeg_exe()
        if sys.platform == "win32":
            try:
                import ctypes
                ctypes.windll.winmm.timeBeginPeriod(1)
            except Exception:
                pass
        opus_ok = _ensure_opus_loaded()
        print(f"[Music] ffmpeg={self._ffmpeg_exe} | opus_loaded={opus_ok}")

    def _get_state(self, guild_id: int) -> GuildMusicState:
        if guild_id not in self._states:
            self._states[guild_id] = GuildMusicState(guild_id=guild_id)
        return self._states[guild_id]

    @staticmethod
    def _build_queue_embed(state: GuildMusicState) -> discord.Embed:
        lines: list[str] = []
        if state.current:
            lines.append(f"▶️ **Now:** [{state.current.title}]({state.current.webpage_url}) (`{_format_duration(state.current.duration)}`)")
        if state.queue:
            for idx, tr in enumerate(list(state.queue)[:15], start=1):
                lines.append(f"`{idx}.` [{tr.title[:65]}]({tr.webpage_url}) (`{_format_duration(tr.duration)}`)")
            if len(state.queue) > 15:
                lines.append(f"\n*...and **{len(state.queue) - 15}** more tracks*")
        elif not state.current:
            lines.append("The queue is currently empty.")
        return make_embed(f"📜  Music Queue ({len(state.queue)} upcoming)", "\n\n".join(lines), discord.Color.teal())

    async def _cleanup_guild(self, guild_id: int, vc: discord.VoiceClient | None = None) -> None:
        state = self._states.get(guild_id)
        if state:
            if state.progress_task and not state.progress_task.done():
                state.progress_task.cancel()
            if state.empty_task and not state.empty_task.done():
                state.empty_task.cancel()
            if state.prefetch_task and not state.prefetch_task.done():
                state.prefetch_task.cancel()
            state.queue.clear()
            state.current = None
            state.loop_mode = "off"
            state.shuffle_enabled = False
            state.started_at = None
            state.paused_at = None
            state.paused_total = 0.0
            if state.panel_message:
                try:
                    await state.panel_message.edit(embed=_build_player_embed(state, None), view=None)
                except discord.HTTPException:
                    pass
                state.panel_message = None
        if vc and vc.is_connected():
            try:
                await vc.disconnect(force=True)
            except discord.HTTPException:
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
                    vc = guild.voice_client if guild else None
                    if (
                        not state.current
                        or not state.panel_message
                        or not isinstance(vc, discord.VoiceClient)
                        or not vc.is_connected()
                    ):
                        break
                    if vc.is_paused() or not vc.is_playing():
                        continue
                    try:
                        await state.panel_message.edit(
                            embed=_build_player_embed(state, vc),
                            view=MusicPlayerView(
                                self,
                                guild_id,
                                is_paused=vc.is_paused(),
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

    async def _prefetch_next(self, state: GuildMusicState) -> None:
        if not state.queue:
            return
        await asyncio.sleep(3.0)
        if not state.queue:
            return
        nxt = state.queue[0]
        if nxt.local_path or nxt.stream_url:
            return
        try:
            await asyncio.to_thread(_resolve_stream_sync, nxt)
        except Exception:
            pass

    async def _play_next(self, guild_id: int) -> None:
        state = self._get_state(guild_id)
        async with state.lock:
            guild = self.bot.get_guild(guild_id)
            vc = guild.voice_client if guild else None
            if not isinstance(vc, discord.VoiceClient) or not vc.is_connected():
                state.current = None
                return

            if state.loop_mode == "track" and state.current:
                next_track = state.current
                next_track.stream_url = None
            else:
                if state.loop_mode == "queue" and state.current:
                    state.current.stream_url = None
                    state.queue.append(state.current)
                if not state.queue:
                    if state.progress_task and not state.progress_task.done():
                        state.progress_task.cancel()
                    state.current = None
                    state.started_at = None
                    state.paused_at = None
                    state.paused_total = 0.0
                    await self._update_panel(state, vc)
                    return
                next_track = state.queue.popleft()

            try:
                next_track = await asyncio.to_thread(_resolve_stream_sync, next_track)
            except Exception as exc:
                if state.text_channel:
                    try:
                        await state.text_channel.send(
                            f"⚠️ Skipped **{next_track.title}** (`{_clean_yt_error(exc)}`).",
                            delete_after=8,
                        )
                    except discord.HTTPException:
                        pass
                state.current = None
                asyncio.create_task(self._play_next(guild_id))
                return

            if not next_track.local_path and not next_track.stream_url:
                asyncio.create_task(self._play_next(guild_id))
                return

            state.current = next_track

            audio_target = next_track.local_path or next_track.stream_url
            if next_track.local_path:
                before_opts = "-nostdin"
            else:
                before_opts = FFMPEG_BEFORE_OPTS
                if next_track.user_agent:
                    safe_ua = next_track.user_agent.replace('"', "")
                    before_opts = f'{before_opts} -user_agent "{safe_ua}"'

            stderr_file = tempfile.TemporaryFile(mode="w+b")
            started_at = time.monotonic()

            try:
                opus_ok = _ensure_opus_loaded()
                if opus_ok:
                    raw_source: discord.AudioSource = discord.FFmpegPCMAudio(
                        audio_target,
                        executable=self._ffmpeg_exe,
                        before_options=before_opts,
                        options=FFMPEG_OPTS,
                        stderr=stderr_file,
                    )
                    buffered_source = BufferedAudioSource(raw_source)
                    await asyncio.to_thread(buffered_source.prime)
                    source: discord.AudioSource = discord.PCMVolumeTransformer(buffered_source, volume=state.volume)
                else:
                    opus_opts = "-vn -threads 1"
                    if abs(state.volume - 1.0) >= 0.01:
                        opus_opts = f"{opus_opts} -af volume={state.volume}"
                    raw_source = discord.FFmpegOpusAudio(
                        audio_target,
                        bitrate=128,
                        executable=self._ffmpeg_exe,
                        before_options=before_opts,
                        options=opus_opts,
                        stderr=stderr_file,
                    )
                    buffered_source = BufferedAudioSource(raw_source)
                    await asyncio.to_thread(buffered_source.prime)
                    source = buffered_source
            except Exception as exc:
                stderr_file.close()
                _cleanup_local_file(next_track.local_path)
                next_track.local_path = None
                print(f"[Music FFmpeg Init Error] guild={guild_id}: {exc}")
                if state.text_channel:
                    try:
                        await state.text_channel.send(
                            f"⚠️ Could not start audio for **{next_track.title}**: `{exc}`",
                            delete_after=12,
                        )
                    except discord.HTTPException:
                        pass
                state.current = None
                asyncio.create_task(self._play_next(guild_id))
                return

            def _after_play(err: Exception | None) -> None:
                elapsed = time.monotonic() - started_at
                ffmpeg_err_text = ""
                try:
                    stderr_file.seek(0)
                    raw = stderr_file.read().decode("utf-8", errors="ignore").strip()
                    if raw:
                        ffmpeg_err_text = raw.splitlines()[-1][:200]
                except Exception:
                    pass
                finally:
                    try:
                        stderr_file.close()
                    except Exception:
                        pass

                _cleanup_local_file(next_track.local_path)
                next_track.local_path = None

                if err:
                    print(f"[Music Playback Error] guild={guild_id}: {err}")
                if (err or (elapsed < 2.0 and (next_track.duration or 0) > 5)) and ffmpeg_err_text:
                    print(f"[Music FFmpeg stderr] guild={guild_id}: {ffmpeg_err_text}")
                    if state.text_channel:
                        asyncio.run_coroutine_threadsafe(
                            state.text_channel.send(
                                f"⚠️ Audio stopped early for **{next_track.title}** (`{ffmpeg_err_text}`).",
                                delete_after=12,
                            ),
                            self.bot.loop,
                        )
                asyncio.run_coroutine_threadsafe(self._play_next(guild_id), self.bot.loop)

            try:
                vc.play(source, after=_after_play)
            except Exception as exc:
                stderr_file.close()
                _cleanup_local_file(next_track.local_path)
                next_track.local_path = None
                print(f"[Music vc.play Error] guild={guild_id}: {exc}")
                if state.text_channel:
                    try:
                        await state.text_channel.send(
                            f"⚠️ Voice playback error for **{next_track.title}**: `{exc}`",
                            delete_after=12,
                        )
                    except discord.HTTPException:
                        pass
                state.current = None
                return

            state.started_at = time.monotonic()
            state.paused_at = None
            state.paused_total = 0.0
            await self._update_panel(state, vc)
            self._start_progress_loop(guild_id)

            if state.prefetch_task and not state.prefetch_task.done():
                state.prefetch_task.cancel()
            state.prefetch_task = asyncio.create_task(self._prefetch_next(state))

    async def _update_panel(self, state: GuildMusicState, vc: discord.VoiceClient | None) -> None:
        embed = _build_player_embed(state, vc)
        view = MusicPlayerView(
            self,
            state.guild_id,
            is_paused=bool(vc and vc.is_paused()),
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
    ) -> tuple[discord.VoiceClient | None, str | None]:
        if not member.voice or not member.voice.channel:
            return None, "Join a voice channel first!"
        target_vc = member.voice.channel
        vc = guild.voice_client
        if isinstance(vc, discord.VoiceClient) and vc.is_connected():
            if vc.channel != target_vc:
                return None, f"Join {vc.channel.mention} to add songs to the queue!"
            return vc, None
        try:
            vc = await target_vc.connect(self_deaf=True)
            return vc, None
        except discord.ClientException as exc:
            return None, f"Voice connection error: `{exc}`"

    async def _handle_play_interaction(self, interaction: discord.Interaction, query: str) -> None:
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return
        try:
            await interaction.response.defer(ephemeral=True)
        except discord.NotFound:
            return
        vc, err = await self._ensure_vc(interaction.guild, interaction.user)
        if not vc:
            await interaction.followup.send(err or "Could not join VC.", ephemeral=True)
            return

        state = self._get_state(interaction.guild.id)
        if interaction.channel and hasattr(interaction.channel, "send"):
            state.text_channel = interaction.channel

        try:
            tracks = await asyncio.to_thread(_extract_sync, query, interaction.user.id)
        except Exception as exc:
            await interaction.followup.send(f"Could not load `{query}`: `{exc}`", ephemeral=True)
            return

        if not tracks:
            await interaction.followup.send(f"No results found for `{query}`.", ephemeral=True)
            return

        for tr in tracks:
            state.queue.append(tr)

        if not vc.is_playing() and not vc.is_paused():
            await self._play_next(interaction.guild.id)
            if len(tracks) > 1:
                await interaction.followup.send(f"🎶 Queued **{len(tracks)}** tracks and started playing!", ephemeral=True)
            else:
                await interaction.followup.send(f"🎶 Now playing **{tracks[0].title}**!", ephemeral=True)
        else:
            await self._update_panel(state, vc)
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
            vc = guild.voice_client if guild else None
            if isinstance(vc, discord.VoiceClient) and vc.is_connected():
                if not any(not m.bot for m in vc.channel.members):
                    await self._cleanup_guild(guild_id, vc)

        state.empty_task = asyncio.create_task(_wait_and_leave())

    def _cancel_empty_disconnect(self, guild_id: int) -> None:
        state = self._states.get(guild_id)
        if state and state.empty_task and not state.empty_task.done():
            state.empty_task.cancel()

    @commands.Cog.listener()
    async def on_voice_state_update(
        self,
        member: discord.Member,
        before: discord.VoiceState,
        after: discord.VoiceState,
    ) -> None:
        if member.bot:
            return
        vc = member.guild.voice_client
        if not isinstance(vc, discord.VoiceClient) or not vc.is_connected():
            return
        if after.channel == vc.channel:
            self._cancel_empty_disconnect(member.guild.id)
        elif before.channel == vc.channel and after.channel != vc.channel:
            if not any(not m.bot for m in vc.channel.members):
                self._schedule_empty_disconnect(member.guild.id)

    # ------------------------------------------------------------------
    # Slash Commands
    # ------------------------------------------------------------------

    @app_commands.command(name="connect", description="Connect Evermore to the voice channel you are currently in.")
    @app_commands.guild_only()
    async def connect(self, interaction: discord.Interaction) -> None:
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return
        await interaction.response.defer(ephemeral=True)
        vc, err = await self._ensure_vc(interaction.guild, interaction.user)
        if not vc:
            await interaction.followup.send(err or "Join a voice channel first!", ephemeral=True)
            return
        self._cancel_empty_disconnect(interaction.guild.id)
        state = self._get_state(interaction.guild.id)
        if interaction.channel and hasattr(interaction.channel, "send"):
            state.text_channel = interaction.channel
        await interaction.followup.send(
            embed=make_embed("🎙️  Connected to Voice", f"Joined {vc.channel.mention} and ready to play!", discord.Color.teal()),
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
        vc = interaction.guild.voice_client
        state = self._get_state(interaction.guild.id)
        if isinstance(vc, discord.VoiceClient) and vc.is_playing():
            vc.pause()
            state.paused_at = time.monotonic()
            await self._update_panel(state, vc)
            await interaction.response.send_message("⏸️ Playback paused.", ephemeral=True)
        else:
            await interaction.response.send_message("Nothing is playing.", ephemeral=True)

    @app_commands.command(name="resume", description="Resume paused playback.")
    @app_commands.guild_only()
    async def resume(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            return
        vc = interaction.guild.voice_client
        state = self._get_state(interaction.guild.id)
        if isinstance(vc, discord.VoiceClient) and vc.is_paused():
            vc.resume()
            if state.paused_at is not None:
                state.paused_total += max(0.0, time.monotonic() - state.paused_at)
                state.paused_at = None
            await self._update_panel(state, vc)
            await interaction.response.send_message("▶️ Playback resumed.", ephemeral=True)
        else:
            await interaction.response.send_message("Playback is not paused.", ephemeral=True)

    @app_commands.command(name="skip", description="Skip to the next song in the queue.")
    @app_commands.guild_only()
    async def skip(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            return
        vc = interaction.guild.voice_client
        state = self._get_state(interaction.guild.id)
        if state.loop_mode == "track":
            state.loop_mode = "off"
        if isinstance(vc, discord.VoiceClient) and (vc.is_playing() or vc.is_paused()):
            vc.stop()
            await interaction.response.send_message("⏭️ Skipped track.", ephemeral=True)
        else:
            await interaction.response.send_message("Nothing is playing to skip.", ephemeral=True)

    @app_commands.command(name="stop", description="Stop playback and clear the music queue.")
    @app_commands.guild_only()
    async def stop(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            return
        vc = interaction.guild.voice_client
        state = self._get_state(interaction.guild.id)
        state.queue.clear()
        state.current = None
        state.loop_mode = "off"
        if isinstance(vc, discord.VoiceClient):
            vc.stop()
            await self._update_panel(state, vc)
        await interaction.response.send_message("⏹️ Stopped playback and cleared the queue.", ephemeral=True)

    @app_commands.command(name="leave", description="Disconnect the bot from voice channel.")
    @app_commands.guild_only()
    async def leave(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            return
        vc = interaction.guild.voice_client
        if isinstance(vc, discord.VoiceClient) and vc.is_connected():
            await self._cleanup_guild(interaction.guild.id, vc)
            await interaction.response.send_message("👋 Left the voice channel.", ephemeral=True)
        else:
            await interaction.response.send_message("I am not in a voice channel.", ephemeral=True)

    @app_commands.command(name="queue", description="View upcoming songs in the music queue.")
    @app_commands.guild_only()
    async def queue(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            return
        qv = QueueView(self._get_state(interaction.guild.id))
        await interaction.response.send_message(embed=qv.build_embed(), view=qv, ephemeral=True)

    @app_commands.command(name="nowplaying", description="Show the interactive music player panel.")
    @app_commands.guild_only()
    async def nowplaying(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            return
        state = self._get_state(interaction.guild.id)
        vc = interaction.guild.voice_client if isinstance(interaction.guild.voice_client, discord.VoiceClient) else None
        view = MusicPlayerView(
            self,
            interaction.guild.id,
            is_paused=bool(vc and vc.is_paused()),
            shuffle_enabled=state.shuffle_enabled,
        )
        await interaction.response.send_message(embed=_build_player_embed(state, vc), view=view)
        state.panel_message = await interaction.original_response()

    @app_commands.command(name="volume", description="Set playback volume (10-150%).")
    @app_commands.describe(percent="Volume percentage from 10 to 150")
    @app_commands.guild_only()
    async def volume(self, interaction: discord.Interaction, percent: app_commands.Range[int, 10, 150]) -> None:
        if not interaction.guild:
            return
        state = self._get_state(interaction.guild.id)
        state.volume = percent / 100.0
        vc = interaction.guild.voice_client
        if isinstance(vc, discord.VoiceClient):
            if isinstance(vc.source, discord.PCMVolumeTransformer):
                vc.source.volume = state.volume
            await self._update_panel(state, vc)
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
        vc = interaction.guild.voice_client
        if isinstance(vc, discord.VoiceClient):
            await self._update_panel(state, vc)
        await interaction.response.send_message(f"🔁 Loop mode set to **{mode.name}**.", ephemeral=True)

    @app_commands.command(name="shuffle", description="Shuffle the music queue.")
    @app_commands.guild_only()
    async def shuffle(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            return
        state = self._get_state(interaction.guild.id)
        if len(state.queue) < 2:
            await interaction.response.send_message("Need at least 2 tracks in queue to shuffle.", ephemeral=True)
            return
        items = list(state.queue)
        random.shuffle(items)
        state.queue = deque(items)
        if isinstance(interaction.guild.voice_client, discord.VoiceClient):
            await self._update_panel(state, interaction.guild.voice_client)
        await interaction.response.send_message(f"🔀 Shuffled **{len(items)}** tracks.", ephemeral=True)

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
        if isinstance(interaction.guild.voice_client, discord.VoiceClient):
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
        vc, err = await self._ensure_vc(ctx.guild, ctx.author)
        if not vc:
            await ctx.reply(err or "Join a voice channel first!", delete_after=8, mention_author=False)
            return
        self._cancel_empty_disconnect(ctx.guild.id)
        state = self._get_state(ctx.guild.id)
        state.text_channel = ctx.channel
        await ctx.reply(
            embed=make_embed("🎙️  Connected to Voice", f"Joined {vc.channel.mention} and ready to play!", discord.Color.teal()),
            mention_author=False,
        )

    @commands.command(name="play", aliases=["p"])
    @commands.guild_only()
    async def prefix_play(self, ctx: commands.Context, *, query: str) -> None:
        if not ctx.guild or not isinstance(ctx.author, discord.Member):
            return
        vc, err = await self._ensure_vc(ctx.guild, ctx.author)
        if not vc:
            await ctx.reply(err or "Join a voice channel first!", delete_after=8, mention_author=False)
            return
        state = self._get_state(ctx.guild.id)
        state.text_channel = ctx.channel

        async with ctx.typing():
            try:
                tracks = await asyncio.to_thread(_extract_sync, query, ctx.author.id)
            except Exception as exc:
                await ctx.reply(f"Could not load `{query}`: `{exc}`", delete_after=10, mention_author=False)
                return

        if not tracks:
            await ctx.reply(f"No results found for `{query}`.", delete_after=8, mention_author=False)
            return

        for tr in tracks:
            state.queue.append(tr)

        if not vc.is_playing() and not vc.is_paused():
            await self._play_next(ctx.guild.id)
            if len(tracks) > 1:
                await ctx.reply(f"🎶 Queued **{len(tracks)}** tracks!", delete_after=6, mention_author=False)
        else:
            await self._update_panel(state, vc)
            if len(tracks) > 1:
                await ctx.reply(f"➕ Added **{len(tracks)}** tracks to the queue.", delete_after=6, mention_author=False)
            else:
                await ctx.reply(f"➕ Added **{tracks[0].title}** (`#{len(state.queue)}` in queue).", delete_after=6, mention_author=False)

    @commands.command(name="skip", aliases=["s"])
    @commands.guild_only()
    async def prefix_skip(self, ctx: commands.Context) -> None:
        if not ctx.guild:
            return
        vc = ctx.guild.voice_client
        state = self._get_state(ctx.guild.id)
        if state.loop_mode == "track":
            state.loop_mode = "off"
        if isinstance(vc, discord.VoiceClient) and (vc.is_playing() or vc.is_paused()):
            vc.stop()
            await ctx.reply("⏭️ Skipped.", delete_after=5, mention_author=False)

    @commands.command(name="pause")
    @commands.guild_only()
    async def prefix_pause(self, ctx: commands.Context) -> None:
        if not ctx.guild:
            return
        vc = ctx.guild.voice_client
        state = self._get_state(ctx.guild.id)
        if isinstance(vc, discord.VoiceClient) and vc.is_playing():
            vc.pause()
            state.paused_at = time.monotonic()
            await self._update_panel(state, vc)
            await ctx.reply("⏸️ Paused.", delete_after=5, mention_author=False)

    @commands.command(name="resume")
    @commands.guild_only()
    async def prefix_resume(self, ctx: commands.Context) -> None:
        if not ctx.guild:
            return
        vc = ctx.guild.voice_client
        state = self._get_state(ctx.guild.id)
        if isinstance(vc, discord.VoiceClient) and vc.is_paused():
            vc.resume()
            if state.paused_at is not None:
                state.paused_total += max(0.0, time.monotonic() - state.paused_at)
                state.paused_at = None
            await self._update_panel(state, vc)
            await ctx.reply("▶️ Resumed.", delete_after=5, mention_author=False)

    @commands.command(name="stop")
    @commands.guild_only()
    async def prefix_stop(self, ctx: commands.Context) -> None:
        if not ctx.guild:
            return
        state = self._get_state(ctx.guild.id)
        state.queue.clear()
        state.current = None
        state.loop_mode = "off"
        vc = ctx.guild.voice_client
        if isinstance(vc, discord.VoiceClient):
            vc.stop()
            await self._update_panel(state, vc)
        await ctx.reply("⏹️ Stopped and cleared queue.", delete_after=5, mention_author=False)

    @commands.command(name="leave", aliases=["dc", "disconnect"])
    @commands.guild_only()
    async def prefix_leave(self, ctx: commands.Context) -> None:
        if not ctx.guild:
            return
        vc = ctx.guild.voice_client
        if isinstance(vc, discord.VoiceClient) and vc.is_connected():
            await self._cleanup_guild(ctx.guild.id, vc)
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
        vc = ctx.guild.voice_client if isinstance(ctx.guild.voice_client, discord.VoiceClient) else None
        view = MusicPlayerView(
            self,
            ctx.guild.id,
            is_paused=bool(vc and vc.is_paused()),
            shuffle_enabled=state.shuffle_enabled,
        )
        state.panel_message = await ctx.reply(embed=_build_player_embed(state, vc), view=view, mention_author=False)

    @commands.command(name="volume", aliases=["vol"])
    @commands.guild_only()
    async def prefix_volume(self, ctx: commands.Context, percent: commands.Range[int, 10, 150]) -> None:
        if not ctx.guild:
            return
        state = self._get_state(ctx.guild.id)
        state.volume = percent / 100.0
        vc = ctx.guild.voice_client
        if isinstance(vc, discord.VoiceClient):
            if isinstance(vc.source, discord.PCMVolumeTransformer):
                vc.source.volume = state.volume
            await self._update_panel(state, vc)
        await ctx.reply(f"🔊 Volume set to **{percent}%**.", delete_after=5, mention_author=False)

    @commands.command(name="music_debug", aliases=["mdebug"])
    @commands.guild_only()
    async def prefix_music_debug(self, ctx: commands.Context) -> None:
        if not ctx.guild:
            return
        try:
            import davey as _davey
            davey_ver = getattr(_davey, "__version__", "installed")
        except Exception as exc:
            davey_ver = f"missing ({exc})"
        vc = ctx.guild.voice_client
        conn = getattr(vc, "_connection", None) if isinstance(vc, discord.VoiceClient) else None
        state = self._get_state(ctx.guild.id)
        ff_ok = bool(shutil.which(self._ffmpeg_exe) or os.path.exists(self._ffmpeg_exe))
        lines = [
            f"• `discord.py`: `{discord.__version__}` | `davey`: `{davey_ver}`",
            f"• `ffmpeg`: `{self._ffmpeg_exe}` (exists: `{ff_ok}`)",
            f"• `opus_loaded`: `{discord.opus.is_loaded()}`",
            f"• `vc`: `{bool(vc and vc.is_connected())}` | `playing`: `{bool(vc and vc.is_playing())}` | `paused`: `{bool(vc and vc.is_paused())}`",
            f"• `dave_session`: `{bool(getattr(conn, 'dave_session', None))}` | `can_encrypt`: `{getattr(conn, 'can_encrypt', None)}`",
            f"• `current`: `{state.current.title if state.current else None}` | `local`: `{bool(state.current and state.current.local_path)}`",
        ]
        await ctx.reply(embed=make_embed("🛠️  Music Diagnostics", "\n".join(lines), discord.Color.blurple()), mention_author=False)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Music(bot))
