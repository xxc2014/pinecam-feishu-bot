"""MaixPy 真机渲染与触摸循环：把 ui_scene 的绘制指令画到屏幕上。

这块板子（AX630C / MaixPy 4.x）的坑，都已按板上可用应用（cam2_app、
benchmark_display）和 maix/_maix/image.pyi 的实际签名对齐：
  - draw_rect / draw_string 的 color 只收 image.Color 对象，收元组会 TypeError；
  - 没有 image.Font，draw_string 的 font 参数是字体文件路径字符串，字号靠 scale；
  - 建图用默认格式（显式 FMT_RGB888 与默认格式在此板上行为一致，但默认最稳）。
之前所有绘制调用都被 except-pass 吞掉，导致送显的是未初始化缓冲区（黑屏+噪点）。
"""
from __future__ import annotations

import os
import time

import ui_scene as S

FONT_CANDIDATES = [
    "/maixapp/share/font/SourceHanSansCN-Regular.otf",
    "/maixapp/share/font/sans.ttf",
    "/maixapp/share/font/ppocr_keys_v1.ttf",
    "/maixapp/share/font/NotoSansCJK-Regular.ttc",
    "/maixapp/share/font/NotoSansSC-Regular.otf",
    "/maixapp/share/font/PingFang.ttc",
]

BOOT_LOG = "/tmp/pinecam_boot.log"


def _boot_log(msg: str) -> None:
    """和 main.py 的启动日志同一个文件：桌面启动时看不到 stdout，排障靠它。"""
    try:
        with open(BOOT_LOG, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%F %T')} [{os.getpid()}] {msg}\n")
    except Exception:  # noqa: BLE001
        pass


def find_fonts() -> list:
    """按优先级返回板子上存在的字体文件路径。"""
    out = [p for p in FONT_CANDIDATES if os.path.exists(p)]
    for base in ("/maixapp/share/font", "/usr/share/fonts", "/root/fonts"):
        if not os.path.isdir(base):
            continue
        for root, _dirs, files in os.walk(base):
            for name in files:
                if name.lower().endswith((".ttf", ".otf", ".ttc")):
                    p = os.path.join(root, name)
                    if p not in out:
                        out.append(p)
    return out


def find_font() -> str:
    fonts = find_fonts()
    return fonts[0] if fonts else ""


_COLOR_CACHE = {}
_SIZE_FONT = {}  # 字号 -> 已注册的字体名（"" 表示注册失败、用内置字体）


def _font_name_for_size(size):
    """这块 MaixPy 的 draw_string 只认 load_font 注册过的字体名，不认路径。"""
    if size in _SIZE_FONT:
        return _SIZE_FONT[size]
    name = ""
    try:
        from maix import image as _image

        for path in find_fonts():
            try:
                _image.load_font("pf%d" % size, path, size)
                name = "pf%d" % size
                break
            except Exception:  # noqa: BLE001
                continue
    except Exception:  # noqa: BLE001
        name = ""
    _SIZE_FONT[size] = name
    _boot_log(f"字号 {size} 字体：{name or '(注册失败，内置 ASCII)'}")
    return name


def make_color(rgb):
    """MaixPy 4.x 的 draw_* 只收 Color 对象；元组会 TypeError。
    注意：Color(r, g, b) 位置参数构造在这版 MaixPy 上是错的（读到垃圾值），
    必须用 Color.from_rgb。缓存避免重复构造。"""
    key = (int(rgb[0]), int(rgb[1]), int(rgb[2]))
    c = _COLOR_CACHE.get(key)
    if c is None:
        from maix import image as _image

        try:
            c = _image.Color.from_rgb(*key)
        except Exception:  # noqa: BLE001 老版本 MaixPy 收元组
            c = key
        _COLOR_CACHE[key] = c
    return c


def draw_rect(img, x, y, w, h, color, thickness=-1):
    img.draw_rect(int(x), int(y), max(1, int(w)), max(1, int(h)),
                  make_color(color), thickness=int(thickness))


def draw_text(img, x, y, text, size, color):
    # 字号靠 load_font 注册时的 size 精确控制，scale 保持 1.0
    img.draw_string(int(x), int(y), str(text), make_color(color),
                    scale=1.0, wrap=False, font=_font_name_for_size(int(size)))


def draw_ops(img, ops):
    for op in ops:
        if op["k"] == "r":
            draw_rect(img, op["x"], op["y"], op["w"], op["h"], op["c"], -1)
            if op.get("b"):
                draw_rect(img, op["x"], op["y"], op["w"], op["h"], op["b"], 1)
        elif op["k"] == "t":
            size = int(op["size"])
            text = str(op["s"])
            if op.get("maxw"):
                text = S.ellipsis(text, op["maxw"], size)
            w = S.text_w(text, size)
            x = op["x"]
            if op.get("align") == "c":
                x = int(x - w / 2)
            elif op.get("align") == "r":
                x = int(x - w)
            y = int(op["y"] - size * 0.62)
            draw_text(img, x, y, text, size, op["c"])


def draw_toast(img, text, keyboard):
    w = min(S.W - 40, int(S.text_w(text, 13) + 36))
    x = (S.W - w) // 2
    y = S.H - S.KB_H - 74 if keyboard else S.H - 122
    draw_rect(img, x, y, w, 32, (15, 23, 42), -1)
    draw_text(img, x + w // 2 - int(S.text_w(text, 13) / 2), y + 8, text, 13, S.WHITE)


class MaixView:
    def __init__(self, ctrl, log=None, scan=None):
        self.ctrl = ctrl
        self.log = log
        self.scan = scan  # qrscan.ScanService，扫码页画预览用
        self._disp = None
        self.dirty = True

    def request_refresh(self) -> None:
        self.dirty = True

    def run(self) -> None:
        from maix import app as mapp
        from maix import display, image, touchscreen

        disp = display.Display()
        self._disp = disp
        ts = touchscreen.TouchScreen()

        # 按屏幕的真实分辨率画图（不同批次屏可能不同）。
        try:
            dw = int(disp.width())
            dh = int(disp.height())
        except Exception:  # noqa: BLE001
            dw, dh = S.W, S.H
        try:
            mode = str(disp.mode())
        except Exception:  # noqa: BLE001
            mode = "?"
        _boot_log(f"屏幕实际尺寸 {dw}x{dh} mode={mode}（界面默认 {S.W}x{S.H}）")
        try:
            _boot_log(f"屏幕输出格式: {disp.format()!r}")
        except Exception:  # noqa: BLE001
            pass
        if dw > 0 and dh > 0 and (dw, dh) != (S.W, S.H):
            S.W, S.H = dw, dh
            _boot_log(f"已改为按屏幕实际尺寸 {S.W}x{S.H} 绘制")
            try:
                self.ctrl.refresh()  # 用新尺寸重建一遍命中区域，避免前 0.4 秒点到旧布局
            except Exception:  # noqa: BLE001
                pass

        def new_img():
            try:
                return image.Image(S.W, S.H)
            except Exception:  # noqa: BLE001
                return image.Image(S.W, S.H, image.Format.FMT_RGB888)

        def draw_preview(canvas, frame):
            """扫码页：把摄像头帧铺在叠加层下面。"""
            if frame is None:
                return
            try:
                pw, ph = S.W - 16, S.H - 128
                if (frame.width(), frame.height()) != (pw, ph):
                    try:
                        frame = frame.resize(pw, ph, image.Fit.FIT_COVER)
                    except Exception:  # noqa: BLE001
                        frame = frame.resize(pw, ph)
                canvas.draw_image(8, 68, frame)
            except Exception:  # noqa: BLE001
                pass

        prev_pressed = False
        last_poll = 0.0
        last_blink = time.time()
        last_preview = 0.0
        last_qr = 0.0
        last_frame = None
        show_count = 0
        while not mapp.need_exit():
            now = time.time()
            try:
                tx, ty, pressed = ts.read()
            except Exception:  # noqa: BLE001
                tx, ty, pressed = 0, 0, False
            if pressed and not prev_pressed:
                try:
                    self.ctrl.tap(int(tx), int(ty))
                except Exception:  # noqa: BLE001
                    if self.log:
                        self.log.exception("UI 点击处理失败")
                self.dirty = True
            prev_pressed = bool(pressed)

            if now - last_poll > 0.4:
                last_poll = now
                try:
                    self.ctrl.refresh()
                except Exception:  # noqa: BLE001
                    if self.log:
                        self.log.exception("UI 刷新失败")
                self.dirty = True

            # 扫码页：摄像头在主线程里开、取帧、查码（MaixPy 原生层跨线程不安全，
            # 之前放子线程开摄像头会卡死在「打开摄像头」）
            if self.ctrl.page == "scan" and self.scan is not None:
                if now - last_preview > 0.1:
                    last_preview = now
                    last_frame = self.scan.grab()
                    self.ctrl.scan_status = self.scan.status
                    self.ctrl.cam_ok = self.scan.cam_ok
                    self.dirty = True  # 摄像头预览要连续刷新
                if now - last_qr > 0.5 and last_frame is not None:
                    last_qr = now
                    app_id = self.scan.check_qr(last_frame)
                    if app_id:
                        self.scan.close()
                        last_frame = None
                        if self.ctrl.on_scan_success is not None:
                            try:
                                self.ctrl.on_scan_success(app_id)
                            except Exception:  # noqa: BLE001
                                if self.log:
                                    self.log.exception("扫码回调失败")

            if now - last_blink > 0.5:
                last_blink = now
                self.ctrl.cursor_on = not self.ctrl.cursor_on
                if self.ctrl.page == "chat" and self.ctrl.input_text:
                    self.dirty = True

            if self.dirty:
                self.dirty = False
                try:
                    img = new_img()
                    if show_count == 0:
                        _boot_log(f"首帧：{img.width()}x{img.height()} fmt={img.format()}")
                    show_count += 1
                    # 先铺底色：场景只画组件，没覆盖到的区域不能露出未初始化缓冲
                    draw_rect(img, 0, 0, S.W, S.H, S.BG, -1)
                    if self.ctrl.page == "scan":
                        draw_preview(img, last_frame)
                    draw_ops(img, self.ctrl.scene())
                    if self.ctrl.toast:
                        draw_toast(img, self.ctrl.toast, self.ctrl.keyboard)
                    try:
                        err = disp.show(img, fit=image.Fit.FIT_CONTAIN)
                    except TypeError:
                        err = disp.show(img)
                    if show_count <= 3:
                        _boot_log(f"show() 返回 {err!r}")
                except Exception:  # noqa: BLE001
                    import traceback

                    _boot_log("UI 绘制失败：\n" + traceback.format_exc())
                    if self.log:
                        self.log.exception("UI 绘制失败")
            time.sleep(0.02)

    def close(self) -> None:
        """UI 退出时释放屏幕，别占着 VO 挡住启动器桌面（后台常驻时尤其重要）。"""
        try:
            if self._disp is not None:
                self._disp.close()
                self._disp = None
        except Exception:  # noqa: BLE001
            pass
