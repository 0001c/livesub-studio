from __future__ import annotations

import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse, PlainTextResponse

from ..models import AgentExportRequest, SessionArtifactOut, SessionSegmentOut, SessionSummaryOut
from ..video.formats import render_ass, render_markdown, render_srt, render_txt

router = APIRouter(prefix="/api/sessions", tags=["sessions"])

_TEXT_EXTENSIONS = {
    ".md",
    ".markdown",
    ".txt",
    ".json",
    ".yaml",
    ".yml",
    ".csv",
    ".tsv",
    ".srt",
    ".ass",
    ".vtt",
    ".html",
    ".htm",
    ".xml",
    ".py",
    ".js",
    ".ts",
    ".sql",
    ".log",
    ".ini",
    ".toml",
    ".sh",
    ".ps1",
}


def _session_artifact_dir(request: Request, session_id: int) -> Path:
    base = Path(request.app.state.db.db_path).resolve().parent / "artifacts"
    return (base / f"session_{session_id}").resolve()


def _resolve_artifact_file(session_dir: Path, rel_name: str) -> Path:
    cleaned = rel_name.strip().replace("\\", "/")
    if not cleaned or cleaned.startswith("/") or ".." in Path(cleaned).parts:
        raise HTTPException(status_code=400, detail="非法的文件路径")
    candidate = (session_dir / cleaned).resolve()
    try:
        candidate.relative_to(session_dir)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="文件路径越界") from exc
    return candidate


def _list_session_artifacts(session_dir: Path) -> list[dict]:
    if not session_dir.exists() or not session_dir.is_dir():
        return []
    items: list[dict] = []
    for p in session_dir.rglob("*"):
        if not p.is_file():
            continue
        rel = p.relative_to(session_dir).as_posix()
        if any(part.startswith(".") for part in Path(rel).parts):
            continue
        try:
            st = p.stat()
        except OSError:
            continue
        ext = p.suffix.lower()
        updated = datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).astimezone().isoformat(timespec="seconds")
        items.append(
            {
                "name": rel,
                "path": str(p.resolve()),
                "size_bytes": int(st.st_size),
                "ext": ext,
                "updated_at": updated,
                "is_text": ext in _TEXT_EXTENSIONS or ext == "",
                "_mtime": st.st_mtime,
            }
        )
    items.sort(key=lambda x: x["_mtime"], reverse=True)
    for item in items:
        item.pop("_mtime", None)
    return items


def _make_export_filename(session: dict, fmt: str, mode: str, suffix: str = "") -> str:
    safe_app = "".join(c if c.isalnum() or c in "-_" else "_" for c in (session["app_name"] or "session"))[:40]
    extra = f"_{suffix}" if suffix else ""
    return f"{safe_app}_session_{session['id']}_{mode}{extra}.{fmt}"


@router.get("", response_model=list[SessionSummaryOut])
def list_sessions(
    request: Request,
    q: str = Query(default="", description="Search app name or subtitle text"),
    limit: int = Query(default=100, ge=1, le=500),
) -> list[SessionSummaryOut]:
    rows = request.app.state.db.list_realtime_sessions(query=q, limit=limit)
    out: list[SessionSummaryOut] = []
    for r in rows:
        art_dir = _session_artifact_dir(request, r["id"])
        r["artifact_count"] = len(_list_session_artifacts(art_dir))
        out.append(SessionSummaryOut(**r))
    return out


@router.get("/{session_id}")
def get_session_detail(session_id: int, request: Request) -> dict:
    db = request.app.state.db
    session = db.get_realtime_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="会话不存在")
    segments = db.get_realtime_segments(session_id)
    art_dir = _session_artifact_dir(request, session_id)
    artifacts = _list_session_artifacts(art_dir)
    session["artifact_count"] = len(artifacts)
    return {
        "session": session,
        "segments": [SessionSegmentOut(**s).model_dump() for s in segments],
        "artifact_dir": str(art_dir),
        "artifacts": [SessionArtifactOut(**a).model_dump() for a in artifacts],
    }


@router.get("/{session_id}/artifacts")
def list_session_artifacts(session_id: int, request: Request) -> dict:
    db = request.app.state.db
    if not db.get_realtime_session(session_id):
        raise HTTPException(status_code=404, detail="会话不存在")
    art_dir = _session_artifact_dir(request, session_id)
    artifacts = _list_session_artifacts(art_dir)
    return {
        "artifact_dir": str(art_dir),
        "artifacts": [SessionArtifactOut(**a).model_dump() for a in artifacts],
    }


@router.get("/{session_id}/artifacts/content")
def get_session_artifact_content(
    session_id: int,
    request: Request,
    name: str = Query(..., min_length=1),
) -> dict:
    db = request.app.state.db
    if not db.get_realtime_session(session_id):
        raise HTTPException(status_code=404, detail="会话不存在")
    art_dir = _session_artifact_dir(request, session_id)
    target = _resolve_artifact_file(art_dir, name)
    if not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail="产物文件不存在")
    size = target.stat().st_size
    max_preview_bytes = 2 * 1024 * 1024
    raw = target.read_bytes()[:max_preview_bytes]
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("utf-8", errors="replace")
    return {
        "name": target.relative_to(art_dir).as_posix(),
        "path": str(target),
        "size_bytes": size,
        "truncated": size > max_preview_bytes,
        "content": text,
    }


@router.get("/{session_id}/artifacts/download")
def download_session_artifact(
    session_id: int,
    request: Request,
    name: str = Query(..., min_length=1),
) -> FileResponse:
    db = request.app.state.db
    if not db.get_realtime_session(session_id):
        raise HTTPException(status_code=404, detail="会话不存在")
    art_dir = _session_artifact_dir(request, session_id)
    target = _resolve_artifact_file(art_dir, name)
    if not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail="产物文件不存在")
    return FileResponse(str(target), filename=target.name)


@router.delete("/{session_id}/artifacts")
def delete_session_artifact(
    session_id: int,
    request: Request,
    name: str = Query(..., min_length=1),
) -> dict[str, bool]:
    db = request.app.state.db
    if not db.get_realtime_session(session_id):
        raise HTTPException(status_code=404, detail="会话不存在")
    art_dir = _session_artifact_dir(request, session_id)
    target = _resolve_artifact_file(art_dir, name)
    if not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail="产物文件不存在")
    target.unlink()
    return {"ok": True}


@router.post("/{session_id}/artifacts/open-dir")
def open_session_artifact_dir(session_id: int, request: Request) -> dict:
    db = request.app.state.db
    if not db.get_realtime_session(session_id):
        raise HTTPException(status_code=404, detail="会话不存在")
    art_dir = _session_artifact_dir(request, session_id)
    art_dir.mkdir(parents=True, exist_ok=True)
    opened = False
    try:
        if sys.platform == "win32":
            os.startfile(str(art_dir))  # type: ignore[attr-defined]
            opened = True
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(art_dir)])
            opened = True
        else:
            subprocess.Popen(["xdg-open", str(art_dir)])
            opened = True
    except Exception:
        opened = False
    return {"ok": True, "opened": opened, "artifact_dir": str(art_dir)}


@router.get("/{session_id}/export")
def export_session(
    session_id: int,
    request: Request,
    fmt: str = Query(default="srt", pattern="^(srt|ass|txt|md)$"),
    mode: str = Query(default="bilingual", pattern="^(bilingual|translated|original)$"),
    timestamp: str = Query(default="relative", pattern="^(relative|wall|none)$"),
) -> PlainTextResponse:
    db = request.app.state.db
    session = db.get_realtime_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="会话不存在")
    segments = db.get_realtime_segments(session_id)

    if fmt == "srt":
        content = render_srt(segments, mode=mode, time_unit="ms")
        media_type = "text/plain; charset=utf-8"
    elif fmt == "ass":
        content = render_ass(segments, title=session["app_name"], mode=mode, time_unit="ms")
        media_type = "text/plain; charset=utf-8"
    elif fmt == "txt":
        content = render_txt(segments, mode=mode, timestamp_mode=timestamp)
        media_type = "text/plain; charset=utf-8"
    else:
        content = render_markdown(session, segments, mode=mode, timestamp_mode=timestamp)
        media_type = "text/markdown; charset=utf-8"

    filename = _make_export_filename(session, fmt, mode)
    headers = {
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}",
        "X-Export-Filename": quote(filename),
    }
    return PlainTextResponse(content=content, media_type=media_type, headers=headers)


@router.post("/{session_id}/export-agent")
def export_session_for_agent(
    session_id: int,
    body: AgentExportRequest,
    request: Request,
) -> PlainTextResponse:
    db = request.app.state.db
    session = db.get_realtime_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="会话不存在")
    segments = db.get_realtime_segments(session_id)

    if body.fmt == "txt":
        transcript_body = render_txt(segments, mode=body.mode, timestamp_mode=body.timestamp)
        header = (
            "================ AGENT PROMPT ================\n"
            + body.prompt_text.strip()
            + "\n==============================================\n\n"
            + "================ TRANSCRIPT ==================\n"
        )
        content = header + transcript_body
        media_type = "text/plain; charset=utf-8"
    else:
        transcript_body = render_markdown(session, segments, mode=body.mode, timestamp_mode=body.timestamp)
        tpl_title = f"（{body.template_name.strip()}）" if body.template_name.strip() else ""
        header = (
            f"## Agent 处理指令{tpl_title}\n\n"
            f"{body.prompt_text.strip()}\n\n"
            "---\n\n"
            "## 原始实时字幕记录\n\n"
        )
        content = header + transcript_body
        media_type = "text/markdown; charset=utf-8"

    filename = _make_export_filename(session, body.fmt, body.mode, suffix="agent")
    headers = {
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}",
        "X-Export-Filename": quote(filename),
    }
    return PlainTextResponse(content=content, media_type=media_type, headers=headers)


@router.delete("/empty")
def delete_empty_sessions(request: Request) -> dict:
    db = request.app.state.db
    deleted_count = 0
    for sid in db.list_empty_realtime_session_ids():
        art_dir = _session_artifact_dir(request, sid)
        if _list_session_artifacts(art_dir):
            continue
        if db.delete_realtime_session(sid):
            deleted_count += 1
    return {"ok": True, "deleted_count": deleted_count}


@router.delete("/{session_id}")
def delete_session(session_id: int, request: Request) -> dict:
    ok = request.app.state.db.delete_realtime_session(session_id)
    if not ok:
        raise HTTPException(status_code=404, detail="会话不存在")
    return {"ok": True}
