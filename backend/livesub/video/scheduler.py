from __future__ import annotations

import asyncio
import logging
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Optional

from ..api.ws_manager import WebSocketHub
from ..asr.base import TranscriptSegment, TranscriptWord
from ..asr.faster_whisper_provider import TranscriptionInterrupted
from ..asr.registry import ASRRegistry
from ..config import DATA_DIR, DOWNLOADS_DIR
from ..db import Database
from ..translate.batch_translator import BatchTranslationInterrupted, ContextualBatchTranslator
from .diarization import assign_speakers_offline
from .downloader import download_media_url
from .ffmpeg_ops import burn_hard_subtitle, extract_audio_16k_wav, mux_soft_subtitle
from .formats import render_ass, render_srt
from .reflow import reflow_segments

logger = logging.getLogger(__name__)


class VideoTaskScheduler:
    """
    Background worker for automatic video subtitle generation with:
      - Real-time GPU preemption (pauses cleanly at segment/batch boundary & auto-resumes)
      - Persistent SQLite checkpointing for crash/preemption resume
      - Download (yt-dlp) -> Extract WAV -> ASR -> Reflow -> Optional Diarization -> Contextual Batch LLM Translate -> Export SRT/ASS + Optional Soft Mux / Hard Burn
    """

    def __init__(self, db: Database, asr_registry: ASRRegistry, ws_hub: WebSocketHub) -> None:
        self.db = db
        self.asr_registry = asr_registry
        self.ws_hub = ws_hub
        self.batch_translator = ContextualBatchTranslator()

        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._realtime_active = threading.Event()
        self._control_lock = threading.RLock()
        self._task_signals: dict[int, str] = {}  # task_id -> 'pause' | 'cancel'
        self._current_task_id: Optional[int] = None
        self._worker_thread: Optional[threading.Thread] = None

    def start(self) -> None:
        if self._worker_thread and self._worker_thread.is_alive():
            return
        self._stop_event.clear()
        self._worker_thread = threading.Thread(target=self._run_loop, name="video-task-worker", daemon=True)
        self._worker_thread.start()
        self.notify()

    def stop(self) -> None:
        self._stop_event.set()
        self._wake_event.set()
        if self._worker_thread and self._worker_thread.is_alive():
            self._worker_thread.join(timeout=4.0)

    def notify(self) -> None:
        self._wake_event.set()

    def set_realtime_active(self, active: bool) -> None:
        if active:
            self._realtime_active.set()
        else:
            self._realtime_active.clear()
            self._wake_event.set()

    def is_realtime_active(self) -> bool:
        return self._realtime_active.is_set()

    def pause_task(self, task_id: int) -> Optional[dict[str, Any]]:
        with self._control_lock:
            if self._current_task_id == task_id:
                self._task_signals[task_id] = "pause"
                return self.db.get_video_task(task_id)
        updated = self.db.update_video_task(task_id, status="paused", stage_message="已手动暂停")
        if updated:
            self._emit_task(updated)
        return updated

    def resume_task(self, task_id: int) -> Optional[dict[str, Any]]:
        with self._control_lock:
            self._task_signals.pop(task_id, None)
        updated = self.db.update_video_task(task_id, status="queued", stage_message="等待恢复处理", clear_error=True)
        if updated:
            self._emit_task(updated)
        self.notify()
        return updated

    def retry_task(self, task_id: int) -> Optional[dict[str, Any]]:
        with self._control_lock:
            self._task_signals.pop(task_id, None)
        updated = self.db.update_video_task(
            task_id,
            status="queued",
            stage_message="准备重试",
            progress=0.0,
            checkpoint={},
            clear_error=True,
        )
        if updated:
            self._emit_task(updated)
        self.notify()
        return updated

    def cancel_task(self, task_id: int) -> Optional[dict[str, Any]]:
        with self._control_lock:
            if self._current_task_id == task_id:
                self._task_signals[task_id] = "cancel"
                return self.db.get_video_task(task_id)
        updated = self.db.update_video_task(task_id, status="cancelled", stage_message="已取消")
        if updated:
            self._emit_task(updated)
        return updated

    def _check_interrupt(self, task_id: int) -> Optional[str]:
        if self._stop_event.is_set():
            return "shutdown"
        with self._control_lock:
            sig = self._task_signals.get(task_id)
            if sig:
                return sig
        if self._realtime_active.is_set():
            return "pause_for_realtime"
        return None

    def _emit_task(self, task: dict[str, Any]) -> None:
        self.ws_hub.broadcast_threadsafe("video_task_update", task)

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            self._wake_event.wait(timeout=2.0)
            self._wake_event.clear()
            if self._stop_event.is_set():
                break
            if self._realtime_active.is_set():
                continue

            task = self.db.get_next_queued_task()
            if not task:
                continue

            task_id = task["id"]
            with self._control_lock:
                self._current_task_id = task_id
                self._task_signals.pop(task_id, None)

            try:
                self._process_task(task)
            except Exception as exc:
                logger.exception("Video task #%s failed: %s", task_id, exc)
                updated = self.db.update_video_task(
                    task_id,
                    status="failed",
                    stage_message="处理失败",
                    error_message=str(exc),
                )
                if updated:
                    self._emit_task(updated)
            finally:
                with self._control_lock:
                    self._current_task_id = None
                    self._task_signals.pop(task_id, None)
                # Loop immediately to see if more queued tasks exist
                self._wake_event.set()

    def _process_task(self, task: dict[str, Any]) -> None:
        task_id = task["id"]
        options = dict(task.get("options") or {})
        checkpoint = dict(task.get("checkpoint") or {})
        settings = self.db.get_settings()
        asr_cfg = settings["asr"]
        tr_cfg = settings["translation"]
        vid_cfg = settings["video"]

        # 1. URL Download (if needed)
        video_path = task.get("video_path")
        if task["source_type"] == "url" and (not video_path or not Path(video_path).exists()):
            self._set_stage(task_id, "downloading", "正在通过 yt-dlp 下载媒体...", 0.02)
            dl_dir = options.get("output_dir") or vid_cfg.get("download_dir") or str(DOWNLOADS_DIR)

            def on_dl_progress(pct: float, msg: str) -> None:
                self._set_stage(task_id, "downloading", msg, 0.02 + pct * 0.13)

            title, local_path = download_media_url(
                task["source_input"],
                dl_dir,
                mode=options.get("download_mode", "video"),
                on_progress=on_dl_progress,
            )
            video_path = local_path
            updated = self.db.update_video_task(task_id, video_path=video_path, title=title)
            if updated:
                self._emit_task(updated)

        if not video_path or not Path(video_path).exists():
            raise FileNotFoundError(f"媒体文件不存在: {video_path}")

        if self._handle_interrupt_if_needed(task_id, checkpoint):
            return

        # 2. Extract 16kHz mono WAV (cached in temp workspace per task for resume & diarization)
        work_dir = DATA_DIR / "work" / f"task_{task_id}"
        work_dir.mkdir(parents=True, exist_ok=True)
        full_wav = work_dir / "audio_16k.wav"
        if not full_wav.exists():
            self._set_stage(task_id, "extracting", "正在提取 16kHz 音频轨...", 0.16)
            extract_audio_16k_wav(video_path, str(full_wav))
            checkpoint["wav_path"] = str(full_wav)
            self.db.update_video_task(task_id, checkpoint=checkpoint)

        if self._handle_interrupt_if_needed(task_id, checkpoint):
            return

        # 3. ASR Transcription (with checkpoint resume at resume_offset_sec)
        segments: list[dict[str, Any]] = list(task.get("segments") or [])
        if not checkpoint.get("asr_done"):
            self._set_stage(task_id, "transcribing", "正在使用 GPU 进行本地语音识别...", 0.22)
            resume_offset = float(checkpoint.get("resume_offset_sec", 0.0))
            raw_acc = list(checkpoint.get("raw_segments") or [])

            asr_input_wav = str(full_wav)
            if resume_offset > 0.5:
                slice_wav = work_dir / f"slice_{int(resume_offset * 1000)}.wav"
                extract_audio_16k_wav(str(full_wav), str(slice_wav), start_offset_sec=resume_offset)
                asr_input_wav = str(slice_wav)

            provider = self.asr_registry.get(asr_cfg.get("provider", "faster-whisper"))
            model_name = asr_cfg.get("video_model", "large-v3-turbo")
            source_lang = options.get("source_language") or asr_cfg.get("source_language", "auto")

            last_emit_ts = 0.0

            def on_seg(seg: TranscriptSegment, pct: float) -> None:
                nonlocal last_emit_ts
                now = time.monotonic()
                if now - last_emit_ts >= 0.8:
                    last_emit_ts = now
                    overall = 0.22 + min(1.0, pct) * 0.38
                    self._set_stage(
                        task_id,
                        "transcribing",
                        f"语音识别中 ({int(pct * 100)}%) — {seg.text[:28]}",
                        overall,
                    )

            try:
                res = provider.transcribe_file(
                    asr_input_wav,
                    model_name=model_name,
                    language=source_lang,
                    beam_size=int(asr_cfg.get("beam_size_video", 5)),
                    device=asr_cfg.get("device", "auto"),
                    compute_type=asr_cfg.get("compute_type", "auto"),
                    word_timestamps=True,
                    on_segment=on_seg,
                    should_pause_or_cancel=lambda: self._check_interrupt(task_id),
                )
            except TranscriptionInterrupted as intr:
                # Save partial ASR progress and yield cleanly!
                for s in intr.partial_result.segments:
                    raw_acc.append(_serialize_raw_seg(s, resume_offset))
                new_offset = raw_acc[-1]["end"] if raw_acc else resume_offset
                checkpoint["raw_segments"] = raw_acc
                checkpoint["resume_offset_sec"] = new_offset
                self._apply_interrupt_status(task_id, intr.reason, checkpoint)
                return

            for s in res.segments:
                raw_acc.append(_serialize_raw_seg(s, resume_offset))

            # Smart reflow & anti-hallucination
            raw_objs = [_deserialize_raw_seg(d) for d in raw_acc]
            segments = reflow_segments(
                raw_objs,
                max_chars_per_line=int(vid_cfg.get("max_chars_per_line", 42)),
                max_segment_duration=float(vid_cfg.get("max_segment_duration", 6.5)),
            )
            checkpoint["asr_done"] = True
            checkpoint["detected_language"] = res.language
            checkpoint.pop("raw_segments", None)
            self.db.update_video_task(task_id, checkpoint=checkpoint, segments=segments)

        if self._handle_interrupt_if_needed(task_id, checkpoint):
            return

        # 4. Optional Offline Speaker Diarization
        if options.get("diarization") and not checkpoint.get("diarization_done"):
            self._set_stage(task_id, "diarizing", "正在进行离线多说话人声纹聚类...", 0.62)
            segments = assign_speakers_offline(
                str(full_wav),
                segments,
                num_speakers=options.get("num_speakers"),
            )
            checkpoint["diarization_done"] = True
            self.db.update_video_task(task_id, checkpoint=checkpoint, segments=segments)

        if self._handle_interrupt_if_needed(task_id, checkpoint):
            return

        # 5. Contextual Batch Translation
        should_translate = options.get("translate", True) and tr_cfg.get("enabled", True)
        detected_lang = checkpoint.get("detected_language", "")
        target_lang = options.get("target_language") or tr_cfg.get("target_language", "zh-CN")
        if should_translate and segments and not checkpoint.get("translation_done"):
            if detected_lang in ("zh", "zh-CN") and target_lang in ("zh", "zh-CN"):
                for seg in segments:
                    seg["translated"] = seg["text"]
                checkpoint["translation_done"] = True
                self.db.update_video_task(task_id, checkpoint=checkpoint, segments=segments)
            else:
                start_idx = int(checkpoint.get("translated_count", 0))
                glossary_id = options.get("glossary_id") or vid_cfg.get("default_glossary_id")
                glossary = self.db.get_glossary(int(glossary_id)) if glossary_id else None

                self._set_stage(
                    task_id,
                    "translating",
                    f"正在上下文分批翻译 ({start_idx}/{len(segments)})...",
                    0.66 + (start_idx / max(1, len(segments))) * 0.24,
                )

                def on_batch_done(done_count: int, updated_segs: list[dict[str, Any]]) -> None:
                    checkpoint["translated_count"] = done_count
                    self.db.update_video_task(task_id, checkpoint=checkpoint, segments=updated_segs)
                    self._set_stage(
                        task_id,
                        "translating",
                        f"正在上下文分批翻译 ({done_count}/{len(updated_segs)})...",
                        0.66 + (done_count / max(1, len(updated_segs))) * 0.24,
                    )

                try:
                    asyncio.run(
                        self.batch_translator.translate_segments(
                            segments,
                            profile=tr_cfg["video"],
                            target_language=target_lang,
                            glossary=glossary,
                            start_index=start_idx,
                            on_batch_done=on_batch_done,
                            should_pause_or_cancel=lambda: self._check_interrupt(task_id),
                        )
                    )
                except BatchTranslationInterrupted as intr:
                    checkpoint["translated_count"] = intr.completed_count
                    self._apply_interrupt_status(task_id, intr.reason, checkpoint)
                    return

                checkpoint["translation_done"] = True
                self.db.update_video_task(task_id, checkpoint=checkpoint, segments=segments)

        # 6. Export subtitles (+ optional soft mux / hard burn)
        self._set_stage(task_id, "exporting", "正在生成字幕文件与封装...", 0.92)
        output_files = self.export_outputs(
            video_path=video_path,
            title=task["title"],
            segments=segments,
            options=options,
        )

        # Clean temporary extracted WAV after full completion
        try:
            for f in work_dir.glob("*.wav"):
                f.unlink(missing_ok=True)
            work_dir.rmdir()
        except Exception:
            pass

        done_task = self.db.update_video_task(
            task_id,
            status="completed",
            stage_message=f"已完成，共 {len(segments)} 条字幕",
            progress=1.0,
            output_files=output_files,
            segments=segments,
            checkpoint={"completed": True},
            clear_error=True,
        )
        if done_task:
            self._emit_task(done_task)

    def export_outputs(
        self,
        *,
        video_path: str,
        title: str,
        segments: list[dict[str, Any]],
        options: dict[str, Any],
    ) -> list[str]:
        media = Path(video_path)
        out_dir = Path(options["output_dir"]) if options.get("output_dir") else media.parent
        out_dir.mkdir(parents=True, exist_ok=True)
        stem = media.stem

        bilingual = bool(options.get("bilingual", True))
        mode = "bilingual" if bilingual else ("translated" if options.get("translate", True) else "original")
        fmt = options.get("output_format", "srt")

        outputs: list[str] = []
        primary_sub: Optional[str] = None

        if fmt in ("srt", "both"):
            srt_path = out_dir / f"{stem}.srt"
            srt_path.write_text(render_srt(segments, mode=mode, time_unit="sec"), encoding="utf-8-sig")
            outputs.append(str(srt_path))
            primary_sub = str(srt_path)

        if fmt in ("ass", "both"):
            ass_path = out_dir / f"{stem}.ass"
            ass_path.write_text(render_ass(segments, title=title, mode=mode, time_unit="sec"), encoding="utf-8-sig")
            outputs.append(str(ass_path))
            primary_sub = str(ass_path)

        is_audio_only = media.suffix.lower() in {".mp3", ".wav", ".m4a", ".flac", ".ogg", ".aac"}
        if not is_audio_only and primary_sub:
            if options.get("mux_soft_sub"):
                mux_ext = ".mp4" if media.suffix.lower() == ".mp4" and primary_sub.endswith(".srt") else ".mkv"
                mux_out = out_dir / f"{stem}_softsub{mux_ext}"
                mux_soft_subtitle(str(media), primary_sub, str(mux_out))
                outputs.append(str(mux_out))

            if options.get("burn_hard_sub"):
                # Prefer ASS for richer styled hard-sub burning; generate temp ASS if only SRT requested
                burn_sub = primary_sub
                tmp_ass: Optional[Path] = None
                if not burn_sub.endswith(".ass"):
                    tmp_ass = Path(tempfile.gettempdir()) / f"livesub_burn_{stem}.ass"
                    tmp_ass.write_text(render_ass(segments, title=title, mode=mode, time_unit="sec"), encoding="utf-8")
                    burn_sub = str(tmp_ass)
                try:
                    hard_out = out_dir / f"{stem}_hardsub.mp4"
                    burn_hard_subtitle(str(media), burn_sub, str(hard_out))
                    outputs.append(str(hard_out))
                finally:
                    if tmp_ass:
                        tmp_ass.unlink(missing_ok=True)

        return outputs

    def _set_stage(self, task_id: int, status: str, message: str, progress: float) -> None:
        updated = self.db.update_video_task(task_id, status=status, stage_message=message, progress=progress)
        if updated:
            self._emit_task(updated)

    def _handle_interrupt_if_needed(self, task_id: int, checkpoint: dict[str, Any]) -> bool:
        reason = self._check_interrupt(task_id)
        if not reason:
            return False
        self._apply_interrupt_status(task_id, reason, checkpoint)
        return True

    def _apply_interrupt_status(self, task_id: int, reason: str, checkpoint: dict[str, Any]) -> None:
        if reason == "pause_for_realtime":
            updated = self.db.update_video_task(
                task_id,
                status="paused_for_realtime",
                stage_message="因实时监听已自动暂停，停止监听后自动续跑",
                checkpoint=checkpoint,
            )
        elif reason == "pause":
            updated = self.db.update_video_task(
                task_id,
                status="paused",
                stage_message="已手动暂停",
                checkpoint=checkpoint,
            )
        elif reason == "cancel":
            updated = self.db.update_video_task(
                task_id,
                status="cancelled",
                stage_message="已取消",
                checkpoint=checkpoint,
            )
        else:
            updated = self.db.update_video_task(
                task_id,
                status="queued",
                stage_message="已保存断点",
                checkpoint=checkpoint,
            )
        if updated:
            self._emit_task(updated)


def _serialize_raw_seg(seg: TranscriptSegment, offset: float) -> dict[str, Any]:
    return {
        "start": round(seg.start + offset, 3),
        "end": round(seg.end + offset, 3),
        "text": seg.text,
        "language": seg.language,
        "speaker": seg.speaker,
        "words": [
            {
                "start": round(w.start + offset, 3),
                "end": round(w.end + offset, 3),
                "word": w.word,
                "probability": w.probability,
            }
            for w in seg.words
        ],
    }


def _deserialize_raw_seg(data: dict[str, Any]) -> TranscriptSegment:
    words = [
        TranscriptWord(
            start=float(w["start"]),
            end=float(w["end"]),
            word=str(w["word"]),
            probability=float(w.get("probability", 1.0)),
        )
        for w in (data.get("words") or [])
    ]
    return TranscriptSegment(
        start=float(data["start"]),
        end=float(data["end"]),
        text=str(data["text"]),
        language=str(data.get("language", "")),
        speaker=str(data.get("speaker", "")),
        words=words,
    )
