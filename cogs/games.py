"""Additional interactive & competitive games: Wordle, Trivia, Checkers, Mines, Imposter."""

import asyncio
from datetime import timedelta
import random
import discord
from discord import app_commands
from discord.ext import commands
from utils.game_boards import (
    render_blackjack_table,
    render_checkers_board,
    render_multiplayer_blackjack_table,
    render_wordle_board,
)
from utils.helpers import make_embed

# ---------------------------------------------------------------------------
# 1. Wordle
# ---------------------------------------------------------------------------

WORDLE_WORDS = [
    "APPLE", "BRAVE", "CHAIR", "DANCE", "EAGLE", "FLAME", "GRAPE", "HEART",
    "IMAGE", "JOKER", "KNIFE", "LIGHT", "MAGIC", "NIGHT", "OCEAN", "PEARL",
    "QUEST", "RIVER", "SHINE", "TIGER", "UNITY", "VIVID", "WATCH", "YOUTH",
    "ZEBRA", "STORM", "CROWN", "FROST", "GHOST", "HONEY", "LUCKY", "NOBLE",
    "PRIDE", "SHADOW", "SPARK", "STEEL", "SWEET", "TRAIL", "VOICE", "WORLD",
]
WORDLE_WORDS = [w for w in WORDLE_WORDS if len(w) == 5]


def _score_wordle(guess: str, target: str) -> list[str]:
    result = ["b"] * 5
    remaining = list(target)
    for i in range(5):
        if guess[i] == target[i]:
            result[i] = "g"
            remaining[i] = ""
    for i in range(5):
        if result[i] == "b" and guess[i] in remaining:
            result[i] = "y"
            remaining[remaining.index(guess[i])] = ""
    return result


class WordleModal(discord.ui.Modal, title="Guess a 5-Letter Word"):
    """Modal input for Wordle guesses."""

    word = discord.ui.TextInput(label="5-Letter Word", min_length=5, max_length=5, placeholder="e.g. CRANE")

    def __init__(self, view: "WordleView") -> None:
        super().__init__()
        self.wordle_view = view

    async def on_submit(self, interaction: discord.Interaction) -> None:
        guess = self.word.value.strip().upper()
        if len(guess) != 5 or not guess.isalpha():
            await interaction.response.send_message("Please enter a valid 5-letter word (A–Z only).", ephemeral=True)
            return

        states = _score_wordle(guess, self.wordle_view.target)
        self.wordle_view.guesses.append((guess, states))
        board_file = render_wordle_board(self.wordle_view.guesses)

        won = guess == self.wordle_view.target
        lost = not won and len(self.wordle_view.guesses) >= 6

        if won or lost:
            for item in self.wordle_view.children:
                if isinstance(item, discord.ui.Button):
                    item.disabled = True
            self.wordle_view.stop()

        if won:
            embed = make_embed(
                "🟩 Wordle — Solved!",
                f"🎉 {interaction.user.mention} guessed **{self.wordle_view.target}** in **{len(self.wordle_view.guesses)}/6** tries!",
                discord.Color.green(),
            )
        elif lost:
            embed = make_embed(
                "🟥 Wordle — Game Over",
                f"Out of guesses! The word was **{self.wordle_view.target}**.",
                discord.Color.red(),
            )
        else:
            embed = make_embed(
                "🟨 Wordle",
                f"Player: {interaction.user.mention}\nAttempt **{len(self.wordle_view.guesses)}/6** — click **Guess Word** below!",
                discord.Color.blurple(),
            )

        embed.set_image(url="attachment://wordle.png")
        embed.set_thumbnail(url=interaction.user.display_avatar.url)
        await interaction.response.edit_message(embed=embed, view=self.wordle_view, attachments=[board_file])


class WordleView(discord.ui.View):
    """Interactive Wordle view."""

    def __init__(self, player_id: int) -> None:
        super().__init__(timeout=300)
        self.player_id = player_id
        self.target = random.choice(WORDLE_WORDS)
        self.guesses: list[tuple[str, list[str]]] = []

    @discord.ui.button(label="Guess Word", emoji="🔤", style=discord.ButtonStyle.primary)
    async def guess_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if interaction.user.id != self.player_id:
            await interaction.response.send_message("Start your own Wordle with `/wordle`!", ephemeral=True)
            return
        await interaction.response.send_modal(WordleModal(self))


# ---------------------------------------------------------------------------
# 2. Trivia Race
# ---------------------------------------------------------------------------

TRIVIA_BANK = [
    ("Which planet is known as the Red Planet?", ["Mars", "Venus", "Jupiter", "Saturn"], 0),
    ("What is the chemical symbol for Gold?", ["Ag", "Au", "Gd", "Go"], 1),
    ("Which programming language is named after a comedy group?", ["Java", "Ruby", "Python", "C++"], 2),
    ("How many continents are there on Earth?", ["5", "6", "7", "8"], 2),
    ("Which ocean is the deepest on Earth?", ["Atlantic", "Indian", "Pacific", "Arctic"], 2),
    ("What year did Discord launch?", ["2013", "2015", "2017", "2019"], 1),
    ("Which gas do plants absorb from the atmosphere?", ["Oxygen", "Nitrogen", "Carbon Dioxide", "Hydrogen"], 2),
    ("What is the fastest land animal?", ["Lion", "Cheetah", "Gazelle", "Horse"], 1),
    ("Which element has the atomic number 1?", ["Helium", "Lithium", "Hydrogen", "Carbon"], 2),
    ("Who painted the Mona Lisa?", ["Michelangelo", "Raphael", "Donatello", "Leonardo da Vinci"], 3),
    ("What is the largest mammal in the world?", ["African Elephant", "Blue Whale", "Giraffe", "Orca"], 1),
    ("Which country is home to Mount Fuji?", ["China", "South Korea", "Japan", "Thailand"], 2),
]


class TriviaButton(discord.ui.Button):
    """Answer button for Trivia Race."""

    def __init__(self, index: int, label_text: str) -> None:
        super().__init__(label=label_text, style=discord.ButtonStyle.secondary)
        self.index = index

    async def callback(self, interaction: discord.Interaction) -> None:
        view: TriviaRoundView = self.view  # type: ignore[assignment]
        if view.round_over:
            return
        if interaction.user.id in view.answered:
            await interaction.response.send_message("You already answered this round!", ephemeral=True)
            return

        view.answered.add(interaction.user.id)
        if self.index == view.correct_idx:
            view.winner = interaction.user
            view.round_over = True
            for item in view.children:
                if isinstance(item, discord.ui.Button):
                    item.disabled = True
            view.stop()
            await interaction.response.send_message(f"⚡ {interaction.user.mention} got it right first!", ephemeral=False)
        else:
            await interaction.response.send_message("❌ Wrong answer!", ephemeral=True)


class TriviaRoundView(discord.ui.View):
    """Single 15s trivia question view."""

    def __init__(self, options: list[str], correct_idx: int) -> None:
        super().__init__(timeout=15)
        self.correct_idx = correct_idx
        self.answered: set[int] = set()
        self.winner: discord.abc.User | None = None
        self.round_over = False
        for i, opt in enumerate(options):
            self.add_item(TriviaButton(i, opt))


# ---------------------------------------------------------------------------
# 3. Checkers (PvP or vs Evermore, 90s turn timer)
# ---------------------------------------------------------------------------

CHECKERS_TIMEOUT = 90


def _init_checkers() -> list[list[str | None]]:
    board: list[list[str | None]] = [[None for _ in range(8)] for _ in range(8)]
    for r in range(3):
        for c in range(8):
            if (r + c) % 2 == 1:
                board[r][c] = "r"  # Red (top, moves down)
    for r in range(5, 8):
        for c in range(8):
            if (r + c) % 2 == 1:
                board[r][c] = "w"  # White (bottom, moves up)
    return board


def _coord(r: int, c: int) -> str:
    return f"{chr(ord('A') + c)}{8 - r}"


def _valid_moves(board: list[list[str | None]], side: str) -> list[tuple[tuple[int, int], tuple[int, int], tuple[int, int] | None]]:
    """Return list of ((r1, c1), (r2, c2), captured_pos_or_None). Enforces captures if available."""
    captures = []
    quiets = []
    for r in range(8):
        for c in range(8):
            p = board[r][c]
            if not p or p.lower() != side:
                continue
            dirs = (-1, 1) if p.isupper() else ((1,) if side == "r" else (-1,))
            for dr in dirs:
                for dc in (-1, 1):
                    nr, nc = r + dr, c + dc
                    if 0 <= nr < 8 and 0 <= nc < 8:
                        if board[nr][nc] is None:
                            quiets.append(((r, c), (nr, nc), None))
                        elif board[nr][nc] and board[nr][nc].lower() != side:  # type: ignore[union-attr]
                            jr, jc = nr + dr, nc + dc
                            if 0 <= jr < 8 and 0 <= jc < 8 and board[jr][jc] is None:
                                captures.append(((r, c), (jr, jc), (nr, nc)))
    return captures if captures else quiets


def _apply_checkers_move(
    board: list[list[str | None]],
    move: tuple[tuple[int, int], tuple[int, int], tuple[int, int] | None],
) -> None:
    (r1, c1), (r2, c2), cap = move
    piece = board[r1][c1]
    board[r1][c1] = None
    if cap:
        board[cap[0]][cap[1]] = None
    if piece == "w" and r2 == 0:
        piece = "W"
    elif piece == "r" and r2 == 7:
        piece = "R"
    board[r2][c2] = piece


class CheckersSelect(discord.ui.Select):
    """Dropdown of legal Checkers moves."""

    def __init__(self, moves: list[tuple[tuple[int, int], tuple[int, int], tuple[int, int] | None]]) -> None:
        self.moves = moves[:25]
        options = [
            discord.SelectOption(
                label=f"{_coord(*m[0])} → {_coord(*m[1])}" + (" (Capture!)" if m[2] else ""),
                value=str(i),
            )
            for i, m in enumerate(self.moves)
        ]
        super().__init__(placeholder="Select your move...", min_values=1, max_values=1, options=options)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: CheckersView = self.view  # type: ignore[assignment]
        if view.finished:
            return
        if interaction.user.id != view.current_player.id:
            await interaction.response.send_message("Wait for your turn!", ephemeral=True)
            return

        move = self.moves[int(self.values[0])]
        _apply_checkers_move(view.board, move)

        next_side = "r" if view.current_side == "w" else "w"
        if not _valid_moves(view.board, next_side):
            await view.end_game(interaction, view.current_player)
            return

        if view.vs_bot:
            bot_moves = _valid_moves(view.board, "r")
            bot_move = random.choice(bot_moves)
            _apply_checkers_move(view.board, bot_move)
            if not _valid_moves(view.board, "w"):
                await view.end_game(interaction, view.p2)
                return
        else:
            view.current_side = next_side
            view.current_player = view.p2 if view.current_player.id == view.p1.id else view.p1

        view.refresh_select()
        view.reset_timer()
        board_file = render_checkers_board(view.board)
        embed = view.build_turn_embed()
        await interaction.response.edit_message(embed=embed, view=view, attachments=[board_file])


class CheckersView(discord.ui.View):
    """Interactive Checkers game with 90s turn timer."""

    def __init__(self, p1: discord.Member, p2: discord.Member | discord.ClientUser, *, vs_bot: bool = False) -> None:
        super().__init__(timeout=None)
        self.p1 = p1
        self.p2 = p2
        self.vs_bot = vs_bot
        self.current_player: discord.Member | discord.ClientUser = p1
        self.current_side = "w"
        self.board = _init_checkers()
        self.finished = False
        self.message: discord.Message | None = None
        self._timer_task: asyncio.Task | None = None
        self.refresh_select()

    def refresh_select(self) -> None:
        self.clear_items()
        moves = _valid_moves(self.board, self.current_side)
        if moves:
            self.add_item(CheckersSelect(moves))

    def build_turn_embed(self) -> discord.Embed:
        side_emoji = "⚪ White" if self.current_side == "w" else "🔴 Red"
        deadline = discord.utils.format_dt(discord.utils.utcnow() + timedelta(seconds=CHECKERS_TIMEOUT), style="R")
        embed = make_embed(
            "♟️ Checkers",
            f"**{self.p1.mention}** (⚪ White) vs **{self.p2.mention}** (🔴 Red)\n\n"
            f"Turn: {self.current_player.mention} ({side_emoji})\n"
            f"⏱️ Move due {deadline}",
            discord.Color.blurple(),
        )
        embed.set_thumbnail(url=self.current_player.display_avatar.url)
        embed.set_image(url="attachment://checkers.png")
        return embed

    async def end_game(self, interaction: discord.Interaction, winner: discord.Member | discord.ClientUser) -> None:
        self.finished = True
        if self._timer_task and not self._timer_task.done():
            self._timer_task.cancel()
        self.clear_items()
        self.stop()
        board_file = render_checkers_board(self.board)
        embed = make_embed("♟️ Checkers — Victory!", f"🏆 {winner.mention} wins the match!", discord.Color.green())
        embed.set_thumbnail(url=winner.display_avatar.url)
        embed.set_image(url="attachment://checkers.png")
        await interaction.response.edit_message(embed=embed, view=self, attachments=[board_file])

    def reset_timer(self) -> None:
        if self._timer_task and not self._timer_task.done():
            self._timer_task.cancel()
        self._timer_task = asyncio.create_task(self._timeout_loop())

    async def _timeout_loop(self) -> None:
        await asyncio.sleep(CHECKERS_TIMEOUT)
        if self.finished or not self.message:
            return
        self.finished = True
        self.clear_items()
        self.stop()
        loser = self.current_player
        winner = self.p2 if loser.id == self.p1.id else self.p1
        board_file = render_checkers_board(self.board)
        embed = make_embed(
            "♟️ Checkers — Time's Up!",
            f"⏱️ {loser.mention} didn't move within **{CHECKERS_TIMEOUT}s**.\n🏆 {winner.mention} wins by timeout!",
            discord.Color.green(),
        )
        embed.set_thumbnail(url=winner.display_avatar.url)
        embed.set_image(url="attachment://checkers.png")
        try:
            await self.message.edit(embed=embed, view=self, attachments=[board_file])
        except discord.HTTPException:
            pass


# ---------------------------------------------------------------------------
# 4. Mines (4x5 Grid + Cash Out)
# ---------------------------------------------------------------------------

class MineTileButton(discord.ui.Button):
    """Single tile in a 4x5 Mines grid."""

    def __init__(self, index: int) -> None:
        super().__init__(label="?", style=discord.ButtonStyle.secondary, row=index // 5)
        self.index = index

    async def callback(self, interaction: discord.Interaction) -> None:
        view: MinesView = self.view  # type: ignore[assignment]
        if interaction.user.id != view.player.id:
            await interaction.response.send_message("Start your own game with `/mines`!", ephemeral=True)
            return
        if view.finished:
            return

        if self.index in view.mines:
            view.reveal_all(hit=self.index)
            embed = make_embed(
                "💣 Mines — BOOM!",
                f"💥 {view.player.mention} hit a mine after **{view.safe_clicks}** safe tiles!",
                discord.Color.red(),
            )
            await interaction.response.edit_message(embed=embed, view=view)
            return

        self.label = "💎"
        self.style = discord.ButtonStyle.success
        self.disabled = True
        view.safe_clicks += 1

        if view.safe_clicks >= (20 - len(view.mines)):
            view.reveal_all()
            embed = make_embed(
                "💎 Mines — Cleared!",
                f"🏆 {view.player.mention} cleared every safe tile! (**{view.multiplier():.2f}x**)",
                discord.Color.green(),
            )
            await interaction.response.edit_message(embed=embed, view=view)
            return

        embed = view.build_embed()
        await interaction.response.edit_message(embed=embed, view=view)


class MinesView(discord.ui.View):
    """4x5 Minesweeper game with Cash Out button on row 5."""

    def __init__(self, player: discord.Member, mines_count: int) -> None:
        super().__init__(timeout=180)
        self.player = player
        self.mines = set(random.sample(range(20), mines_count))
        self.safe_clicks = 0
        self.finished = False
        self.tiles = [MineTileButton(i) for i in range(20)]
        for t in self.tiles:
            self.add_item(t)

    def multiplier(self) -> float:
        return round(1.0 + (self.safe_clicks * len(self.mines) * 0.12), 2)

    def build_embed(self) -> discord.Embed:
        embed = make_embed(
            "💣 Mines",
            f"Player: {self.player.mention}\n"
            f"**Mines:** {len(self.mines)}  •  **Safe:** {self.safe_clicks}/{20 - len(self.mines)}  •  **Multiplier:** `{self.multiplier():.2f}x`",
            discord.Color.blurple(),
        )
        embed.set_thumbnail(url=self.player.display_avatar.url)
        return embed

    def reveal_all(self, hit: int | None = None) -> None:
        self.finished = True
        for i, t in enumerate(self.tiles):
            t.disabled = True
            if i == hit:
                t.label = "💥"
                t.style = discord.ButtonStyle.danger
            elif i in self.mines:
                t.label = "💣"
                t.style = discord.ButtonStyle.danger
            elif t.label == "?":
                t.label = "⬜"
        for item in self.children:
            if isinstance(item, discord.ui.Button) and item.row == 4:
                item.disabled = True
        self.stop()

    @discord.ui.button(label="Cash Out", emoji="💰", style=discord.ButtonStyle.primary, row=4)
    async def cash_out(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if interaction.user.id != self.player.id:
            await interaction.response.send_message("Start your own game with `/mines`!", ephemeral=True)
            return
        if self.safe_clicks == 0:
            await interaction.response.send_message("Reveal at least one tile before cashing out!", ephemeral=True)
            return
        self.reveal_all()
        embed = make_embed(
            "💰 Mines — Cashed Out!",
            f"🏆 {self.player.mention} cashed out at **`{self.multiplier():.2f}x`** ({self.safe_clicks} safe tiles)!",
            discord.Color.green(),
        )
        await interaction.response.edit_message(embed=embed, view=self)


# ---------------------------------------------------------------------------
# 5. Imposter Party Game
# ---------------------------------------------------------------------------

IMPOSTER_WORDS = [
    "Pizza", "Ocean", "Guitar", "Astronaut", "Coffee", "Volcano", "Penguin",
    "Hospital", "Library", "Airplane", "Telescope", "Chocolate", "Skateboard",
]


class ImposterVoteSelect(discord.ui.Select):
    """Vote out the suspected Imposter."""

    def __init__(self, players: list[discord.Member]) -> None:
        options = [discord.SelectOption(label=p.display_name, value=str(p.id)) for p in players]
        super().__init__(placeholder="Vote who is the Imposter...", min_values=1, max_values=1, options=options)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ImposterVoteView = self.view  # type: ignore[assignment]
        if interaction.user.id not in view.player_ids:
            await interaction.response.send_message("Only players in this game can vote!", ephemeral=True)
            return
        view.votes[interaction.user.id] = int(self.values[0])
        if len(view.votes) < len(view.player_ids):
            await interaction.response.send_message(
                f"Vote recorded! ({len(view.votes)}/{len(view.player_ids)} voted)",
                ephemeral=True,
            )
            return
        await view.finish(interaction)


class ImposterVoteView(discord.ui.View):
    """Voting phase for Imposter."""

    def __init__(self, players: list[discord.Member], imposter: discord.Member, word: str) -> None:
        super().__init__(timeout=90)
        self.players = players
        self.player_ids = {p.id for p in players}
        self.imposter = imposter
        self.word = word
        self.votes: dict[int, int] = {}
        self.add_item(ImposterVoteSelect(players))

    async def finish(self, interaction: discord.Interaction) -> None:
        self.clear_items()
        self.stop()
        counts: dict[int, int] = {}
        for target_id in self.votes.values():
            counts[target_id] = counts.get(target_id, 0) + 1
        accused_id = max(counts, key=lambda k: counts[k])
        caught = accused_id == self.imposter.id
        embed = make_embed(
            "🕵️ Imposter — Results!",
            f"**Voted Out:** <@{accused_id}>\n"
            f"**Actual Imposter:** {self.imposter.mention}\n"
            f"**Secret Word:** `{self.word}`\n\n"
            + ("🎉 **Crew Wins!** You caught the Imposter!" if caught else "😈 **Imposter Wins!** They fooled everyone!"),
            discord.Color.green() if caught else discord.Color.red(),
        )
        await interaction.response.edit_message(embed=embed, view=self)


class ImposterLobbyView(discord.ui.View):
    """Lobby to join and start an Imposter party game."""

    def __init__(self, host: discord.Member) -> None:
        super().__init__(timeout=180)
        self.host = host
        self.players: list[discord.Member] = [host]
        self.word = random.choice(IMPOSTER_WORDS)
        self.imposter: discord.Member | None = None

    def _lobby_embed(self) -> discord.Embed:
        names = "\n".join(f"• {p.mention}" for p in self.players)
        return make_embed(
            "🕵️ Imposter — Lobby",
            f"Host: {self.host.mention}\n**Players ({len(self.players)}/8):**\n{names}\n\n"
            "Click **Join** (3–8 players), then **Start**!",
            discord.Color.purple(),
        )

    @discord.ui.button(label="Join", emoji="➕", style=discord.ButtonStyle.success)
    async def join(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        assert isinstance(interaction.user, discord.Member)
        if interaction.user in self.players:
            await interaction.response.send_message("You're already in the lobby!", ephemeral=True)
            return
        if len(self.players) >= 8:
            await interaction.response.send_message("Lobby is full (8/8)!", ephemeral=True)
            return
        self.players.append(interaction.user)
        await interaction.response.edit_message(embed=self._lobby_embed(), view=self)

    @discord.ui.button(label="Start Game", emoji="🚀", style=discord.ButtonStyle.primary)
    async def start(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if interaction.user.id != self.host.id:
            await interaction.response.send_message("Only the host can start the game!", ephemeral=True)
            return
        if len(self.players) < 3:
            await interaction.response.send_message("Need at least **3 players** to start!", ephemeral=True)
            return

        self.imposter = random.choice(self.players)
        self.clear_items()
        reveal_btn = discord.ui.Button(label="Reveal My Word", emoji="👁️", style=discord.ButtonStyle.secondary)

        async def _reveal(btn_inter: discord.Interaction) -> None:
            if btn_inter.user not in self.players:
                await btn_inter.response.send_message("You're not in this match!", ephemeral=True)
                return
            if btn_inter.user.id == self.imposter.id:  # type: ignore[union-attr]
                await btn_inter.response.send_message("😈 You are the **IMPOSTER**! Blend in without knowing the word.", ephemeral=True)
            else:
                await btn_inter.response.send_message(f"🤫 Your secret word is: **`{self.word}`**", ephemeral=True)

        reveal_btn.callback = _reveal  # type: ignore[method-assign]
        vote_view = ImposterVoteView(self.players, self.imposter, self.word)
        vote_view.add_item(reveal_btn)

        embed = make_embed(
            "🕵️ Imposter — Discussion & Voting",
            "Everyone click **Reveal My Word** (only you can see it).\n"
            "Discuss in chat, then use the dropdown to vote out the **Imposter**!",
            discord.Color.purple(),
        )
        await interaction.response.edit_message(embed=embed, view=vote_view)


# ---------------------------------------------------------------------------
# Cog
# ---------------------------------------------------------------------------

GAME_GUIDES: dict[str, tuple[str, str, str, str]] = {
    "rps": (
        "⚔️ Rock Paper Scissors",
        "Classic hand game — Rock beats Scissors, Scissors beats Paper, Paper beats Rock.",
        "1. Run `/rps` (add an `@opponent` or leave empty to play vs **Evermore**).\n"
        "2. Click **Rock**, **Paper**, or **Scissors**.\n"
        "3. In 1v1, your pick stays hidden until both players lock in!",
        "1v1 or Solo vs Evermore  •  25s per pick",
    ),
    "ttt": (
        "❌⭕ Tic-Tac-Toe",
        "Get 3 of your marks in a row (horizontally, vertically, or diagonally) on a 3×3 board.",
        "1. Run `/ttt` (with `@opponent` or solo vs **Evermore**).\n"
        "2. Tap any empty square on the grid on your turn.\n"
        "3. First to 3-in-a-row wins; full board is a draw.",
        "1v1 or Solo vs Evermore  •  30s per turn",
    ),
    "c4": (
        "🔴🟡 Connect Four",
        "Drop discs into a 7×6 board and connect 4 in a row before your opponent does.",
        "1. Run `/c4` (with `@opponent` or solo vs **Evermore**).\n"
        "2. Click a column button (`1️⃣`–`7️⃣`) to drop your disc to the lowest free slot.\n"
        "3. Connect 4 horizontally, vertically, or diagonally to win!",
        "1v1 or Solo vs Evermore  •  60s per turn",
    ),
    "duel": (
        "🤠 Quick-Draw Duel",
        "A pure reaction-speed showdown — fastest trigger finger wins!",
        "1. Run `/duel` (with `@opponent` or solo vs **Evermore**).\n"
        "2. Wait through the **`Hold steady...`** suspense timer.\n"
        "3. The instant the button turns red (**`🔥 SHOOT!`**), click it first!",
        "1v1 or Solo vs Evermore  •  20s to accept",
    ),
    "wordle": (
        "🟨 Wordle",
        "Guess the secret 5-letter word within 6 tries using color clues.",
        "1. Run `/wordle` and click **Guess Word**.\n"
        "2. Type any 5-letter word in the popup.\n"
        "3. **Green** = right letter & spot • **Yellow** = right letter, wrong spot • **Grey** = not in word.",
        "Solo  •  6 attempts",
    ),
    "trivia": (
        "🧠 Trivia Race",
        "Multi-round quiz race — fastest correct answer each round scores a point!",
        "1. Run `/trivia [rounds]`.\n"
        "2. Read each question and click the right answer button within **15 seconds**.\n"
        "3. Only the **first** person to answer correctly wins the point for that round.",
        "Multiplayer (anyone in channel)  •  15s per question",
    ),
    "checkers": (
        "♟️ Checkers",
        "Classic 8×8 strategy — capture all opponent pieces or block all their moves.",
        "1. Run `/checkers` (with `@opponent` or solo vs **Evermore**).\n"
        "2. Use the dropdown menu to pick a legal move (e.g. `C3 → D4`).\n"
        "3. Captures are mandatory when available; reaching the far edge crowns a **King (★)**.",
        "1v1 or Solo vs Evermore  •  90s per turn",
    ),
    "mines": (
        "💣 Mines",
        "Uncover safe diamond tiles to boost your multiplier — cash out before hitting a mine!",
        "1. Run `/mines [mines_count]`.\n"
        "2. Click `?` tiles to reveal **💎** and raise your multiplier.\n"
        "3. Click **💰 Cash Out** anytime to lock in your score, or risk it for more!",
        "Solo  •  4×5 grid",
    ),
    "imposter": (
        "🕵️ Imposter",
        "Social deduction party game — everyone gets a secret word except one Imposter!",
        "1. Run `/imposter` and have 3–8 players click **Join**, then host clicks **Start**.\n"
        "2. Everyone clicks **Reveal My Word** (only you see it).\n"
        "3. Talk in chat to spot who doesn't know the word, then vote them out with the dropdown!",
        "3–8 Players  •  90s voting",
    ),
    "blackjack": (
        "🃏 Blackjack",
        "Beat Evermore (the Dealer) by getting as close to 21 as possible without busting!",
        "1. Run `/blackjack` (set `multiplayer: True` for up to 4 players!).\n"
        "2. Click **🃏 Hit** to draw another card, or **🛑 Stand** to hold.\n"
        "3. Dealer draws to 17. Closest to 21 without going over wins!",
        "Solo or Multiplayer (up to 4)  •  30s per turn",
    ),
}


# ---------------------------------------------------------------------------
# 6. Blackjack
# ---------------------------------------------------------------------------

BJ_RANKS = ["A", "2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K"]
BJ_SUITS = ["S", "H", "D", "C"]


def _hand_value(hand: list[tuple[str, str]]) -> int:
    total = 0
    aces = 0
    for rank, _ in hand:
        if rank == "A":
            total += 11
            aces += 1
        elif rank in ("J", "Q", "K"):
            total += 10
        else:
            total += int(rank)
    while total > 21 and aces:
        total -= 10
        aces -= 1
    return total


class BlackjackView(discord.ui.View):
    """Interactive Blackjack table against Evermore."""

    def __init__(self, player: discord.abc.User) -> None:
        super().__init__(timeout=60)
        self.player = player
        self.deck = [(r, s) for r in BJ_RANKS for s in BJ_SUITS]
        random.shuffle(self.deck)
        self.player_hand = [self.deck.pop(), self.deck.pop()]
        self.dealer_hand = [self.deck.pop(), self.deck.pop()]
        self.finished = False

    def build_embed(self, status: str, color: discord.Color, *, hide_dealer: bool = True) -> discord.Embed:
        p_val = _hand_value(self.player_hand)
        d_val = "?" if hide_dealer else str(_hand_value(self.dealer_hand))
        embed = make_embed("🃏 Blackjack", status, color)
        embed.add_field(name="Your Hand", value=f"**{p_val}**", inline=True)
        embed.add_field(name="Dealer Hand", value=f"**{d_val}**", inline=True)
        embed.set_image(url="attachment://blackjack.png")
        embed.set_thumbnail(url=self.player.display_avatar.url)
        return embed

    def _end(self) -> None:
        self.finished = True
        self.hit_btn.disabled = True
        self.stand_btn.disabled = True
        self.stop()

    @discord.ui.button(label="Hit", emoji="🃏", style=discord.ButtonStyle.primary)
    async def hit_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if interaction.user.id != self.player.id:
            await interaction.response.send_message("Start your own table with `/blackjack`!", ephemeral=True)
            return
        if self.finished:
            return

        self.player_hand.append(self.deck.pop())
        p_val = _hand_value(self.player_hand)
        if p_val > 21:
            self._end()
            table = render_blackjack_table(self.player_hand, self.dealer_hand, hide_dealer=False)
            embed = self.build_embed(f"💥 **Bust!** You went over 21 ({p_val}). Evermore wins!", discord.Color.red(), hide_dealer=False)
            await interaction.response.edit_message(embed=embed, view=self, attachments=[table])
            return

        if p_val == 21:
            await self._resolve_stand(interaction)
            return

        table = render_blackjack_table(self.player_hand, self.dealer_hand, hide_dealer=True)
        embed = self.build_embed("Hit or Stand?", discord.Color.blurple(), hide_dealer=True)
        await interaction.response.edit_message(embed=embed, view=self, attachments=[table])

    @discord.ui.button(label="Stand", emoji="🛑", style=discord.ButtonStyle.secondary)
    async def stand_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if interaction.user.id != self.player.id:
            await interaction.response.send_message("Start your own table with `/blackjack`!", ephemeral=True)
            return
        if self.finished:
            return
        await self._resolve_stand(interaction)

    async def _resolve_stand(self, interaction: discord.Interaction) -> None:
        self._end()
        while _hand_value(self.dealer_hand) < 17:
            self.dealer_hand.append(self.deck.pop())

        p_val = _hand_value(self.player_hand)
        d_val = _hand_value(self.dealer_hand)
        if d_val > 21 or p_val > d_val:
            status, color = f"🏆 **You Win!** ({p_val} vs {d_val})", discord.Color.green()
        elif p_val == d_val:
            status, color = f"🤝 **Push (Tie)!** Both have {p_val}.", discord.Color.gold()
        else:
            status, color = f"🤖 **Evermore Wins!** ({d_val} vs {p_val})", discord.Color.red()

        table = render_blackjack_table(self.player_hand, self.dealer_hand, hide_dealer=False)
        embed = self.build_embed(status, color, hide_dealer=False)
        await interaction.response.edit_message(embed=embed, view=self, attachments=[table])


BJ_TURN_TIMEOUT = 30


class MultiplayerBlackjackView(discord.ui.View):
    """Turn-based multiplayer Blackjack table (up to 4 players vs Evermore Dealer)."""

    def __init__(self, players: list[discord.Member]) -> None:
        super().__init__(timeout=None)
        self.players = players
        self.deck = [(r, s) for r in BJ_RANKS for s in BJ_SUITS]
        random.shuffle(self.deck)
        self.hands: list[list[tuple[str, str]]] = [[self.deck.pop(), self.deck.pop()] for _ in players]
        self.dealer_hand = [self.deck.pop(), self.deck.pop()]
        self.turn_idx = 0
        self.finished = False
        self.message: discord.Message | None = None
        self._timer_task: asyncio.Task | None = None
        self._advance_natural_21()

    def _advance_natural_21(self) -> None:
        while self.turn_idx < len(self.players) and _hand_value(self.hands[self.turn_idx]) == 21:
            self.turn_idx += 1

    def _entries(self) -> list[tuple[str, list[tuple[str, str]]]]:
        return [(p.display_name, h) for p, h in zip(self.players, self.hands)]

    def build_table_embed(self, status: str, color: discord.Color, *, hide_dealer: bool = True) -> discord.Embed:
        embed = make_embed("🃏 Multiplayer Blackjack", status, color)
        for idx, (p, hand) in enumerate(zip(self.players, self.hands)):
            val = _hand_value(hand)
            tag = "🎯 " if (not self.finished and idx == self.turn_idx) else ""
            state = " (Bust)" if val > 21 else (" (21!)" if val == 21 and len(hand) == 2 else "")
            embed.add_field(name=f"{tag}{p.display_name}", value=f"**{val}**{state}", inline=True)
        d_val = "?" if hide_dealer else str(_hand_value(self.dealer_hand))
        embed.add_field(name="Dealer (Evermore)", value=f"**{d_val}**", inline=True)
        embed.set_image(url="attachment://blackjack.png")
        if not self.finished and self.turn_idx < len(self.players):
            embed.set_thumbnail(url=self.players[self.turn_idx].display_avatar.url)
        return embed

    def reset_timer(self) -> None:
        if self._timer_task and not self._timer_task.done():
            self._timer_task.cancel()
        if not self.finished:
            self._timer_task = asyncio.create_task(self._turn_timeout())

    async def _turn_timeout(self) -> None:
        await asyncio.sleep(BJ_TURN_TIMEOUT)
        if self.finished or not self.message:
            return
        self.turn_idx += 1
        self._advance_natural_21()
        if self.turn_idx >= len(self.players):
            await self._finish_table(edit_msg=self.message)
        else:
            self.reset_timer()
            table = render_multiplayer_blackjack_table(self._entries(), self.dealer_hand, True, self.turn_idx)
            cur = self.players[self.turn_idx]
            deadline = discord.utils.format_dt(discord.utils.utcnow() + timedelta(seconds=BJ_TURN_TIMEOUT), style="R")
            embed = self.build_table_embed(f"🎯 Turn: {cur.mention}  •  ⏱️ {deadline}", discord.Color.blurple())
            try:
                await self.message.edit(embed=embed, view=self, attachments=[table])
            except discord.HTTPException:
                pass

    async def _finish_table(self, interaction: discord.Interaction | None = None, edit_msg: discord.Message | None = None) -> None:
        self.finished = True
        if self._timer_task and not self._timer_task.done():
            self._timer_task.cancel()
        self.hit_btn.disabled = True
        self.stand_btn.disabled = True
        self.stop()

        while _hand_value(self.dealer_hand) < 17:
            self.dealer_hand.append(self.deck.pop())

        d_val = _hand_value(self.dealer_hand)
        results = []
        for p, hand in zip(self.players, self.hands):
            p_val = _hand_value(hand)
            if p_val > 21:
                res = f"💥 Bust ({p_val})"
            elif len(hand) == 2 and p_val == 21 and not (len(self.dealer_hand) == 2 and d_val == 21):
                res = "🎉 **Blackjack!**"
            elif d_val > 21 or p_val > d_val:
                res = f"🏆 **Won** ({p_val} vs {d_val})"
            elif p_val == d_val:
                res = f"🤝 Push ({p_val})"
            else:
                res = f"❌ Lost ({p_val} vs {d_val})"
            results.append(f"• {p.mention} — {res}")

        table = render_multiplayer_blackjack_table(self._entries(), self.dealer_hand, hide_dealer=False, active_idx=None)
        embed = self.build_table_embed("**Final Results:**\n" + "\n".join(results), discord.Color.gold(), hide_dealer=False)
        if interaction:
            await interaction.response.edit_message(embed=embed, view=self, attachments=[table])
        elif edit_msg:
            try:
                await edit_msg.edit(embed=embed, view=self, attachments=[table])
            except discord.HTTPException:
                pass

    @discord.ui.button(label="Hit", emoji="🃏", style=discord.ButtonStyle.primary)
    async def hit_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if self.finished:
            return
        cur = self.players[self.turn_idx]
        if interaction.user.id != cur.id:
            await interaction.response.send_message(f"It's {cur.mention}'s turn!", ephemeral=True)
            return

        self.hands[self.turn_idx].append(self.deck.pop())
        if _hand_value(self.hands[self.turn_idx]) >= 21:
            self.turn_idx += 1
            self._advance_natural_21()
            if self.turn_idx >= len(self.players):
                await self._finish_table(interaction=interaction)
                return

        self.reset_timer()
        cur = self.players[self.turn_idx]
        deadline = discord.utils.format_dt(discord.utils.utcnow() + timedelta(seconds=BJ_TURN_TIMEOUT), style="R")
        table = render_multiplayer_blackjack_table(self._entries(), self.dealer_hand, True, self.turn_idx)
        embed = self.build_table_embed(f"🎯 Turn: {cur.mention}  •  ⏱️ {deadline}", discord.Color.blurple())
        await interaction.response.edit_message(embed=embed, view=self, attachments=[table])

    @discord.ui.button(label="Stand", emoji="🛑", style=discord.ButtonStyle.secondary)
    async def stand_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if self.finished:
            return
        cur = self.players[self.turn_idx]
        if interaction.user.id != cur.id:
            await interaction.response.send_message(f"It's {cur.mention}'s turn!", ephemeral=True)
            return

        self.turn_idx += 1
        self._advance_natural_21()
        if self.turn_idx >= len(self.players):
            await self._finish_table(interaction=interaction)
            return

        self.reset_timer()
        cur = self.players[self.turn_idx]
        deadline = discord.utils.format_dt(discord.utils.utcnow() + timedelta(seconds=BJ_TURN_TIMEOUT), style="R")
        table = render_multiplayer_blackjack_table(self._entries(), self.dealer_hand, True, self.turn_idx)
        embed = self.build_table_embed(f"🎯 Turn: {cur.mention}  •  ⏱️ {deadline}", discord.Color.blurple())
        await interaction.response.edit_message(embed=embed, view=self, attachments=[table])


class BlackjackLobbyView(discord.ui.View):
    """Lobby for up to 4 players to join a Blackjack table."""

    def __init__(self, host: discord.Member) -> None:
        super().__init__(timeout=120)
        self.host = host
        self.players: list[discord.Member] = [host]

    def lobby_embed(self) -> discord.Embed:
        names = "\n".join(f"• {p.mention}" for p in self.players)
        return make_embed(
            "🃏 Blackjack Table — Lobby",
            f"Host: {self.host.mention}\n**Players ({len(self.players)}/4):**\n{names}\n\n"
            "Click **Join Table** (up to 4 players), then host clicks **Deal Cards**!",
            discord.Color.blurple(),
        )

    @discord.ui.button(label="Join Table", emoji="🪑", style=discord.ButtonStyle.success)
    async def join_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        assert isinstance(interaction.user, discord.Member)
        if interaction.user in self.players:
            await interaction.response.send_message("You're already seated at the table!", ephemeral=True)
            return
        if len(self.players) >= 4:
            await interaction.response.send_message("Table is full (4/4)!", ephemeral=True)
            return
        self.players.append(interaction.user)
        await interaction.response.edit_message(embed=self.lobby_embed(), view=self)

    @discord.ui.button(label="Deal Cards", emoji="🃏", style=discord.ButtonStyle.primary)
    async def start_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if interaction.user.id != self.host.id:
            await interaction.response.send_message("Only the host can deal the cards!", ephemeral=True)
            return

        self.stop()
        view = MultiplayerBlackjackView(self.players)
        if view.turn_idx >= len(view.players):
            await view._finish_table(interaction=interaction)
            return

        cur = view.players[view.turn_idx]
        deadline = discord.utils.format_dt(discord.utils.utcnow() + timedelta(seconds=BJ_TURN_TIMEOUT), style="R")
        table = render_multiplayer_blackjack_table(view._entries(), view.dealer_hand, True, view.turn_idx)
        embed = view.build_table_embed(f"🎯 Turn: {cur.mention}  •  ⏱️ {deadline}", discord.Color.blurple())
        await interaction.response.edit_message(embed=embed, view=view, attachments=[table])
        view.message = await interaction.original_response()
        view.reset_timer()


class Games(commands.Cog):
    """Party & strategy games: Wordle, Trivia, Checkers, Mines, Imposter."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @app_commands.command(name="gameinfo", description="Learn what a game is and how to play it.")
    @app_commands.describe(game="Pick a game to view its rules and how to play")
    @app_commands.choices(
        game=[
            app_commands.Choice(name="Rock Paper Scissors (/rps)", value="rps"),
            app_commands.Choice(name="Tic-Tac-Toe (/ttt)", value="ttt"),
            app_commands.Choice(name="Connect Four (/c4)", value="c4"),
            app_commands.Choice(name="Quick-Draw Duel (/duel)", value="duel"),
            app_commands.Choice(name="Wordle (/wordle)", value="wordle"),
            app_commands.Choice(name="Trivia Race (/trivia)", value="trivia"),
            app_commands.Choice(name="Checkers (/checkers)", value="checkers"),
            app_commands.Choice(name="Mines (/mines)", value="mines"),
            app_commands.Choice(name="Imposter (/imposter)", value="imposter"),
            app_commands.Choice(name="Blackjack (/blackjack)", value="blackjack"),
        ]
    )
    async def game_info(self, interaction: discord.Interaction, game: app_commands.Choice[str]) -> None:
        title, overview, how_to, meta = GAME_GUIDES[game.value]
        embed = make_embed(title, overview, discord.Color.purple())
        embed.add_field(name="📖 How to Play", value=how_to, inline=False)
        embed.add_field(name="⚙️ Mode & Timer", value=meta, inline=False)
        embed.set_footer(text=f"Requested by {interaction.user.name}", icon_url=interaction.user.display_avatar.url)
        embed.timestamp = discord.utils.utcnow()
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="wordle", description="Play a visual 5-letter Wordle puzzle.")
    async def wordle(self, interaction: discord.Interaction) -> None:
        view = WordleView(interaction.user.id)
        board_file = render_wordle_board(view.guesses)
        embed = make_embed(
            "🟨 Wordle",
            f"Player: {interaction.user.mention}\nGuess the 5-letter word in **6 tries**!",
            discord.Color.blurple(),
        )
        embed.set_image(url="attachment://wordle.png")
        embed.set_thumbnail(url=interaction.user.display_avatar.url)
        await interaction.response.send_message(embed=embed, view=view, file=board_file)

    @app_commands.command(name="trivia", description="Start a multiplayer timed Trivia race.")
    @app_commands.describe(rounds="Number of questions (1-10, default 5)")
    @app_commands.guild_only()
    async def trivia(self, interaction: discord.Interaction, rounds: app_commands.Range[int, 1, 10] = 5) -> None:
        questions = random.sample(TRIVIA_BANK, min(rounds, len(TRIVIA_BANK)))
        scores: dict[int, int] = {}
        await interaction.response.send_message(
            embed=make_embed("🧠 Trivia Race Starting!", f"**{len(questions)} rounds** • **15s** per question. Get ready!", discord.Color.gold())
        )
        await asyncio.sleep(2)

        for idx, (q, opts, correct) in enumerate(questions, start=1):
            view = TriviaRoundView(opts, correct)
            embed = make_embed(f"🧠 Question {idx}/{len(questions)}", f"**{q}**\n\n⏱️ 15 seconds!", discord.Color.blurple())
            msg = await interaction.followup.send(embed=embed, view=view, wait=True)
            await view.wait()
            for item in view.children:
                if isinstance(item, discord.ui.Button):
                    item.disabled = True
            if view.winner:
                scores[view.winner.id] = scores.get(view.winner.id, 0) + 1
                res_embed = make_embed(
                    f"🧠 Question {idx} — Answered!",
                    f"🏆 {view.winner.mention} scored! Answer: **{opts[correct]}**",
                    discord.Color.green(),
                )
            else:
                res_embed = make_embed(
                    f"🧠 Question {idx} — Time's Up!",
                    f"Nobody got it in time. Answer: **{opts[correct]}**",
                    discord.Color.dark_grey(),
                )
            await msg.edit(embed=res_embed, view=view)
            await asyncio.sleep(1.5)

        if scores:
            board = "\n".join(
                f"**#{i}** <@{uid}> — **{pts}** pts"
                for i, (uid, pts) in enumerate(sorted(scores.items(), key=lambda x: x[1], reverse=True), start=1)
            )
        else:
            board = "No points scored!"
        await interaction.followup.send(embed=make_embed("🏆 Trivia Final Standings", board, discord.Color.gold()))

    @app_commands.command(name="checkers", description="Play Checkers against a member or Evermore.")
    @app_commands.describe(opponent="Optional member to challenge (leave empty to play vs Evermore)")
    @app_commands.guild_only()
    async def checkers(self, interaction: discord.Interaction, opponent: discord.Member | None = None) -> None:
        if opponent and (opponent.bot or opponent.id == interaction.user.id):
            await interaction.response.send_message("Challenge another human member, or leave opponent empty to play vs Evermore!", ephemeral=True)
            return

        assert isinstance(interaction.user, discord.Member)
        vs_bot = opponent is None
        p2 = opponent or self.bot.user
        assert p2 is not None
        view = CheckersView(interaction.user, p2, vs_bot=vs_bot)
        board_file = render_checkers_board(view.board)
        embed = view.build_turn_embed()
        await interaction.response.send_message(embed=embed, view=view, file=board_file)
        view.message = await interaction.original_response()
        view.reset_timer()

    @app_commands.command(name="mines", description="Play interactive Minesweeper and cash out your multiplier.")
    @app_commands.describe(mines_count="Number of mines (1-10, default 4)")
    async def mines(self, interaction: discord.Interaction, mines_count: app_commands.Range[int, 1, 10] = 4) -> None:
        assert isinstance(interaction.user, discord.Member)
        view = MinesView(interaction.user, mines_count)
        await interaction.response.send_message(embed=view.build_embed(), view=view)

    @app_commands.command(name="imposter", description="Start a multiplayer Imposter party game (3-8 players).")
    @app_commands.guild_only()
    async def imposter(self, interaction: discord.Interaction) -> None:
        assert isinstance(interaction.user, discord.Member)
        view = ImposterLobbyView(interaction.user)
        await interaction.response.send_message(embed=view._lobby_embed(), view=view)

    @app_commands.command(name="blackjack", description="Play Blackjack solo or with up to 4 players against Evermore.")
    @app_commands.describe(multiplayer="Set True to open a multiplayer table (up to 4 players)")
    async def blackjack(self, interaction: discord.Interaction, multiplayer: bool = False) -> None:
        if multiplayer and interaction.guild and isinstance(interaction.user, discord.Member):
            lobby = BlackjackLobbyView(interaction.user)
            await interaction.response.send_message(embed=lobby.lobby_embed(), view=lobby)
            return

        view = BlackjackView(interaction.user)
        p_val = _hand_value(view.player_hand)
        if p_val == 21:
            view._end()
            table = render_blackjack_table(view.player_hand, view.dealer_hand, hide_dealer=False)
            embed = view.build_embed("🎉 **BLACKJACK!** Natural 21 — you win!", discord.Color.green(), hide_dealer=False)
            await interaction.response.send_message(embed=embed, view=view, file=table)
            return

        table = render_blackjack_table(view.player_hand, view.dealer_hand, hide_dealer=True)
        embed = view.build_embed("Hit or Stand?", discord.Color.blurple(), hide_dealer=True)
        await interaction.response.send_message(embed=embed, view=view, file=table)

    @commands.command(name="gameinfo", aliases=["gi"])
    async def prefix_info(self, ctx: commands.Context, game: str) -> None:
        key = game.lower().strip()
        if key not in GAME_GUIDES:
            valid = ", ".join(f"`{k}`" for k in GAME_GUIDES)
            await ctx.reply(f"Unknown game. Available: {valid}", delete_after=10)
            return
        title, overview, how_to, meta = GAME_GUIDES[key]
        embed = make_embed(title, overview, discord.Color.purple())
        embed.add_field(name="📖 How to Play", value=how_to, inline=False)
        embed.add_field(name="⚙️ Mode & Timer", value=meta, inline=False)
        await ctx.reply(embed=embed, mention_author=False)

    @commands.command(name="wordle")
    async def prefix_wordle(self, ctx: commands.Context) -> None:
        view = WordleView(ctx.author.id)
        embed = make_embed("🟨 Wordle", f"Player: {ctx.author.mention}\nGuess the 5-letter word in **6 tries**!", discord.Color.blurple())
        embed.set_image(url="attachment://wordle.png")
        embed.set_thumbnail(url=ctx.author.display_avatar.url)
        await ctx.reply(embed=embed, view=view, file=render_wordle_board(view.guesses), mention_author=False)

    @commands.command(name="checkers")
    @commands.guild_only()
    async def prefix_checkers(self, ctx: commands.Context, opponent: discord.Member | None = None) -> None:
        if not isinstance(ctx.author, discord.Member):
            return
        if opponent and (opponent.bot or opponent.id == ctx.author.id):
            await ctx.reply("Challenge another human member, or omit opponent to play vs Evermore!", delete_after=6)
            return
        p2 = opponent or self.bot.user
        assert p2 is not None
        view = CheckersView(ctx.author, p2, vs_bot=(opponent is None))
        msg = await ctx.reply(embed=view.build_turn_embed(), view=view, file=render_checkers_board(view.board), mention_author=False)
        view.message = msg
        view.reset_timer()

    @commands.command(name="mines")
    async def prefix_mines(self, ctx: commands.Context, mines_count: commands.Range[int, 1, 10] = 4) -> None:
        if not isinstance(ctx.author, discord.Member):
            return
        view = MinesView(ctx.author, mines_count)
        await ctx.reply(embed=view.build_embed(), view=view, mention_author=False)

    @commands.command(name="imposter")
    @commands.guild_only()
    async def prefix_imposter(self, ctx: commands.Context) -> None:
        if not isinstance(ctx.author, discord.Member):
            return
        view = ImposterLobbyView(ctx.author)
        await ctx.reply(embed=view._lobby_embed(), view=view, mention_author=False)

    @commands.command(name="blackjack", aliases=["bj"])
    async def prefix_blackjack(self, ctx: commands.Context, mode: str = "") -> None:
        if mode.lower() in ("multi", "multiplayer", "mp") and ctx.guild and isinstance(ctx.author, discord.Member):
            lobby = BlackjackLobbyView(ctx.author)
            await ctx.reply(embed=lobby.lobby_embed(), view=lobby, mention_author=False)
            return
        view = BlackjackView(ctx.author)
        if _hand_value(view.player_hand) == 21:
            view._end()
            table = render_blackjack_table(view.player_hand, view.dealer_hand, hide_dealer=False)
            await ctx.reply(embed=view.build_embed("🎉 **BLACKJACK!** Natural 21 — you win!", discord.Color.green(), hide_dealer=False), view=view, file=table, mention_author=False)
            return
        table = render_blackjack_table(view.player_hand, view.dealer_hand, hide_dealer=True)
        await ctx.reply(embed=view.build_embed("Hit or Stand?", discord.Color.blurple(), hide_dealer=True), view=view, file=table, mention_author=False)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Games(bot))
