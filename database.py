import aiosqlite
from pathlib import Path

DB_PATH = "data.db"
KW_FILE = Path("keywords.txt")


class Database:
    async def init(self):
        async with aiosqlite.connect(DB_PATH) as conn:
            await conn.executescript("""
                CREATE TABLE IF NOT EXISTS credentials (
                    id INTEGER PRIMARY KEY,
                    api_id TEXT, api_hash TEXT, phone TEXT
                );
                CREATE TABLE IF NOT EXISTS temp_auth (
                    id INTEGER PRIMARY KEY,
                    api_id TEXT, api_hash TEXT, phone TEXT, phone_code_hash TEXT
                );
                CREATE TABLE IF NOT EXISTS keywords (
                    word TEXT PRIMARY KEY
                );
                CREATE TABLE IF NOT EXISTS forwarded (
                    msg_key TEXT PRIMARY KEY,
                    target TEXT,
                    ts TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS chat_list (
                    identifier TEXT PRIMARY KEY
                );
            """)
            await conn.commit()
        if not await self.get_keywords() and KW_FILE.exists():
            words = [w.strip() for w in KW_FILE.read_text("utf-8").splitlines() if w.strip()]
            await self.save_keywords(words)

    async def save_credentials(self, api_id, api_hash, phone):
        async with aiosqlite.connect(DB_PATH) as conn:
            await conn.execute("DELETE FROM credentials")
            await conn.execute("INSERT INTO credentials VALUES (1,?,?,?)", (str(api_id), api_hash, phone))
            await conn.commit()

    async def get_credentials(self):
        async with aiosqlite.connect(DB_PATH) as conn:
            async with conn.execute("SELECT api_id, api_hash, phone FROM credentials LIMIT 1") as cur:
                row = await cur.fetchone()
                return {"api_id": row[0], "api_hash": row[1], "phone": row[2]} if row else None

    async def clear_credentials(self):
        async with aiosqlite.connect(DB_PATH) as conn:
            await conn.execute("DELETE FROM credentials")
            await conn.execute("DELETE FROM temp_auth")
            await conn.commit()

    async def save_temp_auth(self, api_id, api_hash, phone, phone_code_hash):
        async with aiosqlite.connect(DB_PATH) as conn:
            await conn.execute("DELETE FROM temp_auth")
            await conn.execute("INSERT INTO temp_auth VALUES (1,?,?,?,?)", (str(api_id), api_hash, phone, phone_code_hash))
            await conn.commit()

    async def get_temp_auth(self):
        async with aiosqlite.connect(DB_PATH) as conn:
            async with conn.execute("SELECT api_id, api_hash, phone, phone_code_hash FROM temp_auth LIMIT 1") as cur:
                row = await cur.fetchone()
                return {"api_id": row[0], "api_hash": row[1], "phone": row[2], "phone_code_hash": row[3]} if row else None

    async def get_keywords(self):
        async with aiosqlite.connect(DB_PATH) as conn:
            async with conn.execute("SELECT word FROM keywords ORDER BY word") as cur:
                return [r[0] for r in await cur.fetchall()]

    async def save_keywords(self, words):
        async with aiosqlite.connect(DB_PATH) as conn:
            await conn.execute("DELETE FROM keywords")
            await conn.executemany("INSERT OR IGNORE INTO keywords VALUES (?)", [(w.strip(),) for w in words if w.strip()])
            await conn.commit()

    async def get_forwarded_ids(self):
        async with aiosqlite.connect(DB_PATH) as conn:
            async with conn.execute("SELECT msg_key FROM forwarded") as cur:
                return {r[0] for r in await cur.fetchall()}

    async def record_forwarded(self, key, target):
        async with aiosqlite.connect(DB_PATH) as conn:
            await conn.execute("INSERT OR IGNORE INTO forwarded (msg_key, target) VALUES (?,?)", (key, str(target)))
            await conn.commit()

    async def get_chat_list(self):
        async with aiosqlite.connect(DB_PATH) as conn:
            async with conn.execute("SELECT identifier FROM chat_list") as cur:
                return [r[0] for r in await cur.fetchall()]

    async def save_chat_list(self, identifiers):
        async with aiosqlite.connect(DB_PATH) as conn:
            await conn.execute("DELETE FROM chat_list")
            await conn.executemany(
                "INSERT OR IGNORE INTO chat_list (identifier) VALUES (?)",
                [(i.strip(),) for i in identifiers if i.strip()]
            )
            await conn.commit()

    async def clear_chat_list(self):
        async with aiosqlite.connect(DB_PATH) as conn:
            await conn.execute("DELETE FROM chat_list")
            await conn.commit()

    async def get_analytics(self):
        async with aiosqlite.connect(DB_PATH) as conn:
            total = (await (await conn.execute("SELECT COUNT(*) FROM forwarded")).fetchone())[0]
            today = (await (await conn.execute("SELECT COUNT(*) FROM forwarded WHERE ts >= date('now')")).fetchone())[0]
            recent = [r[0] for r in await (await conn.execute("SELECT ts FROM forwarded ORDER BY ts DESC LIMIT 20")).fetchall()]
        return {"total_forwarded": total, "forwarded_today": today, "recent": recent}
