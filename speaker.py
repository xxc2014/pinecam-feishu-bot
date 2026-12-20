from __future__ import annotations

import os
import shutil
import subprocess
import tempfile


class SpeakerError(Exception):
    pass


class Speaker:
    """板载喇叭播放：探测系统可用的播放命令（aplay / paplay / ffplay / mpv / cvlc）。"""

    def __init__(self, preferred: str = "", logger=None):
        self.preferred = (preferred or "").strip()
        self.log = logger

    def _which(self, name: str) -> str:
        if self.preferred and os.path.basename(self.preferred) == name:
            return self.preferred
        return shutil.which(name) or ""

    def _run(self, argv, timeout: int = 90) -> None:
        proc = subprocess.run(argv, capture_output=True, timeout=timeout)
        if proc.returncode != 0:
            err = proc.stderr.decode("utf-8", "ignore").strip()[:200]
            raise SpeakerError(f"{os.path.basename(argv[0])} 返回 {proc.returncode}: {err}")

    def play(self, path: str) -> str:
        if not os.path.exists(path) or os.path.getsize(path) == 0:
            raise SpeakerError(f"音频文件不存在或为空：{path}")
        ext = os.path.splitext(path)[1].lower()
        is_wav = ext == ".wav"

        aplay = self._which("aplay")
        paplay = self._which("paplay")
        ffplay = self._which("ffplay")
        mpv = self._which("mpv")
        cvlc = self._which("cvlc")
        ffmpeg = shutil.which("ffmpeg")

        errors = []

        def try_cmd(name, argv):
            try:
                self._run(argv)
                return name
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{name}: {exc}")
                return ""

        if is_wav:
            if aplay:
                used = try_cmd("aplay", [aplay, "-q", path])
                if used:
                    return used
            if paplay:
                used = try_cmd("paplay", [paplay, path])
                if used:
                    return used
        if ffplay:
            used = try_cmd(
                "ffplay",
                [ffplay, "-nodisp", "-autoexit", "-loglevel", "quiet", path],
            )
            if used:
                return used
        if paplay and not is_wav:
            used = try_cmd("paplay", [paplay, path])
            if used:
                return used
        if mpv:
            used = try_cmd("mpv", [mpv, "--no-video", "--really-quiet", path])
            if used:
                return used
        if cvlc:
            used = try_cmd("cvlc", [cvlc, "--play-and-exit", "--quiet", path])
            if used:
                return used

        # 非 wav 且只有 aplay：先用 ffmpeg 转 wav 再播
        if not is_wav and aplay and ffmpeg:
            tmp = os.path.join(tempfile.gettempdir(), f"helpdesk_play_{os.getpid()}.wav")
            try:
                conv = subprocess.run(
                    [ffmpeg, "-y", "-loglevel", "error", "-i", path, tmp],
                    capture_output=True,
                    timeout=30,
                )
                if conv.returncode == 0 and os.path.exists(tmp):
                    used = try_cmd("aplay", [aplay, "-q", tmp])
                    if used:
                        return used
            except Exception as exc:  # noqa: BLE001
                errors.append(f"ffmpeg 转 wav: {exc}")
            finally:
                try:
                    os.remove(tmp)
                except OSError:
                    pass

        if not any([aplay, paplay, ffplay, mpv, cvlc]):
            raise SpeakerError("板子上没找到播放器（aplay/paplay/ffplay/mpv/cvlc），先装 alsa-utils")
        raise SpeakerError("；".join(errors) or "没有可用的播放方式")
