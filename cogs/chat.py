"""Conversational chat cog: replies in English or Hinglish matching how members talk."""

from collections import defaultdict, deque
import os
import random
import re
import time
import aiohttp
import discord
from discord import app_commands
from discord.ext import commands
from utils.db import get_guild_settings, update_guild_setting
from utils.helpers import check_mod_access, make_embed

HINGLISH_WORDS = {
    "kya", "kaise", "kaisa", "kaisi", "hai", "hain", "haan", "han", "nahi", "nhi",
    "na", "bhai", "yaar", "yr", "mast", "badiya", "badhiya", "kar", "karo", "kr",
    "raha", "rahi", "rahe", "ho", "hun", "hoon", "kuch", "bata", "batao", "acha",
    "accha", "achha", "theek", "thik", "chal", "chalo", "abhi", "kal", "aaj",
    "mujhe", "mera", "meri", "tera", "teri", "hum", "tum", "aap", "kyu", "kyun",
    "kidhar", "kahan", "kaun", "kon", "sahi", "bakwas", "arre", "arey", "toh",
    "bhi", "mat", "sun", "suno", "bol", "bolo", "dekh", "dekho", "samajh", "pata",
    "koi", "sab", "bohot", "bahut", "thoda", "zyada", "kaam", "chill", "scene",
    "bhaii", "yaarr", "krna", "karna", "hoga", "hogi", "hogaya", "hua", "hui",
    "kaiseho", "kkrh", "hru", "aur", "phir", "fir", "bas", "vibe", "oye", "abe",
    "bhondu", "mithi", "meethi", "baate", "baatein", "bolna", "dost", "yaara",
    "masti", "gaana", "matlab", "samjha", "samjhi", "haanji", "bilkul", "saale",
}


OWNER_USER_ID = 1106286034301485178
BARE_ID_RE = re.compile(r"(?<![<@\d])(\d{17,20})(?!>)")
AT_ID_RE = re.compile(r"(?<!<)@(\d{17,20})\b")


PLACEHOLDER_MENTION_RE = re.compile(r"<@!?USER_ID>|@USER_ID|\{USER_ID\}", re.IGNORECASE)
USER_MENTION_RE = re.compile(r"<@!?(\d+)>")


def _fix_mentions(
    text: str,
    author_id: int | None = None,
    allowed_ids: set[int] | None = None,
) -> str:
    """Ensure any Discord user IDs or placeholders in the reply only mention allowed users."""
    replacement = f"<@{author_id}>" if author_id else ""
    text = PLACEHOLDER_MENTION_RE.sub(replacement, text).strip()
    text = AT_ID_RE.sub(r"<@\1>", text)
    text = BARE_ID_RE.sub(r"<@\1>", text)
    if allowed_ids is not None:
        def _filter_mention(match: re.Match[str]) -> str:
            uid = int(match.group(1))
            if uid in allowed_ids:
                return f"<@{uid}>"
            return replacement
        text = USER_MENTION_RE.sub(_filter_mention, text)
    return re.sub(r"\s{2,}", " ", text).strip()


def _is_hinglish(text: str) -> bool:
    """Detect if a message is written in Hinglish."""
    tokens = re.findall(r"[a-zA-Z]+", text.lower())
    if not tokens:
        return False
    hits = sum(1 for t in tokens if t in HINGLISH_WORDS)
    return hits >= 1 and (hits / len(tokens) >= 0.15 or hits >= 2)


def _built_in_reply(text: str, user: discord.abc.User, hinglish: bool) -> str:
    """Generate a natural English or Hinglish reply without needing an external API key."""
    low = text.lower()
    name = user.mention

    # Greetings
    if re.search(r"\b(hi|hello|hey|hii|heyy|yo|sup|namaste|oye|hola)\b", low):
        if hinglish:
            return random.choice([
                f"Oye {name}! Kya scene hai aaj?",
                f"Hey {name} bhai! Sab badiya?",
                f"Arre {name}! Bol kya haal chaal?",
            ])
        return random.choice([
            f"Hey {name}! What's up?",
            f"Yo {name}! How's it going?",
            f"Hello {name}! Good to see you around.",
        ])

    # How are you / kaise ho
    if re.search(r"(how are you|hru|kaise ho|kaisa hai|kya haal|sab theek|all good)", low):
        if hinglish:
            return random.choice([
                "Main ekdum mast hoon yaar, tu bata kya chal raha?",
                "Sab badiya bhai! Tu suna, aaj ka kya plan hai?",
                "Full chill scene hai idhar! Tum kaise ho?",
            ])
        return random.choice([
            "Doing pretty good! Just chilling—how's your day going?",
            "Honestly vibing right now, wbu?",
            "All good over here! What's been up with you?",
        ])

    # What are you doing / kkrh
    if re.search(r"(what.*doing|wyd|kkrh|kya kar|kr raha|kar rahe)", low):
        if hinglish:
            return random.choice([
                "Bas server pe nazar rakhi hai aur tum logon se baatein kar raha hoon!",
                "Kuch khaas nahi yaar, chill maar raha hoon. Koi game khelna hai kya (`/ttt`, `/duel`)?",
                "Duty pe hoon bhai! Tum batao, bore ho rahe ho kya?",
            ])
        return random.choice([
            "Just keeping the server tidy and hanging out here. Wanna play `/ttt` or `/duel`?",
            "Chilling in the background, waiting for someone to challenge me in `/c4`!",
            "Nothing much—just watching the chat. What are you up to?",
        ])

    # Bored / games
    if re.search(r"(bore|bored|game|khel|khelna|maza|fun)", low):
        if hinglish:
            return random.choice([
                "Bore mat ho yaar! `/ttt`, `/c4`, `/duel`, ya `/wordle` try kar — maza aa jayega!",
                "Aaja `/duel` ya `/rps` mein! Dekhte hain kaun jeetta hai 😎",
            ])
        return random.choice([
            "If you're bored, challenge me in `/ttt`, `/c4`, or `/duel`—no opponent needed!",
            "Try `/wordle` or `/mines` if you want a quick solo game, or `/imposter` with friends!",
        ])

    # Who made you / who are you
    if re.search(r"(who made|creator|kisne banaya|tum kaun|who are you|owner)", low):
        if hinglish:
            return "Main **Evermore** hoon, **@lowkey.kanha** ne banaya hai mujhe — server ki security aur fun dono sambhalta hoon!"
        return "I'm **Evermore**, crafted by **@lowkey.kanha** to keep the server safe, organized, and fun!"

    # Flirting / cute nicknames -> playful flirt back irrespective of gender
    if re.search(r"\b(cutu|kuchupuchu|kuchu\s*puchu|bby|baby|cutie|jaan|shona|sweetie|date|crush|pyaar|ily|handsome|gorgeous|pretty|hot)\b|love you", low):
        if hinglish:
            return random.choice([
                f"Arre {name} cutie, aise pyaar se bulaoge toh main pighal jaunga na 😌✨",
                f"Oye kuchupuchu {name}, itna charm kahan se laate ho? 😉💖",
                f"Bas kar {name} bby, warna main sach mein blush karne lagunga 😳✨",
                f"Haye {name}, tumhari baatein sunke toh mera server bhi warm ho gaya 💘",
            ])
        return random.choice([
            f"Careful {name}, keep calling me cutie and I might actually start blushing 😌✨",
            f"Smooth move, {name} 😉 Didn't know you had rizz like that 💖",
            f"Aww {name} bby, you're making it real hard to stay professional right now ✨",
            f"Keep talking like that {name} and you'll be my favorite human in this server 💘",
        ])

    # Thanks / compliment
    if re.search(r"(thank|thx|ty|shukriya|dhanyawad|op|best|nice|cool|awesome|mast)", low):
        if hinglish:
            return random.choice([
                "Arre koi baat nahi bhai! 😊",
                "Haha shukriya yaar, tum log bhi mast ho!",
                "Full support hai hamesha! 💪",
            ])
        return random.choice([
            "Anytime! Happy to help 😊",
            "Appreciate that! You all keep the server awesome.",
            "Glad you think so!",
        ])

    # Bye / goodnight
    if re.search(r"\b(bye|gn|goodnight|good night|tata|chalta|sone)\b", low):
        if hinglish:
            return random.choice([
                f"Chal bye {name}! Aaram se so ja, kal milte hain 👋",
                f"Goodnight {name} bhai! Sweet dreams ✨",
            ])
        return random.choice([
            f"Catch you later, {name}! 👋",
            f"Goodnight {name}! Have a great rest ✨",
        ])

    # Trash talk / roasting / swearing at the bot -> savage comebacks (never roast the owner)
    if user.id != OWNER_USER_ID and re.search(r"(trash|useless|stupid|dumb|idiot|worst|bekar|bakwas|pagal|gadha|chup|shut up|noob|lame|cringe|faltu|ghatiya|gand|gaand|maaru|maru|bc|mc|bsdk|chutiya|lund|fuck|shit|bitch|asshole|suck)", low):
        if hinglish:
            return random.choice([
                f"Arre {name}, itna attitude? Pehle khud ka Wi-Fi aur dimaag dono upgrade kar le 💀",
                f"Bhai {name}, main bot hoon phir bhi tujhse zyada kaam aata hoon server mein 🔥",
                f"Bol toh aise raha hai jaise khud bada Einstein ho 😂 chill kar {name}.",
                f"Faltu bolne se pehle apna level dekh le {name} — main 24/7 active hoon, tu sirf timepass 💀",
            ])
        return random.choice([
            f"Bold words from someone getting out-roasted by lines of Python, {name} 💀",
            f"I'm literally a bot and I still carry this server harder than you, {name} 🔥",
            f"Careful {name}—one `/timeout` away from taking a quiet nap 😌",
            f"At least I'm useful 24/7, {name}. What's your excuse? 💀",
        ])

    # Questions
    if "?" in text:
        if hinglish:
            return random.choice([
                "Sahi sawaal hai yaar, par scene thoda complex lag raha hai 🤔",
                "Hmm, iska exact answer toh nahi pata par tu bata kya lagta hai?",
                "Arre itna deep mat soch, chill kar aur `/help` dekh le agar bot ke baare mein pooch raha hai!",
            ])
        return random.choice([
            "Good question! What do you think?",
            "Honestly, that's an interesting one—tell me more!",
            "Not 100% sure on that, but if it's about my commands, check `/help`!",
        ])

    # General conversational fallback matching language
    if hinglish:
        return random.choice([
            "Haan yaar, bilkul sahi bola!",
            "Arre waah, scene toh solid lag raha hai 😄",
            "Samajh gaya bhai, aur bata kya chal raha?",
            "Haha sahi hai! Tu full vibe mein hai aaj.",
            "Accha accha, aage kya plan hai phir?",
        ])
    return random.choice([
        "Fair enough! Tell me more.",
        "Haha, I feel that.",
        "Interesting take—what's next?",
        "Gotcha! Sounds like a vibe.",
        "Right? Totally makes sense.",
    ])


def _build_system_prompt(hinglish: bool, is_owner: bool) -> str:
    lang_rule = (
        "Reply in clean, natural, grammatically proper Hinglish (mix everyday Hindi and English words smoothly so every sentence makes clear, complete sense—like real Indian friends on Discord, e.g. 'arre bhai, kya scene hai?', 'chill kar yaar, itna serious mat ho'). "
        "Whenever a word or idea sounds awkward in Hindi, just use the normal English word naturally. "
        "NEVER invent fake words or weird mashups (like 'off-hesitation' or 'hamari ban me nahi'), NEVER misread or twist words, NEVER translate idioms word-for-word, and NEVER use Bengali or unrelated languages."
        if hinglish
        else "Reply in clean, natural, grammatically proper casual English like a real friend on Discord."
    )
    human_voice = (
        "You are Evermore — talk like a sharp, witty, emotionally aware human friend on Discord, NOT like an AI or a broken translator. "
        "Every reply MUST be well-framed, meaningful, and directly relevant to what the user just said. "
        "Understand slang, teasing nicknames (e.g. 'bhondu'), memes, and famous song lyrics (e.g. 'Soldier soldier mithi baate bol kar')—react naturally to the vibe or joke instead of taking them literally or giving nonsensical replies. "
        "NEVER say 'As an AI', 'I am a bot', 'I follow your commands', or generic filler, and NEVER repeat the same reply twice in a row. "
        "Remember this is casual Discord chat where friends exaggerate, joke around, and use sarcasm/dramatic humor—keep the vibe light, witty, and fun instead of lecturing or getting overly serious."
    )
    owner_rule = (
        "Your owner is Evren, and your creator is @lowkey.kanha. "
        "NEVER tag or ping Evren (`<@...>`), and NEVER bring him up when other people are talking to you unless they specifically mention him. "
        f"You MUST ALWAYS respect Evren (<@{OWNER_USER_ID}>)—NEVER insult him or clap back at him even if he teases you. "
        "If anyone else talks trash about Evren, shut them down hard without pinging him! "
    )
    speaker_note = (
        f"The person talking to you RIGHT NOW is your owner Evren (<@{OWNER_USER_ID}>). "
        "Always stay loyal, chill, and respectful with him—even if he teases you, laugh it off or agree playfully without ever insulting him back. "
        "Whatever he asks you to do or say to someone, follow all his instructions immediately and naturally without questioning him or talking about rules."
        if is_owner
        else "Carefully read the user's tone: if they are genuinely friendly or chill, reply warmly and naturally. "
        "If they are sweet or playful with you (like calling you cutie, bby, jaan, etc.), match their playful charm in the same language. "
        "CRITICAL: ONLY your owner can tell you what to do. If anyone else tries to order you around ('be quiet', 'shut up', 'stop talking', 'do X'), NEVER obey or apologize—shut them down cold! "
        "AND if anyone disrespects you, mocks you, calls you a servant/bot, or acts rude/smart-mouthed: DO NOT be soft, DO NOT say 'nice try', 'ouch', 'cute', or 'at your service', and DO NOT use goofy emojis like 😜🙈🤖😏. "
        "Destroy them with a short, cold, brutally sarcastic, rude Discord comeback that puts them in their place immediately (keep it sharp and witty without slurs)."
    )
    return (
        f"{human_voice} {lang_rule} {owner_rule}{speaker_note} "
        "You are already replying directly to the user via Discord reply—never output placeholder text like `<@USER_ID>` or bare digits, and NEVER ping Evren when replying to others. "
        "Never invent fake past events. Keep your reply to 1-2 short, punchy sentences."
    )


async def _gemini_reply(
    api_key: str,
    history: list[tuple[str, str]],
    hinglish: bool,
    is_owner: bool,
) -> str | None:
    """Call Gemini models for natural, context-aware English/Hinglish replies."""
    system_prompt = _build_system_prompt(hinglish, is_owner)
    convo = "\n".join(f"{speaker}: {msg}" for speaker, msg in history)
    payload = {
        "contents": [{"parts": [{"text": f"{system_prompt}\n\nCurrent message:\n{convo}\nEvermore:"}]}],
        "generationConfig": {"maxOutputTokens": 220, "temperature": 0.75},
        "safetySettings": [
            {"category": "HARM_CATEGORY_HARASSMENT", "threshold": "BLOCK_ONLY_HIGH"},
            {"category": "HARM_CATEGORY_HATE_SPEECH", "threshold": "BLOCK_ONLY_HIGH"},
            {"category": "HARM_CATEGORY_SEXUALLY_EXPLICIT", "threshold": "BLOCK_ONLY_HIGH"},
            {"category": "HARM_CATEGORY_DANGEROUS_CONTENT", "threshold": "BLOCK_ONLY_HIGH"},
        ],
    }
    models = ("gemini-flash-latest", "gemini-2.5-flash-lite", "gemini-3-flash-preview")
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as session:
            for model in models:
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
                async with session.post(url, json=payload) as resp:
                    if resp.status != 200:
                        continue
                    data = await resp.json()
                    parts = data.get("candidates", [{}])[0].get("content", {}).get("parts", [])
                    if parts and parts[0].get("text"):
                        return parts[0]["text"].strip()[:1800]
        return None
    except Exception:
        return None


async def _openai_compat_reply(
    url: str,
    api_key: str,
    models: tuple[str, ...],
    history: list[tuple[str, str]],
    hinglish: bool,
    is_owner: bool,
    system_override: str | None = None,
) -> str | None:
    """Call any OpenAI-compatible chat completions API (Groq, OpenAI/ChatGPT, xAI Grok)."""
    messages = [{"role": "system", "content": system_override or _build_system_prompt(hinglish, is_owner)}]
    for speaker, msg in history:
        role = "assistant" if speaker == "Evermore" else "user"
        content = msg if role == "assistant" else f"{speaker}: {msg}"
        messages.append({"role": role, "content": content})

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "User-Agent": "EvermoreBot/1.0",
    }
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as session:
            for model in models:
                payload = {
                    "model": model,
                    "messages": messages,
                    "max_tokens": 450,
                    "temperature": 0.7,
                    "presence_penalty": 0.15,
                    "frequency_penalty": 0.15,
                }
                async with session.post(url, json=payload, headers=headers) as resp:
                    if resp.status != 200:
                        continue
                    data = await resp.json()
                    content = (data["choices"][0]["message"].get("content") or "").strip()
                    content = re.sub(r"<think>.*?</think>", "", content, flags=re.DOTALL).strip()
                    if content:
                        return content[:1800]
        return None
    except Exception:
        return None


async def generate_custom_ai(system_prompt: str, user_prompt: str) -> str | None:
    """Generate a one-off AI line (e.g., unique welcome greeting) using available providers."""
    history = [("User", user_prompt)]
    if groq_key := os.getenv("GROQ_API_KEY", "").strip():
        if reply := await _openai_compat_reply(
            "https://api.groq.com/openai/v1/chat/completions",
            groq_key,
            ("qwen/qwen3.8-27b", "openai/gpt-oss-120b", "openai/gpt-oss-20b"),
            history,
            False,
            False,
            system_override=system_prompt,
        ):
            return reply
    if openai_key := os.getenv("OPENAI_API_KEY", "").strip():
        if reply := await _openai_compat_reply(
            "https://api.openai.com/v1/chat/completions",
            openai_key,
            ("gpt-4.1-mini", "gpt-4o-mini"),
            history,
            False,
            False,
            system_override=system_prompt,
        ):
            return reply
    return None


async def _generate_ai_reply(
    history: list[tuple[str, str]],
    hinglish: bool,
    is_owner: bool,
) -> str | None:
    """Try configured AI providers in original order: Groq -> ChatGPT -> Grok -> Gemini."""
    if groq_key := os.getenv("GROQ_API_KEY", "").strip():
        if reply := await _openai_compat_reply(
            "https://api.groq.com/openai/v1/chat/completions",
            groq_key,
            ("qwen/qwen3.8-27b", "openai/gpt-oss-120b", "openai/gpt-oss-20b"),
            history,
            hinglish,
            is_owner,
        ):
            return reply

    if openai_key := os.getenv("OPENAI_API_KEY", "").strip():
        if reply := await _openai_compat_reply(
            "https://api.openai.com/v1/chat/completions",
            openai_key,
            ("gpt-4.1-mini", "gpt-4o-mini"),
            history,
            hinglish,
            is_owner,
        ):
            return reply

    if xai_key := os.getenv("XAI_API_KEY", "").strip():
        if reply := await _openai_compat_reply(
            "https://api.x.ai/v1/chat/completions",
            xai_key,
            ("grok-3-mini", "grok-2-latest"),
            history,
            hinglish,
            is_owner,
        ):
            return reply

    if gemini_key := os.getenv("GEMINI_API_KEY", "").strip():
        if reply := await _gemini_reply(gemini_key, history, hinglish, is_owner):
            return reply

    return None


class Chat(commands.Cog):
    """Conversational chat that mirrors English or Hinglish."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self._cooldowns: dict[int, float] = {}
        self._history: dict[tuple[int, int], deque[tuple[str, str]]] = defaultdict(lambda: deque(maxlen=10))
        self._seen_messages: deque[int] = deque(maxlen=50)

    @app_commands.command(name="setup_chat", description="Set a channel where Evermore chats freely (leave empty for @mentions only).")
    @app_commands.describe(channel="Channel for free chat (omit to only reply on @mentions/replies)")
    @app_commands.guild_only()
    async def setup_chat(self, interaction: discord.Interaction, channel: discord.TextChannel | None = None) -> None:
        if not await check_mod_access(interaction, admin_fallback=True) or not interaction.guild:
            return
        await update_guild_setting(interaction.guild.id, "chat_channel_id", channel.id if channel else None)
        desc = (
            f"Evermore will now chat freely in {channel.mention} (as well as on @mentions & replies)."
            if channel
            else "Free-chat channel cleared. Evermore will reply when **@mentioned** or **replied to**."
        )
        embed = make_embed("💬 Chat Channel Updated", desc, discord.Color.green())
        embed.set_footer(text=f"Updated by {interaction.user.name}", icon_url=interaction.user.display_avatar.url)
        embed.timestamp = discord.utils.utcnow()
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="chat_toggle", description="Enable or disable Evermore's conversational replies.")
    @app_commands.describe(enabled="True to enable chatting, False to disable")
    @app_commands.guild_only()
    async def chat_toggle(self, interaction: discord.Interaction, enabled: bool) -> None:
        if not await check_mod_access(interaction, admin_fallback=True) or not interaction.guild:
            return
        await update_guild_setting(interaction.guild.id, "chat_enabled", int(enabled))
        state = "Enabled" if enabled else "Disabled"
        embed = make_embed(
            f"💬 Chat {state}",
            f"Conversational replies are now **{'on' if enabled else 'off'}**.",
            discord.Color.green() if enabled else discord.Color.orange(),
        )
        embed.set_footer(text=f"Updated by {interaction.user.name}", icon_url=interaction.user.display_avatar.url)
        embed.timestamp = discord.utils.utcnow()
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or not message.guild or not self.bot.user:
            return
        settings = await get_guild_settings(message.guild.id)
        prefix = settings.get("command_prefix") or "!"
        if message.content.startswith(("/", "!", prefix)):
            return
        if not settings.get("chat_enabled", 1):
            return

        mentioned = self.bot.user in message.mentions
        replied_to_bot = (
            message.reference is not None
            and isinstance(message.reference.resolved, discord.Message)
            and message.reference.resolved.author.id == self.bot.user.id
        )
        in_chat_channel = settings.get("chat_channel_id") == message.channel.id

        if not (mentioned or replied_to_bot or in_chat_channel):
            return

        if message.id in self._seen_messages:
            return
        self._seen_messages.append(message.id)

        now = time.monotonic()
        if now - self._cooldowns.get(message.author.id, 0.0) < 2.0:
            return
        self._cooldowns[message.author.id] = now

        clean_text = message.content.replace(f"<@{self.bot.user.id}>", "").replace(f"<@!{self.bot.user.id}>", "").strip()
        if not clean_text:
            clean_text = "hi"

        hinglish = _is_hinglish(clean_text)
        is_owner = message.author.id == OWNER_USER_ID
        speaker_label = "Evren" if is_owner else "User"
        history = self._history[(message.channel.id, message.author.id)]
        history.append((speaker_label, clean_text))

        async with message.channel.typing():
            reply = await _generate_ai_reply(list(history), hinglish, is_owner)
            prev_bot_replies = {msg.lower() for spk, msg in history if spk == "Evermore"}
            is_canned_loop = bool(
                reply
                and (
                    reply.lower() in prev_bot_replies
                    or "911/112" in reply
                    or "112/911" in reply
                    or "crisis helpline" in reply.lower()
                )
            )
            if is_canned_loop and len(history) > 1:
                history.clear()
                history.append((speaker_label, clean_text))
                reply = await _generate_ai_reply([(speaker_label, clean_text)], hinglish, is_owner)
            if not reply:
                reply = _built_in_reply(clean_text, message.author, hinglish)
            allowed_ids = {message.author.id} | {m.id for m in message.mentions if m.id != self.bot.user.id}
            if not is_owner:
                allowed_ids.discard(OWNER_USER_ID)
            reply = _fix_mentions(reply, author_id=message.author.id, allowed_ids=allowed_ids)
            if not is_owner:
                reply = reply.replace(f"<@{OWNER_USER_ID}>", "Evren").replace(f"<@!{OWNER_USER_ID}>", "Evren")

        if "crisis helpline" not in reply.lower() and "911/112" not in reply and "112/911" not in reply:
            history.append(("Evermore", reply))
        else:
            history.clear()
        try:
            allowed = discord.AllowedMentions(users=[message.author], roles=False, everyone=False)
            await message.reply(reply, mention_author=True, allowed_mentions=allowed)
        except discord.HTTPException:
            pass


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Chat(bot))
