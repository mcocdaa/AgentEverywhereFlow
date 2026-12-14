<div align="center">

# AgentEverywhereFlow

面向具身桌面智能体的投屏级视口隔离与 CodeAct 自动化执行引擎。

[![Family: *Flow](https://img.shields.io/badge/Family-*Flow-8A2BE2?style=flat-square)](https://github.com/mcocdaa)
[![CI Status](https://img.shields.io/github/actions/workflow/status/mcocdaa/AgentEverywhereFlow/ci.yml?branch=main&style=flat-square&label=CI)](https://github.com/mcocdaa/AgentEverywhereFlow/actions)
[![Release](https://img.shields.io/github/v/release/mcocdaa/AgentEverywhereFlow?style=flat-square)](https://github.com/mcocdaa/AgentEverywhereFlow/releases)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue?style=flat-square)](LICENSE)

[English](README.md) · [简体中文](README_CN.md)

<br/>

<img src="docs/assets/demo_captcha.gif" alt="AEFlow 九宫格人机验证演示" width="780">
<br/>
<sub>零样本视觉空间定位：投屏级浏览器窗口视口隔离与九宫格人机验证自动破解。</sub>

<br/><br/>

<img src="docs/assets/demo_excel.gif" alt="AEFlow Excel 自动求和演示" width="780">
<br/>
<sub>桌面办公自动化闭环：独立投屏绑定 Excel 窗口，精准定位单元格并注入 <code>=SUM(D2:D6)</code> 公式完成统计。</sub>

</div>

---

## ✨ 核心特性

- **投屏级视口选择器 (Screen-Cast Target Picker)**：像在腾讯会议/Zoom 中发起屏幕共享一样，将智能体精准绑定至任意物理显示器（`display:1`）或独立应用窗口（`window:0x...`），彻底消除全屏背景噪音与多屏负坐标畸变。
- **严格 `(0,0) -> (W,H)` 空间分辨率契约**：所有视口坐标经 `CoordinateProjector` 按显式 `CoordinateMode`（`PIXEL`、`RATIO`、`NORMALIZED_1000`）与 DPI 缩放补偿精准投影，配合 Windows DPI-v2 与 X11 递归子控件命中测试。
- **统一 `ActionBackend` 与双模式执行引擎**：
  - **极简模式 (Minimal CodeAct REPL)**：在 AST 校验 + 受限内置函数白名单沙箱中单轮链式执行 Python 动作代码（`click`, `type_text`, `press`, `hotkey`, `wait`, `switch_to`）。
  - **受控模式 (Guarded JSON Schema)**：严格的原子动作 Schema 校验，配合高危操作拦截器与可注入 `Approver` / 人工审批门禁（`manual`）。
  - 双引擎、多轮会话与工作流重放共享同一 `ActionBackend` 执行边界（原生桌面 `OSGuiBackend` 与浏览器无头 `CDPActionBackend`）。
- **标准 HTTP/WebSocket 服务 (`aef serve`) + 独立前端套件**：无头 FastAPI 守护进程实时推送思维链 (CoT)、动作提议与隔离视口画面，无缝对接官方前端仓库 **[AgentEverywhereFlow-UI](https://github.com/mcocdaa/AgentEverywhereFlow-UI)**（内嵌 WebUI 控制台 + Tauri v2 轻量桌面端）。
- **一键导出 Python/YAML 工作流与确定性重放**：自动录制成功执行的会话轨迹，一键导出为零大模型开销的独立 Python 脚本或声明式 YAML 工作流（`aef workflow play`）。
- **跨窗口协同与纯后台无感隔离**：支持单会话同时绑定多个应用窗口协同操作（`aef chat -t "Chrome,Excel"`），并提供 Windows 虚拟显示器 (VDD) 与 Docker + Xvfb 无头容器方案。

---

## 🚀 快速开始

### 1. 安装与配置

```bash
# 通过 uv 从 PyPI 全局安装 CLI 工具
uv tool install agenteverywhereflow

# 或免安装直接运行 WebUI Studio
uvx agenteverywhereflow ui

# 或添加到现有 Python 项目依赖
uv add agenteverywhereflow

# 安装最新 main 分支开发版：
# uv tool install "git+https://github.com/mcocdaa/AgentEverywhereFlow.git"

# Ubuntu / Debian X11 系统依赖（用于窗口枚举、剪贴板输入与 Tk 兼容）
sudo apt-get install -y wmctrl xclip python3-tk

# 交互式初始化向导（支持 OpenAI / DeepSeek / OpenRouter / Ollama / 自定义 -> 自动保存至 ~/.aef/.env）
aef init

# 一键环境与配置自检（检查 Python、显示/输入后端、API 配置、WebUI 与守护进程状态）
aef doctor
```

> **本地源码开发**：`git clone https://github.com/mcocdaa/AgentEverywhereFlow.git && cd AgentEverywhereFlow && uv sync --extra dev`

### 2. 召唤与执行

```bash
# 启动交互式投屏目标选择器并召唤智能体
aef summon

# 按窗口标题关键字直接绑定并执行自主任务
aef run --target "Chrome" --task "在当前九宫格人机验证中找出所有包含猫咪的方格依次点击，然后点击验证"

# 跨窗口连续多轮对话，并开启人工安全审批门禁
aef chat --target "Chrome,Excel" --permission manual

# 零 Token、零大模型调用的确定性高速重放录制工作流（导出的 .py 脚本支持直接 `uv run workflow.py`）
aef workflow play ~/.aef/workflows/sales_pipeline.yaml --speed 1.5
```

### 3. 启动 WebUI 控制台与后台服务 (`aef serve`)

```bash
# 启动标准 REST + WebSocket 服务守护进程（Swagger 文档位于 http://127.0.0.1:8000/docs）
aef serve --host 127.0.0.1 --port 8000

# 或直接在浏览器中拉起交互式 WebUI Studio
aef ui
```

### 4. Python SDK 调用（3 行上手）

```python
import agenteverywhereflow as aef

# 一行调用：自动解析窗口/屏幕目标并读取环境变量或 ~/.aef/.env，返回结构化 RunResult
res = aef.run("Chrome", "录入表单数据并点击提交按钮")

# 或实例化有状态 Agent 复用配置与多轮会话
agent = aef.Agent("Chrome", model="gpt-4o", api_key="sk-...")
res = agent.do("打开设置页面并切换深色模式")
```

---

## 🤖 AI 与 API 调用

当 `aef serve --port 8000` 运行时，外部编排系统、CI 流水线或上层 AI 智能体可通过 REST API 与全双工 WebSocket（`/api/v1/sessions/{id}/ws`）直接驱动桌面会话、导出轨迹并触发零 LLM 重放：

```bash
# 1. 创建绑定至指定应用窗口或显示器的隔离视口会话
curl -X POST http://127.0.0.1:8000/api/v1/sessions \
  -H "Content-Type: application/json" \
  -d '{"target_id": "window:0x3400012", "mode": "minimal", "permission_mode": "auto"}'

# 2. 将已录制的会话轨迹导出为声明式 YAML 工作流（或指定 format=python 导出独立脚本）
curl "http://127.0.0.1:8000/api/v1/sessions/session-abcd-1234/export?format=yaml"

# 3. 校验（dry_run）或免大模型确定性重放已录制的工作流
curl -X POST http://127.0.0.1:8000/api/v1/workflows/run \
  -H "Content-Type: application/json" \
  -d '{"session_id": "session-abcd-1234", "dry_run": false, "step_delay": 0.2}'
```

---

## 🏗️ 架构与文档

```mermaid
flowchart LR
    Target["投屏目标选择<br/>(显示器 / 窗口 / CDP)"] --> Capture["原生视口捕获<br/>(Win32 DWM / X11 / Quartz / CDP)"]
    Capture --> Calib["分辨率空间契约<br/>(0,0) -> (W,H)"]
    Calib --> VLM["多模态大模型<br/>(GPT-4o / Claude / DeepSeek)"]
    VLM --> Engine{"双模式执行引擎"}
    Engine -->|Minimal| REPL["沙箱 CodeAct Python REPL"]
    Engine -->|Guarded| Guard["JSON Schema + Approver 审批门禁"]
    REPL --> Backend["ActionBackend 与坐标投影<br/>(OSGuiBackend / CDPActionBackend)"]
    Guard --> Backend
```

### 深入文档与生态

- **官方 UI 伴侣套件**：**[AgentEverywhereFlow-UI](https://github.com/mcocdaa/AgentEverywhereFlow-UI)** —— 集成内嵌 React 19 + Tailwind v4 WebUI 工作台与轻量级 Tauri v2 桌面启动器（`AEFlow Desktop`），与后端导出的 [`openapi.json`](openapi.json) 契约强类型同步。
- **技术专题文档 (`docs/`)**：
  - [核心架构与坐标投影契约](docs/architecture.md) · [双模式执行引擎详解](docs/dual_mode_engine.md)
  - [多轮对话与权限安全门禁](docs/dialogue_and_permission.md) · [跨窗口协同与工作流重放](docs/multi_target_and_workflow.md)
  - [WebUI 与 REST/WS 接口规范](docs/webui_and_integration.md) · [纯后台无感运行与无头隔离指南 (CDP / VDD / Docker Xvfb)](docs/headless_guide.md)
  - [端到端基准测试集](benchmarks/README.md)
- **贡献与开源协议**：请参阅 [CONTRIBUTING.md](CONTRIBUTING.md)、[AGENTS.md](AGENTS.md) 与 [MIT 许可证](LICENSE)。
