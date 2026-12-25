from __future__ import annotations

import logging
from pathlib import Path
from typing import Callable, Optional

logger = logging.getLogger(__name__)


def download_media_url(
    url: str,
    output_dir: str,
    *,
    mode: str = "video",  # video | audio
    on_progress: Optional[Callable[[float, str], None]] = None,
) -> tuple[str, str]:
    """
    Download a video or audio stream via yt-dlp.
    Returns (title, local_file_path).
    """
    import yt_dlp

    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    downloaded_path: list[str] = []

    def progress_hook(d: dict) -> None:
        status = d.get("status")
        if status == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            done = d.get("downloaded_bytes") or 0
            pct = (done / total) if total > 0 else 0.0
            if on_progress:
                on_progress(min(0.99, pct), f"正在下载媒体 ({int(pct * 100)}%)")
        elif status == "finished":
            fn = d.get("filename")
            if fn:
                downloaded_path.append(fn)
            if on_progress:
                on_progress(1.0, "下载完成，准备处理")

    ydl_opts: dict = {
        "outtmpl": str(out_dir / "%(title).120B [%(id)s].%(ext)s"),
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "progress_hooks": [progress_hook],
        "restrictfilenames": False,
        "windowsfilenames": True,
    }

    if mode == "audio":
        ydl_opts["format"] = "bestaudio/best"
        ydl_opts["postprocessors"] = [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "m4a",
                "preferredquality": "192",
            }
        ]
    else:
        ydl_opts["format"] = "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best"
        ydl_opts["merge_output_format"] = "mp4"

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=True)
        title = str(info.get("title") or "downloaded_media")
        # Resolve actual final filename after merging/postprocessing
        final_file = ydl.prepare_filename(info)
        if mode == "audio":
            cand = str(Path(final_file).with_suffix(".m4a"))
            if Path(cand).exists():
                final_file = cand
        else:
            cand = str(Path(final_file).with_suffix(".mp4"))
            if Path(cand).exists():
                final_file = cand

        if not Path(final_file).exists():
            # Fallback to requested_downloads or progress hook path
            req = info.get("requested_downloads") or []
            if req and req[0].get("filepath") and Path(req[0]["filepath"]).exists():
                final_file = req[0]["filepath"]
            elif downloaded_path and Path(downloaded_path[-1]).exists():
                final_file = downloaded_path[-1]

    if not Path(final_file).exists():
        raise FileNotFoundError(f"yt-dlp 下载后未找到输出文件: {final_file}")

    return title, str(Path(final_file).resolve())
