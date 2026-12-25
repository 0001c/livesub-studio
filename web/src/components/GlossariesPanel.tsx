import React, { useState } from "react";
import { BookOpen, Plus, Save, Trash2 } from "lucide-react";
import { api, Glossary } from "../api";

interface Props {
  glossaries: Glossary[];
  onRefresh: () => void;
  notify: (msg: string) => void;
}

export const GlossariesPanel: React.FC<Props> = ({ glossaries, onRefresh, notify }) => {
  const [selectedId, setSelectedId] = useState<number | "new">("new");
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [stylePrompt, setStylePrompt] = useState("");
  const [terms, setTerms] = useState<{ src: string; dst: string }[]>([{ src: "", dst: "" }]);

  const loadForEdit = (g: Glossary) => {
    setSelectedId(g.id);
    setName(g.name);
    setDescription(g.description);
    setStylePrompt(g.style_prompt);
    setTerms(g.terms.length > 0 ? g.terms : [{ src: "", dst: "" }]);
  };

  const resetNew = () => {
    setSelectedId("new");
    setName("");
    setDescription("");
    setStylePrompt("");
    setTerms([{ src: "", dst: "" }]);
  };

  const handleSave = async () => {
    if (!name.trim()) {
      notify("请输入术语表名称");
      return;
    }
    const cleanTerms = terms.filter((t) => t.src.trim() && t.dst.trim());
    const payload = {
      name: name.trim(),
      description: description.trim(),
      style_prompt: stylePrompt.trim(),
      terms: cleanTerms,
    };
    try {
      if (selectedId === "new") {
        const created = await api.createGlossary(payload);
        setSelectedId(created.id);
        notify("已创建新术语表");
      } else {
        await api.updateGlossary(selectedId, payload);
        notify("术语表已保存更新");
      }
      onRefresh();
    } catch (e: any) {
      notify(`保存失败：${e.message}`);
    }
  };

  const handleDelete = async (id: number) => {
    await api.deleteGlossary(id);
    notify("已删除术语表");
    resetNew();
    onRefresh();
  };

  return (
    <div className="stack-lg">
      <div className="page-header">
        <div>
          <h1 className="page-title">术语表与翻译风格</h1>
          <p className="page-desc">
            按动漫、游戏、技术课程或播客领域配置专有名词映射与风格 Prompt，实时字幕与后台视频翻译均可直接复用。
          </p>
        </div>
        <button className="btn btn-primary" onClick={resetNew}>
          <Plus size={14} /> 新建术语表
        </button>
      </div>

      <div className="split-view">
        <div className="panel stack-md">
          <h2 className="panel-title" style={{ margin: 0 }}>
            <BookOpen size={16} /> 已保存方案（{glossaries.length}）
          </h2>
          {glossaries.length === 0 ? (
            <div className="empty-state">暂无术语表，请在右侧创建第一个方案。</div>
          ) : (
            <div className="list-selectable">
              {glossaries.map((g) => (
                <button
                  key={g.id}
                  className={`select-card ${selectedId === g.id ? "selected" : ""}`}
                  onClick={() => loadForEdit(g)}
                >
                  <div className="row-wrap" style={{ justifyContent: "space-between" }}>
                    <span style={{ fontWeight: 600 }}>{g.name}</span>
                    <span className="pill pill-neutral">{g.terms.length} 词条</span>
                  </div>
                  {g.description && (
                    <div style={{ fontSize: 12, color: "var(--text-secondary)", marginTop: 4 }}>{g.description}</div>
                  )}
                </button>
              ))}
            </div>
          )}
        </div>

        <div className="panel stack-md">
          <div className="row-wrap" style={{ justifyContent: "space-between" }}>
            <h2 className="panel-title" style={{ margin: 0 }}>
              {selectedId === "new" ? "新建术语表与风格" : `编辑：${name}`}
            </h2>
            {selectedId !== "new" && (
              <button className="btn btn-sm btn-danger" onClick={() => handleDelete(selectedId)}>
                <Trash2 size={13} /> 删除
              </button>
            )}
          </div>

          <div className="grid-2">
            <div className="field">
              <label>方案名称</label>
              <input
                className="input"
                placeholder="例如：二次元日常口语 / AI 技术演讲"
                value={name}
                onChange={(e) => setName(e.target.value)}
              />
            </div>
            <div className="field">
              <label>简介（可选）</label>
              <input
                className="input"
                placeholder="简要说明适用场景"
                value={description}
                onChange={(e) => setDescription(e.target.value)}
              />
            </div>
          </div>

          <div className="field">
            <label>翻译风格与领域提示词（Style Prompt）</label>
            <textarea
              className="textarea"
              placeholder="例如：译文采用自然口语风格，保留角色称呼习惯，技术术语尽量保留英文缩写…"
              value={stylePrompt}
              onChange={(e) => setStylePrompt(e.target.value)}
            />
          </div>

          <div className="field">
            <div className="row-wrap" style={{ justifyContent: "space-between" }}>
              <label>专有名词映射表（原文 → 指定译名）</label>
              <button
                className="btn btn-sm"
                onClick={() => setTerms([...terms, { src: "", dst: "" }])}
              >
                <Plus size={12} /> 添加词条
              </button>
            </div>

            <div className="stack-md" style={{ gap: 8 }}>
              {terms.map((t, i) => (
                <div className="row-wrap" key={i} style={{ flexWrap: "nowrap" }}>
                  <input
                    className="input"
                    placeholder="原文（如 Transformer / せんぱい）"
                    value={t.src}
                    onChange={(e) => {
                      const next = [...terms];
                      next[i] = { ...t, src: e.target.value };
                      setTerms(next);
                    }}
                  />
                  <span style={{ color: "var(--text-muted)" }}>→</span>
                  <input
                    className="input"
                    placeholder="指定译名（如 Transformer / 前辈）"
                    value={t.dst}
                    onChange={(e) => {
                      const next = [...terms];
                      next[i] = { ...t, dst: e.target.value };
                      setTerms(next);
                    }}
                  />
                  <button
                    className="btn btn-sm btn-danger"
                    onClick={() => setTerms(terms.filter((_, idx) => idx !== i))}
                  >
                    <Trash2 size={12} />
                  </button>
                </div>
              ))}
            </div>
          </div>

          <div className="row-wrap" style={{ justifyContent: "flex-end" }}>
            <button className="btn btn-primary" onClick={handleSave}>
              <Save size={14} /> 保存方案
            </button>
          </div>
        </div>
      </div>
    </div>
  );
};
