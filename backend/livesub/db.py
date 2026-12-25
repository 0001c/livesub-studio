from __future__ import annotations

import copy
import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from .config import DB_PATH, DEFAULT_PROMPT_TEMPLATES, DEFAULT_SETTINGS, ensure_dirs


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


class Database:
    def __init__(self, db_path: Path = DB_PATH) -> None:
        ensure_dirs()
        self.db_path = db_path
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL;")
            cur.execute("PRAGMA foreign_keys=ON;")
            cur.executescript(
                """
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS glossaries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    style_prompt TEXT NOT NULL DEFAULT '',
                    terms_json TEXT NOT NULL DEFAULT '[]',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS realtime_sessions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    app_name TEXT NOT NULL,
                    pid INTEGER,
                    capture_mode TEXT NOT NULL DEFAULT 'process',
                    source_lang TEXT NOT NULL DEFAULT 'auto',
                    target_lang TEXT NOT NULL DEFAULT 'zh-CN',
                    started_at TEXT NOT NULL,
                    ended_at TEXT,
                    audio_path TEXT,
                    status TEXT NOT NULL DEFAULT 'active'
                );

                CREATE TABLE IF NOT EXISTS realtime_segments (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id INTEGER NOT NULL REFERENCES realtime_sessions(id) ON DELETE CASCADE,
                    seq INTEGER NOT NULL,
                    start_ms INTEGER NOT NULL,
                    end_ms INTEGER NOT NULL,
                    wall_time TEXT NOT NULL,
                    source_text TEXT NOT NULL,
                    translated_text TEXT NOT NULL DEFAULT '',
                    language TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_rt_seg_session ON realtime_segments(session_id, seq);

                CREATE TABLE IF NOT EXISTS video_tasks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source_type TEXT NOT NULL,
                    source_input TEXT NOT NULL,
                    video_path TEXT,
                    title TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'queued',
                    stage_message TEXT NOT NULL DEFAULT '',
                    progress REAL NOT NULL DEFAULT 0.0,
                    checkpoint_json TEXT NOT NULL DEFAULT '{}',
                    options_json TEXT NOT NULL DEFAULT '{}',
                    output_files_json TEXT NOT NULL DEFAULT '[]',
                    segments_json TEXT NOT NULL DEFAULT '[]',
                    error_message TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_video_tasks_status ON video_tasks(status, id);

                CREATE TABLE IF NOT EXISTS watch_folders (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    folder_path TEXT NOT NULL UNIQUE,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    recursive INTEGER NOT NULL DEFAULT 1,
                    options_json TEXT NOT NULL DEFAULT '{}',
                    last_scan_at TEXT,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS prompt_templates (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    slug TEXT UNIQUE,
                    name TEXT NOT NULL,
                    category TEXT NOT NULL DEFAULT '通用',
                    description TEXT NOT NULL DEFAULT '',
                    recommended_fmt TEXT NOT NULL DEFAULT 'md',
                    content TEXT NOT NULL,
                    is_builtin INTEGER NOT NULL DEFAULT 0,
                    sort_order INTEGER NOT NULL DEFAULT 100,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )
            self._conn.commit()
            # Seed built-in prompt templates on fresh or upgraded databases
            pt_count = cur.execute("SELECT COUNT(*) FROM prompt_templates").fetchone()[0]
            if pt_count == 0:
                self._seed_builtin_prompt_templates(cur)
                self._conn.commit()
            # Clean up interrupted active sessions with no recognized content unless save_empty_sessions is enabled
            save_empty = bool(DEFAULT_SETTINGS.get("realtime", {}).get("save_empty_sessions", False))
            settings_row = cur.execute("SELECT value_json FROM settings WHERE key='app_settings'").fetchone()
            if settings_row:
                try:
                    saved_rt = json.loads(settings_row["value_json"]).get("realtime", {})
                    if isinstance(saved_rt, dict) and "save_empty_sessions" in saved_rt:
                        save_empty = bool(saved_rt["save_empty_sessions"])
                except Exception:
                    pass
            if not save_empty:
                cur.execute(
                    """
                    DELETE FROM realtime_sessions
                    WHERE status='active'
                      AND NOT EXISTS (SELECT 1 FROM realtime_segments g WHERE g.session_id = realtime_sessions.id)
                    """
                )
            # Mark any remaining previously active sessions as completed on clean startup
            cur.execute(
                "UPDATE realtime_sessions SET status='completed', ended_at=COALESCE(ended_at, ?) WHERE status='active'",
                (utc_now_iso(),),
            )
            # Recover interrupted video tasks back to queued so they resume cleanly
            cur.execute(
                """
                UPDATE video_tasks
                SET status='queued', stage_message='重启后等待续跑', updated_at=?
                WHERE status IN ('downloading', 'extracting', 'transcribing', 'diarizing', 'translating', 'exporting', 'paused_for_realtime')
                """,
                (utc_now_iso(),),
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ==================== Settings ====================
    def get_settings(self) -> dict[str, Any]:
        with self._lock:
            row = self._conn.execute("SELECT value_json FROM settings WHERE key='app_settings'").fetchone()
            if not row:
                return copy.deepcopy(DEFAULT_SETTINGS)
            try:
                saved = json.loads(row["value_json"])
            except Exception:
                saved = {}
            return _deep_merge(DEFAULT_SETTINGS, saved)

    def update_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            merged = _deep_merge(self.get_settings(), patch)
            now = utc_now_iso()
            self._conn.execute(
                """
                INSERT INTO settings(key, value_json, updated_at)
                VALUES ('app_settings', ?, ?)
                ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at
                """,
                (json.dumps(merged, ensure_ascii=False), now),
            )
            self._conn.commit()
            return merged

    # ==================== Glossaries ====================
    def list_glossaries(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM glossaries ORDER BY updated_at DESC, id DESC").fetchall()
            return [self._row_to_glossary(r) for r in rows]

    def get_glossary(self, glossary_id: int) -> Optional[dict[str, Any]]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM glossaries WHERE id=?", (glossary_id,)).fetchone()
            return self._row_to_glossary(row) if row else None

    def create_glossary(self, name: str, description: str, style_prompt: str, terms: list[dict[str, str]]) -> dict[str, Any]:
        with self._lock:
            now = utc_now_iso()
            cur = self._conn.execute(
                """
                INSERT INTO glossaries(name, description, style_prompt, terms_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (name, description, style_prompt, json.dumps(terms, ensure_ascii=False), now, now),
            )
            self._conn.commit()
            return self.get_glossary(int(cur.lastrowid))  # type: ignore[return-value]

    def update_glossary(
        self, glossary_id: int, name: str, description: str, style_prompt: str, terms: list[dict[str, str]]
    ) -> Optional[dict[str, Any]]:
        with self._lock:
            now = utc_now_iso()
            cur = self._conn.execute(
                """
                UPDATE glossaries
                SET name=?, description=?, style_prompt=?, terms_json=?, updated_at=?
                WHERE id=?
                """,
                (name, description, style_prompt, json.dumps(terms, ensure_ascii=False), now, glossary_id),
            )
            self._conn.commit()
            if cur.rowcount == 0:
                return None
            return self.get_glossary(glossary_id)

    def delete_glossary(self, glossary_id: int) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM glossaries WHERE id=?", (glossary_id,))
            self._conn.commit()
            return cur.rowcount > 0

    @staticmethod
    def _row_to_glossary(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "name": row["name"],
            "description": row["description"],
            "style_prompt": row["style_prompt"],
            "terms": json.loads(row["terms_json"] or "[]"),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    # ==================== Realtime Sessions ====================
    def create_realtime_session(
        self,
        app_name: str,
        pid: Optional[int],
        capture_mode: str,
        source_lang: str,
        target_lang: str,
        audio_path: Optional[str] = None,
        started_at: Optional[str] = None,
    ) -> int:
        with self._lock:
            now = started_at or utc_now_iso()
            cur = self._conn.execute(
                """
                INSERT INTO realtime_sessions(app_name, pid, capture_mode, source_lang, target_lang, started_at, audio_path, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'active')
                """,
                (app_name, pid, capture_mode, source_lang, target_lang, now, audio_path),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def finish_realtime_session(self, session_id: int, audio_path: Optional[str] = None) -> None:
        with self._lock:
            now = utc_now_iso()
            if audio_path is not None:
                self._conn.execute(
                    "UPDATE realtime_sessions SET status='completed', ended_at=?, audio_path=? WHERE id=?",
                    (now, audio_path, session_id),
                )
            else:
                self._conn.execute(
                    "UPDATE realtime_sessions SET status='completed', ended_at=? WHERE id=?",
                    (now, session_id),
                )
            self._conn.commit()

    def add_realtime_segment(
        self,
        session_id: int,
        seq: int,
        start_ms: int,
        end_ms: int,
        wall_time: str,
        source_text: str,
        translated_text: str = "",
        language: str = "",
    ) -> dict[str, Any]:
        with self._lock:
            now = utc_now_iso()
            cur = self._conn.execute(
                """
                INSERT INTO realtime_segments(session_id, seq, start_ms, end_ms, wall_time, source_text, translated_text, language, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (session_id, seq, start_ms, end_ms, wall_time, source_text, translated_text, language, now),
            )
            self._conn.commit()
            return {
                "id": int(cur.lastrowid),
                "session_id": session_id,
                "seq": seq,
                "start_ms": start_ms,
                "end_ms": end_ms,
                "wall_time": wall_time,
                "source_text": source_text,
                "translated_text": translated_text,
                "language": language,
            }

    def update_realtime_segment_translation(self, segment_id: int, translated_text: str) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE realtime_segments SET translated_text=? WHERE id=?",
                (translated_text, segment_id),
            )
            self._conn.commit()

    def list_realtime_sessions(self, query: str = "", limit: int = 100) -> list[dict[str, Any]]:
        with self._lock:
            if query.strip():
                like = f"%{query.strip()}%"
                rows = self._conn.execute(
                    """
                    SELECT DISTINCT s.*,
                        (SELECT COUNT(*) FROM realtime_segments g WHERE g.session_id = s.id) AS segment_count,
                        (SELECT COALESCE(g.translated_text, g.source_text) FROM realtime_segments g WHERE g.session_id = s.id ORDER BY g.seq DESC LIMIT 1) AS preview
                    FROM realtime_sessions s
                    LEFT JOIN realtime_segments seg ON seg.session_id = s.id
                    WHERE s.app_name LIKE ? OR seg.source_text LIKE ? OR seg.translated_text LIKE ?
                    ORDER BY s.id DESC
                    LIMIT ?
                    """,
                    (like, like, like, limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    """
                    SELECT s.*,
                        (SELECT COUNT(*) FROM realtime_segments g WHERE g.session_id = s.id) AS segment_count,
                        (SELECT COALESCE(NULLIF(g.translated_text, ''), g.source_text) FROM realtime_segments g WHERE g.session_id = s.id ORDER BY g.seq DESC LIMIT 1) AS preview
                    FROM realtime_sessions s
                    ORDER BY s.id DESC
                    LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
            return [
                {
                    "id": r["id"],
                    "app_name": r["app_name"],
                    "pid": r["pid"],
                    "capture_mode": r["capture_mode"],
                    "source_lang": r["source_lang"],
                    "target_lang": r["target_lang"],
                    "started_at": r["started_at"],
                    "ended_at": r["ended_at"],
                    "audio_path": r["audio_path"],
                    "status": r["status"],
                    "segment_count": r["segment_count"] or 0,
                    "preview": r["preview"] or "",
                }
                for r in rows
            ]

    def get_realtime_session(self, session_id: int) -> Optional[dict[str, Any]]:
        with self._lock:
            row = self._conn.execute(
                """
                SELECT s.*,
                    (SELECT COUNT(*) FROM realtime_segments g WHERE g.session_id = s.id) AS segment_count
                FROM realtime_sessions s WHERE s.id=?
                """,
                (session_id,),
            ).fetchone()
            if not row:
                return None
            return {
                "id": row["id"],
                "app_name": row["app_name"],
                "pid": row["pid"],
                "capture_mode": row["capture_mode"],
                "source_lang": row["source_lang"],
                "target_lang": row["target_lang"],
                "started_at": row["started_at"],
                "ended_at": row["ended_at"],
                "audio_path": row["audio_path"],
                "status": row["status"],
                "segment_count": row["segment_count"] or 0,
                "preview": "",
            }

    def get_realtime_segments(self, session_id: int) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM realtime_segments WHERE session_id=? ORDER BY seq ASC",
                (session_id,),
            ).fetchall()
            return [
                {
                    "id": r["id"],
                    "session_id": r["session_id"],
                    "seq": r["seq"],
                    "start_ms": r["start_ms"],
                    "end_ms": r["end_ms"],
                    "wall_time": r["wall_time"],
                    "source_text": r["source_text"],
                    "translated_text": r["translated_text"],
                    "language": r["language"],
                }
                for r in rows
            ]

    def delete_realtime_session(self, session_id: int) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM realtime_sessions WHERE id=?", (session_id,))
            self._conn.commit()
            return cur.rowcount > 0

    def list_empty_realtime_session_ids(self) -> list[int]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT s.id
                FROM realtime_sessions s
                WHERE s.status != 'active'
                  AND NOT EXISTS (SELECT 1 FROM realtime_segments g WHERE g.session_id = s.id)
                ORDER BY s.id ASC
                """
            ).fetchall()
            return [int(r["id"]) for r in rows]

    # ==================== Video Tasks ====================
    def create_video_task(
        self,
        source_type: str,
        source_input: str,
        title: str,
        options: dict[str, Any],
        video_path: Optional[str] = None,
    ) -> dict[str, Any]:
        with self._lock:
            now = utc_now_iso()
            cur = self._conn.execute(
                """
                INSERT INTO video_tasks(
                    source_type, source_input, video_path, title, status, stage_message,
                    progress, checkpoint_json, options_json, output_files_json, segments_json,
                    created_at, updated_at
                )
                VALUES (?, ?, ?, ?, 'queued', '等待处理', 0.0, '{}', ?, '[]', '[]', ?, ?)
                """,
                (source_type, source_input, video_path, title, json.dumps(options, ensure_ascii=False), now, now),
            )
            self._conn.commit()
            return self.get_video_task(int(cur.lastrowid))  # type: ignore[return-value]

    def find_active_or_completed_task_by_path(self, video_path: str) -> Optional[dict[str, Any]]:
        with self._lock:
            row = self._conn.execute(
                """
                SELECT * FROM video_tasks
                WHERE (video_path=? OR source_input=?)
                  AND status NOT IN ('failed', 'cancelled')
                ORDER BY id DESC LIMIT 1
                """,
                (video_path, video_path),
            ).fetchone()
            return self._row_to_video_task(row) if row else None

    def list_video_tasks(self, limit: int = 200) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM video_tasks ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
            return [self._row_to_video_task(r) for r in rows]

    def get_video_task(self, task_id: int, include_segments: bool = False) -> Optional[dict[str, Any]]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM video_tasks WHERE id=?", (task_id,)).fetchone()
            if not row:
                return None
            return self._row_to_video_task(row, include_segments=include_segments)

    def get_next_queued_task(self) -> Optional[dict[str, Any]]:
        with self._lock:
            row = self._conn.execute(
                """
                SELECT * FROM video_tasks
                WHERE status IN ('queued', 'paused_for_realtime')
                ORDER BY id ASC LIMIT 1
                """
            ).fetchone()
            return self._row_to_video_task(row, include_segments=True, include_checkpoint=True) if row else None

    def update_video_task(
        self,
        task_id: int,
        *,
        status: Optional[str] = None,
        stage_message: Optional[str] = None,
        progress: Optional[float] = None,
        video_path: Optional[str] = None,
        title: Optional[str] = None,
        checkpoint: Optional[dict[str, Any]] = None,
        output_files: Optional[list[str]] = None,
        segments: Optional[list[dict[str, Any]]] = None,
        error_message: Optional[str] = None,
        clear_error: bool = False,
    ) -> Optional[dict[str, Any]]:
        with self._lock:
            fields: list[str] = []
            params: list[Any] = []
            if status is not None:
                fields.append("status=?")
                params.append(status)
            if stage_message is not None:
                fields.append("stage_message=?")
                params.append(stage_message)
            if progress is not None:
                fields.append("progress=?")
                params.append(round(float(progress), 4))
            if video_path is not None:
                fields.append("video_path=?")
                params.append(video_path)
            if title is not None:
                fields.append("title=?")
                params.append(title)
            if checkpoint is not None:
                fields.append("checkpoint_json=?")
                params.append(json.dumps(checkpoint, ensure_ascii=False))
            if output_files is not None:
                fields.append("output_files_json=?")
                params.append(json.dumps(output_files, ensure_ascii=False))
            if segments is not None:
                fields.append("segments_json=?")
                params.append(json.dumps(segments, ensure_ascii=False))
            if error_message is not None:
                fields.append("error_message=?")
                params.append(error_message)
            elif clear_error:
                fields.append("error_message=NULL")

            fields.append("updated_at=?")
            params.append(utc_now_iso())
            params.append(task_id)

            self._conn.execute(f"UPDATE video_tasks SET {', '.join(fields)} WHERE id=?", params)
            self._conn.commit()
            return self.get_video_task(task_id)

    def delete_video_task(self, task_id: int) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM video_tasks WHERE id=?", (task_id,))
            self._conn.commit()
            return cur.rowcount > 0

    @staticmethod
    def _row_to_video_task(
        row: sqlite3.Row,
        include_segments: bool = False,
        include_checkpoint: bool = False,
    ) -> dict[str, Any]:
        segs = json.loads(row["segments_json"] or "[]")
        item: dict[str, Any] = {
            "id": row["id"],
            "source_type": row["source_type"],
            "source_input": row["source_input"],
            "video_path": row["video_path"],
            "title": row["title"],
            "status": row["status"],
            "stage_message": row["stage_message"],
            "progress": row["progress"],
            "options": json.loads(row["options_json"] or "{}"),
            "output_files": json.loads(row["output_files_json"] or "[]"),
            "segment_count": len(segs),
            "error_message": row["error_message"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
        if include_segments:
            item["segments"] = segs
        if include_checkpoint:
            item["checkpoint"] = json.loads(row["checkpoint_json"] or "{}")
        return item

    # ==================== Watch Folders ====================
    def list_watch_folders(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM watch_folders ORDER BY id DESC").fetchall()
            return [self._row_to_watch_folder(r) for r in rows]

    def get_watch_folder(self, folder_id: int) -> Optional[dict[str, Any]]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM watch_folders WHERE id=?", (folder_id,)).fetchone()
            return self._row_to_watch_folder(row) if row else None

    def create_watch_folder(
        self, folder_path: str, enabled: bool, recursive: bool, options: dict[str, Any]
    ) -> dict[str, Any]:
        with self._lock:
            now = utc_now_iso()
            norm = str(Path(folder_path).resolve())
            cur = self._conn.execute(
                """
                INSERT INTO watch_folders(folder_path, enabled, recursive, options_json, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (norm, int(enabled), int(recursive), json.dumps(options, ensure_ascii=False), now),
            )
            self._conn.commit()
            return self.get_watch_folder(int(cur.lastrowid))  # type: ignore[return-value]

    def update_watch_folder(
        self,
        folder_id: int,
        *,
        enabled: Optional[bool] = None,
        recursive: Optional[bool] = None,
        options: Optional[dict[str, Any]] = None,
        last_scan_at: Optional[str] = None,
    ) -> Optional[dict[str, Any]]:
        with self._lock:
            fields: list[str] = []
            params: list[Any] = []
            if enabled is not None:
                fields.append("enabled=?")
                params.append(int(enabled))
            if recursive is not None:
                fields.append("recursive=?")
                params.append(int(recursive))
            if options is not None:
                fields.append("options_json=?")
                params.append(json.dumps(options, ensure_ascii=False))
            if last_scan_at is not None:
                fields.append("last_scan_at=?")
                params.append(last_scan_at)
            if not fields:
                return self.get_watch_folder(folder_id)
            params.append(folder_id)
            self._conn.execute(f"UPDATE watch_folders SET {', '.join(fields)} WHERE id=?", params)
            self._conn.commit()
            return self.get_watch_folder(folder_id)

    def delete_watch_folder(self, folder_id: int) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM watch_folders WHERE id=?", (folder_id,))
            self._conn.commit()
            return cur.rowcount > 0

    @staticmethod
    def _row_to_watch_folder(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "folder_path": row["folder_path"],
            "enabled": bool(row["enabled"]),
            "recursive": bool(row["recursive"]),
            "options": json.loads(row["options_json"] or "{}"),
            "last_scan_at": row["last_scan_at"],
            "created_at": row["created_at"],
        }

    # ==================== Prompt Templates ====================
    def _seed_builtin_prompt_templates(self, cur: sqlite3.Cursor) -> None:
        now = utc_now_iso()
        for tpl in DEFAULT_PROMPT_TEMPLATES:
            cur.execute(
                """
                INSERT INTO prompt_templates(slug, name, category, description, recommended_fmt, content, is_builtin, sort_order, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?, ?)
                ON CONFLICT(slug) DO UPDATE SET
                    name=excluded.name,
                    category=excluded.category,
                    description=excluded.description,
                    recommended_fmt=excluded.recommended_fmt,
                    content=excluded.content,
                    is_builtin=1,
                    sort_order=excluded.sort_order,
                    updated_at=excluded.updated_at
                """,
                (
                    tpl["slug"],
                    tpl["name"],
                    tpl["category"],
                    tpl["description"],
                    tpl["recommended_fmt"],
                    tpl["content"],
                    tpl["sort_order"],
                    now,
                    now,
                ),
            )

    def list_prompt_templates(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM prompt_templates ORDER BY sort_order ASC, id ASC"
            ).fetchall()
            return [self._row_to_prompt_template(r) for r in rows]

    def get_prompt_template(self, template_id: int) -> Optional[dict[str, Any]]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM prompt_templates WHERE id=?", (template_id,)
            ).fetchone()
            return self._row_to_prompt_template(row) if row else None

    def create_prompt_template(
        self,
        name: str,
        category: str,
        description: str,
        recommended_fmt: str,
        content: str,
    ) -> dict[str, Any]:
        with self._lock:
            now = utc_now_iso()
            cur = self._conn.execute(
                """
                INSERT INTO prompt_templates(slug, name, category, description, recommended_fmt, content, is_builtin, sort_order, created_at, updated_at)
                VALUES (NULL, ?, ?, ?, ?, ?, 0, 200, ?, ?)
                """,
                (name, category, description, recommended_fmt, content, now, now),
            )
            self._conn.commit()
            return self.get_prompt_template(int(cur.lastrowid))  # type: ignore[return-value]

    def update_prompt_template(
        self,
        template_id: int,
        name: str,
        category: str,
        description: str,
        recommended_fmt: str,
        content: str,
    ) -> Optional[dict[str, Any]]:
        with self._lock:
            now = utc_now_iso()
            cur = self._conn.execute(
                """
                UPDATE prompt_templates
                SET name=?, category=?, description=?, recommended_fmt=?, content=?, updated_at=?
                WHERE id=?
                """,
                (name, category, description, recommended_fmt, content, now, template_id),
            )
            self._conn.commit()
            if cur.rowcount == 0:
                return None
            return self.get_prompt_template(template_id)

    def delete_prompt_template(self, template_id: int) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM prompt_templates WHERE id=?", (template_id,))
            self._conn.commit()
            return cur.rowcount > 0

    def reset_builtin_prompt_templates(self) -> list[dict[str, Any]]:
        with self._lock:
            cur = self._conn.cursor()
            self._seed_builtin_prompt_templates(cur)
            self._conn.commit()
            return self.list_prompt_templates()

    @staticmethod
    def _row_to_prompt_template(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "slug": row["slug"],
            "name": row["name"],
            "category": row["category"],
            "description": row["description"],
            "recommended_fmt": row["recommended_fmt"],
            "content": row["content"],
            "is_builtin": bool(row["is_builtin"]),
            "sort_order": row["sort_order"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
