from __future__ import annotations

from typing import Optional
import numpy as np


class StreamingVAD:
    """
    Hybrid Silero-ONNX (bundled with faster-whisper) + RMS energy VAD for 16kHz float32 audio.
    Gracefully falls back to calibrated RMS energy if ONNX VAD is unavailable.
    """

    def __init__(self, speech_threshold: float = 0.42, rms_floor: float = 0.008) -> None:
        self.speech_threshold = speech_threshold
        self.rms_floor = rms_floor
        self._silero_model = None
        self._silero_available = False
        self._init_silero()

    def _init_silero(self) -> None:
        try:
            from faster_whisper.vad import get_vad_model

            self._silero_model = get_vad_model()
            self._silero_available = True
        except Exception:
            self._silero_available = False

    def is_speech(self, audio_16k: np.ndarray) -> bool:
        """Return True if the given 16kHz float32 audio chunk contains speech."""
        if audio_16k.size == 0:
            return False

        rms = float(np.sqrt(np.mean(np.square(audio_16k), dtype=np.float64)))
        if rms < self.rms_floor * 0.5:
            return False

        if self._silero_available and self._silero_model is not None and audio_16k.size >= 512:
            try:
                # Silero ONNX in faster-whisper accepts 16kHz waveform and returns frame probabilities
                probs = self._silero_model(audio_16k.astype(np.float32))
                if isinstance(probs, np.ndarray) and probs.size > 0:
                    return float(np.max(probs)) >= self.speech_threshold
            except Exception:
                pass

        return rms >= self.rms_floor

    def speech_probability(self, audio_16k: np.ndarray) -> float:
        if audio_16k.size == 0:
            return 0.0
        rms = float(np.sqrt(np.mean(np.square(audio_16k), dtype=np.float64)))
        if rms < self.rms_floor * 0.4:
            return 0.0
        if self._silero_available and self._silero_model is not None and audio_16k.size >= 512:
            try:
                probs = self._silero_model(audio_16k.astype(np.float32))
                if isinstance(probs, np.ndarray) and probs.size > 0:
                    return float(np.max(probs))
            except Exception:
                pass
        return min(1.0, rms / (self.rms_floor * 2.5))
