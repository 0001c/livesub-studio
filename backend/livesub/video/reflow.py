from __future__ import annotations

import re
from typing import Any

from ..asr.base import TranscriptSegment, TranscriptWord

# Common Whisper hallucinations on silence/music
_HALLUCINATION_PATTERNS = [
    r"^(thank you( very much)? for watching\.?!?)$",
    r"^(thanks for watching\.?!?)$",
    r"^(please subscribe\.?!?)$",
    r"^(subtitles by .+)$",
    r"^(translated by .+)$",
    r"^(ご視聴ありがとうございました[。!！]?)$",
    r"^(チャンネル登録.*お願いします[。!！]?)$",
    r"^(시청해 주셔서 감사합니다[.!！]?)$",
    r"^(请不吝点赞.*|感谢观看[。!！]?|字幕由.*提供)$",
    r"^[\s\.\,\!\?\-…♪♫~～]+$",
]
_HALLUCINATION_RE = [re.compile(p, re.IGNORECASE) for p in _HALLUCINATION_PATTERNS]
_SENTENCE_END_CHARS = set(".!?。！？…")
_CLAUSE_BREAK_CHARS = set(",;:，；：、")


def is_hallucination(text: str) -> bool:
    t = text.strip()
    if not t:
        return True
    for rx in _HALLUCINATION_RE:
        if rx.match(t):
            return True
    # Detect degenerate repetition loops like "ha ha ha ha ha ha ha"
    tokens = t.split()
    if len(tokens) >= 8 and len(set(tok.lower() for tok in tokens)) <= 2:
        return True
    # CJK character repetition loop like "啊啊啊啊啊啊啊啊"
    compact = re.sub(r"\s+", "", t)
    if len(compact) >= 10 and len(set(compact)) <= 2:
        return True
    return False


def _visual_length(text: str) -> int:
    """Count CJK characters as 2 units and ASCII as 1 unit for balanced subtitle width."""
    total = 0
    for ch in text:
        total += 2 if ord(ch) > 127 else 1
    return total


def _join_words(words: list[TranscriptWord]) -> str:
    raw = "".join(w.word for w in words).strip()
    return re.sub(r"\s{2,}", " ", raw)


def _split_by_words(
    seg: TranscriptSegment, max_width: int, max_duration: float
) -> list[dict[str, Any]]:
    if not seg.words:
        return [
            {
                "start": round(seg.start, 3),
                "end": round(seg.end, 3),
                "text": seg.text.strip(),
                "translated": "",
                "speaker": seg.speaker,
            }
        ]

    chunks: list[list[TranscriptWord]] = []
    cur: list[TranscriptWord] = []

    for i, w in enumerate(seg.words):
        cur.append(w)
        cur_text = _join_words(cur)
        cur_dur = cur[-1].end - cur[0].start
        next_gap = (seg.words[i + 1].start - w.end) if (i + 1 < len(seg.words)) else 0.0
        last_ch = w.word.strip()[-1:] if w.word.strip() else ""

        hit_sentence = last_ch in _SENTENCE_END_CHARS and len(cur) >= 2 and (_visual_length(cur_text) >= max_width * 0.45 or next_gap >= 0.35)
        hit_clause_long = last_ch in _CLAUSE_BREAK_CHARS and (_visual_length(cur_text) >= max_width * 0.72 or cur_dur >= max_duration * 0.75)
        hit_hard_limit = _visual_length(cur_text) >= max_width or cur_dur >= max_duration
        hit_pause = next_gap >= 0.75 and _visual_length(cur_text) >= 12

        if hit_sentence or hit_clause_long or hit_hard_limit or hit_pause:
            chunks.append(cur)
            cur = []

    if cur:
        # Avoid leaving a tiny 1-word orphan at the end
        if chunks and len(cur) <= 2 and _visual_length(_join_words(cur)) <= 10:
            chunks[-1].extend(cur)
        else:
            chunks.append(cur)

    out: list[dict[str, Any]] = []
    for ch in chunks:
        txt = _join_words(ch)
        if not txt or is_hallucination(txt):
            continue
        out.append(
            {
                "start": round(ch[0].start, 3),
                "end": round(max(ch[-1].end, ch[0].start + 0.3), 3),
                "text": txt,
                "translated": "",
                "speaker": seg.speaker,
            }
        )
    return out


def reflow_segments(
    raw_segments: list[TranscriptSegment],
    *,
    max_chars_per_line: int = 42,
    max_segment_duration: float = 6.5,
) -> list[dict[str, Any]]:
    """
    Clean hallucinations, reflow long utterances using word timestamps,
    merge ultra-short adjacent fragments, and enforce monotonic non-overlapping times.
    """
    # Visual width: 42 chars ~= 21 CJK chars or 42 Latin chars
    max_width = max(24, int(max_chars_per_line))
    split_items: list[dict[str, Any]] = []

    for seg in raw_segments:
        text = seg.text.strip()
        if not text or is_hallucination(text):
            continue
        if (seg.end - seg.start) < 0.08:
            continue
        if seg.words and (_visual_length(text) > max_width or (seg.end - seg.start) > max_segment_duration):
            split_items.extend(_split_by_words(seg, max_width=max_width, max_duration=max_segment_duration))
        else:
            split_items.append(
                {
                    "start": round(seg.start, 3),
                    "end": round(max(seg.end, seg.start + 0.3), 3),
                    "text": text,
                    "translated": "",
                    "speaker": seg.speaker,
                }
            )

    # Merge ultra-short fragments with adjacent segment when gap is tiny
    merged: list[dict[str, Any]] = []
    for item in split_items:
        if merged:
            prev = merged[-1]
            gap = item["start"] - prev["end"]
            prev_ends_sentence = prev["text"][-1:] in _SENTENCE_END_CHARS
            combined_text = (
                prev["text"] + item["text"]
                if (ord(prev["text"][-1]) > 127 and ord(item["text"][0]) > 127)
                else prev["text"] + " " + item["text"]
            )
            if (
                not prev_ends_sentence
                and gap <= 0.32
                and (item["end"] - prev["start"]) <= max_segment_duration
                and _visual_length(combined_text) <= max_width
                and (_visual_length(prev["text"]) < 14 or _visual_length(item["text"]) < 12)
            ):
                prev["end"] = item["end"]
                prev["text"] = combined_text.strip()
                continue
        merged.append(item)

    # Deduplicate consecutive identical texts & enforce non-overlapping monotonic timestamps
    final: list[dict[str, Any]] = []
    for item in merged:
        if final and item["text"].lower() == final[-1]["text"].lower() and (item["start"] - final[-1]["end"]) < 1.0:
            continue
        if final and item["start"] < final[-1]["end"]:
            item["start"] = final[-1]["end"]
        if item["end"] <= item["start"]:
            item["end"] = round(item["start"] + 0.35, 3)
        item["index"] = len(final) + 1
        final.append(item)

    return final
