import re
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator, Optional

import aiosqlite

from config import (
    DATABASE_URL,
    DB_PATH,
    DEFAULT_CRYPTO_WALLET,
    DEFAULT_SBP_BANK,
    DEFAULT_SBP_PHONE,
    DEFAULT_SBP_RECEIVER,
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
            self._pg_pool = await asyncpg.create_pool(dsn=dsn, min_size=1, max_size=5)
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
                # asyncpg returns e.g. 'UPDATE 1' or 'DELETE 3'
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

        defaults = {
            "sbp_bank": DEFAULT_SBP_BANK,
            "sbp_phone": DEFAULT_SBP_PHONE,
            "sbp_receiver": DEFAULT_SBP_RECEIVER,
            "crypto_wallet": DEFAULT_CRYPTO_WALLET,
        }
        for k, v in defaults.items():
            if self.is_pg:
                await self._execute(
                    "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT (key) DO NOTHING",
                    (k, v),
                )
            else:
                await self._execute(
                    "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
                    (k, v),
                )

    async def _init_postgres(self) -> None:
        pool = await self._get_pg_pool()
        async with pool.acquire() as conn:
            await conn.execute(
                """
                CREATE TABLE IF NOT EXISTS users (
                    user_id BIGINT PRIMARY KEY,
                    username TEXT,
                    balance DOUBLE PRECISION DEFAULT 0.0,
                    bought_count INTEGER DEFAULT 0,
                    is_banned INTEGER DEFAULT 0,
                    referrer_id BIGINT DEFAULT NULL,
                    referral_balance DOUBLE PRECISION DEFAULT 0.0,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS countries (
                    id SERIAL PRIMARY KEY,
                    name TEXT NOT NULL UNIQUE,
                    flag TEXT NOT NULL DEFAULT '🌍',
                    price DOUBLE PRECISION NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS accounts (
                    id SERIAL PRIMARY KEY,
                    country_id INTEGER NOT NULL REFERENCES countries(id) ON DELETE CASCADE,
                    phone TEXT NOT NULL,
                    twofa_password TEXT DEFAULT '',
                    session_path TEXT NOT NULL DEFAULT '',
                    json_path TEXT DEFAULT '',
                    session_data BYTEA DEFAULT NULL,
                    json_data TEXT DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'available',
                    buyer_id BIGINT DEFAULT NULL REFERENCES users(user_id),
                    sold_price DOUBLE PRECISION DEFAULT NULL,
                    sold_at TIMESTAMP DEFAULT NULL,
                    session_closed INTEGER DEFAULT 0,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );

                CREATE INDEX IF NOT EXISTS idx_accounts_country_status
                    ON accounts (country_id, status);

                CREATE INDEX IF NOT EXISTS idx_accounts_buyer
                    ON accounts (buyer_id, sold_at DESC);

                CREATE TABLE IF NOT EXISTS deposits (
                    id SERIAL PRIMARY KEY,
                    user_id BIGINT NOT NULL REFERENCES users(user_id),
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

    async def _init_sqlite(self) -> None:
        async with self._sqlite_conn() as conn:
            await conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    user_id INTEGER PRIMARY KEY,
                    username TEXT,
                    balance REAL DEFAULT 0.0,
                    bought_count INTEGER DEFAULT 0,
                    is_banned INTEGER DEFAULT 0,
                    referrer_id INTEGER DEFAULT NULL,
                    referral_balance REAL DEFAULT 0.0,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS countries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL UNIQUE,
                    flag TEXT NOT NULL DEFAULT '🌍',
                    price REAL NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS accounts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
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
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (country_id) REFERENCES countries (id) ON DELETE CASCADE,
                    FOREIGN KEY (buyer_id) REFERENCES users (user_id)
                );

                CREATE INDEX IF NOT EXISTS idx_accounts_country_status
                    ON accounts (country_id, status);

                CREATE INDEX IF NOT EXISTS idx_accounts_buyer
                    ON accounts (buyer_id, sold_at DESC);

                CREATE TABLE IF NOT EXISTS deposits (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    amount REAL NOT NULL,
                    method TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    processed_at TIMESTAMP DEFAULT NULL,
                    FOREIGN KEY (user_id) REFERENCES users (user_id)
                );

                CREATE TABLE IF NOT EXISTS channels (
                    channel_id INTEGER PRIMARY KEY,
                    channel_name TEXT NOT NULL,
                    channel_url TEXT NOT NULL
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
            # Auto-migrate existing SQLite DBs missing session_data / json_data
            cur = await conn.execute("PRAGMA table_info(accounts)")
            cols = {r["name"] for r in await cur.fetchall()}
            if "session_data" not in cols:
                await conn.execute("ALTER TABLE accounts ADD COLUMN session_data BLOB DEFAULT NULL")
            if "json_data" not in cols:
                await conn.execute("ALTER TABLE accounts ADD COLUMN json_data TEXT DEFAULT ''")
            await conn.commit()

    # ---------------- SETTINGS ----------------

    async def get_setting(self, key: str, default: str = "") -> str:
        row = await self._fetchone("SELECT value FROM settings WHERE key = ?", (key,))
        return str(row["value"]) if row else default

    async def set_setting(self, key: str, value: str) -> None:
        await self._execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )

    async def get_requisites(self) -> dict[str, str]:
        return {
            "sbp_bank": await self.get_setting("sbp_bank", DEFAULT_SBP_BANK),
            "sbp_phone": await self.get_setting("sbp_phone", DEFAULT_SBP_PHONE),
            "sbp_receiver": await self.get_setting("sbp_receiver", DEFAULT_SBP_RECEIVER),
            "crypto_wallet": await self.get_setting("crypto_wallet", DEFAULT_CRYPTO_WALLET),
        }

    # ---------------- USERS ----------------

    async def register_user(
        self,
        user_id: int,
        username: Optional[str] = None,
        referrer_id: Optional[int] = None,
    ) -> tuple[bool, bool]:
        existing = await self._fetchone("SELECT user_id FROM users WHERE user_id = ?", (user_id,))
        if existing:
            if username is not None:
                await self._execute(
                    "UPDATE users SET username = ? WHERE user_id = ?", (username, user_id)
                )
            return False, False

        valid_ref = None
        if referrer_id and referrer_id != user_id:
            ref = await self._fetchone(
                "SELECT user_id FROM users WHERE user_id = ?", (referrer_id,)
            )
            if ref:
                valid_ref = referrer_id

        await self._execute(
            "INSERT INTO users (user_id, username, referrer_id) VALUES (?, ?, ?)",
            (user_id, username, valid_ref),
        )
        return True, (valid_ref is not None)

    async def get_user(self, user_id: int) -> Optional[dict[str, Any]]:
        return await self._fetchone("SELECT * FROM users WHERE user_id = ?", (user_id,))

    async def get_or_create_user(
        self, user_id: int, username: Optional[str] = None
    ) -> dict[str, Any]:
        user = await self.get_user(user_id)
        if not user:
            await self.register_user(user_id, username)
            user = await self.get_user(user_id)
        return user  # type: ignore[return-value]

    async def is_user_banned(self, user_id: int) -> bool:
        row = await self._fetchone("SELECT is_banned FROM users WHERE user_id = ?", (user_id,))
        return bool(row and row["is_banned"] == 1)

    async def set_user_ban(self, user_id: int, is_banned: bool) -> bool:
        cnt = await self._execute(
            "UPDATE users SET is_banned = ? WHERE user_id = ?",
            (1 if is_banned else 0, user_id),
        )
        return cnt > 0

    async def add_balance(self, user_id: int, delta: float) -> float:
        if self.is_pg:
            await self._execute(
                "INSERT INTO users (user_id) VALUES (?) ON CONFLICT (user_id) DO NOTHING",
                (user_id,),
            )
            row = await self._fetchone(
                "UPDATE users SET balance = GREATEST(0.0, ROUND((balance + ?)::numeric, 2)::double precision) "
                "WHERE user_id = ? RETURNING balance",
                (float(delta), user_id),
            )
            return float(row["balance"]) if row else 0.0

        await self._execute("INSERT OR IGNORE INTO users (user_id) VALUES (?)", (user_id,))
        await self._execute(
            "UPDATE users SET balance = MAX(0.0, ROUND(balance + ?, 2)) WHERE user_id = ?",
            (float(delta), user_id),
        )
        row = await self._fetchone("SELECT balance FROM users WHERE user_id = ?", (user_id,))
        return float(row["balance"]) if row else 0.0

    async def deduct_balance_atomic(self, user_id: int, amount: float) -> bool:
        if self.is_pg:
            cnt = await self._execute(
                "UPDATE users SET balance = ROUND((balance - ?)::numeric, 2)::double precision "
                "WHERE user_id = ? AND balance >= ?",
                (float(amount), user_id, float(amount)),
            )
            return cnt == 1

        cnt = await self._execute(
            "UPDATE users SET balance = ROUND(balance - ?, 2) "
            "WHERE user_id = ? AND balance >= ?",
            (float(amount), user_id, float(amount)),
        )
        return cnt == 1

    async def add_referral_bonus(self, referrer_id: int, bonus: float) -> None:
        if self.is_pg:
            await self._execute(
                "UPDATE users SET "
                "balance = ROUND((balance + ?)::numeric, 2)::double precision, "
                "referral_balance = ROUND((referral_balance + ?)::numeric, 2)::double precision "
                "WHERE user_id = ?",
                (float(bonus), float(bonus), referrer_id),
            )
        else:
            await self._execute(
                "UPDATE users SET balance = ROUND(balance + ?, 2), "
                "referral_balance = ROUND(referral_balance + ?, 2) WHERE user_id = ?",
                (float(bonus), float(bonus), referrer_id),
            )

    async def get_referrals_count(self, user_id: int) -> int:
        row = await self._fetchone(
            "SELECT COUNT(*) AS cnt FROM users WHERE referrer_id = ?", (user_id,)
        )
        return int(row["cnt"]) if row else 0

    async def get_all_user_ids(self) -> list[int]:
        rows = await self._fetchall("SELECT user_id FROM users")
        return [int(r["user_id"]) for r in rows]

    # ---------------- COUNTRIES ----------------

    async def add_country(self, name: str, flag: str, price: float) -> int:
        if self.is_pg:
            row = await self._fetchone(
                "INSERT INTO countries (name, flag, price) VALUES (?, ?, ?) RETURNING id",
                (name.strip(), flag.strip(), float(price)),
            )
            return int(row["id"])  # type: ignore[index]
        async with self._sqlite_conn() as conn:
            cur = await conn.execute(
                "INSERT INTO countries (name, flag, price) VALUES (?, ?, ?)",
                (name.strip(), flag.strip(), float(price)),
            )
            await conn.commit()
            return int(cur.lastrowid)

    async def update_country_price(self, country_id: int, price: float) -> bool:
        cnt = await self._execute(
            "UPDATE countries SET price = ? WHERE id = ?", (float(price), country_id)
        )
        return cnt > 0

    async def delete_country(self, country_id: int) -> list[dict[str, Any]]:
        accounts = await self._fetchall(
            "SELECT session_path, json_path FROM accounts WHERE country_id = ?", (country_id,)
        )
        await self._execute("DELETE FROM countries WHERE id = ?", (country_id,))
        return accounts

    async def get_country(self, country_id: int) -> Optional[dict[str, Any]]:
        return await self._fetchone(
            """
            SELECT c.*,
                   (SELECT COUNT(*) FROM accounts a
                    WHERE a.country_id = c.id AND a.status = 'available') AS stock
            FROM countries c
            WHERE c.id = ?
            """,
            (country_id,),
        )

    async def list_countries(self, only_in_stock: bool = False) -> list[dict[str, Any]]:
        query = """
            SELECT c.*,
                   (SELECT COUNT(*) FROM accounts a
                    WHERE a.country_id = c.id AND a.status = 'available') AS stock
            FROM countries c
        """
        if only_in_stock:
            query += (
                " WHERE (SELECT COUNT(*) FROM accounts a "
                "WHERE a.country_id = c.id AND a.status = 'available') > 0"
            )
        query += " ORDER BY c.id ASC"
        return await self._fetchall(query)

    # ---------------- ACCOUNTS (STOCK & ORDERS + CLOUD BLOB STORAGE) ----------------

    async def add_account(
        self,
        country_id: int,
        phone: str,
        session_path: str = "",
        json_path: str = "",
        twofa_password: str = "",
        session_data: Optional[bytes] = None,
        json_data: str = "",
    ) -> int:
        # Auto-read bytes from disk if caller passed paths without raw bytes
        if session_data is None and session_path and Path(session_path).exists():
            session_data = Path(session_path).read_bytes()
        if not json_data and json_path and Path(json_path).exists():
            json_data = Path(json_path).read_text(encoding="utf-8", errors="ignore")

        params = (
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
                    (country_id, phone, twofa_password, session_path, json_path, session_data, json_data, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'available')
                RETURNING id
                """,
                params,
            )
            return int(row["id"])  # type: ignore[index]

        async with self._sqlite_conn() as conn:
            cur = await conn.execute(
                """
                INSERT INTO accounts
                    (country_id, phone, twofa_password, session_path, json_path, session_data, json_data, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'available')
                """,
                params,
            )
            await conn.commit()
            return int(cur.lastrowid)

    async def update_account_session_bytes(
        self,
        account_id: int,
        session_data: bytes,
        json_data: Optional[str] = None,
    ) -> None:
        if json_data is not None:
            await self._execute(
                "UPDATE accounts SET session_data = ?, json_data = ? WHERE id = ?",
                (session_data, json_data, account_id),
            )
        else:
            await self._execute(
                "UPDATE accounts SET session_data = ? WHERE id = ?",
                (session_data, account_id),
            )

    async def reserve_next_account(self, country_id: int) -> Optional[dict[str, Any]]:
        if self.is_pg:
            pool = await self._get_pg_pool()
            async with pool.acquire() as conn:
                async with conn.transaction():
                    row = await conn.fetchrow(
                        """
                        SELECT a.*, c.name AS country_name, c.flag AS country_flag, c.price AS country_price
                        FROM accounts a
                        JOIN countries c ON c.id = a.country_id
                        WHERE a.country_id = $1 AND a.status = 'available'
                        ORDER BY a.id ASC
                        FOR UPDATE OF a SKIP LOCKED
                        LIMIT 1
                        """,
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
                WHERE a.country_id = ? AND a.status = 'available'
                ORDER BY a.id ASC
                LIMIT 1
                """,
                (country_id,),
            )
            row = await cur.fetchone()
            if not row:
                await conn.rollback()
                return None
            await conn.execute("UPDATE accounts SET status = 'reserved' WHERE id = ?", (row["id"],))
            await conn.commit()
            return dict(row)

    async def mark_account_sold(self, account_id: int, buyer_id: int, price: float) -> None:
        await self._execute(
            """
            UPDATE accounts
            SET status = 'sold', buyer_id = ?, sold_price = ?, sold_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (buyer_id, float(price), account_id),
        )
        await self._execute(
            "UPDATE users SET bought_count = bought_count + 1 WHERE user_id = ?", (buyer_id,)
        )

    async def set_account_status(self, account_id: int, status: str) -> None:
        await self._execute("UPDATE accounts SET status = ? WHERE id = ?", (status, account_id))

    async def mark_session_closed(self, account_id: int) -> None:
        await self._execute(
            "UPDATE accounts SET session_closed = 1, session_data = NULL, json_data = '' WHERE id = ?",
            (account_id,),
        )

    async def get_account_by_id(self, account_id: int) -> Optional[dict[str, Any]]:
        return await self._fetchone(
            """
            SELECT a.*, c.name AS country_name, c.flag AS country_flag, c.price AS country_price
            FROM accounts a
            JOIN countries c ON c.id = a.country_id
            WHERE a.id = ?
            """,
            (account_id,),
        )

    async def get_user_orders(self, user_id: int, limit: int = 10) -> list[dict[str, Any]]:
        return await self._fetchall(
            """
            SELECT a.*, c.name AS country_name, c.flag AS country_flag
            FROM accounts a
            JOIN countries c ON c.id = a.country_id
            WHERE a.buyer_id = ? AND a.status = 'sold'
            ORDER BY a.sold_at DESC
            LIMIT ?
            """,
            (user_id, limit),
        )

    async def get_available_accounts(self, country_id: Optional[int] = None) -> list[dict[str, Any]]:
        if country_id is not None:
            return await self._fetchall(
                """
                SELECT a.*, c.name AS country_name, c.flag AS country_flag
                FROM accounts a
                JOIN countries c ON c.id = a.country_id
                WHERE a.status = 'available' AND a.country_id = ?
                ORDER BY a.id ASC
                """,
                (country_id,),
            )
        return await self._fetchall(
            """
            SELECT a.*, c.name AS country_name, c.flag AS country_flag
            FROM accounts a
            JOIN countries c ON c.id = a.country_id
            WHERE a.status = 'available'
            ORDER BY a.id ASC
            """
        )

    # ---------------- DEPOSITS ----------------

    async def create_deposit(self, user_id: int, amount: float, method: str) -> int:
        if self.is_pg:
            row = await self._fetchone(
                "INSERT INTO deposits (user_id, amount, method, status) VALUES (?, ?, ?, 'pending') RETURNING id",
                (user_id, float(amount), method),
            )
            return int(row["id"])  # type: ignore[index]
        async with self._sqlite_conn() as conn:
            cur = await conn.execute(
                "INSERT INTO deposits (user_id, amount, method, status) VALUES (?, ?, ?, 'pending')",
                (user_id, float(amount), method),
            )
            await conn.commit()
            return int(cur.lastrowid)

    async def get_deposit(self, deposit_id: int) -> Optional[dict[str, Any]]:
        return await self._fetchone("SELECT * FROM deposits WHERE id = ?", (deposit_id,))

    async def process_deposit_atomic(
        self, deposit_id: int, approve: bool
    ) -> Optional[dict[str, Any]]:
        new_status = "approved" if approve else "rejected"
        if self.is_pg:
            pool = await self._get_pg_pool()
            async with pool.acquire() as conn:
                async with conn.transaction():
                    row = await conn.fetchrow(
                        "SELECT * FROM deposits WHERE id = $1 AND status = 'pending' FOR UPDATE",
                        deposit_id,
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
                            "UPDATE users SET balance = ROUND((balance + $1)::numeric, 2)::double precision "
                            "WHERE user_id = $2",
                            float(row["amount"]),
                            int(row["user_id"]),
                        )
                    return dict(row)

        async with self._sqlite_conn() as conn:
            await conn.execute("BEGIN IMMEDIATE")
            cur = await conn.execute(
                "SELECT * FROM deposits WHERE id = ? AND status = 'pending'", (deposit_id,)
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
                    "UPDATE users SET balance = ROUND(balance + ?, 2) WHERE user_id = ?",
                    (float(row["amount"]), int(row["user_id"])),
                )
            await conn.commit()
            return dict(row)

    # ---------------- CHANNELS ----------------

    async def get_channels(self) -> list[dict[str, Any]]:
        return await self._fetchall("SELECT * FROM channels ORDER BY channel_id ASC")

    async def add_channel(self, channel_id: int, channel_name: str, channel_url: str) -> None:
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

    # ---------------- STATS ----------------

    async def get_stats(self) -> dict[str, Any]:
        u = await self._fetchone("SELECT COUNT(*) AS c FROM users")
        r = await self._fetchone("SELECT COUNT(*) AS c FROM users WHERE referrer_id IS NOT NULL")
        a = await self._fetchone("SELECT COUNT(*) AS c FROM accounts WHERE status = 'available'")
        s = await self._fetchone(
            "SELECT COUNT(*) AS c, COALESCE(SUM(sold_price), 0) AS rev FROM accounts WHERE status = 'sold'"
        )
        p = await self._fetchone("SELECT COUNT(*) AS c FROM deposits WHERE status = 'pending'")
        ch = await self._fetchone("SELECT COUNT(*) AS c FROM channels")
        return {
            "users": int(u["c"]) if u else 0,
            "referrals": int(r["c"]) if r else 0,
            "available_accounts": int(a["c"]) if a else 0,
            "sold_accounts": int(s["c"]) if s else 0,
            "revenue": round(float(s["rev"]), 2) if s else 0.0,
            "pending_deposits": int(p["c"]) if p else 0,
            "channels": int(ch["c"]) if ch else 0,
        }


db = Database()
