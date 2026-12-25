from __future__ import annotations

import subprocess
import time
import wave
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from livesub.api.ws_manager import WebSocketHub
from livesub.asr.base import ASRProvider, ProviderInfo, TranscriptionResult, TranscriptSegment, TranscriptWord
from livesub.asr.faster_whisper_provider import TranscriptionInterrupted
from livesub.asr.registry import ASRRegistry
from livesub.config import setup_cuda_dll_paths
from livesub.db import Database
from livesub.main import create_app
from livesub.translate.batch_translator import _parse_batch_response
from livesub.video.diarization import assign_speakers_offline
from livesub.video.ffmpeg_ops import extract_audio_16k_wav, find_ffmpeg, mux_soft_subtitle
from livesub.video.formats import render_ass, render_markdown, render_srt, render_txt
from livesub.video.reflow import is_hallucination, reflow_segments
from livesub.video.scheduler import VideoTaskScheduler


def test_setup_cuda_dll_paths_idempotent() -> None:
    import os

    setup_cuda_dll_paths()
    path_after_first = os.environ.get("PATH", "")
    for _ in range(500):
        setup_cuda_dll_paths()
    assert os.environ.get("PATH", "") == path_after_first
    assert len(path_after_first) < 32767


def test_reflow_and_anti_hallucination() -> None:
    assert is_hallucination("Thank you for watching!")
    assert is_hallucination("ご視聴ありがとうございました。")
    assert is_hallucination("ha ha ha ha ha ha ha ha ha")
    assert not is_hallucination("Welcome back to today's engineering deep dive.")

    words = [
        TranscriptWord(0.0, 0.4, "Hello"),
        TranscriptWord(0.4, 0.8, " everyone."),
        TranscriptWord(1.5, 2.0, " Today"),
        TranscriptWord(2.0, 2.5, " we"),
        TranscriptWord(2.5, 3.0, " build"),
        TranscriptWord(3.0, 3.5, " a"),
        TranscriptWord(3.5, 4.0, " local"),
        TranscriptWord(4.0, 4.6, " subtitle"),
        TranscriptWord(4.6, 5.2, " tool."),
    ]
    raw = [
        TranscriptSegment(start=0.0, end=5.2, text="Hello everyone. Today we build a local subtitle tool.", words=words),
        TranscriptSegment(start=5.5, end=6.2, text="Thank you for watching!"),
    ]
    out = reflow_segments(raw, max_chars_per_line=28, max_segment_duration=4.0)
    assert len(out) >= 2
    assert all("Thank you" not in seg["text"] for seg in out)
    # Monotonic non-overlapping timestamps
    for i in range(1, len(out)):
        assert out[i]["start"] >= out[i - 1]["end"]


def test_offline_speaker_diarization_two_voices(tmp_path: Path) -> None:
    sr = 16000
    t = np.linspace(0, 1.0, sr, endpoint=False)
    # Two distinct spectral profiles (low male-like harmonic stack vs high bright formant stack)
    voice_a = (0.45 * np.sin(2 * np.pi * 130 * t) + 0.25 * np.sin(2 * np.pi * 260 * t) + 0.1 * np.sin(2 * np.pi * 390 * t))
    voice_b = (0.40 * np.sin(2 * np.pi * 340 * t) + 0.30 * np.sin(2 * np.pi * 1100 * t) + 0.2 * np.sin(2 * np.pi * 2400 * t))
    full = np.concatenate([voice_a, voice_b, voice_a, voice_b])
    pcm = np.clip(full * 30000, -32768, 32767).astype(np.int16)

    wav_file = tmp_path / "two_speakers.wav"
    with wave.open(str(wav_file), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())

    segs = [
        {"index": 1, "start": 0.0, "end": 1.0, "text": "Hi", "translated": "", "speaker": ""},
        {"index": 2, "start": 1.0, "end": 2.0, "text": "Hello", "translated": "", "speaker": ""},
        {"index": 3, "start": 2.0, "end": 3.0, "text": "How are you", "translated": "", "speaker": ""},
        {"index": 4, "start": 3.0, "end": 4.0, "text": "Great thanks", "translated": "", "speaker": ""},
    ]
    out = assign_speakers_offline(str(wav_file), segs, num_speakers=2)
    assert out[0]["speaker"] == "说话人1"
    assert out[1]["speaker"] == "说话人2"
    assert out[2]["speaker"] == out[0]["speaker"]
    assert out[3]["speaker"] == out[1]["speaker"]


def test_subtitle_exporters() -> None:
    segs = [
        {
            "start_ms": 1200,
            "end_ms": 3800,
            "wall_time": "2026-12-08T16:00:01+08:00",
            "source_text": "Good morning",
            "translated_text": "早上好",
            "speaker": "说话人1",
        }
    ]
    srt = render_srt(segs, mode="bilingual", time_unit="ms")
    assert "00:00:01,200 --> 00:00:03,800" in srt
    assert "[说话人1] 早上好" in srt
    assert "[说话人1] Good morning" in srt

    ass = render_ass(segs, title="Demo", mode="bilingual", time_unit="ms")
    assert "[V4+ Styles]" in ass
    assert "Dialogue: 1,0:00:01.20,0:00:03.80,Translated" in ass

    txt = render_txt(segs, mode="bilingual", timestamp_mode="wall")
    assert "[16:00:01]" in txt and "早上好" in txt

    md = render_markdown({"app_name": "Edge", "started_at": "2026-12-08T16:00:00"}, segs)
    assert "# Edge" in md and "**早上好**" in md


def test_batch_translator_parser() -> None:
    raw_json = '```json\n{"1": "你好", "2": "世界"}\n```'
    assert _parse_batch_response(raw_json, 2) == ["你好", "世界"]

    raw_lines = "1. 第一句\n2. 第二句\n3. 第三句"
    assert _parse_batch_response(raw_lines, 3) == ["第一句", "第二句", "第三句"]


def test_ffmpeg_extract_and_soft_mux(tmp_path: Path) -> None:
    ffmpeg = find_ffmpeg()
    sample_mp4 = tmp_path / "sample.mp4"
    subprocess.run(
        [
            ffmpeg, "-y",
            "-f", "lavfi", "-i", "color=c=black:s=320x180:d=1.5",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=1.5",
            "-c:v", "libx264", "-t", "1.5", "-pix_fmt", "yuv420p",
            "-c:a", "aac",
            str(sample_mp4),
        ],
        check=True,
        capture_output=True,
    )
    wav_out = tmp_path / "out.wav"
    extract_audio_16k_wav(str(sample_mp4), str(wav_out))
    assert wav_out.exists() and wav_out.stat().st_size > 1000

    srt_file = tmp_path / "sample.srt"
    srt_file.write_text("1\n00:00:00,000 --> 00:00:01,200\n你好世界\nHello world\n", encoding="utf-8")
    mkv_out = tmp_path / "sample_softsub.mkv"
    mux_soft_subtitle(str(sample_mp4), str(srt_file), str(mkv_out))
    assert mkv_out.exists() and mkv_out.stat().st_size > 1000


class _MockPreemptASR(ASRProvider):
    def __init__(self) -> None:
        self.calls = 0

    def info(self) -> ProviderInfo:
        return ProviderInfo("faster-whisper", "Mock", True, "mock", ["tiny"])

    def ensure_loaded(self, model_name: str, device: str = "auto", compute_type: str = "auto") -> None:
        pass

    def transcribe_array(self, audio_16k, **kwargs) -> TranscriptionResult:
        return TranscriptionResult([], "en")

    def transcribe_file(self, audio_path: str, **kwargs) -> TranscriptionResult:
        self.calls += 1
        cb = kwargs.get("should_pause_or_cancel")
        seg1 = TranscriptSegment(0.0, 0.7, "First part.", language="en")
        if self.calls == 1:
            # Simulate realtime interruption right after first segment
            if cb:
                for _ in range(20):
                    reason = cb()
                    if reason:
                        raise TranscriptionInterrupted(reason, TranscriptionResult([seg1], "en", 1.0, 1.5))
                    time.sleep(0.05)
        seg2 = TranscriptSegment(0.0, 0.7, "Second part.", language="en")
        return TranscriptionResult([seg2], "en", 1.0, 0.8)

    def unload(self) -> None:
        pass


def test_gpu_preemption_pause_and_resume(tmp_path: Path) -> None:
    ffmpeg = find_ffmpeg()
    sample_mp4 = tmp_path / "clip.mp4"
    subprocess.run(
        [
            ffmpeg, "-y",
            "-f", "lavfi", "-i", "sine=frequency=330:duration=1.5",
            "-c:a", "aac",
            str(sample_mp4),
        ],
        check=True,
        capture_output=True,
    )

    db = Database(db_path=tmp_path / "test.db")
    reg = ASRRegistry()
    mock_asr = _MockPreemptASR()
    reg.register(mock_asr)
    hub = WebSocketHub()
    sched = VideoTaskScheduler(db=db, asr_registry=reg, ws_hub=hub)

    task = db.create_video_task(
        source_type="local",
        source_input=str(sample_mp4),
        video_path=str(sample_mp4),
        title="clip.mp4",
        options={"translate": False, "output_format": "srt", "bilingual": False},
    )
    sched.start()
    try:
        # Wait until transcription begins, then activate realtime preemption
        time.sleep(0.35)
        sched.set_realtime_active(True)
        paused_seen = False
        for _ in range(40):
            cur = db.get_video_task(task["id"])
            if cur and cur["status"] == "paused_for_realtime":
                paused_seen = True
                break
            time.sleep(0.1)
        assert paused_seen, "Expected background video task to pause for realtime listening"

        # Stop realtime -> background task should auto-resume from checkpoint and finish
        sched.set_realtime_active(False)
        completed = None
        for _ in range(60):
            cur = db.get_video_task(task["id"], include_segments=True)
            if cur and cur["status"] == "completed":
                completed = cur
                break
            time.sleep(0.1)
        assert completed is not None
        assert mock_asr.calls == 2
        assert len(completed["segments"]) == 2
        assert completed["segments"][0]["text"] == "First part."
        assert completed["segments"][1]["text"] == "Second part."
        assert (tmp_path / "clip.srt").exists()
    finally:
        sched.stop()
        db.close()


def test_fastapi_endpoints_and_spa(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "api.db", start_workers=False)
    with TestClient(app) as client:
        # Built Web UI SPA served at /
        root = client.get("/")
        assert root.status_code == 200
        assert "LiveSub Studio" in root.text

        # Health & settings
        assert client.get("/api/health").json()["ok"] is True
        patched = client.patch("/api/settings", json={"overlay": {"font_size_translated": 24}}).json()
        assert patched["overlay"]["font_size_translated"] == 24

        # Glossary CRUD
        g = client.post(
            "/api/glossaries",
            json={"name": "Anime", "description": "test", "style_prompt": "口语化", "terms": [{"src": "senpai", "dst": "前辈"}]},
        ).json()
        assert g["name"] == "Anime"
        assert len(client.get("/api/glossaries").json()) == 1

        # Realtime session persistence & export
        sid = app.state.db.create_realtime_session("Edge", 1234, "process", "en", "zh-CN")
        app.state.db.add_realtime_segment(sid, 1, 0, 2000, "2026-12-08T16:00:00+08:00", "Hello", "你好", "en")
        app.state.db.finish_realtime_session(sid)
        assert len(client.get("/api/sessions?q=你好").json()) == 1
        srt_exp = client.get(f"/api/sessions/{sid}/export?fmt=srt&mode=bilingual")
        assert srt_exp.status_code == 200 and "你好" in srt_exp.text

        # Watch folder CRUD
        watch_dir = tmp_path / "incoming"
        watch_dir.mkdir()
        wf = client.post("/api/watch-folders", json={"folder_path": str(watch_dir)}).json()
        assert wf["enabled"] is True
        assert client.delete(f"/api/watch-folders/{wf['id']}").json()["ok"] is True

        # Video task proofreader segment update
        sample_vid = tmp_path / "demo.mp4"
        sample_vid.write_bytes(b"fake")
        t = app.state.db.create_video_task("local", str(sample_vid), "demo.mp4", {"output_format": "srt", "bilingual": True}, str(sample_vid))
        updated = client.put(
            f"/api/tasks/{t['id']}/segments",
            json={
                "segments": [{"index": 1, "start": 0.0, "end": 2.0, "text": "Hi", "translated": "嗨", "speaker": "说话人1"}],
                "reexport": True,
                "mux_soft_sub": False,
                "burn_hard_sub": False,
            },
        ).json()
        assert len(updated["segments"]) == 1
        assert (tmp_path / "demo.srt").exists()


def test_overlay_preview_does_not_persist_and_prompt_templates_and_artifacts(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "feature.db", start_workers=False)
    with TestClient(app) as client:
        # 1. Default overlay settings include new auto-hide & text readability keys
        initial = client.get("/api/settings").json()
        ov = initial["overlay"]
        assert ov["auto_hide_bg"] is True
        assert ov["auto_hide_delay_sec"] == 3.0
        assert ov["text_color_translated"] == "#ffffff"
        assert ov["text_color_original"] == "#cbd5e1"
        assert ov["text_shadow_strength"] == "strong"

        # 2. Temporary preview must NOT overwrite persisted settings
        prev_res = client.post(
            "/api/settings/overlay-preview",
            json={
                "active": True,
                "overlay": {"font_size_translated": 34, "text_shadow_strength": "outline"},
                "force_hidden_bg": True,
            },
        )
        assert prev_res.status_code == 200
        assert prev_res.json()["overlay"]["font_size_translated"] == 34
        assert prev_res.json()["overlay"]["text_shadow_strength"] == "outline"
        # Persisted DB must still have original defaults
        after_preview = client.get("/api/settings").json()["overlay"]
        assert after_preview["font_size_translated"] == 21
        assert after_preview["text_shadow_strength"] == "strong"

        # Cancel preview returns persisted settings
        cancel_res = client.post("/api/settings/overlay-preview", json={"active": False})
        assert cancel_res.status_code == 200
        assert cancel_res.json()["overlay"]["font_size_translated"] == 21

        # 3. Built-in 6 prompt templates seeded with artifact save-back variables
        tpls = client.get("/api/prompt-templates").json()
        assert len(tpls) == 6
        slugs = {t["slug"] for t in tpls}
        assert slugs == {
            "meeting-minutes",
            "study-notes",
            "transcript-polish",
            "summary-chapters",
            "tech-sop",
            "interview-views",
        }
        for t in tpls:
            assert "{{filename}}" in t["content"]
            assert "{{output_path}}" in t["content"]
            assert "{{artifact_dir}}" in t["content"]

        # Create custom template
        custom = client.post(
            "/api/prompt-templates",
            json={
                "name": "自定义周报提炼",
                "category": "自定义",
                "description": "提炼周报",
                "recommended_fmt": "md",
                "content": "读取 {{filename}} 并保存到 {{output_path}}",
            },
        ).json()
        assert custom["is_builtin"] is False

        # Edit built-in template, then reset built-ins -> built-in restored, custom preserved
        first_builtin = next(t for t in tpls if t["slug"] == "meeting-minutes")
        edited = client.put(
            f"/api/prompt-templates/{first_builtin['id']}",
            json={
                "name": "临时改名",
                "category": "会议办公",
                "description": "temp",
                "recommended_fmt": "txt",
                "content": "temp content",
            },
        ).json()
        assert edited["name"] == "临时改名"

        reset_list = client.post("/api/prompt-templates/reset").json()
        assert len(reset_list) == 7
        restored = next(t for t in reset_list if t["slug"] == "meeting-minutes")
        assert restored["name"] == "会议纪要与行动项"
        assert any(t["id"] == custom["id"] for t in reset_list)

        # Delete custom template
        assert client.delete(f"/api/prompt-templates/{custom['id']}").json()["ok"] is True
        assert len(client.get("/api/prompt-templates").json()) == 6

        # 4. Agent export + Session artifacts scanning, reading, path traversal protection, deletion
        sid = app.state.db.create_realtime_session("Zoom", 4321, "process", "en", "zh-CN")
        app.state.db.add_realtime_segment(
            sid, 1, 0, 2500, "2026-12-19T18:00:00+08:00", "Let's ship the release Friday.", "我们周五发版。", "en"
        )
        app.state.db.finish_realtime_session(sid)

        agent_exp = client.post(
            f"/api/sessions/{sid}/export-agent",
            json={
                "fmt": "md",
                "mode": "bilingual",
                "timestamp": "relative",
                "prompt_text": "请整理成会议纪要并保存到项目目录。",
                "template_name": "会议纪要与行动项",
            },
        )
        assert agent_exp.status_code == 200
        assert "Agent 处理指令（会议纪要与行动项）" in agent_exp.text
        assert "我们周五发版。" in agent_exp.text
        assert "X-Export-Filename" in agent_exp.headers

        detail0 = client.get(f"/api/sessions/{sid}").json()
        art_dir = Path(detail0["artifact_dir"])
        assert detail0["artifacts"] == []

        # Simulate Agent saving processed artifacts back to the session's artifact directory
        art_dir.mkdir(parents=True, exist_ok=True)
        (art_dir / "会议纪要与行动项.md").write_text("# 会议纪要\n\n- 周五发版\n", encoding="utf-8")
        (art_dir / "notes").mkdir(exist_ok=True)
        (art_dir / "notes" / "actions.txt").write_text("Action 1: Release on Friday\n", encoding="utf-8")

        sessions_list = client.get("/api/sessions").json()
        assert sessions_list[0]["artifact_count"] == 2

        art_list = client.get(f"/api/sessions/{sid}/artifacts").json()["artifacts"]
        names = {a["name"] for a in art_list}
        assert names == {"会议纪要与行动项.md", "notes/actions.txt"}

        content_res = client.get(f"/api/sessions/{sid}/artifacts/content", params={"name": "会议纪要与行动项.md"})
        assert content_res.status_code == 200
        assert "# 会议纪要" in content_res.json()["content"]

        dl_res = client.get(f"/api/sessions/{sid}/artifacts/download", params={"name": "notes/actions.txt"})
        assert dl_res.status_code == 200
        assert "Release on Friday" in dl_res.text

        # Path traversal must be rejected
        bad_res = client.get(f"/api/sessions/{sid}/artifacts/content", params={"name": "../feature.db"})
        assert bad_res.status_code == 400

        # Delete artifact
        del_res = client.delete(f"/api/sessions/{sid}/artifacts", params={"name": "notes/actions.txt"})
        assert del_res.status_code == 200
        assert len(client.get(f"/api/sessions/{sid}/artifacts").json()["artifacts"]) == 1


def test_desktop_overlay_autohide_and_preview_logic() -> None:
    import os
    import sys

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    desktop_dir = str(Path(__file__).resolve().parents[1] / "desktop")
    if desktop_dir not in sys.path:
        sys.path.insert(0, desktop_dir)

    from PySide6.QtWidgets import QApplication
    import overlay_app

    qapp = QApplication.instance() or QApplication([])
    win = overlay_app.SubtitleOverlayWindow()
    try:
        # Stop background timers/ws so unit test is deterministic
        win._boot_timer.stop()
        win._hover_poll_timer.stop()
        win._ws_thread.stop()
        win._ws_thread.wait(500)

        # Auto-hide hides toolbar, size_grip, and card background
        win._is_pointer_interacting = lambda: False  # type: ignore[method-assign]
        win._on_auto_hide_timeout()
        assert win._chrome_hidden is True
        assert win.toolbar.isHidden() is True
        assert win.size_grip.isHidden() is True
        assert "background: transparent" in win.card.styleSheet()

        # Live preview overrides styling & injects sample text when empty
        win._on_ws_message(
            {
                "type": "overlay_preview",
                "data": {
                    "active": True,
                    "overlay": {
                        "font_size_translated": 28,
                        "text_color_translated": "#fef08a",
                        "text_shadow_strength": "outline",
                        "max_lines": 3,
                    },
                    "force_hidden_bg": False,
                },
            }
        )
        assert win._preview_active is True
        assert win.toolbar.isHidden() is False
        assert "#fef08a" in win.sub_label.text()
        assert "欢迎使用 LiveSub Studio" in win.sub_label.text()
        assert win.sub_label._shadow_strength == "outline"

        # Preview force_hidden_bg hides background/toolbar even during preview
        win._on_ws_message(
            {
                "type": "overlay_preview",
                "data": {
                    "active": True,
                    "overlay": {"text_shadow_strength": "outline"},
                    "force_hidden_bg": True,
                },
            }
        )
        assert win.toolbar.isHidden() is True
        assert "background: transparent" in win.card.styleSheet()

        # Render offscreen pixmap to ensure OutlinedSubtitleLabel paintEvent works cleanly
        pix = win.grab()
        assert pix.width() > 0 and pix.height() > 0

        # Cancel preview reverts cleanly to persisted defaults
        win._on_ws_message({"type": "overlay_preview", "data": {"active": False}})
        assert win._preview_active is False
        assert "欢迎使用 LiveSub Studio" not in win.sub_label.text()
        assert win.sub_label._shadow_strength == "strong"

        # Click-through hides chrome cleanly
        win.set_click_through(True)
        assert win._chrome_hidden is True
        assert win.toolbar.isHidden() is True
        assert "background: transparent" in win.card.styleSheet()
    finally:
        win.shutdown()
        win.close()
        qapp.processEvents()


def test_empty_realtime_sessions_not_saved_by_default(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from livesub.realtime import engine as rt_engine_mod

    class _DummyStream:
        def __init__(self, mode: str = "process", pid: int | None = None) -> None:
            self._stopped = False

        def start(self) -> None:
            pass

        def stop(self) -> None:
            self._stopped = True

        def chunks(self, chunk_ms: int = 100):
            # Yield silence until stopped
            while not self._stopped:
                time.sleep(0.02)
                yield np.zeros(1600, dtype=np.float32)

    class _DummyVAD:
        def is_speech(self, chunk: np.ndarray) -> bool:
            return False

    monkeypatch.setattr(rt_engine_mod, "WasapiAudioStream", _DummyStream)
    monkeypatch.setattr(rt_engine_mod, "StreamingVAD", _DummyVAD)
    monkeypatch.setattr(rt_engine_mod, "RECORDINGS_DIR", tmp_path / "recordings")

    app = create_app(db_path=tmp_path / "empty_sess.db", start_workers=False)
    with TestClient(app) as client:
        # Default setting must be False
        settings = client.get("/api/settings").json()
        assert settings["realtime"]["save_empty_sessions"] is False

        # 1. Start & stop with 0 recognized content -> no DB session saved, temp WAV cleaned up
        st_start = app.state.realtime.start(mode="process", pid=999, app_name="wemeetapp.exe", record_audio=True)
        assert st_start["running"] is True
        assert st_start["session_id"] is None
        wav_path = app.state.realtime._audio_path
        assert wav_path is not None
        time.sleep(0.06)
        st_stop = app.state.realtime.stop()
        assert st_stop["running"] is False
        assert st_stop["session_id"] is None
        assert st_stop["segment_count"] == 0
        assert client.get("/api/sessions").json() == []
        assert not Path(wav_path).exists()

        # 2. Start, lazily recognize a finalized segment, then stop -> session IS saved with segment
        st2 = app.state.realtime.start(mode="process", pid=999, app_name="wemeetapp.exe", record_audio=False)
        assert st2["session_id"] is None
        original_started_at = st2["started_at"]
        app.state.realtime._handle_final_segment(
            {
                "kind": "final",
                "draft_id": 1,
                "start_ms": 100,
                "end_ms": 1200,
                "wall_time": "2026-12-19T19:05:00+09:00",
            },
            "大家好，今天开始上课。",
            "zh",
        )
        st2_stop = app.state.realtime.stop()
        assert st2_stop["session_id"] is not None
        assert st2_stop["segment_count"] == 1
        sessions = client.get("/api/sessions").json()
        assert len(sessions) == 1
        assert sessions[0]["segment_count"] == 1
        assert sessions[0]["started_at"] == original_started_at

        # 3. Opt-in save_empty_sessions=True preserves 0-segment sessions
        client.patch("/api/settings", json={"realtime": {"save_empty_sessions": True}})
        st3 = app.state.realtime.start(mode="process", pid=999, app_name="wemeetapp.exe", record_audio=False)
        assert st3["session_id"] is not None
        st3_stop = app.state.realtime.stop()
        assert st3_stop["session_id"] is not None
        assert st3_stop["segment_count"] == 0
        assert len(client.get("/api/sessions").json()) == 2

        # 4. DELETE /api/sessions/empty cleans up 0-segment sessions (preserving non-empty & artifact-bearing ones)
        sid_with_art = app.state.db.create_realtime_session("KeepArt", 111, "process", "auto", "zh-CN")
        app.state.db.finish_realtime_session(sid_with_art)
        art_dir = tmp_path / "artifacts" / f"session_{sid_with_art}"
        art_dir.mkdir(parents=True, exist_ok=True)
        (art_dir / "note.md").write_text("keep me", encoding="utf-8")

        cleanup = client.delete("/api/sessions/empty").json()
        assert cleanup["ok"] is True
        assert cleanup["deleted_count"] == 1
        remaining = client.get("/api/sessions").json()
        remaining_ids = {s["id"] for s in remaining}
        assert st2_stop["session_id"] in remaining_ids
        assert sid_with_art in remaining_ids
        assert st3_stop["session_id"] not in remaining_ids

