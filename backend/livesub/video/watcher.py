from __future__ import annotations

import logging
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional

from watchdog.events import FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer

from ..db import Database, utc_now_iso

logger = logging.getLogger(__name__)

MEDIA_EXTENSIONS = {
    ".mp4",
    ".mkv",
    ".avi",
    ".mov",
    ".webm",
    ".flv",
    ".wmv",
    ".m4v",
    ".ts",
    ".mp3",
    ".wav",
    ".m4a",
    ".flac",
    ".ogg",
    ".aac",
}

SUBTITLE_EXTENSIONS = {".srt", ".ass", ".vtt"}


def is_media_file(path: Path) -> bool:
    return path.is_file() and path.suffix.lower() in MEDIA_EXTENSIONS


def has_existing_subtitle(media_path: Path) -> bool:
    """Check whether a sidecar subtitle already exists for this media file."""
    parent = media_path.parent
    stem = media_path.stem
    for ext in SUBTITLE_EXTENSIONS:
        if (parent / f"{stem}{ext}").exists():
            return True
        for suffix in (".bilingual", ".zh", ".zh-CN", ".orig"):
            if (parent / f"{stem}{suffix}{ext}").exists():
                return True
    return False


def wait_until_file_stable(path: Path, checks: int = 3, interval_sec: float = 0.8) -> bool:
    """Ensure a newly copied/downloaded file has finished writing before enqueueing."""
    last_size = -1
    stable_count = 0
    for _ in range(45):  # up to ~36s wait for large copies
        if not path.exists():
            return False
        try:
            size = path.stat().st_size
        except OSError:
            time.sleep(interval_sec)
            continue
        if size > 0 and size == last_size:
            stable_count += 1
            if stable_count >= checks:
                return True
        else:
            stable_count = 0
            last_size = size
        time.sleep(interval_sec)
    return path.exists() and last_size > 0


class _FolderHandler(FileSystemEventHandler):
    def __init__(self, folder_id: int, on_candidate: Callable[[int, Path], None]) -> None:
        self.folder_id = folder_id
        self.on_candidate = on_candidate

    def on_created(self, event: FileSystemEvent) -> None:
        if not event.is_directory:
            self.on_candidate(self.folder_id, Path(str(event.src_path)))

    def on_moved(self, event: FileSystemEvent) -> None:
        if not event.is_directory and hasattr(event, "dest_path"):
            self.on_candidate(self.folder_id, Path(str(event.dest_path)))


class DirectoryWatcherManager:
    """Watches configured local directories and automatically enqueues new videos."""

    def __init__(self, db: Database, on_new_task: Callable[[dict[str, Any]], None]) -> None:
        self.db = db
        self.on_new_task = on_new_task
        self._lock = threading.RLock()
        self._observer: Optional[Observer] = None
        self._pending_files: set[str] = set()

    def start(self) -> None:
        self.reload()

    def stop(self) -> None:
        with self._lock:
            if self._observer is not None:
                try:
                    self._observer.stop()
                    self._observer.join(timeout=3.0)
                except Exception:
                    pass
                self._observer = None

    def reload(self) -> None:
        self.stop()
        folders = self.db.list_watch_folders()
        enabled = [f for f in folders if f.get("enabled")]
        if not enabled:
            return

        observer = Observer()
        scheduled = 0
        for f in enabled:
            p = Path(f["folder_path"])
            if not p.exists() or not p.is_dir():
                logger.warning("Watch folder does not exist: %s", p)
                continue
            handler = _FolderHandler(f["id"], self._handle_candidate_async)
            try:
                observer.schedule(handler, str(p), recursive=bool(f.get("recursive", True)))
                scheduled += 1
            except Exception as exc:
                logger.warning("Failed to watch %s: %s", p, exc)

        if scheduled > 0:
            observer.daemon = True
            observer.start()
            with self._lock:
                self._observer = observer

    def scan_folder(self, folder_id: int) -> list[dict[str, Any]]:
        folder = self.db.get_watch_folder(folder_id)
        if not folder:
            return []
        root = Path(folder["folder_path"])
        if not root.exists() or not root.is_dir():
            return []

        created: list[dict[str, Any]] = []
        pattern = "**/*" if folder.get("recursive", True) else "*"
        for path in root.glob(pattern):
            if is_media_file(path):
                task = self._enqueue_if_needed(folder, path)
                if task is not None:
                    created.append(task)

        self.db.update_watch_folder(folder_id, last_scan_at=utc_now_iso())
        return created

    def _handle_candidate_async(self, folder_id: int, path: Path) -> None:
        if path.suffix.lower() not in MEDIA_EXTENSIONS:
            return
        # Skip LiveSub's own muxed/burned outputs
        if path.stem.endswith(("_softsub", "_hardsub")):
            return
        key = str(path.resolve())
        with self._lock:
            if key in self._pending_files:
                return
            self._pending_files.add(key)

        def worker() -> None:
            try:
                if not wait_until_file_stable(path):
                    return
                folder = self.db.get_watch_folder(folder_id)
                if not folder or not folder.get("enabled"):
                    return
                self._enqueue_if_needed(folder, path)
            finally:
                with self._lock:
                    self._pending_files.discard(key)

        threading.Thread(target=worker, daemon=True).start()

    def _enqueue_if_needed(self, folder: dict[str, Any], media_path: Path) -> Optional[dict[str, Any]]:
        if media_path.stem.endswith(("_softsub", "_hardsub")):
            return None
        resolved = str(media_path.resolve())
        options = dict(folder.get("options") or {})
        skip_existing = options.get("skip_existing", True)
        if skip_existing and has_existing_subtitle(media_path):
            return None
        if self.db.find_active_or_completed_task_by_path(resolved):
            return None

        task = self.db.create_video_task(
            source_type="watch",
            source_input=resolved,
            video_path=resolved,
            title=media_path.name,
            options=options,
        )
        self.on_new_task(task)
        return task
