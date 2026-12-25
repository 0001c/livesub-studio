from __future__ import annotations

from datetime import datetime
from typing import Any


def format_srt_time(seconds: float) -> str:
    ms_total = max(0, int(round(seconds * 1000)))
    hours = ms_total // 3_600_000
    minutes = (ms_total % 3_600_000) // 60_000
    secs = (ms_total % 60_000) // 1000
    ms = ms_total % 1000
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{ms:03d}"


def format_ass_time(seconds: float) -> str:
    cs_total = max(0, int(round(seconds * 100)))
    hours = cs_total // 360_000
    minutes = (cs_total % 360_000) // 6000
    secs = (cs_total % 6000) // 100
    cs = cs_total % 100
    return f"{hours}:{minutes:02d}:{secs:02d}.{cs:02d}"


def _with_speaker(text: str, speaker: str) -> str:
    if speaker and text:
        return f"[{speaker}] {text}"
    return text


def _escape_ass(text: str) -> str:
    return text.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}").replace("\n", "\\N")


def render_srt(
    segments: list[dict[str, Any]],
    *,
    mode: str = "bilingual",  # bilingual | translated | original
    time_unit: str = "sec",  # sec | ms
) -> str:
    blocks: list[str] = []
    idx = 1
    for seg in segments:
        start = float(seg.get("start_ms", 0)) / 1000.0 if time_unit == "ms" else float(seg.get("start", 0.0))
        end = float(seg.get("end_ms", 0)) / 1000.0 if time_unit == "ms" else float(seg.get("end", 0.0))
        if end <= start:
            end = start + 0.5
        orig = (seg.get("source_text") if "source_text" in seg else seg.get("text", "")) or ""
        trans = (seg.get("translated_text") if "translated_text" in seg else seg.get("translated", "")) or ""
        speaker = (seg.get("speaker") or "").strip()

        orig = _with_speaker(orig.strip(), speaker)
        trans = _with_speaker(trans.strip(), speaker)

        if mode == "translated":
            body = trans or orig
        elif mode == "original":
            body = orig
        else:
            if trans and orig and trans != orig:
                body = f"{trans}\n{orig}"
            else:
                body = trans or orig

        if not body.strip():
            continue
        blocks.append(f"{idx}\n{format_srt_time(start)} --> {format_srt_time(end)}\n{body}\n")
        idx += 1
    return "\n".join(blocks)


def render_ass(
    segments: list[dict[str, Any]],
    *,
    title: str = "LiveSub Studio",
    mode: str = "bilingual",
    time_unit: str = "sec",
) -> str:
    header = f"""[Script Info]
Title: {title}
ScriptType: v4.00+
WrapStyle: 0
ScaledBorderAndShadow: yes
PlayResX: 1920
PlayResY: 1080

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Translated,Microsoft YaHei,54,&H00FFFFFF,&H000000FF,&H00181818,&H80000000,-1,0,0,0,100,100,0,0,1,2.6,1.2,2,60,60,46,1
Style: Original,Microsoft YaHei,36,&H00D8E2EC,&H000000FF,&H00181818,&H80000000,0,0,0,0,100,100,0,0,1,2.0,1.0,2,60,60,16,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = [header.rstrip()]
    for seg in segments:
        start = float(seg.get("start_ms", 0)) / 1000.0 if time_unit == "ms" else float(seg.get("start", 0.0))
        end = float(seg.get("end_ms", 0)) / 1000.0 if time_unit == "ms" else float(seg.get("end", 0.0))
        if end <= start:
            end = start + 0.5
        orig = ((seg.get("source_text") if "source_text" in seg else seg.get("text", "")) or "").strip()
        trans = ((seg.get("translated_text") if "translated_text" in seg else seg.get("translated", "")) or "").strip()
        speaker = (seg.get("speaker") or "").strip()

        orig_s = _escape_ass(_with_speaker(orig, speaker))
        trans_s = _escape_ass(_with_speaker(trans, speaker))
        st = format_ass_time(start)
        et = format_ass_time(end)

        if mode == "translated":
            txt = trans_s or orig_s
            if txt:
                lines.append(f"Dialogue: 0,{st},{et},Translated,{speaker},0,0,0,,{txt}")
        elif mode == "original":
            if orig_s:
                lines.append(f"Dialogue: 0,{st},{et},Translated,{speaker},0,0,0,,{orig_s}")
        else:
            if trans_s:
                lines.append(f"Dialogue: 1,{st},{et},Translated,{speaker},0,0,0,,{trans_s}")
            if orig_s and orig_s != trans_s:
                lines.append(f"Dialogue: 0,{st},{et},Original,{speaker},0,0,0,,{orig_s}")
    return "\n".join(lines) + "\n"


def render_txt(
    segments: list[dict[str, Any]],
    *,
    mode: str = "bilingual",
    timestamp_mode: str = "relative",  # relative | wall | none
) -> str:
    out: list[str] = []
    for seg in segments:
        orig = (seg.get("source_text") or seg.get("text") or "").strip()
        trans = (seg.get("translated_text") or seg.get("translated") or "").strip()
        if not orig and not trans:
            continue

        prefix = ""
        if timestamp_mode == "wall" and seg.get("wall_time"):
            try:
                dt = datetime.fromisoformat(seg["wall_time"])
                prefix = f"[{dt.strftime('%H:%M:%S')}] "
            except Exception:
                prefix = f"[{seg['wall_time']}] "
        elif timestamp_mode == "relative":
            sec = float(seg.get("start_ms", 0)) / 1000.0 if "start_ms" in seg else float(seg.get("start", 0.0))
            m, s = divmod(int(sec), 60)
            h, m = divmod(m, 60)
            prefix = f"[{h:02d}:{m:02d}:{s:02d}] "

        if mode == "translated":
            out.append(f"{prefix}{trans or orig}")
        elif mode == "original":
            out.append(f"{prefix}{orig}")
        else:
            if trans and trans != orig:
                out.append(f"{prefix}{orig}\n{' ' * len(prefix)}{trans}")
            else:
                out.append(f"{prefix}{orig or trans}")
    return "\n\n".join(out) + ("\n" if out else "")


def render_markdown(
    session: dict[str, Any],
    segments: list[dict[str, Any]],
    *,
    mode: str = "bilingual",
    timestamp_mode: str = "relative",
) -> str:
    title = session.get("app_name") or "实时字幕记录"
    started = session.get("started_at") or ""
    lines = [
        f"# {title}",
        "",
        f"- 开始时间：{started}",
        f"- 捕获模式：{session.get('capture_mode', 'process')}",
        f"- 语言：{session.get('source_lang', 'auto')} → {session.get('target_lang', 'zh-CN')}",
        f"- 字幕条数：{len(segments)}",
        "",
        "---",
        "",
    ]
    for seg in segments:
        orig = (seg.get("source_text") or "").strip()
        trans = (seg.get("translated_text") or "").strip()
        if not orig and not trans:
            continue

        ts = ""
        if timestamp_mode == "wall" and seg.get("wall_time"):
            try:
                ts = datetime.fromisoformat(seg["wall_time"]).strftime("%H:%M:%S")
            except Exception:
                ts = seg["wall_time"]
        elif timestamp_mode == "relative":
            sec = float(seg.get("start_ms", 0)) / 1000.0
            m, s = divmod(int(sec), 60)
            h, m = divmod(m, 60)
            ts = f"{h:02d}:{m:02d}:{s:02d}"

        ts_badge = f"`{ts}` " if ts else ""
        if mode == "translated":
            lines.append(f"- {ts_badge}{trans or orig}")
        elif mode == "original":
            lines.append(f"- {ts_badge}{orig}")
        else:
            if trans and trans != orig:
                lines.append(f"- {ts_badge}**{trans}**  \n  {orig}")
            else:
                lines.append(f"- {ts_badge}{orig or trans}")
    return "\n".join(lines) + "\n"
