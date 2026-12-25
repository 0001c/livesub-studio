# LiveSub Studio

运行在 Windows 本地的高精度**实时应用进程字幕翻译**与**后台自动视频字幕制作**工具。

## 核心特性

- **原生按进程树捕获音频（Windows 10 20348+ / Windows 11）**：内置 17 KB 零依赖 C# WASAPI Process Loopback 组件，精准抓取目标软件（含 Chrome / Edge / Electron 多进程）音频，不混入系统提示音；支持下拉应用列表、**准星吸管点选任意窗口**与系统全局音频兜底。
- **极简透明悬浮字幕条 + 系统托盘 + 浏览器 Web 控制台**：
  - 悬浮条支持拖拽、缩放、鼠标穿透锁定、双语/仅译文/仅原文一键切换，外观在 Web 控制台实时生效。
  - 约 0.8s 流式局部刷新草稿原文 + Silero VAD 停顿定稿翻译。
  - 每次监听会话实时增量写入 SQLite（防崩溃丢记录），Web 控制台支持全文检索与一键导出 SRT / ASS / TXT / Markdown（相对或真实时间戳），并提供可选录音开关。
- **插件化本地 ASR + OpenAI 兼容翻译**：
  - ASR 层插件化抽象，首版内置 **Faster-Whisper（CUDA GPU 加速 + CPU 自动兜底）**，预留 SenseVoice / Qwen-ASR 接口。
  - 翻译模块不内置权重，纯走 OpenAI 兼容接口（本地 Ollama / LM Studio 或云端 DeepSeek / OpenAI），实时与后台视频可独立配置模型、参数与提示词。
- **后台自动视频字幕制作**：
  - **三入口**：拖拽上传、本地文件/文件夹路径批量导入（同目录直接生成字幕）、自动监控目录（写入完成自动入队、已有字幕自动跳过）、粘贴视频链接（`yt-dlp` 下载音视频并自动制轴）。
  - **质量增强**：词级时间戳智能断句与抗幻觉过滤、零 Token 离线多说话人声纹聚类、上下文分批翻译、自定义术语表与风格 Prompt、Web 控制台内嵌轻量字幕校对器。
  - **多形态输出**：SRT / ASS（双语或单语），可选 FFmpeg 无损内封软字幕（MKV/MP4）与压制硬字幕（优先 NVENC 硬件加速）。
- **GPU 绝对优先抢占调度**：开启实时监听时，后台视频的 GPU 推理在当前片段边界自动保存断点并暂停；停止监听后自动断点续跑。

## 快速开始

### 1. 日常启动（推荐）

- **带日志终端启动**：
  ```powershell
  powershell -ExecutionPolicy Bypass -File scripts\run_dev.ps1
  ```
- **无黑框静默启动**：双击 `scripts\launch_silent.vbs`
- **开机自启开关**：
  ```powershell
  powershell -ExecutionPolicy Bypass -File scripts\register_autostart.ps1 -Action enable
  # 关闭：-Action disable
  ```

启动后将自动显示透明悬浮字幕条与右下角系统托盘，点击托盘或悬浮条上的「控制台」即可在浏览器打开 `http://127.0.0.1:18923`（若端口被占用将自动切换至空闲端口）。

### 2. 配置本地或云端翻译模型

在 Web 控制台「引擎与设置」中配置 OpenAI 兼容接口：
- **本地 Ollama 示例**：Base URL `http://127.0.0.1:11434/v1`，API Key 任意（如 `ollama`），Model 填你本地拉取的模型（如 `qwen2.5:7b`、`qwen3:8b`）。
- **云端 DeepSeek / OpenAI 示例**：填写对应 Base URL、API Key 与模型名，点击「测试连接」验证。

### 3. 构建独立绿色便携版

```powershell
powershell -ExecutionPolicy Bypass -File scripts\build_portable.ps1
```

构建完成后会在 `dist\LiveSubStudio\` 生成完整便携目录，直接运行 `LiveSubStudio.exe` 即可（复制到其他未安装 FFmpeg 的 Windows 电脑时，将 `ffmpeg.exe` 放入同目录即可）。

## 项目结构

```
├── audio-helper/       # C# WASAPI Process Loopback 音频捕获器 (csc.exe 编译)
├── backend/livesub/    # FastAPI 后端、ASR 插件、翻译、实时引擎、视频调度与监控
├── desktop/            # PySide6 透明悬浮窗、准星吸管点选器与系统托盘
├── web/                # React + TypeScript + Vite Web 控制台（构建至 backend/livesub/static）
├── scripts/            # 启动脚本、无黑框启动器、开机自启与 PyInstaller 便携版打包脚本
└── tests/              # 自动化测试套件
```
