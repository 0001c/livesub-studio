import React, { useEffect, useState } from "react";
import { FolderSearch, Plus, RefreshCw, Trash2 } from "lucide-react";
import { api, Glossary, WatchFolder } from "../api";

interface Props {
  glossaries: Glossary[];
  notify: (msg: string) => void;
  onTasksChanged: () => void;
}

export const WatchFoldersPanel: React.FC<Props> = ({ glossaries, notify, onTasksChanged }) => {
  const [folders, setFolders] = useState<WatchFolder[]>([]);
  const [pathInput, setPathInput] = useState("");
  const [recursive, setRecursive] = useState(true);
  const [outputFormat, setOutputFormat] = useState<"srt" | "ass" | "both">("srt");
  const [bilingual, setBilingual] = useState(true);
  const [diarization, setDiarization] = useState(false);
  const [muxSoft, setMuxSoft] = useState(false);
  const [glossaryId, setGlossaryId] = useState("");

  const load = async () => {
    try {
      setFolders(await api.listWatchFolders());
    } catch (e: any) {
      notify(`加载监控目录失败：${e.message}`);
    }
  };

  useEffect(() => {
    load();
  }, []);

  const handleAdd = async () => {
    if (!pathInput.trim()) return;
    try {
      await api.createWatchFolder({
        folder_path: pathInput.trim(),
        enabled: true,
        recursive,
        options: {
          source_language: "auto",
          target_language: "zh-CN",
          translate: true,
          output_format: outputFormat,
          bilingual,
          diarization,
          mux_soft_sub: muxSoft,
          burn_hard_sub: false,
          glossary_id: glossaryId ? Number(glossaryId) : null,
          skip_existing: true,
        },
      });
      setPathInput("");
      await load();
      notify("已添加自动监控目录");
    } catch (e: any) {
      notify(`添加失败：${e.message}`);
    }
  };

  const handleScan = async (id: number) => {
    try {
      const res = await api.scanWatchFolder(id);
      notify(`扫描完成，新入队 ${res.enqueued} 个视频（已有外挂字幕的文件已自动跳过）`);
      load();
      if (res.enqueued > 0) onTasksChanged();
    } catch (e: any) {
      notify(`扫描失败：${e.message}`);
    }
  };

  const handleToggle = async (f: WatchFolder) => {
    await api.updateWatchFolder(f.id, { enabled: !f.enabled });
    load();
  };

  const handleDelete = async (id: number) => {
    await api.deleteWatchFolder(id);
    load();
    notify("已移除监控目录");
  };

  return (
    <div className="stack-lg">
      <div className="page-header">
        <div>
          <h1 className="page-title">目录自动监控</h1>
          <p className="page-desc">
            检测到目录内有新视频写入完成后，自动加入后台队列生成字幕；已存在同名外挂字幕的视频自动跳过。
          </p>
        </div>
      </div>

      <div className="panel stack-md">
        <h2 className="panel-title">
          <Plus size={16} /> 添加监控目录
        </h2>
        <div className="grid-3">
          <div className="field" style={{ gridColumn: "span 2" }}>
            <label>本地目录完整路径</label>
            <input
              className="input"
              placeholder="例如：D:\Downloads\RawVideos"
              value={pathInput}
              onChange={(e) => setPathInput(e.target.value)}
            />
          </div>
          <div className="field">
            <label>字幕格式</label>
            <select
              className="select"
              value={outputFormat}
              onChange={(e) => setOutputFormat(e.target.value as "srt" | "ass" | "both")}
            >
              <option value="srt">SRT</option>
              <option value="ass">ASS</option>
              <option value="both">SRT + ASS</option>
            </select>
          </div>
        </div>

        <div className="row-wrap" style={{ justifyContent: "space-between" }}>
          <div className="row-wrap" style={{ gap: 16 }}>
            <label className="checkbox-row">
              <input type="checkbox" checked={recursive} onChange={(e) => setRecursive(e.target.checked)} />
              监控子目录
            </label>
            <label className="checkbox-row">
              <input type="checkbox" checked={bilingual} onChange={(e) => setBilingual(e.target.checked)} />
              双语字幕
            </label>
            <label className="checkbox-row">
              <input type="checkbox" checked={diarization} onChange={(e) => setDiarization(e.target.checked)} />
              多说话人区分
            </label>
            <label className="checkbox-row">
              <input type="checkbox" checked={muxSoft} onChange={(e) => setMuxSoft(e.target.checked)} />
              无损内封软字幕
            </label>
            <select
              className="select"
              style={{ width: 170 }}
              value={glossaryId}
              onChange={(e) => setGlossaryId(e.target.value)}
            >
              <option value="">默认术语表</option>
              {glossaries.map((g) => (
                <option key={g.id} value={String(g.id)}>
                  {g.name}
                </option>
              ))}
            </select>
          </div>
          <button className="btn btn-primary" onClick={handleAdd}>
            <Plus size={14} /> 添加目录
          </button>
        </div>
      </div>

      <div className="panel stack-md">
        <h2 className="panel-title">
          <FolderSearch size={16} /> 已配置的监控目录（{folders.length}）
        </h2>
        {folders.length === 0 ? (
          <div className="empty-state">尚未配置任何自动监控目录。</div>
        ) : (
          <div className="stack-md">
            {folders.map((f) => (
              <div className="list-item" key={f.id}>
                <div className="row-wrap" style={{ justifyContent: "space-between" }}>
                  <div>
                    <div style={{ fontWeight: 600 }}>{f.folder_path}</div>
                    <div style={{ fontSize: 12, color: "var(--text-secondary)", marginTop: 2 }}>
                      {f.recursive ? "递归子目录" : "仅当前目录"} · 格式{" "}
                      {(f.options?.output_format || "srt").toUpperCase()} ·{" "}
                      {f.options?.bilingual ? "双语" : "单语"}
                      {f.last_scan_at ? ` · 上次扫描：${f.last_scan_at}` : ""}
                    </div>
                  </div>
                  <div className="row-wrap">
                    <span className={`pill ${f.enabled ? "pill-success" : "pill-neutral"}`}>
                      {f.enabled ? "监控中" : "已停用"}
                    </span>
                    <button className="btn btn-sm" onClick={() => handleScan(f.id)}>
                      <RefreshCw size={13} /> 立即扫描
                    </button>
                    <button className="btn btn-sm" onClick={() => handleToggle(f)}>
                      {f.enabled ? "停用" : "启用"}
                    </button>
                    <button className="btn btn-sm btn-danger" onClick={() => handleDelete(f.id)}>
                      <Trash2 size={13} />
                    </button>
                  </div>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
};
