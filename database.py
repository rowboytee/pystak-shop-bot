import re
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator, Optional

import aiosqlite

from config import (
    ADMIN_ID,
    DATABASE_URL,
    DB_PATH,
    DEFAULT_CRYPTO_WALLET,
    DEFAULT_SBP_BANK,
    DEFAULT_SBP_PHONE,
    DEFAULT_SBP_RECEIVER,
    MENU_PHOTO_ID,
    REVIEWS_URL,
    SUPPORT_USERNAME,
    WELCOME_PHOTO_ID,
)


def format_phone(phone: Optional[str]) -> str:
    if not phone or phone == "Не указан":
        return "Не указан"
    cleaned = str(phone).strip()
    if cleaned.startswith("+"):
        return cleaned
    return f"+{cleaned}"


def _is_postgres_url(url: str) -> bool:
    u = (url or "").strip().lower()
    return u.startswith("postgres://") or u.startswith("postgresql://")


def _to_pg_placeholders(sql: str) -> str:
    idx = 0

    def repl(_match: re.Match) -> str:
        nonlocal idx
        idx += 1
        return f"${idx}"

    return re.sub(r"\?", repl, sql)


PHOTO_SLIDES: dict[str, str] = {
    "photo_welcome": "👋 Приветствие (/start)",
    "photo_menu": "📱 Главное меню",
    "photo_profile": "👤 Профиль",
    "photo_shop": "🛒 Каталог стран",
    "photo_deposit": "💰 Пополнение баланса",
    "photo_orders": "📦 Мои покупки",
}


class Database:
    def __init__(self, db_path: Path = DB_PATH, database_url: str = DATABASE_URL):
        self.db_path = str(db_path)
        self.database_url = (database_url or "").strip()
        self.is_pg = _is_postgres_url(self.database_url)
        self._pg_pool: Any = None

    @asynccontextmanager
    async def _sqlite_conn(self) -> AsyncIterator[aiosqlite.Connection]:
        async with aiosqlite.connect(self.db_path, timeout=30.0) as conn:
            conn.row_factory = aiosqlite.Row
            await conn.execute("PRAGMA foreign_keys = ON;")
            await conn.execute("PRAGMA journal_mode = WAL;")
            yield conn

    async def _get_pg_pool(self) -> Any:
        if self._pg_pool is None:
            import asyncpg

            dsn = self.database_url
            if dsn.startswith("postgres://"):
                dsn = "postgresql://" + dsn[len("postgres://") :]
            self._pg_pool = await asyncpg.create_pool(dsn=dsn, min_size=1, max_size=8)
        return self._pg_pool

    async def close(self) -> None:
        if self._pg_pool is not None:
            await self._pg_pool.close()
            self._pg_pool = None

    async def _fetchone(self, sql: str, params: tuple = ()) -> Optional[dict[str, Any]]:
        if self.is_pg:
            pool = await self._get_pg_pool()
            async with pool.acquire() as conn:
                row = await conn.fetchrow(_to_pg_placeholders(sql), *params)
                return dict(row) if row else None
        async with self._sqlite_conn() as conn:
            cur = await conn.execute(sql, params)
            row = await cur.fetchone()
            return dict(row) if row else None

    async def _fetchall(self, sql: str, params: tuple = ()) -> list[dict[str, Any]]:
        if self.is_pg:
            pool = await self._get_pg_pool()
            async with pool.acquire() as conn:
                rows = await conn.fetch(_to_pg_placeholders(sql), *params)
                return [dict(r) for r in rows]
        async with self._sqlite_conn() as conn:
            cur = await conn.execute(sql, params)
            return [dict(r) for r in await cur.fetchall()]

    async def _execute(self, sql: str, params: tuple = ()) -> int:
        if self.is_pg:
            pool = await self._get_pg_pool()
            async with pool.acquire() as conn:
                status = await conn.execute(_to_pg_placeholders(sql), *params)
                parts = str(status).split()
                return int(parts[-1]) if parts and parts[-1].isdigit() else 0
        async with self._sqlite_conn() as conn:
            cur = await conn.execute(sql, params)
            await conn.commit()
            return cur.rowcount

    async def init(self) -> None:
        if self.is_pg:
            await self._init_postgres()
        else:
            await self._init_sqlite()

    async def _init_postgres(self) -> None:
        pool = await self._get_pg_pool()
        async with pool.acquire() as conn:
            await conn.execute(
                """
                CREATE TABLE IF NOT EXISTS bots (
                    id SERIAL PRIMARY KEY,
                    tg_bot_id BIGINT UNIQUE,
                    token TEXT NOT NULL UNIQUE,
                    name TEXT NOT NULL,
                    username TEXT DEFAULT '',
                    owner_id BIGINT NOT NULL,
                    partner_percent DOUBLE PRECISION DEFAULT 100.0,
                    debt_paid_total DOUBLE PRECISION DEFAULT 0.0,
                    is_main INTEGER DEFAULT 0,
                    is_active INTEGER DEFAULT 1,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS bot_users (
                    bot_id INTEGER NOT NULL DEFAULT 1,
                    user_id BIGINT NOT NULL,
                    username TEXT,
                    balance DOUBLE PRECISION DEFAULT 0.0,
                    bought_count INTEGER DEFAULT 0,
                    is_banned INTEGER DEFAULT 0,
                    referrer_id BIGINT DEFAULT NULL,
                    referral_balance DOUBLE PRECISION DEFAULT 0.0,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (bot_id, user_id)
                );

                CREATE TABLE IF NOT EXISTS countries (
                    id SERIAL PRIMARY KEY,
                    bot_id INTEGER NOT NULL DEFAULT 1,
                    name TEXT NOT NULL,
                    flag TEXT NOT NULL DEFAULT '🌍',
                    price DOUBLE PRECISION NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE (bot_id, name)
                );

                CREATE TABLE IF NOT EXISTS accounts (
                    id SERIAL PRIMARY KEY,
                    bot_id INTEGER NOT NULL DEFAULT 1,
                    country_id INTEGER NOT NULL REFERENCES countries(id) ON DELETE CASCADE,
                    phone TEXT NOT NULL,
                    twofa_password TEXT DEFAULT '',
                    session_path TEXT NOT NULL DEFAULT '',
                    json_path TEXT DEFAULT '',
                    session_data BYTEA DEFAULT NULL,
                    json_data TEXT DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'available',
                    buyer_id BIGINT DEFAULT NULL,
                    sold_price DOUBLE PRECISION DEFAULT NULL,
                    sold_at TIMESTAMP DEFAULT NULL,
                    session_closed INTEGER DEFAULT 0,
                    last_checked_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS deposits (
                    id SERIAL PRIMARY KEY,
                    bot_id INTEGER NOT NULL DEFAULT 1,
                    user_id BIGINT NOT NULL,
                    amount DOUBLE PRECISION NOT NULL,
                    method TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    processed_at TIMESTAMP DEFAULT NULL
                );

                CREATE TABLE IF NOT EXISTS channels (
                    channel_id BIGINT PRIMARY KEY,
                    channel_name TEXT NOT NULL,
                    channel_url TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS channel_bots (
                    channel_id BIGINT NOT NULL REFERENCES channels(channel_id) ON DELETE CASCADE,
                    bot_id INTEGER NOT NULL,
                    PRIMARY KEY (channel_id, bot_id)
                );

                CREATE TABLE IF NOT EXISTS bot_settings (
                    bot_id INTEGER NOT NULL DEFAULT 1,
                    key TEXT NOT NULL,
                    value TEXT NOT NULL,
                    PRIMARY KEY (bot_id, key)
                );

                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS vpn_servers (
                    id SERIAL PRIMARY KEY,
                    name TEXT NOT NULL,
                    uri TEXT NOT NULL UNIQUE,
                    protocol TEXT NOT NULL,
                    fail_count INTEGER DEFAULT 0,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
                """
            )
            # Safe migrations for pre-existing tables from v1 (BEFORE creating bot_id indexes!)
            for stmt in [
                "ALTER TABLE countries ADD COLUMN IF NOT EXISTS bot_id INTEGER NOT NULL DEFAULT 1",
                "ALTER TABLE accounts ADD COLUMN IF NOT EXISTS bot_id INTEGER NOT NULL DEFAULT 1",
                "ALTER TABLE accounts ADD COLUMN IF NOT EXISTS last_checked_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP",
                "ALTER TABLE deposits ADD COLUMN IF NOT EXISTS bot_id INTEGER NOT NULL DEFAULT 1",
                "ALTER TABLE countries DROP CONSTRAINT IF EXISTS countries_name_key",
                "ALTER TABLE accounts DROP CONSTRAINT IF EXISTS accounts_buyer_id_fkey",
                "ALTER TABLE deposits DROP CONSTRAINT IF EXISTS deposits_user_id_fkey",
                "UPDATE accounts SET status = 'available' WHERE status = 'reserved'",
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_countries_bot_name ON countries (bot_id, name)",
                "CREATE INDEX IF NOT EXISTS idx_accounts_bot_country_status ON accounts (bot_id, country_id, status)",
                "CREATE INDEX IF NOT EXISTS idx_accounts_bot_buyer ON accounts (bot_id, buyer_id, sold_at DESC)",
            ]:
                try:
                    await conn.execute(stmt)
                except Exception:
                    pass

    async def _init_sqlite(self) -> None:
        async with self._sqlite_conn() as conn:
            await conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS bots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    tg_bot_id INTEGER UNIQUE,
                    token TEXT NOT NULL UNIQUE,
                    name TEXT NOT NULL,
                    username TEXT DEFAULT '',
                    owner_id INTEGER NOT NULL,
                    partner_percent REAL DEFAULT 100.0,
                    debt_paid_total REAL DEFAULT 0.0,
                    is_main INTEGER DEFAULT 0,
                    is_active INTEGER DEFAULT 1,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS bot_users (
                    bot_id INTEGER NOT NULL DEFAULT 1,
                    user_id INTEGER NOT NULL,
                    username TEXT,
                    balance REAL DEFAULT 0.0,
                    bought_count INTEGER DEFAULT 0,
                    is_banned INTEGER DEFAULT 0,
                    referrer_id INTEGER DEFAULT NULL,
                    referral_balance REAL DEFAULT 0.0,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (bot_id, user_id)
                );

                CREATE TABLE IF NOT EXISTS countries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    bot_id INTEGER NOT NULL DEFAULT 1,
                    name TEXT NOT NULL,
                    flag TEXT NOT NULL DEFAULT '🌍',
                    price REAL NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE (bot_id, name)
                );

                CREATE TABLE IF NOT EXISTS accounts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    bot_id INTEGER NOT NULL DEFAULT 1,
                    country_id INTEGER NOT NULL,
                    phone TEXT NOT NULL,
                    twofa_password TEXT DEFAULT '',
                    session_path TEXT NOT NULL DEFAULT '',
                    json_path TEXT DEFAULT '',
                    session_data BLOB DEFAULT NULL,
                    json_data TEXT DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'available',
                    buyer_id INTEGER DEFAULT NULL,
                    sold_price REAL DEFAULT NULL,
                    sold_at TIMESTAMP DEFAULT NULL,
                    session_closed INTEGER DEFAULT 0,
                    last_checked_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (country_id) REFERENCES countries (id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS deposits (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    bot_id INTEGER NOT NULL DEFAULT 1,
                    user_id INTEGER NOT NULL,
                    amount REAL NOT NULL,
                    method TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    processed_at TIMESTAMP DEFAULT NULL
                );

                CREATE TABLE IF NOT EXISTS channels (
                    channel_id INTEGER PRIMARY KEY,
                    channel_name TEXT NOT NULL,
                    channel_url TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS channel_bots (
                    channel_id INTEGER NOT NULL,
                    bot_id INTEGER NOT NULL,
                    PRIMARY KEY (channel_id, bot_id),
                    FOREIGN KEY (channel_id) REFERENCES channels (channel_id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS bot_settings (
                    bot_id INTEGER NOT NULL DEFAULT 1,
                    key TEXT NOT NULL,
                    value TEXT NOT NULL,
                    PRIMARY KEY (bot_id, key)
                );

                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS vpn_servers (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    uri TEXT NOT NULL UNIQUE,
                    protocol TEXT NOT NULL,
                    fail_count INTEGER DEFAULT 0,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
                """
            )
            # Safe migrations for pre-existing local SQLite DBs
            for table, col_def in [
                ("countries", ("bot_id", "INTEGER NOT NULL DEFAULT 1")),
                ("accounts", ("bot_id", "INTEGER NOT NULL DEFAULT 1")),
                ("accounts", ("session_data", "BLOB DEFAULT NULL")),
                ("accounts", ("json_data", "TEXT DEFAULT ''")),
                ("accounts", ("last_checked_at", "TIMESTAMP DEFAULT NULL")),
                ("deposits", ("bot_id", "INTEGER NOT NULL DEFAULT 1")),
            ]:
                cur = await conn.execute(f"PRAGMA table_info({table})")
                cols = {r["name"] for r in await cur.fetchall()}
                if col_def[0] not in cols:
                    await conn.execute(f"ALTER TABLE {table} ADD COLUMN {col_def[0]} {col_def[1]}")
            await conn.execute("UPDATE accounts SET status = 'available' WHERE status = 'reserved'")
            await conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_accounts_bot_country_status ON accounts (bot_id, country_id, status)"
            )
            await conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_accounts_bot_buyer ON accounts (bot_id, buyer_id, sold_at DESC)"
            )
            await conn.commit()

    # ---------------- BOTS (MAIN & PARTNER) ----------------

    async def ensure_main_bot(self, token: str, tg_bot_id: int, username: str) -> dict[str, Any]:
        row = await self._fetchone("SELECT * FROM bots WHERE is_main = 1 LIMIT 1")
        if row:
            await self._execute(
                "UPDATE bots SET token = ?, tg_bot_id = ?, username = ?, owner_id = ?, is_active = 1 WHERE id = ?",
                (token, tg_bot_id, username, ADMIN_ID, row["id"]),
            )
            bot_id = int(row["id"])
        else:
            if self.is_pg:
                ins = await self._fetchone(
                    """
                    INSERT INTO bots (tg_bot_id, token, name, username, owner_id, partner_percent, is_main, is_active)
                    VALUES (?, ?, 'Главный бот', ?, ?, 100.0, 1, 1)
                    RETURNING id
                    """,
                    (tg_bot_id, token, username, ADMIN_ID),
                )
                bot_id = int(ins["id"])  # type: ignore[index]
            else:
                async with self._sqlite_conn() as conn:
                    cur = await conn.execute(
                        """
                        INSERT INTO bots (tg_bot_id, token, name, username, owner_id, partner_percent, is_main, is_active)
                        VALUES (?, ?, 'Главный бот', ?, ?, 100.0, 1, 1)
                        """,
                        (tg_bot_id, token, username, ADMIN_ID),
                    )
                    await conn.commit()
                    bot_id = int(cur.lastrowid)

        # Seed default settings for main bot if missing
        defaults = {
            "sbp_bank": DEFAULT_SBP_BANK,
            "sbp_phone": DEFAULT_SBP_PHONE,
            "sbp_receiver": DEFAULT_SBP_RECEIVER,
            "crypto_wallet": DEFAULT_CRYPTO_WALLET,
            "support_username": SUPPORT_USERNAME,
            "reviews_url": REVIEWS_URL,
            "photo_welcome": WELCOME_PHOTO_ID,
            "photo_menu": MENU_PHOTO_ID,
        }
        for k, v in defaults.items():
            if v:
                await self.set_bot_setting_if_empty(bot_id, k, v)

        return (await self.get_bot_by_id(bot_id))  # type: ignore[return-value]

    async def add_partner_bot(
        self,
        name: str,
        token: str,
        tg_bot_id: int,
        username: str,
        owner_id: int,
        partner_percent: float,
    ) -> int:
        if self.is_pg:
            row = await self._fetchone(
                """
                INSERT INTO bots (tg_bot_id, token, name, username, owner_id, partner_percent, is_main, is_active)
                VALUES (?, ?, ?, ?, ?, ?, 0, 1)
                RETURNING id
                """,
                (tg_bot_id, token.strip(), name.strip(), username, owner_id, float(partner_percent)),
            )
            return int(row["id"])  # type: ignore[index]
        async with self._sqlite_conn() as conn:
            cur = await conn.execute(
                """
                INSERT INTO bots (tg_bot_id, token, name, username, owner_id, partner_percent, is_main, is_active)
                VALUES (?, ?, ?, ?, ?, ?, 0, 1)
                """,
                (tg_bot_id, token.strip(), name.strip(), username, owner_id, float(partner_percent)),
            )
            await conn.commit()
            return int(cur.lastrowid)

    async def get_bot_by_id(self, bot_id: int) -> Optional[dict[str, Any]]:
        return await self._fetchone("SELECT * FROM bots WHERE id = ?", (bot_id,))

    async def list_bots(self, only_partners: bool = False, only_active: bool = False) -> list[dict[str, Any]]:
        clauses = []
        if only_partners:
            clauses.append("is_main = 0")
        if only_active:
            clauses.append("is_active = 1")
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        return await self._fetchall(f"SELECT * FROM bots{where} ORDER BY is_main DESC, id ASC")

    async def set_bot_active(self, bot_id: int, is_active: bool) -> None:
        await self._execute(
            "UPDATE bots SET is_active = ? WHERE id = ?", (1 if is_active else 0, bot_id)
        )

    async def update_partner_percent(self, bot_id: int, percent: float) -> None:
        await self._execute(
            "UPDATE bots SET partner_percent = ? WHERE id = ?", (float(percent), bot_id)
        )

    async def mark_partner_debt_paid(self, bot_id: int) -> float:
        """Marks all currently owed owner share as paid. Returns amount cleared."""
        stats = await self.get_bot_detailed_stats(bot_id)
        owed = float(stats["owner_debt"])
        if owed > 0:
            await self._execute(
                "UPDATE bots SET debt_paid_total = debt_paid_total + ? WHERE id = ?",
                (owed, bot_id),
            )
        return owed

    async def delete_partner_bot(self, bot_id: int) -> list[dict[str, Any]]:
        accounts = await self._fetchall(
            "SELECT session_path, json_path FROM accounts WHERE bot_id = ?", (bot_id,)
        )
        await self._execute("DELETE FROM accounts WHERE bot_id = ?", (bot_id,))
        await self._execute("DELETE FROM channel_bots WHERE bot_id = ?", (bot_id,))
        await self._execute("DELETE FROM bot_settings WHERE bot_id = ?", (bot_id,))
        await self._execute("DELETE FROM countries WHERE bot_id = ?", (bot_id,))
        await self._execute("DELETE FROM deposits WHERE bot_id = ?", (bot_id,))
        await self._execute("DELETE FROM bot_users WHERE bot_id = ?", (bot_id,))
        await self._execute("DELETE FROM bots WHERE id = ? AND is_main = 0", (bot_id,))
        return accounts

    # ---------------- GLOBAL & PER-BOT SETTINGS ----------------

    async def get_setting(self, key: str, default: str = "") -> str:
        row = await self._fetchone("SELECT value FROM settings WHERE key = ?", (key,))
        return str(row["value"]) if row else default

    async def set_setting(self, key: str, value: str) -> None:
        await self._execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )

    async def get_bot_setting(self, bot_id: int, key: str, default: str = "") -> str:
        row = await self._fetchone(
            "SELECT value FROM bot_settings WHERE bot_id = ? AND key = ?", (bot_id, key)
        )
        return str(row["value"]) if row else default

    async def set_bot_setting(self, bot_id: int, key: str, value: str) -> None:
        await self._execute(
            "INSERT INTO bot_settings (bot_id, key, value) VALUES (?, ?, ?) "
            "ON CONFLICT(bot_id, key) DO UPDATE SET value = excluded.value",
            (bot_id, key, value),
        )

    async def set_bot_setting_if_empty(self, bot_id: int, key: str, value: str) -> None:
        cur = await self.get_bot_setting(bot_id, key, "")
        if not cur:
            await self.set_bot_setting(bot_id, key, value)

    async def get_requisites(self, bot_id: int) -> dict[str, str]:
        return {
            "sbp_bank": await self.get_bot_setting(bot_id, "sbp_bank", "Не указан"),
            "sbp_phone": await self.get_bot_setting(bot_id, "sbp_phone", "Не указан"),
            "sbp_receiver": await self.get_bot_setting(bot_id, "sbp_receiver", "Не указан"),
            "crypto_wallet": await self.get_bot_setting(bot_id, "crypto_wallet", ""),
            "support_username": await self.get_bot_setting(bot_id, "support_username", ""),
            "reviews_url": await self.get_bot_setting(bot_id, "reviews_url", ""),
        }

    async def get_bot_photos(self, bot_id: int) -> dict[str, str]:
        out: dict[str, str] = {}
        for key in PHOTO_SLIDES:
            out[key] = await self.get_bot_setting(bot_id, key, "")
        return out

    # ---------------- USERS (SCOPED PER BOT) ----------------

    async def register_user(
        self,
        bot_id: int,
        user_id: int,
        username: Optional[str] = None,
        referrer_id: Optional[int] = None,
    ) -> tuple[bool, bool]:
        existing = await self._fetchone(
            "SELECT user_id FROM bot_users WHERE bot_id = ? AND user_id = ?", (bot_id, user_id)
        )
        if existing:
            if username is not None:
                await self._execute(
                    "UPDATE bot_users SET username = ? WHERE bot_id = ? AND user_id = ?",
                    (username, bot_id, user_id),
                )
            return False, False

        valid_ref = None
        if referrer_id and referrer_id != user_id:
            ref = await self._fetchone(
                "SELECT user_id FROM bot_users WHERE bot_id = ? AND user_id = ?",
                (bot_id, referrer_id),
            )
            if ref:
                valid_ref = referrer_id

        await self._execute(
            "INSERT INTO bot_users (bot_id, user_id, username, referrer_id) VALUES (?, ?, ?, ?)",
            (bot_id, user_id, username, valid_ref),
        )
        return True, (valid_ref is not None)

    async def get_user(self, bot_id: int, user_id: int) -> Optional[dict[str, Any]]:
        return await self._fetchone(
            "SELECT * FROM bot_users WHERE bot_id = ? AND user_id = ?", (bot_id, user_id)
        )

    async def get_or_create_user(
        self, bot_id: int, user_id: int, username: Optional[str] = None
    ) -> dict[str, Any]:
        user = await self.get_user(bot_id, user_id)
        if not user:
            await self.register_user(bot_id, user_id, username)
            user = await self.get_user(bot_id, user_id)
        return user  # type: ignore[return-value]

    async def is_user_banned(self, bot_id: int, user_id: int) -> bool:
        row = await self._fetchone(
            "SELECT is_banned FROM bot_users WHERE bot_id = ? AND user_id = ?", (bot_id, user_id)
        )
        return bool(row and row["is_banned"] == 1)

    async def set_user_ban(self, bot_id: int, user_id: int, is_banned: bool) -> bool:
        cnt = await self._execute(
            "UPDATE bot_users SET is_banned = ? WHERE bot_id = ? AND user_id = ?",
            (1 if is_banned else 0, bot_id, user_id),
        )
        return cnt > 0

    async def add_balance(self, bot_id: int, user_id: int, delta: float) -> float:
        if self.is_pg:
            await self._execute(
                "INSERT INTO bot_users (bot_id, user_id) VALUES (?, ?) ON CONFLICT (bot_id, user_id) DO NOTHING",
                (bot_id, user_id),
            )
            row = await self._fetchone(
                "UPDATE bot_users SET balance = GREATEST(0.0, ROUND((balance + ?)::numeric, 2)::double precision) "
                "WHERE bot_id = ? AND user_id = ? RETURNING balance",
                (float(delta), bot_id, user_id),
            )
            return float(row["balance"]) if row else 0.0

        await self._execute(
            "INSERT OR IGNORE INTO bot_users (bot_id, user_id) VALUES (?, ?)", (bot_id, user_id)
        )
        await self._execute(
            "UPDATE bot_users SET balance = MAX(0.0, ROUND(balance + ?, 2)) WHERE bot_id = ? AND user_id = ?",
            (float(delta), bot_id, user_id),
        )
        row = await self._fetchone(
            "SELECT balance FROM bot_users WHERE bot_id = ? AND user_id = ?", (bot_id, user_id)
        )
        return float(row["balance"]) if row else 0.0

    async def deduct_balance_atomic(self, bot_id: int, user_id: int, amount: float) -> bool:
        if self.is_pg:
            cnt = await self._execute(
                "UPDATE bot_users SET balance = ROUND((balance - ?)::numeric, 2)::double precision "
                "WHERE bot_id = ? AND user_id = ? AND balance >= ?",
                (float(amount), bot_id, user_id, float(amount)),
            )
            return cnt == 1

        cnt = await self._execute(
            "UPDATE bot_users SET balance = ROUND(balance - ?, 2) "
            "WHERE bot_id = ? AND user_id = ? AND balance >= ?",
            (float(amount), bot_id, user_id, float(amount)),
        )
        return cnt == 1

    async def add_referral_bonus(self, bot_id: int, referrer_id: int, bonus: float) -> None:
        if self.is_pg:
            await self._execute(
                "UPDATE bot_users SET "
                "balance = ROUND((balance + ?)::numeric, 2)::double precision, "
                "referral_balance = ROUND((referral_balance + ?)::numeric, 2)::double precision "
                "WHERE bot_id = ? AND user_id = ?",
                (float(bonus), float(bonus), bot_id, referrer_id),
            )
        else:
            await self._execute(
                "UPDATE bot_users SET balance = ROUND(balance + ?, 2), "
                "referral_balance = ROUND(referral_balance + ?, 2) WHERE bot_id = ? AND user_id = ?",
                (float(bonus), float(bonus), bot_id, referrer_id),
            )

    async def get_referrals_count(self, bot_id: int, user_id: int) -> int:
        row = await self._fetchone(
            "SELECT COUNT(*) AS cnt FROM bot_users WHERE bot_id = ? AND referrer_id = ?",
            (bot_id, user_id),
        )
        return int(row["cnt"]) if row else 0

    async def get_all_user_ids(self, bot_id: int) -> list[int]:
        rows = await self._fetchall("SELECT user_id FROM bot_users WHERE bot_id = ?", (bot_id,))
        return [int(r["user_id"]) for r in rows]

    # ---------------- COUNTRIES (SCOPED PER BOT) ----------------

    async def add_country(self, bot_id: int, name: str, flag: str, price: float) -> int:
        if self.is_pg:
            row = await self._fetchone(
                "INSERT INTO countries (bot_id, name, flag, price) VALUES (?, ?, ?, ?) RETURNING id",
                (bot_id, name.strip(), flag.strip(), float(price)),
            )
            return int(row["id"])  # type: ignore[index]
        async with self._sqlite_conn() as conn:
            cur = await conn.execute(
                "INSERT INTO countries (bot_id, name, flag, price) VALUES (?, ?, ?, ?)",
                (bot_id, name.strip(), flag.strip(), float(price)),
            )
            await conn.commit()
            return int(cur.lastrowid)

    async def update_country_price(self, bot_id: int, country_id: int, price: float) -> bool:
        cnt = await self._execute(
            "UPDATE countries SET price = ? WHERE id = ? AND bot_id = ?",
            (float(price), country_id, bot_id),
        )
        return cnt > 0

    async def delete_country(self, bot_id: int, country_id: int) -> list[dict[str, Any]]:
        accounts = await self._fetchall(
            "SELECT session_path, json_path FROM accounts WHERE country_id = ? AND bot_id = ?",
            (country_id, bot_id),
        )
        await self._execute(
            "DELETE FROM countries WHERE id = ? AND bot_id = ?", (country_id, bot_id)
        )
        return accounts

    async def get_country(self, bot_id: int, country_id: int) -> Optional[dict[str, Any]]:
        return await self._fetchone(
            """
            SELECT c.*,
                   (SELECT COUNT(*) FROM accounts a
                    WHERE a.country_id = c.id AND a.bot_id = c.bot_id AND a.status = 'available') AS stock
            FROM countries c
            WHERE c.id = ? AND c.bot_id = ?
            """,
            (country_id, bot_id),
        )

    async def list_countries(self, bot_id: int, only_in_stock: bool = False) -> list[dict[str, Any]]:
        query = """
            SELECT c.*,
                   (SELECT COUNT(*) FROM accounts a
                    WHERE a.country_id = c.id AND a.bot_id = c.bot_id AND a.status = 'available') AS stock
            FROM countries c
            WHERE c.bot_id = ?
        """
        if only_in_stock:
            query += (
                " AND (SELECT COUNT(*) FROM accounts a "
                "WHERE a.country_id = c.id AND a.bot_id = c.bot_id AND a.status = 'available') > 0"
            )
        query += " ORDER BY c.id ASC"
        return await self._fetchall(query, (bot_id,))

    # ---------------- ACCOUNTS (SCOPED PER BOT + CLOUD BLOB STORAGE) ----------------

    async def add_account(
        self,
        bot_id: int,
        country_id: int,
        phone: str,
        session_path: str = "",
        json_path: str = "",
        twofa_password: str = "",
        session_data: Optional[bytes] = None,
        json_data: str = "",
    ) -> int:
        if session_data is None and session_path and Path(session_path).exists():
            session_data = Path(session_path).read_bytes()
        if not json_data and json_path and Path(json_path).exists():
            json_data = Path(json_path).read_text(encoding="utf-8", errors="ignore")

        params = (
            bot_id,
            country_id,
            format_phone(phone),
            twofa_password or "",
            session_path or "",
            json_path or "",
            session_data,
            json_data or "",
        )
        if self.is_pg:
            row = await self._fetchone(
                """
                INSERT INTO accounts
                    (bot_id, country_id, phone, twofa_password, session_path, json_path, session_data, json_data, status, last_checked_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'available', CURRENT_TIMESTAMP)
                RETURNING id
                """,
                params,
            )
            return int(row["id"])  # type: ignore[index]

        async with self._sqlite_conn() as conn:
            cur = await conn.execute(
                """
                INSERT INTO accounts
                    (bot_id, country_id, phone, twofa_password, session_path, json_path, session_data, json_data, status, last_checked_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'available', CURRENT_TIMESTAMP)
                """,
                params,
            )
            await conn.commit()
            return int(cur.lastrowid)

    async def sync_account_session_from_disk(
        self, account_id: int, session_path: str, json_path: str = "", touch_checked: bool = True
    ) -> None:
        """Persists updated Telethon .session SQLite bytes back to DB so salts/seq_no never go stale."""
        if not session_path or not Path(session_path).exists():
            return
        try:
            s_bytes = Path(session_path).read_bytes()
        except Exception:
            return
        j_text = ""
        if json_path and Path(json_path).exists():
            try:
                j_text = Path(json_path).read_text(encoding="utf-8", errors="ignore")
            except Exception:
                pass
        if touch_checked:
            if j_text:
                await self._execute(
                    "UPDATE accounts SET session_data = ?, json_data = ?, last_checked_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (s_bytes, j_text, account_id),
                )
            else:
                await self._execute(
                    "UPDATE accounts SET session_data = ?, last_checked_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (s_bytes, account_id),
                )
        else:
            await self._execute(
                "UPDATE accounts SET session_data = ? WHERE id = ?",
                (s_bytes, account_id),
            )

    async def reserve_next_account(self, bot_id: int, country_id: int) -> Optional[dict[str, Any]]:
        if self.is_pg:
            pool = await self._get_pg_pool()
            async with pool.acquire() as conn:
                async with conn.transaction():
                    row = await conn.fetchrow(
                        """
                        SELECT a.*, c.name AS country_name, c.flag AS country_flag, c.price AS country_price
                        FROM accounts a
                        JOIN countries c ON c.id = a.country_id
                        WHERE a.bot_id = $1 AND a.country_id = $2 AND a.status = 'available'
                        ORDER BY a.id ASC
                        FOR UPDATE OF a SKIP LOCKED
                        LIMIT 1
                        """,
                        bot_id,
                        country_id,
                    )
                    if not row:
                        return None
                    await conn.execute(
                        "UPDATE accounts SET status = 'reserved' WHERE id = $1", row["id"]
                    )
                    return dict(row)

        async with self._sqlite_conn() as conn:
            await conn.execute("BEGIN IMMEDIATE")
            cur = await conn.execute(
                """
                SELECT a.*, c.name AS country_name, c.flag AS country_flag, c.price AS country_price
                FROM accounts a
                JOIN countries c ON c.id = a.country_id
                WHERE a.bot_id = ? AND a.country_id = ? AND a.status = 'available'
                ORDER BY a.id ASC
                LIMIT 1
                """,
                (bot_id, country_id),
            )
            row = await cur.fetchone()
            if not row:
                await conn.rollback()
                return None
            await conn.execute("UPDATE accounts SET status = 'reserved' WHERE id = ?", (row["id"],))
            await conn.commit()
            return dict(row)

    async def mark_account_sold(
        self, bot_id: int, account_id: int, buyer_id: int, price: float
    ) -> None:
        await self._execute(
            """
            UPDATE accounts
            SET status = 'sold', buyer_id = ?, sold_price = ?, sold_at = CURRENT_TIMESTAMP
            WHERE id = ? AND bot_id = ?
            """,
            (buyer_id, float(price), account_id, bot_id),
        )
        await self._execute(
            "UPDATE bot_users SET bought_count = bought_count + 1 WHERE bot_id = ? AND user_id = ?",
            (bot_id, buyer_id),
        )

    async def set_account_status(self, account_id: int, status: str) -> None:
        await self._execute("UPDATE accounts SET status = ? WHERE id = ?", (status, account_id))

    async def clear_country_accounts(self, bot_id: int, country_id: int) -> list[dict[str, Any]]:
        """Deletes all available/reserved/invalid accounts in a country (keeps sold history & country)."""
        rows = await self._fetchall(
            "SELECT session_path, json_path FROM accounts WHERE bot_id = ? AND country_id = ? AND status != 'sold'",
            (bot_id, country_id),
        )
        await self._execute(
            "DELETE FROM accounts WHERE bot_id = ? AND country_id = ? AND status != 'sold'",
            (bot_id, country_id),
        )
        return rows

    async def clear_all_available_accounts(self, bot_id: int) -> list[dict[str, Any]]:
        """Deletes all unsold accounts across all countries of this bot."""
        rows = await self._fetchall(
            "SELECT session_path, json_path FROM accounts WHERE bot_id = ? AND status != 'sold'",
            (bot_id,),
        )
        await self._execute(
            "DELETE FROM accounts WHERE bot_id = ? AND status != 'sold'",
            (bot_id,),
        )
        return rows

    async def mark_session_closed(self, account_id: int) -> None:
        await self._execute(
            "UPDATE accounts SET session_closed = 1, session_data = NULL, json_data = '' WHERE id = ?",
            (account_id,),
        )

    async def get_account_by_id(self, bot_id: int, account_id: int) -> Optional[dict[str, Any]]:
        return await self._fetchone(
            """
            SELECT a.*, c.name AS country_name, c.flag AS country_flag, c.price AS country_price
            FROM accounts a
            JOIN countries c ON c.id = a.country_id
            WHERE a.id = ? AND a.bot_id = ?
            """,
            (account_id, bot_id),
        )

    async def get_user_orders(
        self, bot_id: int, user_id: int, limit: int = 10
    ) -> list[dict[str, Any]]:
        return await self._fetchall(
            """
            SELECT a.*, c.name AS country_name, c.flag AS country_flag
            FROM accounts a
            JOIN countries c ON c.id = a.country_id
            WHERE a.bot_id = ? AND a.buyer_id = ? AND a.status = 'sold'
            ORDER BY a.sold_at DESC
            LIMIT ?
            """,
            (bot_id, user_id, limit),
        )

    async def get_available_accounts(
        self, bot_id: int, country_id: Optional[int] = None
    ) -> list[dict[str, Any]]:
        if country_id is not None:
            return await self._fetchall(
                """
                SELECT a.*, c.name AS country_name, c.flag AS country_flag
                FROM accounts a
                JOIN countries c ON c.id = a.country_id
                WHERE a.bot_id = ? AND a.status = 'available' AND a.country_id = ?
                ORDER BY a.id ASC
                """,
                (bot_id, country_id),
            )
        return await self._fetchall(
            """
            SELECT a.*, c.name AS country_name, c.flag AS country_flag
            FROM accounts a
            JOIN countries c ON c.id = a.country_id
            WHERE a.bot_id = ? AND a.status = 'available'
            ORDER BY a.id ASC
            """,
            (bot_id,),
        )

    # ---------------- DEPOSITS (SCOPED PER BOT) ----------------

    async def create_deposit(self, bot_id: int, user_id: int, amount: float, method: str) -> int:
        if self.is_pg:
            row = await self._fetchone(
                "INSERT INTO deposits (bot_id, user_id, amount, method, status) VALUES (?, ?, ?, ?, 'pending') RETURNING id",
                (bot_id, user_id, float(amount), method),
            )
            return int(row["id"])  # type: ignore[index]
        async with self._sqlite_conn() as conn:
            cur = await conn.execute(
                "INSERT INTO deposits (bot_id, user_id, amount, method, status) VALUES (?, ?, ?, ?, 'pending')",
                (bot_id, user_id, float(amount), method),
            )
            await conn.commit()
            return int(cur.lastrowid)

    async def process_deposit_atomic(
        self, bot_id: int, deposit_id: int, approve: bool
    ) -> Optional[dict[str, Any]]:
        new_status = "approved" if approve else "rejected"
        if self.is_pg:
            pool = await self._get_pg_pool()
            async with pool.acquire() as conn:
                async with conn.transaction():
                    row = await conn.fetchrow(
                        "SELECT * FROM deposits WHERE id = $1 AND bot_id = $2 AND status = 'pending' FOR UPDATE",
                        deposit_id,
                        bot_id,
                    )
                    if not row:
                        return None
                    await conn.execute(
                        "UPDATE deposits SET status = $1, processed_at = CURRENT_TIMESTAMP WHERE id = $2",
                        new_status,
                        deposit_id,
                    )
                    if approve:
                        await conn.execute(
                            "UPDATE bot_users SET balance = ROUND((balance + $1)::numeric, 2)::double precision "
                            "WHERE bot_id = $2 AND user_id = $3",
                            float(row["amount"]),
                            bot_id,
                            int(row["user_id"]),
                        )
                    return dict(row)

        async with self._sqlite_conn() as conn:
            await conn.execute("BEGIN IMMEDIATE")
            cur = await conn.execute(
                "SELECT * FROM deposits WHERE id = ? AND bot_id = ? AND status = 'pending'",
                (deposit_id, bot_id),
            )
            row = await cur.fetchone()
            if not row:
                await conn.rollback()
                return None
            await conn.execute(
                "UPDATE deposits SET status = ?, processed_at = CURRENT_TIMESTAMP WHERE id = ?",
                (new_status, deposit_id),
            )
            if approve:
                await conn.execute(
                    "UPDATE bot_users SET balance = ROUND(balance + ?, 2) WHERE bot_id = ? AND user_id = ?",
                    (float(row["amount"]), bot_id, int(row["user_id"])),
                )
            await conn.commit()
            return dict(row)

    # ---------------- CHANNELS (SUPER-ADMIN CONTROLLED, PER-BOT TARGETING) ----------------

    async def get_channels(self) -> list[dict[str, Any]]:
        return await self._fetchall("SELECT * FROM channels ORDER BY channel_id ASC")

    async def get_channels_for_bot(self, bot_id: int) -> list[dict[str, Any]]:
        return await self._fetchall(
            """
            SELECT c.*
            FROM channels c
            JOIN channel_bots cb ON cb.channel_id = c.channel_id
            WHERE cb.bot_id = ?
            ORDER BY c.channel_id ASC
            """,
            (bot_id,),
        )

    async def get_bot_ids_for_channel(self, channel_id: int) -> set[int]:
        rows = await self._fetchall(
            "SELECT bot_id FROM channel_bots WHERE channel_id = ?", (channel_id,)
        )
        return {int(r["bot_id"]) for r in rows}

    async def toggle_channel_for_bot(self, channel_id: int, bot_id: int) -> bool:
        """Toggles whether a channel is required in bot_id. Returns True if now enabled."""
        existing = await self._fetchone(
            "SELECT 1 AS x FROM channel_bots WHERE channel_id = ? AND bot_id = ?",
            (channel_id, bot_id),
        )
        if existing:
            await self._execute(
                "DELETE FROM channel_bots WHERE channel_id = ? AND bot_id = ?",
                (channel_id, bot_id),
            )
            return False
        await self._execute(
            "INSERT INTO channel_bots (channel_id, bot_id) VALUES (?, ?)",
            (channel_id, bot_id),
        )
        return True

    async def add_channel(
        self, channel_id: int, channel_name: str, channel_url: str, bot_ids: Optional[list[int]] = None
    ) -> None:
        if self.is_pg:
            await self._execute(
                "INSERT INTO channels (channel_id, channel_name, channel_url) VALUES (?, ?, ?) "
                "ON CONFLICT (channel_id) DO UPDATE SET channel_name = excluded.channel_name, channel_url = excluded.channel_url",
                (channel_id, channel_name, channel_url),
            )
        else:
            await self._execute(
                "INSERT OR REPLACE INTO channels (channel_id, channel_name, channel_url) VALUES (?, ?, ?)",
                (channel_id, channel_name, channel_url),
            )
        if bot_ids:
            for bid in bot_ids:
                if self.is_pg:
                    await self._execute(
                        "INSERT INTO channel_bots (channel_id, bot_id) VALUES (?, ?) ON CONFLICT DO NOTHING",
                        (channel_id, bid),
                    )
                else:
                    await self._execute(
                        "INSERT OR IGNORE INTO channel_bots (channel_id, bot_id) VALUES (?, ?)",
                        (channel_id, bid),
                    )

    async def delete_channel(self, channel_id: int) -> None:
        await self._execute("DELETE FROM channels WHERE channel_id = ?", (channel_id,))

    # ---------------- VPN SERVERS ----------------

    async def add_vpn_servers(self, servers: list[tuple[str, str, str]]) -> tuple[int, int]:
        added = 0
        duplicates = 0
        for name, uri, protocol in servers:
            if self.is_pg:
                cnt = await self._execute(
                    "INSERT INTO vpn_servers (name, uri, protocol) VALUES (?, ?, ?) "
                    "ON CONFLICT (uri) DO NOTHING",
                    (name[:80], uri.strip(), protocol.lower()),
                )
            else:
                cnt = await self._execute(
                    "INSERT OR IGNORE INTO vpn_servers (name, uri, protocol) VALUES (?, ?, ?)",
                    (name[:80], uri.strip(), protocol.lower()),
                )
            if cnt == 1:
                added += 1
            else:
                duplicates += 1
        return added, duplicates

    async def list_vpn_servers(self) -> list[dict[str, Any]]:
        return await self._fetchall("SELECT * FROM vpn_servers ORDER BY id ASC")

    async def get_vpn_server(self, server_id: int) -> Optional[dict[str, Any]]:
        return await self._fetchone("SELECT * FROM vpn_servers WHERE id = ?", (server_id,))

    async def delete_vpn_server(self, server_id: int) -> bool:
        return (await self._execute("DELETE FROM vpn_servers WHERE id = ?", (server_id,))) > 0

    async def delete_all_vpn_servers(self) -> int:
        return await self._execute("DELETE FROM vpn_servers")

    async def record_vpn_success(self, server_id: int) -> None:
        await self._execute("UPDATE vpn_servers SET fail_count = 0 WHERE id = ?", (server_id,))

    async def record_vpn_failure(
        self, server_id: int, max_fails: int = 3
    ) -> tuple[int, bool]:
        if self.is_pg:
            pool = await self._get_pg_pool()
            async with pool.acquire() as conn:
                async with conn.transaction():
                    row = await conn.fetchrow(
                        "SELECT fail_count FROM vpn_servers WHERE id = $1 FOR UPDATE", server_id
                    )
                    if not row:
                        return 0, False
                    new_fails = int(row["fail_count"]) + 1
                    if new_fails >= max_fails:
                        await conn.execute("DELETE FROM vpn_servers WHERE id = $1", server_id)
                        return new_fails, True
                    await conn.execute(
                        "UPDATE vpn_servers SET fail_count = $1 WHERE id = $2", new_fails, server_id
                    )
                    return new_fails, False

        async with self._sqlite_conn() as conn:
            await conn.execute("BEGIN IMMEDIATE")
            cur = await conn.execute(
                "SELECT fail_count FROM vpn_servers WHERE id = ?", (server_id,)
            )
            row = await cur.fetchone()
            if not row:
                await conn.rollback()
                return 0, False
            new_fails = int(row["fail_count"]) + 1
            if new_fails >= max_fails:
                await conn.execute("DELETE FROM vpn_servers WHERE id = ?", (server_id,))
                await conn.commit()
                return new_fails, True
            await conn.execute(
                "UPDATE vpn_servers SET fail_count = ? WHERE id = ?", (new_fails, server_id)
            )
            await conn.commit()
            return new_fails, False

    # ---------------- DETAILED STATS (PER BOT) ----------------

    async def get_bot_detailed_stats(self, bot_id: int) -> dict[str, Any]:
        bot_row = await self.get_bot_by_id(bot_id)
        partner_percent = float(bot_row["partner_percent"]) if bot_row else 100.0
        debt_paid = float(bot_row["debt_paid_total"]) if bot_row else 0.0

        week_cond = (
            "created_at >= NOW() - INTERVAL '7 days'"
            if self.is_pg
            else "created_at >= datetime('now', '-7 days')"
        )
        day_cond = (
            "created_at >= NOW() - INTERVAL '1 day'"
            if self.is_pg
            else "created_at >= datetime('now', '-1 day')"
        )
        dep_week_cond = (
            "processed_at >= NOW() - INTERVAL '7 days'"
            if self.is_pg
            else "processed_at >= datetime('now', '-7 days')"
        )

        u_all = await self._fetchone("SELECT COUNT(*) AS c FROM bot_users WHERE bot_id = ?", (bot_id,))
        u_week = await self._fetchone(
            f"SELECT COUNT(*) AS c FROM bot_users WHERE bot_id = ? AND {week_cond}", (bot_id,)
        )
        u_day = await self._fetchone(
            f"SELECT COUNT(*) AS c FROM bot_users WHERE bot_id = ? AND {day_cond}", (bot_id,)
        )
        refs = await self._fetchone(
            "SELECT COUNT(*) AS c FROM bot_users WHERE bot_id = ? AND referrer_id IS NOT NULL",
            (bot_id,),
        )
        avail = await self._fetchone(
            "SELECT COUNT(*) AS c FROM accounts WHERE bot_id = ? AND status = 'available'", (bot_id,)
        )
        sold = await self._fetchone(
            "SELECT COUNT(*) AS c, COALESCE(SUM(sold_price), 0) AS rev FROM accounts WHERE bot_id = ? AND status = 'sold'",
            (bot_id,),
        )
        deps_all = await self._fetchone(
            "SELECT COUNT(*) AS c, COALESCE(SUM(amount), 0) AS total FROM deposits WHERE bot_id = ? AND status = 'approved'",
            (bot_id,),
        )
        deps_week = await self._fetchone(
            f"SELECT COUNT(*) AS c, COALESCE(SUM(amount), 0) AS total FROM deposits WHERE bot_id = ? AND status = 'approved' AND {dep_week_cond}",
            (bot_id,),
        )
        deps_pending = await self._fetchone(
            "SELECT COUNT(*) AS c FROM deposits WHERE bot_id = ? AND status = 'pending'", (bot_id,)
        )

        total_deposits = round(float(deps_all["total"]), 2) if deps_all else 0.0
        week_deposits = round(float(deps_week["total"]), 2) if deps_week else 0.0
        partner_share = round(total_deposits * (partner_percent / 100.0), 2)
        owner_total_share = round(total_deposits * ((100.0 - partner_percent) / 100.0), 2)
        owner_debt = round(max(0.0, owner_total_share - debt_paid), 2)

        return {
            "users_total": int(u_all["c"]) if u_all else 0,
            "users_week": int(u_week["c"]) if u_week else 0,
            "users_day": int(u_day["c"]) if u_day else 0,
            "referrals": int(refs["c"]) if refs else 0,
            "available_accounts": int(avail["c"]) if avail else 0,
            "sold_accounts": int(sold["c"]) if sold else 0,
            "sales_revenue": round(float(sold["rev"]), 2) if sold else 0.0,
            "deposits_count": int(deps_all["c"]) if deps_all else 0,
            "deposits_total": total_deposits,
            "deposits_week_count": int(deps_week["c"]) if deps_week else 0,
            "deposits_week_total": week_deposits,
            "pending_deposits": int(deps_pending["c"]) if deps_pending else 0,
            "partner_percent": partner_percent,
            "partner_share": partner_share,
            "owner_total_share": owner_total_share,
            "owner_debt": owner_debt,
            "debt_paid_total": round(debt_paid, 2),
        }


db = Database()
