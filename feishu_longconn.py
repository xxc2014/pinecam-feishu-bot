from __future__ import annotations

import logging
from typing import Callable, Optional

from router import IncomingMessage, clean_text, extract_content

log = logging.getLogger(__name__)


def incoming_from_event(data) -> Optional[IncomingMessage]:
    """把 lark-oapi 的 P2ImMessageReceiveV1 事件对象转成内部消息模型。"""
    event = getattr(data, "event", None)
    if event is None:
        return None
    message = getattr(event, "message", None)
    sender = getattr(event, "sender", None)
    if message is None:
        return None
    # 忽略机器人自己发的消息，避免互相回复
    if sender is not None and getattr(sender, "sender_type", "user") == "app":
        return None

    msg_type = getattr(message, "message_type", "") or ""
    content = getattr(message, "content", "") or "{}"
    text, images = extract_content(msg_type, content)

    mention_keys = []
    for mention in getattr(message, "mentions", None) or []:
        key = getattr(mention, "key", None)
        if key:
            mention_keys.append(key)
        name = getattr(mention, "name", None)
        if name:
            text = text.replace("@" + name, " ")
    text = clean_text(text, mention_keys)

    sender_id = ""
    sender_id_obj = getattr(sender, "sender_id", None) if sender is not None else None
    if sender_id_obj is not None:
        sender_id = getattr(sender_id_obj, "open_id", "") or ""

    return IncomingMessage(
        message_id=getattr(message, "message_id", "") or "",
        chat_id=getattr(message, "chat_id", "") or "",
        chat_type=getattr(message, "chat_type", "p2p") or "p2p",
        sender_id=sender_id,
        msg_type=msg_type,
        text=text,
        image_keys=images,
        mentioned=True,
        parent_id=getattr(message, "parent_id", "") or "",
        root_id=getattr(message, "root_id", "") or "",
    )


def build_event_handler(on_message: Callable[[IncomingMessage], None]):
    import lark_oapi as lark
    from lark_oapi.api.im.v1 import P2ImMessageReceiveV1

    def _on_message(data: P2ImMessageReceiveV1) -> None:
        try:
            msg = incoming_from_event(data)
            if msg is None:
                return
            log.info(
                "收到消息 message_id=%s chat_type=%s chat_id=%s sender_id=%s msg_type=%s text=%r",
                msg.message_id,
                msg.chat_type,
                msg.chat_id,
                msg.sender_id,
                msg.msg_type,
                (msg.text or "")[:80],
            )
            on_message(msg)
        except Exception:
            log.exception("处理飞书事件时出错")

    return (
        lark.EventDispatcherHandler.builder("", "")
        .register_p2_im_message_receive_v1(_on_message)
        .build()
    )


def start_long_connection(app_id: str, app_secret: str, on_message, log_level=None):
    import lark_oapi as lark

    handler = build_event_handler(on_message)
    level = log_level if log_level is not None else lark.LogLevel.INFO
    client = lark.ws.Client(app_id, app_secret, event_handler=handler, log_level=level)
    log.info("飞书长连接启动中（不需要公网 IP / 内网穿透）…")
    client.start()
