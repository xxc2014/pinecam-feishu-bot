from __future__ import annotations

import os
import shutil
import socket
import subprocess


def _read(path: str) -> str:
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as fh:
            return fh.read()
    except OSError:
        return ""


def _mem_line() -> str:
    info = {}
    for line in _read("/proc/meminfo").splitlines():
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        parts = value.strip().split()
        if parts and parts[0].isdigit():
            info[key] = int(parts[0])
    total = info.get("MemTotal", 0)
    avail = info.get("MemAvailable", info.get("MemFree", 0))
    if not total:
        return "内存：未知"
    used = total - avail
    pct = used / total * 100
    return f"内存：{used / 1024:.0f} / {total / 1024:.0f} MB（{pct:.0f}%）"


def _disk_line() -> str:
    try:
        usage = shutil.disk_usage("/")
    except OSError:
        return "磁盘：未知"
    total = usage.total / (1024 ** 3)
    used = usage.used / (1024 ** 3)
    pct = usage.used / usage.total * 100 if usage.total else 0
    return f"磁盘：已用 {used:.1f} / {total:.1f} GB（{pct:.0f}%）"


def _uptime_line() -> str:
    raw = _read("/proc/uptime").split()
    if not raw:
        return "运行时长：未知"
    try:
        seconds = int(float(raw[0]))
    except ValueError:
        return "运行时长：未知"
    days, rem = divmod(seconds, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, _ = divmod(rem, 60)
    if days:
        return f"运行时长：{days} 天 {hours} 小时 {minutes} 分"
    if hours:
        return f"运行时长：{hours} 小时 {minutes} 分"
    return f"运行时长：{minutes} 分钟"


def _load_line() -> str:
    try:
        load = os.getloadavg()
        return f"负载：{load[0]:.2f} {load[1]:.2f} {load[2]:.2f}"
    except (OSError, AttributeError):
        return "负载：未知"


def _temp_line() -> str:
    for path in (
        "/sys/class/thermal/thermal_zone0/temp",
        "/sys/class/thermal/thermal_zone1/temp",
    ):
        raw = _read(path).strip()
        if raw.isdigit():
            try:
                return f"温度：{int(raw) / 1000:.0f}°C"
            except ValueError:
                pass
    return "温度：未知"


def _wifi_line() -> str:
    ssid = ""
    if shutil.which("iwgetid"):
        try:
            out = subprocess.run(
                ["iwgetid", "-r"], capture_output=True, text=True, timeout=3
            ).stdout.strip()
            if out:
                ssid = out.splitlines()[0]
        except Exception:  # noqa: BLE001
            pass
    if not ssid and shutil.which("nmcli"):
        try:
            out = subprocess.run(
                ["nmcli", "-t", "-f", "active,ssid", "dev", "wifi"],
                capture_output=True,
                text=True,
                timeout=3,
            ).stdout
            for line in out.splitlines():
                if line.startswith("yes:"):
                    ssid = line.split(":", 1)[1]
                    break
        except Exception:  # noqa: BLE001
            pass

    ip = ""
    sock = None
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.connect(("223.5.5.5", 80))
        ip = sock.getsockname()[0]
    except OSError:
        pass
    finally:
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass

    parts = []
    if ssid:
        parts.append(f"Wi-Fi：{ssid}")
    if ip:
        parts.append(f"IP：{ip}")
    if parts:
        return "，".join(parts)
    return "Wi-Fi：未获取到（可能没连 Wi-Fi 或用的是有线）"


def _model_line() -> str:
    raw = _read("/proc/device-tree/model").replace("\x00", "").strip()
    if raw:
        return f"设备：{raw}"
    cpu = ""
    for line in _read("/proc/cpuinfo").splitlines():
        if line.lower().startswith(("model name", "hardware", "model\t")):
            cpu = line.split(":", 1)[-1].strip()
            break
    return f"CPU：{cpu or '未知'}"


def collect_status() -> str:
    lines = ["🖥️ 板子状态"]
    for fn in (_model_line, _uptime_line, _mem_line, _disk_line, _load_line, _temp_line, _wifi_line):
        try:
            lines.append("• " + fn())
        except Exception as exc:  # noqa: BLE001
            lines.append(f"• 获取失败：{exc}")
    return "\n".join(lines)
