from __future__ import annotations

from typing import Any, Literal, Optional
from pydantic import BaseModel, Field


class AudioAppInfo(BaseModel):
    pid: int
    name: str
    title: str
    exe: str = ""
    has_audio: bool = False
    audio_state: str = "none"  # active | inactive | none


class RealtimeStartRequest(BaseModel):
    mode: Literal["process", "system"] = "process"
    pid: Optional[int] = None
    app_name: str = ""
    source_language: Optional[str] = None
    target_language: Optional[str] = None
    record_audio: Optional[bool] = None
    glossary_id: Optional[int] = None


class RealtimeStatusResponse(BaseModel):
    running: bool
    session_id: Optional[int] = None
    mode: str = "process"
    pid: Optional[int] = None
    app_name: str = ""
    record_audio: bool = False
    started_at: Optional[str] = None
    segment_count: int = 0
    error: Optional[str] = None


class SessionSegmentOut(BaseModel):
    id: int
    session_id: int
    seq: int
    start_ms: int
    end_ms: int
    wall_time: str
    source_text: str
    translated_text: str
    language: str = ""


class SessionSummaryOut(BaseModel):
    id: int
    app_name: str
    pid: Optional[int] = None
    capture_mode: str
    source_lang: str
    target_lang: str
    started_at: str
    ended_at: Optional[str] = None
    audio_path: Optional[str] = None
    status: str
    segment_count: int = 0
    preview: str = ""
    artifact_count: int = 0


class SessionArtifactOut(BaseModel):
    name: str
    path: str
    size_bytes: int
    ext: str
    updated_at: str
    is_text: bool = True


class GlossaryTerm(BaseModel):
    src: str
    dst: str


class GlossaryCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    description: str = ""
    style_prompt: str = ""
    terms: list[GlossaryTerm] = Field(default_factory=list)


class GlossaryOut(GlossaryCreate):
    id: int
    created_at: str
    updated_at: str


class VideoTaskOptions(BaseModel):
    source_language: str = "auto"
    target_language: str = "zh-CN"
    translate: bool = True
    output_format: Literal["srt", "ass", "both"] = "srt"
    bilingual: bool = True
    mux_soft_sub: bool = False
    burn_hard_sub: bool = False
    diarization: bool = False
    num_speakers: Optional[int] = None
    glossary_id: Optional[int] = None
    download_mode: Literal["video", "audio"] = "video"
    output_dir: Optional[str] = None
    skip_existing: bool = True


class LocalPathsTaskRequest(BaseModel):
    paths: list[str]
    recursive: bool = False
    options: VideoTaskOptions = Field(default_factory=VideoTaskOptions)


class UrlTaskRequest(BaseModel):
    url: str
    options: VideoTaskOptions = Field(default_factory=VideoTaskOptions)


class VideoSubtitleSegment(BaseModel):
    index: int
    start: float
    end: float
    text: str
    translated: str = ""
    speaker: str = ""


class VideoSegmentsUpdateRequest(BaseModel):
    segments: list[VideoSubtitleSegment]
    reexport: bool = True
    mux_soft_sub: bool = False
    burn_hard_sub: bool = False


class VideoTaskOut(BaseModel):
    id: int
    source_type: str
    source_input: str
    video_path: Optional[str] = None
    title: str
    status: str
    stage_message: str = ""
    progress: float = 0.0
    options: dict[str, Any] = Field(default_factory=dict)
    output_files: list[str] = Field(default_factory=list)
    segment_count: int = 0
    error_message: Optional[str] = None
    created_at: str
    updated_at: str


class WatchFolderCreate(BaseModel):
    folder_path: str
    enabled: bool = True
    recursive: bool = True
    options: VideoTaskOptions = Field(default_factory=VideoTaskOptions)


class WatchFolderUpdate(BaseModel):
    enabled: Optional[bool] = None
    recursive: Optional[bool] = None
    options: Optional[VideoTaskOptions] = None


class WatchFolderOut(BaseModel):
    id: int
    folder_path: str
    enabled: bool
    recursive: bool
    options: dict[str, Any] = Field(default_factory=dict)
    last_scan_at: Optional[str] = None
    created_at: str


class LLMTestRequest(BaseModel):
    base_url: str
    api_key: str = ""
    model: str
    timeout_sec: float = 15.0


class OverlayPreviewRequest(BaseModel):
    active: bool = True
    overlay: dict[str, Any] = Field(default_factory=dict)
    force_hidden_bg: bool = False


class PromptTemplateCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    category: str = Field(default="通用", max_length=60)
    description: str = Field(default="", max_length=300)
    recommended_fmt: Literal["md", "txt", "srt", "ass"] = "md"
    content: str = Field(..., min_length=1)


class PromptTemplateOut(PromptTemplateCreate):
    id: int
    slug: Optional[str] = None
    is_builtin: bool = False
    sort_order: int = 100
    created_at: str
    updated_at: str


class AgentExportRequest(BaseModel):
    fmt: Literal["md", "txt"] = "md"
    mode: Literal["bilingual", "translated", "original"] = "bilingual"
    timestamp: Literal["relative", "wall", "none"] = "relative"
    prompt_text: str = Field(..., min_length=1)
    template_name: str = ""
