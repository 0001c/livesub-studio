import React, { useEffect, useRef, useState } from "react";
import { Play, RefreshCw, Square, Volume2, Radio, Mic } from "lucide-react";
import { api, AudioAppInfo, formatMs, Glossary, RealtimeStatus, SessionSegment } from "../api";

interface Props {
  status: RealtimeStatus | null;
  liveSegments: SessionSegment[];
  partialText: string;
  glossaries: Glossary[];
  onRefreshStatus: () => void;
  notify: (msg: string) => void;
}

export const LivePanel: React.FC<Props> = ({
  status,
  liveSegments,
  partialText,
  glossaries,
  onRefreshStatus,
  notify,
}) => {
  const [apps, setApps] = useState<AudioAppInfo[]>([]);
  const [selectedTarget, setSelectedTarget] = useState<string>("system");
  const [sourceLang, setSourceLang] = useState<string>("auto");
  const [recordAudio, setRecordAudio] = useState<boolean>(false);
  const [glossaryId, setGlossaryId] = useState<string>("");
  const [loading, setLoading] = useState(false);
  const streamRef = useRef<HTMLDivElement>(null);

  const loadApps = async () => {
    try {
      const list = await api.listApps();
      setApps(list);
      if (list.length > 0 && selectedTarget === "system") {
        const active = list.find((a) => a.audio_state === "active") || list[0];
        if (active) setSelectedTarget(`pid:${active.pid}`);
      }
    } catch (e: any) {
      notify(`获取应用列表失败：${e.message}`);
    }
  };

  useEffect(() => {
    loadApps();
  }, []);

  useEffect(() => {
    if (streamRef.current) {
      streamRef.current.scrollTop = streamRef.current.scrollHeight;
    }
  }, [liveSegments.length, partialText]);

  const handleStart = async () => {
    setLoading(true);
    try {
      let payload: Record<string, any> = {
        mode: "system",
        pid: null,
        app_name: "系统全局音频",
        source_language: sourceLang,
        record_audio: recordAudio,
        glossary_id: glossaryId ? Number(glossaryId) : null,
      };
      if (selectedTarget.startsWith("pid:")) {
        const pid = Number(selectedTarget.slice(4));
        const app = apps.find((a) => a.pid === pid);
        payload = {
          ...payload,
          mode: "process",
          pid,
          app_name: app ? `${app.name}` : `PID ${pid}`,
        };
      }
      await api.startRealtime(payload);
      onRefreshStatus();
      notify(`已开始实时监听：${payload.app_name}`);
    } catch (e: any) {
      notify(`启动监听失败：${e.message}`);
    } finally {
      setLoading(false);
    }
  };

  const handleStop = async () => {
    setLoading(true);
    try {
      const res = await api.stopRealtime();
      onRefreshStatus();
      if (!res.session_id && res.segment_count === 0) {
        notify("已停止实时监听（未识别到内容，默认未保存空会话）");
      } else {
        notify("已停止实时监听，字幕会话已自动归档");
      }
    } catch (e: any) {
      notify(`停止失败：${e.message}`);
    } finally {
      setLoading(false);
    }
  };

  const running = Boolean(status?.running);

  return (
    <div className="stack-lg">
      <div className="page-header">
        <div>
          <h1 className="page-title">实时进程字幕监听</h1>
          <p className="page-desc">
            原生 WASAPI 按进程树捕获音频（可直接在桌面悬浮窗用「🎯 吸管」点选任意窗口），自动识别并翻译归档。
          </p>
        </div>
        <div>
          {running ? (
            <span className="pill pill-success">
              <Radio size={13} /> 监听中 · {status?.app_name}
            </span>
          ) : (
            <span className="pill pill-neutral">待机</span>
          )}
        </div>
      </div>

      <div className="panel stack-md">
        <div className="grid-3">
          <div className="field">
            <label>监听音频源（支持按进程树隔离）</label>
            <div className="row-wrap" style={{ flexWrap: "nowrap" }}>
              <select
                className="select"
                value={selectedTarget}
                onChange={(e) => setSelectedTarget(e.target.value)}
                disabled={running}
              >
                {apps.map((a) => (
                  <option key={a.pid} value={`pid:${a.pid}`}>
                    {a.audio_state === "active" ? "🔊 " : a.has_audio ? "🔉 " : "🪟 "}
                    {a.name} — {a.title.slice(0, 34)} (PID {a.pid})
                  </option>
                ))}
                <option value="system">🖥️ 系统全局音频（兜底回环）</option>
              </select>
              <button className="btn" onClick={loadApps} title="刷新进程列表" disabled={running}>
                <RefreshCw size={14} />
              </button>
            </div>
          </div>

          <div className="field">
            <label>源语言</label>
            <select
              className="select"
              value={sourceLang}
              onChange={(e) => setSourceLang(e.target.value)}
              disabled={running}
            >
              <option value="auto">自动检测（英/日/韩/中）</option>
              <option value="en">英语 (English)</option>
              <option value="ja">日语 (日本語)</option>
              <option value="ko">韩语 (한국어)</option>
              <option value="zh">中文 (Chinese)</option>
            </select>
          </div>

          <div className="field">
            <label>应用术语表（可选）</label>
            <select
              className="select"
              value={glossaryId}
              onChange={(e) => setGlossaryId(e.target.value)}
              disabled={running}
            >
              <option value="">不使用术语表</option>
              {glossaries.map((g) => (
                <option key={g.id} value={String(g.id)}>
                  {g.name} ({g.terms.length} 词条)
                </option>
              ))}
            </select>
          </div>
        </div>

        <div className="row-wrap" style={{ justifyContent: "space-between" }}>
          <label className="checkbox-row">
            <input
              type="checkbox"
              checked={recordAudio}
              onChange={(e) => setRecordAudio(e.target.checked)}
              disabled={running}
            />
            <Mic size={14} /> 同时保存本次监听音频（WAV，默认关闭）
          </label>

          <div className="row-wrap">
            {!running ? (
              <button className="btn btn-primary" onClick={handleStart} disabled={loading}>
                <Play size={14} /> 开始实时监听
              </button>
            ) : (
              <button className="btn btn-danger" onClick={handleStop} disabled={loading}>
                <Square size={14} /> 停止监听
              </button>
            )}
          </div>
        </div>
      </div>

      <div className="panel stack-md">
        <div className="row-wrap" style={{ justifyContent: "space-between" }}>
          <h2 className="panel-title" style={{ margin: 0 }}>
            <Volume2 size={16} /> 实时双语字幕流
          </h2>
          <span style={{ fontSize: 12, color: "var(--text-muted)" }}>
            共 {liveSegments.length} 条（已实时增量写入 SQLite，防崩溃丢记录）
          </span>
        </div>

        <div className="transcript-stream" ref={streamRef}>
          {liveSegments.length === 0 && !partialText ? (
            <div className="empty-state">
              {running
                ? "正在监听音频流，检测到人声后将每 ~0.8 秒刷新原文草稿并在停顿时自动翻译…"
                : "尚未开始监听。点击上方「开始实时监听」或在桌面悬浮字幕条直接操作。"}
            </div>
          ) : (
            <>
              {liveSegments.map((seg) => (
                <div className="sub-row" key={seg.id}>
                  <div className="sub-ts tabular">{formatMs(seg.start_ms)}</div>
                  <div>
                    <div className="sub-trans">
                      {seg.translated_text || (
                        <span style={{ color: "var(--text-muted)", fontWeight: 400 }}>翻译中…</span>
                      )}
                    </div>
                    <div className="sub-orig">{seg.source_text}</div>
                  </div>
                </div>
              ))}
              {partialText && (
                <div className="sub-row draft">
                  <div className="sub-ts tabular">实时草稿</div>
                  <div style={{ color: "var(--accent)", fontStyle: "italic" }}>⋯ {partialText}</div>
                </div>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  );
};
