from __future__ import annotations

import os
import sqlite3
import threading
import time
from typing import Dict, List, Optional


class Database:
    """SQLite 存储：消息去重、限流、会话上下文、键值缓存。"""

    def __init__(self, path: str):
        self.path = str(path)
        parent = os.path.dirname(self.path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False, timeout=10)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS processed (
                    message_id TEXT PRIMARY KEY,
                    ts REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_processed_ts ON processed(ts);

                CREATE TABLE IF NOT EXISTS rate_events (
                    user_id TEXT NOT NULL,
                    ts REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_rate_user_ts ON rate_events(user_id, ts);

                CREATE TABLE IF NOT EXISTS chat_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    ts REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_chat_user ON chat_messages(user_id, id);

                CREATE TABLE IF NOT EXISTS kv (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS chat_mode (
                    chat_id TEXT PRIMARY KEY,
                    mode TEXT NOT NULL DEFAULT 'human',
                    prev_mode TEXT,
                    until_ts INTEGER DEFAULT 0,
                    updated_at INTEGER DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS relay_map (
                    forward_msg_id TEXT PRIMARY KEY,
                    chat_id TEXT NOT NULL,
                    chat_type TEXT,
                    orig_msg_id TEXT,
                    sender_id TEXT,
                    created_at INTEGER
                );

                CREATE TABLE IF NOT EXISTS chats (
                    chat_id TEXT PRIMARY KEY,
                    chat_type TEXT,
                    last_text TEXT,
                    last_sender TEXT,
                    last_ts INTEGER
                );

                CREATE TABLE IF NOT EXISTS ui_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    chat_id TEXT NOT NULL,
                    direction TEXT NOT NULL,
                    sender TEXT,
                    text TEXT,
                    ts REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_ui_msg_chat ON ui_messages(chat_id, id);

                CREATE TABLE IF NOT EXISTS ui_chats (
                    chat_id TEXT PRIMARY KEY,
                    title TEXT,
                    chat_type TEXT,
                    unread INTEGER DEFAULT 0,
                    last_text TEXT,
                    last_ts REAL
                );

                CREATE TABLE IF NOT EXISTS ui_ai (
                    chat_id TEXT PRIMARY KEY,
                    ai_on INTEGER DEFAULT 0
                );
                """
            )
            self._conn.commit()

    def is_duplicate(self, message_id: str) -> bool:
        """第一次见到返回 False 并记录；重复消息返回 True。"""
        now = time.time()
        with self._lock:
            cur = self._conn.execute(
                "INSERT OR IGNORE INTO processed(message_id, ts) VALUES (?, ?)",
                (message_id, now),
            )
            self._conn.execute("DELETE FROM processed WHERE ts < ?", (now - 3 * 86400,))
            self._conn.commit()
            return cur.rowcount == 0

    def check_rate(self, user_id: str, limit: int, window: float = 60.0) -> bool:
        """滑动窗口限流：窗口内未超限返回 True 并记一次，否则 False。"""
        if limit <= 0:
            return True
        now = time.time()
        with self._lock:
            self._conn.execute("DELETE FROM rate_events WHERE ts < ?", (now - 3600,))
            count = self._conn.execute(
                "SELECT COUNT(*) FROM rate_events WHERE user_id = ? AND ts > ?",
                (user_id, now - window),
            ).fetchone()[0]
            if count >= limit:
                self._conn.commit()
                return False
            self._conn.execute(
                "INSERT INTO rate_events(user_id, ts) VALUES (?, ?)", (user_id, now)
            )
            self._conn.commit()
            return True

    def add_message(self, user_id: str, role: str, content: str) -> None:
        now = time.time()
        with self._lock:
            self._conn.execute(
                "INSERT INTO chat_messages(user_id, role, content, ts) VALUES (?, ?, ?, ?)",
                (user_id, role, content, now),
            )
            self._conn.execute(
                """
                DELETE FROM chat_messages
                WHERE user_id = ? AND id NOT IN (
                    SELECT id FROM chat_messages WHERE user_id = ? ORDER BY id DESC LIMIT 20
                )
                """,
                (user_id, user_id),
            )
            self._conn.commit()

    def recent_messages(self, user_id: str, limit: int = 6) -> List[Dict[str, str]]:
        if limit <= 0:
            return []
        with self._lock:
            rows = self._conn.execute(
                "SELECT role, content FROM chat_messages WHERE user_id = ? ORDER BY id DESC LIMIT ?",
                (user_id, limit),
            ).fetchall()
        return [{"role": r["role"], "content": r["content"]} for r in reversed(rows)]

    def get_kv(self, key: str, default: Optional[str] = None) -> Optional[str]:
        with self._lock:
            row = self._conn.execute("SELECT value FROM kv WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default

    def set_kv(self, key: str, value: str) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO kv(key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )
            self._conn.commit()

    # ------------------------------------------------------- modes / relay
    def get_mode_row(self, chat_id: str) -> Optional[Dict[str, object]]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM chat_mode WHERE chat_id = ?", (chat_id,)
            ).fetchone()
        return dict(row) if row else None

    def set_mode(
        self, chat_id: str, mode: str, until_ts: int = 0, prev_mode: Optional[str] = None
    ) -> None:
        now = int(time.time())
        with self._lock:
            self._conn.execute(
                "INSERT INTO chat_mode(chat_id, mode, prev_mode, until_ts, updated_at) "
                "VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(chat_id) DO UPDATE SET mode = excluded.mode, "
                "prev_mode = excluded.prev_mode, until_ts = excluded.until_ts, "
                "updated_at = excluded.updated_at",
                (chat_id, mode, prev_mode, int(until_ts), now),
            )
            self._conn.commit()

    def effective_mode(self, chat_id: str, default_mode: str = "human") -> str:
        """当前生效模式；/接管 到期后自动恢复之前的模式。"""
        row = self.get_mode_row(chat_id)
        if not row:
            return default_mode
        mode = str(row.get("mode") or default_mode)
        until_ts = int(row.get("until_ts") or 0)
        if mode == "human" and until_ts > 0 and time.time() >= until_ts:
            restored = str(row.get("prev_mode") or default_mode)
            self.set_mode(chat_id, restored, 0, None)
            return restored
        return mode

    def add_relay(
        self,
        forward_msg_id: str,
        chat_id: str,
        chat_type: str,
        orig_msg_id: str,
        sender_id: str = "",
    ) -> None:
        now = int(time.time())
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO relay_map"
                "(forward_msg_id, chat_id, chat_type, orig_msg_id, sender_id, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (forward_msg_id, chat_id, chat_type, orig_msg_id, sender_id, now),
            )
            self._conn.execute(
                "DELETE FROM relay_map WHERE created_at < ?", (now - 7 * 86400,)
            )
            self._conn.commit()

    def get_relay(self, forward_msg_id: str) -> Optional[Dict[str, object]]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM relay_map WHERE forward_msg_id = ?", (forward_msg_id,)
            ).fetchone()
        return dict(row) if row else None

    def last_relay(self, chat_id: Optional[str] = None) -> Optional[Dict[str, object]]:
        with self._lock:
            if chat_id:
                row = self._conn.execute(
                    "SELECT * FROM relay_map WHERE chat_id = ? ORDER BY created_at DESC LIMIT 1",
                    (chat_id,),
                ).fetchone()
            else:
                row = self._conn.execute(
                    "SELECT * FROM relay_map ORDER BY created_at DESC LIMIT 1"
                ).fetchone()
        return dict(row) if row else None

    def upsert_chat(self, chat_id: str, chat_type: str, text: str, sender_id: str = "") -> None:
        now = int(time.time())
        with self._lock:
            self._conn.execute(
                "INSERT INTO chats(chat_id, chat_type, last_text, last_sender, last_ts) "
                "VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(chat_id) DO UPDATE SET chat_type = excluded.chat_type, "
                "last_text = excluded.last_text, last_sender = excluded.last_sender, "
                "last_ts = excluded.last_ts",
                (chat_id, chat_type, (text or "")[:200], sender_id, now),
            )
            self._conn.commit()

    def list_chats(self, limit: int = 10) -> List[Dict[str, object]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM chats ORDER BY last_ts DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]

    # ----------------------------------------------------------- UI 消息
    def ui_add_message(
        self, chat_id: str, direction: str, text: str, sender: str = "", ts: Optional[float] = None
    ) -> None:
        now = ts or time.time()
        with self._lock:
            self._conn.execute(
                "INSERT INTO ui_messages(chat_id, direction, sender, text, ts) "
                "VALUES (?, ?, ?, ?, ?)",
                (chat_id, direction, sender, text or "", now),
            )
            self._conn.execute(
                "DELETE FROM ui_messages WHERE chat_id = ? AND id NOT IN "
                "(SELECT id FROM ui_messages WHERE chat_id = ? ORDER BY id DESC LIMIT 300)",
                (chat_id, chat_id),
            )
            self._conn.commit()

    def ui_messages(self, chat_id: str, limit: int = 100) -> List[Dict[str, object]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM ui_messages WHERE chat_id = ? ORDER BY id DESC LIMIT ?",
                (chat_id, limit),
            ).fetchall()
        return [dict(r) for r in reversed(rows)]

    def ui_touch_chat(
        self,
        chat_id: str,
        title: str = "",
        chat_type: str = "",
        last_text: str = "",
        unread_inc: int = 0,
    ) -> None:
        now = time.time()
        with self._lock:
            self._conn.execute(
                "INSERT INTO ui_chats(chat_id, title, chat_type, unread, last_text, last_ts) "
                "VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(chat_id) DO UPDATE SET "
                "title = COALESCE(NULLIF(excluded.title, ''), ui_chats.title), "
                "chat_type = COALESCE(NULLIF(excluded.chat_type, ''), ui_chats.chat_type), "
                "last_text = COALESCE(NULLIF(excluded.last_text, ''), ui_chats.last_text), "
                "last_ts = excluded.last_ts, unread = ui_chats.unread + ?",
                (chat_id, title, chat_type, max(0, unread_inc), last_text, now, max(0, unread_inc)),
            )
            self._conn.commit()

    def ui_list_chats(self, limit: int = 20) -> List[Dict[str, object]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM ui_chats ORDER BY last_ts DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]

    def ui_mark_read(self, chat_id: str) -> None:
        with self._lock:
            self._conn.execute("UPDATE ui_chats SET unread = 0 WHERE chat_id = ?", (chat_id,))
            self._conn.commit()

    def ui_get_ai(self, chat_id: str) -> bool:
        with self._lock:
            row = self._conn.execute(
                "SELECT ai_on FROM ui_ai WHERE chat_id = ?", (chat_id,)
            ).fetchone()
        return bool(row and row["ai_on"])

    def ui_set_ai(self, chat_id: str, on: bool) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO ui_ai(chat_id, ai_on) VALUES (?, ?) "
                "ON CONFLICT(chat_id) DO UPDATE SET ai_on = excluded.ai_on",
                (chat_id, 1 if on else 0),
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except Exception:
                pass
