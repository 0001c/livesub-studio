from __future__ import annotations

import asyncio
import logging
import queue
import threading
import time
import wave
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

import numpy as np

from ..api.ws_manager import WebSocketHub
from ..asr.registry import ASRRegistry
from ..audio.process_capture import WasapiAudioStream
from ..audio.vad import StreamingVAD
from ..config import RECORDINGS_DIR
from ..db import Database, utc_now_iso
from ..translate.openai_client import OpenAICompatibleTranslator

logger = logging.getLogger(__name__)


class RealtimeEngine:
    """
    Captures audio from a Windows process tree or system loopback, runs Silero VAD,
    performs ~0.8s partial draft ASR + VAD-finalized ASR & async LLM translation,
    persists incrementally to SQLite, and broadcasts live events over WebSocket.
    """

    SAMPLE_RATE = 16000

    def __init__(
        self,
        db: Database,
        asr_registry: ASRRegistry,
        ws_hub: WebSocketHub,
        on_realtime_state_change: Optional[Callable[[bool], None]] = None,
    ) -> None:
        self.db = db
        self.asr_registry = asr_registry
        self.ws_hub = ws_hub
        self.translator = OpenAICompatibleTranslator()
        self.on_realtime_state_change = on_realtime_state_change

        self._lock = threading.RLock()
        self._running = False
        self._stop_event = threading.Event()
        self._stream: Optional[WasapiAudioStream] = None
        self._worker_thread: Optional[threading.Thread] = None
        self._asr_thread: Optional[threading.Thread] = None
        self._job_queue: queue.Queue[Optional[dict[str, Any]]] = queue.Queue(maxsize=32)

        self._session_id: Optional[int] = None
        self._mode: str = "process"
        self._pid: Optional[int] = None
        self._app_name: str = ""
        self._record_audio: bool = False
        self._save_empty_sessions: bool = False
        self._audio_path: Optional[str] = None
        self._started_at: Optional[str] = None
        self._started_mono: float = 0.0
        self._seq: int = 0
        self._error: Optional[str] = None
        self._source_lang: str = "auto"
        self._target_lang: str = "zh-CN"
        self._glossary: Optional[dict[str, Any]] = None
        self._recent_context: list[tuple[str, str]] = []

        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._vad: Optional[StreamingVAD] = None

    def set_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._running

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "running": self._running,
                "session_id": self._session_id,
                "mode": self._mode,
                "pid": self._pid,
                "app_name": self._app_name,
                "record_audio": self._record_audio,
                "started_at": self._started_at,
                "segment_count": self._seq,
                "error": self._error,
            }

    def start(
        self,
        *,
        mode: str = "process",
        pid: Optional[int] = None,
        app_name: str = "",
        source_language: Optional[str] = None,
        target_language: Optional[str] = None,
        record_audio: Optional[bool] = None,
        glossary_id: Optional[int] = None,
    ) -> dict[str, Any]:
        with self._lock:
            if self._running:
                self.stop()

            settings = self.db.get_settings()
            rt_cfg = settings["realtime"]
            asr_cfg = settings["asr"]
            tr_cfg = settings["translation"]

            self._mode = "system" if (mode == "system" or not pid) else "process"
            self._pid = pid if self._mode == "process" else None
            self._app_name = app_name.strip() or ("系统全局音频" if self._mode == "system" else f"PID {pid}")
            self._source_lang = source_language or asr_cfg.get("source_language", "auto")
            self._target_lang = target_language or tr_cfg.get("target_language", "zh-CN")
            self._record_audio = rt_cfg.get("record_audio", False) if record_audio is None else bool(record_audio)
            self._save_empty_sessions = bool(rt_cfg.get("save_empty_sessions", False))
            self._glossary = self.db.get_glossary(glossary_id) if glossary_id else None
            self._recent_context = []
            self._error = None
            self._seq = 0

            # Preempt background video GPU tasks BEFORE starting audio/ASR
            if self.on_realtime_state_change:
                self.on_realtime_state_change(True)

            stream = WasapiAudioStream(mode=self._mode, pid=self._pid)
            try:
                stream.start()
            except Exception as exc:
                self._error = str(exc)
                if self.on_realtime_state_change:
                    self.on_realtime_state_change(False)
                raise

            self._stream = stream
            self._started_at = utc_now_iso()
            self._started_mono = time.monotonic()

            audio_path: Optional[str] = None
            if self._record_audio:
                RECORDINGS_DIR.mkdir(parents=True, exist_ok=True)
                ts_tag = datetime.now().strftime("%Y%m%d_%H%M%S")
                safe_name = "".join(c if c.isalnum() or c in "-_" else "_" for c in self._app_name)[:32]
                audio_path = str(RECORDINGS_DIR / f"rt_{ts_tag}_{safe_name}.wav")
            self._audio_path = audio_path

            if self._save_empty_sessions:
                self._session_id = self.db.create_realtime_session(
                    app_name=self._app_name,
                    pid=self._pid,
                    capture_mode=self._mode,
                    source_lang=self._source_lang,
                    target_lang=self._target_lang,
                    audio_path=audio_path,
                    started_at=self._started_at,
                )
            else:
                self._session_id = None

            self._stop_event.clear()
            self._running = True
            # Clear stale queue items
            while not self._job_queue.empty():
                try:
                    self._job_queue.get_nowait()
                except queue.Empty:
                    break

            self._asr_thread = threading.Thread(target=self._asr_worker_loop, name="rt-asr-worker", daemon=True)
            self._worker_thread = threading.Thread(target=self._capture_loop, name="rt-capture-loop", daemon=True)
            self._asr_thread.start()
            self._worker_thread.start()

            st = self.status()
            self.ws_hub.broadcast_threadsafe("realtime_status", st)
            return st

    def stop(self) -> dict[str, Any]:
        with self._lock:
            if not self._running and self._stream is None:
                return self.status()

            self._stop_event.set()
            if self._stream is not None:
                self._stream.stop()
                self._stream = None

            cap_t = self._worker_thread
            asr_t = self._asr_thread
            self._worker_thread = None
            self._asr_thread = None

        if cap_t and cap_t.is_alive():
            cap_t.join(timeout=3.0)

        # Signal ASR worker to exit AFTER capture loop finishes flushing any trailing speech
        try:
            self._job_queue.put_nowait(None)
        except queue.Full:
            try:
                self._job_queue.get_nowait()
            except queue.Empty:
                pass
            try:
                self._job_queue.put_nowait(None)
            except queue.Full:
                pass

        if asr_t and asr_t.is_alive():
            asr_t.join(timeout=4.0)

        with self._lock:
            saved_session = False
            if self._session_id is not None:
                if not self._save_empty_sessions and self._seq == 0:
                    self.db.delete_realtime_session(self._session_id)
                    self._session_id = None
                else:
                    self.db.finish_realtime_session(self._session_id, audio_path=self._audio_path)
                    saved_session = True
            if not saved_session and self._audio_path:
                try:
                    Path(self._audio_path).unlink(missing_ok=True)
                except OSError as exc:
                    logger.warning("Failed to remove empty session recording %s: %s", self._audio_path, exc)
                self._audio_path = None
            self._running = False
            st = self.status()

        if self.on_realtime_state_change:
            self.on_realtime_state_change(False)

        self.ws_hub.broadcast_threadsafe("realtime_status", st)
        return st

    def _capture_loop(self) -> None:
        settings = self.db.get_settings()
        rt_cfg = settings["realtime"]
        partial_interval = max(0.4, float(rt_cfg.get("partial_interval_sec", 0.8)))
        vad_silence_sec = max(0.3, float(rt_cfg.get("vad_silence_sec", 0.65)))
        max_segment_sec = max(2.0, float(rt_cfg.get("max_segment_sec", 7.5)))
        min_speech_sec = max(0.2, float(rt_cfg.get("min_speech_sec", 0.35)))

        if self._vad is None:
            self._vad = StreamingVAD()

        wav_writer: Optional[wave.Wave_write] = None
        if self._audio_path:
            try:
                wav_writer = wave.open(self._audio_path, "wb")
                wav_writer.setnchannels(1)
                wav_writer.setsampwidth(2)
                wav_writer.setframerate(self.SAMPLE_RATE)
            except Exception as exc:
                logger.warning("Failed to open WAV recorder: %s", exc)
                wav_writer = None

        speech_chunks: list[np.ndarray] = []
        pre_roll: list[np.ndarray] = []  # keep last 200ms before speech onset
        in_speech = False
        speech_start_mono = 0.0
        silence_accum = 0.0
        last_partial_mono = 0.0
        draft_id = 0

        try:
            stream = self._stream
            if stream is None:
                return
            for chunk in stream.chunks(chunk_ms=100):
                if self._stop_event.is_set():
                    break

                if wav_writer is not None:
                    pcm16 = np.clip(chunk * 32767.0, -32768, 32767).astype(np.int16)
                    wav_writer.writeframes(pcm16.tobytes())

                chunk_dur = len(chunk) / float(self.SAMPLE_RATE)
                now = time.monotonic()
                has_voice = self._vad.is_speech(chunk)

                if not in_speech:
                    pre_roll.append(chunk)
                    if len(pre_roll) > 3:
                        pre_roll.pop(0)
                    if has_voice:
                        in_speech = True
                        draft_id += 1
                        speech_chunks = list(pre_roll)
                        pre_roll.clear()
                        speech_start_mono = max(self._started_mono, now - len(speech_chunks) * chunk_dur)
                        silence_accum = 0.0
                        last_partial_mono = now
                else:
                    speech_chunks.append(chunk)
                    if has_voice:
                        silence_accum = 0.0
                    else:
                        silence_accum += chunk_dur

                    total_dur = sum(len(c) for c in speech_chunks) / float(self.SAMPLE_RATE)
                    should_finalize = (silence_accum >= vad_silence_sec) or (total_dur >= max_segment_sec)

                    if should_finalize:
                        audio_full = np.concatenate(speech_chunks)
                        speech_chunks.clear()
                        in_speech = False
                        silence_accum = 0.0
                        if total_dur >= min_speech_sec:
                            self._enqueue_job(
                                {
                                    "kind": "final",
                                    "draft_id": draft_id,
                                    "audio": audio_full,
                                    "start_ms": int((speech_start_mono - self._started_mono) * 1000),
                                    "end_ms": int((now - self._started_mono) * 1000),
                                    "wall_time": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
                                }
                            )
                    elif (now - last_partial_mono) >= partial_interval and total_dur >= 0.5:
                        last_partial_mono = now
                        # Drop stale partial if worker is busy
                        if self._job_queue.qsize() < 2:
                            self._enqueue_job(
                                {
                                    "kind": "partial",
                                    "draft_id": draft_id,
                                    "audio": np.concatenate(speech_chunks),
                                }
                            )

            # Flush remaining speech on stop
            if in_speech and speech_chunks:
                audio_full = np.concatenate(speech_chunks)
                if len(audio_full) / float(self.SAMPLE_RATE) >= min_speech_sec:
                    now = time.monotonic()
                    self._enqueue_job(
                        {
                            "kind": "final",
                            "draft_id": draft_id,
                            "audio": audio_full,
                            "start_ms": int((speech_start_mono - self._started_mono) * 1000),
                            "end_ms": int((now - self._started_mono) * 1000),
                            "wall_time": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
                        }
                    )
        except Exception as exc:
            logger.exception("Realtime capture loop error: %s", exc)
            self._error = str(exc)
            self.ws_hub.broadcast_threadsafe("realtime_error", {"message": str(exc)})
        finally:
            if wav_writer is not None:
                try:
                    wav_writer.close()
                except Exception:
                    pass

    def _enqueue_job(self, job: dict[str, Any]) -> None:
        try:
            self._job_queue.put_nowait(job)
        except queue.Full:
            # Never drop final jobs; evict oldest partial if full
            if job["kind"] == "final":
                try:
                    self._job_queue.get_nowait()
                except queue.Empty:
                    pass
                try:
                    self._job_queue.put_nowait(job)
                except queue.Full:
                    pass

    def _asr_worker_loop(self) -> None:
        while True:
            job = self._job_queue.get()
            if job is None:
                break
            try:
                settings = self.db.get_settings()
                asr_cfg = settings["asr"]
                provider = self.asr_registry.get(asr_cfg.get("provider", "faster-whisper"))
                model_name = asr_cfg.get("realtime_model", "large-v3-turbo")

                res = provider.transcribe_array(
                    job["audio"],
                    model_name=model_name,
                    language=self._source_lang,
                    beam_size=int(asr_cfg.get("beam_size_realtime", 1)),
                    device=asr_cfg.get("device", "auto"),
                    compute_type=asr_cfg.get("compute_type", "auto"),
                )
                text = " ".join(s.text.strip() for s in res.segments if s.text.strip()).strip()
                if not text:
                    if job["kind"] == "final":
                        self.ws_hub.broadcast_threadsafe("subtitle_partial", {"draft_id": job["draft_id"], "text": ""})
                    continue

                if job["kind"] == "partial":
                    self.ws_hub.broadcast_threadsafe(
                        "subtitle_partial",
                        {
                            "draft_id": job["draft_id"],
                            "text": text,
                            "language": res.language,
                        },
                    )
                else:
                    self._handle_final_segment(job, text, res.language)
            except Exception as exc:
                logger.exception("Realtime ASR worker error: %s", exc)
                self.ws_hub.broadcast_threadsafe("realtime_error", {"message": f"识别出错: {exc}"})

    def _handle_final_segment(self, job: dict[str, Any], text: str, detected_lang: str) -> None:
        session_created = False
        with self._lock:
            if self._session_id is None:
                self._session_id = self.db.create_realtime_session(
                    app_name=self._app_name,
                    pid=self._pid,
                    capture_mode=self._mode,
                    source_lang=self._source_lang,
                    target_lang=self._target_lang,
                    audio_path=self._audio_path,
                    started_at=self._started_at,
                )
                session_created = True
            session_id = self._session_id
            self._seq += 1
            seq = self._seq
            st_snapshot = self.status() if session_created else None

        if st_snapshot is not None:
            self.ws_hub.broadcast_threadsafe("realtime_status", st_snapshot)

        seg = self.db.add_realtime_segment(
            session_id=session_id,
            seq=seq,
            start_ms=max(0, int(job["start_ms"])),
            end_ms=max(0, int(job["end_ms"])),
            wall_time=job["wall_time"],
            source_text=text,
            translated_text="",
            language=detected_lang,
        )

        # Immediately broadcast finalized source text (clears draft)
        self.ws_hub.broadcast_threadsafe(
            "subtitle_final",
            {
                **seg,
                "draft_id": job["draft_id"],
                "translating": True,
            },
        )

        settings = self.db.get_settings()
        tr_cfg = settings["translation"]
        if not tr_cfg.get("enabled", True):
            return

        if self._loop and self._loop.is_running():
            asyncio.run_coroutine_threadsafe(
                self._translate_and_broadcast(seg, detected_lang, tr_cfg),
                self._loop,
            )

    async def _translate_and_broadcast(
        self, seg: dict[str, Any], detected_lang: str, tr_cfg: dict[str, Any]
    ) -> None:
        try:
            translated = await self.translator.translate_single(
                seg["source_text"],
                profile=tr_cfg["realtime"],
                target_language=self._target_lang,
                source_language=detected_lang,
                context_history=list(self._recent_context),
                glossary=self._glossary,
            )
            if translated:
                self.db.update_realtime_segment_translation(seg["id"], translated)
                self._recent_context.append((seg["source_text"], translated))
                if len(self._recent_context) > 6:
                    self._recent_context.pop(0)
                await self.ws_hub.broadcast(
                    "subtitle_translation",
                    {
                        "id": seg["id"],
                        "session_id": seg["session_id"],
                        "seq": seg["seq"],
                        "source_text": seg["source_text"],
                        "translated_text": translated,
                        "language": detected_lang,
                    },
                )
        except Exception as exc:
            logger.warning("Realtime translation failed: %s", exc)
            await self.ws_hub.broadcast(
                "subtitle_translation",
                {
                    "id": seg["id"],
                    "session_id": seg["session_id"],
                    "seq": seg["seq"],
                    "source_text": seg["source_text"],
                    "translated_text": "",
                    "translation_error": str(exc),
                },
            )
