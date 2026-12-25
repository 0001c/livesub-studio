from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles

from .api import routes_prompts, routes_realtime, routes_sessions, routes_settings, routes_tasks, routes_watcher
from .api.ws_manager import WebSocketHub
from .asr.registry import ASRRegistry
from .config import DB_PATH, ensure_dirs, find_static_dir, setup_cuda_dll_paths
from .db import Database
from .realtime.engine import RealtimeEngine
from .video.scheduler import VideoTaskScheduler
from .video.watcher import DirectoryWatcherManager

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("livesub")


def create_app(db_path: Optional[Path] = None, start_workers: bool = True) -> FastAPI:
    setup_cuda_dll_paths()
    ensure_dirs()

    db = Database(db_path=db_path or DB_PATH)
    asr_registry = ASRRegistry()
    ws_hub = WebSocketHub()
    scheduler = VideoTaskScheduler(db=db, asr_registry=asr_registry, ws_hub=ws_hub)
    realtime = RealtimeEngine(
        db=db,
        asr_registry=asr_registry,
        ws_hub=ws_hub,
        on_realtime_state_change=scheduler.set_realtime_active,
    )
    watcher = DirectoryWatcherManager(
        db=db,
        on_new_task=lambda task: (
            ws_hub.broadcast_threadsafe("video_task_update", task),
            scheduler.notify(),
        ),
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        loop = asyncio.get_running_loop()
        ws_hub.set_loop(loop)
        realtime.set_loop(loop)
        if start_workers:
            scheduler.start()
            watcher.start()
        try:
            yield
        finally:
            realtime.stop()
            watcher.stop()
            scheduler.stop()
            db.close()

    app = FastAPI(title="LiveSub Studio", version="0.1.0", lifespan=lifespan)
    app.state.db = db
    app.state.asr_registry = asr_registry
    app.state.ws_hub = ws_hub
    app.state.scheduler = scheduler
    app.state.realtime = realtime
    app.state.watcher = watcher

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(routes_settings.router)
    app.include_router(routes_prompts.router)
    app.include_router(routes_realtime.router)
    app.include_router(routes_sessions.router)
    app.include_router(routes_tasks.router)
    app.include_router(routes_watcher.router)

    static_dir = find_static_dir()
    assets_dir = static_dir / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    async def serve_spa(full_path: str):
        if full_path.startswith("api/"):
            return HTMLResponse("Not Found", status_code=404)
        sdir = find_static_dir()
        candidate = sdir / full_path
        if full_path and candidate.exists() and candidate.is_file():
            return FileResponse(str(candidate))
        index_html = sdir / "index.html"
        if index_html.exists():
            return FileResponse(str(index_html))
        return HTMLResponse(
            "<h2>LiveSub Studio API Running</h2><p>Web Console 尚未构建，请运行 <code>pnpm build</code>。</p>",
            status_code=200,
        )

    return app


app = create_app()


def run_server(host: str = "127.0.0.1", port: int = 18923) -> None:
    import uvicorn

    uvicorn.run(app, host=host, port=port, log_level="info")


if __name__ == "__main__":
    run_server()
