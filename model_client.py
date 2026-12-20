from __future__ import annotations

import base64
import io
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests


class ModelError(Exception):
    pass


OCR_PROMPT = (
    "你是 OCR 助手。把图片里的所有文字准确转写成 Markdown，"
    "保留标题、列表、表格结构；不要添加图片里没有的内容，不要解释。"
)
DEFAULT_VLM_PROMPT = "用中文简洁描述这张图片里的内容，抓住重点。"


def _guess_mime(raw: bytes, path: str) -> str:
    if raw[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if raw[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if raw[:4] == b"GIF8":
        return "image/gif"
    if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "image/webp"
    ext = Path(path).suffix.lower()
    return {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
        ".gif": "image/gif",
        ".bmp": "image/bmp",
    }.get(ext, "image/jpeg")


def encode_image(path: str) -> Tuple[str, str]:
    """读图 → 必要时缩到 1600px 内转 JPEG → base64。没有 Pillow 时原样发送。"""
    raw = Path(path).read_bytes()
    mime = _guess_mime(raw, path)
    try:
        from PIL import Image

        img = Image.open(io.BytesIO(raw))
        img = img.convert("RGB")
        img.thumbnail((1600, 1600))
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=85)
        return base64.b64encode(buf.getvalue()).decode("ascii"), "image/jpeg"
    except Exception:
        return base64.b64encode(raw).decode("ascii"), mime


class ModelClient:
    """面壁 MAP API（OpenAI 兼容）客户端：文本 / VLM / OCR / TTS。"""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        text_model: str = "",
        vlm_model: str = "",
        ocr_model: str = "",
        tts_model: str = "",
        tts_path: str = "/audio/speech",
        tts_voice: str = "",
        tts_format: str = "wav",
        timeout: int = 30,
        tts_timeout: int = 60,
        post_fn=None,
        sleep_fn=time.sleep,
        logger=None,
    ):
        self.base_url = (base_url or "").rstrip("/")
        self.api_key = api_key or ""
        self.text_model = text_model or ""
        self.vlm_model = vlm_model or text_model or ""
        self.ocr_model = ocr_model or self.vlm_model
        self.tts_model = tts_model or ""
        self.tts_path = tts_path or "/audio/speech"
        self.tts_voice = tts_voice or ""
        self.tts_format = tts_format or "wav"
        self.timeout = timeout
        self.tts_timeout = tts_timeout
        self._post_fn = post_fn or requests.post
        self._sleep = sleep_fn
        self.log = logger

    # ---------------------------------------------------------------- core
    def _url(self, path: str) -> str:
        if path.startswith("http://") or path.startswith("https://"):
            return path
        if not self.base_url:
            raise ModelError("未配置 MODEL_API_BASE")
        return self.base_url + "/" + path.lstrip("/")

    def _post(self, path: str, payload: Dict[str, Any], timeout: Optional[int] = None, expect_json: bool = True):
        if not self.api_key:
            raise ModelError("未配置 MODEL_API_KEY")
        url = self._url(path)
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        last_err: Optional[ModelError] = None
        for attempt in range(2):
            try:
                resp = self._post_fn(
                    url, headers=headers, json=payload, timeout=timeout or self.timeout
                )
                status = getattr(resp, "status_code", 200)
                if status >= 400:
                    body = str(getattr(resp, "text", ""))[:300]
                    raise ModelError(f"模型接口 HTTP {status}: {body}")
                if expect_json:
                    try:
                        return resp.json()
                    except ValueError as exc:
                        raise ModelError(f"模型返回不是合法 JSON: {exc}")
                return resp
            except ModelError as exc:
                last_err = exc
                if attempt == 0:
                    if self.log:
                        self.log.warning("模型调用失败，1 秒后重试：%s", exc)
                    self._sleep(0.8)
            except requests.RequestException as exc:
                last_err = ModelError(f"模型接口网络错误: {exc}")
                if attempt == 0:
                    if self.log:
                        self.log.warning("模型网络错误，1 秒后重试：%s", exc)
                    self._sleep(0.8)
        raise last_err or ModelError("模型调用失败")

    # ---------------------------------------------------------------- chat
    def chat(
        self,
        messages: List[Dict[str, Any]],
        model: Optional[str] = None,
        temperature: float = 0.3,
        max_tokens: int = 1024,
    ) -> str:
        model = model or self.text_model
        if not model:
            raise ModelError("未配置文本模型名（MODEL_TEXT）")
        payload = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        data = self._post("/chat/completions", payload)
        if self.log:
            usage = data.get("usage") or {}
            self.log.info(
                "模型调用 model=%s prompt_tokens=%s completion_tokens=%s total_tokens=%s",
                model,
                usage.get("prompt_tokens"),
                usage.get("completion_tokens"),
                usage.get("total_tokens"),
            )
        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise ModelError(f"模型返回格式异常: {str(data)[:200]}")
        if isinstance(content, list):
            content = "".join(
                str(part.get("text", "")) for part in content if isinstance(part, dict)
            )
        return str(content or "").strip()

    def answer(self, system: str, user: str, **kwargs) -> str:
        return self.chat(
            [{"role": "system", "content": system}, {"role": "user", "content": user}],
            **kwargs,
        )

    # ---------------------------------------------------------------- vision
    def describe_image(self, path: str, prompt: str = DEFAULT_VLM_PROMPT) -> str:
        if not self.vlm_model:
            raise ModelError("未配置视觉模型名（MODEL_VLM）")
        b64, mime = encode_image(path)
        messages = [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
                ],
            }
        ]
        return self.chat(messages, model=self.vlm_model, temperature=0.2, max_tokens=1024)

    def ocr_image(self, path: str) -> str:
        if not self.ocr_model:
            raise ModelError("未配置 OCR 模型名（MODEL_OCR）")
        b64, mime = encode_image(path)
        messages = [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": OCR_PROMPT},
                    {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
                ],
            }
        ]
        return self.chat(messages, model=self.ocr_model, temperature=0.0, max_tokens=2048)

    # ---------------------------------------------------------------- tts
    def tts(self, text: str) -> Tuple[bytes, str]:
        if not self.tts_model:
            raise ModelError("未配置 TTS 模型名（MODEL_TTS）")
        payload: Dict[str, Any] = {
            "model": self.tts_model,
            "input": text,
            "response_format": self.tts_format,
        }
        if self.tts_voice:
            payload["voice"] = self.tts_voice
        resp = self._post(
            self.tts_path, payload, timeout=self.tts_timeout, expect_json=False
        )
        ctype = ""
        headers = getattr(resp, "headers", None) or {}
        try:
            ctype = str(headers.get("content-type", "") or "")
        except Exception:
            ctype = ""
        if "json" in ctype.lower() or "text/" in ctype.lower():
            body = str(getattr(resp, "text", ""))[:300]
            raise ModelError(f"TTS 返回异常（期望音频）: {body}")
        audio = getattr(resp, "content", b"") or b""
        if not audio:
            raise ModelError("TTS 返回空音频")
        return audio, ctype
