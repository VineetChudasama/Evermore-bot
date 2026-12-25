"""Interactive 'Make it a Quote' image & GIF generator when replying to a message with 'quote'."""

import asyncio
from dataclasses import dataclass
import io
import math
import os
import random
import re
import textwrap
import discord
from discord import app_commands
from discord.ext import commands
from PIL import Image, ImageDraw, ImageEnhance, ImageFont, ImageOps
from utils.db import get_guild_settings

CANVAS_W = 1200
CANVAS_H = 630

FONT_PATHS = {
    "sans": {
        False: [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            r"C:\Windows\Fonts\segoeui.ttf",
            r"C:\Windows\Fonts\arial.ttf",
        ],
        True: [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            r"C:\Windows\Fonts\segoeuib.ttf",
            r"C:\Windows\Fonts\arialbd.ttf",
        ],
    },
    "serif": {
        False: [
            "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
            r"C:\Windows\Fonts\times.ttf",
        ],
        True: [
            "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",
            r"C:\Windows\Fonts\timesbd.ttf",
        ],
    },
    "mono": {
        False: [
            "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
            r"C:\Windows\Fonts\consola.ttf",
        ],
        True: [
            "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf",
            r"C:\Windows\Fonts\consolab.ttf",
        ],
    },
}

THEMES = {
    "snow": {
        "label": "Winter Snow",
        "bg": (6, 6, 9),
        "text": (245, 245, 248),
        "sub": (185, 185, 195),
        "particle": "snow",
    },
    "classic": {
        "label": "Classic Dark",
        "bg": (5, 5, 7),
        "text": (245, 245, 245),
        "sub": (175, 175, 185),
        "particle": "none",
    },
    "midnight": {
        "label": "Midnight Purple",
        "bg": (18, 13, 34),
        "text": (243, 240, 255),
        "sub": (175, 163, 214),
        "particle": "stars",
    },
    "crimson": {
        "label": "Crimson Velvet",
        "bg": (28, 9, 16),
        "text": (252, 240, 244),
        "sub": (212, 165, 178),
        "particle": "stars",
    },
    "light": {
        "label": "Light Paper",
        "bg": (244, 241, 234),
        "text": (24, 24, 28),
        "sub": (95, 95, 105),
        "particle": "none",
    },
}


def _load_font(family: str, bold: bool, size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = FONT_PATHS.get(family, FONT_PATHS["sans"]).get(bold, FONT_PATHS["sans"][False])
    for path in candidates:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def _clean_quote_text(message: discord.Message) -> str:
    text = message.clean_content or ""
    # Convert custom Discord emojis <:name:123> -> :name:
    text = re.sub(r"<a?:([a-zA-Z0-9_]+):\d+>", r":\1:", text).strip()
    if not text:
        if message.attachments:
            text = "[Attachment]"
        elif message.stickers:
            text = f"[{message.stickers[0].name}]"
        else:
            text = "..."
    return text[:400]


@dataclass
class QuoteState:
    text: str
    display_name: str
    username: str
    avatar_bytes: bytes
    author_id: int
    requester_id: int
    theme: str = "snow"
    font_family: str = "sans"
    bold: bool = False
    color_avatar: bool = False
    flip: bool = False
    brightness: int = 0  # 0=normal, 1=brighter, 2=dim
    as_gif: bool = False


def _draw_snowflake(draw: ImageDraw.ImageDraw, cx: float, cy: float, r: float, color: tuple[int, int, int, int]) -> None:
    """Draw a crisp 6-pointed snowflake."""
    for k in range(6):
        ang = math.radians(k * 60)
        x2 = cx + math.cos(ang) * r
        y2 = cy + math.sin(ang) * r
        w = max(1, int(r * 0.14))
        draw.line((cx, cy, x2, y2), fill=color, width=w)
        if r >= 8:
            bx = cx + math.cos(ang) * (r * 0.6)
            by = cy + math.sin(ang) * (r * 0.6)
            for side in (-35, 35):
                bang = ang + math.radians(side)
                draw.line((bx, by, bx + math.cos(bang) * (r * 0.32), by + math.sin(bang) * (r * 0.32)), fill=color, width=max(1, w - 1))


def _render_base_card(state: QuoteState, frame_offset: int = 0) -> Image.Image:
    """Render a 1200x630 Make-it-a-Quote card as an RGB PIL Image."""
    th = THEMES.get(state.theme, THEMES["snow"])
    bg_col = th["bg"]
    txt_col = th["text"]
    sub_col = th["sub"]

    canvas = Image.new("RGBA", (CANVAS_W, CANVAS_H), (*bg_col, 255))

    # Load and style avatar
    try:
        av = Image.open(io.BytesIO(state.avatar_bytes)).convert("RGB")
    except Exception:
        av = Image.new("RGB", (630, 630), (60, 60, 75))

    if not state.color_avatar:
        av = ImageOps.grayscale(av).convert("RGB")

    if state.brightness == 1:
        av = ImageEnhance.Brightness(av).enhance(1.28)
    elif state.brightness == 2:
        av = ImageEnhance.Brightness(av).enhance(0.75)

    av_w, av_h = 650, CANVAS_H
    av = ImageOps.fit(av, (av_w, av_h), method=Image.Resampling.LANCZOS)

    # Create smooth horizontal gradient mask fading into background
    mask = Image.new("L", (av_w, av_h), 0)
    mask_draw = ImageDraw.Draw(mask)
    for x in range(av_w):
        t = x / (av_w - 1)
        if state.flip:
            # Avatar on right -> fade on left edge (t from 0 -> 0.55)
            alpha = int(255 * min(1.0, max(0.0, (t - 0.12) / 0.58)))
        else:
            # Avatar on left -> fade on right edge (t from 0.30 -> 0.92)
            alpha = int(255 * min(1.0, max(0.0, (0.92 - t) / 0.62)))
        mask_draw.line([(x, 0), (x, av_h)], fill=alpha)

    av_rgba = av.convert("RGBA")
    av_rgba.putalpha(mask)
    paste_x = CANVAS_W - av_w if state.flip else 0
    canvas.alpha_composite(av_rgba, (paste_x, 0))

    # Particles (snowflakes or stars)
    particle_type = th["particle"]
    if particle_type != "none":
        overlay = Image.new("RGBA", (CANVAS_W, CANVAS_H), (0, 0, 0, 0))
        odraw = ImageDraw.Draw(overlay)
        rng = random.Random(42)
        p_color_base = (255, 255, 255) if state.theme != "light" else (120, 120, 140)
        if particle_type == "snow":
            # Corner large snowflake + scattered flakes
            corner_x = 120 if state.flip else CANVAS_W - 135
            _draw_snowflake(odraw, corner_x, 55 + (frame_offset * 4) % 30, 68, (*p_color_base, 215))
            for _ in range(38):
                px = rng.randint(40, CANVAS_W - 40)
                py = (rng.randint(0, CANVAS_H) + frame_offset * rng.randint(14, 28)) % CANVAS_H
                pr = rng.choice([4, 6, 8, 11, 15])
                pa = rng.randint(110, 225)
                _draw_snowflake(odraw, px, py, pr, (*p_color_base, pa))
        elif particle_type == "stars":
            star_col = (180, 155, 255) if state.theme == "midnight" else (255, 185, 205)
            for _ in range(42):
                px = rng.randint(30, CANVAS_W - 30)
                py = (rng.randint(0, CANVAS_H) + frame_offset * 6) % CANVAS_H
                pr = rng.choice([2, 3, 4])
                pa = rng.randint(100, 230)
                odraw.ellipse((px - pr, py - pr, px + pr, py + pr), fill=(*star_col, pa))
        canvas.alpha_composite(overlay)

    # Quote text area (right half if flip=False, left half if flip=True)
    draw = ImageDraw.Draw(canvas)
    area_left = 60 if state.flip else 520
    area_right = 680 if state.flip else CANVAS_W - 55
    area_w = area_right - area_left
    cx = (area_left + area_right) // 2

    # Auto-fit quote font size
    chosen_font = _load_font(state.font_family, state.bold, 44)
    wrapped_lines: list[str] = []
    for fsize in (48, 42, 36, 31, 27, 24):
        fnt = _load_font(state.font_family, state.bold, fsize)
        avg_char_w = max(10, fsize * 0.56)
        max_chars = max(14, int(area_w / avg_char_w))
        lines: list[str] = []
        for para in state.text.splitlines() or [state.text]:
            lines.extend(textwrap.wrap(para, width=max_chars) or [""])
        # Verify pixel width of each line
        too_wide = any(draw.textbbox((0, 0), ln, font=fnt)[2] > area_w for ln in lines)
        line_h = int(fsize * 1.32)
        if (not too_wide and len(lines) * line_h <= 340) or fsize == 24:
            chosen_font = fnt
            wrapped_lines = lines[:11]
            break

    line_h = int(getattr(chosen_font, "size", 32) * 1.32)
    quote_block_h = len(wrapped_lines) * line_h
    name_font = _load_font("serif" if state.font_family == "serif" else "sans", False, 26)
    user_font = _load_font("sans", False, 19)

    total_h = quote_block_h + 24 + 34 + 26
    y = max(45, (CANVAS_H - total_h) // 2 - 10)

    for ln in wrapped_lines:
        bbox = draw.textbbox((0, 0), ln, font=chosen_font)
        lw = bbox[2] - bbox[0]
        draw.text((cx - lw // 2, y), ln, font=chosen_font, fill=txt_col)
        y += line_h

    y += 18
    by_line = f"- {state.display_name}"
    nb = draw.textbbox((0, 0), by_line, font=name_font)
    draw.text((cx - (nb[2] - nb[0]) // 2, y), by_line, font=name_font, fill=txt_col)
    y += 34

    handle_line = f"@{state.username}"
    hb = draw.textbbox((0, 0), handle_line, font=user_font)
    draw.text((cx - (hb[2] - hb[0]) // 2, y), handle_line, font=user_font, fill=sub_col)

    # Subtle bottom-right watermark
    wm_font = _load_font("sans", False, 17)
    wm = "Evermore"
    wb = draw.textbbox((0, 0), wm, font=wm_font)
    draw.text((CANVAS_W - (wb[2] - wb[0]) - 22, CANVAS_H - 34), wm, font=wm_font, fill=sub_col)

    return canvas.convert("RGB")


def _render_quote_bytes(state: QuoteState) -> tuple[bytes, str]:
    """Render PNG or animated GIF bytes + filename."""
    if not state.as_gif:
        img = _render_base_card(state, frame_offset=0)
        buf = io.BytesIO()
        img.save(buf, format="PNG", optimize=True)
        return buf.getvalue(), "quote.png"

    frames = [_render_base_card(state, frame_offset=i) for i in range(14)]
    buf = io.BytesIO()
    frames[0].save(
        buf,
        format="GIF",
        save_all=True,
        append_images=frames[1:],
        duration=110,
        loop=0,
        optimize=True,
    )
    return buf.getvalue(), "quote.gif"


class QuoteView(discord.ui.View):
    """Interactive Make-it-a-Quote controls matching the reference layout."""

    def __init__(self, state: QuoteState) -> None:
        super().__init__(timeout=600)
        self.state = state

    async def _rerender(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        img_bytes, filename = await asyncio.to_thread(_render_quote_bytes, self.state)
        file = discord.File(io.BytesIO(img_bytes), filename=filename)
        await interaction.edit_original_response(attachments=[file], view=self)

    @discord.ui.button(emoji="🔆", style=discord.ButtonStyle.secondary, row=0)
    async def btn_brightness(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        self.state.brightness = (self.state.brightness + 1) % 3
        await self._rerender(interaction)

    @discord.ui.button(emoji="🎨", style=discord.ButtonStyle.secondary, row=0)
    async def btn_color(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        self.state.color_avatar = not self.state.color_avatar
        await self._rerender(interaction)

    @discord.ui.button(emoji="🔁", style=discord.ButtonStyle.secondary, row=0)
    async def btn_flip(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        self.state.flip = not self.state.flip
        await self._rerender(interaction)

    @discord.ui.button(label="B", style=discord.ButtonStyle.secondary, row=0)
    async def btn_bold(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        self.state.bold = not self.state.bold
        button.style = discord.ButtonStyle.primary if self.state.bold else discord.ButtonStyle.secondary
        await self._rerender(interaction)

    @discord.ui.select(
        placeholder="Font",
        options=[
            discord.SelectOption(label="Modern Sans", value="sans", description="Clean modern sans-serif"),
            discord.SelectOption(label="Classic Serif", value="serif", description="Editorial serif typography"),
            discord.SelectOption(label="Typewriter Mono", value="mono", description="Monospace quote look"),
        ],
        row=1,
    )
    async def sel_font(self, interaction: discord.Interaction, select: discord.ui.Select) -> None:
        self.state.font_family = select.values[0]
        await self._rerender(interaction)

    @discord.ui.select(
        placeholder="Theme",
        options=[
            discord.SelectOption(label="Winter Snow", value="snow", description="Classic dark with snowflakes"),
            discord.SelectOption(label="Classic Dark", value="classic", description="Pure minimal black fade"),
            discord.SelectOption(label="Midnight Purple", value="midnight", description="Deep indigo with stars"),
            discord.SelectOption(label="Crimson Velvet", value="crimson", description="Dark wine red with stars"),
            discord.SelectOption(label="Light Paper", value="light", description="Warm light mode quote card"),
        ],
        row=2,
    )
    async def sel_theme(self, interaction: discord.Interaction, select: discord.ui.Select) -> None:
        self.state.theme = select.values[0]
        await self._rerender(interaction)

    @discord.ui.button(emoji="🗑️", label="Remove my Quote", style=discord.ButtonStyle.danger, row=3)
    async def btn_remove(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        is_allowed = interaction.user.id in (self.state.requester_id, self.state.author_id)
        if not is_allowed and isinstance(interaction.user, discord.Member):
            is_allowed = interaction.user.guild_permissions.manage_messages
        if not is_allowed:
            await interaction.response.send_message("Only the quote creator or quoted author can remove this.", ephemeral=True)
            return
        try:
            await interaction.message.delete()  # type: ignore[union-attr]
        except discord.HTTPException:
            await interaction.response.send_message("Could not delete this quote.", ephemeral=True)

    @discord.ui.button(emoji="🎞️", label="to GIF", style=discord.ButtonStyle.secondary, row=3)
    async def btn_gif(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        self.state.as_gif = not self.state.as_gif
        button.label = "to PNG" if self.state.as_gif else "to GIF"
        button.style = discord.ButtonStyle.primary if self.state.as_gif else discord.ButtonStyle.secondary
        await self._rerender(interaction)


class Quote(commands.Cog):
    """Reply to any message with 'quote' to generate an interactive quote card."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self.ctx_menu = app_commands.ContextMenu(name="Make it a Quote", callback=self.context_quote)
        self.bot.tree.add_command(self.ctx_menu)

    async def cog_unload(self) -> None:
        self.bot.tree.remove_command(self.ctx_menu.name, type=self.ctx_menu.type)

    async def _create_quote_state(self, target: discord.Message, requester_id: int) -> QuoteState:
        avatar_bytes = await target.author.display_avatar.with_size(512).read()
        return QuoteState(
            text=_clean_quote_text(target),
            display_name=target.author.display_name,
            username=target.author.name,
            avatar_bytes=avatar_bytes,
            author_id=target.author.id,
            requester_id=requester_id,
        )

    async def context_quote(self, interaction: discord.Interaction, message: discord.Message) -> None:
        await interaction.response.defer()
        state = await self._create_quote_state(message, interaction.user.id)
        img_bytes, filename = await asyncio.to_thread(_render_quote_bytes, state)
        await interaction.followup.send(file=discord.File(io.BytesIO(img_bytes), filename=filename), view=QuoteView(state))

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or not message.guild or not message.reference:
            return
        content = message.content.strip()
        if self.bot.user:
            content = content.replace(f"<@{self.bot.user.id}>", "").replace(f"<@!{self.bot.user.id}>", "").strip()
        settings = await get_guild_settings(message.guild.id)
        prefix = settings.get("command_prefix") or "!"
        lower = content.lower()
        if lower not in ("quote", f"{prefix.lower()}quote", ".quote", "!quote", "/quote"):
            return

        target = message.reference.resolved
        if not isinstance(target, discord.Message):
            if message.reference.message_id:
                try:
                    target = await message.channel.fetch_message(message.reference.message_id)
                except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                    return
            else:
                return

        async with message.channel.typing():
            state = await self._create_quote_state(target, message.author.id)
            img_bytes, filename = await asyncio.to_thread(_render_quote_bytes, state)
            try:
                await message.reply(
                    file=discord.File(io.BytesIO(img_bytes), filename=filename),
                    view=QuoteView(state),
                    mention_author=False,
                )
            except discord.HTTPException:
                pass


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Quote(bot))
