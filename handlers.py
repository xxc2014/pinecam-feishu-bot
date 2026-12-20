from __future__ import annotations

import hashlib
import logging
import os
import re
import tempfile
import threading
import time
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from router import (
    URL_RE,
    IncomingMessage,
    Intent,
    Route,
    parse_command,
    route_message,
)
from system_status import collect_status

try:
    from feishu_api import FeishuError
except ImportError:  # pragma: no cover
    class FeishuError(Exception):
        pass


HELP_TEXT = """我是团队服务台机器人。默认是「真人接管」模式：我只把消息转发给主人，主人亲手回复后，我替他把话原样发出来。

【主人私聊指令】
• 回复我转发的消息 → 你说的话原样发到原会话
• /我来说 内容 → 原样发到当前目标会话（不过模型）
• /去 oc_xxx → 切换目标会话；/群 查看最近会话
• /接管 [分钟] → 暂停自动回复，改为真人接管（默认 30 分钟）
• /交还 → 恢复自动回复
• /穿马甲 → 分身口吻自动回复；/脱马甲 → 服务台官方口吻自动回复

【主人的 AI 小工具（只在私聊里回你，不发群）】
直接发文字/图片/文档链接给我：状态、来张自拍、看看周围、明天有什么会、读文档、OCR、念给我听。"""


def _get(obj: Any, key: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _event_ts(ev: Any, which: str) -> Optional[int]:
    t = _get(ev, f"{which}_time")
    if t is None:
        return None
    ts = _get(t, "timestamp")
    if ts is not None and str(ts).strip() != "":
        try:
            value = int(float(str(ts)))
            return value if value > 0 else None
        except (TypeError, ValueError):
            pass
    return None


def _event_date(ev: Any, which: str) -> Optional[str]:
    t = _get(ev, f"{which}_time")
    if t is None:
        return None
    date = _get(t, "date")
    return str(date) if date else None


def _event_status(ev: Any) -> str:
    return str(_get(ev, "status") or "")


def meeting_range(when: str, now: datetime, tz) -> Tuple[int, int]:
    """把 when 转成 [start_ts, end_ts) 的 Unix 秒。"""
    local_now = now.astimezone(tz)
    today = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
    if when == "tomorrow":
        start, end = today + timedelta(days=1), today + timedelta(days=2)
    elif when == "day_after_tomorrow":
        start, end = today + timedelta(days=2), today + timedelta(days=3)
    elif when == "week":
        start, end = today, today + timedelta(days=7)
    elif when == "next_week":
        days = 7 - today.weekday()  # 下周一
        start = today + timedelta(days=days)
        end = start + timedelta(days=7)
    else:  # today
        start, end = today, today + timedelta(days=1)
    return int(start.timestamp()), int(end.timestamp())


def format_events(events: List[Any], tz, label: str) -> str:
    if not events:
        return f"📅 {label}没有日程安排。"

    def sort_key(ev: Any) -> int:
        ts = _event_ts(ev, "start")
        if ts:
            return ts
        date = _event_date(ev, "start")
        if date:
            try:
                return int(datetime.strptime(date, "%Y-%m-%d").replace(tzinfo=tz).timestamp())
            except ValueError:
                pass
        return 0

    ordered = sorted(events, key=sort_key)
    lines = [f"📅 {label}日程（{len(ordered)} 个）"]
    for ev in ordered:
        start_ts = _event_ts(ev, "start")
        end_ts = _event_ts(ev, "end")
        if not start_ts and _event_date(ev, "start"):
            when = "全天"
        elif start_ts:
            sdt = datetime.fromtimestamp(start_ts, tz)
            if end_ts:
                edt = datetime.fromtimestamp(end_ts, tz)
                if edt.date() == sdt.date():
                    when = f"{sdt:%H:%M}–{edt:%H:%M}"
                else:
                    when = f"{sdt:%m-%d %H:%M}–{edt:%m-%d %H:%M}"
            else:
                when = f"{sdt:%H:%M}"
        else:
            when = "时间待定"

        title = str(_get(ev, "summary") or "（无标题）")
        line = f"• {when}  {title}"

        vchat = _get(ev, "vchat")
        meeting_url = _get(vchat, "meeting_url") if vchat else None
        if meeting_url:
            line += f"\n  会议链接：{meeting_url}"
        location = _get(ev, "location")
        loc_name = _get(location, "name") if location else None
        if loc_name:
            line += f"\n  地点：{loc_name}"
        lines.append(line)
    return "\n".join(lines)


def values_to_markdown(values: List[List[Any]], max_rows: int = 60) -> str:
    rows: List[List[str]] = []
    for row in values or []:
        if not isinstance(row, list):
            continue
        cells = []
        for cell in row:
            if isinstance(cell, list):
                txt = " ".join(
                    str(x.get("text", "")) if isinstance(x, dict) else str(x) for x in cell
                )
            elif isinstance(cell, dict):
                txt = str(cell.get("text") or cell.get("link") or "")
            else:
                txt = "" if cell is None else str(cell)
            cells.append(txt.replace("|", "\\|").replace("\n", " ").strip())
        if any(cells):
            rows.append(cells)
    if not rows:
        return ""
    width = max(len(r) for r in rows)
    rows = [r + [""] * (width - len(r)) for r in rows]
    lines = [
        "| " + " | ".join(rows[0]) + " |",
        "| " + " | ".join(["---"] * width) + " |",
    ]
    for r in rows[1 : max_rows + 1]:
        lines.append("| " + " | ".join(r) + " |")
    return "\n".join(lines)


def audio_ext(content_type: str, fallback_format: str = "wav") -> str:
    ctype = (content_type or "").lower()
    if "wav" in ctype or "wave" in ctype:
        return ".wav"
    if "mpeg" in ctype or "mp3" in ctype:
        return ".mp3"
    if "ogg" in ctype or "opus" in ctype:
        return ".ogg"
    if "aac" in ctype:
        return ".aac"
    if "flac" in ctype:
        return ".flac"
    fmt = (fallback_format or "wav").lower()
    return "." + (fmt if fmt in ("wav", "mp3", "ogg", "opus", "aac", "flac") else "wav")


class BotService:
    """消息处理：去重 → 模式判定 → 真人接管转发 / AI 自动回复 / 主人指令。"""

    def __init__(
        self,
        config,
        db,
        model,
        feishu,
        camera=None,
        speaker=None,
        logger=None,
    ):
        self.cfg = config
        self.db = db
        self.model = model
        self.feishu = feishu
        self.camera = camera
        self.speaker = speaker
        self.log = logger or logging.getLogger("bot")
        self._tz = ZoneInfo(config.timezone)
        self._cal_lock = threading.Lock()
        self._calendar_id = ""
        self.owner_id = (getattr(config, "owner_open_id", "") or "").strip()
        self.default_mode = getattr(config, "default_mode", "human") or "human"
        self.forward_owner = bool(getattr(config, "forward_to_owner", False))
        self.connected = False
        self.ui_hook = None

    # ------------------------------------------------------------- UI 接口
    def set_ui_hook(self, hook) -> None:
        """hook 需要有 on_incoming(chat_id) 方法（UIController 满足）。"""
        self.ui_hook = hook

    def status_text(self):
        return ("在线", True) if self.connected else ("连接中", False)

    def _ui_record_incoming(self, msg: IncomingMessage, text: str) -> None:
        title = f"{'群聊' if msg.chat_type == 'group' else '私聊'} {msg.chat_id[-6:]}"
        self.db.ui_touch_chat(
            msg.chat_id,
            title=title,
            chat_type=msg.chat_type,
            last_text=text,
            unread_inc=1,
        )
        self.db.ui_add_message(msg.chat_id, "in", text, sender=msg.sender_id)
        if self.ui_hook is not None:
            try:
                self.ui_hook.on_incoming(msg.chat_id)
            except Exception:  # noqa: BLE001
                self.log.exception("通知 UI 失败")

    def set_ai_mode(self, chat_id: str, on: bool) -> None:
        self.db.ui_set_ai(chat_id, on)
        self.log.info("会话 %s 的 AI 代回：%s", chat_id, "开" if on else "关")

    def send_from_ui(self, chat_id: str, text: str) -> bool:
        """把板子 UI 里输入的话原样以机器人身份发到会话。"""
        text = (text or "").strip()
        if not text:
            return False
        try:
            self.feishu.send_text(chat_id, text)
        except Exception:  # noqa: BLE001
            self.log.exception("UI 发送失败 chat_id=%s", chat_id)
            return False
        self.db.ui_add_message(chat_id, "out", text, sender="me")
        self.db.ui_touch_chat(chat_id, last_text=text)
        return True

    def draft_reply(self, last_in: str, chat_id: str = "") -> str:
        """给 UI 生成一条草稿（不发出去）。"""
        prompt = (last_in or "").strip() or "对方刚发来一条消息，请给一句得体的回复草稿。"
        answer = self.model.chat(
            [
                {"role": "system", "content": self.cfg.persona},
                {"role": "user", "content": f"对方说：{prompt}\n给一句可以直接发出去的回复。"},
            ]
        )
        if not answer:
            return ""
        return self._clean_persona_reply(answer) if hasattr(self, "_clean_persona_reply") else answer

    # ------------------------------------------------------------- pipeline
    def handle_safe(self, msg: IncomingMessage) -> None:
        try:
            self.handle(msg)
        except Exception as exc:  # noqa: BLE001
            self.log.exception("处理消息失败 message_id=%s", msg.message_id)
            try:
                self.feishu.reply_text(msg.message_id, f"出了点问题：{str(exc)[:200]}")
            except Exception:  # noqa: BLE001
                self.log.exception("发送错误提示也失败了")

    def handle(self, msg: IncomingMessage) -> None:
        if not msg.message_id:
            return
        if (
            msg.chat_type == "group"
            and self.cfg.group_whitelist
            and msg.chat_id not in self.cfg.group_whitelist
        ):
            return
        if self.db.is_duplicate(msg.message_id):
            self.log.info("重复消息，跳过 message_id=%s", msg.message_id)
            return

        is_owner = bool(self.owner_id) and msg.sender_id == self.owner_id

        # 还没配置 OWNER_OPEN_ID：没有板载界面时，私聊告诉对方自己的 open_id 方便完成配置
        if not self.owner_id and msg.chat_type == "p2p" and self.ui_hook is None:
            self._reply_text(
                msg,
                f"还没配置 OWNER_OPEN_ID。你的 open_id 是：{msg.sender_id}\n"
                "把它填进 .env 的 OWNER_OPEN_ID 后重启我，就能开始真人接管了。",
            )
            return

        if is_owner:
            self._handle_owner(msg)
            return

        mode = self.db.effective_mode(msg.chat_id, self.default_mode)
        ui_ai = self.db.ui_get_ai(msg.chat_id)
        if mode == "human" and not ui_ai:
            # 真人接管：限流超了静默丢弃，不在群里暴露机器人自动回复
            if not self.db.check_rate(msg.sender_id, self.cfg.rate_limit_per_minute):
                self.log.info("真人模式限流丢弃 message_id=%s", msg.message_id)
                return
            self._handle_human_incoming(msg)
            return

        if mode == "human" and ui_ai:
            mode = "auto"  # 板子 UI 上打开了「AI 代回」

        if not self.db.check_rate(msg.sender_id, self.cfg.rate_limit_per_minute):
            self.feishu.reply_text(msg.message_id, self.cfg.cooldown_message)
            return
        if not is_owner:
            self._ui_record_incoming(msg, self._msg_text(msg))
        self._handle_ai(msg, mode)

    @staticmethod
    def _msg_text(msg: IncomingMessage) -> str:
        text = (msg.text or "").strip()
        if text:
            return text
        if msg.image_keys:
            return "（图片）"
        return "（空消息）"

    def _record_out(self, msg: IncomingMessage, text: str) -> None:
        if msg.sender_id == self.owner_id:
            return
        try:
            self.db.ui_add_message(msg.chat_id, "out", text, sender="bot")
            self.db.ui_touch_chat(msg.chat_id, last_text=text)
        except Exception:  # noqa: BLE001
            self.log.exception("记录 UI 发出消息失败")

    # --------------------------------------------------------------- replies
    def _truncate(self, text: str, limit: Optional[int] = None) -> str:
        limit = limit or self.cfg.max_reply_chars
        text = str(text or "")
        if len(text) <= limit:
            return text
        return text[:limit].rstrip() + "\n…（内容太长，已截断）"

    def _reply_text(self, msg: IncomingMessage, text: str) -> None:
        text = self._truncate(text) or "（空）"
        try:
            self.feishu.reply_text(msg.message_id, text)
        except Exception:  # noqa: BLE001
            self.log.exception("reply_text 失败 message_id=%s", msg.message_id)
            return
        self._record_out(msg, text)

    def _reply_md(self, msg: IncomingMessage, markdown: str) -> None:
        markdown = self._truncate(markdown) or "（空）"
        try:
            self.feishu.reply_card(msg.message_id, markdown)
        except Exception:  # noqa: BLE001
            self.log.warning("reply_card 失败，回退为纯文本", exc_info=True)
            self._reply_text(msg, markdown)
            return
        self._record_out(msg, markdown)

    # --------------------------------------------------------------- helpers
    def _download_first_image(self, msg: IncomingMessage) -> str:
        file_key = msg.image_keys[0]
        data = self.feishu.download_resource(msg.message_id, file_key, "image")
        if not data:
            raise RuntimeError("图片下载为空")
        digest = hashlib.md5(file_key.encode("utf-8")).hexdigest()[:12]
        path = os.path.join(tempfile.gettempdir(), f"helpdesk_{digest}.jpg")
        with open(path, "wb") as fh:
            fh.write(data)
        return path

    def _cleanup(self, path: Optional[str]) -> None:
        if not path:
            return
        try:
            if os.path.exists(path):
                os.remove(path)
        except OSError:
            pass

    def _target_key(self) -> str:
        return f"target_chat:{self.owner_id}"

    def _resolve_target(self, msg: IncomingMessage) -> str:
        """指令的目标会话：群里发的就用当前群；私聊里用 /去 设置的，或最近转发过的会话。"""
        if msg.chat_type == "group":
            return msg.chat_id
        target = self.db.get_kv(self._target_key(), "") or ""
        if target:
            return target
        relay = self.db.last_relay()
        return str(relay["chat_id"]) if relay else ""

    def _deliver(
        self,
        chat_id: str,
        content: str,
        orig_msg_id: str = "",
        confirm_msg: Optional[IncomingMessage] = None,
    ) -> bool:
        """把主人写的话原样发到目标会话（优先回复原消息）。"""
        content = (content or "").strip()
        if not content:
            return False
        sent = False
        last_err: Optional[Exception] = None
        if orig_msg_id:
            try:
                self.feishu.reply_text(orig_msg_id, content)
                sent = True
            except Exception as exc:  # noqa: BLE001
                last_err = exc
                self.log.warning("回复原消息失败，改为直接发到会话：%s", exc)
        if not sent:
            try:
                self.feishu.send_text(chat_id, content)
                sent = True
            except Exception as exc:  # noqa: BLE001
                last_err = exc
                self.log.exception("发送到会话失败 chat_id=%s", chat_id)
        if sent:
            try:
                self.db.ui_add_message(chat_id, "out", content, sender="me")
                self.db.ui_touch_chat(chat_id, last_text=content)
            except Exception:  # noqa: BLE001
                self.log.exception("记录 UI 发出消息失败")
        if confirm_msg is not None:
            if sent:
                self._reply_text(confirm_msg, f"✓ 已发到 {chat_id}")
            else:
                self._reply_text(confirm_msg, f"发送失败：{str(last_err)[:200]}")
        return sent

    def _deliver_image(self, relay: Dict[str, Any], msg: IncomingMessage) -> bool:
        path = None
        try:
            path = self._download_first_image(msg)
            image_key = self.feishu.upload_image(path)
            orig_msg_id = str(relay.get("orig_msg_id") or "")
            if orig_msg_id:
                try:
                    self.feishu.reply_image(orig_msg_id, image_key)
                    return True
                except Exception:  # noqa: BLE001
                    self.log.warning("回复图片到原消息失败，改为直接发到会话", exc_info=True)
            self.feishu.send_image(str(relay.get("chat_id") or ""), image_key)
            return True
        except Exception as exc:  # noqa: BLE001
            self.log.exception("转发主人的图片失败")
            self._reply_text(msg, f"图片发送失败：{str(exc)[:200]}")
            return False
        finally:
            self._cleanup(path)

    # ------------------------------------------------------- human takeover
    def _handle_human_incoming(self, msg: IncomingMessage) -> None:
        """真人接管：消息进板子 UI（或转发给主人），不自动回复。"""
        if msg.msg_type not in ("text", "image", "post"):
            note = f"（对方发来一条 {msg.msg_type} 类型消息）"
            self.db.upsert_chat(msg.chat_id, msg.chat_type, note, msg.sender_id)
            self._ui_record_incoming(msg, note)
            if self.forward_owner:
                self._forward_to_owner(msg, text_override=note)
            return
        text = self._msg_text(msg)
        self.db.upsert_chat(msg.chat_id, msg.chat_type, text, msg.sender_id)
        self._ui_record_incoming(msg, text)
        if self.forward_owner:
            self._forward_to_owner(msg)

    def _forward_to_owner(self, msg: IncomingMessage, text_override: str = "") -> None:
        if not self.owner_id:
            self.log.warning("OWNER_OPEN_ID 未配置，无法转发 message_id=%s", msg.message_id)
            return
        kind = "群聊" if msg.chat_type == "group" else "私聊"
        body = (
            text_override
            or (msg.text or "").strip()
            or ("（对方发来图片）" if msg.image_keys else "（空消息）")
        )
        header = (
            f"【{kind}新消息】\n"
            f"会话：{msg.chat_id}\n"
            f"发送者：{msg.sender_id}\n"
            f"内容：\n{body}"
        )
        if msg.image_keys:
            header += "\n（附图片，见下一条）"
        footer = "\n————\n直接回复这条消息，我就把你说的话原样发到原会话；或用 /我来说 内容"
        try:
            resp = self.feishu.send_text_to_open_id(self.owner_id, header + footer)
        except Exception:  # noqa: BLE001
            self.log.exception("转发消息给主人失败")
            return
        forward_msg_id = str(((resp or {}).get("data") or {}).get("message_id") or "")
        if forward_msg_id:
            self.db.add_relay(
                forward_msg_id,
                msg.chat_id,
                msg.chat_type,
                msg.message_id,
                msg.sender_id,
            )

        if msg.image_keys:
            path = None
            try:
                path = self._download_first_image(msg)
                image_key = self.feishu.upload_image(path)
                resp_img = self.feishu.send_image_to_open_id(self.owner_id, image_key)
                img_msg_id = str(((resp_img or {}).get("data") or {}).get("message_id") or "")
                if img_msg_id:
                    self.db.add_relay(
                        img_msg_id,
                        msg.chat_id,
                        msg.chat_type,
                        msg.message_id,
                        msg.sender_id,
                    )
            except Exception:  # noqa: BLE001
                self.log.warning("转发图片给主人失败", exc_info=True)
                try:
                    self.feishu.send_text_to_open_id(
                        self.owner_id, "（图片转发失败，可让对方重发或稍后重试）"
                    )
                except Exception:  # noqa: BLE001
                    pass
            finally:
                self._cleanup(path)

    # --------------------------------------------------------- owner control
    def _handle_owner(self, msg: IncomingMessage) -> None:
        cmd = parse_command(msg.text)
        if cmd:
            if cmd.name == "say":
                self._cmd_say(msg, cmd.args)
            elif cmd.name == "go":
                self._cmd_go(msg, cmd.args)
            elif cmd.name == "chats":
                self._cmd_chats(msg)
            elif cmd.name == "takeover":
                self._cmd_takeover(msg, cmd.args)
            elif cmd.name == "release":
                self._cmd_release(msg)
            elif cmd.name == "unmask":
                self._cmd_set_mode(msg, "unmasked")
            elif cmd.name == "mask":
                self._cmd_set_mode(msg, "auto")
            return

        # 回复转发的消息 → 原样发到原会话
        parent = msg.parent_id or msg.root_id
        if parent:
            relay = self.db.get_relay(parent)
            if relay:
                if msg.image_keys and not (msg.text or "").strip():
                    self._deliver_image(relay, msg)
                    return
                text = (msg.text or "").strip()
                if not text:
                    self._reply_text(
                        msg, "回复内容为空：直接打字回复我转发的消息，我原样发到原会话。"
                    )
                    return
                self._deliver(
                    str(relay.get("chat_id") or ""),
                    text,
                    orig_msg_id=str(relay.get("orig_msg_id") or ""),
                    confirm_msg=msg,
                )
                return

        # 私聊里的普通消息：AI 私人助理，只回给主人，不发群
        if msg.chat_type == "p2p":
            if msg.msg_type not in ("text", "image", "post"):
                self._reply_text(
                    msg,
                    "私聊里支持文字、图片、文档链接；要发到群里请用 /我来说 内容 或回复转发的消息。",
                )
                return
            self._handle_ai(msg, "unmasked")
            return

        self.log.info("忽略主人发在群里的普通消息 message_id=%s", msg.message_id)

    def _cmd_say(self, msg: IncomingMessage, args: str) -> None:
        content = (args or "").strip()
        if not content:
            self._reply_text(msg, "用法：/我来说 要发到群里的原文\n（原样发出，不过模型）")
            return
        parent = msg.parent_id or msg.root_id
        relay = self.db.get_relay(parent) if parent else None
        if relay:
            self._deliver(
                str(relay.get("chat_id") or ""),
                content,
                orig_msg_id=str(relay.get("orig_msg_id") or ""),
                confirm_msg=msg,
            )
            return
        target = self._resolve_target(msg)
        if not target:
            self._reply_text(
                msg,
                "还没有目标会话：先在群里 @我 收到一条消息，或发 /去 <chat_id> 指定群。",
            )
            return
        self._deliver(target, content, confirm_msg=msg)

    def _cmd_go(self, msg: IncomingMessage, args: str) -> None:
        arg = (args or "").strip()
        if not arg:
            current = self.db.get_kv(self._target_key(), "") or "（未设置，默认最近收到消息的会话）"
            self._reply_text(
                msg,
                f"当前目标会话：{current}\n用法：/去 oc_xxxxxxxx（chat_id 可从 /群 里看）",
            )
            return
        match = re.search(r"(oc_[A-Za-z0-9]+)", arg)
        chat_id = match.group(1) if match else arg.split()[0]
        self.db.set_kv(self._target_key(), chat_id)
        self._reply_text(
            msg,
            f"已切换目标会话：{chat_id}\n之后 /我来说 内容 会发到这里；回复转发的消息按那条消息的原会话走。",
        )

    def _cmd_chats(self, msg: IncomingMessage) -> None:
        chats = self.db.list_chats(10)
        if not chats:
            self._reply_text(
                msg, "还没收到过消息。先在群里 @我 或私聊我一条，再发 /群 查看。"
            )
            return
        target = self.db.get_kv(self._target_key(), "")
        lines = ["最近活跃的会话（/去 <chat_id> 可切换目标）："]
        listed_ids = {str(chat.get("chat_id")) for chat in chats}
        if target and target not in listed_ids:
            lines.append(f"• {target}（已指定） ← 当前目标")
        for chat in chats:
            mark = " ← 当前目标" if chat.get("chat_id") == target else ""
            kind = "群聊" if chat.get("chat_type") == "group" else "私聊"
            snippet = str(chat.get("last_text") or "").replace("\n", " ")[:30]
            lines.append(f"• {chat['chat_id']}（{kind}）{mark}\n  最后消息：{snippet}")
        self._reply_text(msg, "\n".join(lines))

    def _cmd_takeover(self, msg: IncomingMessage, args: str) -> None:
        target = self._resolve_target(msg)
        if not target:
            self._reply_text(msg, "没有目标会话：先在群里 @我，或发 /去 <chat_id>。")
            return
        minutes = 30
        if args:
            match = re.search(r"\d+", args)
            if match:
                minutes = max(1, min(int(match.group(0)), 1440))
        current = self.db.effective_mode(target, self.default_mode)
        prev = current if current != "human" else None
        until = int(time.time()) + minutes * 60
        self.db.set_mode(target, "human", until_ts=until, prev_mode=prev)
        self._reply_text(
            msg,
            f"已接管 {target}：接下来 {minutes} 分钟不自动回复，别人发的消息我会转发给你。\n"
            "回复我转发的消息，或发 /我来说 内容，我就替你发过去。",
        )

    def _cmd_release(self, msg: IncomingMessage) -> None:
        target = self._resolve_target(msg)
        if not target:
            self._reply_text(msg, "没有目标会话：先在群里 @我，或发 /去 <chat_id>。")
            return
        row = self.db.get_mode_row(target) or {}
        prev = str(row.get("prev_mode") or "auto")
        if prev not in ("auto", "unmasked", "human"):
            prev = "auto"
        self.db.set_mode(target, prev, 0, None)
        label = {
            "auto": "分身自动回复",
            "unmasked": "服务台官方口吻自动回复",
            "human": "真人接管",
        }.get(prev, prev)
        self._reply_text(msg, f"已交还 {target}：恢复为「{label}」。")

    def _cmd_set_mode(self, msg: IncomingMessage, mode: str) -> None:
        target = self._resolve_target(msg)
        if not target:
            self._reply_text(msg, "没有目标会话：先在群里 @我，或发 /去 <chat_id>。")
            return
        self.db.set_mode(target, mode, 0, None)
        if mode == "auto":
            self._reply_text(msg, f"已穿马甲 {target}：之后用分身口吻自动回复。")
        else:
            self._reply_text(msg, f"已脱马甲 {target}：之后用服务台助手官方口吻自动回复。")

    # ------------------------------------------------------------------- AI
    def _handle_ai(self, msg: IncomingMessage, mode: str) -> None:
        if msg.msg_type not in ("text", "image", "post"):
            self.feishu.reply_text(
                msg.message_id, "我现在只会看文字、图片和图文混排消息，发文字或图片给我吧。"
            )
            return
        route = route_message(msg)
        self.log.info(
            "AI 回复 message_id=%s mode=%s intent=%s",
            msg.message_id,
            mode,
            route.intent.value,
        )
        if mode == "unmasked":
            system = self.cfg.official_persona
            enforce = False
        else:
            system = self.cfg.persona
            enforce = True
        self._dispatch(msg, route, system=system, enforce_persona=enforce)

    def _dispatch(
        self,
        msg: IncomingMessage,
        route: Route,
        system: str = "",
        enforce_persona: bool = False,
    ) -> None:
        handlers = {
            Intent.STATUS: self._handle_status,
            Intent.HELP: self._handle_help,
            Intent.MEETINGS: self._handle_meetings,
            Intent.SELFIE: self._handle_selfie,
            Intent.OCR: self._handle_ocr,
            Intent.IMAGE: self._handle_image,
            Intent.TTS: self._handle_tts,
        }
        if route.intent == Intent.CHAT:
            self._handle_chat(
                msg, route, system=system or self.cfg.persona, enforce_persona=enforce_persona
            )
        elif route.intent == Intent.DOC:
            self._handle_doc(msg, route, system=system or self.cfg.persona)
        else:
            handlers[route.intent](msg, route)

    # -------------------------------------------------------- persona checks
    def _persona_ok(self, text: str) -> bool:
        if not text:
            return False
        for word in getattr(self.cfg, "persona_banned", None) or []:
            if word and word in text:
                return False
        max_chars = int(getattr(self.cfg, "persona_max_chars", 0) or 0)
        if max_chars and len(text.strip()) > max_chars:
            return False
        return True

    def _clean_persona_reply(self, text: str) -> str:
        text = (text or "").strip()
        banned = getattr(self.cfg, "persona_banned", None) or []
        if banned:
            parts = re.split(r"(?<=[。！？!?\n])", text)
            kept = [p for p in parts if not any(b and b in p for b in banned)]
            text = "".join(kept).strip()
        max_chars = int(getattr(self.cfg, "persona_max_chars", 0) or 0)
        if max_chars and len(text) > max_chars:
            cut = text[:max_chars]
            match = re.search(r"^.*[。！？!?]", cut)
            if match and len(match.group(0)) >= max_chars * 0.5:
                text = match.group(0).strip()
            else:
                text = cut.rstrip("，,、；;：: ") + "…"
        text = re.sub(r"(?m)^\s*(#{1,6}\s+|[-*]\s+|\d+\.\s+)", "", text).strip()
        return text or "这个我不太确定，晚点回你。"

    # -------------------------------------------------------------- handlers
    def _handle_help(self, msg: IncomingMessage, route: Route) -> None:
        self._reply_text(msg, HELP_TEXT)

    def _handle_status(self, msg: IncomingMessage, route: Route) -> None:
        self._reply_text(msg, collect_status())

    def _handle_chat(
        self,
        msg: IncomingMessage,
        route: Route,
        system: Optional[str] = None,
        enforce_persona: bool = False,
    ) -> None:
        text = (route.text or "").strip()
        if not text:
            self._reply_text(msg, "在的，想聊什么？")
            return
        system = system or self.cfg.persona
        history = self.db.recent_messages(msg.sender_id, self.cfg.context_turns)
        messages: List[Dict[str, str]] = [{"role": "system", "content": system}]
        messages.extend(history)
        messages.append({"role": "user", "content": text})
        try:
            answer = self.model.chat(messages)
            if enforce_persona and not self._persona_ok(answer):
                max_chars = int(getattr(self.cfg, "persona_max_chars", 0) or 0) or 40
                banned = "、".join(getattr(self.cfg, "persona_banned", None) or [])
                retry_messages = messages + [
                    {"role": "assistant", "content": answer or ""},
                    {
                        "role": "user",
                        "content": (
                            f"重写：更短更口语，最多 {max_chars} 个字，1-3 句，"
                            f"不要用这些词：{banned or '敬语、列表、Markdown'}。直接给回复内容。"
                        ),
                    },
                ]
                try:
                    second = self.model.chat(retry_messages)
                    if second:
                        answer = second
                except Exception:  # noqa: BLE001
                    self.log.warning("分身口吻重写失败", exc_info=True)
            if enforce_persona:
                answer = self._clean_persona_reply(answer)
        except Exception:  # noqa: BLE001
            self.log.exception("文本模型调用失败")
            self._reply_text(msg, "模型没响应，稍后再试。")
            return
        answer = answer or "我想了一下，没想出来怎么回答。"
        self.db.add_message(msg.sender_id, "user", text)
        self.db.add_message(msg.sender_id, "assistant", answer)
        if enforce_persona:
            self._reply_text(msg, answer)
        else:
            self._reply_md(msg, answer)

    def _handle_image(self, msg: IncomingMessage, route: Route) -> None:
        if not msg.image_keys:
            self._reply_text(msg, "没看到图片，再发一次试试。")
            return
        path = None
        try:
            path = self._download_first_image(msg)
            question = (route.text or "").strip()
            if question:
                prompt = (
                    "请根据这张图片回答用户的问题。用户的问题："
                    f"{question}\n用中文回答，简洁准确，不要编造图片里没有的信息。"
                )
            else:
                prompt = "用中文简洁描述这张图片里的内容，抓住重点。"
            try:
                answer = self.model.describe_image(path, prompt)
            except Exception:  # noqa: BLE001
                self.log.exception("VLM 调用失败")
                self._reply_text(msg, "模型没响应，稍后再试。")
                return
            self._reply_md(msg, answer or "我看不清这张图。")
            if route.speak:
                self._speak_text(msg, answer)
        finally:
            self._cleanup(path)

    def _handle_ocr(self, msg: IncomingMessage, route: Route) -> None:
        if not msg.image_keys:
            self._reply_text(msg, "把要识别的图片一起发我；要读云文档就把文档链接发我。")
            return
        path = None
        try:
            path = self._download_first_image(msg)
            try:
                text = self.model.ocr_image(path)
            except Exception:  # noqa: BLE001
                self.log.exception("OCR 调用失败")
                self._reply_text(msg, "模型没响应，稍后再试。")
                return
            text = text or "（没有识别到文字）"
            self._reply_md(msg, "📄 **识别结果**\n\n" + text)
            if route.speak:
                self._speak_text(msg, text)
        finally:
            self._cleanup(path)

    def _handle_selfie(self, msg: IncomingMessage, route: Route) -> None:
        if self.camera is None:
            self._reply_text(msg, "摄像头没配置好。")
            return
        try:
            path = self.camera.capture()
        except Exception as exc:  # noqa: BLE001
            self.log.exception("摄像头抓帧失败")
            self._reply_text(msg, f"摄像头抓帧失败：{str(exc)[:300]}")
            return
        try:
            try:
                answer = self.model.describe_image(
                    path, "这是摄像头刚拍到的一帧画面。用中文简短描述你看到了什么，2-3 句话。"
                )
            except Exception:  # noqa: BLE001
                self.log.exception("VLM 调用失败")
                self._reply_text(msg, "拍到画面了，但模型没响应，稍后再试。")
                return
            self._reply_text(msg, "📷 " + (answer or "拍到一帧画面。"))
            try:
                image_key = self.feishu.upload_image(path)
                self.feishu.reply_image(msg.message_id, image_key)
            except Exception:  # noqa: BLE001
                self.log.warning("回传自拍图片失败", exc_info=True)
            if route.speak:
                self._speak_text(msg, answer)
        finally:
            self._cleanup(path)

    def _speak_text(self, msg: IncomingMessage, text: str) -> None:
        text = (text or "").strip()
        if not text:
            return
        text = text[:1000]
        try:
            audio, ctype = self.model.tts(text)
        except Exception as exc:  # noqa: BLE001
            self.log.exception("TTS 调用失败")
            self._reply_text(msg, f"语音合成失败：{str(exc)[:200]}")
            return

        ext = audio_ext(ctype, getattr(self.cfg, "tts_format", "wav"))
        digest = hashlib.md5(text.encode("utf-8")).hexdigest()[:10]
        path = os.path.join(tempfile.gettempdir(), f"helpdesk_tts_{digest}{ext}")
        with open(path, "wb") as fh:
            fh.write(audio)
        try:
            self._reply_text(msg, "🔊 好，念给你听。")
            if self.speaker is not None:
                try:
                    used = self.speaker.play(path)
                    self.log.info("喇叭播放完成 player=%s", used)
                except Exception:  # noqa: BLE001
                    self.log.exception("喇叭播放失败")
            try:
                file_key = self.feishu.upload_file(
                    path, file_name=f"reply{ext}", file_type="stream"
                )
                self.feishu.reply_file(msg.message_id, file_key)
            except Exception:  # noqa: BLE001
                self.log.warning("回传语音文件失败", exc_info=True)
        finally:
            self._cleanup(path)

    def _handle_tts(self, msg: IncomingMessage, route: Route) -> None:
        text = (route.text or "").strip()
        if not text:
            self._reply_text(
                msg, "想让我念什么？把内容写在后面，或者发张图说“说说看”。"
            )
            return
        if "说说" in (msg.text or "") and not msg.image_keys:
            try:
                answer = self.model.answer(self.cfg.official_persona, text)
                if answer:
                    text = answer
            except Exception:  # noqa: BLE001
                self.log.warning("TTS 前的问答失败，改为直接朗读原文", exc_info=True)
        self._speak_text(msg, text)

    # ------------------------------------------------------------------ docs
    def _doc_title(self, token: str) -> str:
        try:
            info = self.feishu.get_docx_info(token)
            return str(_get(info, "title") or "")
        except Exception:  # noqa: BLE001
            return ""

    def _fetch_doc(self, doc) -> Tuple[str, str, str]:
        kind, token = doc.kind, doc.token
        if kind == "wiki":
            node = self.feishu.get_wiki_node(token)
            obj_type = str(_get(node, "obj_type") or "")
            obj_token = str(_get(node, "obj_token") or "")
            title = str(_get(node, "title") or "云文档")
            if obj_type == "docx":
                return title, self.feishu.get_docx_raw(obj_token), "docx"
            if obj_type == "sheet":
                sheet_title, values = self.feishu.get_sheet_values(obj_token)
                return f"{title} / {sheet_title}", values_to_markdown(values), "sheet"
            raise FeishuError(f"暂不支持这种知识库节点类型：{obj_type or '未知'}")
        if kind in ("docx", "docs"):
            title = self._doc_title(token) or "云文档"
            return title, self.feishu.get_docx_raw(token), "docx"
        if kind == "sheets":
            sheet_title, values = self.feishu.get_sheet_values(token)
            return f"表格 / {sheet_title}", values_to_markdown(values), "sheet"
        raise FeishuError(f"暂不支持这种链接类型：{kind}")

    def _handle_doc(
        self, msg: IncomingMessage, route: Route, system: Optional[str] = None
    ) -> None:
        if route.doc is None:
            self._reply_text(msg, "把飞书云文档链接一起发我。")
            return
        try:
            title, content, kind = self._fetch_doc(route.doc)
        except Exception as exc:  # noqa: BLE001
            self.log.exception("读取文档失败")
            self._reply_text(msg, f"读文档失败：{str(exc)[:300]}")
            return

        content = (content or "").strip()
        if not content:
            self._reply_text(
                msg,
                "文档是空的，或者机器人没有权限读它（需要把机器人加为文档协作者）。",
            )
            return

        content = content[: self.cfg.max_doc_chars]
        question = URL_RE.sub(" ", route.text or "").strip(" ，,。.!！?？:：;；")
        if not question:
            question = "请用 3-5 条要点总结这篇文档的核心内容，最后用一句话说明这篇文档是讲什么的。"
        prompt = (
            f"下面是飞书云文档《{title}》的内容（可能已截断）：\n---\n{content}\n---\n"
            f"用户的问题：{question}\n"
            "请用中文简洁回答，只依据文档内容；文档里没有的信息就说“文档里没写”。"
        )
        try:
            answer = self.model.chat(
                [
                    {"role": "system", "content": system or self.cfg.persona},
                    {"role": "user", "content": prompt},
                ],
                max_tokens=1500,
            )
        except Exception:  # noqa: BLE001
            self.log.exception("文档总结模型调用失败")
            self._reply_md(msg, f"📄 **{title}**\n\n{self._truncate(content, 1500)}")
            return
        self._reply_md(msg, f"📄 **{title}**\n\n{answer}")

    # -------------------------------------------------------------- meetings
    def _get_calendar_id(self) -> str:
        if self._calendar_id:
            return self._calendar_id
        with self._cal_lock:
            if self._calendar_id:
                return self._calendar_id
            calendar = self.feishu.get_primary_calendar()
            cid = str(_get(calendar, "calendar_id") or "")
            if not cid:
                raise FeishuError("主日历没有 calendar_id")
            self._calendar_id = cid
            return cid

    def _handle_meetings(self, msg: IncomingMessage, route: Route) -> None:
        now = datetime.now(self._tz)
        start_ts, end_ts = meeting_range(route.when, now, self._tz)
        labels = {
            "today": "今天",
            "tomorrow": "明天",
            "day_after_tomorrow": "后天",
            "week": "本周（未来 7 天）",
            "next_week": "下周",
        }
        label = labels.get(route.when, "今天")
        try:
            calendar_id = self._get_calendar_id()
            events = self.feishu.list_calendar_events(calendar_id, start_ts, end_ts)
        except Exception as exc:  # noqa: BLE001
            self.log.exception("查询日程失败")
            self._reply_text(
                msg,
                f"查日程失败：{str(exc)[:300]}\n"
                "（需要给应用开 calendar:calendar:readonly 权限，并确保机器人能访问主日历）",
            )
            return

        events = [ev for ev in events if _event_status(ev) != "cancelled"]
        if route.when == "today":
            now_ts = int(now.timestamp())
            events = [
                ev
                for ev in events
                if (_event_ts(ev, "end") is None or _event_ts(ev, "end") >= now_ts)
            ]
        self._reply_text(msg, format_events(events, self._tz, label))
