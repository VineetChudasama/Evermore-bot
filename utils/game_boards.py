"""Pillow-based board image renderers for Tic-Tac-Toe, Connect Four, Wordle, and Checkers."""

import io
import discord
from PIL import Image, ImageDraw, ImageFont


def _get_font(size: int) -> ImageFont.ImageFont | ImageFont.FreeTypeFont:
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def render_ttt_board(
    board: list[str | None],
    win_line: tuple[int, int, int] | None = None,
) -> discord.File:
    """Render a 3x3 Tic-Tac-Toe board as a PNG discord.File."""
    size = 360
    cell = size // 3
    img = Image.new("RGBA", (size, size), (30, 33, 40, 255))
    draw = ImageDraw.Draw(img)

    win_set = set(win_line) if win_line else set()
    for idx in range(9):
        r, c = divmod(idx, 3)
        x0, y0 = c * cell + 6, r * cell + 6
        x1, y1 = (c + 1) * cell - 6, (r + 1) * cell - 6
        fill = (40, 92, 62, 255) if idx in win_set else (43, 48, 59, 255)
        draw.rounded_rectangle([x0, y0, x1, y1], radius=14, fill=fill)

        mark = board[idx]
        pad = 28
        if mark == "❌":
            draw.line([x0 + pad, y0 + pad, x1 - pad, y1 - pad], fill=(255, 92, 92, 255), width=12)
            draw.line([x1 - pad, y0 + pad, x0 + pad, y1 - pad], fill=(255, 92, 92, 255), width=12)
        elif mark == "⭕":
            draw.ellipse([x0 + pad, y0 + pad, x1 - pad, y1 - pad], outline=(78, 168, 255, 255), width=12)

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return discord.File(buf, filename="ttt.png")


def render_c4_board(
    grid: list[list[str]],
    win_cells: set[tuple[int, int]] | None = None,
) -> discord.File:
    """Render a 7x6 Connect Four board as a PNG discord.File."""
    rows, cols = len(grid), len(grid[0])
    cell = 56
    pad = 14
    w = cols * cell + pad * 2
    h = rows * cell + pad * 2

    img = Image.new("RGBA", (w, h), (24, 26, 32, 255))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle([4, 4, w - 4, h - 4], radius=18, fill=(33, 86, 176, 255))

    win_cells = win_cells or set()
    for r in range(rows):
        for c in range(cols):
            cx = pad + c * cell + cell // 2
            cy = pad + r * cell + cell // 2
            rad = 21
            val = grid[r][c]
            if val == "🔴":
                fill = (245, 75, 75, 255)
            elif val == "🟡":
                fill = (255, 212, 59, 255)
            else:
                fill = (24, 26, 32, 255)

            if (r, c) in win_cells:
                draw.ellipse([cx - rad - 4, cy - rad - 4, cx + rad + 4, cy + rad + 4], fill=(46, 204, 113, 255))
            draw.ellipse([cx - rad, cy - rad, cx + rad, cy + rad], fill=fill)

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return discord.File(buf, filename="c4.png")


def render_wordle_board(guesses: list[tuple[str, list[str]]]) -> discord.File:
    """Render a 6x5 Wordle board. Each guess is (word, ['g'|'y'|'b', ...])."""
    rows, cols = 6, 5
    tile, gap, pad = 56, 8, 18
    w = cols * tile + (cols - 1) * gap + pad * 2
    h = rows * tile + (rows - 1) * gap + pad * 2

    img = Image.new("RGBA", (w, h), (22, 24, 30, 255))
    draw = ImageDraw.Draw(img)
    font = _get_font(28)

    colors = {
        "g": (83, 141, 78, 255),
        "y": (181, 159, 59, 255),
        "b": (58, 58, 60, 255),
    }

    for r in range(rows):
        word, states = guesses[r] if r < len(guesses) else ("", [])
        for c in range(cols):
            x0 = pad + c * (tile + gap)
            y0 = pad + r * (tile + gap)
            x1, y1 = x0 + tile, y0 + tile

            if r < len(guesses):
                fill = colors[states[c]]
                draw.rounded_rectangle([x0, y0, x1, y1], radius=8, fill=fill)
                ch = word[c].upper()
                draw.text((x0 + tile // 2, y0 + tile // 2), ch, fill=(255, 255, 255, 255), font=font, anchor="mm")
            else:
                draw.rounded_rectangle([x0, y0, x1, y1], radius=8, fill=(32, 35, 42, 255), outline=(65, 70, 82, 255), width=2)

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return discord.File(buf, filename="wordle.png")


def render_checkers_board(board: list[list[str | None]]) -> discord.File:
    """Render an 8x8 Checkers board with A-H / 1-8 coordinates. Pieces: 'r','R','w','W'."""
    cell = 50
    margin = 24
    size = cell * 8 + margin * 2

    img = Image.new("RGBA", (size, size), (24, 26, 32, 255))
    draw = ImageDraw.Draw(img)
    font = _get_font(14)
    king_font = _get_font(18)

    for c in range(8):
        label = chr(ord("A") + c)
        cx = margin + c * cell + cell // 2
        draw.text((cx, margin // 2), label, fill=(180, 188, 200, 255), font=font, anchor="mm")
        draw.text((cx, size - margin // 2), label, fill=(180, 188, 200, 255), font=font, anchor="mm")
    for r in range(8):
        label = str(8 - r)
        cy = margin + r * cell + cell // 2
        draw.text((margin // 2, cy), label, fill=(180, 188, 200, 255), font=font, anchor="mm")
        draw.text((size - margin // 2, cy), label, fill=(180, 188, 200, 255), font=font, anchor="mm")

    for r in range(8):
        for c in range(8):
            x0 = margin + c * cell
            y0 = margin + r * cell
            is_dark = (r + c) % 2 == 1
            sq_color = (56, 65, 82, 255) if is_dark else (216, 222, 233, 255)
            draw.rectangle([x0, y0, x0 + cell, y0 + cell], fill=sq_color)

            piece = board[r][c]
            if not piece:
                continue
            cx, cy = x0 + cell // 2, y0 + cell // 2
            rad = 18
            if piece.lower() == "r":
                fill, outline = (225, 65, 65, 255), (150, 30, 30, 255)
            else:
                fill, outline = (240, 244, 248, 255), (140, 150, 165, 255)

            draw.ellipse([cx - rad, cy - rad, cx + rad, cy + rad], fill=fill, outline=outline, width=3)
            if piece.isupper():
                draw.text((cx, cy), "★", fill=(255, 212, 59, 255), font=king_font, anchor="mm")

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return discord.File(buf, filename="checkers.png")


def _circle_avatar(raw_bytes: bytes, size: int = 128) -> Image.Image:
    av = Image.open(io.BytesIO(raw_bytes)).convert("RGBA").resize((size, size))
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).ellipse([0, 0, size, size], fill=255)
    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    out.paste(av, (0, 0), mask)
    return out


def render_ship_card(avatar1_bytes: bytes, avatar2_bytes: bytes, pct: int) -> discord.File:
    """Render a compatibility card with two circular avatars and a percentage bar."""
    w, h = 520, 220
    img = Image.new("RGBA", (w, h), (24, 26, 34, 255))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle([8, 8, w - 8, h - 8], radius=18, fill=(33, 36, 46, 255), outline=(70, 75, 92, 255), width=2)

    av1 = _circle_avatar(avatar1_bytes, 112)
    av2 = _circle_avatar(avatar2_bytes, 112)
    img.paste(av1, (36, 30), av1)
    img.paste(av2, (w - 36 - 112, 30), av2)

    # Center heart + percentage
    heart_color = (235, 77, 115, 255) if pct >= 50 else (160, 110, 140, 255)
    cx, cy = w // 2, 76
    draw.ellipse([cx - 26, cy - 18, cx, cy + 8], fill=heart_color)
    draw.ellipse([cx, cy - 18, cx + 26, cy + 8], fill=heart_color)
    draw.polygon([(cx - 25, cy), (cx + 25, cy), (cx, cy + 30)], fill=heart_color)
    draw.text((cx, cy + 44), f"{pct}%", fill=(255, 255, 255, 255), font=_get_font(22), anchor="mm")

    # Progress bar at bottom
    bar_x0, bar_y0, bar_x1, bar_y1 = 44, 166, w - 44, 188
    draw.rounded_rectangle([bar_x0, bar_y0, bar_x1, bar_y1], radius=10, fill=(48, 52, 66, 255))
    fill_w = max(16, int((bar_x1 - bar_x0) * (pct / 100))) if pct > 0 else 0
    if fill_w:
        bar_color = (46, 204, 113, 255) if pct >= 75 else (235, 77, 115, 255) if pct >= 40 else (231, 76, 60, 255)
        draw.rounded_rectangle([bar_x0, bar_y0, bar_x0 + fill_w, bar_y1], radius=10, fill=bar_color)

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return discord.File(buf, filename="ship.png")


def _draw_suit(draw: ImageDraw.ImageDraw, suit: str, cx: int, cy: int, color: tuple[int, int, int, int]) -> None:
    if suit == "H":
        draw.ellipse([cx - 10, cy - 8, cx, cy + 2], fill=color)
        draw.ellipse([cx, cy - 8, cx + 10, cy + 2], fill=color)
        draw.polygon([(cx - 10, cy - 1), (cx + 10, cy - 1), (cx, cy + 12)], fill=color)
    elif suit == "D":
        draw.polygon([(cx, cy - 12), (cx + 10, cy), (cx, cy + 12), (cx - 10, cy)], fill=color)
    elif suit == "S":
        draw.polygon([(cx, cy - 12), (cx + 10, cy + 2), (cx - 10, cy + 2)], fill=color)
        draw.ellipse([cx - 10, cy - 2, cx, cy + 7], fill=color)
        draw.ellipse([cx, cy - 2, cx + 10, cy + 7], fill=color)
        draw.polygon([(cx - 3, cy + 4), (cx + 3, cy + 4), (cx + 5, cy + 12), (cx - 5, cy + 12)], fill=color)
    else:  # "C"
        draw.ellipse([cx - 6, cy - 11, cx + 6, cy + 1], fill=color)
        draw.ellipse([cx - 11, cy - 3, cx, cy + 7], fill=color)
        draw.ellipse([cx, cy - 3, cx + 11, cy + 7], fill=color)
        draw.polygon([(cx - 3, cy + 3), (cx + 3, cy + 3), (cx + 5, cy + 12), (cx - 5, cy + 12)], fill=color)


def _draw_card(draw: ImageDraw.ImageDraw, x: int, y: int, card: tuple[str, str] | None) -> None:
    cw, ch = 66, 96
    if card is None:
        draw.rounded_rectangle([x, y, x + cw, y + ch], radius=8, fill=(52, 73, 128, 255), outline=(220, 226, 240, 255), width=2)
        draw.rounded_rectangle([x + 6, y + 6, x + cw - 6, y + ch - 6], radius=5, outline=(120, 150, 210, 255), width=2)
        return

    rank, suit = card
    color = (210, 45, 55, 255) if suit in ("H", "D") else (30, 34, 42, 255)
    draw.rounded_rectangle([x, y, x + cw, y + ch], radius=8, fill=(248, 250, 252, 255), outline=(180, 188, 200, 255), width=2)
    draw.text((x + 10, y + 12), rank, fill=color, font=_get_font(18), anchor="mm")
    _draw_suit(draw, suit, x + cw // 2, y + ch // 2 + 4, color)


def render_blackjack_table(
    player_hand: list[tuple[str, str]],
    dealer_hand: list[tuple[str, str]],
    hide_dealer: bool = True,
) -> discord.File:
    """Render a Blackjack table PNG showing dealer and player cards."""
    max_cards = max(len(player_hand), len(dealer_hand), 2)
    w = max(360, 40 + max_cards * 76)
    h = 280
    img = Image.new("RGBA", (w, h), (22, 72, 46, 255))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle([8, 8, w - 8, h - 8], radius=16, fill=(26, 92, 58, 255), outline=(160, 130, 70, 255), width=3)

    label_font = _get_font(15)
    draw.text((24, 22), "DEALER", fill=(220, 235, 225, 255), font=label_font, anchor="lm")
    for i, c in enumerate(dealer_hand):
        shown = None if (hide_dealer and i == 1) else c
        _draw_card(draw, 24 + i * 74, 36, shown)

    draw.text((24, 154), "YOU", fill=(220, 235, 225, 255), font=label_font, anchor="lm")
    for i, c in enumerate(player_hand):
        _draw_card(draw, 24 + i * 74, 168, c)

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return discord.File(buf, filename="blackjack.png")


def render_multiplayer_blackjack_table(
    player_entries: list[tuple[str, list[tuple[str, str]]]],
    dealer_hand: list[tuple[str, str]],
    hide_dealer: bool = True,
    active_idx: int | None = None,
) -> discord.File:
    """Render a multiplayer Blackjack table PNG for up to 4 players."""
    max_cards = max([len(dealer_hand)] + [len(h) for _, h in player_entries] + [2])
    w = max(400, 48 + max_cards * 74)
    row_h = 128
    h = 148 + len(player_entries) * row_h
    img = Image.new("RGBA", (w, h), (22, 72, 46, 255))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle([8, 8, w - 8, h - 8], radius=16, fill=(26, 92, 58, 255), outline=(160, 130, 70, 255), width=3)

    label_font = _get_font(15)
    draw.text((24, 24), "DEALER (EVERMORE)", fill=(220, 235, 225, 255), font=label_font, anchor="lm")
    for i, c in enumerate(dealer_hand):
        shown = None if (hide_dealer and i == 1) else c
        _draw_card(draw, 24 + i * 72, 38, shown)

    for idx, (name, hand) in enumerate(player_entries):
        y_top = 148 + idx * row_h
        is_active = active_idx == idx
        color = (255, 212, 59, 255) if is_active else (220, 235, 225, 255)
        prefix = "▶ " if is_active else ""
        draw.text((24, y_top + 10), f"{prefix}{name[:20].upper()}", fill=color, font=label_font, anchor="lm")
        for i, c in enumerate(hand):
            _draw_card(draw, 24 + i * 72, y_top + 24, c)

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return discord.File(buf, filename="blackjack.png")
