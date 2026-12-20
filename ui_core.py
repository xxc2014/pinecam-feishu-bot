"""界面控制器：纯 Python 状态机，不依赖任何 GUI 库，便于单测。

默认「真人回复」：点发送就是把输入框内容原样发到原会话（伪装成机器人账号）。
只有用户打开「AI 代回」开关，新消息才由 AI 自动回复；「AI 代写」只往输入框里填草稿，
仍需用户点发送，不会自动发出去。
"""
from __future__ import annotations

from typing import Dict, List, Optional

import ui_scene as S


class UIController:
    def __init__(self, data, view=None, log=None):
        self.data = data
        self.view = view
        self.log = log
        self.page = "list"
        self.chat_id = ""
        self.input_text = ""
        self.keyboard = False
        self.kb_kind = S.KIND_LETTERS
        self.shift = False
        self.list_scroll = 0
        self.msg_scroll = 0
        self.cursor_on = True
        self.toast = ""
        self._toast_ttl = 0
        self.chats_cache: List[Dict] = []
        self.messages_cache: List[Dict] = []
        self.ai_on = False
        self.busy = False
        self.scan_status = ""
        self.cam_ok = False
        self.on_leave_scan = None  # 离开扫码页时调用（停掉摄像头）
        self.on_scan_success = None  # 扫码写入密钥成功后调用（main.py 里热替换并重连）

    # ------------------------------------------------------------ 渲染
    def scene(self):
        status, ok = self.data.status()
        if self.page == "scan":
            return S.scene_scan(self, self.scan_status, self.cam_ok)
        if self.page == "chat":
            chat = self._current_chat()
            return S.scene_chat(self, chat, self.messages_cache, self.ai_on, status, ok)
        return S.scene_list(self, self.chats_cache, status, ok)

    def _current_chat(self) -> Dict:
        for chat in self.chats_cache:
            if chat.get("chat_id") == self.chat_id:
                return chat
        return {"chat_id": self.chat_id, "title": self.chat_id or "会话"}

    # ------------------------------------------------------------ 数据刷新
    def refresh(self) -> None:
        self.chats_cache = self.data.list_chats()
        if self.page == "chat" and self.chat_id:
            self.messages_cache = self.data.messages(self.chat_id)
            self.ai_on = self.data.ai_enabled(self.chat_id)
            self.data.mark_read(self.chat_id)

    # ------------------------------------------------------------ 交互
    def tap(self, x: int, y: int) -> None:
        oid = S.hit(self.scene(), x, y)
        if not oid:
            if self.page == "chat" and self.keyboard and y < S.H - S.KB_H:
                self.keyboard = False
            return
        self.act(oid)

    def act(self, oid: str) -> None:
        if oid == "scan_skip":
            if self.on_leave_scan is not None:
                try:
                    self.on_leave_scan()
                except Exception:  # noqa: BLE001
                    pass
            self.back()
            return
        if oid.startswith("chat:"):
            idx = int(oid.split(":", 1)[1])
            if idx < len(self.chats_cache):
                self.open_chat(self.chats_cache[idx]["chat_id"])
            return
        if oid.startswith("k:"):
            self.type_char(oid[2:])
            return
        if oid.startswith("ph:"):
            idx = int(oid.split(":", 1)[1])
            if idx < len(S.PHRASES):
                self.input_text += S.PHRASES[idx]
                self.keyboard = False
            return
        handler = getattr(self, "_on_" + oid.replace(":", "_"), None)
        if handler:
            handler()

    # ------------------------------------------------------------ 页面
    def open_chat(self, chat_id: str) -> None:
        self.page = "chat"
        self.chat_id = chat_id
        self.input_text = ""
        self.keyboard = False
        self.msg_scroll = 0
        self.refresh()

    def back(self) -> None:
        self.page = "list"
        self.keyboard = False
        self.input_text = ""
        self.refresh()

    def scan_done(self) -> None:
        """扫码写入密钥成功：回列表页并提示正在连接。"""
        self.notify("配置已写入，正在连接飞书…")
        self.page = "list"
        self.keyboard = False
        self.refresh()

    # ------------------------------------------------------------ 键盘
    def type_char(self, ch: str) -> None:
        self.input_text += ch.upper() if (self.shift and self.kb_kind == S.KIND_LETTERS) else ch
        if self.shift:
            self.shift = False

    def _on_back(self) -> None:
        self.back()

    def _on_input(self) -> None:
        self.keyboard = True

    def _on_kb_toggle(self) -> None:
        self.keyboard = True

    def _on_key_shift(self) -> None:
        self.shift = not self.shift

    def _on_key_back(self) -> None:
        self.input_text = self.input_text[:-1]

    def _on_key_space(self) -> None:
        self.input_text += " "

    def _on_key_mode(self) -> None:
        self.kb_kind = S.KIND_NUMBERS if self.kb_kind == S.KIND_LETTERS else S.KIND_LETTERS
        self.shift = False

    def _on_key_phrase(self) -> None:
        self.kb_kind = S.KIND_PHRASES

    def _on_up(self) -> None:
        # 往上翻 = 看更早的消息
        self.msg_scroll += 1

    def _on_down(self) -> None:
        self.msg_scroll = max(0, self.msg_scroll - 1)

    def _on_ai_toggle(self) -> None:
        self.ai_on = not self.ai_on
        self.data.set_ai(self.chat_id, self.ai_on)
        self.notify("AI 代回已开启" if self.ai_on else "已切回真人回复")

    def _on_ai_draft(self) -> None:
        if self.busy:
            return
        last_in = ""
        for m in reversed(self.messages_cache):
            if m.get("dir") == "in":
                last_in = m.get("text") or ""
                break
        self.busy = True
        self.notify("AI 正在代写…")
        try:
            draft = self.data.ai_draft(self.chat_id, last_in)
        finally:
            self.busy = False
        if draft:
            self.input_text = draft
            self.keyboard = True
            self.notify("已填入草稿，确认后点发送")
        else:
            self.notify("AI 没写出内容，稍后再试")

    # ------------------------------------------------------------ 发送
    def _on_send(self) -> None:
        text = (self.input_text or "").strip()
        if not text:
            self.notify("先说点什么")
            return
        if self.busy:
            return
        self.busy = True
        try:
            ok = self.data.send(self.chat_id, text)
        finally:
            self.busy = False
        if ok:
            self.input_text = ""
            self.keyboard = False
            self.notify("已以机器人身份发出")
            self.refresh()
        else:
            self.notify("发送失败，检查网络后重试")

    # ------------------------------------------------------------ 外部事件
    def on_incoming(self, chat_id: str) -> None:
        """Bot 线程收到新消息时调用。"""
        try:
            if self.page == "chat" and self.chat_id == chat_id:
                self.msg_scroll = 0
            self.refresh()
            if self.view is not None:
                self.view.request_refresh()
        except Exception:
            if self.log:
                self.log.exception("UI 刷新失败")

    def notify(self, text: str) -> None:
        self.toast = text
        self._toast_ttl = 25
        if self.log:
            self.log.info("UI: %s", text)

    def tick(self) -> None:
        if self._toast_ttl > 0:
            self._toast_ttl -= 1
            if self._toast_ttl == 0:
                self.toast = ""
        self.cursor_on = not self.cursor_on
