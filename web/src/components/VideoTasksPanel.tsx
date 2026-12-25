import React, { useRef, useState } from "react";
import {
  Download,
  Edit3,
  Film,
  FolderPlus,
  Link2,
  Pause,
  Play,
  RotateCcw,
  Save,
  Trash2,
  Upload,
  X,
} from "lucide-react";
import { api, Glossary, VideoSubtitleSegment, VideoTask } from "../api";

interface Props {
  tasks: VideoTask[];
  glossaries: Glossary[];
  onRefresh: () => void;
  notify: (msg: string) => void;
}

const STATUS_META: Record<string, { label: string; cls: string }> = {
  queued: { label: "排队中", cls: "pill-neutral" },
  downloading: { label: "下载中", cls: "pill-info" },
  extracting: { label: "提取音频", cls: "pill-info" },
  transcribing: { label: "语音识别", cls: "pill-info" },
  diarizing: { label: "说话人区分", cls: "pill-info" },
  translating: { label: "上下文翻译", cls: "pill-info" },
  exporting: { label: "导出封装", cls: "pill-info" },
  paused_for_realtime: { label: "因实时监听已暂停", cls: "pill-warn" },
  paused: { label: "已暂停", cls: "pill-warn" },
  completed: { label: "已完成", cls: "pill-success" },
  failed: { label: "失败", cls: "pill-danger" },
  cancelled: { label: "已取消", cls: "pill-neutral" },
};

export const VideoTasksPanel: React.FC<Props> = ({ tasks, glossaries, onRefresh, notify }) => {
  const [tab, setTab] = useState<"upload" | "local" | "url">("upload");
  const [dragging, setDragging] = useState(false);
  const [localPathsText, setLocalPathsText] = useState("");
  const [recursive, setRecursive] = useState(true);
  const [urlInput, setUrlInput] = useState("");
  const [downloadMode, setDownloadMode] = useState<"video" | "audio">("video");

  // Shared task options
  const [sourceLang, setSourceLang] = useState("auto");
  const [outputFormat, setOutputFormat] = useState<"srt" | "ass" | "both">("srt");
  const [bilingual, setBilingual] = useState(true);
  const [translate, setTranslate] = useState(true);
  const [muxSoft, setMuxSoft] = useState(false);
  const [burnHard, setBurnHard] = useState(false);
  const [diarization, setDiarization] = useState(false);
  const [glossaryId, setGlossaryId] = useState("");
  const [submitting, setSubmitting] = useState(false);

  // Proofreader modal state
  const [editingTask, setEditingTask] = useState<VideoTask | null>(null);
  const [editSegments, setEditSegments] = useState<VideoSubtitleSegment[]>([]);
  const [editorMux, setEditorMux] = useState(false);
  const [editorBurn, setEditorBurn] = useState(false);
  const [savingEditor, setSavingEditor] = useState(false);

  const fileInputRef = useRef<HTMLInputElement>(null);

  const buildOptions = () => ({
    source_language: sourceLang,
    target_language: "zh-CN",
    translate,
    output_format: outputFormat,
    bilingual,
    mux_soft_sub: muxSoft,
    burn_hard_sub: burnHard,
    diarization,
    glossary_id: glossaryId ? Number(glossaryId) : null,
    download_mode: downloadMode,
    skip_existing: false,
  });

  const handleFiles = async (files: FileList | File[]) => {
    if (!files || files.length === 0) return;
    setSubmitting(true);
    try {
      const created = await api.uploadMedia(files, buildOptions());
      notify(`已加入后台队列：${created.length} 个文件`);
      onRefresh();
    } catch (e: any) {
      notify(`上传入队失败：${e.message}`);
    } finally {
      setSubmitting(false);
    }
  };

  const handleSubmitLocal = async () => {
    const lines = localPathsText
      .split(/\r?\n/)
      .map((s) => s.trim())
      .filter(Boolean);
    if (!lines.length) {
      notify("请输入至少一个本地视频或文件夹路径");
      return;
    }
    setSubmitting(true);
    try {
      const created = await api.submitLocalPaths(lines, recursive, buildOptions());
      setLocalPathsText("");
      notify(`已扫描并加入队列：${created.length} 个视频任务`);
      onRefresh();
    } catch (e: any) {
      notify(`添加失败：${e.message}`);
    } finally {
      setSubmitting(false);
    }
  };

  const handleSubmitUrl = async () => {
    if (!urlInput.trim()) return;
    setSubmitting(true);
    try {
      await api.submitUrl(urlInput.trim(), buildOptions());
      setUrlInput("");
      notify("已提交视频链接任务，后台将通过 yt-dlp 下载并制作字幕");
      onRefresh();
    } catch (e: any) {
      notify(`提交链接失败：${e.message}`);
    } finally {
      setSubmitting(false);
    }
  };

  const openProofreader = async (taskId: number) => {
    try {
      const detail = await api.getTask(taskId);
      setEditingTask(detail);
      setEditSegments(detail.segments || []);
      setEditorMux(Boolean(detail.options?.mux_soft_sub));
      setEditorBurn(Boolean(detail.options?.burn_hard_sub));
    } catch (e: any) {
      notify(`加载字幕失败：${e.message}`);
    }
  };

  const handleSaveSegments = async () => {
    if (!editingTask) return;
    setSavingEditor(true);
    try {
      const normalized = editSegments.map((s, i) => ({
        ...s,
        index: i + 1,
        start: Number(s.start) || 0,
        end: Math.max(Number(s.end) || 0.5, (Number(s.start) || 0) + 0.1),
      }));
      await api.saveTaskSegments(editingTask.id, normalized, {
        reexport: true,
        mux_soft_sub: editorMux,
        burn_hard_sub: editorBurn,
      });
      notify("字幕校对已保存并重新生成输出文件");
      setEditingTask(null);
      onRefresh();
    } catch (e: any) {
      notify(`保存失败：${e.message}`);
    } finally {
      setSavingEditor(false);
    }
  };

  return (
    <div className="stack-lg">
      <div className="page-header">
        <div>
          <h1 className="page-title">后台视频字幕制作队列</h1>
          <p className="page-desc">
            支持拖拽文件、本地路径/文件夹批量导入与视频链接（yt-dlp）。实时监听开启时自动暂停让路并在停止后断点续跑。
          </p>
        </div>
      </div>

      {/* Add Task Panel */}
      <div className="panel stack-md">
        <div className="row-wrap">
          <button
            className={`btn btn-sm ${tab === "upload" ? "btn-primary" : ""}`}
            onClick={() => setTab("upload")}
          >
            <Upload size={14} /> 拖拽 / 选择文件
          </button>
          <button
            className={`btn btn-sm ${tab === "local" ? "btn-primary" : ""}`}
            onClick={() => setTab("local")}
          >
            <FolderPlus size={14} /> 本地路径 / 文件夹（同目录出字幕）
          </button>
          <button
            className={`btn btn-sm ${tab === "url" ? "btn-primary" : ""}`}
            onClick={() => setTab("url")}
          >
            <Link2 size={14} /> 粘贴视频链接 (yt-dlp)
          </button>
        </div>

        {tab === "upload" && (
          <div
            className={`dropzone ${dragging ? "dragging" : ""}`}
            onDragOver={(e) => {
              e.preventDefault();
              setDragging(true);
            }}
            onDragLeave={() => setDragging(false)}
            onDrop={(e) => {
              e.preventDefault();
              setDragging(false);
              if (e.dataTransfer.files?.length) handleFiles(e.dataTransfer.files);
            }}
            onClick={() => fileInputRef.current?.click()}
          >
            <input
              ref={fileInputRef}
              type="file"
              multiple
              accept="video/*,audio/*,.mkv,.ts,.flv,.webm"
              style={{ display: "none" }}
              onChange={(e) => e.target.files && handleFiles(e.target.files)}
            />
            <Film size={24} style={{ color: "var(--accent)", marginBottom: 6 }} />
            <div style={{ fontWeight: 600 }}>拖拽视频/音频文件到此处，或点击选择</div>
            <div style={{ fontSize: 12, color: "var(--text-muted)", marginTop: 4 }}>
              支持 MP4 / MKV / MOV / AVI / WEBM / MP3 / WAV / M4A 等常见格式
            </div>
          </div>
        )}

        {tab === "local" && (
          <div className="stack-md">
            <div className="field">
              <label>输入本地视频文件或文件夹完整路径（每行一个，字幕将直接生成在原视频同目录）</label>
              <textarea
                className="textarea"
                placeholder={"例如：\nD:\\Videos\\Anime\\EP01.mkv\nD:\\Downloads\\Lectures"}
                value={localPathsText}
                onChange={(e) => setLocalPathsText(e.target.value)}
              />
            </div>
            <div className="row-wrap" style={{ justifyContent: "space-between" }}>
              <label className="checkbox-row">
                <input type="checkbox" checked={recursive} onChange={(e) => setRecursive(e.target.checked)} />
                递归扫描子文件夹
              </label>
              <button className="btn btn-primary" onClick={handleSubmitLocal} disabled={submitting}>
                加入后台队列
              </button>
            </div>
          </div>
        )}

        {tab === "url" && (
          <div className="stack-md">
            <div className="grid-3">
              <div className="field" style={{ gridColumn: "span 2" }}>
                <label>视频链接（YouTube / Bilibili 等 yt-dlp 支持站点）</label>
                <input
                  className="input"
                  placeholder="https://www.youtube.com/watch?v=..."
                  value={urlInput}
                  onChange={(e) => setUrlInput(e.target.value)}
                />
              </div>
              <div className="field">
                <label>下载模式</label>
                <select
                  className="select"
                  value={downloadMode}
                  onChange={(e) => setDownloadMode(e.target.value as "video" | "audio")}
                >
                  <option value="video">下载视频 (MP4) + 生成字幕</option>
                  <option value="audio">仅下载音频 (M4A) + 生成字幕</option>
                </select>
              </div>
            </div>
            <div className="row-wrap" style={{ justifyContent: "flex-end" }}>
              <button className="btn btn-primary" onClick={handleSubmitUrl} disabled={submitting}>
                <Link2 size={14} /> 提交下载并制作字幕
              </button>
            </div>
          </div>
        )}

        {/* Shared Pipeline Options */}
        <div
          style={{
            borderTop: "1px solid var(--border-subtle)",
            paddingTop: 14,
            display: "flex",
            flexDirection: "column",
            gap: 12,
          }}
        >
          <div className="grid-3">
            <div className="field">
              <label>源语言</label>
              <select className="select" value={sourceLang} onChange={(e) => setSourceLang(e.target.value)}>
                <option value="auto">自动检测</option>
                <option value="en">英语</option>
                <option value="ja">日语</option>
                <option value="ko">韩语</option>
                <option value="zh">中文</option>
              </select>
            </div>
            <div className="field">
              <label>外挂字幕格式</label>
              <select
                className="select"
                value={outputFormat}
                onChange={(e) => setOutputFormat(e.target.value as "srt" | "ass" | "both")}
              >
                <option value="srt">SRT（通用）</option>
                <option value="ass">ASS（双语样式美观）</option>
                <option value="both">同时输出 SRT + ASS</option>
              </select>
            </div>
            <div className="field">
              <label>术语表与翻译风格</label>
              <select className="select" value={glossaryId} onChange={(e) => setGlossaryId(e.target.value)}>
                <option value="">默认通用风格</option>
                {glossaries.map((g) => (
                  <option key={g.id} value={String(g.id)}>
                    {g.name}
                  </option>
                ))}
              </select>
            </div>
          </div>

          <div className="row-wrap" style={{ gap: 18 }}>
            <label className="checkbox-row">
              <input type="checkbox" checked={translate} onChange={(e) => setTranslate(e.target.checked)} />
              LLM 上下文分批翻译为中文
            </label>
            <label className="checkbox-row">
              <input type="checkbox" checked={bilingual} onChange={(e) => setBilingual(e.target.checked)} />
              双语对照字幕
            </label>
            <label className="checkbox-row">
              <input type="checkbox" checked={diarization} onChange={(e) => setDiarization(e.target.checked)} />
              多说话人区分（离线声纹聚类）
            </label>
            <label className="checkbox-row">
              <input type="checkbox" checked={muxSoft} onChange={(e) => setMuxSoft(e.target.checked)} />
              FFmpeg 无损内封软字幕
            </label>
            <label className="checkbox-row">
              <input type="checkbox" checked={burnHard} onChange={(e) => setBurnHard(e.target.checked)} />
              FFmpeg 压制硬字幕视频
            </label>
          </div>
        </div>
      </div>

      {/* Task Queue List */}
      <div className="panel stack-md">
        <div className="row-wrap" style={{ justifyContent: "space-between" }}>
          <h2 className="panel-title" style={{ margin: 0 }}>
            任务队列（{tasks.length}）
          </h2>
          <button className="btn btn-sm" onClick={onRefresh}>
            刷新列表
          </button>
        </div>

        {tasks.length === 0 ? (
          <div className="empty-state">暂无后台视频任务，请在上方添加视频或配置目录自动监控。</div>
        ) : (
          <div className="stack-md">
            {tasks.map((t) => {
              const meta = STATUS_META[t.status] || { label: t.status, cls: "pill-neutral" };
              const pct = Math.round((t.progress || 0) * 100);
              const isRunning = ["downloading", "extracting", "transcribing", "diarizing", "translating", "exporting"].includes(
                t.status
              );
              return (
                <div className="list-item" key={t.id}>
                  <div className="row-wrap" style={{ justifyContent: "space-between" }}>
                    <div className="row-wrap">
                      <span style={{ fontWeight: 600 }}>#{t.id} {t.title}</span>
                      <span className={`pill ${meta.cls}`}>{meta.label}</span>
                      {t.source_type === "watch" && <span className="pill pill-neutral">目录监控</span>}
                      {t.source_type === "url" && <span className="pill pill-neutral">链接下载</span>}
                    </div>
                    <span className="tabular" style={{ fontSize: 12, color: "var(--text-secondary)" }}>
                      {pct}%
                    </span>
                  </div>

                  <div className="progress-track">
                    <div className="progress-fill" style={{ width: `${pct}%` }} />
                  </div>

                  <div className="row-wrap" style={{ justifyContent: "space-between", fontSize: 12 }}>
                    <span style={{ color: t.error_message ? "#f87171" : "var(--text-secondary)" }}>
                      {t.error_message || t.stage_message}
                    </span>

                    <div className="row-wrap">
                      {t.segment_count > 0 && (
                        <button className="btn btn-sm" onClick={() => openProofreader(t.id)}>
                          <Edit3 size={13} /> 校对字幕 ({t.segment_count})
                        </button>
                      )}
                      {t.output_files.map((fp, idx) => (
                        <a
                          key={idx}
                          className="btn btn-sm"
                          href={`/api/tasks/${t.id}/download?file_index=${idx}`}
                          style={{ textDecoration: "none" }}
                          title={fp}
                        >
                          <Download size={13} /> {fp.split(/[\\/]/).pop()}
                        </a>
                      ))}
                      {isRunning && (
                        <button className="btn btn-sm" onClick={() => api.pauseTask(t.id).then(onRefresh)}>
                          <Pause size={13} /> 暂停
                        </button>
                      )}
                      {(t.status === "paused" || t.status === "paused_for_realtime") && (
                        <button className="btn btn-sm" onClick={() => api.resumeTask(t.id).then(onRefresh)}>
                          <Play size={13} /> 继续
                        </button>
                      )}
                      {(t.status === "failed" || t.status === "cancelled") && (
                        <button className="btn btn-sm" onClick={() => api.retryTask(t.id).then(onRefresh)}>
                          <RotateCcw size={13} /> 重试
                        </button>
                      )}
                      <button
                        className="btn btn-sm btn-danger"
                        onClick={() => api.deleteTask(t.id).then(onRefresh)}
                        title="删除任务记录"
                      >
                        <Trash2 size={13} />
                      </button>
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* Inline Subtitle Proofreader Modal */}
      {editingTask && (
        <div className="modal-backdrop">
          <div className="modal-sheet">
            <div className="modal-header">
              <div>
                <div style={{ fontWeight: 700, fontSize: 16 }}>轻量字幕校对器 — {editingTask.title}</div>
                <div style={{ fontSize: 12, color: "var(--text-secondary)" }}>
                  可直接微调时间轴（秒）、说话人标注、原文与译文，保存后自动重写外挂字幕或重新封装视频。
                </div>
              </div>
              <button className="btn btn-sm" onClick={() => setEditingTask(null)}>
                <X size={15} />
              </button>
            </div>

            <div className="modal-body">
              <div
                className="editor-row"
                style={{ background: "transparent", border: "none", fontSize: 12, color: "var(--text-muted)", fontWeight: 600 }}
              >
                <span>#</span>
                <span>开始(秒)</span>
                <span>结束(秒)</span>
                <span>说话人</span>
                <span>原文</span>
                <span>译文</span>
                <span />
              </div>
              {editSegments.map((seg, i) => (
                <div className="editor-row" key={i}>
                  <span className="tabular" style={{ color: "var(--text-muted)", fontSize: 12 }}>
                    {i + 1}
                  </span>
                  <input
                    className="input tabular"
                    type="number"
                    step="0.1"
                    value={seg.start}
                    onChange={(e) => {
                      const next = [...editSegments];
                      next[i] = { ...seg, start: parseFloat(e.target.value) || 0 };
                      setEditSegments(next);
                    }}
                  />
                  <input
                    className="input tabular"
                    type="number"
                    step="0.1"
                    value={seg.end}
                    onChange={(e) => {
                      const next = [...editSegments];
                      next[i] = { ...seg, end: parseFloat(e.target.value) || 0 };
                      setEditSegments(next);
                    }}
                  />
                  <input
                    className="input"
                    placeholder="说话人"
                    value={seg.speaker}
                    onChange={(e) => {
                      const next = [...editSegments];
                      next[i] = { ...seg, speaker: e.target.value };
                      setEditSegments(next);
                    }}
                  />
                  <input
                    className="input"
                    value={seg.text}
                    onChange={(e) => {
                      const next = [...editSegments];
                      next[i] = { ...seg, text: e.target.value };
                      setEditSegments(next);
                    }}
                  />
                  <input
                    className="input"
                    value={seg.translated}
                    onChange={(e) => {
                      const next = [...editSegments];
                      next[i] = { ...seg, translated: e.target.value };
                      setEditSegments(next);
                    }}
                  />
                  <button
                    className="btn btn-sm btn-danger"
                    title="删除此句"
                    onClick={() => setEditSegments(editSegments.filter((_, idx) => idx !== i))}
                  >
                    <Trash2 size={12} />
                  </button>
                </div>
              ))}
            </div>

            <div className="modal-footer">
              <div className="row-wrap">
                <label className="checkbox-row">
                  <input type="checkbox" checked={editorMux} onChange={(e) => setEditorMux(e.target.checked)} />
                  保存后同时内封软字幕
                </label>
                <label className="checkbox-row">
                  <input type="checkbox" checked={editorBurn} onChange={(e) => setEditorBurn(e.target.checked)} />
                  保存后同时压制硬字幕
                </label>
              </div>
              <div className="row-wrap">
                <button className="btn" onClick={() => setEditingTask(null)}>
                  取消
                </button>
                <button className="btn btn-primary" onClick={handleSaveSegments} disabled={savingEditor}>
                  <Save size={14} /> {savingEditor ? "正在保存导出..." : "保存并重新导出"}
                </button>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
