"""界面场景：纯布局计算，输出可被 MaixPy / PIL 两种渲染器消费的绘制指令。

所有几何、配色、文本换行都在这里，点击命中测试也基于同一份指令，
保证"看到的"和"点到的"完全一致。
"""
from __future__ import annotations

W, H = 640, 480

# ---------------------------------------------------------------- 配色
BG = (248, 250, 252)
CARD = (255, 255, 255)
INK = (15, 23, 42)
SUB = (100, 116, 139)
FAINT = (148, 163, 184)
LINE = (226, 232, 240)
ACCENT = (37, 99, 235)
ACCENT_SOFT = (219, 234, 254)
BUBBLE_IN = (241, 245, 249)
BUBBLE_OUT = (37, 99, 235)
WHITE = (255, 255, 255)
KEY = (255, 255, 255)
KEY_ALT = (226, 232, 240)
KEY_PRESS = (203, 213, 225)
OK_GREEN = (16, 185, 129)
DANGER = (239, 68, 68)

TOPBAR_H = 44
LIST_ROW_H = 76
LIST_TOP = TOPBAR_H + 8

# 聊天页
CHAT_HEADER_H = 48
CHAT_HEADER_Y = TOPBAR_H
MSG_TOP = CHAT_HEADER_Y + CHAT_HEADER_H
KB_H = 148
INPUT_H = 40

PHRASES = [
    "收到，马上看",
    "稍等，我确认一下",
    "好的",
    "我在，你说",
    "这个我不太确定，晚点回你",
    "已经处理好了",
    "我这边看下日志",
    "方便发下截图吗",
]

KIND_LETTERS = "letters"
KIND_NUMBERS = "numbers"
KIND_PHRASES = "phrases"


# ---------------------------------------------------------------- 基础工具
def op_rect(x, y, w, h, color, rad=0, oid=None, border=None):
    return {"k": "r", "x": int(x), "y": int(y), "w": int(w), "h": int(h),
            "c": color, "rad": int(rad), "id": oid, "b": border}


def op_text(x, y, s, size=14, color=INK, oid=None, align="l", maxw=0, hit=None):
    return {"k": "t", "x": int(x), "y": int(y), "s": str(s), "size": int(size),
            "c": color, "id": oid, "align": align, "maxw": int(maxw),
            "hit": hit}


def char_w(ch, size):
    """估算字符宽度：CJK 按字号，ASCII 按 0.55 字号。"""
    o = ord(ch)
    if o > 0x2E7F:  # CJK / 全角
        return size
    if ch == " ":
        return size * 0.32
    if ch in ".,:;'|!i l":
        return size * 0.34
    if ch.isupper() or ch in "mwMW@#%&":
        return size * 0.72
    return size * 0.56


def text_w(s, size):
    return sum(char_w(c, size) for c in str(s))


def wrap(text, maxw, size, max_lines=99):
    """按像素宽度换行，返回行列表（超长自动省略）。"""
    text = str(text or "")
    lines = []
    cur = ""
    curw = 0.0
    for ch in text:
        if ch == "\n":
            lines.append(cur)
            cur, curw = "", 0.0
            continue
        cw = char_w(ch, size)
        if curw + cw > maxw and cur:
            lines.append(cur)
            cur, curw = "", 0.0
            if ch == " ":
                continue
        cur += ch
        curw += cw
        if len(lines) >= max_lines:
            break
    if cur or not lines:
        lines.append(cur)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1][:-1] + "…"
    return lines


def ellipsis(s, maxw, size):
    s = str(s or "")
    if text_w(s, size) <= maxw:
        return s
    out = ""
    for ch in s:
        if text_w(out + ch + "…", size) > maxw:
            break
        out += ch
    return out + "…"


def _row(keys, y, h, margin=6, gap=3, inset=0):
    """把 [(id,label,weight)] 均匀排成一行，返回绘制指令。"""
    usable = W - margin * 2 - inset * 2
    total = sum(k[2] for k in keys) or 1
    gap_total = gap * (len(keys) - 1)
    unit = (usable - gap_total) / total
    ops = []
    x = margin + inset
    for kid, label, weight in keys:
        kw = unit * weight
        ops.append(op_rect(x, y, kw, h, KEY, rad=6, oid=kid))
        ops.append(op_text(x + kw / 2, y + h / 2, label, 15, INK, align="c"))
        x += kw + gap
    return ops


def _topbar(title, status, status_ok=True, right_pill=None):
    ops = [op_rect(0, 0, W, TOPBAR_H, CARD),
           op_rect(0, TOPBAR_H - 1, W, 1, LINE),
           op_text(16, TOPBAR_H / 2, ellipsis(title, W - 130, 16), 16, INK, align="l")]
    ops[-1]["hit"] = None
    ops.append(op_text(W - 16, TOPBAR_H / 2, status, 12,
                       OK_GREEN if status_ok else DANGER, align="r"))
    return ops


# ---------------------------------------------------------------- 会话列表
def scene_list(state, chats, status="", status_ok=True):
    ops = _topbar("飞书 · 服务台", status, status_ok)
    ops.append(op_text(W - 16, TOPBAR_H / 2 - 11, "伪装模式", 10, FAINT, align="r"))

    if not chats:
        ops.append(op_text(W / 2, H / 2 - 30, "还没有消息", 16, SUB, align="c"))
        ops.append(op_text(W / 2, H / 2 - 4,
                           "群里 @机器人 或私聊机器人后，会话会出现在这里",
                           12, FAINT, align="c"))
        ops.append(op_rect(16, H - 64, W - 32, 44, ACCENT_SOFT, rad=10))
        ops.append(op_text(W / 2, H - 42, "默认「真人回复」：你在这里打字，机器人替你发出去",
                           12, ACCENT, align="c"))
        return ops

    visible = max(1, (H - LIST_TOP - 8) // LIST_ROW_H)
    start = min(max(0, state.list_scroll), max(0, len(chats) - visible))
    for i, chat in enumerate(chats[start:start + visible]):
        idx = start + i
        y = LIST_TOP + i * LIST_ROW_H
        ops.append(op_rect(8, y, W - 16, LIST_ROW_H - 8, CARD, rad=12, oid=f"chat:{idx}"))
        avatar = chat.get("title") or "聊"
        ops.append(op_rect(20, y + 12, 44, 44, ACCENT_SOFT, rad=22))
        ops.append(op_text(42, y + 34, avatar[:1], 18, ACCENT, align="c"))
        ops.append(op_text(76, y + 14, ellipsis(chat.get("title") or "", W - 132, 15),
                           15, INK, maxw=W - 132))
        ops.append(op_text(W - 20, y + 16, chat.get("time") or "", 11, FAINT, align="r"))
        ops.append(op_text(76, y + 40, ellipsis(chat.get("last_text") or "", W - 132, 12),
                           12, SUB, maxw=W - 132))
        unread = int(chat.get("unread") or 0)
        if unread:
            ops.append(op_rect(W - 40, y + 38, 24, 20, DANGER, rad=10))
            ops.append(op_text(W - 28, y + 48, str(min(unread, 99)), 11, WHITE, align="c"))
        if chat.get("ai"):
            ops.append(op_rect(76, y + 56, 46, 16, ACCENT_SOFT, rad=8))
            ops.append(op_text(99, y + 64, "AI 代回", 9, ACCENT, align="c"))
        ops.append(op_rect(8, y + LIST_ROW_H - 9, W - 16, 1, LINE))
    return ops


# ---------------------------------------------------------------- 聊天页
def scene_chat(state, chat, messages, ai_on, status="", status_ok=True):
    title = chat.get("title") or "会话"
    ops = _topbar(title, status, status_ok)

    # 头部：返回 + AI 开关
    hy = CHAT_HEADER_Y
    ops.append(op_rect(0, hy, W, CHAT_HEADER_H, CARD))
    ops.append(op_rect(0, hy + CHAT_HEADER_H - 1, W, 1, LINE))
    ops.append(op_rect(8, hy + 6, 36, 36, BG, rad=8, oid="back"))
    ops.append(op_text(26, hy + 24, "‹", 24, INK, align="c"))
    sub = "AI 自动回复中" if ai_on else "真人回复 · 以机器人身份发出"
    ops.append(op_text(52, hy + 24, ellipsis(sub, W - 168, 12), 12,
                       ACCENT if ai_on else SUB, align="l"))

    pill_w = 96
    pill_x = W - pill_w - 12
    ops.append(op_rect(pill_x, hy + 9, pill_w, 30,
                       ACCENT if ai_on else KEY_ALT, rad=15, oid="ai_toggle"))
    ops.append(op_text(pill_x + pill_w / 2, hy + 24,
                       "AI 代回 开" if ai_on else "AI 代回 关", 12,
                       WHITE if ai_on else SUB, align="c"))

    kb = state.keyboard
    if kb:
        msg_bottom = H - KB_H - INPUT_H - 6
    else:
        msg_bottom = H - 68 - INPUT_H - 6
    msg_h = msg_bottom - MSG_TOP

    # 消息气泡
    ops.extend(_bubbles(messages, MSG_TOP, msg_h, state.msg_scroll))

    # 上下滚动
    ops.append(op_rect(W - 30, MSG_TOP + 4, 22, 22, CARD, rad=6, oid="up"))
    ops.append(op_text(W - 19, MSG_TOP + 15, "▲", 10, SUB, align="c"))
    ops.append(op_rect(W - 30, MSG_TOP + 30, 22, 22, CARD, rad=6, oid="down"))
    ops.append(op_text(W - 19, MSG_TOP + 41, "▼", 10, SUB, align="c"))

    # 输入框
    iy = msg_bottom + 6
    ops.append(op_rect(8, iy, W - 16, INPUT_H, CARD, rad=10, border=LINE, oid="input"))
    shown = state.input_text
    maxw = W - 40
    while text_w(shown, 14) > maxw and shown:
        shown = shown[1:]
    ops.append(op_text(18, iy + INPUT_H / 2, shown or "点这里输入回复…", 14,
                       INK if state.input_text else FAINT, maxw=maxw))
    if state.input_text and state.cursor_on:
        cx = 18 + text_w(shown, 14) + 1
        ops.append(op_rect(cx, iy + 9, 2, INPUT_H - 18, ACCENT))

    if kb:
        ops.extend(_keyboard(state))
    else:
        by = H - 62
        ops.append(op_rect(8, by, 132, 54, CARD, rad=10, oid="kb_toggle"))
        ops.append(op_text(74, by + 27, "键盘", 14, INK, align="c"))
        ops.append(op_rect(148, by, 150, 54, CARD, rad=10, oid="ai_draft"))
        ops.append(op_text(223, by + 27, "AI 代写", 14, ACCENT, align="c"))
        ops.append(op_rect(306, by, W - 314, 54, ACCENT, rad=10, oid="send"))
        ops.append(op_text(306 + (W - 314) / 2, by + 27, "发送（伪装成机器人）", 14,
                           WHITE, align="c"))
    return ops


def _bubbles(messages, top, height, scroll):
    ops = []
    if not messages:
        ops.append(op_text(W / 2, top + height / 2 - 10,
                           "这里还没有消息", 13, FAINT, align="c"))
        return ops
    size = 13
    line_h = 18
    pad = 8
    max_bubble = W - 120

    items = []
    for m in messages:
        text = m.get("text") or ""
        lines = wrap(text, max_bubble - pad * 2, size, max_lines=8)
        bw = max(text_w(l, size) for l in lines) + pad * 2
        bh = len(lines) * line_h + pad * 2 - 4
        items.append((m, lines, bw, bh))

    skip = max(0, int(scroll))
    end = len(items) - skip
    y = top + height - 6
    drawn = 0
    for m, lines, bw, bh in reversed(items[:end]):
        if y - bh < top:
            break
        y -= bh
        out = m.get("dir") == "out"
        x = W - 12 - bw - 26 if out else 12
        ops.append(op_rect(x, y, bw, bh, BUBBLE_OUT if out else BUBBLE_IN, rad=10))
        ty = y + pad - 2
        for line in lines:
            ops.append(op_text(x + pad, ty + line_h / 2, line, size,
                               WHITE if out else INK))
            ty += line_h
        y -= 6
        drawn += 1
        if drawn >= 40:
            break
    return ops


def _keyboard(state):
    ops = [op_rect(0, H - KB_H, W, KB_H, (241, 245, 249)),
           op_rect(0, H - KB_H, W, 1, LINE)]
    if state.kb_kind == KIND_PHRASES:
        ops.extend(_phrase_panel())
        return ops

    top = H - KB_H + 4
    kh = 33
    gap = 3
    if state.kb_kind == KIND_LETTERS:
        row1 = [(f"k:{c}", c.upper() if state.shift else c, 1) for c in "qwertyuiop"]
        row2 = [(f"k:{c}", c.upper() if state.shift else c, 1) for c in "asdfghjkl"]
        row3 = [("key:shift", "大写", 1.4)]
        row3 += [(f"k:{c}", c.upper() if state.shift else c, 1) for c in "zxcvbnm"]
        row3 += [("key:back", "删除", 1.4)]
        mode_label = "123"
    else:
        row1 = [(f"k:{c}", c, 1) for c in "1234567890"]
        row2 = [(f"k:{c}", c, 1) for c in "-/:;()$&@\""]
        row3 = [("key:shift", "大写", 1.4)]
        row3 += [(f"k:{c}", c, 1) for c in ".,?!'"]
        row3 += [("key:back", "删除", 1.4)]
        mode_label = "ABC"

    ops.extend(_row(row1, top, kh))
    ops.extend(_row(row2, top + kh + gap, kh, inset=18))
    ops.extend(_row(row3, top + (kh + gap) * 2, kh))
    row4 = [("key:mode", mode_label, 1.3), ("key:phrase", "短语", 1.3),
            ("key:space", "空格", 4.0), ("send", "发送", 1.9)]
    y4 = top + (kh + gap) * 3
    usable = W - 12 - 3 * 3
    total = sum(k[2] for k in row4)
    unit = (usable - 3 * 3) / total
    x = 6
    for kid, label, weight in row4:
        kw = unit * weight
        if kid == "send":
            ops.append(op_rect(x, y4, kw, kh, ACCENT, rad=6, oid="send"))
            ops.append(op_text(x + kw / 2, y4 + kh / 2, label, 14, WHITE, align="c"))
        else:
            ops.append(op_rect(x, y4, kw, kh, KEY_ALT if kid.startswith("key:") else KEY,
                               rad=6, oid=kid))
            ops.append(op_text(x + kw / 2, y4 + kh / 2, label, 13, INK, align="c"))
        x += kw + 3
    return ops


def _phrase_panel():
    ops = []
    top = H - KB_H + 4
    cols, rows = 2, 3
    gap = 4
    cw = (W - 12 - gap) / cols
    ch = (KB_H - 34 - gap * (rows - 1) - 4) / rows
    for i, phrase in enumerate(PHRASES):
        r, c = divmod(i, cols)
        if r >= rows:
            break
        x = 6 + c * (cw + gap)
        y = top + r * (ch + gap)
        ops.append(op_rect(x, y, cw, ch, KEY, rad=6, oid=f"ph:{i}"))
        ops.append(op_text(x + cw / 2, y + ch / 2, ellipsis(phrase, cw - 12, 12),
                           12, INK, align="c"))
    y4 = H - 30
    ops.append(op_rect(6, y4, 100, 26, KEY_ALT, rad=6, oid="key:mode"))
    ops.append(op_text(56, y4 + 13, "ABC", 12, INK, align="c"))
    ops.append(op_rect(112, y4, 100, 26, KEY_ALT, rad=6, oid="key:back"))
    ops.append(op_text(162, y4 + 13, "删除", 12, INK, align="c"))
    ops.append(op_rect(W - 106, y4, 100, 26, ACCENT, rad=6, oid="send"))
    ops.append(op_text(W - 56, y4 + 13, "发送", 12, WHITE, align="c"))
    return ops


def scene_scan(state, status="", cam_ok=True):
    """扫码配置页：中间是摄像头预览（ui_maix 直接画帧），这里只画叠加层。"""
    ops = [op_rect(0, 0, W, 64, INK),
           op_text(W / 2, 24, "扫码连接飞书", 16, WHITE, align="c"),
           op_text(W / 2, 48, "手机打开 qr.html 生成二维码，对准镜头", 11,
                   (203, 213, 225), align="c")]
    ops.append(op_rect(8, H - 52, W - 16, 44, CARD, rad=10))
    ops.append(op_text(W / 2 + 44, H - 30, status or "扫描中…", 13,
                       OK_GREEN if cam_ok else DANGER, align="c"))
    ops.append(op_rect(8, H - 52, 96, 44, KEY_ALT, rad=10, oid="scan_skip"))
    ops.append(op_text(56, H - 30, "稍后", 13, SUB, align="c"))
    return ops


# ---------------------------------------------------------------- 命中测试
def hit(ops, x, y):
    for op in reversed(ops):
        if op["k"] != "r" or not op.get("id"):
            continue
        if op["x"] <= x <= op["x"] + op["w"] and op["y"] <= y <= op["y"] + op["h"]:
            return op["id"]
    return None
