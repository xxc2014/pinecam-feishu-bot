"""界面数据层：把 SQLite 里的消息 / 会话 / AI 开关包装成 UI 友好的形式。"""
from __future__ import annotations

import os
import time
from typing import Dict, List
from pathlib import Path

BOT_PID_FILE = "/tmp/pinecam_feishu_bot.pid"


def _fmt_time(ts) -> str:
    try:
        ts = float(ts or 0)
    except (TypeError, ValueError):
        return ""
    if ts <= 0:
        return ""
    now = time.time()
    t = time.localtime(ts)
    if now - ts < 86400 and time.localtime(now).tm_mday == t.tm_mday:
        return time.strftime("%H:%M", t)
    return time.strftime("%m-%d", t)


class UIData:
    def __init__(self, db, bot_service=None, feishu=None, logger=None):
        self.db = db
        self.bot = bot_service
        self.feishu = feishu
        self.log = logger

    # ------------------------------------------------------------ 会话
    def list_chats(self) -> List[Dict]:
        out = []
        for row in self.db.ui_list_chats(30):
            chat_id = str(row.get("chat_id") or "")
            out.append(
                {
                    "chat_id": chat_id,
                    "title": row.get("title") or chat_id,
                    "sub": "群聊" if row.get("chat_type") == "group" else "私聊",
                    "last_text": row.get("last_text") or "",
                    "time": _fmt_time(row.get("last_ts")),
                    "unread": int(row.get("unread") or 0),
                    "ai": self.db.ui_get_ai(chat_id),
                }
            )
        return out

    def messages(self, chat_id: str) -> List[Dict]:
        out = []
        for row in self.db.ui_messages(chat_id, 100):
            out.append(
                {
                    "dir": "out" if row.get("direction") == "out" else "in",
                    "text": row.get("text") or "",
                    "sender": row.get("sender") or "",
                    "ts": row.get("ts") or 0,
                }
            )
        return out

    def mark_read(self, chat_id: str) -> None:
        self.db.ui_mark_read(chat_id)

    # ------------------------------------------------------------ AI 开关
    def ai_enabled(self, chat_id: str) -> bool:
        return self.db.ui_get_ai(chat_id)

    def set_ai(self, chat_id: str, on: bool) -> None:
        self.db.ui_set_ai(chat_id, on)
        if self.bot is not None:
            self.bot.set_ai_mode(chat_id, on)

    # ------------------------------------------------------------ 状态
    def status(self):
        if self.bot is not None:
            text, ok = self.bot.status_text()
            if ok:
                return text, ok
        # 长连接可能由另一个后台常驻实例持有（本实例只当界面）：看 pid 文件
        try:
            pid = int(Path(BOT_PID_FILE).read_text(encoding="utf-8").strip() or 0)
        except Exception:  # noqa: BLE001
            pid = 0
        if pid and pid != os.getpid():
            try:
                os.kill(pid, 0)
                return "在线", True
            except OSError:
                pass
        return "未连接", False

    # ------------------------------------------------------------ 发送
    def send(self, chat_id: str, text: str) -> bool:
        text = (text or "").strip()
        if not text or self.feishu is None:
            return False
        try:
            if self.bot is not None:
                return self.bot.send_from_ui(chat_id, text)
            self.feishu.send_text(chat_id, text)
            self.db.ui_add_message(chat_id, "out", text, sender="me")
            self.db.ui_touch_chat(chat_id, last_text=text)
            return True
        except Exception:
            if self.log:
                self.log.exception("UI 发送失败 chat_id=%s", chat_id)
            return False

    # ------------------------------------------------------------ AI 代写
    def ai_draft(self, chat_id: str, last_in: str) -> str:
        if self.bot is None:
            return ""
        try:
            return self.bot.draft_reply(last_in, chat_id) or ""
        except Exception:
            if self.log:
                self.log.exception("AI 代写失败")
            return ""
