import React, { useCallback, useEffect, useState } from "react";
import { BookOpen, Film, FolderSearch, History, Radio, Settings } from "lucide-react";
import { api, Glossary, RealtimeStatus, SessionSegment, VideoTask } from "./api";
import { GlossariesPanel } from "./components/GlossariesPanel";
import { LivePanel } from "./components/LivePanel";
import { SessionsPanel } from "./components/SessionsPanel";
import { SettingsPanel } from "./components/SettingsPanel";
import { VideoTasksPanel } from "./components/VideoTasksPanel";
import { WatchFoldersPanel } from "./components/WatchFoldersPanel";

type NavKey = "live" | "tasks" | "watch" | "history" | "glossaries" | "settings";

export default function App() {
  const [nav, setNav] = useState<NavKey>("live");
  const [health, setHealth] = useState<{ cuda_devices: number; wasapi_helper_ready: boolean } | null>(null);
  const [rtStatus, setRtStatus] = useState<RealtimeStatus | null>(null);
  const [liveSegments, setLiveSegments] = useState<SessionSegment[]>([]);
  const [partialText, setPartialText] = useState("");
  const [tasks, setTasks] = useState<VideoTask[]>([]);
  const [glossaries, setGlossaries] = useState<Glossary[]>([]);
  const [toast, setToast] = useState<string | null>(null);

  const notify = useCallback((msg: string) => {
    setToast(msg);
    setTimeout(() => setToast((cur) => (cur === msg ? null : cur)), 3400);
  }, []);

  const refreshTasks = useCallback(() => {
    api.listTasks().then(setTasks).catch(() => {});
  }, []);

  const refreshGlossaries = useCallback(() => {
    api.listGlossaries().then(setGlossaries).catch(() => {});
  }, []);

  const refreshStatus = useCallback(() => {
    api.realtimeStatus().then(setRtStatus).catch(() => {});
  }, []);

  const refreshAll = useCallback(() => {
    api.health().then(setHealth).catch(() => {});
    refreshStatus();
    refreshTasks();
    refreshGlossaries();
  }, [refreshStatus, refreshTasks, refreshGlossaries]);

  useEffect(() => {
    refreshAll();
  }, [refreshAll]);

  // Retry health check automatically if backend was still booting when tab opened
  useEffect(() => {
    if (health !== null) return;
    const id = window.setInterval(() => {
      api.health().then(setHealth).catch(() => {});
    }, 2500);
    return () => window.clearInterval(id);
  }, [health]);

  // Shared live WebSocket subscription
  useEffect(() => {
    let ws: WebSocket | null = null;
    let alive = true;
    let timer: number | undefined;

    const connect = () => {
      if (!alive) return;
      const proto = window.location.protocol === "https:" ? "wss" : "ws";
      ws = new WebSocket(`${proto}://${window.location.host}/api/realtime/ws`);
      ws.onopen = () => {
        refreshAll();
      };
      ws.onmessage = (ev) => {
        try {
          const msg = JSON.parse(ev.data);
          const { type, data } = msg;
          if (type === "realtime_status") {
            setRtStatus(data);
            if (!data.running) setPartialText("");
          } else if (type === "subtitle_partial") {
            setPartialText(data.text || "");
          } else if (type === "subtitle_final") {
            setPartialText("");
            setLiveSegments((prev) => [...prev.slice(-200), data]);
          } else if (type === "subtitle_translation") {
            setLiveSegments((prev) =>
              prev.map((s) => (s.id === data.id ? { ...s, translated_text: data.translated_text } : s))
            );
          } else if (type === "video_task_update") {
            setTasks((prev) => {
              const exists = prev.some((t) => t.id === data.id);
              if (exists) return prev.map((t) => (t.id === data.id ? { ...t, ...data } : t));
              return [data, ...prev];
            });
          } else if (type === "realtime_error") {
            notify(`实时监听提示：${data.message}`);
          }
        } catch {
          // ignore ping/pong
        }
      };
      ws.onclose = () => {
        if (alive) timer = window.setTimeout(connect, 1800);
      };
    };

    connect();
    return () => {
      alive = false;
      if (timer) window.clearTimeout(timer);
      ws?.close();
    };
  }, [notify]);

  const activeTasksCount = tasks.filter((t) =>
    ["queued", "downloading", "extracting", "transcribing", "diarizing", "translating", "exporting", "paused_for_realtime"].includes(
      t.status
    )
  ).length;

  const navItems: { key: NavKey; label: string; icon: React.ReactNode; badge?: string | number }[] = [
    { key: "live", label: "实时监听", icon: <Radio size={16} />, badge: rtStatus?.running ? "LIVE" : undefined },
    { key: "tasks", label: "视频字幕队列", icon: <Film size={16} />, badge: activeTasksCount || undefined },
    { key: "watch", label: "目录自动监控", icon: <FolderSearch size={16} /> },
    { key: "history", label: "历史字幕记录", icon: <History size={16} /> },
    { key: "glossaries", label: "术语表与风格", icon: <BookOpen size={16} /> },
    { key: "settings", label: "引擎与设置", icon: <Settings size={16} /> },
  ];

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="brand">
          <div className="brand-mark">LS</div>
          <div>
            <div className="brand-name">LiveSub Studio</div>
            <div className="brand-sub">本地实时与视频字幕台</div>
          </div>
        </div>

        <nav className="nav-list">
          {navItems.map((item) => (
            <button
              key={item.key}
              className={`nav-item ${nav === item.key ? "active" : ""}`}
              onClick={() => setNav(item.key)}
            >
              {item.icon}
              <span>{item.label}</span>
              {item.badge !== undefined && <span className="nav-badge tabular">{item.badge}</span>}
            </button>
          ))}
        </nav>

        <div className="sidebar-status">
          <div className="status-row">
            <span>CUDA GPU</span>
            <span>
              <span className={`dot ${health && health.cuda_devices > 0 ? "ok" : "warn"}`} />{" "}
              {health ? (health.cuda_devices > 0 ? "已就绪" : "CPU模式") : "检测中"}
            </span>
          </div>
          <div className="status-row">
            <span>WASAPI 进程捕获</span>
            <span>
              <span className={`dot ${health?.wasapi_helper_ready ? "ok" : "warn"}`} />{" "}
              {health ? (health.wasapi_helper_ready ? "就绪" : "缺失") : "检测中"}
            </span>
          </div>
          <div className="status-row">
            <span>实时监听</span>
            <span>
              <span className={`dot ${rtStatus?.running ? "ok" : "off"}`} />{" "}
              {rtStatus?.running ? "运行中" : "待机"}
            </span>
          </div>
        </div>
      </aside>

      <main className="main-content">
        {nav === "live" && (
          <LivePanel
            status={rtStatus}
            liveSegments={liveSegments}
            partialText={partialText}
            glossaries={glossaries}
            onRefreshStatus={refreshStatus}
            notify={notify}
          />
        )}
        {nav === "tasks" && (
          <VideoTasksPanel
            tasks={tasks}
            glossaries={glossaries}
            onRefresh={refreshTasks}
            notify={notify}
          />
        )}
        {nav === "watch" && (
          <WatchFoldersPanel
            glossaries={glossaries}
            notify={notify}
            onTasksChanged={refreshTasks}
          />
        )}
        {nav === "history" && <SessionsPanel notify={notify} />}
        {nav === "glossaries" && (
          <GlossariesPanel glossaries={glossaries} onRefresh={refreshGlossaries} notify={notify} />
        )}
        {nav === "settings" && <SettingsPanel notify={notify} />}
      </main>

      {toast && <div className="toast">{toast}</div>}
    </div>
  );
}
