from __future__ import annotations

import json
import logging
import re
from typing import Any, Callable, Optional

import httpx

from .openai_client import OpenAICompatibleTranslator, _format_glossary_prompt, _normalize_base_url, _strip_think_tags

logger = logging.getLogger(__name__)


class ContextualBatchTranslator:
    """
    Translates video subtitle segments in context-aware batches with glossary/style prompts
    and strict 1-to-1 JSON/numbered-line alignment plus per-line fallback.
    """

    def __init__(self, client: Optional[OpenAICompatibleTranslator] = None) -> None:
        self._single = client or OpenAICompatibleTranslator()

    async def translate_segments(
        self,
        segments: list[dict[str, Any]],
        *,
        profile: dict[str, Any],
        target_language: str = "zh-CN",
        glossary: Optional[dict[str, Any]] = None,
        start_index: int = 0,
        on_batch_done: Optional[Callable[[int, list[dict[str, Any]]], None]] = None,
        should_pause_or_cancel: Optional[Callable[[], Optional[str]]] = None,
    ) -> list[dict[str, Any]]:
        batch_size = max(1, int(profile.get("batch_size", 16)))
        context_lines = max(0, int(profile.get("context_lines", 4)))

        total = len(segments)
        idx = max(0, start_index)
        while idx < total:
            if should_pause_or_cancel:
                reason = should_pause_or_cancel()
                if reason:
                    raise BatchTranslationInterrupted(reason, idx)

            end = min(total, idx + batch_size)
            batch = segments[idx:end]
            prev_ctx = segments[max(0, idx - context_lines) : idx]

            translations = await self._translate_one_batch(
                batch,
                prev_ctx=prev_ctx,
                profile=profile,
                target_language=target_language,
                glossary=glossary,
            )

            for seg, tr in zip(batch, translations):
                seg["translated"] = tr

            idx = end
            if on_batch_done:
                on_batch_done(idx, segments)

        return segments

    async def _translate_one_batch(
        self,
        batch: list[dict[str, Any]],
        *,
        prev_ctx: list[dict[str, Any]],
        profile: dict[str, Any],
        target_language: str,
        glossary: Optional[dict[str, Any]],
    ) -> list[str]:
        base_url = _normalize_base_url(profile.get("base_url", "http://127.0.0.1:11434/v1"))
        api_key = (profile.get("api_key") or "ollama").strip()
        model = (profile.get("model") or "qwen2.5:7b").strip()
        temperature = float(profile.get("temperature", 0.2))
        timeout = float(profile.get("timeout_sec", 60.0))

        system_prompt = (profile.get("system_prompt") or "").strip()
        if not system_prompt:
            system_prompt = f"你是专业视频字幕翻译专家，请结合上下文将字幕准确自然地翻译为{target_language}。"

        glossary_block = _format_glossary_prompt(glossary)
        if glossary_block:
            system_prompt = f"{system_prompt}\n\n{glossary_block}"

        system_prompt += (
            "\n\n【输出格式要求】\n"
            "请严格返回 JSON 对象，键为输入条目的字符串编号（如 \"1\", \"2\"），值为对应的简体中文译文。"
            "必须包含所有输入编号，不得合并、遗漏或输出多余解释。"
        )

        user_parts: list[str] = []
        if prev_ctx:
            ctx_txt = "\n".join(
                f"- {c.get('text', '')} => {c.get('translated', '')}"
                for c in prev_ctx
                if c.get("text")
            )
            if ctx_txt:
                user_parts.append("【前文上下文参考（不要翻译这部分）】\n" + ctx_txt)

        numbered_input = {
            str(i + 1): (
                f"[{seg['speaker']}] {seg['text']}" if seg.get("speaker") else seg["text"]
            )
            for i, seg in enumerate(batch)
        }
        user_parts.append(
            f"【请将以下 {len(batch)} 条字幕翻译为 {target_language}，并按相同编号返回 JSON】\n"
            + json.dumps(numbered_input, ensure_ascii=False, indent=2)
        )

        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": "\n\n".join(user_parts)},
            ],
            "temperature": temperature,
            "stream": False,
        }

        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.post(f"{base_url}/chat/completions", json=payload, headers=headers)
                resp.raise_for_status()
                data = resp.json()
            raw = _strip_think_tags((data["choices"][0]["message"]["content"] or "").strip())
            parsed = _parse_batch_response(raw, len(batch))
            if parsed is not None:
                return [self._clean_speaker_echo(tr, seg.get("speaker", "")) for tr, seg in zip(parsed, batch)]
        except Exception as exc:
            logger.warning("Batch translation failed (%s), falling back to single-line mode", exc)

        # Fallback: translate line-by-line to guarantee completeness
        results: list[str] = []
        history: list[tuple[str, str]] = [
            (c.get("text", ""), c.get("translated", "")) for c in prev_ctx[-3:] if c.get("text")
        ]
        for seg in batch:
            try:
                tr = await self._single.translate_single(
                    seg["text"],
                    profile=profile,
                    target_language=target_language,
                    context_history=history,
                    glossary=glossary,
                )
            except Exception as exc:
                logger.error("Single-line fallback translation failed: %s", exc)
                tr = ""
            results.append(tr)
            if tr:
                history.append((seg["text"], tr))
        return results

    @staticmethod
    def _clean_speaker_echo(translated: str, speaker: str) -> str:
        t = translated.strip()
        if speaker:
            prefix = f"[{speaker}]"
            if t.startswith(prefix):
                t = t[len(prefix) :].strip()
        return t


class BatchTranslationInterrupted(Exception):
    def __init__(self, reason: str, completed_count: int) -> None:
        super().__init__(reason)
        self.reason = reason
        self.completed_count = completed_count


def _parse_batch_response(raw: str, expected_count: int) -> Optional[list[str]]:
    # 1. Extract JSON object from possible markdown fence
    match = re.search(r"\{.*\}", raw, flags=re.DOTALL)
    if match:
        try:
            obj = json.loads(match.group(0))
            if isinstance(obj, dict):
                out: list[str] = []
                all_found = True
                for i in range(1, expected_count + 1):
                    val = obj.get(str(i))
                    if val is None:
                        val = obj.get(i)
                    if val is None:
                        all_found = False
                        break
                    out.append(str(val).strip())
                if all_found and len(out) == expected_count:
                    return out
        except Exception:
            pass

    # 2. Fallback: parse numbered lines like "1. xxx" or "[1] xxx"
    lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    numbered: dict[int, str] = {}
    for ln in lines:
        m = re.match(r"^\[?(\d+)[\]\.\:\)、]\s*(.+)$", ln)
        if m:
            numbered[int(m.group(1))] = m.group(2).strip()
    if len(numbered) == expected_count and all(i in numbered for i in range(1, expected_count + 1)):
        return [numbered[i] for i in range(1, expected_count + 1)]

    return None
