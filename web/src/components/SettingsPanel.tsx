import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  Cpu,
  Eye,
  EyeOff,
  Layers,
  PlugZap,
  RotateCcw,
  Save,
  Sparkles,
  Undo2,
} from "lucide-react";
import { api, ASRProviderInfo } from "../api";

interface Props {
  notify: (msg: string) => void;
}

const DEFAULT_OVERLAY = {
  font_family: "Microsoft YaHei UI",
  font_size_original: 15,
  font_size_translated: 21,
  bg_opacity: 0.72,
  max_lines: 2,
  click_through: false,
  display_mode: "bilingual",
  auto_hide_bg: true,
  auto_hide_delay_sec: 3.0,
  text_color_translated: "#ffffff",
  text_color_original: "#cbd5e1",
  text_shadow_strength: "strong",
};

const OVERLAY_PRESETS: Array<{
  id: string;
  label: string;
  swatch: string;
  patch: Partial<typeof DEFAULT_OVERLAY>;
}> = [
  {
    id: "cinema",
    label: "经典影院",
    swatch: "#ffffff",
    patch: {
      text_color_translated: "#ffffff",
      text_color_original: "#cbd5e1",
      text_shadow_strength: "strong",
      bg_opacity: 0.72,
    },
  },
  {
    id: "light-page",
    label: "浅底高对比",
    swatch: "#38bdf8",
    patch: {
      text_color_translated: "#ffffff",
      text_color_original: "#f1f5f9",
      text_shadow_strength: "outline",
      bg_opacity: 0.78,
    },
  },
  {
    id: "warm-yellow",
    label: "暖黄字幕",
    swatch: "#fef08a",
    patch: {
      text_color_translated: "#fef08a",
      text_color_original: "#f1f5f9",
      text_shadow_strength: "outline",
      bg_opacity: 0.68,
    },
  },
  {
    id: "minimal",
    label: "极简通透",
    swatch: "#94a3b8",
    patch: {
      text_color_translated: "#f8fafc",
      text_color_original: "#94a3b8",
      text_shadow_strength: "medium",
      bg_opacity: 0.48,
    },
  },
];

const PREVIEW_SAMPLES = [
  {
    source: "Welcome to LiveSub Studio — real-time bilingual subtitles.",
    translated: "欢迎使用 LiveSub Studio 实时双语悬浮字幕。",
  },
  {
    source: "Move your cursor away to hide the background automatically.",
    translated: "鼠标移开后背景与工具栏将自动隐藏，仅保留清晰文字。",
  },
  {
    source: "Adjust font size, colors, and outline with instant preview.",
    translated: "调节字号、配色与阴影描边，桌面悬浮条同步实时预览。",
  },
  {
    source: "Click Save in Settings to persist your customized look.",
    translated: "调试满意后，点击设置页「保存全部设置」即可永久生效。",
  },
];

function computeTextShadow(strength: string): string {
  switch (strength) {
    case "soft":
      return "0 1px 4px rgba(0, 0, 0, 0.58)";
    case "medium":
      return "0 1px 6px rgba(0, 0, 0, 0.85), 0 0 2px rgba(0, 0, 0, 0.65)";
    case "outline":
      return [
        "-1.5px 0 0 #020617",
        "1.5px 0 0 #020617",
        "0 -1.5px 0 #020617",
        "0 1.5px 0 #020617",
        "-1.2px -1.2px 0 #020617",
        "1.2px -1.2px 0 #020617",
        "-1.2px 1.2px 0 #020617",
        "1.2px 1.2px 0 #020617",
        "0 2px 8px rgba(0, 0, 0, 0.95)",
      ].join(", ");
    case "strong":
    default:
      return [
        "-1px 0 1px rgba(2, 6, 23, 0.88)",
        "1px 0 1px rgba(2, 6, 23, 0.88)",
        "0 -1px 1px rgba(2, 6, 23, 0.88)",
        "0 1px 1px rgba(2, 6, 23, 0.88)",
        "0 2px 10px rgba(0, 0, 0, 0.95)",
      ].join(", ");
  }
}

export const SettingsPanel: React.FC<Props> = ({ notify }) => {
  const [settings, setSettings] = useState<Record<string, any> | null>(null);
  const [savedOverlay, setSavedOverlay] = useState<Record<string, any> | null>(null);
  const [providers, setProviders] = useState<ASRProviderInfo[]>([]);
  const [testingKey, setTestingKey] = useState<string | null>(null);
  const [testResult, setTestResult] = useState<Record<string, string>>({});
  const [saving, setSaving] = useState(false);

  const [previewBackdrop, setPreviewBackdrop] = useState<"dark" | "light" | "checker">("dark");
  const [previewHiddenBg, setPreviewHiddenBg] = useState(false);
  const [syncDesktopPreview, setSyncDesktopPreview] = useState(true);

  const previewActiveRef = useRef(false);
  const previewTimerRef = useRef<number | null>(null);

  useEffect(() => {
    Promise.all([api.getSettings(), api.listASRProviders()]).then(([s, p]) => {
      const mergedOverlay = { ...DEFAULT_OVERLAY, ...(s.overlay || {}) };
      const normalized = { ...s, overlay: mergedOverlay };
      setSettings(normalized);
      setSavedOverlay(mergedOverlay);
      setProviders(p);
    });
  }, []);

  const overlay = settings?.overlay || DEFAULT_OVERLAY;

  const overlayDirty = useMemo(() => {
    if (!savedOverlay || !settings?.overlay) return false;
    return JSON.stringify(settings.overlay) !== JSON.stringify(savedOverlay);
  }, [settings?.overlay, savedOverlay]);

  const shouldBroadcastPreview = syncDesktopPreview && (overlayDirty || previewHiddenBg);

  // Debounced live desktop preview broadcast (does NOT write to DB)
  useEffect(() => {
    if (!settings?.overlay) return;
    if (previewTimerRef.current !== null) {
      window.clearTimeout(previewTimerRef.current);
      previewTimerRef.current = null;
    }

    if (shouldBroadcastPreview) {
      previewTimerRef.current = window.setTimeout(() => {
        previewActiveRef.current = true;
        api
          .previewOverlay({
            active: true,
            overlay: settings.overlay,
            force_hidden_bg: previewHiddenBg,
          })
          .catch(() => {});
      }, 60);
    } else if (previewActiveRef.current) {
      previewActiveRef.current = false;
      api.previewOverlay({ active: false }).catch(() => {});
    }

    return () => {
      if (previewTimerRef.current !== null) {
        window.clearTimeout(previewTimerRef.current);
        previewTimerRef.current = null;
      }
    };
  }, [shouldBroadcastPreview, settings?.overlay, previewHiddenBg]);

  // Ensure temporary preview reverts cleanly on unmount or page close
  useEffect(() => {
    const handleUnload = () => {
      if (previewActiveRef.current && navigator.sendBeacon) {
        const blob = new Blob([JSON.stringify({ active: false })], { type: "application/json" });
        navigator.sendBeacon("/api/settings/overlay-preview", blob);
      }
    };
    window.addEventListener("beforeunload", handleUnload);
    return () => {
      window.removeEventListener("beforeunload", handleUnload);
      if (previewActiveRef.current) {
        previewActiveRef.current = false;
        api.previewOverlay({ active: false }).catch(() => {});
      }
    };
  }, []);

  if (!settings) {
    return <div className="empty-state">加载配置中…</div>;
  }

  const updatePath = (section: string, key: string, value: any) => {
    setSettings((prev) => (prev ? { ...prev, [section]: { ...prev[section], [key]: value } } : prev));
  };

  const patchOverlay = (patch: Record<string, any>) => {
    setSettings((prev) => (prev ? { ...prev, overlay: { ...prev.overlay, ...patch } } : prev));
  };

  const updateTrProfile = (profileName: "realtime" | "video", key: string, value: any) => {
    setSettings((prev) =>
      prev
        ? {
            ...prev,
            translation: {
              ...prev.translation,
              [profileName]: {
                ...prev.translation[profileName],
                [key]: value,
              },
            },
          }
        : prev
    );
  };

  const handleSave = async () => {
    setSaving(true);
    try {
      const updated = await api.patchSettings(settings);
      const mergedOverlay = { ...DEFAULT_OVERLAY, ...(updated.overlay || {}) };
      setSettings({ ...updated, overlay: mergedOverlay });
      setSavedOverlay(mergedOverlay);
      setPreviewHiddenBg(false);
      previewActiveRef.current = false;
      notify("所有设置已保存（悬浮窗样式已永久生效）");
    } catch (e: any) {
      notify(`保存失败：${e.message}`);
    } finally {
      setSaving(false);
    }
  };

  const handleRevertOverlay = () => {
    if (!savedOverlay) return;
    setSettings((prev) => (prev ? { ...prev, overlay: { ...savedOverlay } } : prev));
    setPreviewHiddenBg(false);
    if (previewActiveRef.current) {
      previewActiveRef.current = false;
      api.previewOverlay({ active: false }).catch(() => {});
    }
    notify("已还原为上次保存的悬浮窗外观");
  };

  const handleResetOverlayDefaults = () => {
    patchOverlay({
      display_mode: DEFAULT_OVERLAY.display_mode,
      font_size_translated: DEFAULT_OVERLAY.font_size_translated,
      font_size_original: DEFAULT_OVERLAY.font_size_original,
      bg_opacity: DEFAULT_OVERLAY.bg_opacity,
      max_lines: DEFAULT_OVERLAY.max_lines,
      auto_hide_bg: DEFAULT_OVERLAY.auto_hide_bg,
      auto_hide_delay_sec: DEFAULT_OVERLAY.auto_hide_delay_sec,
      text_color_translated: DEFAULT_OVERLAY.text_color_translated,
      text_color_original: DEFAULT_OVERLAY.text_color_original,
      text_shadow_strength: DEFAULT_OVERLAY.text_shadow_strength,
    });
    notify("已载入默认外观预设（可实时预览，点击保存后生效）");
  };

  const handleTest = async (profileName: "realtime" | "video") => {
    const p = settings.translation[profileName];
    setTestingKey(profileName);
    try {
      const res = await api.testLLM({
        base_url: p.base_url,
        api_key: p.api_key || "",
        model: p.model,
      });
      const modelsHint =
        res.available_models.length > 0 ? `（检测到 ${res.available_models.length} 个可用模型）` : "";
      setTestResult((prev) => ({ ...prev, [profileName]: `连接成功！测试译文：“${res.reply}” ${modelsHint}` }));
      notify(`${profileName === "realtime" ? "实时" : "视频"}翻译接口测试成功`);
    } catch (e: any) {
      setTestResult((prev) => ({ ...prev, [profileName]: `失败：${e.message}` }));
      notify(`连接失败：${e.message}`);
    } finally {
      setTestingKey(null);
    }
  };

  const visibleSamples = PREVIEW_SAMPLES.slice(0, Math.max(1, Math.min(4, Number(overlay.max_lines) || 2)));
  const textShadowCss = computeTextShadow(overlay.text_shadow_strength || "strong");
  const modeLabelMap: Record<string, string> = {
    bilingual: "双语",
    translated: "仅译文",
    original: "仅原文",
  };

  return (
    <div className="stack-lg">
      <div className="page-header">
        <div>
          <h1 className="page-title">引擎、翻译接口与悬浮窗设置</h1>
          <p className="page-desc">
            ASR 支持插件化扩展；翻译纯走 OpenAI 兼容接口（本地 Ollama / LM Studio 或云端 API），悬浮窗外观支持双端实时预览。
          </p>
        </div>
        <button className="btn btn-primary" onClick={handleSave} disabled={saving}>
          <Save size={14} /> {saving ? "保存中..." : "保存全部设置"}
        </button>
      </div>

      {/* Floating Overlay Appearance + Live Preview */}
      <div className="panel stack-md">
        <div className="row-wrap" style={{ justifyContent: "space-between" }}>
          <div className="row-wrap">
            <h2 className="panel-title" style={{ margin: 0 }}>
              <Layers size={16} /> 桌面悬浮字幕条外观与实时预览
            </h2>
            {shouldBroadcastPreview ? (
              <span className="pill pill-info">桌面同步预览中（未保存）</span>
            ) : overlayDirty ? (
              <span className="pill pill-warn">有未保存修改</span>
            ) : (
              <span className="pill pill-success">已与保存配置同步</span>
            )}
          </div>
          <div className="row-wrap">
            {overlayDirty && (
              <button className="btn btn-sm" onClick={handleRevertOverlay}>
                <Undo2 size={13} /> 还原已保存
              </button>
            )}
            <button className="btn btn-sm" onClick={handleResetOverlayDefaults}>
              <RotateCcw size={13} /> 恢复默认外观
            </button>
          </div>
        </div>

        {/* Embedded High-Fidelity Live Preview */}
        <div className="overlay-preview-shell">
          <div className="overlay-preview-bar">
            <div className="row-wrap" style={{ gap: 8 }}>
              <span style={{ fontSize: 12, color: "var(--text-secondary)", fontWeight: 600 }}>模拟底色</span>
              <div className="segmented" role="group" aria-label="模拟桌面底色">
                {(
                  [
                    ["dark", "深色画面"],
                    ["light", "浅色网页"],
                    ["checker", "透明网格"],
                  ] as const
                ).map(([key, label]) => (
                  <button
                    key={key}
                    type="button"
                    className={`segmented-btn ${previewBackdrop === key ? "active" : ""}`}
                    onClick={() => setPreviewBackdrop(key)}
                  >
                    {label}
                  </button>
                ))}
              </div>
            </div>

            <div className="row-wrap" style={{ gap: 10 }}>
              <div className="segmented" role="group" aria-label="悬浮条状态预览">
                <button
                  type="button"
                  className={`segmented-btn ${!previewHiddenBg ? "active" : ""}`}
                  onClick={() => setPreviewHiddenBg(false)}
                >
                  <Eye size={12} /> 悬停态（带背景）
                </button>
                <button
                  type="button"
                  className={`segmented-btn ${previewHiddenBg ? "active" : ""}`}
                  onClick={() => setPreviewHiddenBg(true)}
                >
                  <EyeOff size={12} /> 离开隐藏态（纯文字）
                </button>
              </div>
              <label className="checkbox-row" style={{ fontSize: 12 }}>
                <input
                  type="checkbox"
                  checked={syncDesktopPreview}
                  onChange={(e) => setSyncDesktopPreview(e.target.checked)}
                />
                同步到真实桌面悬浮条
              </label>
            </div>
          </div>

          <div className={`overlay-preview-stage backdrop-${previewBackdrop}`}>
            <div
              className="overlay-mock-card"
              style={{
                background: previewHiddenBg
                  ? "transparent"
                  : `rgba(11, 15, 25, ${Math.max(0.15, Math.min(0.96, Number(overlay.bg_opacity) || 0.72))})`,
                border: previewHiddenBg
                  ? "1px solid transparent"
                  : "1px solid rgba(56, 189, 248, 0.55)",
              }}
            >
              <div className={`overlay-mock-toolbar ${previewHiddenBg ? "hidden-chrome" : ""}`}>
                <span style={{ color: "#10b981", fontSize: 10 }}>●</span>
                <span className="overlay-mock-pill">🔊 Chrome — YouTube Live</span>
                <span className="overlay-mock-pill">刷新</span>
                <span className="overlay-mock-pill">🎯 吸管</span>
                <span className="overlay-mock-pill primary">⏹ 停止</span>
                <span style={{ flex: 1 }} />
                <span className="overlay-mock-pill">{modeLabelMap[overlay.display_mode] || "双语"}</span>
                <span className="overlay-mock-pill">🔓 穿透</span>
                <span className="overlay-mock-pill">控制台</span>
              </div>

              <div
                className="overlay-mock-body"
                style={{
                  fontFamily: overlay.font_family || "Microsoft YaHei UI, sans-serif",
                  textShadow: textShadowCss,
                }}
              >
                {visibleSamples.map((line, idx) => (
                  <div key={idx} style={{ marginBottom: idx < visibleSamples.length - 1 ? 4 : 0 }}>
                    {overlay.display_mode === "original" ? (
                      <div
                        style={{
                          fontSize: `${overlay.font_size_translated}px`,
                          color: overlay.text_color_translated || "#ffffff",
                          lineHeight: 1.35,
                        }}
                      >
                        {line.source}
                      </div>
                    ) : overlay.display_mode === "translated" ? (
                      <div
                        style={{
                          fontSize: `${overlay.font_size_translated}px`,
                          fontWeight: 600,
                          color: overlay.text_color_translated || "#ffffff",
                          lineHeight: 1.35,
                        }}
                      >
                        {line.translated}
                      </div>
                    ) : (
                      <>
                        <div
                          style={{
                            fontSize: `${overlay.font_size_translated}px`,
                            fontWeight: 600,
                            color: overlay.text_color_translated || "#ffffff",
                            lineHeight: 1.35,
                          }}
                        >
                          {line.translated}
                        </div>
                        <div
                          style={{
                            fontSize: `${overlay.font_size_original}px`,
                            color: overlay.text_color_original || "#cbd5e1",
                            lineHeight: 1.3,
                          }}
                        >
                          {line.source}
                        </div>
                      </>
                    )}
                  </div>
                ))}
              </div>

              <div className={`overlay-mock-grip ${previewHiddenBg ? "hidden-chrome" : ""}`}>
                <span className="overlay-mock-grip-mark" />
              </div>
            </div>
          </div>

          <div
            className="row-wrap"
            style={{
              justifyContent: "space-between",
              padding: "8px 14px",
              borderTop: "1px solid var(--border-subtle)",
              fontSize: 12,
              color: "var(--text-secondary)",
            }}
          >
            <span>
              {overlay.auto_hide_bg
                ? `自动隐藏已开启：鼠标离开悬浮窗 ${Number(overlay.auto_hide_delay_sec || 3).toFixed(1)} 秒后自动隐藏背景、边框与工具栏，移入立即恢复。`
                : "自动隐藏已关闭：悬浮窗背景与工具栏将持续显示（开启鼠标穿透时除外）。"}
            </span>
            <span style={{ color: "var(--text-muted)" }}>修改仅临时预览，点右上角「保存全部设置」持久化</span>
          </div>
        </div>

        {/* Readability Presets */}
        <div className="row-wrap" style={{ justifyContent: "space-between" }}>
          <div className="preset-strip">
            <span style={{ fontSize: 12, color: "var(--text-secondary)", fontWeight: 600 }}>可读性预设：</span>
            {OVERLAY_PRESETS.map((preset) => (
              <button
                key={preset.id}
                type="button"
                className="preset-btn"
                onClick={() => patchOverlay(preset.patch)}
              >
                <span className="preset-swatch" style={{ background: preset.swatch }} />
                {preset.label}
              </button>
            ))}
          </div>
        </div>

        {/* Overlay Tuning Controls */}
        <div className="grid-3">
          <div className="field">
            <label>显示模式</label>
            <select
              className="select"
              value={overlay.display_mode}
              onChange={(e) => updatePath("overlay", "display_mode", e.target.value)}
            >
              <option value="bilingual">双语对照（译文+原文）</option>
              <option value="translated">仅显示译文</option>
              <option value="original">仅显示原文</option>
            </select>
          </div>
          <div className="field">
            <label>译文字号：{overlay.font_size_translated}px</label>
            <input
              type="range"
              min={14}
              max={36}
              value={overlay.font_size_translated}
              onChange={(e) => updatePath("overlay", "font_size_translated", Number(e.target.value))}
            />
          </div>
          <div className="field">
            <label>原文字号：{overlay.font_size_original}px</label>
            <input
              type="range"
              min={11}
              max={28}
              value={overlay.font_size_original}
              onChange={(e) => updatePath("overlay", "font_size_original", Number(e.target.value))}
            />
          </div>

          <div className="field">
            <label>悬停态背景不透明度：{Math.round((overlay.bg_opacity ?? 0.72) * 100)}%</label>
            <input
              type="range"
              min={15}
              max={95}
              value={Math.round((overlay.bg_opacity ?? 0.72) * 100)}
              onChange={(e) => updatePath("overlay", "bg_opacity", Number(e.target.value) / 100)}
            />
          </div>
          <div className="field">
            <label>悬浮条同时保留句数</label>
            <select
              className="select"
              value={overlay.max_lines}
              onChange={(e) => updatePath("overlay", "max_lines", Number(e.target.value))}
            >
              <option value={1}>1 句（最精简）</option>
              <option value={2}>2 句（推荐）</option>
              <option value={3}>3 句</option>
              <option value={4}>4 句</option>
            </select>
          </div>
          <div className="field">
            <label>文字描边 / 阴影强度</label>
            <select
              className="select"
              value={overlay.text_shadow_strength || "strong"}
              onChange={(e) => updatePath("overlay", "text_shadow_strength", e.target.value)}
            >
              <option value="soft">柔和阴影（适合暗色视频）</option>
              <option value="medium">标准阴影</option>
              <option value="strong">强对比阴影（推荐，无背景依然清晰）</option>
              <option value="outline">黑色描边 + 阴影（浅色网页最强可读）</option>
            </select>
          </div>

          <div className="field">
            <label>鼠标离开自动隐藏背景与工具栏</label>
            <div
              style={{
                display: "flex",
                alignItems: "center",
                minHeight: 38,
                padding: "0 10px",
                borderRadius: "var(--radius-sm)",
                background: "var(--bg-elevated)",
                border: "1px solid var(--border-subtle)",
              }}
            >
              <label className="checkbox-row">
                <input
                  type="checkbox"
                  checked={Boolean(overlay.auto_hide_bg)}
                  onChange={(e) => updatePath("overlay", "auto_hide_bg", e.target.checked)}
                />
                启用自动隐藏（仅留悬浮文字）
              </label>
            </div>
          </div>
          <div className="field">
            <label>
              隐藏延迟：{Number(overlay.auto_hide_delay_sec ?? 3.0).toFixed(1)} 秒
            </label>
            <input
              type="range"
              min={0.5}
              max={15}
              step={0.5}
              disabled={!overlay.auto_hide_bg}
              value={Number(overlay.auto_hide_delay_sec ?? 3.0)}
              onChange={(e) => updatePath("overlay", "auto_hide_delay_sec", Number(e.target.value))}
            />
          </div>
          <div className="field">
            <label>实时草稿刷新间隔（秒）</label>
            <input
              className="input tabular"
              type="number"
              step="0.1"
              min="0.4"
              max="2.5"
              value={settings.realtime.partial_interval_sec}
              onChange={(e) => updatePath("realtime", "partial_interval_sec", parseFloat(e.target.value) || 0.8)}
            />
          </div>

          <div className="field">
            <label>主字幕 / 译文颜色</label>
            <div className="color-field-row">
              <input
                type="color"
                value={overlay.text_color_translated || "#ffffff"}
                onChange={(e) => updatePath("overlay", "text_color_translated", e.target.value)}
              />
              <span className="tabular" style={{ fontSize: 12, color: "var(--text-secondary)" }}>
                {(overlay.text_color_translated || "#ffffff").toUpperCase()}
              </span>
            </div>
          </div>
          <div className="field">
            <label>副字幕 / 原文颜色</label>
            <div className="color-field-row">
              <input
                type="color"
                value={overlay.text_color_original || "#cbd5e1"}
                onChange={(e) => updatePath("overlay", "text_color_original", e.target.value)}
              />
              <span className="tabular" style={{ fontSize: 12, color: "var(--text-secondary)" }}>
                {(overlay.text_color_original || "#cbd5e1").toUpperCase()}
              </span>
            </div>
          </div>
          <div className="field">
            <label>历史会话保存策略</label>
            <div
              style={{
                display: "flex",
                alignItems: "center",
                minHeight: 38,
                padding: "0 10px",
                borderRadius: "var(--radius-sm)",
                background: "var(--bg-elevated)",
                border: "1px solid var(--border-subtle)",
              }}
            >
              <label className="checkbox-row">
                <input
                  type="checkbox"
                  checked={Boolean(settings.realtime?.save_empty_sessions)}
                  onChange={(e) => updatePath("realtime", "save_empty_sessions", e.target.checked)}
                />
                保留无识别内容的空会话（默认关闭）
              </label>
            </div>
          </div>
        </div>
      </div>

      {/* ASR Engine */}
      <div className="panel stack-md">
        <h2 className="panel-title">
          <Cpu size={16} /> 本地语音识别（ASR）插件与模型
        </h2>
        <div className="grid-3">
          {providers.map((p) => (
            <div
              key={p.id}
              className="list-item"
              style={{
                borderColor: settings.asr.provider === p.id ? "var(--accent)" : undefined,
                opacity: p.available ? 1 : 0.6,
              }}
            >
              <div className="row-wrap" style={{ justifyContent: "space-between" }}>
                <span style={{ fontWeight: 600 }}>{p.name}</span>
                <span className={`pill ${p.available ? "pill-success" : "pill-neutral"}`}>
                  {p.available ? "已就绪" : "预留扩展"}
                </span>
              </div>
              <div style={{ fontSize: 12, color: "var(--text-secondary)" }}>{p.description}</div>
            </div>
          ))}
        </div>

        <div className="grid-3">
          <div className="field">
            <label>实时监听模型</label>
            <select
              className="select"
              value={settings.asr.realtime_model}
              onChange={(e) => updatePath("asr", "realtime_model", e.target.value)}
            >
              <option value="large-v3-turbo">large-v3-turbo（推荐：高精度+极速）</option>
              <option value="large-v3">large-v3（最高精度）</option>
              <option value="medium">medium</option>
              <option value="small">small（极低显存）</option>
              <option value="base">base</option>
            </select>
          </div>
          <div className="field">
            <label>后台视频制轴模型</label>
            <select
              className="select"
              value={settings.asr.video_model}
              onChange={(e) => updatePath("asr", "video_model", e.target.value)}
            >
              <option value="large-v3-turbo">large-v3-turbo（推荐）</option>
              <option value="large-v3">large-v3（长视频最高精度）</option>
              <option value="medium">medium</option>
              <option value="small">small</option>
            </select>
          </div>
          <div className="field">
            <label>推理设备与精度</label>
            <div className="row-wrap" style={{ flexWrap: "nowrap" }}>
              <select
                className="select"
                value={settings.asr.device}
                onChange={(e) => updatePath("asr", "device", e.target.value)}
              >
                <option value="auto">自动 (优先 CUDA)</option>
                <option value="cuda">强制 CUDA GPU</option>
                <option value="cpu">强制 CPU</option>
              </select>
              <select
                className="select"
                value={settings.asr.compute_type}
                onChange={(e) => updatePath("asr", "compute_type", e.target.value)}
              >
                <option value="auto">自动精度</option>
                <option value="float16">float16</option>
                <option value="int8_float16">int8_float16</option>
                <option value="int8">int8</option>
              </select>
            </div>
          </div>
        </div>
      </div>

      {/* Translation Profiles */}
      <div className="panel stack-md">
        <div className="row-wrap" style={{ justifyContent: "space-between" }}>
          <h2 className="panel-title" style={{ margin: 0 }}>
            <Sparkles size={16} /> 翻译接口配置（OpenAI 兼容：Ollama / LM Studio / DeepSeek / OpenAI）
          </h2>
          <label className="checkbox-row">
            <input
              type="checkbox"
              checked={Boolean(settings.translation.enabled)}
              onChange={(e) => updatePath("translation", "enabled", e.target.checked)}
            />
            启用自动翻译
          </label>
        </div>

        <div className="grid-2">
          {(["realtime", "video"] as const).map((key) => {
            const prof = settings.translation[key];
            return (
              <div className="list-item" key={key}>
                <div className="row-wrap" style={{ justifyContent: "space-between" }}>
                  <span style={{ fontWeight: 600 }}>
                    {key === "realtime" ? "实时字幕翻译配置（侧重低延迟）" : "后台视频翻译配置（侧重上下文质量）"}
                  </span>
                  <button
                    className="btn btn-sm"
                    onClick={() => handleTest(key)}
                    disabled={testingKey === key}
                  >
                    <PlugZap size={13} /> {testingKey === key ? "测试中…" : "测试连接"}
                  </button>
                </div>

                <div className="field">
                  <label>API Base URL</label>
                  <input
                    className="input"
                    placeholder="http://127.0.0.1:11434/v1"
                    value={prof.base_url}
                    onChange={(e) => updateTrProfile(key, "base_url", e.target.value)}
                  />
                </div>
                <div className="grid-2">
                  <div className="field">
                    <label>模型名称</label>
                    <input
                      className="input"
                      placeholder="qwen2.5:7b / deepseek-chat"
                      value={prof.model}
                      onChange={(e) => updateTrProfile(key, "model", e.target.value)}
                    />
                  </div>
                  <div className="field">
                    <label>API Key（本地 Ollama 任意填）</label>
                    <input
                      className="input"
                      type="password"
                      value={prof.api_key}
                      onChange={(e) => updateTrProfile(key, "api_key", e.target.value)}
                    />
                  </div>
                </div>
                <div className="field">
                  <label>系统提示词</label>
                  <textarea
                    className="textarea"
                    value={prof.system_prompt}
                    onChange={(e) => updateTrProfile(key, "system_prompt", e.target.value)}
                  />
                </div>
                {testResult[key] && (
                  <div
                    style={{
                      fontSize: 12,
                      color: testResult[key].startsWith("失败") ? "#f87171" : "#34d399",
                    }}
                  >
                    {testResult[key]}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
};
