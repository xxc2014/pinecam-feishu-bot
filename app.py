from __future__ import annotations

import argparse
import logging
import logging.handlers
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from camera import Camera  # noqa: E402
from config import ConfigError, load_config  # noqa: E402
from db import Database  # noqa: E402
from feishu_api import FeishuAPI  # noqa: E402
from feishu_longconn import start_long_connection  # noqa: E402
from handlers import BotService  # noqa: E402
from model_client import ModelClient  # noqa: E402
from speaker import Speaker  # noqa: E402
from system_status import collect_status  # noqa: E402


def setup_logging(log_file: Path, level: str) -> None:
    log_file.parent.mkdir(parents=True, exist_ok=True)
    root = logging.getLogger()
    if getattr(root, "_helpdesk_configured", False):
        return
    root.setLevel(getattr(logging, level, logging.INFO))
    fmt = logging.Formatter("%(asctime)s %(levelname)s [%(name)s] %(message)s")
    stream = logging.StreamHandler(sys.stdout)
    stream.setFormatter(fmt)
    file_handler = logging.handlers.RotatingFileHandler(
        log_file, maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8"
    )
    file_handler.setFormatter(fmt)
    root.addHandler(stream)
    root.addHandler(file_handler)
    root._helpdesk_configured = True  # type: ignore[attr-defined]


def build_components(cfg):
    """按配置创建 Bot 各组件，供 app.py 与 main.py（带 GUI）共用。"""
    db = Database(str(cfg.data_dir / "bot.db"))
    feishu = FeishuAPI(cfg.app_id, cfg.app_secret, logger=logging.getLogger("feishu"))
    model = ModelClient(
        base_url=cfg.model_api_base,
        api_key=cfg.model_api_key,
        text_model=cfg.text_model,
        vlm_model=cfg.vlm_model,
        ocr_model=cfg.ocr_model,
        tts_model=cfg.tts_model,
        tts_path=cfg.tts_path,
        tts_voice=cfg.tts_voice,
        tts_format=cfg.tts_format,
        timeout=cfg.model_timeout,
        tts_timeout=cfg.tts_timeout,
        logger=logging.getLogger("model"),
    )
    camera = Camera(index=cfg.camera_index, logger=logging.getLogger("camera"))
    speaker = Speaker(preferred=cfg.speaker_cmd, logger=logging.getLogger("speaker"))
    service = BotService(
        cfg, db, model, feishu, camera, speaker, logger=logging.getLogger("bot")
    )
    return {
        "db": db,
        "feishu": feishu,
        "model": model,
        "camera": camera,
        "speaker": speaker,
        "service": service,
    }


def refresh_after_provision(cfg, service, base_dir):
    """扫码写入密钥后热替换：重读 .env，换掉 service 里的飞书/模型客户端，不用重启。"""
    cfg2 = load_config(base_dir)
    for key, value in vars(cfg2).items():
        setattr(cfg, key, value)
    service.feishu = FeishuAPI(cfg.app_id, cfg.app_secret,
                               logger=logging.getLogger("feishu"))
    service.model = ModelClient(
        base_url=cfg.model_api_base,
        api_key=cfg.model_api_key,
        text_model=cfg.text_model,
        vlm_model=cfg.vlm_model,
        ocr_model=cfg.ocr_model,
        tts_model=cfg.tts_model,
        tts_path=cfg.tts_path,
        tts_voice=cfg.tts_voice,
        tts_format=cfg.tts_format,
        timeout=cfg.model_timeout,
        tts_timeout=cfg.tts_timeout,
        logger=logging.getLogger("model"),
    )
    return cfg


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="飞书服务台 Bot（松果 CAM）")
    parser.add_argument("--check", action="store_true", help="检查配置、飞书凭证并打印状态后退出")
    parser.add_argument("--status", action="store_true", help="只打印板子状态后退出")
    args = parser.parse_args(argv)

    base_dir = Path(os.environ.get("BOT_BASE_DIR") or BASE_DIR).expanduser().resolve()
    cfg = load_config(base_dir)

    if args.status:
        print(collect_status())
        return 0

    setup_logging(cfg.log_file, cfg.log_level)
    log = logging.getLogger("app")
    log.info("helpdesk-bot 启动，目录=%s", BASE_DIR)

    try:
        cfg.validate_feishu()
    except ConfigError as exc:
        log.error("%s", exc)
        return 2

    parts = build_components(cfg)
    db = parts["db"]
    feishu = parts["feishu"]
    service = parts["service"]

    if args.check:
        ok = True
        try:
            feishu.get_tenant_token(force=True)
            print("飞书凭证：OK（tenant_access_token 获取成功）")
        except Exception as exc:  # noqa: BLE001
            ok = False
            print(f"飞书凭证：失败 - {exc}")
        print(
            "模型配置："
            f"base={cfg.model_api_base or '(未配置)'} "
            f"text={cfg.text_model or '(未配置)'} "
            f"vlm={cfg.vlm_model or '(未配置)'} "
            f"ocr={cfg.ocr_model or '(未配置)'} "
            f"tts={cfg.tts_model or '(未配置)'} path={cfg.tts_path}"
        )
        print(
            f"时区：{cfg.timezone}；默认模式：{cfg.default_mode}；"
            f"主人 open_id：{cfg.owner_open_id or '(未配置，真人接管无法转发)'}；"
            f"限流：{cfg.rate_limit_per_minute}/分钟；"
            f"群白名单：{cfg.group_whitelist or '不限'}"
        )
        print("板子状态：\n" + collect_status())
        db.close()
        return 0 if ok else 1

    log.info(
        "模型 base=%s text=%s vlm=%s ocr=%s tts=%s",
        cfg.model_api_base,
        cfg.text_model,
        cfg.vlm_model,
        cfg.ocr_model,
        cfg.tts_model,
    )

    executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="msg")

    def on_message(msg):
        executor.submit(service.handle_safe, msg)

    try:
        start_long_connection(cfg.app_id, cfg.app_secret, on_message)
    except KeyboardInterrupt:
        log.info("收到中断，退出")
    except Exception:  # noqa: BLE001
        log.exception("长连接异常退出")
        return 1
    finally:
        executor.shutdown(wait=False, cancel_futures=True)
        db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
