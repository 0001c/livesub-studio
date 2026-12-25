from __future__ import annotations

import ctypes
import os
import socket
import sys
from pathlib import Path

_WAKE_PORT = 18924
_MUTEX_HANDLE = None


def _ensure_single_instance_or_exit() -> None:
    """Prevent duplicate processes on Windows; wake existing overlay and exit in <50ms."""
    global _MUTEX_HANDLE
    if sys.platform != "win32":
        return
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    handle = kernel32.CreateMutexW(None, False, "Local\\LiveSubStudio_SingleInstance_v1")
    err = ctypes.get_last_error()
    ERROR_ALREADY_EXISTS = 183
    if err == ERROR_ALREADY_EXISTS:
        # Notify already-running instance to show & raise the overlay window
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.sendto(b"SHOW", ("127.0.0.1", _WAKE_PORT))
        except Exception:
            pass
        sys.exit(0)
    _MUTEX_HANDLE = handle


def _ensure_std_streams() -> None:
    """Under pythonw.exe or PyInstaller --windowed, sys.stdout/stderr are None, which crashes uvicorn logging."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    root = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[1]
    data_dir = Path(os.environ.get("LIVESUB_DATA_DIR", str(root / "data")))
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
        log_file = open(data_dir / "livesub.log", "a", encoding="utf-8", buffering=1)
    except Exception:
        log_file = open(os.devnull, "w", encoding="utf-8")
    if sys.stdout is None:
        sys.stdout = log_file  # type: ignore[assignment]
    if sys.stderr is None:
        sys.stderr = log_file  # type: ignore[assignment]


if __name__ == "__main__":
    _ensure_single_instance_or_exit()
    _ensure_std_streams()

import asyncio
import json
import logging
import re
import threading
import time
import webbrowser
from typing import Any, Optional

import httpx
from PySide6.QtCore import QPoint, QRect, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QCursor, QFont, QIcon, QPainter, QPen, QPixmap, QTextDocument
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QSizeGrip,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

# Ensure backend package is importable when run directly from source
_ROOT = Path(__file__).resolve().parents[1]
_BACKEND = _ROOT / "backend"
if _BACKEND.exists() and str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from livesub.audio.process_capture import get_window_info_at_point
from livesub.config import DEFAULT_SETTINGS, setup_cuda_dll_paths

logger = logging.getLogger("livesub.desktop")

SERVER_HOST = "127.0.0.1"
DEFAULT_PORT = 18923
SERVER_PORT = DEFAULT_PORT
API_BASE = f"http://{SERVER_HOST}:{SERVER_PORT}"
WS_URL = f"ws://{SERVER_HOST}:{SERVER_PORT}/api/realtime/ws"


def _is_port_open(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.2)
        return s.connect_ex((host, port)) == 0


def _is_livesub_backend(host: str, port: int) -> bool:
    """Verify the service listening on host:port is actually LiveSub Studio and not another app."""
    if not _is_port_open(host, port):
        return False
    try:
        with httpx.Client(timeout=0.6) as client:
            r = client.get(f"http://{host}:{port}/api/health")
            if r.status_code == 200:
                data = r.json()
                return isinstance(data, dict) and data.get("app") == "livesub-studio"
    except Exception:
        pass
    return False


def _find_free_port(host: str, preferred: int) -> int:
    for candidate in range(preferred, preferred + 40):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind((host, candidate))
                return candidate
            except OSError:
                continue
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((host, 0))
        return int(s.getsockname()[1])


def start_embedded_backend() -> Optional[threading.Thread]:
    """Start the FastAPI/Uvicorn backend asynchronously, automatically avoiding foreign port conflicts."""
    global SERVER_PORT, API_BASE, WS_URL

    if _is_livesub_backend(SERVER_HOST, DEFAULT_PORT):
        SERVER_PORT = DEFAULT_PORT
        API_BASE = f"http://{SERVER_HOST}:{SERVER_PORT}"
        WS_URL = f"ws://{SERVER_HOST}:{SERVER_PORT}/api/realtime/ws"
        logger.info("LiveSub backend already running on %s:%s", SERVER_HOST, SERVER_PORT)
        return None

    chosen_port = _find_free_port(SERVER_HOST, DEFAULT_PORT)
    SERVER_PORT = chosen_port
    API_BASE = f"http://{SERVER_HOST}:{SERVER_PORT}"
    WS_URL = f"ws://{SERVER_HOST}:{SERVER_PORT}/api/realtime/ws"

    def _run() -> None:
        try:
            _ensure_std_streams()
            setup_cuda_dll_paths()
            import uvicorn
            from livesub.main import app as fastapi_app

            config = uvicorn.Config(
                fastapi_app,
                host=SERVER_HOST,
                port=chosen_port,
                log_level="warning",
                access_log=False,
                log_config=None,
            )
            server = uvicorn.Server(config)
            server.run()
        except Exception:
            logger.exception("Embedded backend failed to start on port %s", chosen_port)

    t = threading.Thread(target=_run, name="livesub-uvicorn", daemon=True)
    t.start()
    return t


class WakeListener(QThread):
    """Listens on localhost UDP so duplicate launches immediately reveal the running overlay."""

    wake_requested = Signal()

    def __init__(self) -> None:
        super().__init__()
        self._running = True
        self._sock: Optional[socket.socket] = None

    def stop(self) -> None:
        self._running = False
        if self._sock:
            try:
                self._sock.close()
            except Exception:
                pass

    def run(self) -> None:
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("127.0.0.1", _WAKE_PORT))
            sock.settimeout(0.5)
            self._sock = sock
        except Exception:
            return

        while self._running:
            try:
                data, _ = sock.recvfrom(64)
                if data == b"SHOW":
                    self.wake_requested.emit()
            except socket.timeout:
                continue
            except OSError:
                break
        try:
            sock.close()
        except Exception:
            pass


def _create_tray_icon(active: bool = False) -> QIcon:
    pix = QPixmap(64, 64)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    bg = QColor("#10b981") if active else QColor("#3b82f6")
    p.setBrush(bg)
    p.setPen(Qt.PenStyle.NoPen)
    p.drawRoundedRect(4, 4, 56, 56, 16, 16)

    # Draw stylized subtitle bars
    p.setBrush(QColor("#ffffff"))
    p.drawRoundedRect(14, 24, 36, 7, 3, 3)
    p.setBrush(QColor("#dbeafe"))
    p.drawRoundedRect(20, 36, 24, 6, 3, 3)
    p.end()
    return QIcon(pix)


class WebSocketListener(QThread):
    message_received = Signal(dict)
    connection_changed = Signal(bool)

    def __init__(self, url: str) -> None:
        super().__init__()
        self.url = url
        self._running = True

    def stop(self) -> None:
        self._running = False

    def run(self) -> None:
        asyncio.run(self._loop())

    async def _loop(self) -> None:
        import websockets

        while self._running:
            try:
                async with websockets.connect(self.url, ping_interval=20, ping_timeout=10) as ws:
                    self.connection_changed.emit(True)
                    while self._running:
                        try:
                            raw = await asyncio.wait_for(ws.recv(), timeout=1.0)
                        except asyncio.TimeoutError:
                            continue
                        try:
                            data = json.loads(raw)
                            if isinstance(data, dict):
                                self.message_received.emit(data)
                        except Exception:
                            pass
            except Exception:
                self.connection_changed.emit(False)
                await asyncio.sleep(1.5)


class CrosshairPickerOverlay(QWidget):
    """Full-screen transparent crosshair selector to pick any target application window."""

    app_picked = Signal(dict)  # {"pid": int, "name": str, "title": str}
    cancelled = Signal()

    def __init__(self) -> None:
        super().__init__(None)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self._hover_info: Optional[dict[str, Any]] = None
        self._cursor_pos = QPoint(0, 0)

        # Span virtual desktop across all monitors
        desktop_rect = QRect()
        for screen in QApplication.screens():
            desktop_rect = desktop_rect.united(screen.geometry())
        self.setGeometry(desktop_rect)

        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(70)
        self._poll_timer.timeout.connect(self._poll_under_cursor)

    def begin(self) -> None:
        self._hover_info = None
        self.show()
        self.raise_()
        self.activateWindow()
        self._poll_timer.start()

    def _poll_under_cursor(self) -> None:
        global_pos = QCursor.pos()
        self._cursor_pos = self.mapFromGlobal(global_pos)
        # Temporarily hide self from WindowFromPoint hit-testing using Win32 WS_EX_TRANSPARENT?
        # Even simpler: hide briefly or make ourselves click-through during query? No, hide flickers!
        # Instead, set WS_EX_TRANSPARENT while polling? That would stop mouse clicks.
        # Clean Win32 approach: query using physical screen coordinates after skipping our own HWND via EnumWindows!
        info = _find_window_under_point_excluding(global_pos.x(), global_pos.y(), int(self.winId()))
        if info:
            self._hover_info = info
        self.update()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.RightButton:
            self._finish_cancel()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self._poll_timer.stop()
            global_pos = QCursor.pos()
            info = _find_window_under_point_excluding(global_pos.x(), global_pos.y(), int(self.winId()))
            self.hide()
            if info:
                self.app_picked.emit(info)
            else:
                self.cancelled.emit()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self._finish_cancel()

    def _finish_cancel(self) -> None:
        self._poll_timer.stop()
        self.hide()
        self.cancelled.emit()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        # Subtle veil so user knows crosshair picker is active
        painter.fillRect(self.rect(), QColor(10, 15, 28, 42))

        # Crosshair lines around cursor
        x, y = self._cursor_pos.x(), self._cursor_pos.y()
        pen = QPen(QColor("#38bdf8"), 2)
        painter.setPen(pen)
        painter.drawEllipse(QPoint(x, y), 18, 18)
        painter.drawLine(x - 28, y, x - 8, y)
        painter.drawLine(x + 8, y, x + 28, y)
        painter.drawLine(x, y - 28, x, y - 8)
        painter.drawLine(x, y + 8, x, y + 28)

        # Floating info badge next to cursor
        if self._hover_info:
            label = f"左键锁定: {self._hover_info['name']} (PID {self._hover_info['pid']})"
            sub = self._hover_info.get("title", "")[:46]
        else:
            label = "移动至目标软件窗口并点击左键锁定 (ESC / 右键取消)"
            sub = ""

        box_w = 390
        box_h = 62 if sub else 40
        bx = min(self.width() - box_w - 16, x + 26)
        by = min(self.height() - box_h - 16, y + 26)
        painter.setBrush(QColor(15, 23, 42, 235))
        painter.setPen(QPen(QColor("#38bdf8"), 1.5))
        painter.drawRoundedRect(bx, by, box_w, box_h, 10, 10)

        painter.setPen(QColor("#f8fafc"))
        painter.setFont(QFont("Microsoft YaHei UI", 10, QFont.Weight.DemiBold))
        painter.drawText(QRect(bx + 12, by + 6, box_w - 24, 24), Qt.AlignmentFlag.AlignVCenter, label)
        if sub:
            painter.setPen(QColor("#94a3b8"))
            painter.setFont(QFont("Microsoft YaHei UI", 9))
            painter.drawText(QRect(bx + 12, by + 30, box_w - 24, 24), Qt.AlignmentFlag.AlignVCenter, sub)


def _find_window_under_point_excluding(x: int, y: int, exclude_hwnd: int) -> Optional[dict[str, Any]]:
    """Find top-most visible window under physical screen point (x, y), skipping our own overlay."""
    if sys.platform != "win32":
        return None
    import ctypes.wintypes
    import psutil

    # Convert Qt logical coords to Win32 physical coords using GetCursorPos directly
    pt = ctypes.wintypes.POINT()
    user32 = ctypes.windll.user32
    user32.GetCursorPos(ctypes.byref(pt))

    WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.wintypes.BOOL, ctypes.wintypes.HWND, ctypes.wintypes.LPARAM)
    user32.EnumWindows.argtypes = [WNDENUMPROC, ctypes.wintypes.LPARAM]
    user32.EnumWindows.restype = ctypes.wintypes.BOOL
    user32.IsWindowVisible.argtypes = [ctypes.wintypes.HWND]
    user32.IsWindowVisible.restype = ctypes.wintypes.BOOL
    user32.GetWindowRect.argtypes = [ctypes.wintypes.HWND, ctypes.POINTER(ctypes.wintypes.RECT)]
    user32.GetWindowRect.restype = ctypes.wintypes.BOOL
    user32.GetWindowTextLengthW.argtypes = [ctypes.wintypes.HWND]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [ctypes.wintypes.HWND, ctypes.c_wchar_p, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.GetWindowThreadProcessId.argtypes = [ctypes.wintypes.HWND, ctypes.POINTER(ctypes.wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = ctypes.wintypes.DWORD

    my_pid = psutil.Process().pid
    found: list[dict[str, Any]] = []

    def cb(hwnd: int, _lp: int) -> int:
        if hwnd == exclude_hwnd or not user32.IsWindowVisible(hwnd):
            return 1
        rect = ctypes.wintypes.RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return 1
        if not (rect.left <= pt.x <= rect.right and rect.top <= pt.y <= rect.bottom):
            return 1
        pid = ctypes.wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        p = int(pid.value)
        if not p or p == my_pid:
            return 1
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return 1
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value.strip()
        if not title:
            return 1
        try:
            name = psutil.Process(p).name()
        except Exception:
            name = f"PID {p}"
        found.append({"pid": p, "name": name, "title": title})
        return 0  # Stop at first (top-most Z-order) match

    user32.EnumWindows(WNDENUMPROC(cb), 0)
    if found:
        return found[0]
    info = get_window_info_at_point(pt.x, pt.y)
    return info.model_dump() if info else None


_PREVIEW_SAMPLE_LINES: list[dict[str, str]] = [
    {
        "source": "Welcome to LiveSub Studio — real-time bilingual subtitles.",
        "translated": "欢迎使用 LiveSub Studio 实时双语悬浮字幕。",
    },
    {
        "source": "Move your cursor away to hide the background automatically.",
        "translated": "鼠标移开后背景与工具栏将自动隐藏，仅保留清晰文字。",
    },
    {
        "source": "Adjust font size, colors, and outline with instant preview.",
        "translated": "调节字号、配色与阴影描边，桌面悬浮条同步实时预览。",
    },
    {
        "source": "Click Save in Settings to persist your customized look.",
        "translated": "调试满意后，点击设置页「保存全部设置」即可永久生效。",
    },
]

_COLOR_RE = re.compile(r"color\s*:\s*[^;\"']+", re.IGNORECASE)


class OutlinedSubtitleLabel(QLabel):
    """Rich-text subtitle label with crisp multi-pass outline & shadow for legibility on transparent backgrounds."""

    def __init__(self, text: str = "", parent: Optional[QWidget] = None) -> None:
        super().__init__(text, parent)
        self._shadow_strength: str = "strong"
        self._shadow_effect = QGraphicsDropShadowEffect(self)
        self.setGraphicsEffect(self._shadow_effect)
        self.set_shadow_strength("strong")

    def set_shadow_strength(self, strength: str) -> None:
        val = strength if strength in ("soft", "medium", "strong", "outline") else "strong"
        self._shadow_strength = val
        if val == "soft":
            self._shadow_effect.setBlurRadius(6)
            self._shadow_effect.setOffset(0, 1)
            self._shadow_effect.setColor(QColor(0, 0, 0, 145))
        elif val == "medium":
            self._shadow_effect.setBlurRadius(10)
            self._shadow_effect.setOffset(0, 1.5)
            self._shadow_effect.setColor(QColor(0, 0, 0, 215))
        elif val == "strong":
            self._shadow_effect.setBlurRadius(14)
            self._shadow_effect.setOffset(0, 2)
            self._shadow_effect.setColor(QColor(0, 0, 0, 245))
        else:  # outline
            self._shadow_effect.setBlurRadius(12)
            self._shadow_effect.setOffset(0, 2)
            self._shadow_effect.setColor(QColor(0, 0, 0, 250))
        self.update()

    def _make_doc(self, html: str, width: int) -> QTextDocument:
        doc = QTextDocument()
        doc.setDocumentMargin(2)
        doc.setTextWidth(max(40, width - 4))
        opt = doc.defaultTextOption()
        opt.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        doc.setDefaultTextOption(opt)
        doc.setHtml(html)
        return doc

    def needed_height(self, width: Optional[int] = None) -> int:
        html = self.text()
        if not html:
            return 44
        w = max(40, int(width if width is not None else self.width()))
        doc = self._make_doc(html, w)
        return max(44, int(doc.size().height()) + 8)

    def paintEvent(self, event) -> None:  # type: ignore[override]
        html = self.text()
        if not html:
            return
        width = max(40, self.width())
        fg_doc = self._make_doc(html, width)
        y_off = max(0.0, (self.height() - fg_doc.size().height()) / 2.0)

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)

        if self._shadow_strength in ("strong", "outline"):
            if self._shadow_strength == "outline":
                outline_html = _COLOR_RE.sub("color:#020617", html)
                offsets = (
                    (-2.0, 0.0),
                    (2.0, 0.0),
                    (0.0, -2.0),
                    (0.0, 2.0),
                    (-1.5, -1.5),
                    (1.5, -1.5),
                    (-1.5, 1.5),
                    (1.5, 1.5),
                    (-1.0, 0.0),
                    (1.0, 0.0),
                    (0.0, -1.0),
                    (0.0, 1.0),
                )
            else:
                outline_html = _COLOR_RE.sub("color:rgba(2, 6, 23, 0.85)", html)
                offsets = (
                    (-1.0, 0.0),
                    (1.0, 0.0),
                    (0.0, -1.0),
                    (0.0, 1.0),
                    (0.0, 2.0),
                )
            bg_doc = self._make_doc(outline_html, width)
            for dx, dy in offsets:
                painter.save()
                painter.translate(2.0 + dx, y_off + dy)
                bg_doc.drawContents(painter)
                painter.restore()

        painter.save()
        painter.translate(2.0, y_off)
        fg_doc.drawContents(painter)
        painter.restore()
        painter.end()


class SubtitleOverlayWindow(QWidget):
    """Minimalist translucent always-on-top floating subtitle bar with auto-hide chrome, live preview & click-through lock."""

    def __init__(self, on_status_changed=None) -> None:
        super().__init__(None)
        self.on_status_changed = on_status_changed
        self.overlay_cfg: dict[str, Any] = dict(DEFAULT_SETTINGS["overlay"])
        self.is_running: bool = False
        self.click_through: bool = False
        self.current_target: dict[str, Any] = {"mode": "system", "pid": None, "name": "系统全局音频"}
        self.final_lines: list[dict[str, str]] = []
        self.partial_text: str = ""
        self._drag_offset: Optional[QPoint] = None
        self._apps_cache: list[dict[str, Any]] = []

        # Auto-hide & live preview state
        self._chrome_hidden: bool = False
        self._preview_active: bool = False
        self._preview_cfg: Optional[dict[str, Any]] = None
        self._preview_force_hidden_bg: bool = False

        self.setWindowTitle("LiveSub 悬浮字幕")
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setMinimumWidth(460)
        self.setMinimumHeight(104)

        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self._on_auto_hide_timeout)

        self._hover_poll_timer = QTimer(self)
        self._hover_poll_timer.setInterval(120)
        self._hover_poll_timer.timeout.connect(self._poll_hover_state)

        self._build_ui()
        self._crosshair = CrosshairPickerOverlay()
        self._crosshair.app_picked.connect(self._on_crosshair_picked)
        self._hover_poll_timer.start()

        self._init_done = False
        self._position_default()
        self._start_ws()
        self._boot_timer = QTimer(self)
        self._boot_timer.setInterval(200)
        self._boot_timer.timeout.connect(self._try_load_initial_state)
        self._boot_timer.start()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(8, 8, 8, 8)
        outer.setSpacing(0)

        self.card = QFrame(self)
        self.card.setObjectName("subtitleCard")
        card_layout = QVBoxLayout(self.card)
        card_layout.setContentsMargins(16, 10, 16, 12)
        card_layout.setSpacing(6)

        # Compact top control bar
        self.toolbar = QWidget(self.card)
        tb = QHBoxLayout(self.toolbar)
        tb.setContentsMargins(0, 0, 0, 2)
        tb.setSpacing(6)

        self.status_dot = QLabel("●")
        self.status_dot.setStyleSheet("color: #64748b; font-size: 11px;")
        tb.addWidget(self.status_dot)

        self.app_combo = QComboBox()
        self.app_combo.setMinimumWidth(210)
        self.app_combo.setMaximumWidth(320)
        self.app_combo.setStyleSheet(
            "QComboBox { background: rgba(30,41,59,210); color: #e2e8f0; border: 1px solid rgba(148,163,184,70);"
            " border-radius: 6px; padding: 3px 8px; font-size: 12px; }"
            "QComboBox::drop-down { border: none; }"
            "QComboBox QAbstractItemView { background: #0f172a; color: #f8fafc; selection-background-color: #2563eb; }"
        )
        self.app_combo.currentIndexChanged.connect(self._on_combo_changed)
        tb.addWidget(self.app_combo)

        btn_style = (
            "QPushButton { background: rgba(30,41,59,200); color: #e2e8f0; border: 1px solid rgba(148,163,184,65);"
            " border-radius: 6px; padding: 3px 8px; font-size: 12px; }"
            "QPushButton:hover { background: rgba(51,65,85,230); color: #ffffff; }"
        )

        self.btn_refresh = QPushButton("刷新")
        self.btn_refresh.setStyleSheet(btn_style)
        self.btn_refresh.clicked.connect(self.refresh_apps)
        tb.addWidget(self.btn_refresh)

        self.btn_pick = QPushButton("🎯 吸管")
        self.btn_pick.setToolTip("点击后在屏幕上左键点选任意应用窗口")
        self.btn_pick.setStyleSheet(btn_style)
        self.btn_pick.clicked.connect(self.start_crosshair_pick)
        tb.addWidget(self.btn_pick)

        self.btn_toggle = QPushButton("▶ 开始监听")
        self.btn_toggle.setStyleSheet(
            "QPushButton { background: #2563eb; color: #ffffff; border: none; border-radius: 6px;"
            " padding: 4px 12px; font-size: 12px; font-weight: 600; }"
            "QPushButton:hover { background: #1d4ed8; }"
        )
        self.btn_toggle.clicked.connect(self.toggle_listening)
        tb.addWidget(self.btn_toggle)

        tb.addStretch(1)

        self.btn_mode = QPushButton("双语")
        self.btn_mode.setToolTip("切换显示模式：双语 / 仅译文 / 仅原文")
        self.btn_mode.setStyleSheet(btn_style)
        self.btn_mode.clicked.connect(self._cycle_display_mode)
        tb.addWidget(self.btn_mode)

        self.btn_lock = QPushButton("🔓 穿透")
        self.btn_lock.setToolTip("开启鼠标穿透锁定（托盘菜单可解锁）")
        self.btn_lock.setStyleSheet(btn_style)
        self.btn_lock.clicked.connect(lambda: self.set_click_through(True))
        tb.addWidget(self.btn_lock)

        self.btn_console = QPushButton("控制台")
        self.btn_console.setStyleSheet(btn_style)
        self.btn_console.clicked.connect(lambda: webbrowser.open(API_BASE))
        tb.addWidget(self.btn_console)

        card_layout.addWidget(self.toolbar)
        sp_tb = self.toolbar.sizePolicy()
        sp_tb.setRetainSizeWhenHidden(True)
        self.toolbar.setSizePolicy(sp_tb)

        # Subtitle content area
        self.sub_label = OutlinedSubtitleLabel("选择应用进程或点击「🎯 吸管」点选窗口后开始实时字幕")
        self.sub_label.setWordWrap(True)
        self.sub_label.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter)
        self.sub_label.setTextFormat(Qt.TextFormat.RichText)
        card_layout.addWidget(self.sub_label, 1)

        # Bottom-right resize grip
        grip_row = QHBoxLayout()
        grip_row.setContentsMargins(0, 0, 0, 0)
        grip_row.addStretch(1)
        self.size_grip = QSizeGrip(self.card)
        self.size_grip.setFixedSize(14, 14)
        sp_grip = self.size_grip.sizePolicy()
        sp_grip.setRetainSizeWhenHidden(True)
        self.size_grip.setSizePolicy(sp_grip)
        grip_row.addWidget(self.size_grip)
        card_layout.addLayout(grip_row)

        outer.addWidget(self.card)
        self._apply_visual_style()

    def _active_cfg(self) -> dict[str, Any]:
        if self._preview_active and self._preview_cfg is not None:
            return self._preview_cfg
        return self.overlay_cfg

    def _should_hide_chrome(self) -> bool:
        if self.click_through:
            return True
        if self._preview_active:
            return self._preview_force_hidden_bg
        return self._chrome_hidden

    def _is_pointer_interacting(self) -> bool:
        if self._drag_offset is not None:
            return True
        if QApplication.mouseButtons() != Qt.MouseButton.NoButton and self.underMouse():
            return True
        try:
            if self.app_combo.view().isVisible():
                return True
        except Exception:
            pass
        if not self.isVisible():
            return False
        return self.frameGeometry().contains(QCursor.pos())

    def _schedule_auto_hide_if_needed(self) -> None:
        if self.click_through or self._preview_active:
            self._hide_timer.stop()
            return
        cfg = self._active_cfg()
        if not bool(cfg.get("auto_hide_bg", True)):
            self._hide_timer.stop()
            if self._chrome_hidden:
                self._chrome_hidden = False
                self._apply_chrome_style()
            return
        if self._is_pointer_interacting():
            self._hide_timer.stop()
            return
        if not self._chrome_hidden and not self._hide_timer.isActive():
            delay_sec = max(0.3, min(30.0, float(cfg.get("auto_hide_delay_sec", 3.0))))
            self._hide_timer.start(int(delay_sec * 1000))

    def _on_auto_hide_timeout(self) -> None:
        if self.click_through or self._preview_active:
            return
        cfg = self._active_cfg()
        if not bool(cfg.get("auto_hide_bg", True)):
            return
        if self._is_pointer_interacting():
            return
        self._chrome_hidden = True
        self._apply_chrome_style()

    def _poll_hover_state(self) -> None:
        if not self.isVisible() or self.click_through or self._preview_active:
            return
        if self._is_pointer_interacting():
            self._hide_timer.stop()
            if self._chrome_hidden:
                self._chrome_hidden = False
                self._apply_chrome_style()
        else:
            self._schedule_auto_hide_if_needed()

    def enterEvent(self, event) -> None:  # type: ignore[override]
        super().enterEvent(event)
        if not self.click_through and not self._preview_active:
            self._hide_timer.stop()
            if self._chrome_hidden:
                self._chrome_hidden = False
                self._apply_chrome_style()

    def leaveEvent(self, event) -> None:  # type: ignore[override]
        super().leaveEvent(event)
        self._schedule_auto_hide_if_needed()

    def _apply_chrome_style(self) -> None:
        cfg = self._active_cfg()
        hidden = self._should_hide_chrome()
        self.toolbar.setVisible(not hidden)
        self.size_grip.setVisible(not hidden)
        if hidden:
            self.card.setStyleSheet(
                "#subtitleCard { background: transparent; border: 1px solid transparent; border-radius: 14px; }"
            )
        else:
            opacity = max(0.15, min(0.96, float(cfg.get("bg_opacity", 0.72))))
            alpha = int(opacity * 255)
            border = (
                "rgba(56, 189, 248, 165)"
                if self._preview_active
                else ("rgba(56, 189, 248, 120)" if self.is_running else "rgba(148, 163, 184, 70)")
            )
            self.card.setStyleSheet(
                f"#subtitleCard {{ background: rgba(11, 15, 25, {alpha}); border: 1px solid {border}; border-radius: 14px; }}"
            )

    def _apply_visual_style(self) -> None:
        cfg = self._active_cfg()
        if not bool(cfg.get("auto_hide_bg", True)) and not self.click_through and not self._preview_active:
            self._hide_timer.stop()
            self._chrome_hidden = False
        self._apply_chrome_style()
        mode_map = {"bilingual": "双语", "translated": "仅译文", "original": "仅原文"}
        self.btn_mode.setText(mode_map.get(cfg.get("display_mode", "bilingual"), "双语"))
        self.sub_label.set_shadow_strength(str(cfg.get("text_shadow_strength", "strong")))
        self._render_subtitles()
        self._schedule_auto_hide_if_needed()

    def _position_default(self) -> None:
        w = int(self.overlay_cfg.get("width", 860))
        self.resize(max(480, w), 138)
        screen = QApplication.primaryScreen()
        if screen:
            geo = screen.availableGeometry()
            self.move(geo.x() + (geo.width() - self.width()) // 2, geo.y() + geo.height() - self.height() - 48)

    def _try_load_initial_state(self) -> None:
        if self._init_done:
            self._boot_timer.stop()
            return
        if not _is_port_open(SERVER_HOST, SERVER_PORT):
            return
        self._boot_timer.stop()
        self._init_done = True
        self._load_initial_state()

    def _load_initial_state(self) -> None:
        try:
            with httpx.Client(timeout=2.5) as client:
                r = client.get(f"{API_BASE}/api/settings")
                if r.status_code == 200:
                    data = r.json()
                    self.overlay_cfg.update(data.get("overlay", {}))
                    self._apply_visual_style()
        except Exception:
            pass

        w = int(self.overlay_cfg.get("width", 860))
        self.resize(max(480, w), 138)
        x = int(self.overlay_cfg.get("x", -1))
        y = int(self.overlay_cfg.get("y", -1))
        if x >= 0 and y >= 0:
            self.move(x, y)

        self.refresh_apps()

    def _start_ws(self) -> None:
        self._ws_thread = WebSocketListener(WS_URL)
        self._ws_thread.message_received.connect(self._on_ws_message)
        self._ws_thread.start()

    def refresh_apps(self) -> None:
        try:
            with httpx.Client(timeout=3.0) as client:
                r = client.get(f"{API_BASE}/api/realtime/apps")
                apps = r.json() if r.status_code == 200 else []
        except Exception:
            apps = []

        self._apps_cache = apps
        prev_pid = self.current_target.get("pid")
        prev_mode = self.current_target.get("mode", "process")

        self.app_combo.blockSignals(True)
        self.app_combo.clear()
        for app in apps:
            prefix = "🔊 " if app.get("audio_state") == "active" else ("🔉 " if app.get("has_audio") else "🪟 ")
            title = app.get("title") or app.get("name")
            if len(title) > 32:
                title = title[:31] + "…"
            label = f"{prefix}{app['name']} — {title}"
            self.app_combo.addItem(label, {"mode": "process", "pid": app["pid"], "name": app["name"]})

        self.app_combo.addItem("🖥️ 系统全局音频（兜底）", {"mode": "system", "pid": None, "name": "系统全局音频"})

        # Restore previous selection if still present
        selected_idx = 0
        if prev_mode == "system" or not apps:
            selected_idx = self.app_combo.count() - 1
        elif prev_pid:
            for i in range(self.app_combo.count()):
                d = self.app_combo.itemData(i)
                if d and d.get("pid") == prev_pid:
                    selected_idx = i
                    break

        self.app_combo.setCurrentIndex(selected_idx)
        self.current_target = self.app_combo.itemData(selected_idx) or {"mode": "system", "pid": None, "name": "系统全局音频"}
        self.app_combo.blockSignals(False)

    def _on_combo_changed(self, idx: int) -> None:
        data = self.app_combo.itemData(idx)
        if data:
            self.current_target = data

    def start_crosshair_pick(self) -> None:
        if self.click_through:
            self.set_click_through(False)
        self._crosshair.begin()

    def _on_crosshair_picked(self, info: dict[str, Any]) -> None:
        pid = info["pid"]
        name = info["name"]
        title = info.get("title", name)
        target = {"mode": "process", "pid": pid, "name": name}
        self.current_target = target

        self.app_combo.blockSignals(True)
        found_idx = -1
        for i in range(self.app_combo.count()):
            d = self.app_combo.itemData(i)
            if d and d.get("pid") == pid:
                found_idx = i
                break
        if found_idx == -1:
            short = title[:30] + "…" if len(title) > 30 else title
            self.app_combo.insertItem(0, f"🎯 {name} — {short}", target)
            found_idx = 0
        self.app_combo.setCurrentIndex(found_idx)
        self.app_combo.blockSignals(False)

        # Immediately start or switch listening to the picked process!
        self.start_listening_target(target)

    def toggle_listening(self) -> None:
        if self.is_running:
            self.stop_listening()
        else:
            self.start_listening_target(self.current_target)

    def start_listening_target(self, target: dict[str, Any]) -> None:
        payload = {
            "mode": target.get("mode", "process"),
            "pid": target.get("pid"),
            "app_name": target.get("name", ""),
        }
        try:
            with httpx.Client(timeout=8.0) as client:
                r = client.post(f"{API_BASE}/api/realtime/start", json=payload)
                if r.status_code != 200:
                    err = r.json().get("detail", r.text)
                    self.sub_label.setText(f"<span style='color:#f87171;font-size:14px;'>启动监听失败：{err}</span>")
                    return
                self._update_running_ui(True, target.get("name", ""))
                self.final_lines.clear()
                self.partial_text = ""
                self._render_subtitles()
        except Exception as exc:
            self.sub_label.setText(f"<span style='color:#f87171;font-size:14px;'>无法连接本地服务：{exc}</span>")

    def stop_listening(self) -> None:
        try:
            with httpx.Client(timeout=5.0) as client:
                client.post(f"{API_BASE}/api/realtime/stop")
        except Exception:
            pass
        self._update_running_ui(False, "")

    def _update_running_ui(self, running: bool, app_name: str) -> None:
        self.is_running = running
        if running:
            self.status_dot.setStyleSheet("color: #10b981; font-size: 12px;")
            self.btn_toggle.setText("⏹ 停止")
            self.btn_toggle.setStyleSheet(
                "QPushButton { background: #dc2626; color: #ffffff; border: none; border-radius: 6px;"
                " padding: 4px 12px; font-size: 12px; font-weight: 600; }"
                "QPushButton:hover { background: #b91c1c; }"
            )
        else:
            self.status_dot.setStyleSheet("color: #64748b; font-size: 12px;")
            self.btn_toggle.setText("▶ 开始监听")
            self.btn_toggle.setStyleSheet(
                "QPushButton { background: #2563eb; color: #ffffff; border: none; border-radius: 6px;"
                " padding: 4px 12px; font-size: 12px; font-weight: 600; }"
                "QPushButton:hover { background: #1d4ed8; }"
            )
        self._apply_visual_style()
        if self.on_status_changed:
            self.on_status_changed(running)

    def _cycle_display_mode(self) -> None:
        order = ["bilingual", "translated", "original"]
        cur = self.overlay_cfg.get("display_mode", "bilingual")
        nxt = order[(order.index(cur) + 1) % len(order)] if cur in order else "bilingual"
        self.overlay_cfg["display_mode"] = nxt
        self._apply_visual_style()
        self._save_overlay_cfg({"display_mode": nxt})

    def set_click_through(self, enabled: bool) -> None:
        self.click_through = enabled
        self._hide_timer.stop()
        self._chrome_hidden = enabled
        self._apply_chrome_style()
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, enabled)

        if sys.platform == "win32":
            hwnd = int(self.winId())
            GWL_EXSTYLE = -20
            WS_EX_TRANSPARENT = 0x00000020
            WS_EX_LAYERED = 0x00080000
            user32 = ctypes.windll.user32
            style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            if enabled:
                style |= WS_EX_TRANSPARENT | WS_EX_LAYERED
            else:
                style &= ~WS_EX_TRANSPARENT
            user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style)
        self.show()
        if not enabled:
            self._schedule_auto_hide_if_needed()

    def _save_overlay_cfg(self, patch: dict[str, Any]) -> None:
        def _send() -> None:
            try:
                with httpx.Client(timeout=2.0) as client:
                    client.patch(f"{API_BASE}/api/settings", json={"overlay": patch})
            except Exception:
                pass

        threading.Thread(target=_send, daemon=True).start()

    def _on_ws_message(self, msg: dict[str, Any]) -> None:
        evt = msg.get("type")
        data = msg.get("data") or {}

        if evt == "realtime_status":
            running = bool(data.get("running", False))
            if running != self.is_running:
                self._update_running_ui(running, data.get("app_name", ""))
        elif evt == "subtitle_partial":
            self.partial_text = (data.get("text") or "").strip()
            self._render_subtitles()
        elif evt == "subtitle_final":
            self.partial_text = ""
            entry = {
                "id": str(data.get("id", "")),
                "source": (data.get("source_text") or "").strip(),
                "translated": (data.get("translated_text") or "").strip(),
            }
            if entry["source"]:
                self.final_lines.append(entry)
                max_keep = max(1, int(self.overlay_cfg.get("max_lines", 2)))
                if len(self.final_lines) > max_keep:
                    self.final_lines = self.final_lines[-max_keep:]
            self._render_subtitles()
        elif evt == "subtitle_translation":
            sid = str(data.get("id", ""))
            tr = (data.get("translated_text") or "").strip()
            for item in self.final_lines:
                if item["id"] == sid:
                    item["translated"] = tr
                    break
            self._render_subtitles()
        elif evt == "settings_updated":
            ov = data.get("overlay") or {}
            self._preview_active = False
            self._preview_cfg = None
            self._preview_force_hidden_bg = False
            if ov:
                self.overlay_cfg.update(ov)
            self._apply_visual_style()
        elif evt == "overlay_preview":
            active = bool(data.get("active", False))
            if active:
                self._preview_active = True
                merged_preview = dict(self.overlay_cfg)
                merged_preview.update(data.get("overlay") or {})
                self._preview_cfg = merged_preview
                self._preview_force_hidden_bg = bool(data.get("force_hidden_bg", False))
                self._hide_timer.stop()
            else:
                self._preview_active = False
                self._preview_cfg = None
                self._preview_force_hidden_bg = False
                self._chrome_hidden = self.click_through
            self._apply_visual_style()
        elif evt == "realtime_error":
            err = data.get("message", "")
            if err:
                self.sub_label.setText(f"<span style='color:#f87171;font-size:14px;'>{err}</span>")

    def _render_subtitles(self) -> None:
        cfg = self._active_cfg()
        font_family = cfg.get("font_family", "Microsoft YaHei UI")
        fs_orig = int(cfg.get("font_size_original", 15))
        fs_trans = int(cfg.get("font_size_translated", 21))
        mode = cfg.get("display_mode", "bilingual")
        max_lines = max(1, int(cfg.get("max_lines", 2)))
        color_trans = _sanitize_color(str(cfg.get("text_color_translated", "#ffffff")), "#ffffff")
        color_orig = _sanitize_color(str(cfg.get("text_color_original", "#cbd5e1")), "#cbd5e1")

        blocks: list[str] = []
        if self.final_lines:
            visible = self.final_lines[-max_lines:]
        elif self._preview_active and not self.partial_text:
            visible = _PREVIEW_SAMPLE_LINES[:max_lines]
        else:
            visible = []

        for item in visible:
            src = _escape_html(item["source"])
            tr = _escape_html(item["translated"])
            if mode == "translated":
                line = tr or src
                blocks.append(
                    f"<div style='font-family:\"{font_family}\";font-size:{fs_trans}px;font-weight:600;color:{color_trans};margin-bottom:4px;'>{line}</div>"
                )
            elif mode == "original":
                blocks.append(
                    f"<div style='font-family:\"{font_family}\";font-size:{fs_trans}px;color:{color_trans};margin-bottom:4px;'>{src}</div>"
                )
            else:
                if tr and tr != src:
                    blocks.append(
                        f"<div style='font-family:\"{font_family}\";font-size:{fs_trans}px;font-weight:600;color:{color_trans};line-height:1.35;'>{tr}</div>"
                        f"<div style='font-family:\"{font_family}\";font-size:{fs_orig}px;color:{color_orig};margin-bottom:6px;line-height:1.3;'>{src}</div>"
                    )
                else:
                    blocks.append(
                        f"<div style='font-family:\"{font_family}\";font-size:{fs_trans}px;color:{color_trans};margin-bottom:6px;'>{src}</div>"
                    )

        if self.partial_text:
            draft = _escape_html(self.partial_text)
            blocks.append(
                f"<div style='font-family:\"{font_family}\";font-size:{fs_orig}px;color:#7dd3fc;font-style:italic;'>⋯ {draft}</div>"
            )

        if not blocks:
            hint = (
                f"正在监听：{self.current_target.get('name', '')}，等待语音输入…"
                if self.is_running
                else "选择应用进程或点击「🎯 吸管」点选窗口，然后点击「开始监听」"
            )
            blocks.append(
                f"<div style='font-family:\"{font_family}\";font-size:14px;color:#94a3b8;'>{_escape_html(hint)}</div>"
            )

        self.sub_label.setText("".join(blocks))
        self.sub_label.update()
        self._ensure_min_content_height()

    def _ensure_min_content_height(self) -> None:
        # Grow window height automatically when larger font sizes / 2-4 bilingual lines need more vertical space
        content_w = max(360, self.width() - 48)
        needed_sub_h = self.sub_label.needed_height(content_w)
        chrome_overhead = self.toolbar.sizeHint().height() + self.size_grip.height() + 56
        needed_total = min(520, max(138, needed_sub_h + chrome_overhead))
        if needed_total > self.height():
            self.resize(self.width(), needed_total)

    def mousePressEvent(self, event) -> None:
        if not self.click_through and event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, event) -> None:
        if self._drag_offset is not None and not self.click_through:
            self.move(event.globalPosition().toPoint() - self._drag_offset)

    def mouseReleaseEvent(self, event) -> None:
        if self._drag_offset is not None:
            self._drag_offset = None
            pos = self.pos()
            self._save_overlay_cfg({"x": pos.x(), "y": pos.y(), "width": self.width()})

    def closeEvent(self, event) -> None:
        # Hide to tray instead of quitting
        event.ignore()
        self.hide()

    def shutdown(self) -> None:
        if hasattr(self, "_hide_timer"):
            self._hide_timer.stop()
        if hasattr(self, "_hover_poll_timer"):
            self._hover_poll_timer.stop()
        if hasattr(self, "_ws_thread"):
            self._ws_thread.stop()
            self._ws_thread.wait(1500)


def _escape_html(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _sanitize_color(val: str, fallback: str) -> str:
    s = (val or "").strip()
    if re.fullmatch(r"#[0-9a-fA-F]{6}", s):
        return s
    return fallback


def main() -> None:
    start_embedded_backend()

    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName("LiveSub Studio")

    tray = QSystemTrayIcon(_create_tray_icon(False), app)
    tray.setToolTip("LiveSub Studio — 本地实时字幕与视频字幕工作台")

    overlay = SubtitleOverlayWindow(on_status_changed=lambda active: tray.setIcon(_create_tray_icon(active)))

    wake_listener = WakeListener()

    def _reveal_overlay() -> None:
        overlay.show()
        overlay.raise_()
        overlay.activateWindow()

    wake_listener.wake_requested.connect(_reveal_overlay)
    wake_listener.start()

    menu = QMenu()
    act_toggle_show = QAction("显示 / 隐藏悬浮字幕条", menu)
    act_toggle_show.triggered.connect(lambda: overlay.setVisible(not overlay.isVisible()))
    menu.addAction(act_toggle_show)

    act_lock = QAction("锁定 / 解锁鼠标穿透", menu)
    act_lock.triggered.connect(lambda: overlay.set_click_through(not overlay.click_through))
    menu.addAction(act_lock)

    act_pick = QAction("🎯 准星吸管点选监听窗口", menu)
    act_pick.triggered.connect(lambda: (overlay.show(), overlay.start_crosshair_pick()))
    menu.addAction(act_pick)

    menu.addSeparator()

    act_sys = QAction("监听系统全局音频", menu)
    act_sys.triggered.connect(
        lambda: (
            overlay.show(),
            overlay.start_listening_target({"mode": "system", "pid": None, "name": "系统全局音频"}),
        )
    )
    menu.addAction(act_sys)

    act_stop = QAction("停止实时监听", menu)
    act_stop.triggered.connect(overlay.stop_listening)
    menu.addAction(act_stop)

    menu.addSeparator()

    act_web = QAction("🌐 打开 Web 控制台", menu)
    act_web.triggered.connect(lambda: webbrowser.open(API_BASE))
    menu.addAction(act_web)

    act_quit = QAction("退出 LiveSub Studio", menu)

    def _quit() -> None:
        wake_listener.stop()
        wake_listener.wait(800)
        overlay.stop_listening()
        overlay.shutdown()
        tray.hide()
        app.quit()

    act_quit.triggered.connect(_quit)
    menu.addAction(act_quit)

    tray.setContextMenu(menu)
    tray.activated.connect(
        lambda reason: overlay.setVisible(not overlay.isVisible())
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick
        else None
    )
    tray.show()
    overlay.show()

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
