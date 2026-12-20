from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import List

import yaml

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover - dotenv 在 requirements 里
    def load_dotenv(*args, **kwargs):
        return False


class ConfigError(Exception):
    pass


# 分身口吻（auto 模式）：像真人同事一样说话
DEFAULT_PERSONA = (
    "你在飞书群里以“崔浩宇”的口吻回消息。\n"
    "规则：第一人称“我”；口语；短句，一般 1-3 句、不超过 40 字；不用敬语、不用列表、不用 Markdown。\n"
    "不知道就直说“这个我不确定，晚点回你”，不要编。\n"
    "被问是不是机器人，回“我值班的，有事说事”。"
)
# 官方口吻（unmasked 模式 / 主人私聊助理）
OFFICIAL_PERSONA = (
    "你是团队服务台助手，说话简短、直接、口语化，不知道就说不知道，不编。\n"
    "回答尽量控制在三句话以内，除非用户要求详细。"
)
VALID_MODES = ("human", "auto", "unmasked")


@dataclass
class Config:
    base_dir: Path = Path(".")
    app_id: str = ""
    app_secret: str = ""
    owner_open_id: str = ""
    default_mode: str = "human"
    forward_to_owner: bool = False
    model_api_base: str = ""
    model_api_key: str = ""
    text_model: str = ""
    vlm_model: str = ""
    ocr_model: str = ""
    tts_model: str = ""
    tts_path: str = "/audio/speech"
    tts_voice: str = ""
    tts_format: str = "wav"
    tts_timeout: int = 60
    model_timeout: int = 30
    timezone: str = "Asia/Shanghai"
    persona: str = DEFAULT_PERSONA
    official_persona: str = OFFICIAL_PERSONA
    persona_max_chars: int = 0
    persona_banned: List[str] = field(default_factory=list)
    rate_limit_per_minute: int = 5
    cooldown_message: str = "慢点，歇会儿，一分钟最多 5 条。"
    group_whitelist: List[str] = field(default_factory=list)
    max_doc_chars: int = 12000
    max_reply_chars: int = 4000
    context_turns: int = 6
    camera_index: int = 0
    speaker_cmd: str = ""
    log_level: str = "INFO"
    data_dir: Path = Path("data")
    log_file: Path = Path("logs/bot.log")

    def validate_feishu(self) -> None:
        missing = []
        if not self.app_id or self.app_id.startswith("cli_xxx"):
            missing.append("FEISHU_APP_ID")
        if not self.app_secret or self.app_secret.startswith("xxx"):
            missing.append("FEISHU_APP_SECRET")
        if missing:
            raise ConfigError(
                "缺少环境变量：" + "、".join(missing)
                + "（复制 .env.example 为 .env 并填写，或运行 python provision.py 扫二维码写入）"
            )

    def validate_model(self) -> None:
        missing = []
        if not self.model_api_base:
            missing.append("MODEL_API_BASE")
        if not self.model_api_key:
            missing.append("MODEL_API_KEY")
        if missing:
            raise ConfigError(
                "缺少环境变量：" + "、".join(missing) + "（复制 .env.example 为 .env 并填写）"
            )


def load_config(base_dir: Path | str) -> Config:
    base_dir = Path(base_dir).resolve()
    load_dotenv(base_dir / ".env")

    raw = {}
    cfg_path = base_dir / "config.yaml"
    if cfg_path.exists():
        raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}

    rate = raw.get("rate_limit") or {}

    # persona 既支持字符串，也支持 {name, system, max_chars, banned} 结构
    raw_persona = raw.get("persona")
    persona = DEFAULT_PERSONA
    persona_max_chars = 0
    persona_banned: List[str] = []
    if isinstance(raw_persona, dict):
        persona = str(raw_persona.get("system") or DEFAULT_PERSONA).strip()
        persona_max_chars = int(raw_persona.get("max_chars") or 0)
        persona_banned = [str(x) for x in (raw_persona.get("banned") or [])]
    elif isinstance(raw_persona, str) and raw_persona.strip():
        persona = raw_persona.strip()

    mode = (os.getenv("DEFAULT_MODE", "").strip() or str(raw.get("mode") or "human")).lower()
    if mode not in VALID_MODES:
        mode = "human"

    cfg = Config(
        base_dir=base_dir,
        app_id=os.getenv("FEISHU_APP_ID", "").strip(),
        app_secret=os.getenv("FEISHU_APP_SECRET", "").strip(),
        owner_open_id=os.getenv("OWNER_OPEN_ID", "").strip(),
        default_mode=mode,
        forward_to_owner=bool(raw.get("forward_to_owner", False)),
        model_api_base=os.getenv("MODEL_API_BASE", "").strip(),
        model_api_key=os.getenv("MODEL_API_KEY", "").strip(),
        text_model=os.getenv("MODEL_TEXT", "").strip(),
        vlm_model=os.getenv("MODEL_VLM", "").strip(),
        ocr_model=os.getenv("MODEL_OCR", "").strip(),
        tts_model=os.getenv("MODEL_TTS", "").strip(),
        tts_path=os.getenv("TTS_PATH", "/audio/speech").strip() or "/audio/speech",
        tts_voice=os.getenv("TTS_VOICE", "").strip(),
        tts_format=os.getenv("TTS_FORMAT", "wav").strip() or "wav",
        tts_timeout=int(os.getenv("TTS_TIMEOUT", "60") or 60),
        model_timeout=int(os.getenv("MODEL_TIMEOUT", "30") or 30),
        timezone=os.getenv("TIMEZONE", "").strip() or raw.get("timezone") or "Asia/Shanghai",
        persona=persona,
        official_persona=str(raw.get("official_persona") or OFFICIAL_PERSONA).strip(),
        persona_max_chars=persona_max_chars,
        persona_banned=persona_banned,
        rate_limit_per_minute=int(rate.get("per_minute", 5)),
        cooldown_message=rate.get("cooldown_message")
        or "慢点，歇会儿，一分钟最多 5 条。",
        group_whitelist=list(raw.get("group_whitelist") or []),
        max_doc_chars=int(raw.get("max_doc_chars", 12000)),
        max_reply_chars=int(raw.get("max_reply_chars", 4000)),
        context_turns=int(raw.get("context_turns", 6)),
        camera_index=int(os.getenv("CAMERA_INDEX", "0") or 0),
        speaker_cmd=os.getenv("SPEAKER_CMD", "").strip(),
        log_level=os.getenv("LOG_LEVEL", "INFO").upper() or "INFO",
        data_dir=base_dir / "data",
        log_file=base_dir / "logs" / "bot.log",
    )
    return cfg
