#!/usr/bin/env python3
"""MaixHub 应用入口：松果CAM 伪装机器人（飞书服务台 · 带板载图形界面）。

首次运行会准备运行目录（默认 ~/.pinecam_feishu_bot），缺少依赖时用 pip 安装到
运行目录的 .deps 下。之后：
  - 后台线程跑飞书长连接（收消息 / AI 代回）
  - 主线程跑 640×480 触摸屏界面：会话列表 + 聊天 + 软键盘，真人直接回复
默认「真人回复」：界面里点发送，内容原样以机器人身份发到飞书；
只有你在某个会话里打开「AI 代回」开关，AI 才会替你自动回复。
"""
from __future__ import annotations

import faulthandler
import importlib.util
import os
import shutil
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

BOOT_LOG = "/tmp/pinecam_boot.log"


def _boot_log(msg: str) -> None:
    """最早期启动日志。桌面启动器不给我们 stdout/stderr，出问题时全靠这个文件排查。"""
    try:
        with open(BOOT_LOG, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%F %T')} [{os.getpid()}] {msg}\n")
    except Exception:  # noqa: BLE001
        pass


def _install_excepthook() -> None:
    def _hook(exc_type, exc, tb):
        _boot_log("未捕获异常：\n" + "".join(traceback.format_exception(exc_type, exc, tb)))
        sys.__excepthook__(exc_type, exc, tb)

    sys.excepthook = _hook
    try:
        faulthandler.enable(all_threads=True)
    except Exception:  # noqa: BLE001
        pass


APP_DIR = Path(__file__).resolve().parent
RUNTIME_DIR = Path(
    os.environ.get("BOT_BASE_DIR") or (Path.home() / ".pinecam_feishu_bot")
).expanduser()
DEPS_DIR = RUNTIME_DIR / ".deps"

REQUIRED_MODULES = ("lark_oapi", "requests", "yaml", "dotenv", "PIL")


def _log(msg: str) -> None:
    print(f"[pinecam-bot] {msg}", flush=True)


def _has_deps() -> bool:
    """只检查依赖是否已安装（find_spec 不执行模块）。

    不能在这里直接 import lark_oapi：在 MaixCAM2 上它要 30 多秒，
    会让界面迟迟出不来（从桌面看就像"打不开"）。
    """
    for name in REQUIRED_MODULES:
        try:
            if importlib.util.find_spec(name) is None:
                return False
        except (ImportError, ValueError):
            return False
    return True


def ensure_deps() -> bool:
    if DEPS_DIR.is_dir() and str(DEPS_DIR) not in sys.path:
        sys.path.insert(0, str(DEPS_DIR))
    if _has_deps():
        return True
    req = APP_DIR / "requirements.txt"
    _log(f"首次运行：缺少 Python 依赖，安装到 {DEPS_DIR}（需要联网，可能需要几分钟）…")
    DEPS_DIR.mkdir(parents=True, exist_ok=True)
    cmds = [
        [sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "--target", str(DEPS_DIR), "-r", str(req)],
        [sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "--target", str(DEPS_DIR), "-r", str(req), "-i", "https://mirrors.aliyun.com/pypi/simple/"],
    ]
    for cmd in cmds:
        try:
            rc = subprocess.call(cmd)
        except Exception as exc:  # noqa: BLE001
            _log(f"pip 调用失败：{exc}")
            rc = 1
        if rc == 0 and _has_deps():
            _log("依赖安装完成")
            return True
    _log("依赖安装失败。请先手动执行：")
    _log(f"  {sys.executable} -m pip install -r {req}")
    return False


def prepare_runtime() -> None:
    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    for name in ("config.yaml", ".env.example"):
        src = APP_DIR / name
        dst = RUNTIME_DIR / name
        if src.exists() and not dst.exists():
            shutil.copy2(src, dst)


def _ui_preview(out_dir: str) -> int:
    """不连飞书，直接用假数据渲染界面截图（桌面验证用）。"""
    from ui_preview import render_demo

    files = render_demo(out_dir)
    for name, path in files.items():
        print(name, "->", path)
    return 0


def main() -> int:
    _install_excepthook()
    _boot_log(
        f"启动：uid={os.getuid()} home={os.environ.get('HOME')!r} cwd={os.getcwd()} argv={sys.argv}"
    )
    if len(sys.argv) >= 3 and sys.argv[1] == "--preview":
        return _ui_preview(sys.argv[2])

    prepare_runtime()
    _boot_log(f"运行目录就绪：{RUNTIME_DIR}")
    if not ensure_deps():
        _boot_log("依赖安装失败，退出 2")
        return 2
    os.environ["BOT_BASE_DIR"] = str(RUNTIME_DIR)
    if str(APP_DIR) not in sys.path:
        sys.path.insert(0, str(APP_DIR))

    env_file = RUNTIME_DIR / ".env"
    if not env_file.exists():
        template = APP_DIR / ".env.example"
        if template.exists():
            shutil.copy2(template, env_file)
            env_file.chmod(0o600)
        _boot_log(".env 不存在，已从模板生成")
        _log("还没配置 .env，已从模板生成。按下面三步配置：")
        _log("  1) 浏览器打开应用包里的 qr.html，填 App ID + App Secret，自动生成二维码")
        _log(f"  2) 在应用目录运行：python3 {APP_DIR / 'provision.py'}  （对准摄像头扫码；或 --image qr.png）")
        _log(f"  3) 编辑 {env_file}：填 OWNER_OPEN_ID、MODEL_API_BASE、MODEL_API_KEY、MODEL_TEXT 等")
        _log("  配置完成前界面照常打开，但显示「未连接」。")

    import logging

    _boot_log("开始导入 app / feishu_longconn / ui_core / ui_data")
    try:
        import app as bot_app  # noqa: PLC0415
        from config import ConfigError, load_config  # noqa: PLC0415
        from feishu_longconn import start_long_connection  # noqa: PLC0415
        from ui_core import UIController  # noqa: PLC0415
        from ui_data import UIData  # noqa: PLC0415
    except Exception:  # noqa: BLE001
        # 导入期出错时 bot.log 还没建立：先把 traceback 落到启动日志和 stderr，别静默退出
        _boot_log("导入应用模块失败：\n" + traceback.format_exc())
        traceback.print_exc()
        return 1

    cfg = load_config(RUNTIME_DIR)
    bot_app.setup_logging(cfg.log_file, cfg.log_level)
    log = logging.getLogger("main")
    _boot_log(f"日志已建立：{cfg.log_file}")
    creds_ok = True
    try:
        cfg.validate_feishu()
    except ConfigError as exc:
        # 不退出：让界面照常打开（状态显示「未连接」），否则用户从桌面点开只会看到闪退
        creds_ok = False
        log.error("%s", exc)
        _log("飞书密钥还没配置：打开扫码页，扫 qr.html 的二维码即可连接。")

    parts = bot_app.build_components(cfg)
    db = parts["db"]
    feishu = parts["feishu"]
    service = parts["service"]

    ui_data = UIData(db, service, feishu, logger=logging.getLogger("ui"))
    ctrl = UIController(ui_data, log=logging.getLogger("ui"))
    service.set_ui_hook(ctrl)
    ctrl.refresh()

    stop_event = threading.Event()

    def on_scan_success(app_id: str) -> None:
        """扫码把密钥写进 .env：热替换飞书/模型客户端并重连，不用重启。"""
        try:
            bot_app.refresh_after_provision(cfg, service, RUNTIME_DIR)
            log.info("扫码成功：FEISHU_APP_ID=%s***，已热替换客户端并重连", app_id[:8])
        except Exception:  # noqa: BLE001
            log.exception("扫码后热替换配置失败")
        try:
            ctrl.scan_done()
        except Exception:  # noqa: BLE001
            pass

    scan_service = None
    if not creds_ok:
        # 没配密钥：直接进扫码页。摄像头由 UI 主线程按需打开（maix 原生层跨线程不安全）
        ctrl.page = "scan"
        ctrl.scan_status = "未开始"
        try:
            import qrscan

            scan_service = qrscan.ScanController(RUNTIME_DIR, log=logging.getLogger("scan"))
            ctrl.on_leave_scan = scan_service.close
            ctrl.on_scan_success = on_scan_success
            _boot_log("扫码配置服务已启动")
        except Exception as exc:  # noqa: BLE001
            log.warning("扫码服务不可用：%s", exc)
            ctrl.page = "list"

    BOT_PID_FILE = "/tmp/pinecam_feishu_bot.pid"

    def _pid_alive(pid: int) -> bool:
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False

    # 单实例：持有飞书长连接的进程写 pid 文件；别的实例只当界面，避免重复连接
    bot_owner = True
    try:
        old_pid = int(Path(BOT_PID_FILE).read_text(encoding="utf-8").strip() or 0)
    except Exception:  # noqa: BLE001
        old_pid = 0
    if old_pid and old_pid != os.getpid() and _pid_alive(old_pid):
        bot_owner = False
    if bot_owner:
        try:
            Path(BOT_PID_FILE).write_text(str(os.getpid()), encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
    else:
        _boot_log(f"飞书长连接由进程 {old_pid} 持有，本实例只当界面")

    def bot_thread():
        try:
            # 没配密钥时在这儿等扫码写入，配好立刻连，不用重启应用
            while not stop_event.is_set():
                try:
                    cfg.validate_feishu()
                    break
                except ConfigError:
                    time.sleep(2)
            if stop_event.is_set():
                return
            try:
                service.feishu.get_tenant_token(force=True)
            except Exception as exc:  # noqa: BLE001
                log.warning("飞书凭证检查失败：%s", exc)
            log.info("飞书长连接启动中…")
            service.connected = True
            start_long_connection(cfg.app_id, cfg.app_secret, lambda m: service.handle_safe(m))
        except Exception:  # noqa: BLE001
            log.exception("飞书长连接异常退出")
        finally:
            service.connected = False
            stop_event.set()
            if bot_owner:
                try:
                    if int(Path(BOT_PID_FILE).read_text(encoding="utf-8").strip() or 0) == os.getpid():
                        Path(BOT_PID_FILE).unlink()
                except Exception:  # noqa: BLE001
                    pass

    if bot_owner:
        threading.Thread(target=bot_thread, name="feishu-ws", daemon=True).start()

    # 主线程：板载图形界面（MaixPy）。没有屏幕/驱动时退化为无界面常驻。
    try:
        from ui_maix import MaixView

        _boot_log("开始初始化板载图形界面（MaixPy Display）")
        view = MaixView(ctrl, log=logging.getLogger("ui"), scan=scan_service)
        ctrl.view = view
        log.info("板载图形界面启动（640×480 触摸屏）")
        _boot_log("图形界面已启动，进入主循环")
        view.run()
        log.info("界面退出")
        _boot_log("界面主循环退出")
        # 释放屏幕，别占着 VO 挡住启动器桌面
        try:
            view.close()
        except Exception:  # noqa: BLE001
            pass
        if not bot_owner:
            return 0
        # 持有长连接的实例退出界面时不结束进程：后台继续收消息
        log.info("界面退出，转后台常驻继续收消息")
        _boot_log("界面退出，转后台常驻继续收消息")
    except Exception as exc:  # noqa: BLE001
        log.warning("板载图形界面不可用（%s），以无界面模式继续运行", exc)
        _boot_log(f"图形界面不可用：{exc!r}")

    try:
        while not stop_event.wait(1.0):
            pass
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
