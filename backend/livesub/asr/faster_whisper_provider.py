from __future__ import annotations

import logging
import threading
from typing import Callable, Optional

import numpy as np

from ..config import MODELS_DIR, setup_cuda_dll_paths
from .base import (
    ASRProvider,
    ProviderInfo,
    TranscriptionResult,
    TranscriptSegment,
    TranscriptWord,
)

logger = logging.getLogger(__name__)


class TranscriptionInterrupted(Exception):
    """Raised when background transcription yields for real-time preemption or user pause/cancel."""

    def __init__(self, reason: str, partial_result: TranscriptionResult) -> None:
        super().__init__(reason)
        self.reason = reason
        self.partial_result = partial_result


def _detect_device_and_compute(device: str, compute_type: str) -> tuple[str, str]:
    setup_cuda_dll_paths()
    resolved_device = device
    if resolved_device == "auto":
        try:
            import ctranslate2

            if ctranslate2.get_cuda_device_count() > 0:
                resolved_device = "cuda"
            else:
                resolved_device = "cpu"
        except Exception:
            resolved_device = "cpu"

    resolved_compute = compute_type
    if resolved_compute == "auto":
        resolved_compute = "float16" if resolved_device == "cuda" else "int8"

    return resolved_device, resolved_compute


class FasterWhisperProvider(ASRProvider):
    """Faster-Whisper (CTranslate2) local ASR provider with GPU acceleration and CPU fallback."""

    SUPPORTED_MODELS = [
        "large-v3-turbo",
        "large-v3",
        "medium",
        "small",
        "base",
        "tiny",
    ]

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._model = None
        self._loaded_key: Optional[tuple[str, str, str]] = None

    def info(self) -> ProviderInfo:
        return ProviderInfo(
            id="faster-whisper",
            name="Faster-Whisper (CTranslate2)",
            available=True,
            description="高精度多语种本地识别引擎，原生支持 GPU 加速、VAD 抗幻觉与词级时间戳。",
            models=list(self.SUPPORTED_MODELS),
            supports_word_timestamps=True,
        )

    def ensure_loaded(self, model_name: str, device: str = "auto", compute_type: str = "auto") -> None:
        resolved_device, resolved_compute = _detect_device_and_compute(device, compute_type)
        key = (model_name, resolved_device, resolved_compute)
        with self._lock:
            if self._model is not None and self._loaded_key == key:
                return

            from faster_whisper import WhisperModel

            MODELS_DIR.mkdir(parents=True, exist_ok=True)
            logger.info("Loading Faster-Whisper model=%s device=%s compute=%s", model_name, resolved_device, resolved_compute)
            try:
                self._model = WhisperModel(
                    model_name,
                    device=resolved_device,
                    compute_type=resolved_compute,
                    download_root=str(MODELS_DIR),
                )
                self._loaded_key = key
            except Exception as exc:
                if resolved_device == "cuda":
                    logger.warning("CUDA load failed (%s), falling back to CPU int8", exc)
                    self._model = WhisperModel(
                        model_name,
                        device="cpu",
                        compute_type="int8",
                        download_root=str(MODELS_DIR),
                    )
                    self._loaded_key = (model_name, "cpu", "int8")
                else:
                    raise

    def transcribe_array(
        self,
        audio_16k: np.ndarray,
        *,
        model_name: str,
        language: Optional[str] = None,
        beam_size: int = 1,
        device: str = "auto",
        compute_type: str = "auto",
        initial_prompt: Optional[str] = None,
    ) -> TranscriptionResult:
        self.ensure_loaded(model_name, device=device, compute_type=compute_type)
        lang_arg = None if (not language or language == "auto") else language

        with self._lock:
            assert self._model is not None
            try:
                segments_iter, info = self._model.transcribe(
                    audio_16k.astype(np.float32),
                    language=lang_arg,
                    beam_size=beam_size,
                    vad_filter=True,
                    vad_parameters={"min_silence_duration_ms": 300, "threshold": 0.45},
                    condition_on_previous_text=False,
                    no_speech_threshold=0.6,
                    initial_prompt=initial_prompt,
                )
                segs: list[TranscriptSegment] = []
                for s in segments_iter:
                    txt = (s.text or "").strip()
                    if not txt:
                        continue
                    segs.append(
                        TranscriptSegment(
                            start=float(s.start),
                            end=float(s.end),
                            text=txt,
                            language=info.language or "",
                        )
                    )
            except Exception as exc:
                # If CUDA runtime error occurs on an unsupported GPU arch, fall back cleanly to CPU once
                if self._loaded_key and self._loaded_key[1] == "cuda":
                    logger.warning("CUDA transcribe failed (%s), reloading on CPU int8", exc)
                    self.unload()
                    self.ensure_loaded(model_name, device="cpu", compute_type="int8")
                    return self.transcribe_array(
                        audio_16k,
                        model_name=model_name,
                        language=language,
                        beam_size=beam_size,
                        device="cpu",
                        compute_type="int8",
                        initial_prompt=initial_prompt,
                    )
                raise

        return TranscriptionResult(
            segments=segs,
            language=info.language or "",
            language_probability=float(getattr(info, "language_probability", 1.0)),
            duration=float(getattr(info, "duration", len(audio_16k) / 16000.0)),
        )

    def transcribe_file(
        self,
        audio_path: str,
        *,
        model_name: str,
        language: Optional[str] = None,
        beam_size: int = 5,
        device: str = "auto",
        compute_type: str = "auto",
        word_timestamps: bool = True,
        on_segment: Optional[Callable[[TranscriptSegment, float], None]] = None,
        should_pause_or_cancel: Optional[Callable[[], Optional[str]]] = None,
    ) -> TranscriptionResult:
        self.ensure_loaded(model_name, device=device, compute_type=compute_type)
        lang_arg = None if (not language or language == "auto") else language

        with self._lock:
            assert self._model is not None
            segments_iter, info = self._model.transcribe(
                audio_path,
                language=lang_arg,
                beam_size=beam_size,
                word_timestamps=word_timestamps,
                vad_filter=True,
                vad_parameters={"min_silence_duration_ms": 500, "speech_pad_ms": 250},
                condition_on_previous_text=False,
                no_speech_threshold=0.6,
                repetition_penalty=1.08,
            )
            duration = float(getattr(info, "duration", 0.0) or 0.0)
            detected_lang = info.language or ""
            lang_prob = float(getattr(info, "language_probability", 1.0))

            segs: list[TranscriptSegment] = []
            for s in segments_iter:
                txt = (s.text or "").strip()
                if txt:
                    words = [
                        TranscriptWord(
                            start=float(w.start),
                            end=float(w.end),
                            word=w.word,
                            probability=float(getattr(w, "probability", 1.0)),
                        )
                        for w in (s.words or [])
                    ]
                    seg = TranscriptSegment(
                        start=float(s.start),
                        end=float(s.end),
                        text=txt,
                        language=detected_lang,
                        words=words,
                    )
                    segs.append(seg)
                    if on_segment:
                        pct = min(1.0, seg.end / duration) if duration > 0 else 0.0
                        on_segment(seg, pct)

                if should_pause_or_cancel:
                    reason = should_pause_or_cancel()
                    if reason:
                        partial = TranscriptionResult(
                            segments=segs,
                            language=detected_lang,
                            language_probability=lang_prob,
                            duration=duration,
                        )
                        raise TranscriptionInterrupted(reason, partial)

        return TranscriptionResult(
            segments=segs,
            language=detected_lang,
            language_probability=lang_prob,
            duration=duration,
        )

    def unload(self) -> None:
        with self._lock:
            self._model = None
            self._loaded_key = None
