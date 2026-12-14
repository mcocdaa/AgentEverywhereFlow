---
name: aeflow-dev
description: >-
  Operational procedures, CLI/WebUI runbooks, and platform debugging guides for AgentEverywhereFlow (AEFlow) and AgentEverywhereFlow-UI — covering `aef` commands, OpenAPI schema sync, X11/Xvfb headless testing, Win32 DPI-v2, and REST/WebSocket integration.
---

# AgentEverywhereFlow (AEFlow) Operational Runbook

Core architectural invariants and repository layout live in [`AGENTS.md`](../../../AGENTS.md). This runbook covers day-to-day commands, verification, and platform debugging.

---

## 1. Essential Commands Cheatsheet

### 1.1 Backend & CLI Commands

| Operation | Command | Notes |
| :--- | :--- | :--- |
| **Interactive setup** | `uv run aef init` | Configure provider (`OpenAI`/`DeepSeek`/`OpenRouter`/`Ollama`/Custom) into `~/.aef/.env` |
| **Environment check** | `uv run aef doctor` | Diagnose Python, display/input backend, API keys, WebUI assets, and daemon state |
| **Screen-cast summon** | `uv run aef summon` | Pick a monitor or window interactively and launch an agent |
| **Single task run** | `uv run aef run --target "Chrome" --task "..."` | Run directly against a matching window title, display, or handle |
| **Multi-target chat** | `uv run aef chat --target "Chrome,Excel" --permission manual` | Interactive session with optional `--resume latest` |
| **Move to display** | `uv run aef move "Chrome" --to-display 2` | Move a window onto a physical or virtual display |
| **Session management** | `uv run aef session list` / `aef session export <id>` | Inspect or export recorded sessions to YAML/Python |
| **Launch WebUI** | `uv run aef ui` | Start daemon on an open port and launch WebUI Studio |
| **Daemon service** | `uv run aef serve --host 127.0.0.1 --port 8000` | Start FastAPI + WebSocket server (`/docs`, `/api/v1/...`) |
| **Workflow replay** | `uv run aef workflow play ~/.aef/workflows/flow.yaml [--speed 1.5]` | Zero-LLM deterministic replay via `ActionBackend` |
| **OpenAPI schema** | `uv run python scripts/export_openapi.py --output openapi.json` | Regenerate schema contract for `AgentEverywhereFlow-UI` (`--check` in CI) |
| **Self-update** | `uv run aef update` | Check and upgrade to the latest GitHub Release |

### 1.2 Frontend Commands (`AgentEverywhereFlow-UI`)

```bash
cd AgentEverywhereFlow-UI
pnpm install                  # Install workspace dependencies (Web Studio + @aeflow/client + Desktop)
pnpm dev                      # Start WebUI Studio dev server (http://localhost:5173)
pnpm lint                     # Static check (Oxlint)
pnpm test                     # Unit & OpenAPI contract tests (Vitest)
pnpm build                    # Build WebUI Studio bundle
pnpm --filter aeflow-desktop build  # Build Tauri desktop frontend
```

---

## 2. Verification Pipeline

Run before committing changes in `AgentEverywhereFlow`:

```bash
uv run pytest tests/ -v
xvfb-run -a uv run pytest tests/ -v
uv run ruff check .
uv run ruff format --check .
uv run mypy agenteverywhereflow
uv run python scripts/export_openapi.py --check --output openapi.json
```

---

## 3. Platform Troubleshooting Runbooks

### 3.1 Linux X11 Headless Testing
- **Symptom**: `Xlib.error.DisplayNameError: Bad display name ""`
- **Cause**: Missing `$DISPLAY` in CI or SSH sessions.
- **Fix**: Install `xvfb` (`sudo apt-get install -y xvfb`) and run `xvfb-run -a uv run pytest tests/ -v`.

### 3.2 Windows DPI-v2 & Shadow Frame Offset
- **Symptom**: Clicks land 20–40 px off target on HiDPI monitors.
- **Fix**: Ensure Per-Monitor DPI-v2 awareness (`SetProcessDpiAwareness(2)`) is initialized and prefer `DwmGetWindowAttribute(DWMWA_EXTENDED_FRAME_BOUNDS)` for true visible bounds. Always pass `image_size` to `CoordinateProjector` so HiDPI image-to-logical scaling is exact.

### 3.3 Windows Console GBK Encoding
- **Symptom**: `UnicodeDecodeError: 'gbk' codec can't decode byte 0x...`
- **Fix**: Specify `encoding="utf-8", errors="replace"` on all subprocess calls.

### 3.4 Linux X11 Child Widget Hit-Testing
- **Symptom**: Clicking a top-level X11 window fails to trigger nested buttons (Qt/GTK/Tkinter).
- **Fix**: `actions/drivers/x11.py` recursively queries child windows (`find_x11_child_at`) and dispatches `ButtonPress`/`ButtonRelease` directly to the leaf drawable followed by `display.sync()`.

---

## 4. REST / WebSocket Protocol Quick Reference

Canonical schema lives in `openapi.json` (interactive Swagger at `http://127.0.0.1:8000/docs`):
- `GET /api/v1/health` — daemon status, version, active session count
- `GET /api/v1/config`, `PATCH /api/v1/config` — read/update masked provider config
- `GET /api/v1/targets`, `GET /api/v1/targets/cdp`, `GET /api/v1/targets/at-point`, `GET /api/v1/targets/{id}/thumbnail`, `POST /api/v1/targets/{id}/move`
- `POST /api/v1/sessions`, `GET /api/v1/sessions`, `GET /api/v1/sessions/{id}`, `POST /api/v1/sessions/{id}/message`, `GET /api/v1/sessions/{id}/screenshot`, `POST /api/v1/sessions/{id}/approval`, `POST /api/v1/sessions/{id}/permission`, `POST /api/v1/sessions/{id}/target`, `GET /api/v1/sessions/{id}/export`
- `POST /api/v1/workflows/run` — dry-run or deterministic zero-LLM replay
- `WS /api/v1/sessions/{id}/ws` — full-duplex event stream (`turn_start`, `reasoning`, `action_proposed`, `approval_required`, `approval_resolved`, `action_executed`, `task_completed`, `error`) and control frames (`message`, `approval`, `permission`, `stop`)
