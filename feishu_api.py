from __future__ import annotations

import mimetypes
import os
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

import requests


class FeishuError(Exception):
    def __init__(self, message: str, code: Optional[int] = None):
        super().__init__(message)
        self.code = code


class FeishuAPI:
    """飞书开放平台 REST 封装（tenant_access_token）。"""

    BASE = "https://open.feishu.cn/open-apis"

    def __init__(
        self,
        app_id: str,
        app_secret: str,
        timeout: int = 20,
        logger=None,
        session: Optional[requests.Session] = None,
    ):
        self.app_id = app_id
        self.app_secret = app_secret
        self.timeout = timeout
        self.log = logger
        self._session = session or requests.Session()
        self._token = ""
        self._token_expire_at = 0.0
        self._token_lock = threading.Lock()

    # ------------------------------------------------------------------ auth
    @staticmethod
    def _safe_json(resp) -> Dict[str, Any]:
        try:
            data = resp.json()
            return data if isinstance(data, dict) else {"code": -1, "msg": str(data)[:200]}
        except Exception:
            return {"code": -1, "msg": str(getattr(resp, "text", ""))[:300]}

    def get_tenant_token(self, force: bool = False) -> str:
        with self._token_lock:
            now = time.time()
            if not force and self._token and now < self._token_expire_at - 60:
                return self._token
            try:
                resp = self._session.post(
                    f"{self.BASE}/auth/v3/tenant_access_token/internal",
                    json={"app_id": self.app_id, "app_secret": self.app_secret},
                    timeout=self.timeout,
                )
            except requests.RequestException as exc:
                raise FeishuError(f"请求飞书鉴权接口失败：{exc}")
            data = self._safe_json(resp)
            if data.get("code") != 0 or not data.get("tenant_access_token"):
                raise FeishuError(
                    f"获取 tenant_access_token 失败：code={data.get('code')} msg={data.get('msg')}",
                    data.get("code"),
                )
            self._token = data["tenant_access_token"]
            self._token_expire_at = now + int(data.get("expire", 7200))
            return self._token

    # --------------------------------------------------------------- request
    def _request(
        self,
        method: str,
        path: str,
        *,
        params: Optional[Dict[str, Any]] = None,
        json_body: Optional[Dict[str, Any]] = None,
        data: Optional[Dict[str, Any]] = None,
        files: Optional[Dict[str, Any]] = None,
        raw: bool = False,
        timeout: Optional[int] = None,
    ):
        url = path if path.startswith("http") else self.BASE + path
        for attempt in range(2):
            headers = {"Authorization": "Bearer " + self.get_tenant_token()}
            try:
                resp = self._session.request(
                    method,
                    url,
                    params=params,
                    json=json_body,
                    data=data,
                    files=files,
                    headers=headers,
                    timeout=timeout or self.timeout,
                )
            except requests.RequestException as exc:
                raise FeishuError(f"请求飞书接口失败：{exc}")

            ctype = (resp.headers.get("content-type") or "").lower()

            if raw:
                if resp.status_code >= 400:
                    raise FeishuError(f"飞书接口 HTTP {resp.status_code}：{resp.text[:200]}")
                if "application/json" in ctype:
                    err = self._safe_json(resp)
                    raise FeishuError(
                        f"飞书接口错误 {path}：code={err.get('code')} msg={err.get('msg')}",
                        err.get("code"),
                    )
                return resp.content

            data_json = self._safe_json(resp)
            code = data_json.get("code")
            if code in (99991661, 99991663) and attempt == 0:
                self.get_tenant_token(force=True)
                continue
            if resp.status_code >= 400 or code not in (0, None):
                raise FeishuError(
                    f"飞书接口错误 {path}：code={code} msg={data_json.get('msg')}",
                    code,
                )
            return data_json
        raise FeishuError(f"飞书接口错误 {path}：鉴权重试后仍失败")

    # --------------------------------------------------------------- messages
    def reply_message(self, message_id: str, msg_type: str, content_obj: Dict[str, Any]):
        return self._request(
            "POST",
            f"/im/v1/messages/{message_id}/reply",
            json_body={
                "msg_type": msg_type,
                "content": json_dumps(content_obj),
            },
        )

    def reply_text(self, message_id: str, text: str):
        return self.reply_message(message_id, "text", {"text": text})

    def reply_card(self, message_id: str, markdown: str):
        card = {
            "config": {"wide_screen_mode": True},
            "elements": [{"tag": "markdown", "content": markdown}],
        }
        return self.reply_message(message_id, "interactive", card)

    def reply_image(self, message_id: str, image_key: str):
        return self.reply_message(message_id, "image", {"image_key": image_key})

    def reply_file(self, message_id: str, file_key: str):
        return self.reply_message(message_id, "file", {"file_key": file_key})

    def send_message(self, receive_id: str, receive_id_type: str, msg_type: str, content_obj: Dict[str, Any]):
        return self._request(
            "POST",
            "/im/v1/messages",
            params={"receive_id_type": receive_id_type},
            json_body={
                "receive_id": receive_id,
                "msg_type": msg_type,
                "content": json_dumps(content_obj),
            },
        )

    def send_text(self, chat_id: str, text: str):
        return self.send_message(chat_id, "chat_id", "text", {"text": text})

    def send_image(self, chat_id: str, image_key: str):
        return self.send_message(chat_id, "chat_id", "image", {"image_key": image_key})

    def send_text_to_open_id(self, open_id: str, text: str):
        return self.send_message(open_id, "open_id", "text", {"text": text})

    def send_image_to_open_id(self, open_id: str, image_key: str):
        return self.send_message(open_id, "open_id", "image", {"image_key": image_key})

    # --------------------------------------------------------------- resources
    def download_resource(self, message_id: str, file_key: str, res_type: str = "image") -> bytes:
        return self._request(
            "GET",
            f"/im/v1/messages/{message_id}/resources/{file_key}",
            params={"type": res_type},
            raw=True,
        )

    def upload_image(self, path: str) -> str:
        name = os.path.basename(path)
        mime = mimetypes.guess_type(name)[0] or "image/jpeg"
        with open(path, "rb") as fh:
            data = self._request(
                "POST",
                "/im/v1/images",
                data={"image_type": "message"},
                files={"image": (name, fh, mime)},
            )
        image_key = (data.get("data") or {}).get("image_key")
        if not image_key:
            raise FeishuError(f"上传图片没有返回 image_key：{data}")
        return image_key

    def upload_file(self, path: str, file_name: Optional[str] = None, file_type: str = "stream") -> str:
        name = file_name or os.path.basename(path)
        mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
        with open(path, "rb") as fh:
            data = self._request(
                "POST",
                "/im/v1/files",
                data={"file_type": file_type, "file_name": name},
                files={"file": (name, fh, mime)},
            )
        file_key = (data.get("data") or {}).get("file_key")
        if not file_key:
            raise FeishuError(f"上传文件没有返回 file_key：{data}")
        return file_key

    # ---------------------------------------------------------------- calendar
    def get_primary_calendar(self) -> Dict[str, Any]:
        # 注意：飞书这个接口是 POST，返回 data.calendars[].calendar
        data = self._request("POST", "/calendar/v4/calendars/primary")
        payload = data.get("data") or {}
        if isinstance(payload.get("calendar"), dict):
            return payload["calendar"]
        first = None
        for item in payload.get("calendars") or []:
            if not isinstance(item, dict):
                continue
            calendar = item.get("calendar") if isinstance(item.get("calendar"), dict) else item
            if calendar.get("type") == "primary":
                return calendar
            if first is None:
                first = calendar
        if first is not None:
            return first
        raise FeishuError("没有拿到主日历，检查 calendar:calendar:readonly 权限")

    def list_calendar_events(
        self, calendar_id: str, start_ts: int, end_ts: int, page_size: int = 50
    ) -> List[Dict[str, Any]]:
        items: List[Dict[str, Any]] = []
        page_token: Optional[str] = None
        for _ in range(10):
            params: Dict[str, Any] = {
                "start_time": str(int(start_ts)),
                "end_time": str(int(end_ts)),
                "page_size": page_size,
            }
            if page_token:
                params["page_token"] = page_token
            data = self._request(
                "GET", f"/calendar/v4/calendars/{calendar_id}/events", params=params
            )
            payload = data.get("data") or {}
            items.extend(payload.get("items") or [])
            if not payload.get("has_more"):
                break
            page_token = payload.get("page_token")
            if not page_token:
                break
        return items

    # --------------------------------------------------------------- documents
    def get_wiki_node(self, token: str) -> Dict[str, Any]:
        data = self._request("GET", "/wiki/v2/spaces/get_node", params={"token": token})
        node = (data.get("data") or {}).get("node")
        if not node:
            raise FeishuError(
                "没有找到这个知识库节点（检查 wiki:wiki:readonly 权限和机器人访问权限）"
            )
        return node

    def get_docx_raw(self, document_id: str) -> str:
        data = self._request(
            "GET", f"/docx/v1/documents/{document_id}/raw_content", params={"lang": 0}
        )
        return str((data.get("data") or {}).get("content") or "")

    def get_docx_info(self, document_id: str) -> Dict[str, Any]:
        data = self._request("GET", f"/docx/v1/documents/{document_id}")
        return (data.get("data") or {}).get("document") or {}

    def get_sheet_values(
        self, spreadsheet_token: str, max_rows: int = 100
    ) -> Tuple[str, List[List[Any]]]:
        data = self._request("GET", f"/sheets/v3/spreadsheets/{spreadsheet_token}/sheets/query")
        sheets = (data.get("data") or {}).get("sheets") or []
        if not sheets:
            raise FeishuError("表格里没有工作表")
        sheet = sheets[0]
        title = sheet.get("title") or "Sheet1"
        sheet_id = sheet.get("sheet_id") or ""
        rng = f"{sheet_id}!A1:Z{max_rows}"
        data2 = self._request(
            "GET", f"/sheets/v2/spreadsheets/{spreadsheet_token}/values/{rng}"
        )
        values = (
            ((data2.get("data") or {}).get("valueRange") or {}).get("values") or []
        )
        return title, values


def json_dumps(obj: Any) -> str:
    import json

    return json.dumps(obj, ensure_ascii=False)
