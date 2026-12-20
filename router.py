"""router.py —— 消息路由与主人指令（重建版：按用法反推，2026-12-20）

原始 router.py 在打包 v1.1.0 时遗失，本文件是依据 handlers.py / feishu_longconn.py /
ui_*.py / HELP_TEXT 的实际用法反推重建的。纯标准库，Python 3.10+。

对外接口（handlers.py / feishu_longconn.py 实际用到的）：
    IncomingMessage                 消息模型，feishu_longconn 用关键字参数构造
    clean_text(text, mention_keys)  去掉 @_user_N 占位、压缩空白
    extract_content(msg_type, content) -> (text, image_keys)
    URL_RE                          编译好的 URL 正则（handlers._handle_doc 用它抹掉链接）
    Intent                          枚举：CHAT / HELP / STATUS / MEETINGS / DOC / OCR / IMAGE / SELFIE / TTS
    DocLink                         飞书文档链接（kind + token），Route.doc
    Route                           路由结果：intent / text / speak / doc / when / urls / raw
    Command                         主人指令：name / args / raw
    parse_command(text) -> Optional[Command]
    route_message(msg, text=None, has_image=None) -> Route
    find_doc(text) -> Optional[DocLink]

意图与关键字的对应关系、指令别名等均为反推假设，详见同目录 ROUTER_NOTES.md。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple

__all__ = [
    "IncomingMessage",
    "Intent",
    "Route",
    "DocLink",
    "Command",
    "URL_RE",
    "DOC_URL_RE",
    "WHEN_VALUES",
    "COMMAND_ALIASES",
    "clean_text",
    "extract_content",
    "parse_command",
    "parse_when",
    "find_doc",
    "route_message",
]


# ------------------------------------------------------------------ 消息模型
@dataclass
class IncomingMessage:
    """内部消息模型；feishu_longconn.incoming_from_event 按这些字段的关键字参数构造。"""

    message_id: str = ""
    chat_id: str = ""
    chat_type: str = "p2p"  # "p2p" / "group"
    sender_id: str = ""
    msg_type: str = "text"  # text / post / image / file / audio / ...
    text: str = ""
    image_keys: List[str] = field(default_factory=list)
    mentioned: bool = False
    parent_id: str = ""
    root_id: str = ""

    @property
    def has_image(self) -> bool:
        return bool(self.image_keys)


# ------------------------------------------------------------------ URL
# URL 里不会出现中文和这些标点；把中文也排除掉，避免 "https://x/docx/abc这篇讲了什么" 把中文吞进链接
_URL_TAIL = r"[^\s<>\"'()（）\[\]【】{}，。；！？：、）》」』\u4e00-\u9fff]"
_FEISHU_HOST = r"(?:feishu\.cn|feishu\.net|larksuite\.com|larksuite\.net|lark\.com|larkoffice\.com)"
URL_RE = re.compile(
    r"(?:https?://)?(?:[\w-]+\.)*" + _FEISHU_HOST + r"/" + _URL_TAIL + r"+"
    r"|https?://" + _URL_TAIL + r"+",
    re.IGNORECASE,
)
# 飞书文档链接：/docx/<token> /docs/<token> /wiki/[space/]<token> /sheets/<token> /base/<token> ...
DOC_URL_RE = re.compile(
    r"(?:https?://)?(?:[\w-]+\.)*" + _FEISHU_HOST + r"/"
    r"(docx|docs|wiki|sheets|base|bitable|file|minutes|mindnote|slides)/(?:space/|s/)?([A-Za-z0-9]+)",
    re.IGNORECASE,
)


@dataclass
class DocLink:
    """Route.doc：handlers._fetch_doc 按 kind 分支（wiki / docx / docs /sheets）。"""

    kind: str  # wiki / docx / docs / sheets / base / ...
    token: str
    url: str = ""


def find_doc(text: str) -> Optional[DocLink]:
    """从文本里找出第一个飞书文档/知识库/表格链接。"""
    match = DOC_URL_RE.search(text or "")
    if not match:
        return None
    kind = match.group(1).lower()
    if kind == "bitable":
        kind = "base"
    return DocLink(kind=kind, token=match.group(2), url=match.group(0))


# ------------------------------------------------------------------ 文本清洗
_PLACEHOLDER_RE = re.compile(r"@\s*_user_\d+")


def clean_text(text: str, mention_keys: Optional[List[str]] = None) -> str:
    """去掉 @占位（@_user_N 以及 mentions 里给出的 key），合并多余空白，首尾去空白。

    feishu_longconn 已经先用 "@"+名字 替换过一次；这里再做兜底，保证群聊里 @机器人
    之后剩下的文本干净。多段文本（post）的换行保留。
    """
    if not text:
        return ""
    out = str(text)
    for key in mention_keys or []:
        key = str(key or "").strip()
        if not key:
            continue
        if key.startswith("@"):
            key = key[1:]
        out = out.replace("@" + key, " ")
    out = _PLACEHOLDER_RE.sub(" ", out)
    lines = [re.sub(r"[ \t\u3000]+", " ", line).strip() for line in out.splitlines()]
    out = "\n".join(lines)
    out = re.sub(r"\n{3,}", "\n\n", out)
    return out.strip()


# ------------------------------------------------------------------ 内容解析
def _post_to_text(post: Any) -> Tuple[str, List[str]]:
    """富文本 post → (文本, 图片 key 列表)。
    结构：{"zh_cn": {"title": "...", "content": [[{tag:...}, ...], ...]}}，
    旧格式可能直接是 {"title": ..., "content": [...]}。
    """
    if not isinstance(post, dict):
        return "", []
    body: Any = post
    if "content" not in post:
        locales = [k for k, v in post.items() if isinstance(v, dict) and "content" in v]
        if not locales:
            return "", []
        if "zh_cn" in locales:
            locales.remove("zh_cn")
            locales.insert(0, "zh_cn")
        body = post[locales[0]]
    if not isinstance(body, dict):
        return "", []

    title = str(body.get("title") or "").strip()
    images: List[str] = []
    paragraphs: List[str] = []
    content = body.get("content")
    if isinstance(content, dict):
        content = [content]
    if isinstance(content, (list, tuple)):
        for para in content:
            if isinstance(para, dict):
                para = [para]
            if not isinstance(para, (list, tuple)):
                if isinstance(para, str):
                    paragraphs.append(para.strip())
                continue
            pieces: List[str] = []
            for node in para:
                if isinstance(node, str):
                    pieces.append(node)
                    continue
                if not isinstance(node, dict):
                    continue
                tag = str(node.get("tag") or "").lower()
                if tag == "img":
                    key = node.get("image_key") or node.get("imageKey")
                    if key:
                        images.append(str(key))
                elif tag == "at":
                    name = node.get("user_name") or node.get("userName") or node.get("user_id") or ""
                    pieces.append("@" + str(name) if name else " ")
                elif tag in ("media", "hr", "emotion"):
                    continue
                elif tag in ("a", "href"):
                    pieces.append(str(node.get("text") or node.get("href") or ""))
                else:
                    piece = node.get("text")
                    if piece is not None:
                        pieces.append(str(piece))
            paragraphs.append("".join(pieces).strip())

    text = "\n".join(paragraphs)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if title:
        text = title + ("\n" + text if text else "")
    return text, images


def extract_content(msg_type: str, content: Any) -> Tuple[str, List[str]]:
    """把飞书消息的 content（JSON 字符串）解析成 (文本, 图片 image_key 列表)。

    - text:  {"text": "hello @_user_1"}                 → ("hello @_user_1", [])
    - post:  富文本，含 title / 多段 / 图片 / @ / 超链接   → (拼接文本, [image_key...])
    - image: {"image_key": "img_v2_xxx"}                 → ("", ["img_v2_xxx"])
    - file / audio / media / sticker / ...               → ("", [])
    - content 不是合法 JSON 时：text 类型原样返回，其它类型视为空
    """
    msg_type = (msg_type or "").strip().lower()
    data: Any = content
    if isinstance(content, (bytes, bytearray)):
        content = content.decode("utf-8", "ignore")
    if isinstance(content, str):
        raw = content.strip()
        if not raw:
            return "", []
        try:
            data = json.loads(raw)
        except ValueError:
            return (raw, []) if msg_type == "text" else ("", [])

    if msg_type == "text":
        if isinstance(data, dict):
            return str(data.get("text") or ""), []
        return (str(data), []) if data is not None else ("", [])
    if msg_type == "post":
        return _post_to_text(data)
    if msg_type == "image":
        if isinstance(data, dict):
            key = data.get("image_key") or data.get("imageKey")
            return "", ([str(key)] if key else [])
        return "", []
    if msg_type in (
        "file", "audio", "media", "sticker", "share_chat", "share_user",
        "interactive", "location", "video_chunk", "merged_rows", "system",
    ):
        # handlers 对这些类型有专门提示（"只会看文字、图片和图文混排消息"），这里不给文本
        return "", []

    # 未知类型：尽力而为，只认 text / image_key
    text, images = "", []
    if isinstance(data, dict):
        if data.get("text"):
            text = str(data.get("text"))
        key = data.get("image_key") or data.get("imageKey")
        if key:
            images.append(str(key))
    return text, images


# ------------------------------------------------------------------ 意图
class Intent(Enum):
    CHAT = "chat"            # 普通聊天（默认）
    HELP = "help"            # 帮助 / 指令说明
    STATUS = "status"        # 板子状态
    MEETINGS = "meetings"    # 日程 / 会议
    DOC = "doc"              # 飞书云文档 / 知识库 / 表格链接
    OCR = "ocr"              # 图片识字
    IMAGE = "image"          # 看图（VLM 描述 / 回答关于图片的问题）
    SELFIE = "selfie"        # 板载摄像头自拍
    TTS = "tts"              # 语音朗读


WHEN_VALUES = ("today", "tomorrow", "day_after_tomorrow", "week", "next_week")


@dataclass
class Route:
    """路由结果。handlers 用到的字段：intent / text / speak / doc / when。"""

    intent: Intent
    text: str = ""                 # 去掉指令词后的正文（CHAT/IMAGE/OCR/TTS/DOC 都读它）
    speak: bool = False            # 是否同时朗读回复（IMAGE / OCR / SELFIE 处理器会看）
    doc: Optional[DocLink] = None  # DOC 意图时的文档链接
    when: str = "today"            # MEETINGS 意图的时间范围，见 WHEN_VALUES
    urls: Tuple[str, ...] = ()     # 文本里出现的所有链接（附加信息）
    raw: str = ""                  # 清洗后的原文


# 关键字表（全部小写匹配）
HELP_EXACT = {"帮助", "help", "?", "？", "/help", "/帮助", "指令", "命令", "菜单", "功能", "你能做什么", "你会什么"}
HELP_KEYWORDS = ("帮助", "help", "怎么用", "怎么玩", "能做什么", "你会什么", "有什么功能", "使用说明", "指令列表", "使用帮助")
STATUS_KEYWORDS = ("状态", "status", "运行情况", "运行时长", "活着吗", "还活着", "在线吗", "死了吗", "板子怎么样", "机器人怎么样")
MEETING_KEYWORDS = ("日程", "有什么会", "有哪些会", "几场会", "会议安排", "会安排", "日历", "会议", "meetings", "schedule", "calendar")
SELFIE_KEYWORDS = (
    "自拍", "拍一张", "拍张", "拍个照", "拍照", "来张照片", "来张图",
    "看看周围", "看看你周围", "看看你身边", "看看身边", "看看你现在", "你现在看到",
    "看看镜头", "看看外面", "拍下来", "拍一下", "selfie",
)
OCR_KEYWORDS = (
    "ocr", "识别文字", "文字识别", "图片识别", "识别图", "识别一下", "识别这张",
    "图片里的字", "图里的字", "图上的字", "图里写了", "图上写了",
    "提取文字", "转文字", "识字", "读图",
    "读一下这张", "读一下图", "读一下这", "看一下这张", "看下这张", "这张纸", "这纸上", "这张图写了",
)
# 朗读触发词（可出现在句首或句尾）
_SPEAK_PHRASES = (
    "念给我听", "念一遍", "念一下", "念给我", "读给我听", "读出来", "朗读一下", "朗读",
    "说给我听", "用语音", "语音播报", "语音读", "播报", "说说看", "tts",
)
SPEAK_KEYWORDS = _SPEAK_PHRASES
SPEAK_TRIGGER_RE = re.compile(
    r"(?:" + "|".join(re.escape(p) for p in _SPEAK_PHRASES) + r")"
    r"\s*[:,，：]?\s*",
    re.IGNORECASE,
)
# 句首的 "说说……" 也当作朗读（handlers._handle_tts 对含 "说说" 的消息先问答再朗读）；
# 句中的 "说说" 只影响 speak 标志，不改变意图，避免普通聊天被劫持成朗读
_SAY_START_RE = re.compile(r"^\s*说说")


def _has_any(lower_text: str, keywords: Tuple[str, ...]) -> bool:
    return any(k and k in lower_text for k in keywords)


def parse_when(text: str) -> str:
    """日程时间范围：后天 > 下周 > 本周 > 明天 > 今天。"""
    t = (text or "").lower()
    if "后天" in t:
        return "day_after_tomorrow"
    if "下周" in t or "下星期" in t or "下礼拜" in t or "next week" in t:
        return "next_week"
    if any(k in t for k in ("本周", "这周", "这星期", "这礼拜", "一周", "7天", "七天", "近几天", "这几天", "this week")):
        return "week"
    if any(k in t for k in ("明天", "明日", "明儿", "tomorrow")):
        return "tomorrow"
    return "today"


# ------------------------------------------------------------------ 主人指令
@dataclass
class Command:
    """主人指令：name 是 handlers 里判断的英文内部名，args 是去掉指令名后的参数。"""

    name: str
    args: str = ""
    raw: str = ""


# 中文指令 → 内部名；英文别名是重建时加的假设（见 ROUTER_NOTES.md）
COMMAND_ALIASES: Dict[str, str] = {
    "我来说": "say",
    "去": "go",
    "群": "chats",
    "接管": "takeover",
    "交还": "release",
    "穿马甲": "mask",
    "自动": "mask",       # README："/穿马甲（或 /自动）"
    "脱马甲": "unmask",
    # 英文别名
    "say": "say",
    "go": "go",
    "chats": "chats",
    "takeover": "takeover",
    "release": "release",
    "mask": "mask",
    "auto": "mask",
    "unmask": "unmask",
}

_CMD_RE = re.compile(r"^\s*[／/]\s*([^\s]+)(?:\s+([\s\S]*))?$")


def parse_command(text: str) -> Optional[Command]:
    """识别主人指令。不是指令 / 不认识的指令返回 None（交给后面的 AI 助理流程）。

    /我来说 内容 → Command("say", "内容")
    /去 oc_xxx   → Command("go", "oc_xxx")
    /群          → Command("chats", "")
    /接管 [分钟] → Command("takeover", "15" | "")
    /交还        → Command("release", "")
    /穿马甲 | /自动 → Command("mask", "")
    /脱马甲      → Command("unmask", "")
    """
    if not text:
        return None
    match = _CMD_RE.match(str(text))
    if not match:
        return None
    name = match.group(1).strip().lstrip("/／")
    args = (match.group(2) or "").strip()
    # 指令名后面紧跟标点的情况："/我来说，你好" → name "我来说"，args "你好"
    parts = re.split(r"[,，。.!！?？:：；;、]", name, maxsplit=1)
    name = parts[0].strip()
    if len(parts) > 1 and parts[1].strip():
        args = (parts[1].strip() + " " + args).strip()
    canonical = COMMAND_ALIASES.get(name) or COMMAND_ALIASES.get(name.lower())
    if not canonical:
        return None
    return Command(name=canonical, args=args, raw=str(text).strip())


# ------------------------------------------------------------------ 路由
def _is_help(cleaned: str, lower: str) -> bool:
    if lower in HELP_EXACT:
        return True
    return _has_any(lower, HELP_KEYWORDS)


def _strip_speak_trigger(text: str) -> str:
    """去掉朗读触发词，剩下要念的内容；可能为空（handlers 会提示"想让我念什么"）。"""
    out = SPEAK_TRIGGER_RE.sub(" ", text)
    out = _SAY_START_RE.sub(" ", out)
    out = re.sub(r"[ \t\u3000]+", " ", out).strip(" ，,。.!！?？:：;；、")
    return out


def route_message(
    msg: IncomingMessage,
    text: Optional[str] = None,
    has_image: Optional[bool] = None,
) -> Route:
    """给一条消息选意图。handlers 只调用 route_message(msg)。

    优先级：文档链接 > 帮助 > 板子状态 > 日程 > 自拍 >
           带图（OCR / 看图）> 朗读 > 识字（无图时提示先发图）> 普通聊天
    群聊 / 私聊的分类规则相同（群聊里的 @占位 已由 clean_text 去掉）。
    """
    raw = (msg.text if text is None else text) or ""
    cleaned = clean_text(raw, [])
    has_image = bool(msg.image_keys) if has_image is None else bool(has_image)
    lower = cleaned.lower()
    trigger_hit = bool(SPEAK_TRIGGER_RE.search(cleaned))
    say_hit = bool(_SAY_START_RE.match(cleaned))
    speak = trigger_hit or say_hit or ("说说" in cleaned)
    urls = tuple(m.group(0) for m in URL_RE.finditer(cleaned))
    common = dict(speak=speak, urls=urls, raw=cleaned)

    doc = find_doc(cleaned)
    if doc is not None:
        return Route(Intent.DOC, text=cleaned, doc=doc, **common)

    if _is_help(cleaned, lower):
        return Route(Intent.HELP, text=cleaned, **common)

    if _has_any(lower, STATUS_KEYWORDS):
        return Route(Intent.STATUS, text=cleaned, **common)

    if _has_any(lower, MEETING_KEYWORDS):
        return Route(Intent.MEETINGS, text=cleaned, when=parse_when(cleaned), **common)

    if _has_any(lower, SELFIE_KEYWORDS):
        return Route(Intent.SELFIE, text=cleaned, **common)

    if has_image:
        if _has_any(lower, OCR_KEYWORDS):
            return Route(Intent.OCR, text=cleaned, **common)
        return Route(Intent.IMAGE, text=cleaned, **common)

    if _has_any(lower, OCR_KEYWORDS):
        return Route(Intent.OCR, text=cleaned, **common)

    if trigger_hit or say_hit:
        return Route(Intent.TTS, text=_strip_speak_trigger(cleaned), **common)

    return Route(Intent.CHAT, text=cleaned, **common)
