from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request

from ..config import find_wasapi_helper, setup_cuda_dll_paths
from ..db import _deep_merge
from ..models import GlossaryCreate, GlossaryOut, LLMTestRequest, OverlayPreviewRequest
from ..translate.openai_client import OpenAICompatibleTranslator

router = APIRouter(prefix="/api", tags=["settings"])


@router.get("/health")
def health(request: Request) -> dict[str, Any]:
    setup_cuda_dll_paths()
    cuda_devices = 0
    try:
        import ctranslate2

        cuda_devices = ctranslate2.get_cuda_device_count()
    except Exception:
        cuda_devices = 0
    return {
        "ok": True,
        "app": "livesub-studio",
        "cuda_devices": cuda_devices,
        "wasapi_helper_ready": find_wasapi_helper().exists(),
        "realtime_running": request.app.state.realtime.is_running,
    }


@router.get("/settings")
def get_settings(request: Request) -> dict[str, Any]:
    return request.app.state.db.get_settings()


@router.patch("/settings")
def patch_settings(patch: dict[str, Any], request: Request) -> dict[str, Any]:
    merged = request.app.state.db.update_settings(patch)
    # Broadcast overlay style updates immediately to the floating subtitle bar
    if "overlay" in patch or "realtime" in patch:
        request.app.state.ws_hub.broadcast_threadsafe(
            "settings_updated",
            {"overlay": merged.get("overlay", {}), "realtime": merged.get("realtime", {})},
        )
    return merged


@router.post("/settings/overlay-preview")
def preview_overlay(body: OverlayPreviewRequest, request: Request) -> dict[str, Any]:
    saved_overlay = request.app.state.db.get_settings().get("overlay", {})
    if body.active:
        effective = _deep_merge(saved_overlay, body.overlay)
    else:
        effective = saved_overlay
    request.app.state.ws_hub.broadcast_threadsafe(
        "overlay_preview",
        {
            "active": body.active,
            "overlay": effective,
            "force_hidden_bg": bool(body.force_hidden_bg) if body.active else False,
        },
    )
    return {"ok": True, "active": body.active, "overlay": effective}


@router.get("/asr/providers")
def list_asr_providers(request: Request) -> list[dict[str, Any]]:
    return request.app.state.asr_registry.list_providers()


@router.post("/translation/test")
async def test_llm_connection(body: LLMTestRequest) -> dict[str, Any]:
    client = OpenAICompatibleTranslator()
    try:
        return await client.test_connection(
            base_url=body.base_url,
            api_key=body.api_key,
            model=body.model,
            timeout_sec=body.timeout_sec,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"接口连接测试失败: {exc}") from exc


@router.get("/glossaries", response_model=list[GlossaryOut])
def list_glossaries(request: Request) -> list[GlossaryOut]:
    return [GlossaryOut(**g) for g in request.app.state.db.list_glossaries()]


@router.post("/glossaries", response_model=GlossaryOut)
def create_glossary(body: GlossaryCreate, request: Request) -> GlossaryOut:
    g = request.app.state.db.create_glossary(
        name=body.name,
        description=body.description,
        style_prompt=body.style_prompt,
        terms=[t.model_dump() for t in body.terms],
    )
    return GlossaryOut(**g)


@router.put("/glossaries/{glossary_id}", response_model=GlossaryOut)
def update_glossary(glossary_id: int, body: GlossaryCreate, request: Request) -> GlossaryOut:
    g = request.app.state.db.update_glossary(
        glossary_id=glossary_id,
        name=body.name,
        description=body.description,
        style_prompt=body.style_prompt,
        terms=[t.model_dump() for t in body.terms],
    )
    if not g:
        raise HTTPException(status_code=404, detail="术语表不存在")
    return GlossaryOut(**g)


@router.delete("/glossaries/{glossary_id}")
def delete_glossary(glossary_id: int, request: Request) -> dict[str, bool]:
    ok = request.app.state.db.delete_glossary(glossary_id)
    if not ok:
        raise HTTPException(status_code=404, detail="术语表不存在")
    return {"ok": True}
