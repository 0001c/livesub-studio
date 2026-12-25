from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from ..models import PromptTemplateCreate, PromptTemplateOut

router = APIRouter(prefix="/api/prompt-templates", tags=["prompt-templates"])


@router.get("", response_model=list[PromptTemplateOut])
def list_prompt_templates(request: Request) -> list[PromptTemplateOut]:
    rows = request.app.state.db.list_prompt_templates()
    return [PromptTemplateOut(**r) for r in rows]


@router.post("", response_model=PromptTemplateOut)
def create_prompt_template(body: PromptTemplateCreate, request: Request) -> PromptTemplateOut:
    created = request.app.state.db.create_prompt_template(
        name=body.name.strip(),
        category=body.category.strip() or "通用",
        description=body.description.strip(),
        recommended_fmt=body.recommended_fmt,
        content=body.content,
    )
    return PromptTemplateOut(**created)


@router.put("/{template_id}", response_model=PromptTemplateOut)
def update_prompt_template(
    template_id: int, body: PromptTemplateCreate, request: Request
) -> PromptTemplateOut:
    updated = request.app.state.db.update_prompt_template(
        template_id=template_id,
        name=body.name.strip(),
        category=body.category.strip() or "通用",
        description=body.description.strip(),
        recommended_fmt=body.recommended_fmt,
        content=body.content,
    )
    if not updated:
        raise HTTPException(status_code=404, detail="提示词模板不存在")
    return PromptTemplateOut(**updated)


@router.delete("/{template_id}")
def delete_prompt_template(template_id: int, request: Request) -> dict[str, bool]:
    ok = request.app.state.db.delete_prompt_template(template_id)
    if not ok:
        raise HTTPException(status_code=404, detail="提示词模板不存在")
    return {"ok": True}


@router.post("/reset", response_model=list[PromptTemplateOut])
def reset_builtin_prompt_templates(request: Request) -> list[PromptTemplateOut]:
    rows = request.app.state.db.reset_builtin_prompt_templates()
    return [PromptTemplateOut(**r) for r in rows]
