"""PIL 预览渲染器：把 ui_scene 的绘制指令渲染成 PNG，用于本地验证界面效果。

用法：
    python ui_preview.py [输出目录]
不依赖 MaixPy / 硬件，Windows / Linux 桌面都能跑。
"""
from __future__ import annotations

import sys
from pathlib import Path

import ui_scene as S


class PreviewData:
    """演示用假数据，模拟 3 个会话和一段对话。"""

    def __init__(self):
        self._chats = [
            {"chat_id": "oc_a1b2c3d4", "title": "群聊 c3d4", "sub": "群聊", "last_text": "明天下午三点开会吗？", "time": "14:02", "unread": 2, "ai": False},
            {"chat_id": "oc_e5f6g7h8", "title": "群聊 g7h8", "sub": "群聊", "last_text": "收到，马上看", "time": "13:48", "unread": 0, "ai": True},
            {"chat_id": "oc_p9q0r1s2", "title": "私聊 r1s2", "sub": "私聊", "last_text": "机器人状态怎么样", "time": "12:20", "unread": 0, "ai": False},
        ]
        self._msgs = {
            "oc_a1b2c3d4": [
                {"dir": "in", "text": "在吗，帮我看下服务台机器人今天状态怎么样", "ts": 1},
                {"dir": "out", "text": "在的，我看一下", "ts": 2},
                {"dir": "in", "text": "明天下午三点开会吗？", "ts": 3},
            ],
            "oc_e5f6g7h8": [
                {"dir": "in", "text": "打印机又卡纸了", "ts": 1},
                {"dir": "out", "text": "收到，我马上过去看看", "ts": 2},
            ],
            "oc_p9q0r1s2": [
                {"dir": "in", "text": "机器人状态怎么样", "ts": 1},
            ],
        }
        self._ai = {"oc_e5f6g7h8": True}

    def status(self):
        return "在线", True

    def list_chats(self):
        return [dict(c) for c in self._chats]

    def messages(self, chat_id):
        return [dict(m) for m in self._msgs.get(chat_id, [])]

    def mark_read(self, chat_id):
        for c in self._chats:
            if c["chat_id"] == chat_id:
                c["unread"] = 0

    def ai_enabled(self, chat_id):
        return bool(self._ai.get(chat_id))

    def set_ai(self, chat_id, on):
        self._ai[chat_id] = bool(on)
        for c in self._chats:
            if c["chat_id"] == chat_id:
                c["ai"] = bool(on)

    def send(self, chat_id, text):
        self._msgs.setdefault(chat_id, []).append({"dir": "out", "text": text, "ts": 9})
        return True

    def ai_draft(self, chat_id, last_in):
        return "这个我不太确定，晚点回你"


def _load_font(size, cache):
    from PIL import ImageFont

    if size in cache:
        return cache[size]
    for path in (
        r"C:\Windows\Fonts\msyh.ttc",
        r"C:\Windows\Fonts\msyhbd.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/System/Library/Fonts/PingFang.ttc",
    ):
        try:
            if Path(path).exists():
                font = ImageFont.truetype(path, size)
                cache[size] = font
                return font
        except Exception:
            continue
    font = ImageFont.load_default()
    cache[size] = font
    return font


def render_ops(ops, out_path, scale=1):
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (S.W, S.H), S.BG)
    draw = ImageDraw.Draw(img)
    fonts = {}
    for op in ops:
        if op["k"] == "r":
            x, y, w, h = op["x"], op["y"], op["w"], op["h"]
            rad = max(0, min(op.get("rad", 0), w // 2, h // 2))
            box = [x, y, x + w - 1, y + h - 1]
            if rad:
                draw.rounded_rectangle(box, radius=rad, fill=op["c"],
                                       outline=op.get("b"), width=1 if op.get("b") else 0)
            else:
                draw.rectangle(box, fill=op["c"], outline=op.get("b"), width=1 if op.get("b") else 0)
        elif op["k"] == "t":
            size = max(8, int(op["size"]))
            font = _load_font(size, fonts)
            text = str(op["s"])
            if op.get("maxw"):
                text = S.ellipsis(text, op["maxw"], size)
            anchor = {"l": "lm", "c": "mm", "r": "rm"}.get(op.get("align", "l"), "lm")
            draw.text((op["x"], op["y"]), text, font=font, fill=op["c"], anchor=anchor)
    if scale != 1:
        img = img.resize((S.W * scale, S.H * scale), Image.LANCZOS)
    img.save(out_path)
    return out_path


def render_demo(out_dir):
    from ui_core import UIController

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    data = PreviewData()
    ctrl = UIController(data)
    ctrl.refresh()
    files = {}

    files["01_list"] = render_ops(ctrl.scene(), out / "01_list.png")

    ctrl.open_chat("oc_a1b2c3d4")
    files["02_chat"] = render_ops(ctrl.scene(), out / "02_chat.png")

    ctrl.keyboard = True
    ctrl.kb_kind = S.KIND_LETTERS
    ctrl.input_text = "kai hui"
    files["03_keyboard"] = render_ops(ctrl.scene(), out / "03_keyboard.png")

    ctrl.kb_kind = S.KIND_PHRASES
    files["04_phrases"] = render_ops(ctrl.scene(), out / "04_phrases.png")

    ctrl.kb_kind = S.KIND_LETTERS
    ctrl.input_text = "开，三点见"
    ctrl.keyboard = False
    ctrl.ai_on = False
    files["05_ready"] = render_ops(ctrl.scene(), out / "05_ready.png")

    ctrl.open_chat("oc_e5f6g7h8")
    ctrl.input_text = "收到，我马上过去看看"
    files["06_ai_on"] = render_ops(ctrl.scene(), out / "06_ai_on.png")

    return files


if __name__ == "__main__":
    target = sys.argv[1] if len(sys.argv) > 1 else "ui_preview"
    for name, path in render_demo(target).items():
        print(name, "->", path)
