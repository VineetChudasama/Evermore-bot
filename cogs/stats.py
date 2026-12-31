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

BG_COLOR = (13, 11, 24)
CARD_BG = (23, 20, 40)
CARD_INNER = (31, 27, 54)
BORDER_COL = (48, 42, 82)
TEXT_PRIMARY = (245, 243, 255)
TEXT_MUTED = (166, 158, 200)
ACCENT_VIOLET = (145, 70, 255)
ACCENT_TEAL = (45, 212, 191)
ACCENT_AMBER = (245, 158, 11)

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


def _load_font(bold: bool, size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path in FONT_CANDIDATES[bold]:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def _day_keys_30(now_dt: datetime | None = None) -> list[str]:
    now = now_dt or datetime.now(timezone.utc)
    base = now.date()
    return [(base - timedelta(days=offset)).isoformat() for offset in range(29, -1, -1)]


def _fmt_hours(seconds: float) -> str:
    hrs = seconds / 3600.0
    if hrs <= 0:
        return "0 hrs"
    if hrs < 0.1:
        mins = max(1, int(round(seconds / 60.0)))
        return f"{mins} mins"
    if hrs >= 100:
        return f"{hrs:,.0f} hrs"
    return f"{hrs:.2f} hrs".rstrip("0").rstrip(".") + (" hrs" if "." not in f"{hrs:.2f}".rstrip("0").rstrip(".") else "")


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
    if draw.textlength(text, font=font) <= max_w:
        return text
    out = text
    while len(out) > 1 and draw.textlength(out + "…", font=font) > max_w:
        out = out[:-1]
    return out + "…"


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
    """Render a distinct Evermore midnight-purple analytics PNG card."""
    img = Image.new("RGBA", (CANVAS_W, CANVAS_H), BG_COLOR + (255,))
    draw = ImageDraw.Draw(img, "RGBA")

    # Subtle ambient purple glow at top-left & teal glow at bottom-right
    glow = Image.new("RGBA", (CANVAS_W, CANVAS_H), (0, 0, 0, 0))
    gdraw = ImageDraw.Draw(glow, "RGBA")
    gdraw.ellipse((-120, -140, 420, 340), fill=(145, 70, 255, 34))
    gdraw.ellipse((660, 380, 1140, 760), fill=(45, 212, 191, 24))
    img = Image.alpha_composite(img, glow)
    draw = ImageDraw.Draw(img, "RGBA")

    # Outer border
    draw.rounded_rectangle((8, 8, CANVAS_W - 8, CANVAS_H - 8), radius=22, outline=BORDER_COL + (255,), width=2)

    f_title = _load_font(True, 28)
    f_sub = _load_font(False, 16)
    f_card_h = _load_font(True, 17)
    f_big = _load_font(True, 26)
    f_med = _load_font(True, 18)
    f_sm = _load_font(False, 14)
    f_xs = _load_font(False, 12)

    # ── Header Band ───────────────────────────────────────────────────────
    av_size = 76
    av_x, av_y = 30, 26
    draw.ellipse((av_x - 3, av_y - 3, av_x + av_size + 3, av_y + av_size + 3), fill=ACCENT_VIOLET + (255,))
    if avatar_bytes:
        try:
            av_im = Image.open(io.BytesIO(avatar_bytes)).convert("RGBA").resize((av_size, av_size), Image.Resampling.LANCZOS)
            mask = Image.new("L", (av_size, av_size), 0)
            ImageDraw.Draw(mask).ellipse((0, 0, av_size, av_size), fill=255)
            img.paste(av_im, (av_x, av_y), mask)
        except Exception:
            draw.ellipse((av_x, av_y, av_x + av_size, av_y + av_size), fill=CARD_INNER + (255,))
    else:
        draw.ellipse((av_x, av_y, av_x + av_size, av_y + av_size), fill=CARD_INNER + (255,))

    name_x = av_x + av_size + 20
    clean_name = _truncate_text(draw, display_name, f_title, 390)
    draw.text((name_x, 30), clean_name, font=f_title, fill=TEXT_PRIMARY)
    sub_line = _truncate_text(draw, f"@{username}  •  {guild_name}", f_sub, 390)
    draw.text((name_x, 68), sub_line, font=f_sub, fill=TEXT_MUTED)

    # Created / Joined Pills on top-right
    for idx, (lbl, val, accent) in enumerate((("CREATED ON", created_str, ACCENT_VIOLET), ("JOINED SERVER", joined_str, ACCENT_TEAL))):
        px = 580 + idx * 198
        py, pw, ph = 28, 188, 68
        draw.rounded_rectangle((px, py, px + pw, py + ph), radius=14, fill=CARD_BG + (255,), outline=BORDER_COL + (255,), width=1)
        draw.rounded_rectangle((px + 14, py, px + pw - 14, py + 4), radius=2, fill=accent + (255,))
        draw.text((px + 14, py + 12), lbl, font=f_xs, fill=TEXT_MUTED)
        draw.text((px + 14, py + 33), _truncate_text(draw, val, f_med, pw - 24), font=f_med, fill=TEXT_PRIMARY)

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
        kx = 30 + i * 318
        ky, kw, kh = 122, 304, 78
        draw.rounded_rectangle((kx, ky, kx + kw, ky + kh), radius=16, fill=CARD_BG + (255,), outline=BORDER_COL + (255,), width=1)
        draw.rounded_rectangle((kx, ky + 16, kx + 5, ky + kh - 16), radius=3, fill=accent + (255,))
        draw.text((kx + 18, ky + 13), k_lbl, font=f_xs, fill=TEXT_MUTED)
        draw.text((kx + 18, ky + 34), k_val, font=f_big, fill=TEXT_PRIMARY)

    # ── Middle Row: Messages | Voice Activity | Top Channels ──────────────
    row_y, row_h = 216, 174
    col_w = 304

    # Card 1: Messages (1d, 7d, 30d)
    x1 = 30
    draw.rounded_rectangle((x1, row_y, x1 + col_w, row_y + row_h), radius=16, fill=CARD_BG + (255,), outline=BORDER_COL + (255,), width=1)
    draw.text((x1 + 18, row_y + 14), "Messages", font=f_card_h, fill=TEXT_PRIMARY)
    draw.ellipse((x1 + col_w - 28, row_y + 18, x1 + col_w - 18, row_y + 28), fill=ACCENT_VIOLET + (255,))
    m30 = max(1, stats["msg_30d"])
    for idx, (tag, val) in enumerate((("1d", stats["msg_1d"]), ("7d", stats["msg_7d"]), ("30d", stats["msg_30d"]))):
        by = row_y + 50 + idx * 38
        draw.rounded_rectangle((x1 + 16, by, x1 + col_w - 16, by + 30), radius=8, fill=CARD_INNER + (255,))
        frac = min(1.0, val / m30) if val > 0 else 0.0
        if frac > 0:
            bar_w = max(8, int((col_w - 32) * frac))
            draw.rounded_rectangle((x1 + 16, by + 26, x1 + 16 + bar_w, by + 30), radius=2, fill=ACCENT_VIOLET + (200,))
        draw.text((x1 + 26, by + 6), tag, font=f_sm, fill=TEXT_MUTED)
        val_txt = f"{val:,} msgs"
        vw = draw.textlength(val_txt, font=f_sm)
        draw.text((x1 + col_w - 26 - vw, by + 6), val_txt, font=f_sm, fill=TEXT_PRIMARY)

    # Card 2: Voice Activity (1d, 7d, 30d)
    x2 = 30 + 318
    draw.rounded_rectangle((x2, row_y, x2 + col_w, row_y + row_h), radius=16, fill=CARD_BG + (255,), outline=BORDER_COL + (255,), width=1)
    draw.text((x2 + 18, row_y + 14), "Voice Activity", font=f_card_h, fill=TEXT_PRIMARY)
    draw.ellipse((x2 + col_w - 28, row_y + 18, x2 + col_w - 18, row_y + 28), fill=ACCENT_TEAL + (255,))
    v30 = max(1.0, stats["vc_30d_sec"])
    for idx, (tag, sec_val) in enumerate((("1d", stats["vc_1d_sec"]), ("7d", stats["vc_7d_sec"]), ("30d", stats["vc_30d_sec"]))):
        by = row_y + 50 + idx * 38
        draw.rounded_rectangle((x2 + 16, by, x2 + col_w - 16, by + 30), radius=8, fill=CARD_INNER + (255,))
        frac = min(1.0, sec_val / v30) if sec_val > 0 else 0.0
        if frac > 0:
            bar_w = max(8, int((col_w - 32) * frac))
            draw.rounded_rectangle((x2 + 16, by + 26, x2 + 16 + bar_w, by + 30), radius=2, fill=ACCENT_TEAL + (200,))
        draw.text((x2 + 26, by + 6), tag, font=f_sm, fill=TEXT_MUTED)
        val_txt = _fmt_hours_clean(sec_val)
        vw = draw.textlength(val_txt, font=f_sm)
        draw.text((x2 + col_w - 26 - vw, by + 6), val_txt, font=f_sm, fill=TEXT_PRIMARY)

    # Card 3: Top Channels (Text + Voice, where Temp VC is unified as User's VC)
    x3 = 30 + 318 * 2
    draw.rounded_rectangle((x3, row_y, x3 + col_w, row_y + row_h), radius=16, fill=CARD_BG + (255,), outline=BORDER_COL + (255,), width=1)
    draw.text((x3 + 18, row_y + 14), "Top Channels", font=f_card_h, fill=TEXT_PRIMARY)

    # Top Text row
    ty1 = row_y + 52
    draw.rounded_rectangle((x3 + 16, ty1, x3 + col_w - 16, ty1 + 48), radius=10, fill=CARD_INNER + (255,))
    draw.text((x3 + 26, ty1 + 6), "TEXT", font=f_xs, fill=ACCENT_VIOLET)
    t_cnt = f"{stats['top_text'][1]:,} msgs" if stats["top_text"] else "0 msgs"
    draw.text((x3 + col_w - 26 - draw.textlength(t_cnt, font=f_xs), ty1 + 6), t_cnt, font=f_xs, fill=TEXT_MUTED)
    draw.text((x3 + 26, ty1 + 24), _truncate_text(draw, f"# {top_text_name}", f_sm, col_w - 52), font=f_sm, fill=TEXT_PRIMARY)

    # Top Voice row
    ty2 = row_y + 110
    draw.rounded_rectangle((x3 + 16, ty2, x3 + col_w - 16, ty2 + 48), radius=10, fill=CARD_INNER + (255,))
    draw.text((x3 + 26, ty2 + 6), "VOICE", font=f_xs, fill=ACCENT_TEAL)
    v_hrs = _fmt_hours_clean(stats["top_vc"][3]) if stats["top_vc"] else "0 hrs"
    draw.text((x3 + col_w - 26 - draw.textlength(v_hrs, font=f_xs), ty2 + 6), v_hrs, font=f_xs, fill=TEXT_MUTED)
    draw.ellipse((x3 + 26, ty2 + 28, x3 + 34, ty2 + 36), fill=ACCENT_TEAL + (255,))
    draw.text((x3 + 42, ty2 + 24), _truncate_text(draw, top_vc_name, f_sm, col_w - 68), font=f_sm, fill=TEXT_PRIMARY)

    # ── Bottom Row: Activity Line Graph ───────────────────────────────────
    gx, gy, gw, gh = 30, 406, CANVAS_W - 60, 174
    draw.rounded_rectangle((gx, gy, gx + gw, gy + gh), radius=16, fill=CARD_BG + (255,), outline=BORDER_COL + (255,), width=1)
    trend_title = "Today's Activity (24h)" if period_days == 1 else f"{period_days}-Day Activity Trend"
    draw.text((gx + 18, gy + 12), trend_title, font=f_card_h, fill=TEXT_PRIMARY)

    # Legend
    draw.ellipse((gx + gw - 190, gy + 17, gx + gw - 180, gy + 27), fill=ACCENT_VIOLET + (255,))
    draw.text((gx + gw - 174, gy + 14), "Messages", font=f_xs, fill=TEXT_MUTED)
    draw.ellipse((gx + gw - 92, gy + 17, gx + gw - 82, gy + 27), fill=ACCENT_TEAL + (255,))
    draw.text((gx + gw - 76, gy + 14), "Voice", font=f_xs, fill=TEXT_MUTED)

    plot_x0, plot_y0 = gx + 24, gy + 44
    plot_w, plot_h = gw - 48, gh - 72
    for frac in (0.0, 0.5, 1.0):
        ly = int(plot_y0 + plot_h * (1.0 - frac))
        draw.line((plot_x0, ly, plot_x0 + plot_w, ly), fill=(44, 39, 72, 255), width=1)

    msg_series: list[int] = stats["msg_series"]
    vc_series: list[float] = stats["vc_series"]
    max_m = max(1, max(msg_series))
    max_v = max(0.1, max(vc_series))
    n_pts = len(msg_series)

    def _pts(series: list[float] | list[int], max_val: float) -> list[tuple[int, int]]:
        out = []
        for i, v in enumerate(series):
            px = int(plot_x0 + (i / max(1, n_pts - 1)) * plot_w)
            py = int(plot_y0 + plot_h - (min(1.0, float(v) / max_val) * (plot_h - 6)))
            out.append((px, py))
        return out

    m_pts = _pts(msg_series, float(max_m))
    v_pts = _pts(vc_series, max_v)

    base_y = plot_y0 + plot_h
    if n_pts == 1:
        # 1d view: draw horizontal baseline + centered markers for today's counts
        m_y = m_pts[0][1]
        v_y = v_pts[0][1]
        draw.line((plot_x0, m_y, plot_x0 + plot_w, m_y), fill=ACCENT_VIOLET + (255,), width=3)
        draw.line((plot_x0, v_y, plot_x0 + plot_w, v_y), fill=ACCENT_TEAL + (255,), width=3)
        draw.ellipse((plot_x0 + plot_w // 2 - 5, m_y - 5, plot_x0 + plot_w // 2 + 5, m_y + 5), fill=ACCENT_VIOLET + (255,))
        draw.ellipse((plot_x0 + plot_w // 2 - 5, v_y - 5, plot_x0 + plot_w // 2 + 5, v_y + 5), fill=ACCENT_TEAL + (255,))
        draw.text((plot_x0, base_y + 6), "00:00 UTC", font=f_xs, fill=TEXT_MUTED)
        today_lbl = "Today"
        draw.text((plot_x0 + plot_w - int(draw.textlength(today_lbl, font=f_xs)), base_y + 6), today_lbl, font=f_xs, fill=TEXT_MUTED)
    else:
        if len(m_pts) >= 2:
            draw.line(m_pts, fill=ACCENT_VIOLET + (255,), width=3)
            for (px, py), val in zip(m_pts, msg_series):
                if val > 0:
                    draw.ellipse((px - 3, py - 3, px + 3, py + 3), fill=ACCENT_VIOLET + (255,))
        if len(v_pts) >= 2:
            draw.line(v_pts, fill=ACCENT_TEAL + (255,), width=3)
            for (px, py), val in zip(v_pts, vc_series):
                if val > 0:
                    draw.ellipse((px - 3, py - 3, px + 3, py + 3), fill=ACCENT_TEAL + (255,))

        draw.text((plot_x0, base_y + 6), f"{period_days}d ago", font=f_xs, fill=TEXT_MUTED)
        mid_lbl = f"{period_days // 2}d ago"
        draw.text((plot_x0 + plot_w // 2 - int(draw.textlength(mid_lbl, font=f_xs) // 2), base_y + 6), mid_lbl, font=f_xs, fill=TEXT_MUTED)
        today_lbl = "Today"
        draw.text((plot_x0 + plot_w - int(draw.textlength(today_lbl, font=f_xs)), base_y + 6), today_lbl, font=f_xs, fill=TEXT_MUTED)

    # Footer
    period_foot = "Today (UTC)" if period_days == 1 else f"Last {period_days} Days (UTC)"
    draw.text((30, CANVAS_H - 30), f"Evermore Analytics  •  {period_foot}", font=f_xs, fill=TEXT_MUTED)
    r_foot = "Temp VCs grouped per member"
    draw.text((CANVAS_W - 30 - int(draw.textlength(r_foot, font=f_xs)), CANVAS_H - 30), r_foot, font=f_xs, fill=TEXT_MUTED)

    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="PNG", optimize=True)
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
    """Render an Evermore Server Overview 30-day PNG card with a dual line graph."""
    img = Image.new("RGBA", (CANVAS_W, CANVAS_H), BG_COLOR + (255,))
    glow = Image.new("RGBA", (CANVAS_W, CANVAS_H), (0, 0, 0, 0))
    gdraw = ImageDraw.Draw(glow, "RGBA")
    gdraw.ellipse((-120, -140, 420, 340), fill=(145, 70, 255, 34))
    gdraw.ellipse((660, 380, 1140, 760), fill=(45, 212, 191, 24))
    img = Image.alpha_composite(img, glow)
    draw = ImageDraw.Draw(img, "RGBA")

    draw.rounded_rectangle((8, 8, CANVAS_W - 8, CANVAS_H - 8), radius=22, outline=BORDER_COL + (255,), width=2)

    f_title = _load_font(True, 28)
    f_sub = _load_font(False, 16)
    f_card_h = _load_font(True, 17)
    f_big = _load_font(True, 26)
    f_med = _load_font(True, 18)
    f_sm = _load_font(False, 14)
    f_xs = _load_font(False, 12)

    # Header
    av_size = 76
    av_x, av_y = 30, 26
    draw.ellipse((av_x - 3, av_y - 3, av_x + av_size + 3, av_y + av_size + 3), fill=ACCENT_VIOLET + (255,))
    if icon_bytes:
        try:
            av_im = Image.open(io.BytesIO(icon_bytes)).convert("RGBA").resize((av_size, av_size), Image.Resampling.LANCZOS)
            mask = Image.new("L", (av_size, av_size), 0)
            ImageDraw.Draw(mask).ellipse((0, 0, av_size, av_size), fill=255)
            img.paste(av_im, (av_x, av_y), mask)
        except Exception:
            draw.ellipse((av_x, av_y, av_x + av_size, av_y + av_size), fill=CARD_INNER + (255,))
    else:
        draw.ellipse((av_x, av_y, av_x + av_size, av_y + av_size), fill=CARD_INNER + (255,))

    name_x = av_x + av_size + 20
    draw.text((name_x, 30), _truncate_text(draw, guild_name, f_title, 420), font=f_title, fill=TEXT_PRIMARY)
    draw.text((name_x, 68), "Server Overview  •  30-Day Analytics", font=f_sub, fill=TEXT_MUTED)

    for idx, (lbl, val, accent) in enumerate((("TOTAL MEMBERS", f"{member_count:,}", ACCENT_VIOLET), ("ACTIVE (30D)", f"{stats['active_members']:,}", ACCENT_TEAL))):
        px = 580 + idx * 198
        py, pw, ph = 28, 188, 68
        draw.rounded_rectangle((px, py, px + pw, py + ph), radius=14, fill=CARD_BG + (255,), outline=BORDER_COL + (255,), width=1)
        draw.rounded_rectangle((px + 14, py, px + pw - 14, py + 4), radius=2, fill=accent + (255,))
        draw.text((px + 14, py + 12), lbl, font=f_xs, fill=TEXT_MUTED)
        draw.text((px + 14, py + 33), val, font=f_med, fill=TEXT_PRIMARY)

    # KPI Strip
    kpis = [
        ("TOTAL MESSAGES (30D)", f"{stats['msg_30d']:,}", ACCENT_VIOLET),
        ("TOTAL VOICE (30D)", _fmt_hours_clean(stats["vc_30d_sec"]), ACCENT_TEAL),
        ("ACTIVE MEMBERS (30D)", f"{stats['active_members']:,}", ACCENT_AMBER),
    ]
    for i, (k_lbl, k_val, accent) in enumerate(kpis):
        kx = 30 + i * 318
        ky, kw, kh = 122, 304, 78
        draw.rounded_rectangle((kx, ky, kx + kw, ky + kh), radius=16, fill=CARD_BG + (255,), outline=BORDER_COL + (255,), width=1)
        draw.rounded_rectangle((kx, ky + 16, kx + 5, ky + kh - 16), radius=3, fill=accent + (255,))
        draw.text((kx + 18, ky + 13), k_lbl, font=f_xs, fill=TEXT_MUTED)
        draw.text((kx + 18, ky + 34), k_val, font=f_big, fill=TEXT_PRIMARY)

    # Middle Row
    row_y, row_h, col_w = 216, 174, 304
    x1 = 30
    draw.rounded_rectangle((x1, row_y, x1 + col_w, row_y + row_h), radius=16, fill=CARD_BG + (255,), outline=BORDER_COL + (255,), width=1)
    draw.text((x1 + 18, row_y + 14), "Server Messages", font=f_card_h, fill=TEXT_PRIMARY)
    m30 = max(1, stats["msg_30d"])
    for idx, (tag, val) in enumerate((("1d", stats["msg_1d"]), ("7d", stats["msg_7d"]), ("30d", stats["msg_30d"]))):
        by = row_y + 50 + idx * 38
        draw.rounded_rectangle((x1 + 16, by, x1 + col_w - 16, by + 30), radius=8, fill=CARD_INNER + (255,))
        if val > 0:
            draw.rounded_rectangle((x1 + 16, by + 26, x1 + 16 + max(8, int((col_w - 32) * min(1.0, val / m30))), by + 30), radius=2, fill=ACCENT_VIOLET + (200,))
        draw.text((x1 + 26, by + 6), tag, font=f_sm, fill=TEXT_MUTED)
        vt = f"{val:,} msgs"
        draw.text((x1 + col_w - 26 - draw.textlength(vt, font=f_sm), by + 6), vt, font=f_sm, fill=TEXT_PRIMARY)

    x2 = 30 + 318
    draw.rounded_rectangle((x2, row_y, x2 + col_w, row_y + row_h), radius=16, fill=CARD_BG + (255,), outline=BORDER_COL + (255,), width=1)
    draw.text((x2 + 18, row_y + 14), "Server Voice", font=f_card_h, fill=TEXT_PRIMARY)
    v30 = max(1.0, stats["vc_30d_sec"])
    for idx, (tag, sec_val) in enumerate((("1d", stats["vc_1d_sec"]), ("7d", stats["vc_7d_sec"]), ("30d", stats["vc_30d_sec"]))):
        by = row_y + 50 + idx * 38
        draw.rounded_rectangle((x2 + 16, by, x2 + col_w - 16, by + 30), radius=8, fill=CARD_INNER + (255,))
        if sec_val > 0:
            draw.rounded_rectangle((x2 + 16, by + 26, x2 + 16 + max(8, int((col_w - 32) * min(1.0, sec_val / v30))), by + 30), radius=2, fill=ACCENT_TEAL + (200,))
        draw.text((x2 + 26, by + 6), tag, font=f_sm, fill=TEXT_MUTED)
        vt = _fmt_hours_clean(sec_val)
        draw.text((x2 + col_w - 26 - draw.textlength(vt, font=f_sm), by + 6), vt, font=f_sm, fill=TEXT_PRIMARY)

    x3 = 30 + 318 * 2
    draw.rounded_rectangle((x3, row_y, x3 + col_w, row_y + row_h), radius=16, fill=CARD_BG + (255,), outline=BORDER_COL + (255,), width=1)
    draw.text((x3 + 18, row_y + 14), "Top Channels", font=f_card_h, fill=TEXT_PRIMARY)

    ty1 = row_y + 52
    draw.rounded_rectangle((x3 + 16, ty1, x3 + col_w - 16, ty1 + 48), radius=10, fill=CARD_INNER + (255,))
    draw.text((x3 + 26, ty1 + 6), "TEXT", font=f_xs, fill=ACCENT_VIOLET)
    t_cnt = f"{stats['top_text'][1]:,} msgs" if stats["top_text"] else "0 msgs"
    draw.text((x3 + col_w - 26 - draw.textlength(t_cnt, font=f_xs), ty1 + 6), t_cnt, font=f_xs, fill=TEXT_MUTED)
    draw.text((x3 + 26, ty1 + 24), _truncate_text(draw, f"# {top_text_name}", f_sm, col_w - 52), font=f_sm, fill=TEXT_PRIMARY)

    ty2 = row_y + 110
    draw.rounded_rectangle((x3 + 16, ty2, x3 + col_w - 16, ty2 + 48), radius=10, fill=CARD_INNER + (255,))
    draw.text((x3 + 26, ty2 + 6), "VOICE (PERMANENT)", font=f_xs, fill=ACCENT_TEAL)
    v_hrs = _fmt_hours_clean(stats["top_vc"][2]) if stats["top_vc"] else "0 hrs"
    draw.text((x3 + col_w - 26 - draw.textlength(v_hrs, font=f_xs), ty2 + 6), v_hrs, font=f_xs, fill=TEXT_MUTED)
    draw.ellipse((x3 + 26, ty2 + 28, x3 + 34, ty2 + 36), fill=ACCENT_TEAL + (255,))
    draw.text((x3 + 42, ty2 + 24), _truncate_text(draw, top_vc_name, f_sm, col_w - 68), font=f_sm, fill=TEXT_PRIMARY)

    # Line Graph
    gx, gy, gw, gh = 30, 406, CANVAS_W - 60, 174
    draw.rounded_rectangle((gx, gy, gx + gw, gy + gh), radius=16, fill=CARD_BG + (255,), outline=BORDER_COL + (255,), width=1)
    draw.text((gx + 18, gy + 12), "Server 30-Day Activity Trend", font=f_card_h, fill=TEXT_PRIMARY)
    draw.ellipse((gx + gw - 190, gy + 17, gx + gw - 180, gy + 27), fill=ACCENT_VIOLET + (255,))
    draw.text((gx + gw - 174, gy + 14), "Messages", font=f_xs, fill=TEXT_MUTED)
    draw.ellipse((gx + gw - 92, gy + 17, gx + gw - 82, gy + 27), fill=ACCENT_TEAL + (255,))
    draw.text((gx + gw - 76, gy + 14), "Voice", font=f_xs, fill=TEXT_MUTED)

    plot_x0, plot_y0 = gx + 24, gy + 44
    plot_w, plot_h = gw - 48, gh - 72
    for frac in (0.0, 0.5, 1.0):
        ly = int(plot_y0 + plot_h * (1.0 - frac))
        draw.line((plot_x0, ly, plot_x0 + plot_w, ly), fill=(44, 39, 72, 255), width=1)

    msg_series = stats["msg_series"]
    vc_series = stats["vc_series"]
    max_m = max(1, max(msg_series))
    max_v = max(0.1, max(vc_series))
    n_pts = len(msg_series)

    m_pts = [(int(plot_x0 + (i / max(1, n_pts - 1)) * plot_w), int(plot_y0 + plot_h - (min(1.0, float(v) / max_m) * (plot_h - 6)))) for i, v in enumerate(msg_series)]
    v_pts = [(int(plot_x0 + (i / max(1, n_pts - 1)) * plot_w), int(plot_y0 + plot_h - (min(1.0, float(v) / max_v) * (plot_h - 6)))) for i, v in enumerate(vc_series)]

    base_y = plot_y0 + plot_h
    if len(m_pts) >= 2:
        draw.line(m_pts, fill=ACCENT_VIOLET + (255,), width=3)
        for (px, py), val in zip(m_pts, msg_series):
            if val > 0:
                draw.ellipse((px - 3, py - 3, px + 3, py + 3), fill=ACCENT_VIOLET + (255,))
    if len(v_pts) >= 2:
        draw.line(v_pts, fill=ACCENT_TEAL + (255,), width=3)
        for (px, py), val in zip(v_pts, vc_series):
            if val > 0:
                draw.ellipse((px - 3, py - 3, px + 3, py + 3), fill=ACCENT_TEAL + (255,))

    draw.text((plot_x0, base_y + 6), "30d ago", font=f_xs, fill=TEXT_MUTED)
    mid_lbl = "15d ago"
    draw.text((plot_x0 + plot_w // 2 - int(draw.textlength(mid_lbl, font=f_xs) // 2), base_y + 6), mid_lbl, font=f_xs, fill=TEXT_MUTED)
    today_lbl = "Today"
    draw.text((plot_x0 + plot_w - int(draw.textlength(today_lbl, font=f_xs)), base_y + 6), today_lbl, font=f_xs, fill=TEXT_MUTED)

    draw.text((30, CANVAS_H - 30), "Evermore Analytics  •  Last 30 Days (UTC)", font=f_xs, fill=TEXT_MUTED)
    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="PNG", optimize=True)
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
    """Render a distinct Evermore Top Statistics (Top 3 Members & Channels) PNG card."""
    W, H = 980, 600
    img = Image.new("RGBA", (W, H), BG_COLOR + (255,))
    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gdraw = ImageDraw.Draw(glow, "RGBA")
    gdraw.ellipse((-100, -100, 380, 320), fill=(145, 70, 255, 32))
    gdraw.ellipse((620, 340, 1080, 680), fill=(45, 212, 191, 24))
    img = Image.alpha_composite(img, glow)
    draw = ImageDraw.Draw(img, "RGBA")

    draw.rounded_rectangle((8, 8, W - 8, H - 8), radius=22, outline=BORDER_COL + (255,), width=2)

    f_title = _load_font(True, 26)
    f_sub = _load_font(False, 15)
    f_sec = _load_font(True, 18)
    f_row = _load_font(False, 16)
    f_val = _load_font(True, 15)
    f_xs = _load_font(False, 12)

    # Header
    av_size = 64
    av_x, av_y = 30, 24
    draw.ellipse((av_x - 3, av_y - 3, av_x + av_size + 3, av_y + av_size + 3), fill=ACCENT_VIOLET + (255,))
    if icon_bytes:
        try:
            av_im = Image.open(io.BytesIO(icon_bytes)).convert("RGBA").resize((av_size, av_size), Image.Resampling.LANCZOS)
            mask = Image.new("L", (av_size, av_size), 0)
            ImageDraw.Draw(mask).ellipse((0, 0, av_size, av_size), fill=255)
            img.paste(av_im, (av_x, av_y), mask)
        except Exception:
            draw.ellipse((av_x, av_y, av_x + av_size, av_y + av_size), fill=CARD_INNER + (255,))
    else:
        draw.ellipse((av_x, av_y, av_x + av_size, av_y + av_size), fill=CARD_INNER + (255,))

    draw.text((112, 26), _truncate_text(draw, guild_name, f_title, 540), font=f_title, fill=TEXT_PRIMARY)
    draw.text((112, 60), "Top Statistics  •  Last 30 Days", font=f_sub, fill=TEXT_MUTED)

    def _draw_top_panel(x: int, y: int, w: int, h: int, title: str, accent: tuple[int, int, int], items: list[tuple[str, str]]) -> None:
        draw.rounded_rectangle((x, y, x + w, y + h), radius=16, fill=CARD_BG + (255,), outline=BORDER_COL + (255,), width=1)
        draw.rounded_rectangle((x + 16, y, x + w - 16, y + 4), radius=2, fill=accent + (255,))
        draw.text((x + 18, y + 14), title, font=f_sec, fill=TEXT_PRIMARY)
        rank_colors = [(250, 204, 21), (203, 213, 225), (217, 119, 6)]
        for i in range(3):
            ry = y + 52 + i * 50
            draw.rounded_rectangle((x + 16, ry, x + w - 16, ry + 42), radius=10, fill=CARD_INNER + (255,))
            # Sleek dark rank pill with metallic border & crisp #1/#2/#3 text
            r_col = rank_colors[i]
            draw.rounded_rectangle((x + 24, ry + 8, x + 58, ry + 34), radius=8, fill=(20, 17, 36, 255), outline=r_col + (255,), width=2)
            r_txt = f"#{i + 1}"
            rw = draw.textlength(r_txt, font=f_val)
            draw.text((x + 41 - rw / 2, ry + 11), r_txt, font=f_val, fill=r_col)

            if i < len(items):
                name_str, val_str = items[i]
            else:
                name_str, val_str = "No data yet", "-"
            vw = draw.textlength(val_str, font=f_val)
            pill_w = max(56, int(vw + 20))
            draw.rounded_rectangle((x + w - 24 - pill_w, ry + 7, x + w - 24, ry + 35), radius=8, fill=(20, 17, 36, 255))
            draw.text((x + w - 24 - pill_w + (pill_w - vw) / 2, ry + 11), val_str, font=f_val, fill=accent)
            draw.text((x + 68, ry + 11), _truncate_text(draw, name_str, f_row, w - pill_w - 104), font=f_row, fill=TEXT_PRIMARY)

    col_w, pan_h = 450, 212
    _draw_top_panel(30, 112, col_w, pan_h, "Top Members  •  Messages", ACCENT_VIOLET, msg_users)
    _draw_top_panel(500, 112, col_w, pan_h, "Top Channels  •  Messages", ACCENT_VIOLET, msg_channels)
    _draw_top_panel(30, 344, col_w, pan_h, "Top Members  •  Voice (incl. Temp VC)", ACCENT_TEAL, vc_users)
    _draw_top_panel(500, 344, col_w, pan_h, "Top Voice Channels", ACCENT_TEAL, vc_channels)

    draw.text((30, H - 30), "Evermore Analytics  •  Last 30 Days (UTC)", font=f_xs, fill=TEXT_MUTED)
    r_foot = "Member Voice includes Temp VCs"
    draw.text((W - 30 - int(draw.textlength(r_foot, font=f_xs)), H - 30), r_foot, font=f_xs, fill=TEXT_MUTED)

    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="PNG", optimize=True)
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

        # Split cleanly across UTC day boundaries if a session spans midnight
        cur_ts = start_ts
        while cur_ts < end_ts:
            cur_dt = datetime.fromtimestamp(cur_ts, tz=timezone.utc)
            next_mid = (cur_dt + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
            chunk_end = min(end_ts, next_mid)
            secs = chunk_end - cur_ts
            if secs >= 1.0:
                await record_daily_voice(guild_id, user_id, c_key, c_name, is_temp, cur_dt.date().isoformat(), secs)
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
        day_str = datetime.now(timezone.utc).date().isoformat()
        await record_daily_message(message.guild.id, message.author.id, message.channel.id, day_str)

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
