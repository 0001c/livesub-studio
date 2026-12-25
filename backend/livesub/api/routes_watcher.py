from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException, Request

from ..models import WatchFolderCreate, WatchFolderOut, WatchFolderUpdate

router = APIRouter(prefix="/api/watch-folders", tags=["watch-folders"])


@router.get("", response_model=list[WatchFolderOut])
def list_watch_folders(request: Request) -> list[WatchFolderOut]:
    return [WatchFolderOut(**f) for f in request.app.state.db.list_watch_folders()]


@router.post("", response_model=WatchFolderOut)
def create_watch_folder(body: WatchFolderCreate, request: Request) -> WatchFolderOut:
    p = Path(body.folder_path.strip().strip('"'))
    if not p.exists() or not p.is_dir():
        raise HTTPException(status_code=400, detail=f"目录不存在或不是有效文件夹: {body.folder_path}")
    try:
        folder = request.app.state.db.create_watch_folder(
            folder_path=str(p.resolve()),
            enabled=body.enabled,
            recursive=body.recursive,
            options=body.options.model_dump(),
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"添加监控目录失败（可能已存在）: {exc}") from exc

    request.app.state.watcher.reload()
    return WatchFolderOut(**folder)


@router.patch("/{folder_id}", response_model=WatchFolderOut)
def update_watch_folder(folder_id: int, body: WatchFolderUpdate, request: Request) -> WatchFolderOut:
    updated = request.app.state.db.update_watch_folder(
        folder_id,
        enabled=body.enabled,
        recursive=body.recursive,
        options=body.options.model_dump() if body.options is not None else None,
    )
    if not updated:
        raise HTTPException(status_code=404, detail="监控目录不存在")
    request.app.state.watcher.reload()
    return WatchFolderOut(**updated)


@router.post("/{folder_id}/scan")
def scan_watch_folder(folder_id: int, request: Request) -> dict:
    created = request.app.state.watcher.scan_folder(folder_id)
    if created:
        request.app.state.scheduler.notify()
    return {"enqueued": len(created), "task_ids": [t["id"] for t in created]}


@router.delete("/{folder_id}")
def delete_watch_folder(folder_id: int, request: Request) -> dict:
    ok = request.app.state.db.delete_watch_folder(folder_id)
    if not ok:
        raise HTTPException(status_code=404, detail="监控目录不存在")
    request.app.state.watcher.reload()
    return {"ok": True}
