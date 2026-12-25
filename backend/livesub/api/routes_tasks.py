from __future__ import annotations

import json
import shutil
from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse

from ..config import DATA_DIR
from ..models import (
    LocalPathsTaskRequest,
    UrlTaskRequest,
    VideoSegmentsUpdateRequest,
    VideoTaskOptions,
    VideoTaskOut,
)
from ..video.watcher import has_existing_subtitle, is_media_file

router = APIRouter(prefix="/api/tasks", tags=["video-tasks"])


@router.get("", response_model=list[VideoTaskOut])
def list_tasks(request: Request) -> list[VideoTaskOut]:
    return [VideoTaskOut(**t) for t in request.app.state.db.list_video_tasks()]


@router.get("/{task_id}")
def get_task_detail(task_id: int, request: Request) -> dict:
    task = request.app.state.db.get_video_task(task_id, include_segments=True)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    return task


@router.post("/local", response_model=list[VideoTaskOut])
def submit_local_paths(body: LocalPathsTaskRequest, request: Request) -> list[VideoTaskOut]:
    db = request.app.state.db
    scheduler = request.app.state.scheduler
    ws_hub = request.app.state.ws_hub
    opts = body.options.model_dump()

    media_files: list[Path] = []
    for raw in body.paths:
        p = Path(raw.strip().strip('"'))
        if not p.exists():
            continue
        if p.is_file() and is_media_file(p):
            media_files.append(p)
        elif p.is_dir():
            pattern = "**/*" if body.recursive else "*"
            for child in sorted(p.glob(pattern)):
                if is_media_file(child):
                    media_files.append(child)

    if not media_files:
        raise HTTPException(status_code=400, detail="未在指定路径中找到可处理的视频或音频文件")

    created: list[dict] = []
    for media in media_files:
        if opts.get("skip_existing") and has_existing_subtitle(media):
            continue
        resolved = str(media.resolve())
        task = db.create_video_task(
            source_type="local",
            source_input=resolved,
            video_path=resolved,
            title=media.name,
            options=opts,
        )
        created.append(task)
        ws_hub.broadcast_threadsafe("video_task_update", task)

    scheduler.notify()
    return [VideoTaskOut(**t) for t in created]


@router.post("/upload", response_model=list[VideoTaskOut])
async def upload_media_files(
    request: Request,
    files: list[UploadFile] = File(...),
    options_json: str = Form(default="{}"),
) -> list[VideoTaskOut]:
    db = request.app.state.db
    scheduler = request.app.state.scheduler
    ws_hub = request.app.state.ws_hub

    try:
        opts = VideoTaskOptions(**json.loads(options_json or "{}")).model_dump()
    except Exception:
        opts = VideoTaskOptions().model_dump()

    upload_dir = DATA_DIR / "uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)

    created: list[dict] = []
    for uf in files:
        fname = Path(uf.filename or "upload.mp4").name
        target = upload_dir / fname
        counter = 1
        while target.exists():
            target = upload_dir / f"{Path(fname).stem}_{counter}{Path(fname).suffix}"
            counter += 1
        with target.open("wb") as out:
            shutil.copyfileobj(uf.file, out)
        resolved = str(target.resolve())
        task = db.create_video_task(
            source_type="local",
            source_input=resolved,
            video_path=resolved,
            title=fname,
            options=opts,
        )
        created.append(task)
        ws_hub.broadcast_threadsafe("video_task_update", task)

    scheduler.notify()
    return [VideoTaskOut(**t) for t in created]


@router.post("/url", response_model=VideoTaskOut)
def submit_url_task(body: UrlTaskRequest, request: Request) -> VideoTaskOut:
    url = body.url.strip()
    if not url.startswith(("http://", "https://")):
        raise HTTPException(status_code=400, detail="请输入有效的 http/https 视频链接")

    db = request.app.state.db
    scheduler = request.app.state.scheduler
    ws_hub = request.app.state.ws_hub

    task = db.create_video_task(
        source_type="url",
        source_input=url,
        video_path=None,
        title=url[:80],
        options=body.options.model_dump(),
    )
    ws_hub.broadcast_threadsafe("video_task_update", task)
    scheduler.notify()
    return VideoTaskOut(**task)


@router.post("/{task_id}/pause", response_model=VideoTaskOut)
def pause_task(task_id: int, request: Request) -> VideoTaskOut:
    task = request.app.state.scheduler.pause_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    return VideoTaskOut(**task)


@router.post("/{task_id}/resume", response_model=VideoTaskOut)
def resume_task(task_id: int, request: Request) -> VideoTaskOut:
    task = request.app.state.scheduler.resume_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    return VideoTaskOut(**task)


@router.post("/{task_id}/retry", response_model=VideoTaskOut)
def retry_task(task_id: int, request: Request) -> VideoTaskOut:
    task = request.app.state.scheduler.retry_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    return VideoTaskOut(**task)


@router.post("/{task_id}/cancel", response_model=VideoTaskOut)
def cancel_task(task_id: int, request: Request) -> VideoTaskOut:
    task = request.app.state.scheduler.cancel_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    return VideoTaskOut(**task)


@router.put("/{task_id}/segments")
def update_task_segments(task_id: int, body: VideoSegmentsUpdateRequest, request: Request) -> dict:
    db = request.app.state.db
    scheduler = request.app.state.scheduler
    task = db.get_video_task(task_id, include_segments=True)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")

    segs = [s.model_dump() for s in body.segments]
    output_files = list(task.get("output_files") or [])

    if body.reexport and task.get("video_path") and Path(task["video_path"]).exists():
        opts = dict(task.get("options") or {})
        if body.mux_soft_sub:
            opts["mux_soft_sub"] = True
        if body.burn_hard_sub:
            opts["burn_hard_sub"] = True
        try:
            output_files = scheduler.export_outputs(
                video_path=task["video_path"],
                title=task["title"],
                segments=segs,
                options=opts,
            )
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"重新导出/封装失败: {exc}") from exc

    updated = db.update_video_task(
        task_id,
        segments=segs,
        output_files=output_files,
        stage_message=f"已校对保存，共 {len(segs)} 条字幕",
    )
    if updated:
        request.app.state.ws_hub.broadcast_threadsafe("video_task_update", updated)
    return db.get_video_task(task_id, include_segments=True) or {}


@router.get("/{task_id}/download")
def download_task_output(task_id: int, file_index: int, request: Request) -> FileResponse:
    task = request.app.state.db.get_video_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    files = task.get("output_files") or []
    if file_index < 0 or file_index >= len(files):
        raise HTTPException(status_code=404, detail="输出文件不存在")
    target = Path(files[file_index])
    if not target.exists():
        raise HTTPException(status_code=404, detail="磁盘上已找不到该文件")
    return FileResponse(path=str(target), filename=target.name)


@router.delete("/{task_id}")
def delete_task(task_id: int, request: Request) -> dict:
    request.app.state.scheduler.cancel_task(task_id)
    ok = request.app.state.db.delete_video_task(task_id)
    if not ok:
        raise HTTPException(status_code=404, detail="任务不存在")
    return {"ok": True}
