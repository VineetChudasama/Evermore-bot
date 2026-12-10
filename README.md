# Custom Discord Server Bot (Python)

A modular `discord.py` bot covering server utilities, user profile inspection, moderation, security/auto-mod, and fun/leveling features.

## Features
- **Utilities (`cogs/utility.py`)**: `/avatar`, `/banner`, `/userinfo`, `/serverinfo`, `/ping`, `/poll`
- **Moderation (`cogs/moderation.py`)**: `/kick`, `/ban`, `/unban`, `/timeout`, `/clear`, `/lock`, `/unlock`, `/lockall`, `/unlockall`, `/slowmode`, `/warn`, `/warnings`
- **Security (`cogs/security.py`)**: `/set_mod_role`, `/setup_logs`, `/automod` (anti-spam + invite link filter), deleted/edited message audit logs
- **Fun (`cogs/fun.py`)**: `/rps`, `/ttt`, `/c4`, `/duel`, `/ship`
- **Party & Strategy (`cogs/games.py`)**: `/gameinfo`, `/wordle`, `/trivia`, `/checkers`, `/mines`, `/imposter`, `/blackjack`
- **Community (`cogs/community.py`)**: `/giveaway`, `/reroll`, `/roles`

## Setup
1. Create a virtual environment and install dependencies:
   ```powershell
   cd e:\Velune\discord-bot
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   ```
2. Copy `.env.example` to `.env` and add your bot token from the [Discord Developer Portal](https://discord.com/developers/applications):
   ```env
   DISCORD_TOKEN=your_actual_bot_token
   GUILD_ID=your_test_server_id
   ```
3. In the Discord Developer Portal under **Bot**, enable:
   - **Server Members Intent**
   - **Message Content Intent**
4. Invite the bot with `bot` + `applications.commands` scopes and moderation permissions, then run:
   ```powershell
   python bot.py
   ```
