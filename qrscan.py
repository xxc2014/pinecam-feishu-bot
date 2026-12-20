"""扫码配置：识别飞书二维码，解析后写入 .env。

注意：MaixPy 原生层跨线程不安全（主线程拿着 Display 时，子线程开摄像头会卡死），
所以本模块不提供线程，摄像头由 UI 主线程按需打开、取帧、查码（见 ui_maix.py）。
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

import provision


class ScanController:
    def __init__(self, base_dir, log=None, cam_w=640, cam_h=480):
        self.base_dir = Path(base_dir)
        self.log = log
        self.cam_w = cam_w
        self.cam_h = cam_h
        self.status = "未开始"
        self.cam_ok = False
        self._cam = None
        self._fails = 0

    # ------------------------------------------------------------ 摄像头
    def open(self) -> bool:
        """主线程调用：打开摄像头。失败时把原因写进 status 给界面显示。"""
        if self._cam is not None:
            return True
        try:
            from maix import camera

            t0 = __import__("time").time()
            self._cam = camera.Camera(self.cam_w, self.cam_h)
            self.cam_ok = True
            self.status = "扫描中…把二维码对准镜头"
            if self.log:
                self.log.info("摄像头已打开（%dx%d，%.1fs）", self.cam_w, self.cam_h,
                              __import__("time").time() - t0)
            return True
        except Exception as exc:  # noqa: BLE001
            self.cam_ok = False
            self.status = f"摄像头打开失败：{exc}"
            if self.log:
                self.log.error("摄像头打开失败：%s", exc)
            return False

    def grab(self):
        """主线程调用：取一帧（没开摄像头会先开）。"""
        if self._cam is None and not self.open():
            return None
        try:
            return self._cam.read(block_ms=30)
        except Exception as exc:  # noqa: BLE001
            self._fails += 1
            self.status = f"摄像头读取失败：{exc}"
            if self.log:
                self.log.warning("摄像头读取失败：%s", exc)
            if self._fails > 20:
                self.close()
            return None

    def close(self) -> None:
        if self._cam is not None:
            try:
                self._cam.close()
            except Exception:  # noqa: BLE001
                pass
            self._cam = None
            self.status = "扫码已停止"

    # ------------------------------------------------------------ 识别
    def check_qr(self, frame) -> Optional[str]:
        """主线程调用：在一帧里找二维码；找到且内容有效就写 .env，返回 app_id。"""
        if frame is None:
            return None
        try:
            codes = frame.find_qrcodes()
        except Exception:  # noqa: BLE001
            return None
        if not codes:
            return None
        payload = getattr(codes[0], "payload", "")
        payload = payload() if callable(payload) else payload
        try:
            app_id, app_secret = provision.parse_credentials(str(payload))
            provision.write_env(self.base_dir, app_id, app_secret)
        except Exception as exc:  # noqa: BLE001
            self.status = f"二维码内容无效：{exc}"
            if self.log:
                self.log.warning("二维码内容无效：%s", exc)
            return None
        self.status = "已识别，正在写入配置…"
        if self.log:
            self.log.info("扫码成功：FEISHU_APP_ID=%s***", app_id[:8])
        return app_id
