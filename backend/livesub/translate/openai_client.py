from __future__ import annotations

import logging
from typing import Any, Optional

import httpx

logger = logging.getLogger(__name__)


def _normalize_base_url(base_url: str) -> str:
    url = base_url.strip().rstrip("/")
    if not url:
        return "http://127.0.0.1:11434/v1"
    return url


def _format_glossary_prompt(glossary: Optional[dict[str, Any]]) -> str:
    if not glossary:
        return ""
    parts: list[str] = []
    style = (glossary.get("style_prompt") or "").strip()
    if style:
        parts.append(f"【风格与领域要求】\n{style}")
    terms = glossary.get("terms") or []
    valid_terms = [t for t in terms if (t.get("src") or "").strip() and (t.get("dst") or "").strip()]
    if valid_terms:
        lines = [f"- {t['src'].strip()} => {t['dst'].strip()}" for t in valid_terms]
        parts.append("【专有名词术语表（请严格遵守）】\n" + "\n".join(lines))
    return "\n\n".join(parts)


class OpenAICompatibleTranslator:
    """Stateless async client for any OpenAI-compatible Chat Completions endpoint."""

    async def translate_single(
        self,
        text: str,
        *,
        profile: dict[str, Any],
        target_language: str = "zh-CN",
        source_language: str = "",
        context_history: Optional[list[tuple[str, str]]] = None,
        glossary: Optional[dict[str, Any]] = None,
    ) -> str:
        clean = text.strip()
        if not clean:
            return ""
        # Skip translation if source is already Simplified Chinese when target is zh-CN
        if source_language in ("zh", "zh-CN") and target_language in ("zh", "zh-CN"):
            return clean

        base_url = _normalize_base_url(profile.get("base_url", "http://127.0.0.1:11434/v1"))
        api_key = (profile.get("api_key") or "ollama").strip()
        model = (profile.get("model") or "qwen2.5:7b").strip()
        temperature = float(profile.get("temperature", 0.2))
        timeout = float(profile.get("timeout_sec", 15.0))

        system_prompt = (profile.get("system_prompt") or "").strip()
        if not system_prompt:
            system_prompt = f"将输入语音文本准确、自然地翻译为{target_language}，只输出译文。"

        glossary_block = _format_glossary_prompt(glossary)
        if glossary_block:
            system_prompt = f"{system_prompt}\n\n{glossary_block}"

        messages: list[dict[str, str]] = [{"role": "system", "content": system_prompt}]
        if context_history:
            ctx_lines = [f"原文: {src}\n译文: {dst}" for src, dst in context_history[-3:] if src and dst]
            if ctx_lines:
                messages.append(
                    {
                        "role": "user",
                        "content": "以下是最近几句上下文参考（无需重复翻译）：\n" + "\n---\n".join(ctx_lines),
                    }
                )
                messages.append({"role": "assistant", "content": "好的，我将保持上下文连贯。"})

        messages.append({"role": "user", "content": clean})

        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

        payload = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "stream": False,
        }

        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(f"{base_url}/chat/completions", json=payload, headers=headers)
            resp.raise_for_status()
            data = resp.json()

        choices = data.get("choices") or []
        if not choices:
            return ""
        content = (choices[0].get("message", {}).get("content") or "").strip()
        # Strip accidental <think>...</think> blocks from reasoning models
        content = _strip_think_tags(content)
        return content.strip().strip('"').strip("'")

    async def test_connection(
        self, base_url: str, api_key: str, model: str, timeout_sec: float = 15.0
    ) -> dict[str, Any]:
        url = _normalize_base_url(base_url)
        headers = {"Content-Type": "application/json"}
        if api_key.strip():
            headers["Authorization"] = f"Bearer {api_key.strip()}"

        async with httpx.AsyncClient(timeout=timeout_sec) as client:
            available_models: list[str] = []
            try:
                m_resp = await client.get(f"{url}/models", headers=headers)
                if m_resp.status_code == 200:
                    m_data = m_resp.json()
                    available_models = [str(m.get("id", "")) for m in (m_data.get("data") or []) if m.get("id")]
            except Exception:
                pass

            payload = {
                "model": model,
                "messages": [
                    {"role": "system", "content": "Reply with only the Chinese translation."},
                    {"role": "user", "content": "Hello, world!"},
                ],
                "temperature": 0.1,
                "max_tokens": 64,
            }
            resp = await client.post(f"{url}/chat/completions", json=payload, headers=headers)
            resp.raise_for_status()
            data = resp.json()
            reply = _strip_think_tags((data["choices"][0]["message"]["content"] or "").strip())
            return {
                "ok": True,
                "reply": reply,
                "available_models": available_models[:50],
            }


def _strip_think_tags(text: str) -> str:
    import re

    cleaned = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL | re.IGNORECASE)
    return cleaned.strip()
