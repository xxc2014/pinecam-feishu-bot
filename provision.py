"""扫二维码把飞书 App ID / App Secret 写入 .env。

用法（在板子上）：
    python provision.py                # 打开摄像头，对着二维码扫（默认 40 秒超时）
    python provision.py --timeout 60
    python provision.py --image qr.png # 直接解码图片（电脑上测试用）
"""
from __future__ import annotations

import argparse
import json
import os
import re
import time
from pathlib import Path
from typing import Tuple

BASE_DIR = Path(__file__).resolve().parent


def runtime_base_dir() -> Path:
    """运行目录：普通部署是代码目录；MaixHub 应用包是 ~/.pinecam_feishu_bot。"""
    override = os.environ.get("BOT_BASE_DIR", "").strip()
    if override:
        return Path(override).expanduser()
    here = Path(__file__).resolve().parent
    if (here / "main.py").exists():
        return Path.home() / ".pinecam_feishu_bot"
    return here


# ---------------------------------------------------------------- decode
def _decode_cv2(path: str) -> str:
    import cv2  # type: ignore
    import numpy as np  # type: ignore

    raw = np.fromfile(path, dtype=np.uint8)
    img = cv2.imdecode(raw, cv2.IMREAD_COLOR)
    if img is None:
        raise RuntimeError("无法读取图片")
    text, _points, _ = cv2.QRCodeDetector().detectAndDecode(img)
    if not text:
        raise RuntimeError("未识别到二维码")
    return text


def _decode_pyzbar(path: str) -> str:
    from PIL import Image  # type: ignore
    from pyzbar.pyzbar import decode  # type: ignore

    results = decode(Image.open(path))
    if not results:
        raise RuntimeError("未识别到二维码")
    return results[0].data.decode("utf-8", "ignore")


def _decode_maix(path: str) -> str:
    from maix import image as maix_image  # type: ignore

    img = None
    for loader in ("load", "load_image"):
        fn = getattr(maix_image, loader, None)
        if callable(fn):
            try:
                img = fn(path)
                break
            except Exception:  # noqa: BLE001
                pass
    if img is None and hasattr(maix_image, "Image"):
        try:
            img = maix_image.Image(path)
        except Exception:  # noqa: BLE001
            pass
    if img is None:
        raise RuntimeError("maix 无法读取图片")
    finder = getattr(img, "find_qrcodes", None)
    if not callable(finder):
        raise RuntimeError("maix 不支持 find_qrcodes")
    codes = finder()
    if not codes:
        raise RuntimeError("未识别到二维码")
    code = codes[0]
    payload = getattr(code, "payload", "")
    payload = payload() if callable(payload) else payload
    if not payload:
        raise RuntimeError("二维码内容为空")
    return str(payload)


def decode_image(path: str) -> str:
    """依次尝试 OpenCV / pyzbar / MaixPy 解码图片里的二维码。"""
    errors = []
    for name, fn in (("cv2", _decode_cv2), ("pyzbar", _decode_pyzbar), ("maix", _decode_maix)):
        try:
            return fn(path)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{name}: {exc}")
    raise RuntimeError("二维码识别失败（" + "；".join(errors) + "）")


# --------------------------------------------------------------- parse
def parse_credentials(payload: str) -> Tuple[str, str]:
    """解析二维码内容：支持 JSON、key=value、两行纯文本三种格式。"""
    text = (payload or "").strip()
    if not text:
        raise ValueError("二维码内容为空")

    try:
        data = json.loads(text)
        if isinstance(data, dict):
            app_id = str(
                data.get("app_id") or data.get("appId") or data.get("key1") or ""
            ).strip()
            app_secret = str(
                data.get("app_secret") or data.get("appSecret") or data.get("key2") or ""
            ).strip()
            if app_id and app_secret:
                return app_id, app_secret
    except (ValueError, TypeError):
        pass

    pairs = {}
    for key, value in re.findall(r"(app_id|app_secret|appId|appSecret)=([^&\s]+)", text):
        pairs[key] = value
    app_id = pairs.get("app_id") or pairs.get("appId") or ""
    app_secret = pairs.get("app_secret") or pairs.get("appSecret") or ""
    if app_id and app_secret:
        return app_id, app_secret

    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if len(lines) == 2:
        return lines[0], lines[1]

    raise ValueError("二维码内容不是有效的两项密钥（需要 app_id / app_secret）")


# ---------------------------------------------------------------- write
def write_env(base_dir: Path, app_id: str, app_secret: str) -> Path:
    """把两个密钥写进 .env；保留其它配置，没有 .env 时从 .env.example 复制。"""
    env_path = Path(base_dir) / ".env"
    example = Path(base_dir) / ".env.example"
    if not example.exists():
        example = Path(__file__).resolve().parent / ".env.example"
    if env_path.exists():
        lines = env_path.read_text(encoding="utf-8").splitlines()
    elif example.exists():
        lines = example.read_text(encoding="utf-8").splitlines()
    else:
        lines = []

    def upsert(key: str, value: str) -> None:
        for i, line in enumerate(lines):
            if re.match(rf"^\s*{key}\s*=", line):
                lines[i] = f"{key}={value}"
                return
        lines.append(f"{key}={value}")

    upsert("FEISHU_APP_ID", app_id)
    upsert("FEISHU_APP_SECRET", app_secret)
    env_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    try:
        os.chmod(env_path, 0o600)
    except OSError:
        pass
    return env_path


# ---------------------------------------------------------------- camera
def scan_with_camera(timeout: int = 40, camera=None) -> str:
    if camera is None:
        from camera import Camera

        camera = Camera()
    deadline = time.time() + max(1, timeout)
    last_err = ""
    while time.time() < deadline:
        path = None
        try:
            path = camera.capture()
            return decode_image(path)
        except Exception as exc:  # noqa: BLE001
            last_err = str(exc)
            time.sleep(0.4)
        finally:
            if path:
                try:
                    os.remove(path)
                except OSError:
                    pass
    raise RuntimeError(f"扫描超时（{timeout} 秒）：{last_err}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="扫二维码写入飞书 App ID / App Secret")
    parser.add_argument("--image", help="从二维码图片文件读取（不用摄像头）")
    parser.add_argument("--timeout", type=int, default=40, help="摄像头扫描超时秒数")
    args = parser.parse_args(argv)

    try:
        if args.image:
            payload = decode_image(args.image)
        else:
            print(f"请把二维码对准摄像头（{args.timeout} 秒内）…")
            payload = scan_with_camera(args.timeout)
        app_id, app_secret = parse_credentials(payload)
        base_dir = runtime_base_dir()
        base_dir.mkdir(parents=True, exist_ok=True)
        path = write_env(base_dir, app_id, app_secret)
        print(f"已写入 {path}")
        print(f"FEISHU_APP_ID={app_id}")
        print("FEISHU_APP_SECRET=***（已隐藏）")
        print("下一步：python app.py --check")
        return 0
    except Exception as exc:  # noqa: BLE001
        print(f"失败：{exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
