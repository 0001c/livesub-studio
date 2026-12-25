import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Check,
  Copy,
  Download,
  Edit3,
  FileCode2,
  FileText,
  FolderOpen,
  History,
  Paperclip,
  Plus,
  RefreshCw,
  RotateCcw,
  Save,
  Search,
  Sparkles,
  Trash2,
  X,
} from "lucide-react";
import {
  api,
  formatMs,
  makeSessionExportFilename,
  PromptTemplate,
  SessionArtifact,
  SessionDetailResponse,
  SessionSummary,
} from "../api";
import { renderSimpleMarkdown } from "../utils/markdown";

interface Props {
  notify: (msg: string) => void;
}

type ExportFmt = "md" | "txt" | "srt" | "ass";
type ExportMode = "bilingual" | "translated" | "original";
type TsMode = "relative" | "wall";
type DetailTab = "transcript" | "prompts" | "artifacts";

const TEMPLATE_VARIABLES: Array<{ token: string; label: string }> = [
  { token: "{{filename}}", label: "导出文件名" },
  { token: "{{output_path}}", label: "推荐产物路径" },
  { token: "{{artifact_dir}}", label: "产物目录路径" },
  { token: "{{app_name}}", label: "来源应用" },
  { token: "{{started_at}}", label: "开始时间" },
  { token: "{{segment_count}}", label: "字幕条数" },
  { token: "{{language}}", label: "源/目标语言" },
  { token: "{{export_mode}}", label: "导出语言模式" },
  { token: "{{format}}", label: "导出格式" },
];

async function copyToClipboard(text: string): Promise<void> {
  if (navigator.clipboard && navigator.clipboard.writeText) {
    await navigator.clipboard.writeText(text);
    return;
  }
  const ta = document.createElement("textarea");
  ta.value = text;
  ta.style.position = "fixed";
  ta.style.opacity = "0";
  document.body.appendChild(ta);
  ta.focus();
  ta.select();
  document.execCommand("copy");
  document.body.removeChild(ta);
}

function triggerDownloadUrl(url: string, filename?: string): void {
  const a = document.createElement("a");
  a.href = url;
  if (filename) a.download = filename;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
}

function triggerDownloadBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  triggerDownloadUrl(url, filename);
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

function sanitizeOutputStem(name: string): string {
  const cleaned = (name || "agent_output")
    .trim()
    .replace(/[\\/:*?"<>|]/g, "_")
    .replace(/\s+/g, "_");
  return cleaned || "agent_output";
}

function joinPathLike(dir: string, filename: string): string {
  if (!dir) return filename;
  const sep = dir.includes("\\") ? "\\" : "/";
  const trimmed = dir.replace(/[\\/]+$/, "");
  return `${trimmed}${sep}${filename}`;
}

export const SessionsPanel: React.FC<Props> = ({ notify }) => {
  const [query, setQuery] = useState("");
  const [sessions, setSessions] = useState<SessionSummary[]>([]);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [detail, setDetail] = useState<SessionDetailResponse | null>(null);

  const [exportMode, setExportMode] = useState<ExportMode>("bilingual");
  const [tsMode, setTsMode] = useState<TsMode>("relative");
  const [exportFmt, setExportFmt] = useState<ExportFmt>("md");
  const [activeTab, setActiveTab] = useState<DetailTab>("transcript");

  // Prompt templates state
  const [templates, setTemplates] = useState<PromptTemplate[]>([]);
  const [selectedTplId, setSelectedTplId] = useState<number | null>(null);
  const [promptDraft, setPromptDraft] = useState<string>("");
  const [promptCustomEdited, setPromptCustomEdited] = useState<boolean>(false);
  const [busyAction, setBusyAction] = useState<string | null>(null);

  // Template editor state (inline create / edit)
  const [editorMode, setEditorMode] = useState<"closed" | "edit" | "create">("closed");
  const [formName, setFormName] = useState("");
  const [formCategory, setFormCategory] = useState("通用");
  const [formDesc, setFormDesc] = useState("");
  const [formFmt, setFormFmt] = useState<ExportFmt>("md");
  const [formContent, setFormContent] = useState("");
  const [confirmDeleteTplId, setConfirmDeleteTplId] = useState<number | null>(null);
  const editorTextareaRef = useRef<HTMLTextAreaElement | null>(null);

  // Session artifacts viewer state
  const [selectedArtifactName, setSelectedArtifactName] = useState<string | null>(null);
  const [artifactContent, setArtifactContent] = useState<{
    name: string;
    path: string;
    size_bytes: number;
    truncated: boolean;
    content: string;
  } | null>(null);
  const [artifactLoading, setArtifactLoading] = useState(false);
  const [artifactRawMode, setArtifactRawMode] = useState(false);

  const loadTemplates = useCallback(async () => {
    try {
      const list = await api.listPromptTemplates();
      setTemplates(list);
      setSelectedTplId((prev) => {
        if (prev && list.some((t) => t.id === prev)) return prev;
        return list.length > 0 ? list[0].id : null;
      });
    } catch (e: any) {
      notify(`加载提示词模板失败：${e.message}`);
    }
  }, [notify]);

  const selectSession = useCallback(
    async (id: number) => {
      setSelectedId(id);
      setPromptCustomEdited(false);
      setArtifactContent(null);
      setSelectedArtifactName(null);
      try {
        const res = await api.getSession(id);
        setDetail(res);
        if (res.artifacts.length > 0) {
          setSelectedArtifactName(res.artifacts[0].name);
        }
      } catch (e: any) {
        notify(`加载会话详情失败：${e.message}`);
      }
    },
    [notify]
  );

  const loadSessions = useCallback(
    async (q = query) => {
      try {
        const list = await api.listSessions(q);
        setSessions(list);
        if (list.length > 0 && !selectedId) {
          selectSession(list[0].id);
        }
      } catch (e: any) {
        notify(`加载历史会话失败：${e.message}`);
      }
    },
    [notify, query, selectedId, selectSession]
  );

  const refreshArtifacts = useCallback(
    async (silent = false) => {
      if (!selectedId) return;
      try {
        const res = await api.listSessionArtifacts(selectedId);
        setDetail((prev) =>
          prev && prev.session.id === selectedId
            ? {
                ...prev,
                artifact_dir: res.artifact_dir,
                artifacts: res.artifacts,
                session: { ...prev.session, artifact_count: res.artifacts.length },
              }
            : prev
        );
        setSessions((prev) =>
          prev.map((s) => (s.id === selectedId ? { ...s, artifact_count: res.artifacts.length } : s))
        );
        setSelectedArtifactName((prevName) => {
          if (prevName && res.artifacts.some((a) => a.name === prevName)) return prevName;
          return res.artifacts.length > 0 ? res.artifacts[0].name : null;
        });
        if (!silent) {
          notify(`已刷新产物目录（共 ${res.artifacts.length} 个文件）`);
        }
      } catch (e: any) {
        if (!silent) notify(`刷新产物失败：${e.message}`);
      }
    },
    [selectedId, notify]
  );

  useEffect(() => {
    loadSessions("");
    loadTemplates();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Auto-refresh artifacts when returning to the browser tab after running an Agent
  useEffect(() => {
    const onFocus = () => {
      if (selectedId) {
        refreshArtifacts(true);
      }
    };
    const onVisibility = () => {
      if (document.visibilityState === "visible" && selectedId) {
        refreshArtifacts(true);
      }
    };
    window.addEventListener("focus", onFocus);
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      window.removeEventListener("focus", onFocus);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [selectedId, refreshArtifacts]);

  // Load selected artifact content
  useEffect(() => {
    if (!detail || !selectedArtifactName) {
      setArtifactContent(null);
      return;
    }
    const meta = detail.artifacts.find((a) => a.name === selectedArtifactName);
    if (!meta || !meta.is_text) {
      setArtifactContent(null);
      return;
    }
    let cancelled = false;
    setArtifactLoading(true);
    api
      .getSessionArtifactContent(detail.session.id, selectedArtifactName)
      .then((res) => {
        if (!cancelled) setArtifactContent(res);
      })
      .catch((e: any) => {
        if (!cancelled) {
          setArtifactContent(null);
          notify(`读取产物失败：${e.message}`);
        }
      })
      .finally(() => {
        if (!cancelled) setArtifactLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [detail?.session.id, detail?.artifacts, selectedArtifactName, notify]);

  const selectedTemplate = useMemo(
    () => templates.find((t) => t.id === selectedTplId) || null,
    [templates, selectedTplId]
  );

  const exportFilename = useMemo(() => {
    if (!detail) return "";
    return makeSessionExportFilename(detail.session, exportFmt, exportMode);
  }, [detail, exportFmt, exportMode]);

  const renderPromptForSession = useCallback(
    (tpl: PromptTemplate | null): string => {
      if (!tpl || !detail) return "";
      const s = detail.session;
      const modeName =
        exportMode === "bilingual" ? "双语对照" : exportMode === "translated" ? "仅译文" : "仅原文";
      const outFileName = `${sanitizeOutputStem(tpl.name)}.md`;
      const outputPath = joinPathLike(detail.artifact_dir, outFileName);
      const vars: Record<string, string> = {
        "{{filename}}": exportFilename,
        "{{output_path}}": outputPath,
        "{{artifact_dir}}": detail.artifact_dir,
        "{{app_name}}": s.app_name || "未命名会话",
        "{{started_at}}": s.started_at || "",
        "{{segment_count}}": String(detail.segments.length),
        "{{language}}": `${s.source_lang || "auto"} → ${s.target_lang || "zh-CN"}`,
        "{{export_mode}}": modeName,
        "{{format}}": exportFmt.toUpperCase(),
      };
      let text = tpl.content;
      for (const [k, v] of Object.entries(vars)) {
        text = text.split(k).join(v);
      }
      return text;
    },
    [detail, exportFilename, exportMode, exportFmt]
  );

  const renderedPrompt = useMemo(
    () => renderPromptForSession(selectedTemplate),
    [renderPromptForSession, selectedTemplate]
  );

  useEffect(() => {
    if (!promptCustomEdited) {
      setPromptDraft(renderedPrompt);
    }
  }, [renderedPrompt, promptCustomEdited]);

  const handleSelectTemplate = (tpl: PromptTemplate) => {
    setSelectedTplId(tpl.id);
    setPromptCustomEdited(false);
    setConfirmDeleteTplId(null);
    if (editorMode === "edit") {
      setFormName(tpl.name);
      setFormCategory(tpl.category);
      setFormDesc(tpl.description);
      setFormFmt(tpl.recommended_fmt);
      setFormContent(tpl.content);
    }
  };

  const handleDeleteSession = async (id: number) => {
    await api.deleteSession(id);
    notify("已删除历史会话");
    if (selectedId === id) {
      setSelectedId(null);
      setDetail(null);
    }
    loadSessions(query);
  };

  const emptySessionsCount = useMemo(
    () => sessions.filter((s) => s.segment_count === 0 && (s.artifact_count ?? 0) === 0 && s.status !== "active").length,
    [sessions]
  );

  const handleCleanupEmptySessions = async () => {
    try {
      const res = await api.deleteEmptySessions();
      if (detail && detail.segments.length === 0 && detail.artifacts.length === 0) {
        setSelectedId(null);
        setDetail(null);
      }
      await loadSessions(query);
      notify(res.deleted_count > 0 ? `已清理 ${res.deleted_count} 条无识别内容的空会话` : "没有可清理的空会话");
    } catch (e: any) {
      notify(`清理空会话失败：${e.message}`);
    }
  };

  // Agent workflow actions
  const handleExportAndCopyPrompt = async () => {
    if (!detail || !promptDraft.trim()) return;
    setBusyAction("export-copy");
    try {
      const url = api.exportSessionUrl(detail.session.id, exportFmt, exportMode, tsMode);
      triggerDownloadUrl(url, exportFilename);
      await copyToClipboard(promptDraft);
      notify(`已导出 ${exportFilename} 并复制提示词到剪贴板（Agent 产物将回存至 session_${detail.session.id}）`);
    } catch (e: any) {
      notify(`操作失败：${e.message}`);
    } finally {
      setBusyAction(null);
    }
  };

  const handleCopyPromptOnly = async () => {
    if (!promptDraft.trim()) return;
    try {
      await copyToClipboard(promptDraft);
      notify("已复制提示词到剪贴板");
    } catch (e: any) {
      notify(`复制失败：${e.message}`);
    }
  };

  const handleCopyPromptWithTranscript = async () => {
    if (!detail || !promptDraft.trim()) return;
    setBusyAction("copy-all");
    try {
      const textFmt = exportFmt === "srt" || exportFmt === "ass" ? exportFmt : exportFmt;
      const { text } = await api.fetchSessionExportText(detail.session.id, textFmt, exportMode, tsMode);
      const combined = `${promptDraft.trim()}\n\n---\n\n${text}`;
      await copyToClipboard(combined);
      notify(`已复制「提示词 + ${detail.segments.length} 条字幕全文」到剪贴板`);
    } catch (e: any) {
      notify(`复制失败：${e.message}`);
    } finally {
      setBusyAction(null);
    }
  };

  const handleExportAgentMarkdown = async () => {
    if (!detail || !promptDraft.trim()) return;
    setBusyAction("export-agent");
    try {
      const bundleFmt: "md" | "txt" = exportFmt === "txt" ? "txt" : "md";
      const { blob, filename } = await api.exportSessionForAgent(detail.session.id, {
        fmt: bundleFmt,
        mode: exportMode,
        timestamp: tsMode,
        prompt_text: promptDraft,
        template_name: selectedTemplate?.name || "",
      });
      triggerDownloadBlob(blob, filename);
      notify(`已导出含顶部指令的 Agent 专用文件：${filename}`);
    } catch (e: any) {
      notify(`导出 Agent 专用文件失败：${e.message}`);
    } finally {
      setBusyAction(null);
    }
  };

  // Template CRUD handlers
  const openCreateEditor = () => {
    setEditorMode("create");
    setFormName("");
    setFormCategory("自定义");
    setFormDesc("");
    setFormFmt("md");
    setFormContent(
      "请读取附件字幕文件 `{{filename}}`（来源：{{app_name}}，时间：{{started_at}}，共 {{segment_count}} 条），按以下要求处理：\n\n1. \n2. \n\n产物回存要求：\n- 请将最终处理结果保存至：`{{output_path}}`\n- 补充文件可保存在目录 `{{artifact_dir}}` 中。"
    );
  };

  const openEditEditor = () => {
    if (!selectedTemplate) return;
    setEditorMode("edit");
    setFormName(selectedTemplate.name);
    setFormCategory(selectedTemplate.category);
    setFormDesc(selectedTemplate.description);
    setFormFmt(selectedTemplate.recommended_fmt);
    setFormContent(selectedTemplate.content);
  };

  const insertVarToken = (token: string) => {
    const el = editorTextareaRef.current;
    if (!el) {
      setFormContent((prev) => prev + token);
      return;
    }
    const start = el.selectionStart ?? formContent.length;
    const end = el.selectionEnd ?? formContent.length;
    const next = formContent.slice(0, start) + token + formContent.slice(end);
    setFormContent(next);
    window.requestAnimationFrame(() => {
      el.focus();
      el.setSelectionRange(start + token.length, start + token.length);
    });
  };

  const handleSaveTemplate = async () => {
    if (!formName.trim() || !formContent.trim()) {
      notify("请填写模板名称和提示词正文");
      return;
    }
    try {
      if (editorMode === "create") {
        const created = await api.createPromptTemplate({
          name: formName.trim(),
          category: formCategory.trim() || "自定义",
          description: formDesc.trim(),
          recommended_fmt: formFmt,
          content: formContent,
        });
        await loadTemplates();
        setSelectedTplId(created.id);
        setPromptCustomEdited(false);
        setEditorMode("closed");
        notify(`已新建提示词模板「${created.name}」`);
      } else if (editorMode === "edit" && selectedTemplate) {
        const updated = await api.updatePromptTemplate(selectedTemplate.id, {
          name: formName.trim(),
          category: formCategory.trim() || "通用",
          description: formDesc.trim(),
          recommended_fmt: formFmt,
          content: formContent,
        });
        await loadTemplates();
        setSelectedTplId(updated.id);
        setPromptCustomEdited(false);
        setEditorMode("closed");
        notify(`已更新提示词模板「${updated.name}」`);
      }
    } catch (e: any) {
      notify(`保存模板失败：${e.message}`);
    }
  };

  const handleDeleteTemplate = async (id: number) => {
    try {
      await api.deletePromptTemplate(id);
      setConfirmDeleteTplId(null);
      setEditorMode("closed");
      setPromptCustomEdited(false);
      await loadTemplates();
      notify("已删除提示词模板");
    } catch (e: any) {
      notify(`删除模板失败：${e.message}`);
    }
  };

  const handleResetBuiltinTemplates = async () => {
    try {
      const list = await api.resetPromptTemplates();
      setTemplates(list);
      setPromptCustomEdited(false);
      setEditorMode("closed");
      if (list.length > 0) setSelectedTplId(list[0].id);
      notify("已恢复 6 套内置默认提示词模板（自定义模板已保留）");
    } catch (e: any) {
      notify(`恢复默认模板失败：${e.message}`);
    }
  };

  // Artifact handlers
  const handleOpenArtifactDir = async () => {
    if (!detail) return;
    try {
      const res = await api.openSessionArtifactDir(detail.session.id);
      if (res.opened) {
        notify("已在文件管理器中打开产物目录");
      } else {
        await copyToClipboard(res.artifact_dir);
        notify("已创建产物目录并复制路径到剪贴板");
      }
    } catch (e: any) {
      notify(`打开目录失败：${e.message}`);
    }
  };

  const handleCopyArtifactDir = async () => {
    if (!detail) return;
    try {
      await copyToClipboard(detail.artifact_dir);
      notify("已复制产物目录路径");
    } catch (e: any) {
      notify(`复制失败：${e.message}`);
    }
  };

  const handleDeleteArtifact = async (name: string) => {
    if (!detail) return;
    try {
      await api.deleteSessionArtifact(detail.session.id, name);
      notify(`已删除产物：${name}`);
      await refreshArtifacts(true);
    } catch (e: any) {
      notify(`删除产物失败：${e.message}`);
    }
  };

  const selectedArtifactMeta: SessionArtifact | null = useMemo(() => {
    if (!detail || !selectedArtifactName) return null;
    return detail.artifacts.find((a) => a.name === selectedArtifactName) || null;
  }, [detail, selectedArtifactName]);

  const renderedArtifactHtml = useMemo(() => {
    if (!artifactContent || !selectedArtifactMeta) return "";
    if (selectedArtifactMeta.ext === ".md" || selectedArtifactMeta.ext === ".markdown") {
      return renderSimpleMarkdown(artifactContent.content);
    }
    return "";
  }, [artifactContent, selectedArtifactMeta]);

  return (
    <div className="stack-lg">
      <div className="page-header">
        <div>
          <h1 className="page-title">实时字幕历史记录</h1>
          <p className="page-desc">
            全文检索归档会话，支持导出字幕、套用 Agent 提示词模板，并直接查看回存至项目的处理产物。
          </p>
        </div>
        <div className="row-wrap">
          <input
            className="input"
            style={{ width: 280 }}
            placeholder="搜索应用名或字幕关键词…"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && loadSessions(query)}
          />
          <button className="btn btn-primary" onClick={() => loadSessions(query)}>
            <Search size={14} /> 检索
          </button>
        </div>
      </div>

      <div className="split-view">
        {/* Left: Session List */}
        <div className="panel stack-md">
          <div className="row-wrap" style={{ justifyContent: "space-between", gap: 8 }}>
            <h2 className="panel-title" style={{ margin: 0 }}>
              <History size={16} /> 历史会话（{sessions.length}）
            </h2>
            {emptySessionsCount > 0 && (
              <button
                className="btn btn-sm"
                onClick={handleCleanupEmptySessions}
                title="删除所有未识别到任何字幕且无产物的历史空会话"
              >
                <Trash2 size={12} /> 清理空会话 ({emptySessionsCount})
              </button>
            )}
          </div>
          {sessions.length === 0 ? (
            <div className="empty-state">暂无匹配的监听记录</div>
          ) : (
            <div className="list-selectable">
              {sessions.map((s) => (
                <button
                  key={s.id}
                  className={`select-card ${selectedId === s.id ? "selected" : ""}`}
                  onClick={() => selectSession(s.id)}
                >
                  <div className="row-wrap" style={{ justifyContent: "space-between", gap: 6 }}>
                    <span style={{ fontWeight: 600 }}>{s.app_name}</span>
                    <div className="row-wrap" style={{ gap: 4 }}>
                      {(s.artifact_count ?? 0) > 0 && (
                        <span className="pill pill-success" title="已有 Agent 回存产物">
                          <Paperclip size={10} /> {s.artifact_count}
                        </span>
                      )}
                      <span className="pill pill-neutral">{s.segment_count} 条</span>
                    </div>
                  </div>
                  <div style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 4 }} className="tabular">
                    {s.started_at.replace("T", " ").slice(0, 19)}
                  </div>
                  {s.preview && (
                    <div
                      style={{
                        fontSize: 12,
                        color: "var(--text-secondary)",
                        marginTop: 6,
                        overflow: "hidden",
                        textOverflow: "ellipsis",
                        whiteSpace: "nowrap",
                      }}
                    >
                      {s.preview}
                    </div>
                  )}
                </button>
              ))}
            </div>
          )}
        </div>

        {/* Right: Session Detail + Prompt Templates + Artifacts */}
        <div className="panel stack-md">
          {!detail ? (
            <div className="empty-state">请在左侧选择一条历史监听会话查看详情、套用提示词模板或查看 Agent 产物。</div>
          ) : (
            <>
              <div className="row-wrap" style={{ justifyContent: "space-between" }}>
                <div>
                  <h2 className="panel-title" style={{ margin: 0 }}>
                    {detail.session.app_name}
                  </h2>
                  <div style={{ fontSize: 12, color: "var(--text-secondary)", marginTop: 2 }}>
                    会话 #{detail.session.id} · 开始：{detail.session.started_at} · 共 {detail.segments.length} 条字幕
                    {detail.session.audio_path ? " · 已附带音频录制" : ""}
                  </div>
                </div>
                <button
                  className="btn btn-sm btn-danger"
                  onClick={() => handleDeleteSession(detail.session.id)}
                >
                  <Trash2 size={13} /> 删除会话
                </button>
              </div>

              {/* Quick Export Bar */}
              <div
                className="row-wrap"
                style={{
                  padding: "10px 12px",
                  borderRadius: "var(--radius-md)",
                  background: "var(--bg-elevated)",
                  justifyContent: "space-between",
                }}
              >
                <div className="row-wrap">
                  <select
                    className="select"
                    style={{ width: 120 }}
                    value={exportMode}
                    onChange={(e) => setExportMode(e.target.value as ExportMode)}
                  >
                    <option value="bilingual">双语对照</option>
                    <option value="translated">仅译文</option>
                    <option value="original">仅原文</option>
                  </select>
                  <select
                    className="select"
                    style={{ width: 140 }}
                    value={tsMode}
                    onChange={(e) => setTsMode(e.target.value as TsMode)}
                  >
                    <option value="relative">相对时间轴</option>
                    <option value="wall">真实钟表时间</option>
                  </select>
                </div>

                <div className="row-wrap">
                  {(["srt", "ass", "txt", "md"] as const).map((fmt) => (
                    <a
                      key={fmt}
                      className="btn btn-sm"
                      style={{ textDecoration: "none" }}
                      href={api.exportSessionUrl(detail.session.id, fmt, exportMode, tsMode)}
                    >
                      <Download size={13} /> 导出 {fmt.toUpperCase()}
                    </a>
                  ))}
                </div>
              </div>

              {/* Detail Sub-tabs */}
              <div className="session-tabs" role="tablist">
                <button
                  type="button"
                  role="tab"
                  aria-selected={activeTab === "transcript"}
                  className={`session-tab ${activeTab === "transcript" ? "active" : ""}`}
                  onClick={() => setActiveTab("transcript")}
                >
                  <FileText size={14} /> 字幕记录
                  <span className="pill pill-neutral" style={{ padding: "0 6px", fontSize: 11 }}>
                    {detail.segments.length}
                  </span>
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={activeTab === "prompts"}
                  className={`session-tab ${activeTab === "prompts" ? "active" : ""}`}
                  onClick={() => setActiveTab("prompts")}
                >
                  <Sparkles size={14} /> Agent 提示词模板
                  <span className="pill pill-info" style={{ padding: "0 6px", fontSize: 11 }}>
                    {templates.length}
                  </span>
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={activeTab === "artifacts"}
                  className={`session-tab ${activeTab === "artifacts" ? "active" : ""}`}
                  onClick={() => {
                    setActiveTab("artifacts");
                    refreshArtifacts(true);
                  }}
                >
                  <Paperclip size={14} /> Agent 处理产物
                  <span
                    className={`pill ${detail.artifacts.length > 0 ? "pill-success" : "pill-neutral"}`}
                    style={{ padding: "0 6px", fontSize: 11 }}
                  >
                    {detail.artifacts.length}
                  </span>
                </button>
              </div>

              {/* TAB 1: Transcript */}
              {activeTab === "transcript" && (
                <div className="transcript-stream">
                  {detail.segments.length === 0 ? (
                    <div className="empty-state">该会话没有保存任何字幕条。</div>
                  ) : (
                    detail.segments.map((seg) => (
                      <div className="sub-row" key={seg.id}>
                        <div className="sub-ts tabular">
                          {tsMode === "wall" ? seg.wall_time.slice(11, 19) : formatMs(seg.start_ms)}
                        </div>
                        <div>
                          <div className="sub-trans">{seg.translated_text || seg.source_text}</div>
                          {seg.translated_text && seg.translated_text !== seg.source_text && (
                            <div className="sub-orig">{seg.source_text}</div>
                          )}
                        </div>
                      </div>
                    ))
                  )}
                </div>
              )}

              {/* TAB 2: Agent Prompt Templates */}
              {activeTab === "prompts" && (
                <div className="stack-md">
                  <div className="row-wrap" style={{ justifyContent: "space-between" }}>
                    <span style={{ fontSize: 13, color: "var(--text-secondary)" }}>
                      选择场景模板后，会自动带入文件名、会话信息与项目产物回存路径，一键导出并交给 Agent 处理。
                    </span>
                    <div className="row-wrap">
                      <button className="btn btn-sm" onClick={openCreateEditor}>
                        <Plus size={13} /> 新建模板
                      </button>
                      {selectedTemplate && (
                        <button className="btn btn-sm" onClick={openEditEditor}>
                          <Edit3 size={13} /> 编辑当前模板
                        </button>
                      )}
                      <button className="btn btn-sm" onClick={handleResetBuiltinTemplates}>
                        <RotateCcw size={13} /> 恢复内置默认
                      </button>
                    </div>
                  </div>

                  {/* Template Picker Cards */}
                  <div className="template-grid">
                    {templates.map((tpl) => (
                      <button
                        key={tpl.id}
                        type="button"
                        className={`template-card ${selectedTplId === tpl.id ? "selected" : ""}`}
                        onClick={() => handleSelectTemplate(tpl)}
                      >
                        <div className="row-wrap" style={{ justifyContent: "space-between", gap: 6 }}>
                          <span style={{ fontWeight: 600, fontSize: 13 }}>{tpl.name}</span>
                          <span className="pill pill-neutral" style={{ fontSize: 10, padding: "1px 6px" }}>
                            {tpl.recommended_fmt.toUpperCase()}
                          </span>
                        </div>
                        <div className="row-wrap" style={{ gap: 6 }}>
                          <span className="pill pill-info" style={{ fontSize: 10, padding: "1px 6px" }}>
                            {tpl.category}
                          </span>
                          {!tpl.is_builtin && (
                            <span className="pill pill-warn" style={{ fontSize: 10, padding: "1px 6px" }}>
                              自定义
                            </span>
                          )}
                        </div>
                        {tpl.description && (
                          <div
                            style={{
                              fontSize: 11.5,
                              color: "var(--text-secondary)",
                              lineHeight: 1.45,
                              marginTop: 2,
                            }}
                          >
                            {tpl.description}
                          </div>
                        )}
                      </button>
                    ))}
                  </div>

                  {/* Inline Create / Edit Template Form */}
                  {editorMode !== "closed" && (
                    <div
                      className="list-item"
                      style={{ borderColor: "var(--accent)", background: "rgba(56, 189, 248, 0.04)" }}
                    >
                      <div className="row-wrap" style={{ justifyContent: "space-between" }}>
                        <strong style={{ fontSize: 13 }}>
                          {editorMode === "create" ? "新建自定义提示词模板" : `编辑模板：${selectedTemplate?.name}`}
                        </strong>
                        <button className="btn btn-sm" onClick={() => setEditorMode("closed")}>
                          <X size={13} /> 收起
                        </button>
                      </div>

                      <div className="template-editor-grid">
                        <div className="field">
                          <label>模板名称</label>
                          <input
                            className="input"
                            placeholder="例如：播客精读笔记"
                            value={formName}
                            onChange={(e) => setFormName(e.target.value)}
                          />
                        </div>
                        <div className="field">
                          <label>分类标签</label>
                          <input
                            className="input"
                            placeholder="会议办公 / 学习整理 / 自定义"
                            value={formCategory}
                            onChange={(e) => setFormCategory(e.target.value)}
                          />
                        </div>
                        <div className="field">
                          <label>推荐导出格式</label>
                          <select
                            className="select"
                            value={formFmt}
                            onChange={(e) => setFormFmt(e.target.value as ExportFmt)}
                          >
                            <option value="md">Markdown (.md)</option>
                            <option value="txt">纯文本 (.txt)</option>
                            <option value="srt">字幕 (.srt)</option>
                            <option value="ass">特效字幕 (.ass)</option>
                          </select>
                        </div>
                      </div>

                      <div className="field">
                        <label>一句话说明</label>
                        <input
                          className="input"
                          placeholder="简要描述这个模板适用于什么场景…"
                          value={formDesc}
                          onChange={(e) => setFormDesc(e.target.value)}
                        />
                      </div>

                      <div className="field">
                        <div className="row-wrap" style={{ justifyContent: "space-between" }}>
                          <label>模板正文（点击右侧变量芯片快速插入）</label>
                        </div>
                        <div className="row-wrap" style={{ gap: 6, marginBottom: 4 }}>
                          {TEMPLATE_VARIABLES.map((v) => (
                            <button
                              key={v.token}
                              type="button"
                              className="var-chip"
                              title={`插入 ${v.label}`}
                              onClick={() => insertVarToken(v.token)}
                            >
                              {v.token} · {v.label}
                            </button>
                          ))}
                        </div>
                        <textarea
                          ref={editorTextareaRef}
                          className="textarea"
                          style={{ minHeight: 170, fontFamily: "var(--font-mono)", fontSize: 12.5 }}
                          value={formContent}
                          onChange={(e) => setFormContent(e.target.value)}
                        />
                      </div>

                      <div className="row-wrap" style={{ justifyContent: "space-between" }}>
                        <div>
                          {editorMode === "edit" && selectedTemplate && (
                            confirmDeleteTplId === selectedTemplate.id ? (
                              <div className="row-wrap">
                                <span style={{ fontSize: 12, color: "#fca5a5" }}>确认删除此模板？</span>
                                <button
                                  className="btn btn-sm btn-danger"
                                  onClick={() => handleDeleteTemplate(selectedTemplate.id)}
                                >
                                  确认删除
                                </button>
                                <button
                                  className="btn btn-sm"
                                  onClick={() => setConfirmDeleteTplId(null)}
                                >
                                  取消
                                </button>
                              </div>
                            ) : (
                              <button
                                className="btn btn-sm btn-danger"
                                onClick={() => setConfirmDeleteTplId(selectedTemplate.id)}
                              >
                                <Trash2 size={13} /> 删除模板
                              </button>
                            )
                          )}
                        </div>
                        <div className="row-wrap">
                          <button className="btn btn-sm" onClick={() => setEditorMode("closed")}>
                            取消
                          </button>
                          <button className="btn btn-sm btn-primary" onClick={handleSaveTemplate}>
                            <Save size={13} /> 保存模板
                          </button>
                        </div>
                      </div>
                    </div>
                  )}

                  {/* Artifact Save-back Directory Hint */}
                  <div className="path-box">
                    <div style={{ display: "flex", flexDirection: "column", gap: 2, minWidth: 0 }}>
                      <span style={{ fontWeight: 600, color: "var(--text-primary)" }}>
                        产物回存目录（已自动注入提示词）
                      </span>
                      <span className="path-code">{detail.artifact_dir}</span>
                    </div>
                    <div className="row-wrap">
                      <button className="btn btn-sm" onClick={handleCopyArtifactDir}>
                        <Copy size={12} /> 复制路径
                      </button>
                      <button className="btn btn-sm" onClick={handleOpenArtifactDir}>
                        <FolderOpen size={12} /> 打开目录
                      </button>
                    </div>
                  </div>

                  {/* Live Rendered Prompt Preview & One-off Tweak */}
                  <div className="field">
                    <div className="row-wrap" style={{ justifyContent: "space-between" }}>
                      <label>
                        实际发送给 Agent 的提示词预览（已替换文件名与产物路径，可直接微调）
                      </label>
                      <div className="row-wrap" style={{ gap: 8 }}>
                        <label className="row-wrap" style={{ gap: 6, fontSize: 12 }}>
                          <span>导出附件格式：</span>
                          <select
                            className="select"
                            style={{ width: 92, padding: "3px 8px", fontSize: 12 }}
                            value={exportFmt}
                            onChange={(e) => setExportFmt(e.target.value as ExportFmt)}
                          >
                            <option value="md">MD</option>
                            <option value="txt">TXT</option>
                            <option value="srt">SRT</option>
                            <option value="ass">ASS</option>
                          </select>
                        </label>
                        {selectedTemplate && selectedTemplate.recommended_fmt !== exportFmt && (
                          <button
                            type="button"
                            className="btn btn-sm"
                            onClick={() => setExportFmt(selectedTemplate.recommended_fmt)}
                          >
                            改用推荐 {selectedTemplate.recommended_fmt.toUpperCase()}
                          </button>
                        )}
                        {promptCustomEdited && (
                          <button
                            type="button"
                            className="btn btn-sm"
                            onClick={() => setPromptCustomEdited(false)}
                          >
                            <RotateCcw size={12} /> 还原模板渲染
                          </button>
                        )}
                      </div>
                    </div>
                    <textarea
                      className="textarea"
                      style={{ minHeight: 200, fontSize: 13, lineHeight: 1.55 }}
                      value={promptDraft}
                      onChange={(e) => {
                        setPromptCustomEdited(true);
                        setPromptDraft(e.target.value);
                      }}
                    />
                  </div>

                  {/* Agent Action Bar */}
                  <div className="row-wrap" style={{ justifyContent: "space-between" }}>
                    <div className="row-wrap">
                      <button
                        className="btn btn-primary"
                        disabled={!promptDraft.trim() || busyAction !== null}
                        onClick={handleExportAndCopyPrompt}
                      >
                        <Download size={14} />
                        {busyAction === "export-copy"
                          ? "处理中…"
                          : `导出 ${exportFmt.toUpperCase()} + 复制提示词`}
                      </button>
                      <button
                        className="btn"
                        disabled={!promptDraft.trim() || busyAction !== null}
                        onClick={handleCopyPromptOnly}
                      >
                        <Copy size={14} /> 仅复制提示词
                      </button>
                      <button
                        className="btn"
                        disabled={!promptDraft.trim() || busyAction !== null}
                        onClick={handleCopyPromptWithTranscript}
                      >
                        <Check size={14} />
                        {busyAction === "copy-all" ? "读取字幕中…" : "复制提示词 + 字幕全文"}
                      </button>
                      <button
                        className="btn"
                        disabled={!promptDraft.trim() || busyAction !== null}
                        onClick={handleExportAgentMarkdown}
                      >
                        <FileCode2 size={14} />
                        {busyAction === "export-agent" ? "生成中…" : "导出 Agent 专用 MD"}
                      </button>
                    </div>
                  </div>
                </div>
              )}

              {/* TAB 3: Agent Processed Artifacts */}
              {activeTab === "artifacts" && (
                <div className="stack-md">
                  <div className="path-box">
                    <div style={{ display: "flex", flexDirection: "column", gap: 2, minWidth: 0 }}>
                      <span style={{ fontWeight: 600, color: "var(--text-primary)" }}>
                        当前会话 Agent 产物目录（切换回本页自动刷新）
                      </span>
                      <span className="path-code">{detail.artifact_dir}</span>
                    </div>
                    <div className="row-wrap">
                      <button className="btn btn-sm" onClick={() => refreshArtifacts(false)}>
                        <RefreshCw size={12} /> 刷新产物
                      </button>
                      <button className="btn btn-sm" onClick={handleCopyArtifactDir}>
                        <Copy size={12} /> 复制路径
                      </button>
                      <button className="btn btn-sm" onClick={handleOpenArtifactDir}>
                        <FolderOpen size={12} /> 打开文件夹
                      </button>
                    </div>
                  </div>

                  {detail.artifacts.length === 0 ? (
                    <div className="empty-state">
                      <div style={{ fontWeight: 600, color: "var(--text-secondary)", marginBottom: 6 }}>
                        尚未检测到该会话的 Agent 处理产物
                      </div>
                      <div style={{ fontSize: 12.5, maxWidth: 520, margin: "0 auto 14px" }}>
                        前往「Agent 提示词模板」导出字幕并复制提示词发送给 Agent，Agent 按提示将结果保存到上方目录后，这里会自动展示并支持在线阅读。
                      </div>
                      <button className="btn btn-sm btn-primary" onClick={() => setActiveTab("prompts")}>
                        <Sparkles size={13} /> 去选用 Agent 提示词模板
                      </button>
                    </div>
                  ) : (
                    <div className="stack-md" style={{ gap: 12 }}>
                      {/* Horizontal Artifact File Selector Strip */}
                      <div className="artifact-strip">
                        {detail.artifacts.map((art) => (
                          <button
                            key={art.name}
                            type="button"
                            className={`artifact-chip ${selectedArtifactName === art.name ? "selected" : ""}`}
                            onClick={() => setSelectedArtifactName(art.name)}
                          >
                            <div
                              style={{
                                fontWeight: 600,
                                fontSize: 12.5,
                                wordBreak: "break-word",
                              }}
                            >
                              {art.name}
                            </div>
                            <div
                              className="row-wrap tabular"
                              style={{
                                justifyContent: "space-between",
                                fontSize: 11,
                                color: "var(--text-muted)",
                              }}
                            >
                              <span>{formatBytes(art.size_bytes)}</span>
                              <span>{art.updated_at.replace("T", " ").slice(5, 16)}</span>
                            </div>
                          </button>
                        ))}
                      </div>

                      {/* Full-width Artifact Content Reader */}
                      <div className="stack-md" style={{ gap: 10 }}>
                        {selectedArtifactMeta && (
                          <div className="row-wrap" style={{ justifyContent: "space-between" }}>
                            <div style={{ minWidth: 0 }}>
                              <div style={{ fontWeight: 600, fontSize: 13.5 }}>{selectedArtifactMeta.name}</div>
                              <div style={{ fontSize: 11, color: "var(--text-muted)" }} className="tabular">
                                {formatBytes(selectedArtifactMeta.size_bytes)} · 更新于{" "}
                                {selectedArtifactMeta.updated_at.replace("T", " ").slice(0, 19)}
                              </div>
                            </div>
                            <div className="row-wrap">
                              {(selectedArtifactMeta.ext === ".md" || selectedArtifactMeta.ext === ".markdown") && (
                                <button
                                  className="btn btn-sm"
                                  onClick={() => setArtifactRawMode((v) => !v)}
                                >
                                  {artifactRawMode ? "渲染视图" : "查看源码"}
                                </button>
                              )}
                              {artifactContent && (
                                <button
                                  className="btn btn-sm"
                                  onClick={async () => {
                                    await copyToClipboard(artifactContent.content);
                                    notify("已复制产物全文");
                                  }}
                                >
                                  <Copy size={12} /> 复制内容
                                </button>
                              )}
                              <a
                                className="btn btn-sm"
                                style={{ textDecoration: "none" }}
                                href={api.downloadSessionArtifactUrl(detail.session.id, selectedArtifactMeta.name)}
                              >
                                <Download size={12} /> 下载
                              </a>
                              <button
                                className="btn btn-sm btn-danger"
                                onClick={() => handleDeleteArtifact(selectedArtifactMeta.name)}
                              >
                                <Trash2 size={12} /> 删除
                              </button>
                            </div>
                          </div>
                        )}

                        <div className="artifact-reader">
                          {artifactLoading ? (
                            <div className="empty-state" style={{ border: "none" }}>
                              正在加载产物内容…
                            </div>
                          ) : !selectedArtifactMeta ? (
                            <div className="empty-state" style={{ border: "none" }}>
                              请在左侧选择一个产物文件。
                            </div>
                          ) : !selectedArtifactMeta.is_text ? (
                            <div className="empty-state" style={{ border: "none" }}>
                              该文件（{selectedArtifactMeta.ext || "二进制"}）不支持直接预览，请点击上方「下载」或「打开文件夹」查看。
                            </div>
                          ) : !artifactContent ? (
                            <div className="empty-state" style={{ border: "none" }}>
                              未能读取文件内容。
                            </div>
                          ) : renderedArtifactHtml && !artifactRawMode ? (
                            <div
                              className="markdown-body"
                              dangerouslySetInnerHTML={{ __html: renderedArtifactHtml }}
                            />
                          ) : (
                            <pre
                              style={{
                                margin: 0,
                                whiteSpace: "pre-wrap",
                                wordBreak: "break-word",
                                fontFamily: "var(--font-mono)",
                                fontSize: 12.5,
                                lineHeight: 1.6,
                              }}
                            >
                              {artifactContent.content}
                            </pre>
                          )}
                        </div>
                      </div>
                    </div>
                  )}
                </div>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  );
};
