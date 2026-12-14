<div align="center">

# AgentEverywhereFlow

Screen-cast style viewport isolation & CodeAct execution engine for embodied desktop agents.

[![Family: *Flow](https://img.shields.io/badge/Family-*Flow-8A2BE2?style=flat-square)](https://github.com/mcocdaa)
[![CI Status](https://img.shields.io/github/actions/workflow/status/mcocdaa/AgentEverywhereFlow/ci.yml?branch=main&style=flat-square&label=CI)](https://github.com/mcocdaa/AgentEverywhereFlow/actions)
[![Release](https://img.shields.io/github/v/release/mcocdaa/AgentEverywhereFlow?style=flat-square)](https://github.com/mcocdaa/AgentEverywhereFlow/releases)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue?style=flat-square)](LICENSE)

[English](README.md) · [简体中文](README_CN.md)

<br/>

<img src="docs/assets/demo_captcha.gif" alt="AEFlow 9-Grid Captcha Demo" width="780">
<br/>
<sub>Zero-shot multimodal spatial grounding: viewport-isolated browser targeting & 9-grid visual CAPTCHA solving.</sub>

<br/><br/>

<img src="docs/assets/demo_excel.gif" alt="AEFlow Excel Summation Demo" width="780">
<br/>
<sub>Desktop productivity automation: isolated Excel window casting, cell localization, and <code>=SUM(D2:D6)</code> formula execution.</sub>

</div>

---

## ✨ Highlights

- **Screen-Cast Target Picker**: Bind agents to any physical monitor (`display:1`) or individual application window (`window:0x...`) just like sharing a screen in Zoom—eliminating background noise and multi-monitor coordinate distortion.
- **Explicit `(0,0) -> (W,H)` Coordinate Contract**: Every captured viewport is projected through `CoordinateProjector` under an explicit `CoordinateMode` (`PIXEL`, `RATIO`, `NORMALIZED_1000`) with DPI/Retina scaling compensation and Per-Monitor DPI-v2 / X11 child hit-testing.
- **Unified `ActionBackend` & Dual-Mode Execution Engine**:
  - **Minimal Mode (CodeAct REPL)**: High-throughput Python action chaining (`click`, `type_text`, `press`, `hotkey`, `wait`, `switch_to`) inside an AST-validated, restricted-builtins sandbox.
  - **Guarded Mode (JSON Schema)**: Deterministic atomic action validation with policy interceptors and pluggable `Approver` / human-in-the-loop (`manual`) approval gates.
  - Both engines, sessions, and workflow replay share a single `ActionBackend` boundary (`OSGuiBackend` for native OS targets and `CDPActionBackend` for Chromium/Electron pages).
- **Canonical HTTP/WebSocket API (`aef serve`) + Standalone UI Suite**: Headless FastAPI daemon streaming real-time reasoning, action proposals, and isolated viewport frames to **[AgentEverywhereFlow-UI](https://github.com/mcocdaa/AgentEverywhereFlow-UI)** (embedded WebUI Studio + Tauri v2 Desktop Launcher).
- **One-Click Session-to-Python/YAML Workflow Export**: Record successful agent trajectories and export them to zero-LLM Python scripts or declarative YAML workflows for deterministic replay (`aef workflow play`).
- **Multi-Target & Zero-Disturbance Headless Isolation**: Coordinate tasks across multiple bound windows (`aef chat -t "Chrome,Excel"`) or run completely silently via Windows Virtual Display Driver (VDD) and Docker + Xvfb containers.

---

## 🚀 Quick Start

### 1. Install & Configure

```bash
# Install globally as a CLI tool via uv (PyPI)
uv tool install agenteverywhereflow

# Or run ephemerally without installing
uvx agenteverywhereflow ui

# Or add to an existing Python project
uv add agenteverywhereflow

# Bleeding-edge from GitHub main:
# uv tool install "git+https://github.com/mcocdaa/AgentEverywhereFlow.git"

# Ubuntu / Debian X11 system packages (for window listing, clipboard, and Tk fallback)
sudo apt-get install -y wmctrl xclip python3-tk

# Interactive provider setup wizard (OpenAI / DeepSeek / OpenRouter / Ollama / Custom -> ~/.aef/.env)
aef init

# Verify Python, OS display/input backend, API config, WebUI, and daemon readiness
aef doctor
```

> **Tip (Local Development):** `git clone https://github.com/mcocdaa/AgentEverywhereFlow.git && cd AgentEverywhereFlow && uv sync --extra dev`

### 2. Summon & Run

```bash
# Interactive screen-cast target picker & agent summoner
aef summon

# Run an autonomous task directly against a window title substring
aef run --target "Chrome" --task "Select all cat tiles in the 9-grid CAPTCHA and click Verify"

# Multi-window interactive session with human-in-the-loop confirmation gate
aef chat --target "Chrome,Excel" --permission manual

# Replay an exported workflow with zero LLM token usage (or `uv run workflow.py`)
aef workflow play ~/.aef/workflows/sales_pipeline.yaml --speed 1.5
```

### 3. Launch WebUI Studio & Daemon (`aef serve`)

```bash
# Start the canonical HTTP + WebSocket service daemon (OpenAPI docs at http://127.0.0.1:8000/docs)
aef serve --host 127.0.0.1 --port 8000

# Or launch the interactive browser WebUI directly
aef ui
```

### 4. Python SDK (3 Lines)

```python
import agenteverywhereflow as aef

# 1-liner: resolves target string ("Chrome", "display:1", HWND), reads env/~/.aef/.env, returns RunResult
res = aef.run("Chrome", "Fill the form and click Submit")

# Or bind a stateful Agent with explicit provider settings
agent = aef.Agent("Chrome", model="gpt-4o", api_key="sk-...")
res = agent.do("Open Settings and enable dark mode")
```

---

## 🤖 AI & Headless API

When `aef serve --port 8000` is running, external orchestrators, CI pipelines, and AI agents can drive desktop sessions, export trajectories, and trigger zero-LLM replays over REST and WebSocket (`/api/v1/sessions/{id}/ws`):

```bash
# 1. Create a viewport-isolated session bound to a target window or display
curl -X POST http://127.0.0.1:8000/api/v1/sessions \
  -H "Content-Type: application/json" \
  -d '{"target_id": "window:0x3400012", "mode": "minimal", "permission_mode": "auto"}'

# 2. Export the recorded session trajectory as a deterministic YAML workflow (or format=python)
curl "http://127.0.0.1:8000/api/v1/sessions/session-abcd-1234/export?format=yaml"

# 3. Validate (dry_run) or replay a recorded workflow with zero LLM calls
curl -X POST http://127.0.0.1:8000/api/v1/workflows/run \
  -H "Content-Type: application/json" \
  -d '{"session_id": "session-abcd-1234", "dry_run": false, "step_delay": 0.2}'
```

---

## 🏗️ Architecture & Docs

```mermaid
flowchart LR
    Target["Target Picker<br/>(Display / Window / CDP)"] --> Capture["Viewport Capturer<br/>(Win32 DWM / X11 / Quartz / CDP)"]
    Capture --> Calib["Resolution Contract<br/>(0,0) -> (W,H)"]
    Calib --> VLM["Multimodal VLM<br/>(GPT-4o / Claude / DeepSeek)"]
    VLM --> Engine{"Dual-Mode Engine"}
    Engine -->|Minimal| REPL["Sandboxed CodeAct REPL"]
    Engine -->|Guarded| Guard["JSON Schema + Approver Gate"]
    REPL --> Backend["ActionBackend + CoordinateProjector<br/>(OSGuiBackend / CDPActionBackend)"]
    Guard --> Backend
```

### Documentation & Ecosystem

- **Companion UI Suite**: **[AgentEverywhereFlow-UI](https://github.com/mcocdaa/AgentEverywhereFlow-UI)** — embedded React 19 + Tailwind v4 WebUI Studio and lightweight Tauri v2 Desktop Launcher (`AEFlow Desktop`), typed against the exported [`openapi.json`](openapi.json) contract.
- **Technical Guides (`docs/`)**:
  - [Architecture & Coordinate Projection](docs/architecture.md) · [Dual-Mode Execution Engine](docs/dual_mode_engine.md)
  - [Dialogue & Permission Gate](docs/dialogue_and_permission.md) · [Multi-Target & Workflow Replay](docs/multi_target_and_workflow.md)
  - [WebUI & REST/WS API Spec](docs/webui_and_integration.md) · [Headless Isolation Guide (CDP, VDD & Docker Xvfb)](docs/headless_guide.md)
  - [Benchmarks](benchmarks/README.md)
- **Contributing & License**: See [CONTRIBUTING.md](CONTRIBUTING.md), [AGENTS.md](AGENTS.md), and [MIT License](LICENSE).
