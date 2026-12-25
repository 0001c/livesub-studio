from __future__ import annotations

import ctypes
import ctypes.wintypes
import json
import subprocess
import sys
import threading
from math import gcd
from typing import Iterator, Optional

import numpy as np
import psutil

from ..config import find_wasapi_helper
from ..models import AudioAppInfo


def _list_audio_session_pids() -> dict[int, str]:
    """Query active/inactive WASAPI audio sessions from wasapi_capture.exe."""
    helper = find_wasapi_helper()
    if not helper.exists():
        return {}
    creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    try:
        proc = subprocess.run(
            [str(helper), "--list-sessions"],
            capture_output=True,
            text=True,
            timeout=3,
            creationflags=creationflags,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return {}
        data = json.loads(proc.stdout.strip())
        return {int(item["pid"]): str(item.get("state", "inactive")) for item in data if item.get("pid")}
    except Exception:
        return {}


def _setup_user32():
    user32 = ctypes.windll.user32
    user32.IsWindowVisible.argtypes = [ctypes.wintypes.HWND]
    user32.IsWindowVisible.restype = ctypes.wintypes.BOOL
    user32.GetWindowTextLengthW.argtypes = [ctypes.wintypes.HWND]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [ctypes.wintypes.HWND, ctypes.c_wchar_p, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.GetWindowThreadProcessId.argtypes = [ctypes.wintypes.HWND, ctypes.POINTER(ctypes.wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = ctypes.wintypes.DWORD
    user32.WindowFromPoint.argtypes = [ctypes.wintypes.POINT]
    user32.WindowFromPoint.restype = ctypes.wintypes.HWND
    user32.GetAncestor.argtypes = [ctypes.wintypes.HWND, ctypes.wintypes.UINT]
    user32.GetAncestor.restype = ctypes.wintypes.HWND
    return user32


def _enumerate_visible_windows() -> dict[int, str]:
    """Return mapping of PID -> main visible window title on Windows."""
    if sys.platform != "win32":
        return {}

    user32 = _setup_user32()
    WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.wintypes.BOOL, ctypes.wintypes.HWND, ctypes.wintypes.LPARAM)
    user32.EnumWindows.argtypes = [WNDENUMPROC, ctypes.wintypes.LPARAM]
    user32.EnumWindows.restype = ctypes.wintypes.BOOL
    pid_titles: dict[int, str] = {}

    def callback(hwnd: int, _lparam: int) -> int:
        if not user32.IsWindowVisible(hwnd):
            return 1
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return 1
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value.strip()
        if not title:
            return 1
        pid = ctypes.wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        p = int(pid.value)
        if p and p not in pid_titles:
            pid_titles[p] = title
        return 1

    user32.EnumWindows(WNDENUMPROC(callback), 0)
    return pid_titles


def list_capturable_apps() -> list[AudioAppInfo]:
    """Combine active WASAPI audio sessions and visible desktop windows into a sorted list."""
    audio_sessions = _list_audio_session_pids()
    visible_windows = _enumerate_visible_windows()
    candidate_pids = set(audio_sessions.keys()) | set(visible_windows.keys())

    # Deduplicate browsers/Electron apps by grouping child audio PIDs under their top-level parent if same exe
    results: list[AudioAppInfo] = []
    seen_pids: set[int] = set()
    my_pid = psutil.Process().pid

    for pid in candidate_pids:
        if pid == my_pid or pid in seen_pids:
            continue
        try:
            proc = psutil.Process(pid)
            name = proc.name()
            exe = ""
            try:
                exe = proc.exe()
            except (psutil.AccessDenied, psutil.NoSuchProcess):
                pass
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue

        # Skip system shell hosts without audio
        lower_name = name.lower()
        audio_state = audio_sessions.get(pid, "none")
        if audio_state == "none" and lower_name in (
            "applicationframehost.exe",
            "textinputhost.exe",
            "shellexperiencehost.exe",
            "searchhost.exe",
            "startmenuexperiencehost.exe",
            "systemsettings.exe",
            "nvidia overlay.exe",
        ):
            continue

        title = visible_windows.get(pid, "")
        # If an audio session belongs to a child utility process (e.g. Chrome audio service),
        # walk up parent chain to find a titled parent window with the same executable name.
        target_pid = pid
        if not title and audio_state != "none":
            try:
                curr = psutil.Process(pid)
                for _ in range(4):
                    parent = curr.parent()
                    if not parent:
                        break
                    if parent.name().lower() == lower_name:
                        target_pid = parent.pid
                        if parent.pid in visible_windows:
                            title = visible_windows[parent.pid]
                            break
                        curr = parent
                    else:
                        break
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass

        if target_pid in seen_pids:
            # Upgrade existing entry's audio state if active
            for item in results:
                if item.pid == target_pid and audio_state == "active":
                    item.has_audio = True
                    item.audio_state = "active"
            continue

        seen_pids.add(target_pid)
        results.append(
            AudioAppInfo(
                pid=target_pid,
                name=name,
                title=title or name,
                exe=exe,
                has_audio=(audio_state != "none"),
                audio_state=audio_state,
            )
        )

    # Sort: active audio first, then inactive audio, then visible windows alphabetically
    order = {"active": 0, "inactive": 1, "none": 2}
    results.sort(key=lambda a: (order.get(a.audio_state, 2), a.name.lower(), a.title.lower()))
    return results


def get_window_info_at_point(x: int, y: int) -> Optional[AudioAppInfo]:
    """Identify the root application window and PID under screen coordinates (x, y)."""
    if sys.platform != "win32":
        return None
    user32 = _setup_user32()
    pt = ctypes.wintypes.POINT(int(x), int(y))
    hwnd = user32.WindowFromPoint(pt)
    if not hwnd:
        return None
    GA_ROOT = 2
    root_hwnd = user32.GetAncestor(hwnd, GA_ROOT) or hwnd
    pid = ctypes.wintypes.DWORD()
    user32.GetWindowThreadProcessId(root_hwnd, ctypes.byref(pid))
    p = int(pid.value)
    if not p:
        return None

    length = user32.GetWindowTextLengthW(root_hwnd)
    title = ""
    if length > 0:
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(root_hwnd, buf, length + 1)
        title = buf.value.strip()

    try:
        proc = psutil.Process(p)
        name = proc.name()
        exe = proc.exe() if proc else ""
    except Exception:
        name = f"PID {p}"
        exe = ""

    return AudioAppInfo(pid=p, name=name, title=title or name, exe=exe, has_audio=False, audio_state="none")


class WasapiAudioStream:
    """Streams 16kHz mono float32 audio chunks from wasapi_capture.exe."""

    TARGET_SR = 16000

    def __init__(self, mode: str = "process", pid: Optional[int] = None) -> None:
        self.mode = mode
        self.pid = pid
        self._proc: Optional[subprocess.Popen[bytes]] = None
        self._stop_event = threading.Event()
        self.src_sample_rate: int = 16000
        self.src_channels: int = 1
        self._error: Optional[str] = None

    def start(self) -> None:
        helper = find_wasapi_helper()
        if not helper.exists():
            raise FileNotFoundError(f"WASAPI 音频捕获组件不存在: {helper}")

        cmd = [str(helper)]
        if self.mode == "system" or not self.pid:
            cmd.append("--system")
        else:
            cmd.extend(["--pid", str(self.pid)])

        creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        self._proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            bufsize=0,
            creationflags=creationflags,
        )

        # Wait for the JSON ready/error handshake line on stderr
        assert self._proc.stderr is not None
        first_line = ""
        for _ in range(5):
            raw_line = self._proc.stderr.readline()
            if not raw_line:
                break
            decoded = raw_line.decode("utf-8", errors="replace").strip()
            if decoded:
                first_line = decoded
                break

        if not first_line:
            try:
                rc = self._proc.wait(timeout=1.5)
            except Exception:
                rc = self._proc.poll()
            self.stop()
            raise RuntimeError(f"WASAPI 音频捕获进程意外退出 (code={rc})")

        try:
            meta = json.loads(first_line)
        except json.JSONDecodeError as exc:
            self.stop()
            raise RuntimeError(f"WASAPI 输出格式异常: {first_line}") from exc

        if meta.get("event") == "error":
            self.stop()
            raise RuntimeError(meta.get("message", "WASAPI 初始化失败"))

        self.src_sample_rate = int(meta.get("sample_rate", 16000))
        self.src_channels = int(meta.get("channels", 1))

        # Drain remaining stderr asynchronously so helper never blocks
        t = threading.Thread(target=self._drain_stderr, daemon=True)
        t.start()

    def _drain_stderr(self) -> None:
        if not self._proc or not self._proc.stderr:
            return
        for raw in self._proc.stderr:
            line = raw.decode("utf-8", errors="replace").strip()
            if line:
                try:
                    msg = json.loads(line)
                    if msg.get("event") == "error":
                        self._error = msg.get("message")
                except Exception:
                    pass

    def chunks(self, chunk_ms: int = 100) -> Iterator[np.ndarray]:
        """Yield normalized float32 mono 16kHz numpy arrays of ~chunk_ms duration."""
        if not self._proc or not self._proc.stdout:
            return

        src_sr = self.src_sample_rate
        src_ch = self.src_channels
        bytes_per_frame = 2 * src_ch  # 16-bit PCM
        frames_per_chunk = max(160, int(src_sr * chunk_ms / 1000))
        target_bytes = frames_per_chunk * bytes_per_frame

        g = gcd(self.TARGET_SR, src_sr)
        up = self.TARGET_SR // g
        down = src_sr // g

        buf = bytearray()
        while not self._stop_event.is_set():
            data = self._proc.stdout.read(target_bytes - len(buf))
            if not data:
                break
            buf.extend(data)
            if len(buf) < target_bytes:
                continue

            raw = bytes(buf[:target_bytes])
            del buf[:target_bytes]

            pcm = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
            if src_ch > 1:
                pcm = pcm.reshape(-1, src_ch).mean(axis=1)

            if src_sr != self.TARGET_SR:
                from scipy.signal import resample_poly

                pcm = resample_poly(pcm, up, down).astype(np.float32)

            yield pcm

    def stop(self) -> None:
        self._stop_event.set()
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        try:
            if proc.stdin:
                proc.stdin.close()
        except Exception:
            pass
        try:
            proc.wait(timeout=1.5)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
