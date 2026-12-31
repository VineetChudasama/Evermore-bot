"""Evermore 30-day Message & Voice Activity Tracker with custom Pillow stat card."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import io
import os
import time
import aiohttp
import discord
from discord import app_commands
from discord.ext import commands, tasks
from PIL import Image, ImageDraw, ImageFont
from pathlib import Path
from utils.db import (
    get_all_module_configs,
    get_server_stats_summary,
    get_stats_top,
    get_temp_vc,
    get_user_stats_summary,
    get_voice_leaderboard,
    record_daily_message,
    record_daily_voice,
)
from utils.helpers import make_embed

CANVAS_W = 1000
CANVAS_H = 620
SCALE = 2  # 2x supersampling for razor-sharp curves, rings, and typography

BG_COLOR = (17, 18, 22)
CARD_BG = (25, 26, 32)
CARD_INNER = (33, 35, 43)
BORDER_COL = (43, 45, 56)
TEXT_PRIMARY = (242, 243, 245)
TEXT_MUTED = (148, 155, 164)
TEXT_DIM = (109, 114, 125)
ACCENT_VIOLET = (88, 101, 242)   # Discord Blurple
ACCENT_TEAL = (45, 212, 191)     # Crisp Teal
ACCENT_AMBER = (240, 178, 50)    # Warm Gold

INTER_FONT_PATH = Path(__file__).resolve().parent.parent / "assets" / "fonts" / "Inter.ttf"

FONT_CANDIDATES = {
    False: (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        r"C:\Windows\Fonts\segoeui.ttf",
        r"C:\Windows\Fonts\arial.ttf",
    ),
    True: (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        r"C:\Windows\Fonts\segoeuib.ttf",
        r"C:\Windows\Fonts\arialbd.ttf",
    ),
}


def _load_font(bold: bool, size: int, weight: int | None = None) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    scaled = size * SCALE
    if INTER_FONT_PATH.exists():
        try:
            f = ImageFont.truetype(str(INTER_FONT_PATH), size=scaled)
            w = weight if weight is not None else (700 if bold else 400)
            opsz = max(14, min(32, size))
            f.set_variation_by_axes([opsz, w])
            return f
        except Exception:
            pass
    for path in FONT_CANDIDATES[bold]:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size=scaled)
            except OSError:
                continue
    return ImageFont.load_default()


def _clean_for_font(text: str, font: ImageFont.FreeTypeFont | ImageFont.ImageFont) -> str:
    """Strip glyphs unsupported by the font (matching .notdef box) so zero missing-glyph boxes render."""
    try:
        notdef = bytes(font.getmask("\ufffe"))
    except Exception:
        notdef = b""
    kept = []
    for ch in text:
        if ch in (" ", "\t"):
            kept.append(" ")
            continue
        try:
            mask = font.getmask(ch)
            if mask.getbbox() is not None and (not notdef or bytes(mask) != notdef):
                kept.append(ch)
        except Exception:
            pass
    cleaned = " ".join("".join(kept).split())
    return cleaned or "Channel"


def _day_keys_30(now_dt: datetime | None = None) -> list[str]:
    now = now_dt or datetime.now(timezone.utc)
    base = now.date()
    return [(base - timedelta(days=offset)).isoformat() for offset in range(29, -1, -1)]


def _fmt_hours_clean(seconds: float) -> str:
    hrs = seconds / 3600.0
    if seconds < 60:
        return "0 hrs"
    if hrs < 0.1:
        return f"{max(1, int(round(seconds / 60.0)))}m"
    if hrs >= 100:
        return f"{hrs:,.0f} hrs"
    s = f"{hrs:.2f}".rstrip("0").rstrip(".")
    return f"{s} hrs"


def _truncate_text(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont | ImageFont.ImageFont, max_w: int) -> str:
    clean = _clean_for_font(text, font)
    if draw.textlength(clean, font=font) <= max_w:
        return clean
    out = clean
    while len(out) > 1 and draw.textlength(out + "…", font=font) > max_w:
        out = out[:-1]
    return out + "…"


def _catmull_rom_spline(pts: list[tuple[float, float]], min_y: float, max_y: float, steps: int = 8) -> list[tuple[float, float]]:
    """Interpolate smooth Catmull-Rom curve through (x, y) points, clamped vertically."""
    if len(pts) < 3:
        return pts
    out: list[tuple[float, float]] = []
    ext = [pts[0], *pts, pts[-1]]
    for i in range(1, len(ext) - 2):
        p0, p1, p2, p3 = ext[i - 1], ext[i], ext[i + 1], ext[i + 2]
        for s in range(steps):
            t = s / steps
            t2, t3 = t * t, t * t * t
            x = 0.5 * ((2 * p1[0]) + (-p0[0] + p2[0]) * t + (2 * p0[0] - 5 * p1[0] + 4 * p2[0] - p3[0]) * t2 + (-p0[0] + 3 * p1[0] - 3 * p2[0] + p3[0]) * t3)
            y = 0.5 * ((2 * p1[1]) + (-p0[1] + p2[1]) * t + (2 * p0[1] - 5 * p1[1] + 4 * p2[1] - p3[1]) * t2 + (-p0[1] + 3 * p1[1] - 3 * p2[1] + p3[1]) * t3)
            out.append((x, max(min_y, min(max_y, y))))
    out.append(pts[-1])
    return out


def _draw_dashed_line(draw: ImageDraw.ImageDraw, x0: int, y: int, x1: int, color: tuple[int, int, int, int]) -> None:
    dash, gap = 6 * SCALE, 5 * SCALE
    x = x0
    while x < x1:
        draw.line((x, y, min(x1, x + dash), y), fill=color, width=SCALE)
        x += dash + gap


def _draw_activity_chart(
    draw: ImageDraw.ImageDraw,
    gx: int,
    gy: int,
    gw: int,
    gh: int,
    title: str,
    msg_series: list[int],
    vc_series: list[float],
    period_days: int,
    f_card_h: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    f_xs: ImageFont.FreeTypeFont | ImageFont.ImageFont,
) -> None:
    S = SCALE
    draw.rounded_rectangle((gx * S, gy * S, (gx + gw) * S, (gy + gh) * S), radius=14 * S, fill=CARD_BG + (255,), outline=BORDER_COL + (255,), width=S)
    draw.text(((gx + 20) * S, (gy + 14) * S), title, font=f_card_h, fill=TEXT_PRIMARY)

    # Legend
    draw.ellipse(((gx + gw - 196) * S, (gy + 19) * S, (gx + gw - 187) * S, (gy + 28) * S), fill=ACCENT_VIOLET + (255,))
    draw.text(((gx + gw - 181) * S, (gy + 16) * S), "Messages", font=f_xs, fill=TEXT_MUTED)
    draw.ellipse(((gx + gw - 96) * S, (gy + 19) * S, (gx + gw - 87) * S, (gy + 28) * S), fill=ACCENT_TEAL + (255,))
    draw.text(((gx + gw - 81) * S, (gy + 16) * S), "Voice", font=f_xs, fill=TEXT_MUTED)

    max_m = max(1, max(msg_series))
    max_v = max(0.1, max(vc_series))
    plot_x0 = (gx + 54) * S
    plot_x1 = (gx + gw - 24) * S
    plot_y0 = (gy + 46) * S
    plot_y1 = (gy + gh - 30) * S
    plot_w = plot_x1 - plot_x0
    plot_h = plot_y1 - plot_y0

    for frac, y_lbl in ((0.0, "0"), (0.5, f"{max_m // 2:,}" if max_m >= 2 else ""), (1.0, f"{max_m:,}")):
        ly = int(plot_y1 - plot_h * frac)
        if frac == 0.0:
            draw.line((plot_x0, ly, plot_x1, ly), fill=(48, 50, 62, 255), width=S)
        else:
            _draw_dashed_line(draw, plot_x0, ly, plot_x1, (44, 46, 58, 255))
        if y_lbl:
            lw = draw.textlength(y_lbl, font=f_xs)
            draw.text((plot_x0 - 10 * S - lw, ly - 7 * S), y_lbl, font=f_xs, fill=TEXT_DIM)

    n_pts = len(msg_series)
    if n_pts == 1:
        my = plot_y1 - int(min(1.0, msg_series[0] / max_m) * (plot_h - 4 * S))
        vy = plot_y1 - int(min(1.0, vc_series[0] / max_v) * (plot_h - 4 * S))
        draw.line((plot_x0, my, plot_x1, my), fill=ACCENT_VIOLET + (255,), width=int(2.5 * S))
        draw.line((plot_x0, vy, plot_x1, vy), fill=ACCENT_TEAL + (255,), width=int(2.5 * S))
        cx = (plot_x0 + plot_x1) // 2
        draw.ellipse((cx - 4 * S, my - 4 * S, cx + 4 * S, my + 4 * S), fill=ACCENT_VIOLET + (255,))
        draw.ellipse((cx - 4 * S, vy - 4 * S, cx + 4 * S, vy + 4 * S), fill=ACCENT_TEAL + (255,))
        draw.text((plot_x0, plot_y1 + 7 * S), "00:00 UTC", font=f_xs, fill=TEXT_DIM)
        tl = "Today"
        draw.text((plot_x1 - draw.textlength(tl, font=f_xs), plot_y1 + 7 * S), tl, font=f_xs, fill=TEXT_DIM)
        return

    m_pts = [(plot_x0 + (i / max(1, n_pts - 1)) * plot_w, plot_y1 - (min(1.0, float(v) / max_m) * (plot_h - 4 * S))) for i, v in enumerate(msg_series)]
    v_pts = [(plot_x0 + (i / max(1, n_pts - 1)) * plot_w, plot_y1 - (min(1.0, float(v) / max_v) * (plot_h - 4 * S))) for i, v in enumerate(vc_series)]

    sm_m = _catmull_rom_spline(m_pts, float(plot_y0), float(plot_y1))
    sm_v = _catmull_rom_spline(v_pts, float(plot_y0), float(plot_y1))

    draw.line(sm_m, fill=ACCENT_VIOLET + (255,), width=int(2.5 * S), joint="curve")
    draw.line(sm_v, fill=ACCENT_TEAL + (255,), width=int(2.5 * S), joint="curve")

    for (px, py), val in zip(m_pts, msg_series):
        if val > 0:
            draw.ellipse((px - 3 * S, py - 3 * S, px + 3 * S, py + 3 * S), fill=ACCENT_VIOLET + (255,))
    for (px, py), val in zip(v_pts, vc_series):
        if val > 0:
            draw.ellipse((px - 3 * S, py - 3 * S, px + 3 * S, py + 3 * S), fill=ACCENT_TEAL + (255,))

    if period_days == 1:
        draw.text((plot_x0, plot_y1 + 7 * S), "00:00 UTC", font=f_xs, fill=TEXT_DIM)
        mid_lbl = "12:00 UTC"
        draw.text(((plot_x0 + plot_x1) // 2 - draw.textlength(mid_lbl, font=f_xs) / 2, plot_y1 + 7 * S), mid_lbl, font=f_xs, fill=TEXT_DIM)
        tl = "23:00 UTC"
        draw.text((plot_x1 - draw.textlength(tl, font=f_xs), plot_y1 + 7 * S), tl, font=f_xs, fill=TEXT_DIM)
    else:
        draw.text((plot_x0, plot_y1 + 7 * S), f"{period_days}d ago", font=f_xs, fill=TEXT_DIM)
        mid_lbl = f"{period_days // 2}d ago"
        draw.text(((plot_x0 + plot_x1) // 2 - draw.textlength(mid_lbl, font=f_xs) / 2, plot_y1 + 7 * S), mid_lbl, font=f_xs, fill=TEXT_DIM)
        tl = "Today"
        draw.text((plot_x1 - draw.textlength(tl, font=f_xs), plot_y1 + 7 * S), tl, font=f_xs, fill=TEXT_DIM)


def _paste_circle_avatar(img: Image.Image, draw: ImageDraw.ImageDraw, avatar_bytes: bytes | None, x: int, y: int, size: int, ring_color: tuple[int, int, int]) -> None:
    S = SCALE
    xs, ys, sz = x * S, y * S, size * S
    draw.ellipse((xs - 2 * S, ys - 2 * S, xs + sz + 2 * S, ys + sz + 2 * S), outline=ring_color + (255,), width=2 * S)
    if avatar_bytes:
        try:
            av_im = Image.open(io.BytesIO(avatar_bytes)).convert("RGBA").resize((sz, sz), Image.Resampling.LANCZOS)
            mask = Image.new("L", (sz, sz), 0)
            ImageDraw.Draw(mask).ellipse((0, 0, sz, sz), fill=255)
            img.paste(av_im, (xs, ys), mask)
            return
        except Exception:
            pass
    draw.ellipse((xs, ys, xs + sz, ys + sz), fill=CARD_INNER + (255,))


def render_stats_card(
    *,
    display_name: str,
    username: str,
    guild_name: str,
    created_str: str,
    joined_str: str,
    avatar_bytes: bytes | None,
    stats: dict,
    top_text_name: str,
    top_vc_name: str,
) -> bytes:
    """Render a crisp 2x-supersampled Discord-native Evermore analytics PNG card."""
    S = SCALE
    img = Image.new("RGBA", (CANVAS_W * S, CANVAS_H * S), BG_COLOR + (255,))
    draw = ImageDraw.Draw(img, "RGBA")

    f_title = _load_font(True, 26, 700)
    f_sub = _load_font(False, 15, 400)
    f_card_h = _load_font(True, 16, 600)
    f_big = _load_font(True, 25, 700)
    f_med = _load_font(True, 16, 600)
    f_sm = _load_font(False, 14, 500)
    f_xs = _load_font(False, 11, 500)

    # ── Header Band ───────────────────────────────────────────────────────
    _paste_circle_avatar(img, draw, avatar_bytes, 30, 26, 70, ACCENT_VIOLET)

    name_x = (30 + 70 + 18) * S
    draw.text((name_x, 30 * S), _truncate_text(draw, display_name, f_title, 410 * S), font=f_title, fill=TEXT_PRIMARY)
    draw.text((name_x, 65 * S), _truncate_text(draw, f"@{username}  •  {guild_name}", f_sub, 410 * S), font=f_sub, fill=TEXT_MUTED)

    for idx, (lbl, val, accent) in enumerate((("CREATED ON", created_str, ACCENT_VIOLET), ("JOINED SERVER", joined_str, ACCENT_TEAL))):
        px, py, pw, ph = 594 + idx * 194, 28, 182, 64
        draw.rounded_rectangle((px * S, py * S, (px + pw) * S, (py + ph) * S), radius=12 * S, fill=CARD_BG + (255,), outline=BORDER_COL + (255,), width=S)
        draw.text(((px + 14) * S, (py + 12) * S), lbl, font=f_xs, fill=TEXT_DIM)
        draw.text(((px + 14) * S, (py + 31) * S), _truncate_text(draw, val, f_med, (pw - 28) * S), font=f_med, fill=TEXT_PRIMARY)
        draw.ellipse(((px + pw - 20) * S, (py + 14) * S, (px + pw - 13) * S, (py + 21) * S), fill=accent + (255,))

    # ── KPI Strip (3 cards) ───────────────────────────────────────────────
    period_days = int(stats.get("period_days", 30))
    msg_rank_str = f"#{stats['msg_rank']}" if stats["msg_rank"] else "Unranked"
    vc_rank_str = f"#{stats['vc_rank']}" if stats["vc_rank"] else "Unranked"
    active_str = f"{stats['active_days']} / {period_days} {'day' if period_days == 1 else 'days'}"

    kpis = [
        (f"MESSAGE RANK ({period_days}D)", msg_rank_str, ACCENT_VIOLET),
        (f"VOICE RANK ({period_days}D)", vc_rank_str, ACCENT_TEAL),
        (f"ACTIVE DAYS ({period_days}D)", active_str, ACCENT_AMBER),
    ]
    for i, (k_lbl, k_val, accent) in enumerate(kpis):
        kx, ky, kw, kh = 30 + i * 318, 114, 304, 76
        draw.rounded_rectangle((kx * S, ky * S, (kx + kw) * S, (ky + kh) * S), radius=14 * S, fill=CARD_BG + (255,), outline=BORDER_COL + (255,), width=S)
        draw.rounded_rectangle(((kx + 14) * S, (ky + 16) * S, (kx + 18) * S, (ky + kh - 16) * S), radius=2 * S, fill=accent + (255,))
        draw.text(((kx + 28) * S, (ky + 14) * S), k_lbl, font=f_xs, fill=TEXT_DIM)
        draw.text(((kx + 28) * S, (ky + 34) * S), k_val, font=f_big, fill=TEXT_PRIMARY)

    # ── Middle Row: Messages | Voice Activity | Top Channels ──────────────
    row_y, row_h, col_w = 206, 174, 304

    # Card 1: Messages
    x1 = 30
    draw.rounded_rectangle((x1 * S, row_y * S, (x1 + col_w) * S, (row_y + row_h) * S), radius=14 * S, fill=CARD_BG + (255,), outline=BORDER_COL + (255,), width=S)
    draw.text(((x1 + 18) * S, (row_y + 14) * S), "Messages", font=f_card_h, fill=TEXT_PRIMARY)
    m30 = max(1, stats["msg_30d"])
    for idx, (tag, val) in enumerate((("1d", stats["msg_1d"]), ("7d", stats["msg_7d"]), ("30d", stats["msg_30d"]))):
        by = row_y + 48 + idx * 39
        draw.rounded_rectangle(((x1 + 16) * S, by * S, (x1 + col_w - 16) * S, (by + 31) * S), radius=8 * S, fill=CARD_INNER + (255,))
        if val > 0:
            bw = max(8 * S, int((col_w - 32) * S * min(1.0, val / m30)))
            draw.rounded_rectangle(((x1 + 16) * S, (by + 28) * S, (x1 + 16) * S + bw, (by + 31) * S), radius=2 * S, fill=ACCENT_VIOLET + (230,))
        draw.text(((x1 + 26) * S, (by + 7) * S), tag, font=f_sm, fill=TEXT_MUTED)
        vt = f"{val:,} msgs"
        draw.text(((x1 + col_w - 26) * S - draw.textlength(vt, font=f_sm), (by + 7) * S), vt, font=f_sm, fill=TEXT_PRIMARY)

    # Card 2: Voice Activity
    x2 = 30 + 318
    draw.rounded_rectangle((x2 * S, row_y * S, (x2 + col_w) * S, (row_y + row_h) * S), radius=14 * S, fill=CARD_BG + (255,), outline=BORDER_COL + (255,), width=S)
    draw.text(((x2 + 18) * S, (row_y + 14) * S), "Voice Activity", font=f_card_h, fill=TEXT_PRIMARY)
    v30 = max(1.0, stats["vc_30d_sec"])
    for idx, (tag, sec_val) in enumerate((("1d", stats["vc_1d_sec"]), ("7d", stats["vc_7d_sec"]), ("30d", stats["vc_30d_sec"]))):
        by = row_y + 48 + idx * 39
        draw.rounded_rectangle(((x2 + 16) * S, by * S, (x2 + col_w - 16) * S, (by + 31) * S), radius=8 * S, fill=CARD_INNER + (255,))
        if sec_val > 0:
            bw = max(8 * S, int((col_w - 32) * S * min(1.0, sec_val / v30)))
            draw.rounded_rectangle(((x2 + 16) * S, (by + 28) * S, (x2 + 16) * S + bw, (by + 31) * S), radius=2 * S, fill=ACCENT_TEAL + (230,))
        draw.text(((x2 + 26) * S, (by + 7) * S), tag, font=f_sm, fill=TEXT_MUTED)
        vt = _fmt_hours_clean(sec_val)
        draw.text(((x2 + col_w - 26) * S - draw.textlength(vt, font=f_sm), (by + 7) * S), vt, font=f_sm, fill=TEXT_PRIMARY)

    # Card 3: Top Channels
    x3 = 30 + 318 * 2
    draw.rounded_rectangle((x3 * S, row_y * S, (x3 + col_w) * S, (row_y + row_h) * S), radius=14 * S, fill=CARD_BG + (255,), outline=BORDER_COL + (255,), width=S)
    draw.text(((x3 + 18) * S, (row_y + 14) * S), "Top Channels", font=f_card_h, fill=TEXT_PRIMARY)

    ty1 = row_y + 50
    draw.rounded_rectangle(((x3 + 16) * S, ty1 * S, (x3 + col_w - 16) * S, (ty1 + 50) * S), radius=9 * S, fill=CARD_INNER + (255,))
    draw.text(((x3 + 26) * S, (ty1 + 7) * S), "TEXT", font=f_xs, fill=ACCENT_VIOLET)
    t_cnt = f"{stats['top_text'][1]:,} msgs" if stats["top_text"] else "0 msgs"
    draw.text(((x3 + col_w - 26) * S - draw.textlength(t_cnt, font=f_xs), (ty1 + 7) * S), t_cnt, font=f_xs, fill=TEXT_MUTED)
    draw.text(((x3 + 26) * S, (ty1 + 24) * S), _truncate_text(draw, f"# {top_text_name}", f_sm, (col_w - 52) * S), font=f_sm, fill=TEXT_PRIMARY)

    ty2 = row_y + 110
    draw.rounded_rectangle(((x3 + 16) * S, ty2 * S, (x3 + col_w - 16) * S, (ty2 + 50) * S), radius=9 * S, fill=CARD_INNER + (255,))
    draw.text(((x3 + 26) * S, (ty2 + 7) * S), "VOICE", font=f_xs, fill=ACCENT_TEAL)
    v_hrs = _fmt_hours_clean(stats["top_vc"][3]) if stats["top_vc"] else "0 hrs"
    draw.text(((x3 + col_w - 26) * S - draw.textlength(v_hrs, font=f_xs), (ty2 + 7) * S), v_hrs, font=f_xs, fill=TEXT_MUTED)
    draw.ellipse(((x3 + 26) * S, (ty2 + 29) * S, (x3 + 33) * S, (ty2 + 36) * S), fill=ACCENT_TEAL + (255,))
    draw.text(((x3 + 40) * S, (ty2 + 24) * S), _truncate_text(draw, top_vc_name, f_sm, (col_w - 66) * S), font=f_sm, fill=TEXT_PRIMARY)

    # ── Bottom Row: Smooth Spline Line Graph ──────────────────────────────
    trend_title = "Today's Activity (24h)" if period_days == 1 else f"{period_days}-Day Activity Trend"
    _draw_activity_chart(draw, 30, 396, CANVAS_W - 60, 182, trend_title, stats["msg_series"], stats["vc_series"], period_days, f_card_h, f_xs)

    period_foot = "Today (UTC)" if period_days == 1 else f"Last {period_days} Days (UTC)"
    draw.text((30 * S, (CANVAS_H - 28) * S), f"Evermore Analytics  •  {period_foot}", font=f_xs, fill=TEXT_DIM)
    r_foot = "Temp VCs grouped per member"
    draw.text(((CANVAS_W - 30) * S - draw.textlength(r_foot, font=f_xs), (CANVAS_H - 28) * S), r_foot, font=f_xs, fill=TEXT_DIM)

    out = img.convert("RGB").resize((CANVAS_W, CANVAS_H), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    out.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def render_server_stats_card(
    *,
    guild_name: str,
    member_count: int,
    icon_bytes: bytes | None,
    stats: dict,
    top_text_name: str,
    top_vc_name: str,
) -> bytes:
    """Render a crisp 2x-supersampled Server Overview 30-day PNG card."""
    S = SCALE
    img = Image.new("RGBA", (CANVAS_W * S, CANVAS_H * S), BG_COLOR + (255,))
    draw = ImageDraw.Draw(img, "RGBA")

    f_title = _load_font(True, 26, 700)
    f_sub = _load_font(False, 15, 400)
    f_card_h = _load_font(True, 16, 600)
    f_big = _load_font(True, 25, 700)
    f_med = _load_font(True, 16, 600)
    f_sm = _load_font(False, 14, 500)
    f_xs = _load_font(False, 11, 500)

    _paste_circle_avatar(img, draw, icon_bytes, 30, 26, 70, ACCENT_VIOLET)
    name_x = (30 + 70 + 18) * S
    draw.text((name_x, 30 * S), _truncate_text(draw, guild_name, f_title, 420 * S), font=f_title, fill=TEXT_PRIMARY)
    draw.text((name_x, 65 * S), "Server Overview  •  30-Day Analytics", font=f_sub, fill=TEXT_MUTED)

    for idx, (lbl, val, accent) in enumerate((("TOTAL MEMBERS", f"{member_count:,}", ACCENT_VIOLET), ("ACTIVE (30D)", f"{stats['active_members']:,}", ACCENT_TEAL))):
        px, py, pw, ph = 594 + idx * 194, 28, 182, 64
        draw.rounded_rectangle((px * S, py * S, (px + pw) * S, (py + ph) * S), radius=12 * S, fill=CARD_BG + (255,), outline=BORDER_COL + (255,), width=S)
        draw.text(((px + 14) * S, (py + 12) * S), lbl, font=f_xs, fill=TEXT_DIM)
        draw.text(((px + 14) * S, (py + 31) * S), val, font=f_med, fill=TEXT_PRIMARY)
        draw.ellipse(((px + pw - 20) * S, (py + 14) * S, (px + pw - 13) * S, (py + 21) * S), fill=accent + (255,))

    kpis = [
        ("TOTAL MESSAGES (30D)", f"{stats['msg_30d']:,}", ACCENT_VIOLET),
        ("TOTAL VOICE (30D)", _fmt_hours_clean(stats["vc_30d_sec"]), ACCENT_TEAL),
        ("ACTIVE MEMBERS (30D)", f"{stats['active_members']:,}", ACCENT_AMBER),
    ]
    for i, (k_lbl, k_val, accent) in enumerate(kpis):
        kx, ky, kw, kh = 30 + i * 318, 114, 304, 76
        draw.rounded_rectangle((kx * S, ky * S, (kx + kw) * S, (ky + kh) * S), radius=14 * S, fill=CARD_BG + (255,), outline=BORDER_COL + (255,), width=S)
        draw.rounded_rectangle(((kx + 14) * S, (ky + 16) * S, (kx + 18) * S, (ky + kh - 16) * S), radius=2 * S, fill=accent + (255,))
        draw.text(((kx + 28) * S, (ky + 14) * S), k_lbl, font=f_xs, fill=TEXT_DIM)
        draw.text(((kx + 28) * S, (ky + 34) * S), k_val, font=f_big, fill=TEXT_PRIMARY)

    row_y, row_h, col_w = 206, 174, 304
    x1 = 30
    draw.rounded_rectangle((x1 * S, row_y * S, (x1 + col_w) * S, (row_y + row_h) * S), radius=14 * S, fill=CARD_BG + (255,), outline=BORDER_COL + (255,), width=S)
    draw.text(((x1 + 18) * S, (row_y + 14) * S), "Server Messages", font=f_card_h, fill=TEXT_PRIMARY)
    m30 = max(1, stats["msg_30d"])
    for idx, (tag, val) in enumerate((("1d", stats["msg_1d"]), ("7d", stats["msg_7d"]), ("30d", stats["msg_30d"]))):
        by = row_y + 48 + idx * 39
        draw.rounded_rectangle(((x1 + 16) * S, by * S, (x1 + col_w - 16) * S, (by + 31) * S), radius=8 * S, fill=CARD_INNER + (255,))
        if val > 0:
            bw = max(8 * S, int((col_w - 32) * S * min(1.0, val / m30)))
            draw.rounded_rectangle(((x1 + 16) * S, (by + 28) * S, (x1 + 16) * S + bw, (by + 31) * S), radius=2 * S, fill=ACCENT_VIOLET + (230,))
        draw.text(((x1 + 26) * S, (by + 7) * S), tag, font=f_sm, fill=TEXT_MUTED)
        vt = f"{val:,} msgs"
        draw.text(((x1 + col_w - 26) * S - draw.textlength(vt, font=f_sm), (by + 7) * S), vt, font=f_sm, fill=TEXT_PRIMARY)

    x2 = 30 + 318
    draw.rounded_rectangle((x2 * S, row_y * S, (x2 + col_w) * S, (row_y + row_h) * S), radius=14 * S, fill=CARD_BG + (255,), outline=BORDER_COL + (255,), width=S)
    draw.text(((x2 + 18) * S, (row_y + 14) * S), "Server Voice", font=f_card_h, fill=TEXT_PRIMARY)
    v30 = max(1.0, stats["vc_30d_sec"])
    for idx, (tag, sec_val) in enumerate((("1d", stats["vc_1d_sec"]), ("7d", stats["vc_7d_sec"]), ("30d", stats["vc_30d_sec"]))):
        by = row_y + 48 + idx * 39
        draw.rounded_rectangle(((x2 + 16) * S, by * S, (x2 + col_w - 16) * S, (by + 31) * S), radius=8 * S, fill=CARD_INNER + (255,))
        if sec_val > 0:
            bw = max(8 * S, int((col_w - 32) * S * min(1.0, sec_val / v30)))
            draw.rounded_rectangle(((x2 + 16) * S, (by + 28) * S, (x2 + 16) * S + bw, (by + 31) * S), radius=2 * S, fill=ACCENT_TEAL + (230,))
        draw.text(((x2 + 26) * S, (by + 7) * S), tag, font=f_sm, fill=TEXT_MUTED)
        vt = _fmt_hours_clean(sec_val)
        draw.text(((x2 + col_w - 26) * S - draw.textlength(vt, font=f_sm), (by + 7) * S), vt, font=f_sm, fill=TEXT_PRIMARY)

    x3 = 30 + 318 * 2
    draw.rounded_rectangle((x3 * S, row_y * S, (x3 + col_w) * S, (row_y + row_h) * S), radius=14 * S, fill=CARD_BG + (255,), outline=BORDER_COL + (255,), width=S)
    draw.text(((x3 + 18) * S, (row_y + 14) * S), "Top Channels", font=f_card_h, fill=TEXT_PRIMARY)

    ty1 = row_y + 50
    draw.rounded_rectangle(((x3 + 16) * S, ty1 * S, (x3 + col_w - 16) * S, (ty1 + 50) * S), radius=9 * S, fill=CARD_INNER + (255,))
    draw.text(((x3 + 26) * S, (ty1 + 7) * S), "TEXT", font=f_xs, fill=ACCENT_VIOLET)
    t_cnt = f"{stats['top_text'][1]:,} msgs" if stats["top_text"] else "0 msgs"
    draw.text(((x3 + col_w - 26) * S - draw.textlength(t_cnt, font=f_xs), (ty1 + 7) * S), t_cnt, font=f_xs, fill=TEXT_MUTED)
    draw.text(((x3 + 26) * S, (ty1 + 24) * S), _truncate_text(draw, f"# {top_text_name}", f_sm, (col_w - 52) * S), font=f_sm, fill=TEXT_PRIMARY)

    ty2 = row_y + 110
    draw.rounded_rectangle(((x3 + 16) * S, ty2 * S, (x3 + col_w - 16) * S, (ty2 + 50) * S), radius=9 * S, fill=CARD_INNER + (255,))
    draw.text(((x3 + 26) * S, (ty2 + 7) * S), "VOICE (PERMANENT)", font=f_xs, fill=ACCENT_TEAL)
    v_hrs = _fmt_hours_clean(stats["top_vc"][2]) if stats["top_vc"] else "0 hrs"
    draw.text(((x3 + col_w - 26) * S - draw.textlength(v_hrs, font=f_xs), (ty2 + 7) * S), v_hrs, font=f_xs, fill=TEXT_MUTED)
    draw.ellipse(((x3 + 26) * S, (ty2 + 29) * S, (x3 + 33) * S, (ty2 + 36) * S), fill=ACCENT_TEAL + (255,))
    draw.text(((x3 + 40) * S, (ty2 + 24) * S), _truncate_text(draw, top_vc_name, f_sm, (col_w - 66) * S), font=f_sm, fill=TEXT_PRIMARY)

    _draw_activity_chart(draw, 30, 396, CANVAS_W - 60, 182, "Server 30-Day Activity Trend", stats["msg_series"], stats["vc_series"], 30, f_card_h, f_xs)
    draw.text((30 * S, (CANVAS_H - 28) * S), "Evermore Analytics  •  Last 30 Days (UTC)", font=f_xs, fill=TEXT_DIM)

    out = img.convert("RGB").resize((CANVAS_W, CANVAS_H), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    out.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def render_stats_top_card(
    *,
    guild_name: str,
    icon_bytes: bytes | None,
    msg_users: list[tuple[str, str]],
    msg_channels: list[tuple[str, str]],
    vc_users: list[tuple[str, str]],
    vc_channels: list[tuple[str, str]],
) -> bytes:
    """Render a crisp 2x-supersampled Top Statistics (Top 3 Members & Channels) PNG card."""
    W, H, S = 980, 600, SCALE
    img = Image.new("RGBA", (W * S, H * S), BG_COLOR + (255,))
    draw = ImageDraw.Draw(img, "RGBA")

    f_title = _load_font(True, 25, 700)
    f_sub = _load_font(False, 14, 400)
    f_sec = _load_font(True, 16, 600)
    f_row = _load_font(False, 15, 500)
    f_val = _load_font(True, 14, 600)
    f_xs = _load_font(False, 11, 500)

    _paste_circle_avatar(img, draw, icon_bytes, 30, 24, 60, ACCENT_VIOLET)
    draw.text((106 * S, 26 * S), _truncate_text(draw, guild_name, f_title, 540 * S), font=f_title, fill=TEXT_PRIMARY)
    draw.text((106 * S, 58 * S), "Top Statistics  •  Last 30 Days", font=f_sub, fill=TEXT_MUTED)

    def _draw_top_panel(x: int, y: int, w: int, h: int, title: str, accent: tuple[int, int, int], items: list[tuple[str, str]]) -> None:
        draw.rounded_rectangle((x * S, y * S, (x + w) * S, (y + h) * S), radius=14 * S, fill=CARD_BG + (255,), outline=BORDER_COL + (255,), width=S)
        draw.text(((x + 18) * S, (y + 15) * S), title, font=f_sec, fill=TEXT_PRIMARY)
        draw.ellipse(((x + w - 24) * S, (y + 20) * S, (x + w - 16) * S, (y + 28) * S), fill=accent + (255,))
        rank_colors = [(240, 178, 50), (186, 195, 209), (205, 133, 63)]
        for i in range(3):
            ry = y + 50 + i * 50
            draw.rounded_rectangle(((x + 16) * S, ry * S, (x + w - 16) * S, (ry + 42) * S), radius=9 * S, fill=CARD_INNER + (255,))
            r_col = rank_colors[i]
            draw.rounded_rectangle(((x + 24) * S, (ry + 9) * S, (x + 54) * S, (ry + 33) * S), radius=6 * S, fill=(24, 25, 31, 255), outline=r_col + (220,), width=S)
            r_txt = f"#{i + 1}"
            rw = draw.textlength(r_txt, font=f_val)
            draw.text(((x + 39) * S - rw / 2, (ry + 12) * S), r_txt, font=f_val, fill=r_col)

            name_str, val_str = items[i] if i < len(items) else ("No data yet", "-")
            vw = draw.textlength(val_str, font=f_val)
            pill_w = max(54 * S, int(vw + 20 * S))
            draw.rounded_rectangle(((x + w - 24) * S - pill_w, (ry + 8) * S, (x + w - 24) * S, (ry + 34) * S), radius=7 * S, fill=(24, 25, 31, 255))
            draw.text(((x + w - 24) * S - pill_w + (pill_w - vw) / 2, (ry + 12) * S), val_str, font=f_val, fill=accent)
            draw.text(((x + 64) * S, (ry + 11) * S), _truncate_text(draw, name_str, f_row, (w - 96) * S - pill_w), font=f_row, fill=TEXT_PRIMARY)

    col_w, pan_h = 450, 212
    _draw_top_panel(30, 108, col_w, pan_h, "Top Members  •  Messages", ACCENT_VIOLET, msg_users)
    _draw_top_panel(500, 108, col_w, pan_h, "Top Channels  •  Messages", ACCENT_VIOLET, msg_channels)
    _draw_top_panel(30, 338, col_w, pan_h, "Top Members  •  Voice (incl. Temp VC)", ACCENT_TEAL, vc_users)
    _draw_top_panel(500, 338, col_w, pan_h, "Top Voice Channels", ACCENT_TEAL, vc_channels)

    draw.text((30 * S, (H - 28) * S), "Evermore Analytics  •  Last 30 Days (UTC)", font=f_xs, fill=TEXT_DIM)
    r_foot = "Member Voice includes Temp VCs"
    draw.text(((W - 30) * S - draw.textlength(r_foot, font=f_xs), (H - 28) * S), r_foot, font=f_xs, fill=TEXT_DIM)

    out = img.convert("RGB").resize((W, H), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    out.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


class StatsPeriodView(discord.ui.View):
    """Buttons below /stats to switch between 1d, 7d, and 30d views."""

    def __init__(self, cog: "Stats", guild_id: int, target_id: int, active_days: int = 30) -> None:
        super().__init__(timeout=180)
        self.cog = cog
        self.guild_id = guild_id
        self.target_id = target_id
        self.active_days = active_days
        self._sync_styles()

    def _sync_styles(self) -> None:
        self.btn_1d.style = discord.ButtonStyle.primary if self.active_days == 1 else discord.ButtonStyle.secondary
        self.btn_7d.style = discord.ButtonStyle.primary if self.active_days == 7 else discord.ButtonStyle.secondary
        self.btn_30d.style = discord.ButtonStyle.primary if self.active_days == 30 else discord.ButtonStyle.secondary

    async def _switch(self, interaction: discord.Interaction, days: int) -> None:
        guild = interaction.guild or self.cog.bot.get_guild(self.guild_id)
        if not guild:
            return
        member = guild.get_member(self.target_id)
        if not member:
            await interaction.response.send_message("Member is no longer in this server.", ephemeral=True)
            return
        await interaction.response.defer()
        self.active_days = days
        self._sync_styles()
        file = await self.cog._generate_stats_file(guild, member, period_days=days)
        await interaction.edit_original_response(attachments=[file], view=self)

    @discord.ui.button(label="1d", style=discord.ButtonStyle.secondary)
    async def btn_1d(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._switch(interaction, 1)

    @discord.ui.button(label="7d", style=discord.ButtonStyle.secondary)
    async def btn_7d(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._switch(interaction, 7)

    @discord.ui.button(label="30d", style=discord.ButtonStyle.primary)
    async def btn_30d(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._switch(interaction, 30)


class Stats(commands.Cog):
    """30-day Message & Voice Activity tracking (including unified Temp VC hours)."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        # (guild_id, user_id) -> (channel_key, channel_name, is_temp_vc, start_ts)
        self._active_vc: dict[tuple[int, int], tuple[str, str, bool, float]] = {}

    async def cog_load(self) -> None:
        if not self._flush_vc_loop.is_running():
            self._flush_vc_loop.start()
        if self.bot.is_ready():
            await self._seed_current_vc_members()

    async def cog_unload(self) -> None:
        if self._flush_vc_loop.is_running():
            self._flush_vc_loop.cancel()
        await self._flush_all_sessions()

    @commands.Cog.listener()
    async def on_ready(self) -> None:
        await self._seed_current_vc_members()

    async def _resolve_vc_identity(self, channel: discord.VoiceChannel | discord.StageChannel) -> tuple[str, str, bool]:
        """Return (channel_key, display_name, is_temp_vc), grouping all Temp VCs as User's VC."""
        if isinstance(channel, discord.VoiceChannel):
            rec = await get_temp_vc(channel.id)
            if rec:
                return "temp_vc", "User's VC", True
        return str(channel.id), channel.name, False

    async def _seed_current_vc_members(self) -> None:
        now_ts = time.time()
        for guild in self.bot.guilds:
            for vc in [*guild.voice_channels, *guild.stage_channels]:
                if not vc.members:
                    continue
                c_key, c_name, is_temp = await self._resolve_vc_identity(vc)
                for member in vc.members:
                    if not member.bot and (guild.id, member.id) not in self._active_vc:
                        self._active_vc[(guild.id, member.id)] = (c_key, c_name, is_temp, now_ts)

    async def _flush_session(self, guild_id: int, user_id: int, now_ts: float | None = None, *, keep_active: bool = False) -> None:
        session = self._active_vc.get((guild_id, user_id)) if keep_active else self._active_vc.pop((guild_id, user_id), None)
        if not session:
            return
        c_key, c_name, is_temp, start_ts = session
        end_ts = now_ts or time.time()
        if end_ts <= start_ts:
            return

        # Split cleanly across UTC hour boundaries for both daily and 24h hourly charts
        cur_ts = start_ts
        while cur_ts < end_ts:
            cur_dt = datetime.fromtimestamp(cur_ts, tz=timezone.utc)
            next_hr = (cur_dt + timedelta(hours=1)).replace(minute=0, second=0, microsecond=0).timestamp()
            chunk_end = min(end_ts, next_hr)
            secs = chunk_end - cur_ts
            if secs >= 1.0:
                await record_daily_voice(
                    guild_id, user_id, c_key, c_name, is_temp,
                    cur_dt.date().isoformat(), secs, hour_utc=cur_dt.hour,
                )
            cur_ts = chunk_end

        if keep_active:
            self._active_vc[(guild_id, user_id)] = (c_key, c_name, is_temp, end_ts)

    async def _flush_all_sessions(self, *, keep_active: bool = False) -> None:
        now_ts = time.time()
        for gid, uid in list(self._active_vc.keys()):
            await self._flush_session(gid, uid, now_ts, keep_active=keep_active)

    @tasks.loop(minutes=5)
    async def _flush_vc_loop(self) -> None:
        await self._flush_all_sessions(keep_active=True)

    @_flush_vc_loop.before_loop
    async def _before_flush_vc_loop(self) -> None:
        await self.bot.wait_until_ready()

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or not message.guild:
            return
        cfgs = await get_all_module_configs(message.guild.id)
        rec = cfgs.get("message_tracking")
        if rec:
            if not rec.get("enabled", True):
                return
            cfg = rec.get("config", {})
            cids = {int(x) for x in cfg.get("channel_ids", [])}
            mode = cfg.get("mode", "exclude")
            ch_id = message.channel.id
            parent_id = getattr(message.channel, "parent_id", None)
            in_list = (ch_id in cids) or (parent_id is not None and parent_id in cids)
            if (mode == "exclude" and in_list) or (mode == "include" and not in_list):
                return
        now_utc = datetime.now(timezone.utc)
        await record_daily_message(
            message.guild.id, message.author.id, message.channel.id,
            now_utc.date().isoformat(), hour_utc=now_utc.hour,
        )

    @commands.Cog.listener()
    async def on_voice_state_update(
        self,
        member: discord.Member,
        before: discord.VoiceState,
        after: discord.VoiceState,
    ) -> None:
        if member.bot:
            return
        key = (member.guild.id, member.id)
        now_ts = time.time()

        if before.channel and before.channel != after.channel:
            await self._flush_session(member.guild.id, member.id, now_ts, keep_active=False)

        if after.channel and after.channel != before.channel:
            if not (after.self_deaf and after.deaf):
                c_key, c_name, is_temp = await self._resolve_vc_identity(after.channel)
                self._active_vc[key] = (c_key, c_name, is_temp, now_ts)
            else:
                c_key, c_name, is_temp = await self._resolve_vc_identity(after.channel)
                self._active_vc[key] = (c_key, c_name, is_temp, now_ts)

    async def _fetch_avatar(self, user: discord.abc.User) -> bytes | None:
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=6)) as session:
                async with session.get(user.display_avatar.with_size(256).url) as resp:
                    if resp.status == 200:
                        return await resp.read()
        except Exception:
            pass
        return None

    async def _generate_stats_file(self, guild: discord.Guild, target: discord.Member, period_days: int = 30) -> discord.File:
        await self._flush_session(guild.id, target.id, time.time(), keep_active=True)
        days = _day_keys_30()
        stats = await get_user_stats_summary(guild.id, target.id, days, period_days=period_days)

        if stats["top_text"]:
            ch = guild.get_channel(stats["top_text"][0])
            top_text_name = ch.name if ch else f"channel-{stats['top_text'][0]}"
        else:
            top_text_name = "None yet"

        if stats["top_vc"]:
            c_key, c_name, is_temp, _ = stats["top_vc"]
            if is_temp or c_key == "temp_vc":
                top_vc_name = f"{target.display_name}'s VC"
            else:
                vc_obj = guild.get_channel(int(c_key)) if c_key.isdigit() else None
                top_vc_name = vc_obj.name if vc_obj else c_name
        else:
            top_vc_name = "None yet"

        avatar_bytes = await self._fetch_avatar(target)
        created_str = target.created_at.strftime("%b %d, %Y")
        joined_str = target.joined_at.strftime("%b %d, %Y") if target.joined_at else "Unknown"

        png = await asyncio.to_thread(
            render_stats_card,
            display_name=target.display_name,
            username=target.name,
            guild_name=guild.name,
            created_str=created_str,
            joined_str=joined_str,
            avatar_bytes=avatar_bytes,
            stats=stats,
            top_text_name=top_text_name,
            top_vc_name=top_vc_name,
        )
        return discord.File(io.BytesIO(png), filename="evermore_stats.png")

    @app_commands.command(name="stats", description="View a member's 30-day message & voice activity card.")
    @app_commands.describe(member="Member to view stats for (defaults to yourself)")
    @app_commands.guild_only()
    async def stats(self, interaction: discord.Interaction, member: discord.Member | None = None) -> None:
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return
        await interaction.response.defer()
        target = member or interaction.user
        file = await self._generate_stats_file(interaction.guild, target, period_days=30)
        view = StatsPeriodView(self, interaction.guild.id, target.id, active_days=30)
        await interaction.followup.send(file=file, view=view)

    @commands.command(name="stats", aliases=["stat", "mystats"])
    @commands.guild_only()
    async def prefix_stats(self, ctx: commands.Context, member: discord.Member | None = None) -> None:
        if not ctx.guild or not isinstance(ctx.author, discord.Member):
            return
        target = member or ctx.author
        async with ctx.typing():
            file = await self._generate_stats_file(ctx.guild, target, period_days=30)
        view = StatsPeriodView(self, ctx.guild.id, target.id, active_days=30)
        await ctx.reply(file=file, view=view, mention_author=False)

    async def _build_vc_lb_embed(self, guild: discord.Guild) -> discord.Embed:
        await self._flush_all_sessions(keep_active=True)
        rows = await get_voice_leaderboard(guild.id, _day_keys_30(), limit=15)
        if rows:
            medals = ["🥇", "🥈", "🥉"]
            desc = "\n".join(
                f"{medals[i] if i < 3 else f'`{i + 1}.`'}  <@{uid}> — **{_fmt_hours_clean(secs)}**"
                for i, (uid, secs) in enumerate(rows)
            )
        else:
            desc = "*No voice activity recorded yet.*"
        embed = make_embed(f"🔊  Voice Leaderboard (30d)  •  {guild.name}", desc, discord.Color.teal())
        if guild.icon:
            embed.set_thumbnail(url=guild.icon.url)
        return embed

    @app_commands.command(name="voice_leaderboard", description="View the top members by voice hours (last 30 days).")
    @app_commands.guild_only()
    async def voice_leaderboard(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            return
        await interaction.response.defer()
        await interaction.followup.send(embed=await self._build_vc_lb_embed(interaction.guild))

    @commands.command(name="voice_leaderboard", aliases=["vclb", "voicelb", "topvc"])
    @commands.guild_only()
    async def prefix_voice_leaderboard(self, ctx: commands.Context) -> None:
        if not ctx.guild:
            return
        await ctx.reply(embed=await self._build_vc_lb_embed(ctx.guild), mention_author=False)

    async def _fetch_guild_icon(self, guild: discord.Guild) -> bytes | None:
        if not guild.icon:
            return None
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=6)) as session:
                async with session.get(guild.icon.with_size(256).url) as resp:
                    if resp.status == 200:
                        return await resp.read()
        except Exception:
            pass
        return None

    async def _generate_server_stats_file(self, guild: discord.Guild) -> discord.File:
        await self._flush_all_sessions(keep_active=True)
        stats = await get_server_stats_summary(guild.id, _day_keys_30())
        if stats["top_text"]:
            ch = guild.get_channel(stats["top_text"][0])
            top_text_name = ch.name if ch else f"channel-{stats['top_text'][0]}"
        else:
            top_text_name = "None yet"

        if stats["top_vc"]:
            c_key, c_name, _ = stats["top_vc"]
            vc_obj = guild.get_channel(int(c_key)) if c_key.isdigit() else None
            top_vc_name = vc_obj.name if vc_obj else c_name
        else:
            top_vc_name = "None yet"

        icon_bytes = await self._fetch_guild_icon(guild)
        png = await asyncio.to_thread(
            render_server_stats_card,
            guild_name=guild.name,
            member_count=guild.member_count or len(guild.members),
            icon_bytes=icon_bytes,
            stats=stats,
            top_text_name=top_text_name,
            top_vc_name=top_vc_name,
        )
        return discord.File(io.BytesIO(png), filename="evermore_server_stats.png")

    @app_commands.command(name="serverstats", description="View the server's 30-day message & voice activity card.")
    @app_commands.guild_only()
    async def serverstats(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            return
        await interaction.response.defer()
        await interaction.followup.send(file=await self._generate_server_stats_file(interaction.guild))

    @commands.command(name="serverstats", aliases=["sstats"])
    @commands.guild_only()
    async def prefix_serverstats(self, ctx: commands.Context) -> None:
        if not ctx.guild:
            return
        async with ctx.typing():
            file = await self._generate_server_stats_file(ctx.guild)
        await ctx.reply(file=file, mention_author=False)

    async def _generate_stats_top_file(self, guild: discord.Guild) -> discord.File:
        await self._flush_all_sessions(keep_active=True)
        data = await get_stats_top(guild.id, _day_keys_30())

        def _uname(uid: int) -> str:
            m = guild.get_member(uid)
            return m.display_name if m else f"User {uid}"

        def _cname(cid: int) -> str:
            ch = guild.get_channel(cid)
            return f"#{ch.name}" if ch else f"#channel-{cid}"

        def _vname(c_key: str, fallback: str) -> str:
            vc = guild.get_channel(int(c_key)) if c_key.isdigit() else None
            return vc.name if vc else fallback

        msg_users = [(_uname(uid), f"{cnt:,}") for uid, cnt in data["top_msg_users"]]
        msg_channels = [(_cname(cid), f"{cnt:,}") for cid, cnt in data["top_msg_channels"]]
        vc_users = [(_uname(uid), _fmt_hours_clean(secs)) for uid, secs in data["top_vc_users"]]
        vc_channels = [(_vname(ck, cn), _fmt_hours_clean(secs)) for ck, cn, secs in data["top_vc_channels"]]

        icon_bytes = await self._fetch_guild_icon(guild)
        png = await asyncio.to_thread(
            render_stats_top_card,
            guild_name=guild.name,
            icon_bytes=icon_bytes,
            msg_users=msg_users,
            msg_channels=msg_channels,
            vc_users=vc_users,
            vc_channels=vc_channels,
        )
        return discord.File(io.BytesIO(png), filename="evermore_stats_top.png")

    @app_commands.command(name="statstop", description="View Top 3 members and channels for messages & voice (30d).")
    @app_commands.guild_only()
    async def statstop(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            return
        await interaction.response.defer()
        await interaction.followup.send(file=await self._generate_stats_top_file(interaction.guild))

    @commands.command(name="statstop", aliases=["topstats", "stats_top"])
    @commands.guild_only()
    async def prefix_statstop(self, ctx: commands.Context) -> None:
        if not ctx.guild:
            return
        async with ctx.typing():
            file = await self._generate_stats_top_file(ctx.guild)
        await ctx.reply(file=file, mention_author=False)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Stats(bot))
