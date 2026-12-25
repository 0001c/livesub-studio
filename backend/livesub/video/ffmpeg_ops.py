from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path


def _creation_flags() -> int:
    return subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0


def find_ffmpeg() -> str:
    found = shutil.which("ffmpeg")
    if found:
        return found
    raise FileNotFoundError("未找到 ffmpeg，请确认已安装 FFmpeg 并加入系统 PATH。")


def extract_audio_16k_wav(media_path: str, wav_path: str, start_offset_sec: float = 0.0) -> str:
    ffmpeg = find_ffmpeg()
    Path(wav_path).parent.mkdir(parents=True, exist_ok=True)
    cmd = [ffmpeg, "-y"]
    if start_offset_sec > 0.01:
        cmd.extend(["-ss", f"{start_offset_sec:.3f}"])
    cmd.extend(
        [
            "-i",
            str(media_path),
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-c:a",
            "pcm_s16le",
            str(wav_path),
        ]
    )
    proc = subprocess.run(cmd, capture_output=True, text=True, creationflags=_creation_flags())
    if proc.returncode != 0:
        raise RuntimeError(f"FFmpeg 音频提取失败: {proc.stderr[-500:]}")
    return wav_path


def mux_soft_subtitle(video_path: str, subtitle_path: str, output_path: str) -> str:
    """Losslessly mux subtitle track into MKV or MP4 container."""
    ffmpeg = find_ffmpeg()
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    ext = out.suffix.lower()

    if ext == ".mp4":
        sub_codec = "mov_text"
    else:
        sub_codec = "ass" if Path(subtitle_path).suffix.lower() == ".ass" else "srt"

    cmd = [
        ffmpeg,
        "-y",
        "-i",
        str(video_path),
        "-i",
        str(subtitle_path),
        "-map",
        "0:v?",
        "-map",
        "0:a?",
        "-map",
        "1:0",
        "-c:v",
        "copy",
        "-c:a",
        "copy",
        "-c:s",
        sub_codec,
        "-metadata:s:s:0",
        "language=chi",
        "-disposition:s:0",
        "default",
        str(out),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, creationflags=_creation_flags())
    if proc.returncode != 0:
        raise RuntimeError(f"FFmpeg 内封软字幕失败: {proc.stderr[-500:]}")
    return str(out)


def _escape_ffmpeg_filter_path(path_str: str) -> str:
    """Escape Windows paths for FFmpeg subtitles/ass filter syntax."""
    s = Path(path_str).resolve().as_posix()
    s = s.replace("\\", "/")
    s = s.replace(":", "\\:")
    s = s.replace("'", "\\'")
    s = s.replace("[", "\\[").replace("]", "\\]")
    return s


def burn_hard_subtitle(video_path: str, subtitle_path: str, output_path: str) -> str:
    """Burn subtitles onto video frames (uses NVENC hardware encoding if available, else libx264)."""
    ffmpeg = find_ffmpeg()
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    escaped = _escape_ffmpeg_filter_path(subtitle_path)
    vf = f"ass='{escaped}'" if Path(subtitle_path).suffix.lower() == ".ass" else f"subtitles='{escaped}'"

    # Try NVENC first (fast on RTX 5070 Ti), fall back to libx264
    for vcodec_args in (
        ["-c:v", "h264_nvenc", "-preset", "p4", "-cq", "20"],
        ["-c:v", "libx264", "-preset", "medium", "-crf", "20"],
    ):
        cmd = [
            ffmpeg,
            "-y",
            "-i",
            str(video_path),
            "-vf",
            vf,
            *vcodec_args,
            "-c:a",
            "copy",
            str(out),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, creationflags=_creation_flags())
        if proc.returncode == 0:
            return str(out)
        last_err = proc.stderr[-500:]

    raise RuntimeError(f"FFmpeg 压制硬字幕失败: {last_err}")
