from __future__ import annotations

import os
import shutil
import subprocess
import time


class CameraError(Exception):
    pass


class Camera:
    """板载摄像头抓帧：优先 MaixPy，其次 OpenCV，最后 ffmpeg(v4l2)。"""

    def __init__(self, index: int = 0, logger=None):
        self.index = index
        self.log = logger

    def capture(self, out_path: str | None = None) -> str:
        out = out_path or f"/tmp/helpdesk_cam_{int(time.time())}.jpg"
        errors = []

        # 1) MaixPy（松果 CAM 预装）
        try:
            from maix import camera as maix_camera  # type: ignore

            cam = maix_camera.Camera(1280, 720)
            img = cam.read()
            img.save(out)
            del cam
            if os.path.exists(out) and os.path.getsize(out) > 0:
                return out
            errors.append("maix: 保存的文件为空")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"maix: {exc}")

        # 2) OpenCV
        try:
            import cv2  # type: ignore

            cap = cv2.VideoCapture(self.index)
            if cap.isOpened():
                for _ in range(5):  # 丢掉前几帧，等自动曝光稳定
                    cap.read()
                ok, frame = cap.read()
                cap.release()
                if ok and frame is not None:
                    cv2.imwrite(out, frame)
                    if os.path.exists(out) and os.path.getsize(out) > 0:
                        return out
                errors.append("opencv: 读取帧失败")
            else:
                errors.append("opencv: 打不开摄像头")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"opencv: {exc}")

        # 3) ffmpeg v4l2
        ffmpeg = shutil.which("ffmpeg")
        if ffmpeg:
            try:
                proc = subprocess.run(
                    [
                        ffmpeg, "-y", "-loglevel", "error",
                        "-f", "v4l2", "-i", f"/dev/video{self.index}",
                        "-frames:v", "1", out,
                    ],
                    capture_output=True,
                    timeout=15,
                )
                if proc.returncode == 0 and os.path.exists(out) and os.path.getsize(out) > 0:
                    return out
                errors.append(
                    "ffmpeg: " + (proc.stderr.decode("utf-8", "ignore").strip()[:120] or "抓帧失败")
                )
            except Exception as exc:  # noqa: BLE001
                errors.append(f"ffmpeg: {exc}")
        else:
            errors.append("ffmpeg: 未安装")

        msg = "；".join(errors) or "没有可用的摄像头方式"
        if self.log:
            self.log.error("摄像头抓帧失败：%s", msg)
        raise CameraError(msg)
