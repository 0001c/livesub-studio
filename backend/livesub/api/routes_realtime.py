from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, WebSocket, WebSocketDisconnect

from ..audio.process_capture import get_window_info_at_point, list_capturable_apps
from ..models import AudioAppInfo, RealtimeStartRequest, RealtimeStatusResponse

router = APIRouter(prefix="/api/realtime", tags=["realtime"])


@router.get("/apps", response_model=list[AudioAppInfo])
def get_apps() -> list[AudioAppInfo]:
    return list_capturable_apps()


@router.get("/window-at-point", response_model=AudioAppInfo | None)
def window_at_point(x: int, y: int) -> AudioAppInfo | None:
    return get_window_info_at_point(x, y)


@router.get("/status", response_model=RealtimeStatusResponse)
def get_status(request: Request) -> RealtimeStatusResponse:
    return RealtimeStatusResponse(**request.app.state.realtime.status())


@router.post("/start", response_model=RealtimeStatusResponse)
def start_realtime(body: RealtimeStartRequest, request: Request) -> RealtimeStatusResponse:
    try:
        st = request.app.state.realtime.start(
            mode=body.mode,
            pid=body.pid,
            app_name=body.app_name,
            source_language=body.source_language,
            target_language=body.target_language,
            record_audio=body.record_audio,
            glossary_id=body.glossary_id,
        )
        return RealtimeStatusResponse(**st)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/stop", response_model=RealtimeStatusResponse)
def stop_realtime(request: Request) -> RealtimeStatusResponse:
    st = request.app.state.realtime.stop()
    return RealtimeStatusResponse(**st)


@router.websocket("/ws")
async def realtime_ws(websocket: WebSocket) -> None:
    hub = websocket.app.state.ws_hub
    await hub.connect(websocket)
    try:
        # Send initial status snapshot on connect
        await websocket.send_json({"type": "realtime_status", "data": websocket.app.state.realtime.status()})
        while True:
            # Keepalive / accept client pings
            msg = await websocket.receive_text()
            if msg == "ping":
                await websocket.send_text("pong")
    except WebSocketDisconnect:
        hub.disconnect(websocket)
    except Exception:
        hub.disconnect(websocket)
