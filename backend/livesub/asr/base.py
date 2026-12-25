from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Callable, Optional

import numpy as np


@dataclass
class TranscriptWord:
    start: float
    end: float
    word: str
    probability: float = 1.0


@dataclass
class TranscriptSegment:
    start: float
    end: float
    text: str
    language: str = ""
    words: list[TranscriptWord] = field(default_factory=list)
    speaker: str = ""


@dataclass
class TranscriptionResult:
    segments: list[TranscriptSegment]
    language: str
    language_probability: float = 1.0
    duration: float = 0.0


@dataclass
class ProviderInfo:
    id: str
    name: str
    available: bool
    description: str
    models: list[str]
    supports_word_timestamps: bool = True


class ASRProvider(ABC):
    """Unified interface for pluggable local ASR engines."""

    @abstractmethod
    def info(self) -> ProviderInfo:
        ...

    @abstractmethod
    def ensure_loaded(self, model_name: str, device: str = "auto", compute_type: str = "auto") -> None:
        ...

    @abstractmethod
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
        ...

    @abstractmethod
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
        ...

    @abstractmethod
    def unload(self) -> None:
        ...
