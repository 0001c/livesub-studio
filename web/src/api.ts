export interface AudioAppInfo {
  pid: number;
  name: string;
  title: string;
  exe: string;
  has_audio: boolean;
  audio_state: "active" | "inactive" | "none";
}

export interface RealtimeStatus {
  running: boolean;
  session_id: number | null;
  mode: string;
  pid: number | null;
  app_name: string;
  record_audio: boolean;
  started_at: string | null;
  segment_count: number;
  error: string | null;
}

export interface SessionSummary {
  id: number;
  app_name: string;
  pid: number | null;
  capture_mode: string;
  source_lang: string;
  target_lang: string;
  started_at: string;
  ended_at: string | null;
  audio_path: string | null;
  status: string;
  segment_count: number;
  preview: string;
  artifact_count?: number;
}

export interface SessionArtifact {
  name: string;
  path: string;
  size_bytes: number;
  ext: string;
  updated_at: string;
  is_text: boolean;
}

export interface SessionDetailResponse {
  session: SessionSummary;
  segments: SessionSegment[];
  artifact_dir: string;
  artifacts: SessionArtifact[];
}

export interface PromptTemplate {
  id: number;
  slug: string | null;
  name: string;
  category: string;
  description: string;
  recommended_fmt: "md" | "txt" | "srt" | "ass";
  content: string;
  is_builtin: boolean;
  sort_order: number;
  created_at: string;
  updated_at: string;
}

export interface SessionSegment {
  id: number;
  session_id: number;
  seq: number;
  start_ms: number;
  end_ms: number;
  wall_time: string;
  source_text: string;
  translated_text: string;
  language: string;
}

export interface VideoSubtitleSegment {
  index: number;
  start: number;
  end: number;
  text: string;
  translated: string;
  speaker: string;
}

export interface VideoTask {
  id: number;
  source_type: string;
  source_input: string;
  video_path: string | null;
  title: string;
  status: string;
  stage_message: string;
  progress: number;
  options: Record<string, any>;
  output_files: string[];
  segment_count: number;
  segments?: VideoSubtitleSegment[];
  error_message: string | null;
  created_at: string;
  updated_at: string;
}

export interface WatchFolder {
  id: number;
  folder_path: string;
  enabled: boolean;
  recursive: boolean;
  options: Record<string, any>;
  last_scan_at: string | null;
  created_at: string;
}

export interface Glossary {
  id: number;
  name: string;
  description: string;
  style_prompt: string;
  terms: { src: string; dst: string }[];
  created_at: string;
  updated_at: string;
}

export interface ASRProviderInfo {
  id: string;
  name: string;
  available: boolean;
  description: string;
  models: string[];
  supports_word_timestamps: boolean;
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, init);
  if (!res.ok) {
    let msg = `HTTP ${res.status}`;
    try {
      const err = await res.json();
      msg = err.detail || msg;
    } catch {
      msg = (await res.text()) || msg;
    }
    throw new Error(msg);
  }
  return res.json() as Promise<T>;
}

export const api = {
  health: () =>
    request<{ ok: boolean; cuda_devices: number; wasapi_helper_ready: boolean; realtime_running: boolean }>(
      "/api/health"
    ),

  // Realtime
  listApps: () => request<AudioAppInfo[]>("/api/realtime/apps"),
  realtimeStatus: () => request<RealtimeStatus>("/api/realtime/status"),
  startRealtime: (payload: Record<string, any>) =>
    request<RealtimeStatus>("/api/realtime/start", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  stopRealtime: () => request<RealtimeStatus>("/api/realtime/stop", { method: "POST" }),

  // Sessions
  listSessions: (q = "") => request<SessionSummary[]>(`/api/sessions?q=${encodeURIComponent(q)}`),
  getSession: (id: number) => request<SessionDetailResponse>(`/api/sessions/${id}`),
  deleteSession: (id: number) => request<{ ok: boolean }>(`/api/sessions/${id}`, { method: "DELETE" }),
  deleteEmptySessions: () =>
    request<{ ok: boolean; deleted_count: number }>("/api/sessions/empty", { method: "DELETE" }),
  exportSessionUrl: (id: number, fmt: string, mode: string, timestamp: string) =>
    `/api/sessions/${id}/export?fmt=${fmt}&mode=${mode}&timestamp=${timestamp}`,
  fetchSessionExportText: async (id: number, fmt: string, mode: string, timestamp: string) => {
    const res = await fetch(`/api/sessions/${id}/export?fmt=${fmt}&mode=${mode}&timestamp=${timestamp}`);
    if (!res.ok) {
      throw new Error(`导出失败 (HTTP ${res.status})`);
    }
    const rawName = res.headers.get("X-Export-Filename");
    const filename = rawName ? decodeURIComponent(rawName) : "";
    const text = await res.text();
    return { text, filename };
  },
  exportSessionForAgent: async (
    id: number,
    payload: {
      fmt: "md" | "txt";
      mode: "bilingual" | "translated" | "original";
      timestamp: "relative" | "wall" | "none";
      prompt_text: string;
      template_name?: string;
    }
  ) => {
    const res = await fetch(`/api/sessions/${id}/export-agent`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (!res.ok) {
      let msg = `HTTP ${res.status}`;
      try {
        const err = await res.json();
        msg = err.detail || msg;
      } catch {
        msg = (await res.text()) || msg;
      }
      throw new Error(msg);
    }
    const rawName = res.headers.get("X-Export-Filename");
    const filename = rawName ? decodeURIComponent(rawName) : `session_${id}_agent.${payload.fmt}`;
    const blob = await res.blob();
    return { blob, filename };
  },
  listSessionArtifacts: (id: number) =>
    request<{ artifact_dir: string; artifacts: SessionArtifact[] }>(`/api/sessions/${id}/artifacts`),
  getSessionArtifactContent: (id: number, name: string) =>
    request<{ name: string; path: string; size_bytes: number; truncated: boolean; content: string }>(
      `/api/sessions/${id}/artifacts/content?name=${encodeURIComponent(name)}`
    ),
  downloadSessionArtifactUrl: (id: number, name: string) =>
    `/api/sessions/${id}/artifacts/download?name=${encodeURIComponent(name)}`,
  deleteSessionArtifact: (id: number, name: string) =>
    request<{ ok: boolean }>(`/api/sessions/${id}/artifacts?name=${encodeURIComponent(name)}`, {
      method: "DELETE",
    }),
  openSessionArtifactDir: (id: number) =>
    request<{ ok: boolean; opened: boolean; artifact_dir: string }>(`/api/sessions/${id}/artifacts/open-dir`, {
      method: "POST",
    }),

  // Prompt Templates
  listPromptTemplates: () => request<PromptTemplate[]>("/api/prompt-templates"),
  createPromptTemplate: (payload: {
    name: string;
    category: string;
    description: string;
    recommended_fmt: "md" | "txt" | "srt" | "ass";
    content: string;
  }) =>
    request<PromptTemplate>("/api/prompt-templates", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  updatePromptTemplate: (
    id: number,
    payload: {
      name: string;
      category: string;
      description: string;
      recommended_fmt: "md" | "txt" | "srt" | "ass";
      content: string;
    }
  ) =>
    request<PromptTemplate>(`/api/prompt-templates/${id}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  deletePromptTemplate: (id: number) =>
    request<{ ok: boolean }>(`/api/prompt-templates/${id}`, { method: "DELETE" }),
  resetPromptTemplates: () =>
    request<PromptTemplate[]>("/api/prompt-templates/reset", { method: "POST" }),

  // Video Tasks
  listTasks: () => request<VideoTask[]>("/api/tasks"),
  getTask: (id: number) => request<VideoTask>(`/api/tasks/${id}`),
  submitLocalPaths: (paths: string[], recursive: boolean, options: Record<string, any>) =>
    request<VideoTask[]>("/api/tasks/local", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ paths, recursive, options }),
    }),
  uploadMedia: (files: FileList | File[], options: Record<string, any>) => {
    const fd = new FormData();
    Array.from(files).forEach((f) => fd.append("files", f));
    fd.append("options_json", JSON.stringify(options));
    return request<VideoTask[]>("/api/tasks/upload", { method: "POST", body: fd });
  },
  submitUrl: (url: string, options: Record<string, any>) =>
    request<VideoTask>("/api/tasks/url", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url, options }),
    }),
  pauseTask: (id: number) => request<VideoTask>(`/api/tasks/${id}/pause`, { method: "POST" }),
  resumeTask: (id: number) => request<VideoTask>(`/api/tasks/${id}/resume`, { method: "POST" }),
  retryTask: (id: number) => request<VideoTask>(`/api/tasks/${id}/retry`, { method: "POST" }),
  cancelTask: (id: number) => request<VideoTask>(`/api/tasks/${id}/cancel`, { method: "POST" }),
  deleteTask: (id: number) => request<{ ok: boolean }>(`/api/tasks/${id}`, { method: "DELETE" }),
  saveTaskSegments: (
    id: number,
    segments: VideoSubtitleSegment[],
    opts: { reexport: boolean; mux_soft_sub: boolean; burn_hard_sub: boolean }
  ) =>
    request<VideoTask>(`/api/tasks/${id}/segments`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ segments, ...opts }),
    }),

  // Watch Folders
  listWatchFolders: () => request<WatchFolder[]>("/api/watch-folders"),
  createWatchFolder: (payload: Record<string, any>) =>
    request<WatchFolder>("/api/watch-folders", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  updateWatchFolder: (id: number, payload: Record<string, any>) =>
    request<WatchFolder>(`/api/watch-folders/${id}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  scanWatchFolder: (id: number) => request<{ enqueued: number; task_ids: number[] }>(`/api/watch-folders/${id}/scan`, { method: "POST" }),
  deleteWatchFolder: (id: number) => request<{ ok: boolean }>(`/api/watch-folders/${id}`, { method: "DELETE" }),

  // Glossaries & Settings
  listGlossaries: () => request<Glossary[]>("/api/glossaries"),
  createGlossary: (payload: Omit<Glossary, "id" | "created_at" | "updated_at">) =>
    request<Glossary>("/api/glossaries", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  updateGlossary: (id: number, payload: Omit<Glossary, "id" | "created_at" | "updated_at">) =>
    request<Glossary>(`/api/glossaries/${id}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  deleteGlossary: (id: number) => request<{ ok: boolean }>(`/api/glossaries/${id}`, { method: "DELETE" }),

  getSettings: () => request<Record<string, any>>("/api/settings"),
  patchSettings: (patch: Record<string, any>) =>
    request<Record<string, any>>("/api/settings", {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(patch),
    }),
  previewOverlay: (payload: {
    active: boolean;
    overlay?: Record<string, any>;
    force_hidden_bg?: boolean;
  }) =>
    request<{ ok: boolean; active: boolean; overlay: Record<string, any> }>("/api/settings/overlay-preview", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  listASRProviders: () => request<ASRProviderInfo[]>("/api/asr/providers"),
  testLLM: (payload: { base_url: string; api_key: string; model: string }) =>
    request<{ ok: boolean; reply: string; available_models: string[] }>("/api/translation/test", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
};

export function formatMs(ms: number): string {
  const totalSec = Math.max(0, Math.floor(ms / 1000));
  const h = Math.floor(totalSec / 3600);
  const m = Math.floor((totalSec % 3600) / 60);
  const s = totalSec % 60;
  return `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}

export function makeSessionExportFilename(
  session: Pick<SessionSummary, "id" | "app_name">,
  fmt: string,
  mode: string
): string {
  const safeApp = (session.app_name || "session")
    .split("")
    .map((c) => (/[\p{L}\p{N}_-]/u.test(c) ? c : "_"))
    .join("")
    .slice(0, 40);
  return `${safeApp}_session_${session.id}_${mode}.${fmt}`;
}
