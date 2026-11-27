"""
MongoDB layer (motor). Collections:
  users    - everyone who pressed /start
  posted   - one doc per anime: last posted episode (the dedupe memory)
  manhwa   - one doc per manhwa slug: last posted chapter (the manhwa dedupe memory)
  approvals - owner approval requests for Adult-tagged manhwa (pending / approved / cancelled)
  settings - single document with every runtime setting (survives /restart)
"""
import time
from typing import Any, Optional

from motor.motor_asyncio import AsyncIOMotorClient

import config

DEFAULT_SETTINGS = {
    "paused": False,
    "interval": config.DEFAULT_INTERVAL,
    "post_style": None,       # custom caption template (HTML) or None for the built-in default
    "sticker_id": None,       # file_id of the sticker sent after every post
    "c_btn_raw": None,        # raw text the owner sent for /c_btn (for display / editing)
    "c_btn_rows": [],         # parsed rows: [[{"text":..., "url":...} | {"text":..., "alert":key}]]
    "btn_alerts": {},         # popup texts keyed by short hash
    "m_btn_raw": None,        # raw text for /m_btn (manhwa channel buttons)
    "m_btn_rows": [],         # parsed rows for the manhwa channel
    "m_btn_alerts": {},       # popup texts for the manhwa buttons
    "manhwa_seeded": False,   # first-run seeding of the manhwa monitor finished
    "seeded": False,          # first-run seeding finished
    "restart_notify": None,   # {"chat_id":..., "message_id":...} edited after /restart
}


class Database:
    def __init__(self):
        self.client: Optional[AsyncIOMotorClient] = None
        self.db = None
        self.users = None
        self.posted = None
        self.manhwa = None
        self.approvals = None
        self.settings = None
        self._cache: dict = {}

    async def connect(self):
        self.client = AsyncIOMotorClient(config.MONGO_URI, serverSelectionTimeoutMS=8000)
        self.db = self.client[config.DB_NAME]
        self.users = self.db["users"]
        self.posted = self.db["posted"]
        self.manhwa = self.db["manhwa"]
        self.approvals = self.db["approvals"]
        self.settings = self.db["settings"]
        await self.client.admin.command("ping")
        await self.posted.create_index("updated_at")
        await self.manhwa.create_index("updated_at")
        await self.approvals.create_index([("status", 1), ("created", 1)])
        doc = await self.settings.find_one({"_id": "config"}) or {}
        self._cache = {**DEFAULT_SETTINGS, **{k: v for k, v in doc.items() if k != "_id"}}
        # make sure every default key exists in the DB document
        await self.settings.update_one({"_id": "config"}, {"$setOnInsert": DEFAULT_SETTINGS}, upsert=True)

    async def close(self):
        if self.client:
            self.client.close()

    async def ping(self) -> Optional[float]:
        t = time.perf_counter()
        try:
            await self.client.admin.command("ping")
            return (time.perf_counter() - t) * 1000
        except Exception:
            return None

    # ---- settings (cached, write-through) ----
    def get(self, key: str, default: Any = None) -> Any:
        return self._cache.get(key, DEFAULT_SETTINGS.get(key, default))

    async def set(self, key: str, value: Any):
        self._cache[key] = value
        await self.settings.update_one({"_id": "config"}, {"$set": {key: value}}, upsert=True)

    # ---- users ----
    async def add_user(self, user) -> bool:
        """Returns True when the user is new."""
        res = await self.users.update_one(
            {"_id": user.id},
            {
                "$set": {
                    "first_name": user.first_name,
                    "username": user.username,
                    "last_seen": int(time.time()),
                },
                "$setOnInsert": {"joined": int(time.time())},
            },
            upsert=True,
        )
        return res.upserted_id is not None

    async def count_users(self) -> int:
        return await self.users.count_documents({})

    # ---- posted memory ----
    async def get_posted(self, anime_id) -> Optional[dict]:
        return await self.posted.find_one({"_id": str(anime_id)})

    async def set_posted(self, anime_id, last_ep: int, title: str, message_id: Optional[int] = None, silent: bool = False):
        data = {"last_ep": last_ep, "title": title, "updated_at": int(time.time())}
        if message_id:
            data["message_id"] = message_id
        if silent:
            data["silent"] = True  # recorded without posting (seeding / finished shows)
        await self.posted.update_one({"_id": str(anime_id)}, {"$set": data}, upsert=True)

    async def count_posted(self) -> int:
        return await self.posted.count_documents({"silent": {"$ne": True}})

    async def count_known(self) -> int:
        return await self.posted.count_documents({})

    # ---- manhwa memory ----
    async def get_manhwa(self, slug) -> Optional[dict]:
        return await self.manhwa.find_one({"_id": str(slug)})

    async def set_manhwa(self, slug, chapter: str, num: Optional[float], title: str,
                         message_id: Optional[int] = None, silent: bool = False):
        data = {"last_chapter": chapter, "last_num": num, "title": title, "updated_at": int(time.time())}
        if message_id:
            data["message_id"] = message_id
        data["silent"] = bool(silent)
        await self.manhwa.update_one({"_id": str(slug)}, {"$set": data}, upsert=True)

    async def count_manhwa_posted(self) -> int:
        return await self.manhwa.count_documents({"silent": False})

    async def count_manhwa_known(self) -> int:
        return await self.manhwa.count_documents({})

    # ---- approvals (survive restarts, can wait for days) ----
    async def get_approval(self, aid: str) -> Optional[dict]:
        return await self.approvals.find_one({"_id": aid})

    async def save_approval(self, doc: dict):
        await self.approvals.replace_one({"_id": doc["_id"]}, doc, upsert=True)

    async def update_approval(self, aid: str, **fields):
        fields["updated"] = int(time.time())
        await self.approvals.update_one({"_id": aid}, {"$set": fields})

    async def push_approval_message(self, aid: str, chat_id: int, message_id: int):
        await self.approvals.update_one(
            {"_id": aid}, {"$push": {"msgs": {"chat_id": chat_id, "message_id": message_id}}}
        )

    async def claim_approval(self, aid: str, expect: str, new: str, **fields) -> bool:
        """Atomically move status expect -> new. False when someone else got there first (double click)."""
        fields.update(status=new, updated=int(time.time()))
        res = await self.approvals.update_one({"_id": aid, "status": expect}, {"$set": fields})
        return res.modified_count == 1

    async def list_approvals(self, status: str = "pending", limit: int = 20) -> list:
        cur = self.approvals.find({"status": status}).sort("created", 1).limit(limit)
        return [d async for d in cur]

    async def count_approvals(self, status: str = "pending") -> int:
        return await self.approvals.count_documents({"status": status})


db = Database()
