from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any


def get_project_root() -> Path:
    """Resolve root directory in both dev mode and PyInstaller portable bundle."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


PROJECT_ROOT = get_project_root()
DATA_DIR = Path(os.environ.get("LIVESUB_DATA_DIR", str(PROJECT_ROOT / "data")))
DB_PATH = DATA_DIR / "livesub.db"
RECORDINGS_DIR = DATA_DIR / "recordings"
DOWNLOADS_DIR = DATA_DIR / "downloads"
EXPORTS_DIR = DATA_DIR / "exports"
ARTIFACTS_DIR = DATA_DIR / "artifacts"
MODELS_DIR = DATA_DIR / "models"


def find_wasapi_helper() -> Path:
    candidates = [
        PROJECT_ROOT / "audio-helper" / "bin" / "wasapi_capture.exe",
        PROJECT_ROOT / "bin" / "wasapi_capture.exe",
        PROJECT_ROOT / "wasapi_capture.exe",
    ]
    for p in candidates:
        if p.exists():
            return p
    return candidates[0]


def find_static_dir() -> Path:
    candidates = [
        Path(__file__).resolve().parent / "static",
        PROJECT_ROOT / "web" / "dist",
        PROJECT_ROOT / "static",
    ]
    for p in candidates:
        if p.exists() and (p / "index.html").exists():
            return p
    return candidates[0]


def ensure_dirs() -> None:
    for d in (DATA_DIR, RECORDINGS_DIR, DOWNLOADS_DIR, EXPORTS_DIR, ARTIFACTS_DIR, MODELS_DIR):
        d.mkdir(parents=True, exist_ok=True)


_CUDA_DLLS_CONFIGURED = False
_DLL_DIR_HANDLES: list[Any] = []


def setup_cuda_dll_paths() -> None:
    """Register pip-installed nvidia cuBLAS / cuDNN DLL directories on Windows (idempotent, once per process)."""
    global _CUDA_DLLS_CONFIGURED
    if sys.platform != "win32" or _CUDA_DLLS_CONFIGURED:
        return

    candidate_roots = []
    # 1. Site-packages inside active venv
    for entry in sys.path:
        p = Path(entry)
        if (p / "nvidia").exists():
            candidate_roots.append(p / "nvidia")
    # 2. Frozen portable bundle
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidate_roots.append(Path(meipass) / "nvidia")
        candidate_roots.append(PROJECT_ROOT / "_internal" / "nvidia")

    existing_path = os.environ.get("PATH", "")
    existing_lower = {p.strip().lower() for p in existing_path.split(os.pathsep) if p.strip()}

    added: list[str] = []
    for nv_root in candidate_roots:
        if not nv_root.exists():
            continue
        for sub in ("cublas", "cudnn", "cuda_nvrtc", "cuda_runtime"):
            bin_dir = nv_root / sub / "bin"
            if bin_dir.exists():
                bin_str = str(bin_dir.resolve())
                if bin_str.lower() not in {a.lower() for a in added}:
                    try:
                        handle = os.add_dll_directory(bin_str)
                        _DLL_DIR_HANDLES.append(handle)
                    except (AttributeError, OSError):
                        pass
                    if bin_str.lower() not in existing_lower:
                        added.append(bin_str)

    if added:
        new_path = os.pathsep.join(added) + os.pathsep + existing_path
        if len(new_path) < 30000:
            os.environ["PATH"] = new_path

    _CUDA_DLLS_CONFIGURED = True


DEFAULT_SETTINGS: dict[str, Any] = {
    "server": {
        "host": "127.0.0.1",
        "port": 18923,
    },
    "asr": {
        "provider": "faster-whisper",
        "realtime_model": "large-v3-turbo",
        "video_model": "large-v3-turbo",
        "device": "auto",  # auto | cuda | cpu
        "compute_type": "auto",  # auto | float16 | int8_float16 | int8
        "source_language": "auto",  # auto | en | ja | ko | zh
        "beam_size_realtime": 1,
        "beam_size_video": 5,
    },
    "translation": {
        "enabled": True,
        "target_language": "zh-CN",
        "realtime": {
            "base_url": "http://127.0.0.1:11434/v1",
            "api_key": "ollama",
            "model": "qwen2.5:7b",
            "temperature": 0.2,
            "timeout_sec": 15.0,
            "system_prompt": (
                "你是实时字幕同传翻译助手。请将用户输入的单句语音转写准确、自然、简洁地翻译为简体中文。"
                "保留专有名词准确含义，不要解释，不要加引号，只输出译文本身。"
            ),
        },
        "video": {
            "base_url": "http://127.0.0.1:11434/v1",
            "api_key": "ollama",
            "model": "qwen2.5:7b",
            "temperature": 0.2,
            "timeout_sec": 60.0,
            "batch_size": 16,
            "context_lines": 4,
            "system_prompt": (
                "你是专业视频字幕翻译专家。请结合上下文语境，将多条字幕自然、地道地翻译为简体中文，"
                "保持人称、口吻和术语前后一致。严格按照要求格式逐条返回，不得合并或漏译条数。"
            ),
        },
    },
    "realtime": {
        "partial_interval_sec": 0.8,
        "vad_silence_sec": 0.65,
        "max_segment_sec": 7.5,
        "min_speech_sec": 0.35,
        "record_audio": False,
        "save_empty_sessions": False,
        "display_mode": "bilingual",  # bilingual | translated | original
    },
    "overlay": {
        "font_family": "Microsoft YaHei UI",
        "font_size_original": 15,
        "font_size_translated": 21,
        "bg_opacity": 0.72,
        "max_lines": 2,
        "click_through": False,
        "display_mode": "bilingual",
        "width": 860,
        "x": -1,
        "y": -1,
        "auto_hide_bg": True,
        "auto_hide_delay_sec": 3.0,
        "text_color_translated": "#ffffff",
        "text_color_original": "#cbd5e1",
        "text_shadow_strength": "strong",  # soft | medium | strong | outline
    },
    "video": {
        "default_output_format": "srt",  # srt | ass | both
        "default_bilingual": True,
        "default_mux_soft_sub": False,
        "default_burn_hard_sub": False,
        "default_diarization": False,
        "default_glossary_id": None,
        "download_dir": str(DOWNLOADS_DIR),
        "skip_existing_subtitle": True,
        "max_chars_per_line": 42,
        "max_segment_duration": 6.5,
    },
}


_ARTIFACT_SAVE_INSTRUCTION = (
    "\n\n产物回存要求：\n"
    "- 请将最终处理结果以 UTF-8 编码的 Markdown 文件保存到实时字幕项目对应路径（若目录不存在请先自动创建）：\n"
    "  `{{output_path}}`\n"
    "- 如需额外输出附表或补充文档，也可一并保存到同一会话产物目录 `{{artifact_dir}}` 中，以便在 LiveSub 历史字幕记录页直接查看。"
)


DEFAULT_PROMPT_TEMPLATES: list[dict[str, Any]] = [
    {
        "slug": "meeting-minutes",
        "name": "会议纪要与行动项",
        "category": "会议办公",
        "description": "提炼会议核心议题、已达成决策、待办 Action Items（含负责人/截止时间线索）与风险未决项。",
        "recommended_fmt": "md",
        "sort_order": 10,
        "content": (
            "请阅读附件中的实时字幕记录文件 `{{filename}}`（来源：{{app_name}}，开始时间：{{started_at}}，语言：{{language}}，共 {{segment_count}} 条字幕），"
            "将其整理为一份结构清晰的中文会议纪要。\n\n"
            "处理要求：\n"
            "1. **自动纠偏**：先根据上下文修正语音识别（ASR）可能产生的同音错字、断句碎片与专有名词拼写，但不要臆造原文未提及的事实。\n"
            "2. **核心摘要（TL;DR）**：用 3-5 句话概括本次会议的背景、核心结论与下一步方向。\n"
            "3. **分议题讨论要点**：按时间顺序或主题归类，每条关键结论尽量保留对应时间戳（如 `[00:12:30]`）方便回溯。\n"
            "4. **明确决策清单**：列出会上已经拍板或达成共识的事项。\n"
            "5. **行动项（Action Items）表格**：包含「待办事项 | 负责人（未提及标待定）| 期望时间 | 关联时间戳」。\n"
            "6. **风险与待决问题**：列出尚未达成一致、需要后续跟进或存在阻塞的议题。"
            + _ARTIFACT_SAVE_INSTRUCTION
        ),
    },
    {
        "slug": "study-notes",
        "name": "课程/分享结构化笔记",
        "category": "学习整理",
        "description": "将讲座、网课或技术分享整理成知识框架、核心概念拆解、时间轴大纲与复盘自测题。",
        "recommended_fmt": "md",
        "sort_order": 20,
        "content": (
            "请读取附件字幕文件 `{{filename}}`（来源：{{app_name}}，记录时间：{{started_at}}，模式：{{export_mode}}，共 {{segment_count}} 条），"
            "将其转化为一份高质量的结构化学习笔记。\n\n"
            "输出结构：\n"
            "1. **一句话主旨与适用人群**：说明这场分享/课程解决的核心问题。\n"
            "2. **知识脉络大纲**：按逻辑分层梳理主题，并在每个主要模块旁标注起止时间戳。\n"
            "3. **核心概念与术语卡片**：提取关键概念、原理或公式，用通俗准确的语言解释，并在首次出现时保留英文原词（若原文含外语）。\n"
            "4. **案例与实操要点**：汇总讲者提到的典型案例、对比结论或经验法则。\n"
            "5. **金句与高价值洞见**：摘录 3-5 条最值得记住的观点。\n"
            "6. **复盘自测题（3-5 题）**：基于内容设计简短检验题并附参考答案，帮助巩固理解。"
            + _ARTIFACT_SAVE_INSTRUCTION
        ),
    },
    {
        "slug": "transcript-polish",
        "name": "字幕校对与可读文稿整理",
        "category": "文字精修",
        "description": "修正 ASR 听写错词与口语赘词，合并破碎短句并合理分段，输出可直接阅读或发布的干净文稿。",
        "recommended_fmt": "txt",
        "sort_order": 30,
        "content": (
            "请读取附件字幕文件 `{{filename}}`（来源：{{app_name}}，语言：{{language}}，共 {{segment_count}} 条），"
            "对其进行专业级文字校对与可读性重构，输出一篇流畅完整的中文阅读文稿。\n\n"
            "处理规范：\n"
            "1. **忠实原意**：完整保留讲者的核心信息、逻辑顺序与语气，不要随意删减实质内容或过度发挥。\n"
            "2. **ASR 纠错**：结合上下文修复明显的同音误识别、专有名词错误与中英夹杂拼写问题；如有不确定的专有名词，用 `[待确认: 原文]` 标注。\n"
            "3. **去除口癖与碎片重组**：清理“嗯、啊、那个、就是说”等无意义填充词，将实时字幕的碎片化断句合并为自然段落，并添加恰当的小标题。\n"
            "4. **保留关键时间锚点**：在每个大段落或小标题前保留起始时间戳（如 `[00:05:18]`），方便对照原音视频。\n"
            "5. **文末附修订说明**：简要列出你修正的典型术语/疑似错词清单，便于人工快速复核。"
            + _ARTIFACT_SAVE_INSTRUCTION
        ),
    },
    {
        "slug": "summary-chapters",
        "name": "内容精华总结与章节时间轴",
        "category": "内容提炼",
        "description": "快速生成 TL;DR 精华摘要、可跳转的分段章节时间轴（适配视频简介/播客 Shownotes）与核心亮点。",
        "recommended_fmt": "md",
        "sort_order": 40,
        "content": (
            "请分析附件字幕文件 `{{filename}}`（来源：{{app_name}}，时间：{{started_at}}，共 {{segment_count}} 条），"
            "提炼一份高信息密度的内容精华与章节时间轴（可直接用于视频简介 / 播客 Shownotes / 快速回看索引）。\n\n"
            "请按以下结构输出：\n"
            "1. **30 秒速览（TL;DR）**：用 3-5 条 bullet points 概括最核心的结论与价值点。\n"
            "2. **章节时间轴（Chapters）**：按话题切换划分章节，格式为 `HH:MM:SS 章节标题 — 一句话看点`。\n"
            "3. **重点展开**：针对最有价值的 3-5 个段落补充详细背景、数据或论点。\n"
            "4. **关键实体与资源索引**：汇总文中提及的工具、产品、论文、书籍、链接或人名（附出现时间戳）。"
            + _ARTIFACT_SAVE_INSTRUCTION
        ),
    },
    {
        "slug": "tech-sop",
        "name": "技术/教程操作步骤提取",
        "category": "技术文档",
        "description": "将视频教程或技术排障口播转化为清晰的分步 SOP、环境依赖、命令/配置清单与避坑指南。",
        "recommended_fmt": "md",
        "sort_order": 50,
        "content": (
            "请阅读附件中的技术讲解字幕文件 `{{filename}}`（来源：{{app_name}}，时间：{{started_at}}，语言：{{language}}），"
            "将其中的口播演示整理成一份可直接照着执行的技术操作手册（SOP）。\n\n"
            "整理要求：\n"
            "1. **目标与前置条件**：明确最终要实现的效果，以及所需的软硬件环境、版本依赖、账号或权限。\n"
            "2. **分步操作指南**：按执行先后顺序列出 Step 1 / Step 2 / ...，每步说明「做什么 → 怎么做 → 预期结果」，并标注对应时间戳。\n"
            "3. **命令 / 参数 / 路径清单**：把口播中提到的 CLI 命令、配置项、环境变量、快捷键或菜单路径提取到代码块或表格中（如语音识别导致命令拼写疑似有误，请标出并给出标准写法参考）。\n"
            "4. **注意事项与排坑指南（Troubleshooting）**：汇总讲者提到的常见报错、边界条件与最佳实践建议。"
            + _ARTIFACT_SAVE_INSTRUCTION
        ),
    },
    {
        "slug": "interview-views",
        "name": "访谈/多方观点拆解",
        "category": "深度分析",
        "description": "适用于播客对谈、圆桌讨论或用户访谈，按话题拆解各方立场、论据对比与核心分歧。",
        "recommended_fmt": "md",
        "sort_order": 60,
        "content": (
            "请阅读附件中的对话/访谈字幕文件 `{{filename}}`（来源：{{app_name}}，时间：{{started_at}}，共 {{segment_count}} 条），"
            "对整场对话进行深度观点拆解。\n\n"
            "分析维度：\n"
            "1. **对话背景与核心议题清单**：先识别本次对话围绕哪几个核心话题展开（注：若字幕未区分说话人，请根据问答语境合理推断主持人/受访者或立场 A/B，并在不确定处说明）。\n"
            "2. **按议题拆解观点与论据**：对每个核心议题，分别梳理不同视角的核心主张、支撑案例/数据及原话时间戳。\n"
            "3. **共识与核心分歧对比表**：用表格清晰呈现各方达成一致的观点与存在争议的焦点。\n"
            "4. **值得延伸思考的洞察**：提炼对话中隐含的行业趋势、方法论或反常识观点。"
            + _ARTIFACT_SAVE_INSTRUCTION
        ),
    },
]
