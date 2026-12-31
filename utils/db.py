"""Async SQLite database wrapper for guild settings and warnings."""

import os
from pathlib import Path
import aiosqlite

DB_PATH = Path(os.getenv("BOT_DB_PATH") or (Path(__file__).resolve().parent.parent / "data" / "bot.db"))


async def init_db() -> None:
    """Create database directory and tables if they do not exist."""
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS guild_settings (
                guild_id INTEGER PRIMARY KEY,
                mod_log_channel_id INTEGER,
                welcome_channel_id INTEGER,
                mod_role_id INTEGER,
                chat_channel_id INTEGER,
                chat_enabled INTEGER NOT NULL DEFAULT 1,
                quarantine_role_id INTEGER,
                command_prefix TEXT NOT NULL DEFAULT '!',
                automod_enabled INTEGER NOT NULL DEFAULT 1,
                automod_invite_filter INTEGER NOT NULL DEFAULT 1,
                automod_spam_filter INTEGER NOT NULL DEFAULT 1,
                automod_cross_spam_filter INTEGER NOT NULL DEFAULT 1,
                automod_antinuke_enabled INTEGER NOT NULL DEFAULT 1,
                automod_spam_limit INTEGER NOT NULL DEFAULT 6,
                automod_spam_window INTEGER NOT NULL DEFAULT 2,
                automod_cross_spam_accounts INTEGER NOT NULL DEFAULT 2,
                automod_cross_spam_window INTEGER NOT NULL DEFAULT 15,
                automod_dm_alerts INTEGER NOT NULL DEFAULT 1,
                temp_vc_channel_id INTEGER
            )
            """
        )
        # Migrate existing databases
        for col_sql in (
            "ALTER TABLE guild_settings ADD COLUMN mod_role_id INTEGER",
            "ALTER TABLE guild_settings ADD COLUMN chat_channel_id INTEGER",
            "ALTER TABLE guild_settings ADD COLUMN chat_enabled INTEGER NOT NULL DEFAULT 1",
            "ALTER TABLE guild_settings ADD COLUMN quarantine_role_id INTEGER",
            "ALTER TABLE guild_settings ADD COLUMN command_prefix TEXT NOT NULL DEFAULT '!'",
            "ALTER TABLE guild_settings ADD COLUMN automod_invite_filter INTEGER NOT NULL DEFAULT 1",
            "ALTER TABLE guild_settings ADD COLUMN automod_spam_filter INTEGER NOT NULL DEFAULT 1",
            "ALTER TABLE guild_settings ADD COLUMN automod_cross_spam_filter INTEGER NOT NULL DEFAULT 1",
            "ALTER TABLE guild_settings ADD COLUMN automod_antinuke_enabled INTEGER NOT NULL DEFAULT 1",
            "ALTER TABLE guild_settings ADD COLUMN automod_spam_limit INTEGER NOT NULL DEFAULT 6",
            "ALTER TABLE guild_settings ADD COLUMN automod_spam_window INTEGER NOT NULL DEFAULT 2",
            "ALTER TABLE guild_settings ADD COLUMN automod_cross_spam_accounts INTEGER NOT NULL DEFAULT 2",
            "ALTER TABLE guild_settings ADD COLUMN automod_cross_spam_window INTEGER NOT NULL DEFAULT 15",
            "ALTER TABLE guild_settings ADD COLUMN automod_dm_alerts INTEGER NOT NULL DEFAULT 1",
            "ALTER TABLE guild_settings ADD COLUMN temp_vc_channel_id INTEGER",
        ):
            try:
                await db.execute(col_sql)
            except aiosqlite.OperationalError:
                pass
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS harmful_roles (
                guild_id INTEGER NOT NULL,
                role_id INTEGER NOT NULL,
                PRIMARY KEY (guild_id, role_id)
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS harmful_whitelist (
                guild_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                PRIMARY KEY (guild_id, user_id)
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS quarantined_users (
                guild_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                saved_roles TEXT NOT NULL,
                reason TEXT NOT NULL,
                PRIMARY KEY (guild_id, user_id)
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS afk_users (
                guild_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                reason TEXT NOT NULL,
                since_ts REAL NOT NULL,
                PRIMARY KEY (guild_id, user_id)
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS afk_mentions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                target_user_id INTEGER NOT NULL,
                author_id INTEGER NOT NULL,
                jump_url TEXT NOT NULL,
                preview TEXT NOT NULL,
                created_at REAL NOT NULL
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS warnings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                moderator_id INTEGER NOT NULL,
                reason TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS lockall_snapshots (
                guild_id INTEGER NOT NULL,
                channel_id INTEGER NOT NULL,
                prev_send_messages INTEGER,
                PRIMARY KEY (guild_id, channel_id)
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS giveaways (
                message_id INTEGER PRIMARY KEY,
                guild_id INTEGER NOT NULL,
                channel_id INTEGER NOT NULL,
                host_id INTEGER NOT NULL,
                prize TEXT NOT NULL,
                winners_count INTEGER NOT NULL DEFAULT 1,
                ends_at REAL NOT NULL,
                ended INTEGER NOT NULL DEFAULT 0,
                track_start REAL NOT NULL DEFAULT 0,
                track_end REAL NOT NULL DEFAULT 0,
                track_mode TEXT NOT NULL DEFAULT 'both',
                track_channel_mode TEXT NOT NULL DEFAULT 'inherit',
                track_channel_ids TEXT NOT NULL DEFAULT '[]'
            )
            """
        )
        for col_def in (
            "track_start REAL NOT NULL DEFAULT 0",
            "track_end REAL NOT NULL DEFAULT 0",
            "track_mode TEXT NOT NULL DEFAULT 'both'",
            "track_channel_mode TEXT NOT NULL DEFAULT 'inherit'",
            "track_channel_ids TEXT NOT NULL DEFAULT '[]'",
        ):
            try:
                await db.execute(f"ALTER TABLE giveaways ADD COLUMN {col_def}")
            except Exception:
                pass
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS giveaway_entries (
                message_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                PRIMARY KEY (message_id, user_id)
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS temp_vcs (
                channel_id INTEGER PRIMARY KEY,
                guild_id INTEGER NOT NULL,
                owner_id INTEGER NOT NULL,
                is_auto_created INTEGER NOT NULL DEFAULT 0
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS temp_vc_hubs (
                guild_id INTEGER NOT NULL,
                channel_id INTEGER NOT NULL,
                PRIMARY KEY (guild_id, channel_id)
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS member_invites (
                guild_id INTEGER NOT NULL,
                member_id INTEGER NOT NULL,
                inviter_id INTEGER,
                invite_code TEXT,
                join_source TEXT NOT NULL DEFAULT 'unknown',
                joined_at REAL NOT NULL,
                PRIMARY KEY (guild_id, member_id)
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS automod_module_configs (
                guild_id INTEGER NOT NULL,
                module_key TEXT NOT NULL,
                enabled INTEGER NOT NULL DEFAULT 0,
                config_json TEXT NOT NULL DEFAULT '{}',
                PRIMARY KEY (guild_id, module_key)
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS guild_log_routes (
                guild_id INTEGER NOT NULL,
                log_key TEXT NOT NULL,
                channel_id INTEGER NOT NULL,
                PRIMARY KEY (guild_id, log_key)
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS member_messages (
                guild_id INTEGER NOT NULL,
                member_id INTEGER NOT NULL,
                message_count INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (guild_id, member_id)
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS giveaway_stats (
                giveaway_id INTEGER NOT NULL,
                guild_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                messages_count INTEGER NOT NULL DEFAULT 0,
                invites_count INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (giveaway_id, user_id)
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS stats_messages_daily (
                guild_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                channel_id INTEGER NOT NULL,
                day_str TEXT NOT NULL,
                msg_count INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (guild_id, user_id, channel_id, day_str)
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS stats_voice_daily (
                guild_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                channel_key TEXT NOT NULL,
                channel_name TEXT NOT NULL,
                is_temp_vc INTEGER NOT NULL DEFAULT 0,
                day_str TEXT NOT NULL,
                seconds REAL NOT NULL DEFAULT 0,
                PRIMARY KEY (guild_id, user_id, channel_key, day_str)
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS autoreactors (
                guild_id INTEGER NOT NULL,
                channel_id INTEGER NOT NULL,
                emojis_json TEXT NOT NULL DEFAULT '[]',
                PRIMARY KEY (guild_id, channel_id)
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS autoreactor_mentions (
                guild_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                emojis_json TEXT NOT NULL DEFAULT '[]',
                PRIMARY KEY (guild_id, user_id)
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS stats_messages_hourly (
                guild_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                channel_id INTEGER NOT NULL,
                day_str TEXT NOT NULL,
                hour_utc INTEGER NOT NULL,
                msg_count INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (guild_id, user_id, channel_id, day_str, hour_utc)
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS stats_voice_hourly (
                guild_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                day_str TEXT NOT NULL,
                hour_utc INTEGER NOT NULL,
                seconds REAL NOT NULL DEFAULT 0,
                PRIMARY KEY (guild_id, user_id, day_str, hour_utc)
            )
            """
        )
        await db.commit()


async def get_guild_settings(guild_id: int) -> dict:
    """Fetch settings for a guild, creating defaults if missing."""
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        await db.execute(
            "INSERT OR IGNORE INTO guild_settings (guild_id) VALUES (?)",
            (guild_id,),
        )
        await db.commit()
        async with db.execute(
            "SELECT * FROM guild_settings WHERE guild_id = ?",
            (guild_id,),
        ) as cursor:
            row = await cursor.fetchone()
            return dict(row)


async def update_guild_setting(guild_id: int, column: str, value: int | str | None) -> None:
    """Update a single whitelisted setting column for a guild."""
    allowed = {
        "mod_log_channel_id",
        "welcome_channel_id",
        "mod_role_id",
        "chat_channel_id",
        "chat_enabled",
        "quarantine_role_id",
        "command_prefix",
        "automod_enabled",
        "automod_invite_filter",
        "automod_spam_filter",
        "automod_cross_spam_filter",
        "automod_antinuke_enabled",
        "automod_spam_limit",
        "automod_spam_window",
        "automod_cross_spam_accounts",
        "automod_cross_spam_window",
        "automod_dm_alerts",
        "temp_vc_channel_id",
    }
    if column not in allowed:
        raise ValueError(f"Invalid setting column: {column}")

    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT OR IGNORE INTO guild_settings (guild_id) VALUES (?)",
            (guild_id,),
        )
        await db.execute(
            f"UPDATE guild_settings SET {column} = ? WHERE guild_id = ?",
            (value, guild_id),
        )
        await db.commit()


async def add_warning(guild_id: int, user_id: int, moderator_id: int, reason: str) -> int:
    """Record a warning and return the total warning count for that user."""
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT INTO warnings (guild_id, user_id, moderator_id, reason) VALUES (?, ?, ?, ?)",
            (guild_id, user_id, moderator_id, reason),
        )
        await db.commit()
        async with db.execute(
            "SELECT COUNT(*) FROM warnings WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        ) as cursor:
            (count,) = await cursor.fetchone()
            return count


async def get_warnings(guild_id: int, user_id: int) -> list[dict]:
    """Return all warnings for a user in a guild, newest first."""
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            """
            SELECT id, moderator_id, reason, created_at
            FROM warnings
            WHERE guild_id = ? AND user_id = ?
            ORDER BY id DESC
            LIMIT 15
            """,
            (guild_id, user_id),
        ) as cursor:
            rows = await cursor.fetchall()
            return [dict(r) for r in rows]


async def has_lockall_snapshot(guild_id: int) -> bool:
    """Return True if an active /lockall snapshot exists for this guild."""
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT 1 FROM lockall_snapshots WHERE guild_id = ? LIMIT 1",
            (guild_id,),
        ) as cursor:
            return (await cursor.fetchone()) is not None


async def save_lockall_snapshot(guild_id: int, entries: list[tuple[int, int | None]]) -> None:
    """Persist (channel_id, prev_send_messages) pairs locked by /lockall."""
    async with aiosqlite.connect(DB_PATH) as db:
        await db.executemany(
            "INSERT OR REPLACE INTO lockall_snapshots (guild_id, channel_id, prev_send_messages) VALUES (?, ?, ?)",
            [(guild_id, ch_id, prev) for ch_id, prev in entries],
        )
        await db.commit()


async def pop_lockall_snapshot(guild_id: int) -> list[tuple[int, int | None]]:
    """Fetch and clear all saved /lockall channel states for a guild."""
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT channel_id, prev_send_messages FROM lockall_snapshots WHERE guild_id = ?",
            (guild_id,),
        ) as cursor:
            rows = await cursor.fetchall()
        await db.execute("DELETE FROM lockall_snapshots WHERE guild_id = ?", (guild_id,))
        await db.commit()
        return [(r[0], r[1]) for r in rows]


async def create_giveaway(
    message_id: int,
    guild_id: int,
    channel_id: int,
    host_id: int,
    prize: str,
    winners_count: int,
    ends_at: float,
    track_start: float = 0.0,
    track_end: float = 0.0,
    track_mode: str = "both",
) -> None:
    """Persist a newly created giveaway."""
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """
            INSERT INTO giveaways
                (message_id, guild_id, channel_id, host_id, prize, winners_count, ends_at, ended, track_start, track_end, track_mode)
            VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)
            """,
            (message_id, guild_id, channel_id, host_id, prize, winners_count, ends_at, track_start, track_end, track_mode),
        )
        await db.commit()


async def toggle_giveaway_entry(message_id: int, user_id: int) -> tuple[bool, int]:
    """Toggle a user's entry in a giveaway and return (entered, total_entries)."""
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT 1 FROM giveaway_entries WHERE message_id = ? AND user_id = ?",
            (message_id, user_id),
        ) as cursor:
            exists = (await cursor.fetchone()) is not None

        if exists:
            await db.execute(
                "DELETE FROM giveaway_entries WHERE message_id = ? AND user_id = ?",
                (message_id, user_id),
            )
            entered = False
        else:
            await db.execute(
                "INSERT INTO giveaway_entries (message_id, user_id) VALUES (?, ?)",
                (message_id, user_id),
            )
            entered = True

        await db.commit()
        async with db.execute(
            "SELECT COUNT(*) FROM giveaway_entries WHERE message_id = ?",
            (message_id,),
        ) as cursor:
            (count,) = await cursor.fetchone()
        return entered, count


async def add_giveaway_entry(message_id: int, user_id: int) -> tuple[bool, int]:
    """Add a user's entry if not already enrolled. Returns (newly_added, total_entries)."""
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT 1 FROM giveaway_entries WHERE message_id = ? AND user_id = ?",
            (message_id, user_id),
        ) as cursor:
            exists = (await cursor.fetchone()) is not None

        if not exists:
            await db.execute(
                "INSERT INTO giveaway_entries (message_id, user_id) VALUES (?, ?)",
                (message_id, user_id),
            )
            await db.commit()

        async with db.execute(
            "SELECT COUNT(*) FROM giveaway_entries WHERE message_id = ?",
            (message_id,),
        ) as cursor:
            (count,) = await cursor.fetchone()
        return (not exists), count


async def remove_giveaway_entry(message_id: int, user_id: int) -> tuple[bool, int]:
    """Remove a user's entry if enrolled. Returns (removed, total_entries)."""
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT 1 FROM giveaway_entries WHERE message_id = ? AND user_id = ?",
            (message_id, user_id),
        ) as cursor:
            exists = (await cursor.fetchone()) is not None

        if exists:
            await db.execute(
                "DELETE FROM giveaway_entries WHERE message_id = ? AND user_id = ?",
                (message_id, user_id),
            )
            await db.commit()

        async with db.execute(
            "SELECT COUNT(*) FROM giveaway_entries WHERE message_id = ?",
            (message_id,),
        ) as cursor:
            (count,) = await cursor.fetchone()
        return exists, count


async def get_giveaway(message_id: int) -> dict | None:
    """Fetch a giveaway record by message ID."""
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM giveaways WHERE message_id = ?", (message_id,)) as cursor:
            row = await cursor.fetchone()
            return dict(row) if row else None


async def get_giveaway_entries(message_id: int) -> list[int]:
    """Return all user IDs entered in a giveaway."""
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT user_id FROM giveaway_entries WHERE message_id = ?",
            (message_id,),
        ) as cursor:
            return [r[0] for r in await cursor.fetchall()]


async def mark_giveaway_ended(message_id: int) -> None:
    """Mark a giveaway as ended."""
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("UPDATE giveaways SET ended = 1 WHERE message_id = ?", (message_id,))
        await db.commit()


async def get_active_giveaways() -> list[dict]:
    """Return all giveaways that have not ended yet."""
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM giveaways WHERE ended = 0") as cursor:
            return [dict(r) for r in await cursor.fetchall()]


async def add_harmful_role(guild_id: int, role_id: int) -> None:
    """Mark a role as harmful for Wick-style quarantine protection."""
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT OR IGNORE INTO harmful_roles (guild_id, role_id) VALUES (?, ?)",
            (guild_id, role_id),
        )
        await db.commit()


async def remove_harmful_role(guild_id: int, role_id: int) -> bool:
    """Remove a role from the harmful roles list."""
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute(
            "DELETE FROM harmful_roles WHERE guild_id = ? AND role_id = ?",
            (guild_id, role_id),
        )
        await db.commit()
        return cur.rowcount > 0


async def get_harmful_roles(guild_id: int) -> list[int]:
    """Return all harmful role IDs configured for a guild."""
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT role_id FROM harmful_roles WHERE guild_id = ?",
            (guild_id,),
        ) as cursor:
            return [r[0] for r in await cursor.fetchall()]


async def add_harmful_whitelist(guild_id: int, user_id: int) -> None:
    """Whitelist a user to assign harmful roles without triggering auto-quarantine."""
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT OR IGNORE INTO harmful_whitelist (guild_id, user_id) VALUES (?, ?)",
            (guild_id, user_id),
        )
        await db.commit()


async def remove_harmful_whitelist(guild_id: int, user_id: int) -> bool:
    """Remove a user from the harmful-role whitelist."""
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute(
            "DELETE FROM harmful_whitelist WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        )
        await db.commit()
        return cur.rowcount > 0


async def get_harmful_whitelist(guild_id: int) -> list[int]:
    """Return all whitelisted user IDs for a guild."""
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT user_id FROM harmful_whitelist WHERE guild_id = ?",
            (guild_id,),
        ) as cursor:
            return [r[0] for r in await cursor.fetchall()]


async def save_quarantine(guild_id: int, user_id: int, role_ids: list[int], reason: str) -> None:
    """Save a quarantined user's previous roles (preserves original roles if already quarantined)."""
    import json

    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """
            INSERT OR IGNORE INTO quarantined_users (guild_id, user_id, saved_roles, reason)
            VALUES (?, ?, ?, ?)
            """,
            (guild_id, user_id, json.dumps(role_ids), reason),
        )
        await db.commit()


async def pop_quarantine(guild_id: int, user_id: int) -> list[int] | None:
    """Fetch and clear saved roles for a quarantined user."""
    import json

    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT saved_roles FROM quarantined_users WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        ) as cursor:
            row = await cursor.fetchone()
        if not row:
            return None
        await db.execute(
            "DELETE FROM quarantined_users WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        )
        await db.commit()
        return json.loads(row[0])


async def get_quarantined_user_ids(guild_id: int) -> list[int]:
    """Return all user IDs currently stored in quarantined_users for a guild."""
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT user_id FROM quarantined_users WHERE guild_id = ?",
            (guild_id,),
        ) as cursor:
            rows = await cursor.fetchall()
            return [row[0] for row in rows]


async def save_temp_vc(channel_id: int, guild_id: int, owner_id: int, is_auto_created: bool = False) -> None:
    """Persist ownership of a voice channel."""
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT OR REPLACE INTO temp_vcs (channel_id, guild_id, owner_id, is_auto_created) VALUES (?, ?, ?, ?)",
            (channel_id, guild_id, owner_id, int(is_auto_created)),
        )
        await db.commit()


async def get_temp_vc(channel_id: int) -> dict | None:
    """Fetch temp VC metadata by channel ID."""
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM temp_vcs WHERE channel_id = ?", (channel_id,)) as cursor:
            row = await cursor.fetchone()
            return dict(row) if row else None


async def update_temp_vc_owner(channel_id: int, new_owner_id: int) -> None:
    """Transfer VC ownership to another user."""
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("UPDATE temp_vcs SET owner_id = ? WHERE channel_id = ?", (new_owner_id, channel_id))
        await db.commit()


async def delete_temp_vc(channel_id: int) -> None:
    """Delete a temp VC record."""
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("DELETE FROM temp_vcs WHERE channel_id = ?", (channel_id,))
        await db.commit()


async def add_temp_vc_hub(guild_id: int, channel_id: int) -> None:
    """Register a Join-to-Create Temp VC hub channel for a guild."""
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT OR IGNORE INTO temp_vc_hubs (guild_id, channel_id) VALUES (?, ?)",
            (guild_id, channel_id),
        )
        await db.commit()


async def remove_temp_vc_hub(guild_id: int, channel_id: int) -> None:
    """Remove a Join-to-Create Temp VC hub channel for a guild."""
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "DELETE FROM temp_vc_hubs WHERE guild_id = ? AND channel_id = ?",
            (guild_id, channel_id),
        )
        await db.execute(
            "UPDATE guild_settings SET temp_vc_channel_id = NULL WHERE guild_id = ? AND temp_vc_channel_id = ?",
            (guild_id, channel_id),
        )
        await db.commit()


async def clear_temp_vc_hubs(guild_id: int) -> None:
    """Remove all Join-to-Create Temp VC hub channels for a guild."""
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("DELETE FROM temp_vc_hubs WHERE guild_id = ?", (guild_id,))
        await db.execute("UPDATE guild_settings SET temp_vc_channel_id = NULL WHERE guild_id = ?", (guild_id,))
        await db.commit()


async def get_temp_vc_hubs(guild_id: int) -> list[int]:
    """Return all configured Join-to-Create Temp VC hub channel IDs for a guild."""
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT channel_id FROM temp_vc_hubs WHERE guild_id = ?",
            (guild_id,),
        ) as cursor:
            hubs = [row[0] for row in await cursor.fetchall()]
        async with db.execute(
            "SELECT temp_vc_channel_id FROM guild_settings WHERE guild_id = ?",
            (guild_id,),
        ) as cursor:
            row = await cursor.fetchone()
            if row and row[0] and row[0] not in hubs:
                hubs.append(row[0])
        return hubs


async def save_member_invite(
    guild_id: int,
    member_id: int,
    inviter_id: int | None,
    invite_code: str | None,
    join_source: str,
    joined_at: float,
) -> None:
    """Record how a member joined a guild (invite, vanity, or unknown)."""
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """
            INSERT OR REPLACE INTO member_invites
                (guild_id, member_id, inviter_id, invite_code, join_source, joined_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (guild_id, member_id, inviter_id, invite_code, join_source, joined_at),
        )
        await db.commit()


async def get_member_invite(guild_id: int, member_id: int) -> dict | None:
    """Fetch invite tracking info for a specific member."""
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT * FROM member_invites WHERE guild_id = ? AND member_id = ?",
            (guild_id, member_id),
        ) as cursor:
            row = await cursor.fetchone()
            return dict(row) if row else None


async def get_inviter_members(guild_id: int, inviter_id: int) -> list[dict]:
    """Return all tracked members invited by inviter_id, newest first."""
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            """
            SELECT member_id, invite_code, joined_at
            FROM member_invites
            WHERE guild_id = ? AND inviter_id = ? AND join_source = 'invite'
            ORDER BY joined_at DESC
            """,
            (guild_id, inviter_id),
        ) as cursor:
            rows = await cursor.fetchall()
            return [dict(r) for r in rows]


async def get_invite_leaderboard(guild_id: int, limit: int = 15) -> list[tuple[int, int]]:
    """Return top inviters [(inviter_id, count), ...] for a guild."""
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            """
            SELECT inviter_id, COUNT(*) AS cnt
            FROM member_invites
            WHERE guild_id = ? AND inviter_id IS NOT NULL AND join_source = 'invite'
            GROUP BY inviter_id
            ORDER BY cnt DESC
            LIMIT ?
            """,
            (guild_id, limit),
        ) as cursor:
            rows = await cursor.fetchall()
            return [(row[0], row[1]) for row in rows]


async def set_afk(guild_id: int, user_id: int, reason: str, since_ts: float) -> None:
    """Mark a user as AFK in a guild."""
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT OR REPLACE INTO afk_users (guild_id, user_id, reason, since_ts) VALUES (?, ?, ?, ?)",
            (guild_id, user_id, reason, since_ts),
        )
        await db.commit()


async def get_afk(guild_id: int, user_id: int) -> dict | None:
    """Return AFK record if user is currently AFK, else None."""
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT reason, since_ts FROM afk_users WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        ) as cursor:
            row = await cursor.fetchone()
            return dict(row) if row else None


async def add_afk_mention(
    guild_id: int,
    target_user_id: int,
    author_id: int,
    jump_url: str,
    preview: str,
    created_at: float,
) -> None:
    """Record a missed mention/reply for an AFK user."""
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """
            INSERT INTO afk_mentions (guild_id, target_user_id, author_id, jump_url, preview, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (guild_id, target_user_id, author_id, jump_url, preview, created_at),
        )
        await db.commit()


async def pop_afk(guild_id: int, user_id: int) -> tuple[dict, list[dict]] | None:
    """Clear a user's AFK status and return (afk_record, missed_mentions)."""
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT reason, since_ts FROM afk_users WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        ) as cursor:
            row = await cursor.fetchone()
        if not row:
            return None

        async with db.execute(
            """
            SELECT author_id, jump_url, preview, created_at
            FROM afk_mentions
            WHERE guild_id = ? AND target_user_id = ?
            ORDER BY id ASC
            """,
            (guild_id, user_id),
        ) as cursor:
            mentions = [dict(m) for m in await cursor.fetchall()]

        await db.execute("DELETE FROM afk_users WHERE guild_id = ? AND user_id = ?", (guild_id, user_id))
        await db.execute("DELETE FROM afk_mentions WHERE guild_id = ? AND target_user_id = ?", (guild_id, user_id))
        await db.commit()
        return dict(row), mentions


# ── Modular AutoMod & Multi-Channel Logging ────────────────────────────


async def get_all_module_configs(guild_id: int) -> dict[str, dict]:
    """Return {module_key: {'enabled': bool, 'config': dict}} for a guild."""
    import json

    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT module_key, enabled, config_json FROM automod_module_configs WHERE guild_id = ?",
            (guild_id,),
        ) as cursor:
            rows = await cursor.fetchall()
    out: dict[str, dict] = {}
    for row in rows:
        try:
            cfg = json.loads(row["config_json"] or "{}")
        except Exception:
            cfg = {}
        out[row["module_key"]] = {"enabled": bool(row["enabled"]), "config": cfg}
    return out


async def save_module_config(guild_id: int, module_key: str, enabled: bool, config: dict) -> None:
    """Upsert a single AutoMod/Special-Channel module configuration."""
    import json

    payload = json.dumps(config, separators=(",", ":"))
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """
            INSERT INTO automod_module_configs (guild_id, module_key, enabled, config_json)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(guild_id, module_key) DO UPDATE SET
                enabled = excluded.enabled,
                config_json = excluded.config_json
            """,
            (guild_id, module_key, 1 if enabled else 0, payload),
        )
        await db.commit()


async def get_log_routes(guild_id: int) -> dict[str, int]:
    """Return {log_key: channel_id} for a guild."""
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT log_key, channel_id FROM guild_log_routes WHERE guild_id = ?",
            (guild_id,),
        ) as cursor:
            rows = await cursor.fetchall()
    return {row["log_key"]: int(row["channel_id"]) for row in rows}


async def set_log_route(guild_id: int, log_key: str, channel_id: int | None) -> None:
    """Set or clear a logging channel route for a guild."""
    async with aiosqlite.connect(DB_PATH) as db:
        if channel_id is None:
            await db.execute(
                "DELETE FROM guild_log_routes WHERE guild_id = ? AND log_key = ?",
                (guild_id, log_key),
            )
        else:
            await db.execute(
                """
                INSERT INTO guild_log_routes (guild_id, log_key, channel_id)
                VALUES (?, ?, ?)
                ON CONFLICT(guild_id, log_key) DO UPDATE SET channel_id = excluded.channel_id
                """,
                (guild_id, log_key, channel_id),
            )
        await db.commit()


# ── Message Tracking & Resets ──────────────────────────────────────────


async def increment_member_message(guild_id: int, member_id: int) -> None:
    """Increment a member's tracked message count by 1."""
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """
            INSERT INTO member_messages (guild_id, member_id, message_count)
            VALUES (?, ?, 1)
            ON CONFLICT(guild_id, member_id) DO UPDATE SET
                message_count = member_messages.message_count + 1
            """,
            (guild_id, member_id),
        )
        await db.commit()


async def get_member_message_count(guild_id: int, member_id: int) -> tuple[int, int | None]:
    """Return (message_count, 1-based rank or None) for a member in a guild."""
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT message_count FROM member_messages WHERE guild_id = ? AND member_id = ?",
            (guild_id, member_id),
        ) as cursor:
            row = await cursor.fetchone()
        count = int(row[0]) if row else 0
        if count <= 0:
            return 0, None
        async with db.execute(
            "SELECT COUNT(*) FROM member_messages WHERE guild_id = ? AND message_count > ?",
            (guild_id, count),
        ) as cursor:
            higher = await cursor.fetchone()
        rank = (int(higher[0]) if higher else 0) + 1
        return count, rank


async def get_message_leaderboard(guild_id: int, limit: int = 15) -> list[tuple[int, int]]:
    """Return top (member_id, message_count) pairs for a guild."""
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            """
            SELECT member_id, message_count
            FROM member_messages
            WHERE guild_id = ? AND message_count > 0
            ORDER BY message_count DESC
            LIMIT ?
            """,
            (guild_id, limit),
        ) as cursor:
            rows = await cursor.fetchall()
            return [(int(r[0]), int(r[1])) for r in rows]


async def reset_member_messages(guild_id: int, member_id: int | None = None) -> int:
    """Reset message count to 0 for one member or all members in a guild."""
    async with aiosqlite.connect(DB_PATH) as db:
        if member_id is None:
            cursor = await db.execute("DELETE FROM member_messages WHERE guild_id = ?", (guild_id,))
        else:
            cursor = await db.execute(
                "DELETE FROM member_messages WHERE guild_id = ? AND member_id = ?",
                (guild_id, member_id),
            )
        await db.commit()
        return cursor.rowcount or 0


async def reset_member_invites(guild_id: int, member_id: int | None = None) -> int:
    """Reset tracked invites for one inviter or the entire guild."""
    async with aiosqlite.connect(DB_PATH) as db:
        if member_id is None:
            cursor = await db.execute("DELETE FROM member_invites WHERE guild_id = ?", (guild_id,))
        else:
            cursor = await db.execute(
                "DELETE FROM member_invites WHERE guild_id = ? AND inviter_id = ?",
                (guild_id, member_id),
            )
        await db.commit()
        return cursor.rowcount or 0


# ── Per-Giveaway Linked Tracking ───────────────────────────────────────


async def get_active_tracking_giveaways(guild_id: int, now_ts: float, kind: str | None = None) -> list[dict]:
    """Return active tracking giveaways (message_id, track_channel_mode, track_channel_ids) in guild_id."""
    import json

    mode_clause = ""
    if kind == "messages":
        mode_clause = "AND COALESCE(track_mode, 'both') IN ('both', 'messages')"
    elif kind == "invites":
        mode_clause = "AND COALESCE(track_mode, 'both') IN ('both', 'invites')"
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            f"""
            SELECT message_id, COALESCE(track_channel_mode, 'inherit') AS track_channel_mode,
                   COALESCE(track_channel_ids, '[]') AS track_channel_ids
            FROM giveaways
            WHERE guild_id = ?
              AND ended = 0
              AND track_end > 0
              AND track_start <= ?
              AND ? <= track_end
              {mode_clause}
            """,
            (guild_id, now_ts, now_ts),
        ) as cursor:
            out: list[dict] = []
            for r in await cursor.fetchall():
                try:
                    cids = [int(x) for x in json.loads(r["track_channel_ids"] or "[]")]
                except Exception:
                    cids = []
                out.append(
                    {
                        "message_id": int(r["message_id"]),
                        "track_channel_mode": str(r["track_channel_mode"] or "inherit"),
                        "track_channel_ids": cids,
                    }
                )
            return out


async def set_giveaway_channel_config(giveaway_id: int, channel_mode: str, channel_ids: list[int]) -> None:
    """Save per-giveaway channel include/exclude/inherit configuration."""
    import json

    payload = json.dumps(channel_ids, separators=(",", ":"))
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "UPDATE giveaways SET track_channel_mode = ?, track_channel_ids = ? WHERE message_id = ?",
            (channel_mode, payload, giveaway_id),
        )
        await db.commit()


async def set_giveaway_track_mode(giveaway_id: int, track_mode: str, now_ts: float) -> None:
    """Update per-giveaway tracking type (both/messages/invites), linking window if not yet set."""
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """
            UPDATE giveaways
            SET track_mode = ?,
                track_start = CASE WHEN track_end <= 0 THEN ? ELSE track_start END,
                track_end = CASE WHEN track_end <= 0 THEN ends_at ELSE track_end END
            WHERE message_id = ?
            """,
            (track_mode, now_ts, giveaway_id),
        )
        await db.commit()


async def increment_giveaway_stat(
    giveaway_id: int,
    guild_id: int,
    user_id: int,
    *,
    messages: int = 0,
    invites: int = 0,
) -> None:
    """Increment per-giveaway message or invite count for a user."""
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """
            INSERT INTO giveaway_stats (giveaway_id, guild_id, user_id, messages_count, invites_count)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(giveaway_id, user_id) DO UPDATE SET
                messages_count = giveaway_stats.messages_count + excluded.messages_count,
                invites_count = giveaway_stats.invites_count + excluded.invites_count
            """,
            (giveaway_id, guild_id, user_id, messages, invites),
        )
        await db.commit()


async def get_giveaway_stats(giveaway_id: int) -> list[dict]:
    """Return all tracked user stats for a specific giveaway."""
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            """
            SELECT user_id, messages_count, invites_count
            FROM giveaway_stats
            WHERE giveaway_id = ?
            ORDER BY (messages_count + invites_count) DESC
            """,
            (giveaway_id,),
        ) as cursor:
            return [dict(r) for r in await cursor.fetchall()]


async def link_giveaway_tracking(
    giveaway_id: int,
    track_start: float,
    track_end: float,
    track_mode: str = "both",
) -> None:
    """Attach or update a counting window and mode on an already-ongoing giveaway."""
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "UPDATE giveaways SET track_start = ?, track_end = ?, track_mode = ? WHERE message_id = ?",
            (track_start, track_end, track_mode, giveaway_id),
        )
        await db.commit()


async def get_latest_giveaway(guild_id: int) -> dict | None:
    """Return the newest active tracked giveaway in guild_id, or the most recent giveaway."""
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            """
            SELECT * FROM giveaways
            WHERE guild_id = ?
            ORDER BY ended ASC, (track_end > 0) DESC, message_id DESC
            LIMIT 1
            """,
            (guild_id,),
        ) as cursor:
            row = await cursor.fetchone()
            return dict(row) if row else None


async def get_ongoing_giveaways(guild_id: int, limit: int = 25) -> list[dict]:
    """Return all currently ongoing (not ended) giveaways for a guild, newest first."""
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            """
            SELECT * FROM giveaways
            WHERE guild_id = ? AND ended = 0
            ORDER BY message_id DESC
            LIMIT ?
            """,
            (guild_id, limit),
        ) as cursor:
            return [dict(r) for r in await cursor.fetchall()]


# ── Detailed 30-Day Activity & Voice Stats ─────────────────────────────


async def record_daily_message(guild_id: int, user_id: int, channel_id: int, day_str: str, hour_utc: int | None = None) -> None:
    """Increment daily (and optional UTC hourly) per-channel message count for /stats."""
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """
            INSERT INTO stats_messages_daily (guild_id, user_id, channel_id, day_str, msg_count)
            VALUES (?, ?, ?, ?, 1)
            ON CONFLICT(guild_id, user_id, channel_id, day_str) DO UPDATE SET
                msg_count = stats_messages_daily.msg_count + 1
            """,
            (guild_id, user_id, channel_id, day_str),
        )
        if hour_utc is not None:
            await db.execute(
                """
                INSERT INTO stats_messages_hourly (guild_id, user_id, channel_id, day_str, hour_utc, msg_count)
                VALUES (?, ?, ?, ?, ?, 1)
                ON CONFLICT(guild_id, user_id, channel_id, day_str, hour_utc) DO UPDATE SET
                    msg_count = stats_messages_hourly.msg_count + 1
                """,
                (guild_id, user_id, channel_id, day_str, int(hour_utc)),
            )
        await db.commit()


async def record_daily_voice(
    guild_id: int,
    user_id: int,
    channel_key: str,
    channel_name: str,
    is_temp_vc: bool,
    day_str: str,
    seconds: float,
    hour_utc: int | None = None,
) -> None:
    """Add voice seconds to daily (and optional UTC hourly) stats."""
    if seconds <= 0:
        return
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """
            INSERT INTO stats_voice_daily (guild_id, user_id, channel_key, channel_name, is_temp_vc, day_str, seconds)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(guild_id, user_id, channel_key, day_str) DO UPDATE SET
                seconds = stats_voice_daily.seconds + excluded.seconds,
                channel_name = excluded.channel_name
            """,
            (guild_id, user_id, channel_key, channel_name, 1 if is_temp_vc else 0, day_str, seconds),
        )
        if hour_utc is not None:
            await db.execute(
                """
                INSERT INTO stats_voice_hourly (guild_id, user_id, day_str, hour_utc, seconds)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(guild_id, user_id, day_str, hour_utc) DO UPDATE SET
                    seconds = stats_voice_hourly.seconds + excluded.seconds
                """,
                (guild_id, user_id, day_str, int(hour_utc), seconds),
            )
        await db.commit()


async def _get_msg_filter_clause(db: aiosqlite.Connection, guild_id: int) -> tuple[str, tuple]:
    """Return (SQL WHERE fragment, params) matching the guild's message_tracking channel config."""
    import json

    async with db.execute(
        "SELECT enabled, config_json FROM automod_module_configs WHERE guild_id = ? AND module_key = 'message_tracking'",
        (guild_id,),
    ) as cursor:
        row = await cursor.fetchone()
    if not row:
        return "", ()
    try:
        cfg = json.loads(row[1] or "{}")
    except Exception:
        cfg = {}
    cids = [int(x) for x in cfg.get("channel_ids", [])]
    mode = cfg.get("mode", "exclude")
    if not cids:
        return "", ()
    placeholders = ",".join("?" for _ in cids)
    if mode == "include":
        return f" AND channel_id IN ({placeholders})", tuple(cids)
    return f" AND channel_id NOT IN ({placeholders})", tuple(cids)


async def get_user_stats_summary(guild_id: int, user_id: int, day_keys_30: list[str], period_days: int = 30) -> dict:
    """Fetch 1d/7d/30d message & voice stats, plus ranks/top channels/series for period_days (1, 7, or 30)."""
    period_days = period_days if period_days in (1, 7, 30) else 30
    start_day = day_keys_30[0]
    period_keys = day_keys_30[-period_days:]
    period_start = period_keys[0]
    day_7 = set(day_keys_30[-7:])
    day_1 = day_keys_30[-1]

    async with aiosqlite.connect(DB_PATH) as db:
        ch_clause, ch_params = await _get_msg_filter_clause(db, guild_id)

        # User daily messages by channel
        async with db.execute(
            f"""
            SELECT channel_id, day_str, msg_count
            FROM stats_messages_daily
            WHERE guild_id = ? AND user_id = ? AND day_str >= ?{ch_clause}
            """,
            (guild_id, user_id, start_day, *ch_params),
        ) as cursor:
            msg_rows = await cursor.fetchall()

        # User daily voice by channel_key
        async with db.execute(
            """
            SELECT channel_key, channel_name, is_temp_vc, day_str, seconds
            FROM stats_voice_daily
            WHERE guild_id = ? AND user_id = ? AND day_str >= ?
            """,
            (guild_id, user_id, start_day),
        ) as cursor:
            vc_rows = await cursor.fetchall()

        # Guild-wide message totals for rank over selected period_days
        async with db.execute(
            f"""
            SELECT user_id, SUM(msg_count) AS total
            FROM stats_messages_daily
            WHERE guild_id = ? AND day_str >= ?{ch_clause}
            GROUP BY user_id
            ORDER BY total DESC
            """,
            (guild_id, period_start, *ch_params),
        ) as cursor:
            msg_lb = await cursor.fetchall()

        # Guild-wide voice totals for rank over selected period_days
        async with db.execute(
            """
            SELECT user_id, SUM(seconds) AS total
            FROM stats_voice_daily
            WHERE guild_id = ? AND day_str >= ?
            GROUP BY user_id
            ORDER BY total DESC
            """,
            (guild_id, period_start),
        ) as cursor:
            vc_lb = await cursor.fetchall()

    period_set = set(period_keys)
    msg_by_day: dict[str, int] = {}
    msg_by_ch: dict[int, int] = {}
    msg_1d = msg_7d = msg_30d = 0
    for ch_id, d_str, cnt in msg_rows:
        c = int(cnt)
        msg_30d += c
        if d_str in day_7:
            msg_7d += c
        if d_str == day_1:
            msg_1d += c
        if d_str in period_set:
            msg_by_day[d_str] = msg_by_day.get(d_str, 0) + c
            msg_by_ch[int(ch_id)] = msg_by_ch.get(int(ch_id), 0) + c

    vc_by_day: dict[str, float] = {}
    vc_by_ch: dict[str, tuple[str, bool, float]] = {}
    vc_1d = vc_7d = vc_30d = 0.0
    for c_key, c_name, is_temp, d_str, secs in vc_rows:
        s = float(secs)
        vc_30d += s
        if d_str in day_7:
            vc_7d += s
        if d_str == day_1:
            vc_1d += s
        if d_str in period_set:
            vc_by_day[d_str] = vc_by_day.get(d_str, 0.0) + s
            prev = vc_by_ch.get(c_key)
            vc_by_ch[c_key] = (c_name, bool(is_temp), (prev[2] if prev else 0.0) + s)

    msg_rank = next((i + 1 for i, r in enumerate(msg_lb) if int(r[0]) == user_id and int(r[1]) > 0), None)
    vc_rank = next((i + 1 for i, r in enumerate(vc_lb) if int(r[0]) == user_id and float(r[1]) > 0), None)

    top_text = max(msg_by_ch.items(), key=lambda x: x[1]) if msg_by_ch else None
    top_vc = max(vc_by_ch.items(), key=lambda x: x[1][2]) if vc_by_ch else None

    active_days = len({d for d, c in msg_by_day.items() if c > 0} | {d for d, s in vc_by_day.items() if s >= 10})

    if period_days == 1:
        async with aiosqlite.connect(DB_PATH) as db:
            ch_clause, ch_params = await _get_msg_filter_clause(db, guild_id)
            async with db.execute(
                f"""
                SELECT hour_utc, SUM(msg_count)
                FROM stats_messages_hourly
                WHERE guild_id = ? AND user_id = ? AND day_str = ?{ch_clause}
                GROUP BY hour_utc
                """,
                (guild_id, user_id, day_1, *ch_params),
            ) as cursor:
                hm_rows = await cursor.fetchall()
            async with db.execute(
                """
                SELECT hour_utc, SUM(seconds)
                FROM stats_voice_hourly
                WHERE guild_id = ? AND user_id = ? AND day_str = ?
                GROUP BY hour_utc
                """,
                (guild_id, user_id, day_1),
            ) as cursor:
                hv_rows = await cursor.fetchall()
        hm = {int(r[0]): int(r[1]) for r in hm_rows}
        hv = {int(r[0]): float(r[1]) / 3600.0 for r in hv_rows}
        msg_series_out = [hm.get(h, 0) for h in range(24)]
        vc_series_out = [round(hv.get(h, 0.0), 3) for h in range(24)]
    else:
        msg_series_out = [msg_by_day.get(d, 0) for d in period_keys]
        vc_series_out = [round(vc_by_day.get(d, 0.0) / 3600.0, 3) for d in period_keys]

    return {
        "period_days": period_days,
        "msg_1d": msg_1d,
        "msg_7d": msg_7d,
        "msg_30d": msg_30d,
        "msg_rank": msg_rank,
        "top_text": top_text,  # (channel_id, count) | None
        "msg_series": msg_series_out,
        "vc_1d_sec": vc_1d,
        "vc_7d_sec": vc_7d,
        "vc_30d_sec": vc_30d,
        "vc_rank": vc_rank,
        "top_vc": (top_vc[0], top_vc[1][0], top_vc[1][1], top_vc[1][2]) if top_vc else None,
        "vc_series": vc_series_out,
        "active_days": active_days,
    }


async def get_voice_leaderboard(guild_id: int, day_keys_30: list[str], limit: int = 15) -> list[tuple[int, float]]:
    """Return top (user_id, total_seconds) over the 30-day window."""
    start_day = day_keys_30[0]
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            """
            SELECT user_id, SUM(seconds) AS total
            FROM stats_voice_daily
            WHERE guild_id = ? AND day_str >= ?
            GROUP BY user_id
            HAVING total > 0
            ORDER BY total DESC
            LIMIT ?
            """,
            (guild_id, start_day, limit),
        ) as cursor:
            return [(int(r[0]), float(r[1])) for r in await cursor.fetchall()]


async def get_server_stats_summary(guild_id: int, day_keys_30: list[str]) -> dict:
    """Fetch 1d/7d/30d server-wide message & voice totals, active members, top channels, and 30d series."""
    start_day = day_keys_30[0]
    day_7 = set(day_keys_30[-7:])
    day_1 = day_keys_30[-1]

    async with aiosqlite.connect(DB_PATH) as db:
        ch_clause, ch_params = await _get_msg_filter_clause(db, guild_id)

        async with db.execute(
            f"SELECT day_str, SUM(msg_count) FROM stats_messages_daily WHERE guild_id = ? AND day_str >= ?{ch_clause} GROUP BY day_str",
            (guild_id, start_day, *ch_params),
        ) as cursor:
            msg_day_rows = await cursor.fetchall()

        async with db.execute(
            "SELECT day_str, SUM(seconds) FROM stats_voice_daily WHERE guild_id = ? AND day_str >= ? GROUP BY day_str",
            (guild_id, start_day),
        ) as cursor:
            vc_day_rows = await cursor.fetchall()

        async with db.execute(
            f"SELECT channel_id, SUM(msg_count) AS total FROM stats_messages_daily WHERE guild_id = ? AND day_str >= ?{ch_clause} GROUP BY channel_id ORDER BY total DESC LIMIT 1",
            (guild_id, start_day, *ch_params),
        ) as cursor:
            top_text_row = await cursor.fetchone()

        async with db.execute(
            "SELECT channel_key, MAX(channel_name), SUM(seconds) AS total FROM stats_voice_daily WHERE guild_id = ? AND day_str >= ? AND is_temp_vc = 0 GROUP BY channel_key ORDER BY total DESC LIMIT 1",
            (guild_id, start_day),
        ) as cursor:
            top_vc_row = await cursor.fetchone()

        async with db.execute(
            f"""
            SELECT COUNT(*) FROM (
                SELECT user_id FROM stats_messages_daily WHERE guild_id = ? AND day_str >= ?{ch_clause}
                UNION
                SELECT user_id FROM stats_voice_daily WHERE guild_id = ? AND day_str >= ?
            )
            """,
            (guild_id, start_day, *ch_params, guild_id, start_day),
        ) as cursor:
            active_row = await cursor.fetchone()

    msg_by_day: dict[str, int] = {}
    msg_1d = msg_7d = msg_30d = 0
    for d_str, cnt in msg_day_rows:
        c = int(cnt or 0)
        msg_30d += c
        if d_str in day_7:
            msg_7d += c
        if d_str == day_1:
            msg_1d += c
        msg_by_day[d_str] = c

    vc_by_day: dict[str, float] = {}
    vc_1d = vc_7d = vc_30d = 0.0
    for d_str, secs in vc_day_rows:
        s = float(secs or 0.0)
        vc_30d += s
        if d_str in day_7:
            vc_7d += s
        if d_str == day_1:
            vc_1d += s
        vc_by_day[d_str] = s

    return {
        "msg_1d": msg_1d,
        "msg_7d": msg_7d,
        "msg_30d": msg_30d,
        "msg_series": [msg_by_day.get(d, 0) for d in day_keys_30],
        "vc_1d_sec": vc_1d,
        "vc_7d_sec": vc_7d,
        "vc_30d_sec": vc_30d,
        "vc_series": [round(vc_by_day.get(d, 0.0) / 3600.0, 3) for d in day_keys_30],
        "active_members": int(active_row[0]) if active_row else 0,
        "top_text": (int(top_text_row[0]), int(top_text_row[1])) if top_text_row else None,
        "top_vc": (str(top_vc_row[0]), str(top_vc_row[1]), float(top_vc_row[2])) if top_vc_row else None,
    }


async def get_stats_top(guild_id: int, day_keys_30: list[str]) -> dict:
    """Fetch Top 3 message users/channels and Top 3 voice users (incl. temp VC) / regular VCs (excl. temp VC)."""
    start_day = day_keys_30[0]
    async with aiosqlite.connect(DB_PATH) as db:
        ch_clause, ch_params = await _get_msg_filter_clause(db, guild_id)

        async with db.execute(
            f"SELECT user_id, SUM(msg_count) AS total FROM stats_messages_daily WHERE guild_id = ? AND day_str >= ?{ch_clause} GROUP BY user_id HAVING total > 0 ORDER BY total DESC LIMIT 3",
            (guild_id, start_day, *ch_params),
        ) as cursor:
            top_msg_users = [(int(r[0]), int(r[1])) for r in await cursor.fetchall()]

        async with db.execute(
            f"SELECT channel_id, SUM(msg_count) AS total FROM stats_messages_daily WHERE guild_id = ? AND day_str >= ?{ch_clause} GROUP BY channel_id HAVING total > 0 ORDER BY total DESC LIMIT 3",
            (guild_id, start_day, *ch_params),
        ) as cursor:
            top_msg_channels = [(int(r[0]), int(r[1])) for r in await cursor.fetchall()]

        async with db.execute(
            "SELECT user_id, SUM(seconds) AS total FROM stats_voice_daily WHERE guild_id = ? AND day_str >= ? GROUP BY user_id HAVING total > 0 ORDER BY total DESC LIMIT 3",
            (guild_id, start_day),
        ) as cursor:
            top_vc_users = [(int(r[0]), float(r[1])) for r in await cursor.fetchall()]

        async with db.execute(
            "SELECT channel_key, MAX(channel_name), SUM(seconds) AS total FROM stats_voice_daily WHERE guild_id = ? AND day_str >= ? AND is_temp_vc = 0 GROUP BY channel_key HAVING total > 0 ORDER BY total DESC LIMIT 3",
            (guild_id, start_day),
        ) as cursor:
            top_vc_channels = [(str(r[0]), str(r[1]), float(r[2])) for r in await cursor.fetchall()]

    return {
        "top_msg_users": top_msg_users,
        "top_msg_channels": top_msg_channels,
        "top_vc_users": top_vc_users,
        "top_vc_channels": top_vc_channels,
    }


# ── AutoReactor ────────────────────────────────────────────────────────


async def get_autoreactors(guild_id: int) -> dict[int, list[str]]:
    """Return {channel_id: [emoji_str, ...]} for a guild."""
    import json

    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT channel_id, emojis_json FROM autoreactors WHERE guild_id = ?",
            (guild_id,),
        ) as cursor:
            rows = await cursor.fetchall()
    out: dict[int, list[str]] = {}
    for ch_id, raw in rows:
        try:
            ems = [str(x) for x in json.loads(raw or "[]") if str(x).strip()]
        except Exception:
            ems = []
        if ems:
            out[int(ch_id)] = ems
    return out


async def set_autoreactor(guild_id: int, channel_id: int, emojis: list[str]) -> None:
    """Set or clear auto-reaction emojis for a channel."""
    import json

    clean = [e.strip() for e in emojis if e.strip()]
    async with aiosqlite.connect(DB_PATH) as db:
        if not clean:
            await db.execute(
                "DELETE FROM autoreactors WHERE guild_id = ? AND channel_id = ?",
                (guild_id, channel_id),
            )
        else:
            await db.execute(
                """
                INSERT INTO autoreactors (guild_id, channel_id, emojis_json)
                VALUES (?, ?, ?)
                ON CONFLICT(guild_id, channel_id) DO UPDATE SET emojis_json = excluded.emojis_json
                """,
                (guild_id, channel_id, json.dumps(clean, separators=(",", ":"))),
            )
        await db.commit()


async def get_autoreactor_mentions(guild_id: int) -> dict[int, list[str]]:
    """Return {user_id: [emoji_str, ...]} for tag/mention auto-reactions in a guild."""
    import json

    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT user_id, emojis_json FROM autoreactor_mentions WHERE guild_id = ?",
            (guild_id,),
        ) as cursor:
            rows = await cursor.fetchall()
    out: dict[int, list[str]] = {}
    for uid, raw in rows:
        try:
            ems = [str(x) for x in json.loads(raw or "[]") if str(x).strip()]
        except Exception:
            ems = []
        if ems:
            out[int(uid)] = ems
    return out


async def set_autoreactor_mention(guild_id: int, user_id: int, emojis: list[str]) -> None:
    """Set or clear auto-reaction emojis when a user is tagged/mentioned."""
    import json

    clean = [e.strip() for e in emojis if e.strip()]
    async with aiosqlite.connect(DB_PATH) as db:
        if not clean:
            await db.execute(
                "DELETE FROM autoreactor_mentions WHERE guild_id = ? AND user_id = ?",
                (guild_id, user_id),
            )
        else:
            await db.execute(
                """
                INSERT INTO autoreactor_mentions (guild_id, user_id, emojis_json)
                VALUES (?, ?, ?)
                ON CONFLICT(guild_id, user_id) DO UPDATE SET emojis_json = excluded.emojis_json
                """,
                (guild_id, user_id, json.dumps(clean, separators=(",", ":"))),
            )
        await db.commit()
