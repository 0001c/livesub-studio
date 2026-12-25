from __future__ import annotations

from typing import Optional

from .base import ASRProvider, ProviderInfo
from .faster_whisper_provider import FasterWhisperProvider


class _StubASRProvider(ASRProvider):
    """Reserved extension slot for future pluggable ASR providers (e.g. SenseVoice, Qwen-ASR)."""

    def __init__(self, info: ProviderInfo) -> None:
        self._info = info

    def info(self) -> ProviderInfo:
        return self._info

    def ensure_loaded(self, model_name: str, device: str = "auto", compute_type: str = "auto") -> None:
        raise NotImplementedError(f"ASR 引擎 '{self._info.id}' 为预留扩展插件，尚未安装对应运行时。")

    def transcribe_array(self, audio_16k, **kwargs):
        raise NotImplementedError(f"ASR 引擎 '{self._info.id}' 尚未启用。")

    def transcribe_file(self, audio_path: str, **kwargs):
        raise NotImplementedError(f"ASR 引擎 '{self._info.id}' 尚未启用。")

    def unload(self) -> None:
        pass


class ASRRegistry:
    def __init__(self) -> None:
        self._providers: dict[str, ASRProvider] = {}
        self.register(FasterWhisperProvider())
        self.register(
            _StubASRProvider(
                ProviderInfo(
                    id="sensevoice",
                    name="SenseVoiceSmall (预留扩展)",
                    available=False,
                    description="超低延迟中日韩英语音识别引擎接口（已预留标准插件槽位，可按需接入 FunASR/ONNX）。",
                    models=["iic/SenseVoiceSmall"],
                    supports_word_timestamps=False,
                )
            )
        )
        self.register(
            _StubASRProvider(
                ProviderInfo(
                    id="qwen-asr",
                    name="Qwen-ASR (预留扩展)",
                    available=False,
                    description="新一代端到端多语种音频大模型接口（已预留标准插件槽位）。",
                    models=["Qwen2-Audio", "Qwen3-ASR"],
                    supports_word_timestamps=False,
                )
            )
        )

    def register(self, provider: ASRProvider) -> None:
        self._providers[provider.info().id] = provider

    def get(self, provider_id: Optional[str] = None) -> ASRProvider:
        key = provider_id or "faster-whisper"
        prov = self._providers.get(key)
        if prov is None or not prov.info().available:
            return self._providers["faster-whisper"]
        return prov

    def list_providers(self) -> list[dict]:
        return [
            {
                "id": p.info().id,
                "name": p.info().name,
                "available": p.info().available,
                "description": p.info().description,
                "models": p.info().models,
                "supports_word_timestamps": p.info().supports_word_timestamps,
            }
            for p in self._providers.values()
        ]
