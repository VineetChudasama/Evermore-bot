"""Interactive and competitive multiplayer games with visual boards and turn timers."""

import asyncio
from datetime import timedelta
import random
import time
import aiohttp
import discord
from discord import app_commands
from discord.ext import commands
from cogs.chat import generate_custom_ai
from utils.game_boards import render_c4_board, render_ship_card, render_ttt_board
from utils.helpers import make_embed

RPS_CHOICES = {"rock": "🪨", "paper": "📄", "scissors": "✂️"}
RPS_WINS = {("rock", "scissors"), ("paper", "rock"), ("scissors", "paper")}

RPS_TIMEOUT = 25
TTT_TIMEOUT = 30
C4_TIMEOUT = 60
DUEL_ACCEPT_TIMEOUT = 20

# (otakugifs_endpoint, emoji, target_templates, solo_templates)
ACTION_META: dict[str, tuple[str, str, tuple[str, ...], tuple[str, ...]]] = {
    "hug": (
        "hug",
        "🫂",
        (
            "{author} wrapped {target} in a certified 5-star bear hug!",
            "{author} squeezed {target} like a stress ball!",
            "{author} ambushed {target} with a warm hug — no escape!",
            "Free serotonin delivery! {author} hugged {target}!",
        ),
        (
            "{author} is accepting hug applications — apply below!",
            "{author} hugged themselves because self-love is undefeated.",
            "Somebody get {author} a blanket and a hug ASAP!",
        ),
    ),
    "slap": (
        "slap",
        "👋",
        (
            "{author} slapped {target} straight into next week!",
            "{author} delivered a crisp, high-definition slap to {target}!",
            "Emotional damage? No, {author} just slapped {target}!",
            "{author} hit {target} with the legendary slap of reality!",
        ),
        (
            "{author} slapped the air — invisible opps didn't stand a chance!",
            "{author} is swinging at ghosts right now...",
            "{author} slapped themselves to make sure they're awake!",
        ),
    ),
    "pat": (
        "pat",
        "🤍",
        (
            "{author} gave {target} the gentlest headpat in the server!",
            "Good vibes only — {author} patted {target}!",
            "{author} headpatted {target}! Peak wholesomeness achieved.",
        ),
        (
            "{author} patted themselves on the back. Deserved!",
            "{author} is waiting patiently for headpats...",
        ),
    ),
    "kiss": (
        "kiss",
        "💋",
        (
            "{author} just kissed {target}! Chat, are we witnessing something?!",
            "Smooth move! {author} planted a kiss on {target}!",
            "{author} kissed {target} — somebody queue the romantic soundtrack!",
        ),
        (
            "{author} blew a kiss to the whole chat!",
            "{author} is sending main-character energy kisses!",
        ),
    ),
    "cuddle": (
        "cuddle",
        "🥰",
        (
            "{author} claimed {target} as their official cuddle buddy!",
            "{author} snuggled right up to {target} — maximum cozy!",
            "Zero personal space left: {author} cuddled {target}!",
        ),
        (
            "{author} is curled up like a burrito waiting for cuddles!",
            "{author} needs emergency cuddles right now!",
        ),
    ),
    "poke": (
        "poke",
        "👉",
        (
            "{author} poked {target}! Hey, wake up!",
            "*boop!* {author} poked {target} just to annoy them!",
            "{author} is relentlessly poking {target}!",
        ),
        (
            "{author} poked the void... the void poked back.",
            "{author} is bored and poking everything in sight!",
        ),
    ),
    "bonk": (
        "smack",
        "🔨",
        (
            "BONK! {author} sent {target} straight to timeout!",
            "{author} bonked {target} with the anti-nonsense hammer!",
            "{author} delivered a tactical bonk to {target}!",
        ),
        (
            "{author} bonked themselves. Braincell rebooting...",
            "{author} is walking around with a bonk hammer — watch out!",
        ),
    ),
    "bite": (
        "bite",
        "😬",
        (
            "CHOMP! {author} bit {target} — someone get a bandage!",
            "{author} decided {target} looked like a snack and bit them!",
            "Feral mode activated: {author} bit {target}!",
        ),
        (
            "{author} is feeling feral and ready to bite!",
            "{author} bit their own tongue... ouch.",
        ),
    ),
    "highfive": (
        "cheers",
        "🙌",
        (
            "CLEAN! {author} and {target} just hit an iconic high-five!",
            "{author} high-fived {target} — pure synergy!",
            "Boom! {author} & {target} locked in a legendary high-five!",
        ),
        (
            "{author} left their hand hanging... somebody high-five them!",
            "{author} high-fived themselves. Still counts!",
        ),
    ),
    "wave": (
        "wave",
        "👋",
        (
            "{author} waved enthusiastically at {target}!",
            "Hey bestie! {author} is waving at {target}!",
            "{author} spotted {target} and waved like a golden retriever!",
        ),
        (
            "{author} waved hello to everyone in the chat!",
            "{author} is waving dramatically at nobody in particular!",
        ),
    ),
    "wink": (
        "wink",
        "😉",
        (
            "{author} threw a dangerously smooth wink at {target}!",
            "Wink check! {author} just winked at {target}!",
            "{author} winked at {target} — rizz level: questionable.",
        ),
        (
            "{author} winked at the camera like they're in a sitcom!",
            "{author} tried to wink and accidentally blinked both eyes.",
        ),
    ),
    "dance": (
        "dance",
        "💃",
        (
            "{author} dragged {target} onto the dance floor — no excuses!",
            "{author} and {target} are hitting absolute emotes right now!",
            "Vibe check passed! {author} is dancing with {target}!",
        ),
        (
            "{author} busted out their cleanest moves!",
            "Nobody asked, yet {author} is vibing and dancing anyway!",
        ),
    ),
    "cry": (
        "cry",
        "😢",
        (
            "{author} is crying rivers because of {target} — apologize right now!",
            "Look what you did, {target}! {author} is in tears!",
            "{author} is sobbing dramatically at {target}!",
        ),
        (
            "{author} is crying in the club right now...",
            "Tissue check! {author} is shedding real tears!",
        ),
    ),
    "laugh": (
        "laugh",
        "😂",
        (
            "{author} is losing it laughing at {target}!",
            "{author} couldn't hold it together and laughed at {target}!",
            "RIP {target}, {author} is laughing way too hard!",
        ),
        (
            "{author} is laughing like they just heard the funniest joke alive!",
            "{author} is giggling at their own thoughts again!",
        ),
    ),
    "blush": (
        "blush",
        "😳",
        (
            "Ayo?! {author} is blushing hard because of {target}!",
            "{target} said ONE thing and {author} turned into a tomato!",
            "{author} is trying to hide their blush from {target}!",
        ),
        (
            "{author} is blushing like an anime protagonist!",
            "{author} suddenly turned bright red — what happened?!",
        ),
    ),
    "smile": (
        "smile",
        "😊",
        (
            "{author} hit {target} with a genuine, wholesome smile!",
            "{author} smiled at {target} — instant mood booster!",
        ),
        (
            "{author} is beaming with pure good vibes!",
            "{author} smiled for no reason at all!",
        ),
    ),
    "smug": (
        "smug",
        "😏",
        (
            "{author} hit {target} with the most insufferably smug look!",
            "\"Told you so\" — {author} looking smugly at {target}!",
        ),
        (
            "{author} knows something we don't... look at that smug face!",
            "{author} is radiating 100% pure smug energy!",
        ),
    ),
    "tickle": (
        "tickle",
        "🤭",
        (
            "Mercy! {author} launched a full tickle attack on {target}!",
            "{author} is tickling {target} until they tap out!",
        ),
        (
            "{author} is looking for their next tickle victim!",
            "{author} is feeling extra mischievous today!",
        ),
    ),
    "punch": (
        "punch",
        "👊",
        (
            "K.O.! {author} just clocked {target} with a haymaker!",
            "{author} sent {target} flying with a solid punch!",
            "One-Punch energy! {author} punched {target}!",
        ),
        (
            "{author} is shadowboxing in the middle of chat!",
            "{author} punched the air — someone calm them down!",
        ),
    ),
    "lick": (
        "lick",
        "😛",
        (
            "Excuse me?! {author} just licked {target}!",
            "{author} claimed {target} by licking them... bold strategy!",
        ),
        (
            "{author} is acting suspiciously weird right now...",
            "{author} licked the air for reasons unknown.",
        ),
    ),
    "facepalm": (
        "facepalm",
        "🤦",
        (
            "{author} facepalmed so hard at {target} it echoed!",
            "Congratulations {target}, you broke {author}'s last braincell!",
        ),
        (
            "{author} has lost all faith in humanity.",
            "{author} just witnessed peak stupidity and facepalmed.",
        ),
    ),
    "shrug": (
        "shrug",
        "🤷",
        (
            "{author} hit {target} with the \"not my problem\" shrug!",
            "{author} shrugged at {target} — zero accountability!",
        ),
        (
            "\"It is what it is\" — {author} right now.",
            "{author} has no clue and honestly doesn't care!",
        ),
    ),
    "sleep": (
        "sleep",
        "😴",
        (
            "{author} used {target} as a human pillow and passed out!",
            "{author} fell asleep mid-conversation with {target}!",
        ),
        (
            "Battery at 1%: {author} is officially clocking out!",
            "{author} is snoozing — do not disturb!",
        ),
    ),
    "angry": (
        "mad",
        "😡",
        (
            "Run, {target}! {author} is steaming mad at you!",
            "{author} is ready to throw hands with {target}!",
        ),
        (
            "Steam is literally coming out of {author}'s ears!",
            "{author} woke up and chose rage today!",
        ),
    ),
    "happy": (
        "happy",
        "🥳",
        (
            "{author} is celebrating big time with {target}!",
            "Pure joy! {author} is hyped with {target}!",
        ),
        (
            "{author} is bouncing off the walls with happiness!",
            "Immaculate vibes — {author} is thriving!",
        ),
    ),
    "stare": (
        "stare",
        "👀",
        (
            "{author} is staring at {target} without blinking...",
            "{author} is silently judging {target} right now...",
        ),
        (
            "{author} is staring into your soul...",
            "{author} saw something crazy and can't look away...",
        ),
    ),
    "thumbsup": (
        "thumbsup",
        "👍",
        (
            "{author} gave {target} the official seal of approval!",
            "\"Nice one, {target}!\" — {author} approves!",
        ),
        (
            "{author} says: 10/10, no notes!",
            "{author} gave a crisp thumbs up to the chat!",
        ),
    ),
    "handhold": (
        "handhold",
        "🤝",
        (
            "Uncensored handholding?! {author} just held {target}'s hand!",
            "{author} grabbed {target}'s hand — wholesome levels off the chart!",
        ),
        (
            "{author} is looking for someone to hold hands with!",
            "{author} held their own hand. Stay strong!",
        ),
    ),
    "pinch": (
        "pinch",
        "🤏",
        (
            "{author} pinched {target}'s cheeks like a proud grandma!",
            "Ow! {author} gave {target} a sneaky pinch!",
        ),
        (
            "{author} pinched themselves — nope, not dreaming!",
            "{author} is pinching the air!",
        ),
    ),
    "nuzzle": (
        "nuzzle",
        "💞",
        (
            "{author} nuzzled right up to {target} — adorable!",
            "Soft hours open: {author} nuzzled {target}!",
        ),
        (
            "{author} is in full cozy nuzzle mode!",
            "{author} wants nuzzles ASAP!",
        ),
    ),
}
NEKOS_LIFE_ENDPOINTS = {"hug", "slap", "pat", "kiss", "cuddle", "poke", "tickle"}


async def _fetch_action_gif(endpoint: str) -> tuple[str | None, str | None]:
    """Fetch a random GIF URL from otakugifs.xyz with nekos.life and nekos.best fallbacks."""
    headers = {"User-Agent": "EvermoreBot/1.0"}
    timeout = aiohttp.ClientTimeout(total=8)
    async with aiohttp.ClientSession(headers=headers, timeout=timeout) as session:
        try:
            async with session.get(f"https://api.otakugifs.xyz/gif?reaction={endpoint}") as resp:
                if resp.status == 200:
                    data = await resp.json()
                    if data.get("url"):
                        return str(data["url"]), None
        except Exception:
            pass
        if endpoint in NEKOS_LIFE_ENDPOINTS:
            try:
                async with session.get(f"https://nekos.life/api/v2/img/{endpoint}") as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        if data.get("url"):
                            return str(data["url"]), None
            except Exception:
                pass
        try:
            async with session.get(f"https://nekos.best/api/v2/{endpoint}") as resp:
                if resp.status == 200:
                    data = await resp.json()
                    results = data.get("results") or []
                    if results and results[0].get("url"):
                        return str(results[0]["url"]), results[0].get("anime_name")
        except Exception:
            pass
    return None, None


def _deadline_tag(seconds: int) -> str:
    return discord.utils.format_dt(discord.utils.utcnow() + timedelta(seconds=seconds), style="R")


# ---------------------------------------------------------------------------
# Rock-Paper-Scissors
# ---------------------------------------------------------------------------

async def _generate_action_caption(
    action: str,
    author_mention: str,
    target_mention: str | None,
) -> str | None:
    """Generate a fresh, funny one-line Discord action caption via AI (with fast timeout)."""
    sys_prompt = (
        "You write ONE short, funny, witty, catchy one-line Discord action caption (max 18 words). "
        "Keep it playful and SFW. You MUST include the exact mention token(s) provided (e.g. <@123>). "
        "Output ONLY the single sentence — no quotes, no markdown headings, no hashtags."
    )
    if target_mention:
        usr_prompt = (
            f"Action: {action}. Actor: {author_mention}. Target: {target_mention}. "
            f"Write a brand-new funny one-liner for {author_mention} doing '{action}' to {target_mention}."
        )
    else:
        usr_prompt = (
            f"Action: {action}. Actor: {author_mention}. "
            f"Write a brand-new funny solo one-liner for {author_mention} doing '{action}'."
        )
    try:
        raw = await asyncio.wait_for(generate_custom_ai(sys_prompt, usr_prompt), timeout=4.0)
    except Exception:
        return None
    if not raw:
        return None
    text = " ".join(raw.strip().strip('"').strip("'").splitlines()).strip()
    if not text or len(text) > 220:
        return None
    if author_mention not in text:
        return None
    if target_mention and target_mention not in text:
        return None
    return text


class RPSGameView(discord.ui.View):
    """Competitive Rock-Paper-Scissors (PvP with secret picks, or vs Evermore)."""

    def __init__(self, challenger: discord.Member, opponent: discord.Member | None) -> None:
        super().__init__(timeout=None)
        self.challenger = challenger
        self.opponent = opponent
        self.picks: dict[int, str] = {}
        self.finished = False
        self.message: discord.Message | None = None
        self._timer_task: asyncio.Task | None = None
        self._lock = asyncio.Lock()

    def start_timer(self) -> None:
        if self._timer_task and not self._timer_task.done():
            self._timer_task.cancel()
        self._timer_task = asyncio.create_task(self._timeout_loop())

    async def _timeout_loop(self) -> None:
        await asyncio.sleep(RPS_TIMEOUT)
        async with self._lock:
            if self.finished or not self.message:
                return
            self.finished = True
            self._disable_all()

            if self.opponent and len(self.picks) == 1:
                winner_id = next(iter(self.picks))
                winner = self.challenger if winner_id == self.challenger.id else self.opponent
                loser = self.opponent if winner.id == self.challenger.id else self.challenger
                embed = make_embed(
                    "⚔️ Rock Paper Scissors — Time's Up!",
                    f"⏱️ {loser.mention} didn't pick within **{RPS_TIMEOUT}s**.\n🏆 {winner.mention} wins by forfeit!",
                    discord.Color.green(),
                )
                embed.set_thumbnail(url=winner.display_avatar.url)
            else:
                embed = make_embed(
                    "⚔️ Rock Paper Scissors — Expired",
                    f"⏱️ Match timed out after **{RPS_TIMEOUT}s** of inactivity.",
                    discord.Color.dark_grey(),
                )
            try:
                await self.message.edit(embed=embed, view=self)
            except discord.HTTPException:
                pass

    def _allowed_ids(self) -> set[int]:
        return {self.challenger.id, self.opponent.id} if self.opponent else {self.challenger.id}

    async def _pick(self, interaction: discord.Interaction, choice: str) -> None:
        if interaction.user.id not in self._allowed_ids():
            await interaction.response.send_message("This match isn't yours—start one with `/rps`!", ephemeral=True)
            return

        # Acknowledge immediately so simultaneous clicks never hit Discord's 3s interaction timeout
        await interaction.response.defer()

        async with self._lock:
            if self.finished:
                await interaction.followup.send("This match has already ended.", ephemeral=True)
                return

            if not self.opponent:
                self.finished = True
                if self._timer_task and not self._timer_task.done():
                    self._timer_task.cancel()
                await self._finish_vs_bot(interaction, choice, random.choice(list(RPS_CHOICES.keys())))
                return

            if interaction.user.id in self.picks:
                await interaction.followup.send("You already locked in your move! Waiting for your opponent.", ephemeral=True)
                return

            self.picks[interaction.user.id] = choice
            if len(self.picks) < 2:
                self.start_timer()
                waiting_for = self.opponent if interaction.user.id == self.challenger.id else self.challenger
                embed = make_embed(
                    "⚔️ Rock Paper Scissors",
                    f"{interaction.user.mention} locked in their move!\n"
                    f"Waiting for {waiting_for.mention}...\n\n"
                    f"⏱️ Must pick {_deadline_tag(RPS_TIMEOUT)}",
                    discord.Color.blurple(),
                )
                embed.set_thumbnail(url=waiting_for.display_avatar.url)
                await interaction.edit_original_response(embed=embed, view=self)
                return

            self.finished = True
            if self._timer_task and not self._timer_task.done():
                self._timer_task.cancel()
            await self._finish_pvp(interaction)

    async def _finish_vs_bot(self, interaction: discord.Interaction, p_choice: str, b_choice: str) -> None:
        if p_choice == b_choice:
            outcome, color = "🤝 It's a tie!", discord.Color.gold()
        elif (p_choice, b_choice) in RPS_WINS:
            outcome, color = f"🏆 {self.challenger.mention} wins!", discord.Color.green()
        else:
            outcome, color = "🤖 **Evermore** wins!", discord.Color.red()

        self._disable_all()
        embed = make_embed("⚔️ Rock Paper Scissors", color=color)
        embed.add_field(name=self.challenger.display_name, value=f"{RPS_CHOICES[p_choice]} {p_choice.title()}", inline=True)
        embed.add_field(name="Evermore", value=f"{RPS_CHOICES[b_choice]} {b_choice.title()}", inline=True)
        embed.add_field(name="Result", value=outcome, inline=False)
        await interaction.edit_original_response(embed=embed, view=self)

    async def _finish_pvp(self, interaction: discord.Interaction) -> None:
        assert self.opponent is not None
        p1_pick = self.picks[self.challenger.id]
        p2_pick = self.picks[self.opponent.id]

        if p1_pick == p2_pick:
            outcome, color, winner = "🤝 It's a tie!", discord.Color.gold(), None
        elif (p1_pick, p2_pick) in RPS_WINS:
            outcome, color, winner = f"🏆 {self.challenger.mention} wins!", discord.Color.green(), self.challenger
        else:
            outcome, color, winner = f"🏆 {self.opponent.mention} wins!", discord.Color.green(), self.opponent

        self._disable_all()
        embed = make_embed("⚔️ Rock Paper Scissors — Result", color=color)
        embed.add_field(name=self.challenger.display_name, value=f"{RPS_CHOICES[p1_pick]} {p1_pick.title()}", inline=True)
        embed.add_field(name=self.opponent.display_name, value=f"{RPS_CHOICES[p2_pick]} {p2_pick.title()}", inline=True)
        embed.add_field(name="Winner", value=outcome, inline=False)
        if winner:
            embed.set_thumbnail(url=winner.display_avatar.url)
        await interaction.edit_original_response(embed=embed, view=self)

    def _disable_all(self) -> None:
        for item in self.children:
            if isinstance(item, discord.ui.Button):
                item.disabled = True
        self.stop()

    @discord.ui.button(label="Rock", emoji="🪨", style=discord.ButtonStyle.secondary)
    async def rock(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._pick(interaction, "rock")

    @discord.ui.button(label="Paper", emoji="📄", style=discord.ButtonStyle.secondary)
    async def paper(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._pick(interaction, "paper")

    @discord.ui.button(label="Scissors", emoji="✂️", style=discord.ButtonStyle.secondary)
    async def scissors(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._pick(interaction, "scissors")


# ---------------------------------------------------------------------------
# Tic-Tac-Toe (30s per turn + PNG board)
# ---------------------------------------------------------------------------

TTT_WIN_LINES = [
    (0, 1, 2), (3, 4, 5), (6, 7, 8),
    (0, 3, 6), (1, 4, 7), (2, 5, 8),
    (0, 4, 8), (2, 4, 6),
]


def _ttt_best_move(board: list[str | None]) -> int:
    """Pick a smart Tic-Tac-Toe move for Evermore ('⭕')."""
    for mark in ("⭕", "❌"):
        for a, b, c in TTT_WIN_LINES:
            vals = [board[a], board[b], board[c]]
            if vals.count(mark) == 2 and vals.count(None) == 1:
                return (a, b, c)[vals.index(None)]
    if board[4] is None:
        return 4
    corners = [i for i in (0, 2, 6, 8) if board[i] is None]
    if corners:
        return random.choice(corners)
    return random.choice([i for i, v in enumerate(board) if v is None])


class TTTButton(discord.ui.Button):
    """Single cell button on a 3x3 Tic-Tac-Toe grid."""

    def __init__(self, index: int) -> None:
        super().__init__(label="\u200b", style=discord.ButtonStyle.secondary, row=index // 3)
        self.index = index

    async def callback(self, interaction: discord.Interaction) -> None:
        view: TicTacToeView = self.view  # type: ignore[assignment]
        if view.finished:
            return
        if interaction.user.id != view.current_player.id:
            if interaction.user.id in (view.p1.id, view.p2.id):
                await interaction.response.send_message("Wait for your turn!", ephemeral=True)
            else:
                await interaction.response.send_message("This match isn't yours—start one with `/ttt`!", ephemeral=True)
            return

        mark = "❌" if view.current_player.id == view.p1.id else "⭕"
        view.apply_move(self.index, mark)

        win_line = view.check_winner()
        if win_line:
            await view.end_with_win(interaction, view.current_player, mark, win_line)
            return
        if all(cell is not None for cell in view.board):
            await view.end_with_draw(interaction)
            return

        if view.vs_bot:
            bot_idx = _ttt_best_move(view.board)
            view.apply_move(bot_idx, "⭕")
            win_line = view.check_winner()
            if win_line:
                await view.end_with_win(interaction, view.p2, "⭕", win_line)
                return
            if all(cell is not None for cell in view.board):
                await view.end_with_draw(interaction)
                return
        else:
            view.current_player = view.p2 if view.current_player.id == view.p1.id else view.p1

        view.reset_turn_timer()
        board_file = render_ttt_board(view.board)
        embed = view.build_turn_embed()
        await interaction.response.edit_message(embed=embed, view=view, attachments=[board_file])


class TicTacToeView(discord.ui.View):
    """3x3 interactive Tic-Tac-Toe board with 30s turn timer."""

    def __init__(self, p1: discord.Member, p2: discord.Member | discord.ClientUser, *, vs_bot: bool = False) -> None:
        super().__init__(timeout=None)
        self.p1 = p1
        self.p2 = p2
        self.vs_bot = vs_bot
        self.current_player: discord.Member | discord.ClientUser = p1
        self.board: list[str | None] = [None] * 9
        self.finished = False
        self.message: discord.Message | None = None
        self._timer_task: asyncio.Task | None = None
        self.buttons = [TTTButton(i) for i in range(9)]
        for btn in self.buttons:
            self.add_item(btn)

    def apply_move(self, index: int, mark: str) -> None:
        self.board[index] = mark
        btn = self.buttons[index]
        btn.label = mark
        btn.style = discord.ButtonStyle.danger if mark == "❌" else discord.ButtonStyle.primary
        btn.disabled = True

    async def end_with_win(
        self,
        interaction: discord.Interaction,
        winner: discord.Member | discord.ClientUser,
        mark: str,
        win_line: tuple[int, int, int],
    ) -> None:
        for idx in win_line:
            self.buttons[idx].style = discord.ButtonStyle.success
        self.finish()
        board_file = render_ttt_board(self.board, win_line)
        embed = make_embed(
            "❌⭕ Tic-Tac-Toe — Victory!",
            f"🏆 {winner.mention} ({mark}) wins the match!",
            discord.Color.green(),
        )
        embed.set_thumbnail(url=winner.display_avatar.url)
        embed.set_image(url="attachment://ttt.png")
        await interaction.response.edit_message(embed=embed, view=self, attachments=[board_file])

    async def end_with_draw(self, interaction: discord.Interaction) -> None:
        self.finish()
        board_file = render_ttt_board(self.board)
        embed = make_embed("❌⭕ Tic-Tac-Toe — Draw!", "🤝 Nobody wins—it's a tie!", discord.Color.gold())
        embed.set_image(url="attachment://ttt.png")
        await interaction.response.edit_message(embed=embed, view=self, attachments=[board_file])

    def build_turn_embed(self) -> discord.Embed:
        mark = "❌" if self.current_player.id == self.p1.id else "⭕"
        embed = make_embed(
            "❌⭕ Tic-Tac-Toe",
            f"**{self.p1.mention}** (❌) vs **{self.p2.mention}** (⭕)\n\n"
            f"Turn: {self.current_player.mention} ({mark})\n"
            f"⏱️ Move due {_deadline_tag(TTT_TIMEOUT)}",
            discord.Color.blurple(),
        )
        embed.set_thumbnail(url=self.current_player.display_avatar.url)
        embed.set_image(url="attachment://ttt.png")
        return embed

    def reset_turn_timer(self) -> None:
        if self._timer_task and not self._timer_task.done():
            self._timer_task.cancel()
        self._timer_task = asyncio.create_task(self._turn_timeout())

    async def _turn_timeout(self) -> None:
        await asyncio.sleep(TTT_TIMEOUT)
        if self.finished or not self.message:
            return
        self.finish()
        loser = self.current_player
        winner = self.p2 if loser.id == self.p1.id else self.p1
        board_file = render_ttt_board(self.board)
        embed = make_embed(
            "❌⭕ Tic-Tac-Toe — Time's Up!",
            f"⏱️ {loser.mention} didn't move within **{TTT_TIMEOUT}s**.\n🏆 {winner.mention} wins by timeout!",
            discord.Color.green(),
        )
        embed.set_thumbnail(url=winner.display_avatar.url)
        embed.set_image(url="attachment://ttt.png")
        try:
            await self.message.edit(embed=embed, view=self, attachments=[board_file])
        except discord.HTTPException:
            pass

    def check_winner(self) -> tuple[int, int, int] | None:
        for a, b, c in TTT_WIN_LINES:
            if self.board[a] and self.board[a] == self.board[b] == self.board[c]:
                return (a, b, c)
        return None

    def finish(self) -> None:
        self.finished = True
        if self._timer_task and not self._timer_task.done():
            self._timer_task.cancel()
        for btn in self.buttons:
            btn.disabled = True
        self.stop()


# ---------------------------------------------------------------------------
# Connect Four (60s per turn + PNG board)
# ---------------------------------------------------------------------------

C4_ROWS, C4_COLS = 6, 7
C4_NUMS = ["1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣", "7️⃣"]


def _c4_best_col(view: "Connect4View") -> int:
    """Pick a smart Connect Four column for Evermore ('🟡')."""
    valid = [c for c in range(C4_COLS) if view.grid[0][c] == "⚪"]
    for disc in ("🟡", "🔴"):
        for col in valid:
            r = view.drop_disc(col, disc)
            assert r is not None
            won = view.find_win_cells(r, col, disc) is not None
            view.grid[r][col] = "⚪"
            if won:
                return col
    for col in (3, 2, 4, 1, 5, 0, 6):
        if col in valid:
            return col
    return valid[0]


class Connect4Button(discord.ui.Button):
    """Column drop button for Connect Four."""

    def __init__(self, col: int) -> None:
        super().__init__(emoji=C4_NUMS[col], style=discord.ButtonStyle.secondary, row=0 if col < 4 else 1)
        self.col = col

    async def callback(self, interaction: discord.Interaction) -> None:
        view: Connect4View = self.view  # type: ignore[assignment]
        if view.finished:
            return
        if interaction.user.id != view.current_player.id:
            if interaction.user.id in (view.p1.id, view.p2.id):
                await interaction.response.send_message("Wait for your turn!", ephemeral=True)
            else:
                await interaction.response.send_message("This match isn't yours—start one with `/c4`!", ephemeral=True)
            return

        disc = "🔴" if view.current_player.id == view.p1.id else "🟡"
        placed_row = view.drop_disc(self.col, disc)
        if placed_row is None:
            await interaction.response.send_message("That column is full!", ephemeral=True)
            return

        if view.grid[0][self.col] != "⚪":
            self.disabled = True

        win_cells = view.find_win_cells(placed_row, self.col, disc)
        if win_cells:
            view.finish()
            board_file = render_c4_board(view.grid, win_cells)
            embed = view.build_embed(f"🏆 {view.current_player.mention} ({disc}) wins!", discord.Color.green(), thumb=view.current_player)
            await interaction.response.edit_message(embed=embed, view=view, attachments=[board_file])
            return

        if all(view.grid[0][c] != "⚪" for c in range(C4_COLS)):
            view.finish()
            board_file = render_c4_board(view.grid)
            embed = view.build_embed("🤝 Draw! The board is full.", discord.Color.gold())
            await interaction.response.edit_message(embed=embed, view=view, attachments=[board_file])
            return

        if view.vs_bot:
            bot_col = _c4_best_col(view)
            bot_row = view.drop_disc(bot_col, "🟡")
            assert bot_row is not None
            if view.grid[0][bot_col] != "⚪":
                view.col_buttons[bot_col].disabled = True

            win_cells = view.find_win_cells(bot_row, bot_col, "🟡")
            if win_cells:
                view.finish()
                board_file = render_c4_board(view.grid, win_cells)
                embed = view.build_embed(f"🏆 {view.p2.mention} (🟡) wins!", discord.Color.red(), thumb=view.p2)
                await interaction.response.edit_message(embed=embed, view=view, attachments=[board_file])
                return

            if all(view.grid[0][c] != "⚪" for c in range(C4_COLS)):
                view.finish()
                board_file = render_c4_board(view.grid)
                embed = view.build_embed("🤝 Draw! The board is full.", discord.Color.gold())
                await interaction.response.edit_message(embed=embed, view=view, attachments=[board_file])
                return
        else:
            view.current_player = view.p2 if view.current_player.id == view.p1.id else view.p1

        view.reset_turn_timer()
        next_disc = "🔴" if view.current_player.id == view.p1.id else "🟡"
        board_file = render_c4_board(view.grid)
        embed = view.build_embed(
            f"Turn: {view.current_player.mention} ({next_disc})\n⏱️ Move due {_deadline_tag(C4_TIMEOUT)}",
            discord.Color.blurple(),
            thumb=view.current_player,
        )
        await interaction.response.edit_message(embed=embed, view=view, attachments=[board_file])


class Connect4View(discord.ui.View):
    """Interactive 7x6 Connect Four game with 60s turn timer."""

    def __init__(self, p1: discord.Member, p2: discord.Member | discord.ClientUser, *, vs_bot: bool = False) -> None:
        super().__init__(timeout=None)
        self.p1 = p1
        self.p2 = p2
        self.vs_bot = vs_bot
        self.current_player: discord.Member | discord.ClientUser = p1
        self.grid = [["⚪" for _ in range(C4_COLS)] for _ in range(C4_ROWS)]
        self.finished = False
        self.message: discord.Message | None = None
        self._timer_task: asyncio.Task | None = None
        self.col_buttons = [Connect4Button(c) for c in range(C4_COLS)]
        for btn in self.col_buttons:
            self.add_item(btn)

    def reset_turn_timer(self) -> None:
        if self._timer_task and not self._timer_task.done():
            self._timer_task.cancel()
        self._timer_task = asyncio.create_task(self._turn_timeout())

    async def _turn_timeout(self) -> None:
        await asyncio.sleep(C4_TIMEOUT)
        if self.finished or not self.message:
            return
        self.finish()
        loser = self.current_player
        winner = self.p2 if loser.id == self.p1.id else self.p1
        board_file = render_c4_board(self.grid)
        embed = self.build_embed(
            f"⏱️ {loser.mention} didn't move within **{C4_TIMEOUT}s**.\n🏆 {winner.mention} wins by timeout!",
            discord.Color.green(),
            thumb=winner,
        )
        try:
            await self.message.edit(embed=embed, view=self, attachments=[board_file])
        except discord.HTTPException:
            pass

    def drop_disc(self, col: int, disc: str) -> int | None:
        for r in range(C4_ROWS - 1, -1, -1):
            if self.grid[r][col] == "⚪":
                self.grid[r][col] = disc
                return r
        return None

    def find_win_cells(self, row: int, col: int, disc: str) -> set[tuple[int, int]] | None:
        for dr, dc in ((0, 1), (1, 0), (1, 1), (1, -1)):
            cells = {(row, col)}
            for sign in (1, -1):
                r, c = row + dr * sign, col + dc * sign
                while 0 <= r < C4_ROWS and 0 <= c < C4_COLS and self.grid[r][c] == disc:
                    cells.add((r, c))
                    r += dr * sign
                    c += dc * sign
            if len(cells) >= 4:
                return cells
        return None

    def build_embed(
        self,
        status: str,
        color: discord.Color,
        thumb: discord.Member | discord.ClientUser | None = None,
    ) -> discord.Embed:
        embed = make_embed(
            "🔴🟡 Connect Four",
            f"**{self.p1.mention}** (🔴) vs **{self.p2.mention}** (🟡)\n\n{status}",
            color,
        )
        embed.set_image(url="attachment://c4.png")
        if thumb:
            embed.set_thumbnail(url=thumb.display_avatar.url)
        return embed

    def finish(self) -> None:
        self.finished = True
        if self._timer_task and not self._timer_task.done():
            self._timer_task.cancel()
        for btn in self.col_buttons:
            btn.disabled = True
        self.stop()


# ---------------------------------------------------------------------------
# Quick-Draw Reaction Duel (20s to accept)
# ---------------------------------------------------------------------------

class DuelView(discord.ui.View):
    """Competitive reaction-speed duel between two players."""

    def __init__(self, p1: discord.Member, p2: discord.Member) -> None:
        super().__init__(timeout=None)
        self.p1 = p1
        self.p2 = p2
        self.accepted = False
        self.draw_time: float | None = None
        self.finished = False
        self.message: discord.Message | None = None
        self._accept_task: asyncio.Task | None = None

    def start_accept_timer(self) -> None:
        self._accept_task = asyncio.create_task(self._accept_timeout())

    async def _accept_timeout(self) -> None:
        await asyncio.sleep(DUEL_ACCEPT_TIMEOUT)
        if self.accepted or self.finished or not self.message:
            return
        self.finished = True
        for item in self.children:
            if isinstance(item, discord.ui.Button):
                item.disabled = True
        self.stop()
        embed = make_embed(
            "🤠 Quick-Draw Duel — Declined",
            f"⏱️ {self.p2.mention} didn't accept within **{DUEL_ACCEPT_TIMEOUT}s**.",
            discord.Color.dark_grey(),
        )
        try:
            await self.message.edit(embed=embed, view=self)
        except discord.HTTPException:
            pass

    @discord.ui.button(label="Accept Duel", emoji="⚔️", style=discord.ButtonStyle.success)
    async def accept(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if self.finished:
            return
        if interaction.user.id != self.p2.id:
            await interaction.response.send_message(f"Only {self.p2.mention} can accept this duel!", ephemeral=True)
            return

        self.accepted = True
        if self._accept_task:
            self._accept_task.cancel()

        self.remove_item(button)
        shoot_btn = discord.ui.Button(label="WAIT...", emoji="⏳", style=discord.ButtonStyle.secondary, disabled=True)

        async def _shoot_callback(btn_inter: discord.Interaction) -> None:
            if self.finished or self.draw_time is None:
                return
            if btn_inter.user.id not in (self.p1.id, self.p2.id):
                await btn_inter.response.send_message("You're not in this duel!", ephemeral=True)
                return

            self.finished = True
            reaction_ms = round((time.monotonic() - self.draw_time) * 1000)
            shoot_btn.disabled = True
            self.stop()

            winner = btn_inter.user
            loser = self.p2 if winner.id == self.p1.id else self.p1
            embed = make_embed(
                "🤠 Quick-Draw Duel — Winner!",
                f"🏆 {winner.mention} outdrew {loser.mention} in **`{reaction_ms} ms`**!",
                discord.Color.green(),
            )
            embed.set_thumbnail(url=winner.display_avatar.url)
            await btn_inter.response.edit_message(embed=embed, view=self)

        shoot_btn.callback = _shoot_callback  # type: ignore[method-assign]
        self.add_item(shoot_btn)

        wait_embed = make_embed(
            "🤠 Quick-Draw Duel",
            f"**{self.p1.mention}** vs **{self.p2.mention}**\n\n⏳ **Hold steady...** Click **SHOOT!** the instant it turns red!",
            discord.Color.gold(),
        )
        await interaction.response.edit_message(embed=wait_embed, view=self)

        await asyncio.sleep(random.uniform(2.0, 5.0))
        if self.finished:
            return

        self.draw_time = time.monotonic()
        shoot_btn.label = "SHOOT!"
        shoot_btn.emoji = "🔥"
        shoot_btn.style = discord.ButtonStyle.danger
        shoot_btn.disabled = False

        draw_embed = make_embed(
            "🤠 Quick-Draw Duel — 🔥 DRAW!",
            f"**{self.p1.mention}** vs **{self.p2.mention}**\n\n🔥 **CLICK SHOOT NOW!**",
            discord.Color.red(),
        )
        await interaction.edit_original_response(embed=draw_embed, view=self)


class Fun(commands.Cog):
    """Interactive and competitive multiplayer games."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self._action_cmds: list[str] = []

    def _make_action_callback(self, act_name: str):
        async def _shortcut(
            ctx: commands.Context,
            target: discord.Member | None = None,
        ) -> None:
            await self._send_action(ctx, act_name, target)

        return _shortcut

    async def cog_load(self) -> None:
        for act_name in ACTION_META:
            if self.bot.get_command(act_name):
                continue
            cmd = commands.Command(
                self._make_action_callback(act_name),
                name=act_name,
                help=f"Send a random {act_name} GIF (optionally targeting a member).",
            )
            cmd.checks.append(commands.guild_only().predicate)  # type: ignore[arg-type]
            self.bot.add_command(cmd)
            self._action_cmds.append(act_name)

    async def cog_unload(self) -> None:
        for name in self._action_cmds:
            self.bot.remove_command(name)
        self._action_cmds.clear()

    async def _send_action(
        self,
        source: discord.Interaction | commands.Context,
        action: str,
        target: discord.Member | None = None,
    ) -> None:
        is_inter = isinstance(source, discord.Interaction)
        author = source.user if is_inter else source.author
        key = action.strip().lower().replace(" ", "")
        meta = ACTION_META.get(key)
        if not meta:
            opts = ", ".join(f"`{k}`" for k in sorted(ACTION_META))
            msg = f"Unknown action `{action}`.\nAvailable actions: {opts}"
            if is_inter:
                await source.response.send_message(msg, ephemeral=True)
            else:
                await source.reply(msg, delete_after=10, mention_author=False)
            return

        if is_inter:
            await source.response.defer()

        endpoint, emoji, with_target_tpls, solo_tpls = meta
        target_mention = target.mention if (target and target.id != author.id) else None
        (gif_url, anime_name), ai_line = await asyncio.gather(
            _fetch_action_gif(endpoint),
            _generate_action_caption(key, author.mention, target_mention),
        )
        if not gif_url:
            err = "Couldn't fetch a GIF right now. Please try again in a moment!"
            if is_inter:
                await source.followup.send(err, ephemeral=True)
            else:
                await source.reply(err, delete_after=6, mention_author=False)
            return

        if ai_line:
            line = ai_line
        elif target_mention:
            line = random.choice(with_target_tpls).format(author=f"**{author.mention}**", target=f"**{target_mention}**")
        else:
            line = random.choice(solo_tpls).format(author=f"**{author.mention}**")

        embed = discord.Embed(
            description=f"{emoji} {line}",
            color=discord.Color.magenta(),
            timestamp=discord.utils.utcnow(),
        )
        embed.set_image(url=gif_url)
        footer = f"Anime: {anime_name} • Requested by {author.name}" if anime_name else f"Requested by {author.name}"
        embed.set_footer(text=footer, icon_url=author.display_avatar.url)

        if is_inter:
            await source.followup.send(embed=embed)
        else:
            await source.reply(embed=embed, mention_author=False)

    async def _action_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        q = current.strip().lower()
        matches = [
            app_commands.Choice(name=f"{meta[1]} {name.title()}", value=name)
            for name, meta in ACTION_META.items()
            if not q or q in name
        ]
        return matches[:25]

    @app_commands.command(name="action", description="Send a random GIF for an action (hug, slap, pat, bonk, etc.).")
    @app_commands.describe(
        action="Action to perform (e.g. hug, slap, pat, kiss, bonk, dance)",
        target="Optional member to target with the action",
    )
    @app_commands.autocomplete(action=_action_autocomplete)
    @app_commands.guild_only()
    async def action_cmd(
        self,
        interaction: discord.Interaction,
        action: str,
        target: discord.Member | None = None,
    ) -> None:
        await self._send_action(interaction, action, target)

    @app_commands.command(name="rps", description="Challenge someone (or Evermore) to Rock-Paper-Scissors.")
    @app_commands.describe(opponent="Optional member to challenge (leave empty to play vs Evermore)")
    async def rps(self, interaction: discord.Interaction, opponent: discord.Member | None = None) -> None:
        if opponent and (opponent.bot or opponent.id == interaction.user.id):
            await interaction.response.send_message(
                "Pick another human member to challenge, or leave opponent empty to play vs Evermore.",
                ephemeral=True,
            )
            return

        assert isinstance(interaction.user, discord.Member)
        desc = (
            f"**{interaction.user.mention}** challenged **{opponent.mention}**!\n"
            f"Both players: pick your move secretly below.\n\n"
            f"⏱️ Must pick {_deadline_tag(RPS_TIMEOUT)}"
            if opponent
            else f"**{interaction.user.mention}** vs **Evermore**\nPick your move below! ({RPS_TIMEOUT}s)"
        )
        embed = make_embed("⚔️ Rock Paper Scissors", desc, discord.Color.blurple())
        view = RPSGameView(interaction.user, opponent)
        await interaction.response.send_message(embed=embed, view=view)
        view.message = await interaction.original_response()
        view.start_timer()

    @app_commands.command(name="ttt", description="Play Tic-Tac-Toe against a member or Evermore.")
    @app_commands.describe(opponent="Optional member to challenge (leave empty to play vs Evermore)")
    @app_commands.guild_only()
    async def ttt(self, interaction: discord.Interaction, opponent: discord.Member | None = None) -> None:
        if opponent and (opponent.bot or opponent.id == interaction.user.id):
            await interaction.response.send_message("Challenge another human member, or leave opponent empty to play vs Evermore!", ephemeral=True)
            return

        assert isinstance(interaction.user, discord.Member)
        vs_bot = opponent is None
        p2 = opponent or self.bot.user
        assert p2 is not None
        view = TicTacToeView(interaction.user, p2, vs_bot=vs_bot)
        board_file = render_ttt_board(view.board)
        embed = view.build_turn_embed()
        await interaction.response.send_message(embed=embed, view=view, file=board_file)
        view.message = await interaction.original_response()
        view.reset_turn_timer()

    @app_commands.command(name="c4", description="Play Connect Four against a member or Evermore.")
    @app_commands.describe(opponent="Optional member to challenge (leave empty to play vs Evermore)")
    @app_commands.guild_only()
    async def c4(self, interaction: discord.Interaction, opponent: discord.Member | None = None) -> None:
        if opponent and (opponent.bot or opponent.id == interaction.user.id):
            await interaction.response.send_message("Challenge another human member, or leave opponent empty to play vs Evermore!", ephemeral=True)
            return

        assert isinstance(interaction.user, discord.Member)
        vs_bot = opponent is None
        p2 = opponent or self.bot.user
        assert p2 is not None
        view = Connect4View(interaction.user, p2, vs_bot=vs_bot)
        board_file = render_c4_board(view.grid)
        embed = view.build_embed(
            f"Turn: {interaction.user.mention} (🔴)\n⏱️ Move due {_deadline_tag(C4_TIMEOUT)}",
            discord.Color.blurple(),
            thumb=interaction.user,
        )
        await interaction.response.send_message(embed=embed, view=view, file=board_file)
        view.message = await interaction.original_response()
        view.reset_turn_timer()

    @app_commands.command(name="duel", description="Challenge someone (or Evermore) to a Quick-Draw Duel.")
    @app_commands.describe(opponent="Optional member to duel (leave empty to duel Evermore)")
    @app_commands.guild_only()
    async def duel(self, interaction: discord.Interaction, opponent: discord.Member | None = None) -> None:
        if opponent and (opponent.bot or opponent.id == interaction.user.id):
            await interaction.response.send_message("Challenge another human member, or leave opponent empty to duel Evermore!", ephemeral=True)
            return

        assert isinstance(interaction.user, discord.Member)
        if opponent is None:
            assert self.bot.user is not None
            view = DuelView(interaction.user, self.bot.user)
            view.accepted = True
            view.clear_items()
            shoot_btn = discord.ui.Button(label="WAIT...", emoji="⏳", style=discord.ButtonStyle.secondary, disabled=True)

            async def _bot_shoot_cb(btn_inter: discord.Interaction) -> None:
                if view.finished or view.draw_time is None:
                    return
                if btn_inter.user.id != interaction.user.id:
                    await btn_inter.response.send_message("This isn't your duel!", ephemeral=True)
                    return
                view.finished = True
                reaction_ms = round((time.monotonic() - view.draw_time) * 1000)
                shoot_btn.disabled = True
                view.stop()
                embed = make_embed(
                    "🤠 Quick-Draw Duel — You Win!",
                    f"🏆 {interaction.user.mention} outdrew **Evermore** in **`{reaction_ms} ms`**!",
                    discord.Color.green(),
                )
                embed.set_thumbnail(url=interaction.user.display_avatar.url)
                await btn_inter.response.edit_message(embed=embed, view=view)

            shoot_btn.callback = _bot_shoot_cb  # type: ignore[method-assign]
            view.add_item(shoot_btn)
            wait_embed = make_embed(
                "🤠 Quick-Draw Duel",
                f"**{interaction.user.mention}** vs **Evermore**\n\n⏳ **Hold steady...** Click **SHOOT!** the instant it turns red!",
                discord.Color.gold(),
            )
            await interaction.response.send_message(embed=wait_embed, view=view)
            msg = await interaction.original_response()
            await asyncio.sleep(random.uniform(2.0, 4.5))
            if view.finished:
                return
            view.draw_time = time.monotonic()
            shoot_btn.label = "SHOOT!"
            shoot_btn.emoji = "🔥"
            shoot_btn.style = discord.ButtonStyle.danger
            shoot_btn.disabled = False
            draw_embed = make_embed(
                "🤠 Quick-Draw Duel — 🔥 DRAW!",
                f"**{interaction.user.mention}** vs **Evermore**\n\n🔥 **CLICK SHOOT NOW!**",
                discord.Color.red(),
            )
            await msg.edit(embed=draw_embed, view=view)
            bot_react = random.uniform(0.55, 0.95)
            await asyncio.sleep(bot_react)
            if view.finished:
                return
            view.finished = True
            shoot_btn.disabled = True
            view.stop()
            lose_embed = make_embed(
                "🤠 Quick-Draw Duel — Evermore Wins!",
                f"🤖 **Evermore** outdrew {interaction.user.mention} in **`{round(bot_react * 1000)} ms`**!",
                discord.Color.red(),
            )
            await msg.edit(embed=lose_embed, view=view)
            return

        embed = make_embed(
            "🤠 Quick-Draw Duel",
            f"**{interaction.user.mention}** challenged **{opponent.mention}** to a reaction duel!\n"
            f"{opponent.mention}, click **Accept Duel** {_deadline_tag(DUEL_ACCEPT_TIMEOUT)}.",
            discord.Color.gold(),
        )
        embed.set_thumbnail(url=opponent.display_avatar.url)
        view = DuelView(interaction.user, opponent)
        await interaction.response.send_message(embed=embed, view=view)
        view.message = await interaction.original_response()
        view.start_accept_timer()

    @app_commands.command(name="ship", description="Check the compatibility score between two members.")
    @app_commands.describe(
        user1="First member",
        user2="Second member (leave empty to ship with a random server member)",
    )
    async def ship(
        self,
        interaction: discord.Interaction,
        user1: discord.Member,
        user2: discord.Member | None = None,
    ) -> None:
        if user2 is not None:
            first, second = user1, user2
        elif interaction.guild:
            candidates = [m for m in interaction.guild.members if not m.bot and m.id != user1.id]
            second = random.choice(candidates) if candidates else interaction.user
            first = user1
        else:
            first, second = user1, interaction.user

        await interaction.response.defer()
        pct = random.Random(min(first.id, second.id) ^ max(first.id, second.id)).randint(0, 100)
        n1 = first.display_name
        n2 = second.display_name
        ship_name = (n1[: max(1, len(n1) // 2)] + n2[len(n2) // 2 :]).strip() or "Lovebirds"

        if pct >= 90:
            verdict, color = "💍 Made for each other! Wedding kab hai?", discord.Color.green()
        elif pct >= 70:
            verdict, color = "💖 Solid chemistry! Full vibe match.", discord.Color.magenta()
        elif pct >= 45:
            verdict, color = "✨ Could work with a little effort!", discord.Color.gold()
        elif pct >= 20:
            verdict, color = "😬 Friendzone alert... better luck next time.", discord.Color.orange()
        else:
            verdict, color = "💀 Zero compatibility — run away!", discord.Color.red()

        av1 = await first.display_avatar.with_size(256).read()
        av2 = await second.display_avatar.with_size(256).read()
        card_file = render_ship_card(av1, av2, pct)

        embed = make_embed(
            f"💘 Ship Meter — {ship_name}",
            f"{first.mention}  💞  {second.mention}\n\n"
            f"**Score:** **`{pct}%`**\n"
            f"**Verdict:** {verdict}",
            color,
        )
        embed.set_image(url="attachment://ship.png")
        embed.set_footer(text=f"Requested by {interaction.user.name}", icon_url=interaction.user.display_avatar.url)
        embed.timestamp = discord.utils.utcnow()
        await interaction.followup.send(embed=embed, file=card_file)

    @commands.command(name="rps")
    @commands.guild_only()
    async def prefix_rps(self, ctx: commands.Context, opponent: discord.Member | None = None) -> None:
        if not isinstance(ctx.author, discord.Member):
            return
        if opponent and (opponent.bot or opponent.id == ctx.author.id):
            await ctx.reply("Pick another human member, or omit opponent to play vs Evermore.", delete_after=6)
            return
        desc = (
            f"**{ctx.author.mention}** challenged **{opponent.mention}**!\nBoth players: pick your move secretly below.\n\n⏱️ Must pick {_deadline_tag(RPS_TIMEOUT)}"
            if opponent
            else f"**{ctx.author.mention}** vs **Evermore**\nPick your move below! ({RPS_TIMEOUT}s)"
        )
        view = RPSGameView(ctx.author, opponent)
        msg = await ctx.reply(embed=make_embed("⚔️ Rock Paper Scissors", desc, discord.Color.blurple()), view=view, mention_author=False)
        view.message = msg
        view.start_timer()

    @commands.command(name="ttt")
    @commands.guild_only()
    async def prefix_ttt(self, ctx: commands.Context, opponent: discord.Member | None = None) -> None:
        if not isinstance(ctx.author, discord.Member):
            return
        if opponent and (opponent.bot or opponent.id == ctx.author.id):
            await ctx.reply("Challenge another human member, or omit opponent to play vs Evermore!", delete_after=6)
            return
        p2 = opponent or self.bot.user
        assert p2 is not None
        view = TicTacToeView(ctx.author, p2, vs_bot=(opponent is None))
        msg = await ctx.reply(embed=view.build_turn_embed(), view=view, file=render_ttt_board(view.board), mention_author=False)
        view.message = msg
        view.reset_turn_timer()

    @commands.command(name="c4")
    @commands.guild_only()
    async def prefix_c4(self, ctx: commands.Context, opponent: discord.Member | None = None) -> None:
        if not isinstance(ctx.author, discord.Member):
            return
        if opponent and (opponent.bot or opponent.id == ctx.author.id):
            await ctx.reply("Challenge another human member, or omit opponent to play vs Evermore!", delete_after=6)
            return
        p2 = opponent or self.bot.user
        assert p2 is not None
        view = Connect4View(ctx.author, p2, vs_bot=(opponent is None))
        embed = view.build_embed(f"Turn: {ctx.author.mention} (🔴)\n⏱️ Move due {_deadline_tag(C4_TIMEOUT)}", discord.Color.blurple(), thumb=ctx.author)
        msg = await ctx.reply(embed=embed, view=view, file=render_c4_board(view.grid), mention_author=False)
        view.message = msg
        view.reset_turn_timer()

    @commands.command(name="ship")
    @commands.guild_only()
    async def prefix_ship(self, ctx: commands.Context, user1: discord.Member, user2: discord.Member | None = None) -> None:
        if user2 is not None:
            first, second = user1, user2
        elif ctx.guild:
            candidates = [m for m in ctx.guild.members if not m.bot and m.id != user1.id]
            second = random.choice(candidates) if candidates else ctx.author
            first = user1
        else:
            first, second = user1, ctx.author
        pct = random.Random(min(first.id, second.id) ^ max(first.id, second.id)).randint(0, 100)
        n1, n2 = first.display_name, second.display_name
        ship_name = (n1[: max(1, len(n1) // 2)] + n2[len(n2) // 2 :]).strip() or "Lovebirds"
        if pct >= 90:
            verdict, color = "💍 Made for each other! Wedding kab hai?", discord.Color.green()
        elif pct >= 70:
            verdict, color = "💖 Solid chemistry! Full vibe match.", discord.Color.magenta()
        elif pct >= 45:
            verdict, color = "✨ Could work with a little effort!", discord.Color.gold()
        elif pct >= 20:
            verdict, color = "😬 Friendzone alert... better luck next time.", discord.Color.orange()
        else:
            verdict, color = "💀 Zero compatibility — run away!", discord.Color.red()
        av1 = await first.display_avatar.with_size(256).read()
        av2 = await second.display_avatar.with_size(256).read()
        embed = make_embed(f"💘 Ship Meter — {ship_name}", f"{first.mention}  💞  {second.mention}\n\n**Score:** **`{pct}%`**\n**Verdict:** {verdict}", color)
        embed.set_image(url="attachment://ship.png")
        embed.set_footer(text=f"Requested by {ctx.author.name}", icon_url=ctx.author.display_avatar.url)
        embed.timestamp = discord.utils.utcnow()
        await ctx.reply(embed=embed, file=render_ship_card(av1, av2, pct), mention_author=False)

    @commands.command(name="action", aliases=["act", "actions"])
    @commands.guild_only()
    async def prefix_action(
        self,
        ctx: commands.Context,
        action: str | None = None,
        target: discord.Member | None = None,
    ) -> None:
        if not action or action.strip().lower() in ("list", "help"):
            opts = ", ".join(f"`{k}`" for k in sorted(ACTION_META))
            embed = make_embed(
                "🎭 Action GIF Commands",
                f"Use `.action <name> [@member]` or directly `.hug @member`, `.slap @member`, etc.\n\n**Available Actions ({len(ACTION_META)}):**\n{opts}",
                discord.Color.magenta(),
            )
            await ctx.reply(embed=embed, mention_author=False)
            return
        await self._send_action(ctx, action, target)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Fun(bot))
