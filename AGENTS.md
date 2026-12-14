# AgentEverywhereFlow (AEFlow) — AI Agent Guide

Instructions for coding agents working in **AgentEverywhereFlow**. For user docs, see [README.md](README.md) and [CONTRIBUTING.md](CONTRIBUTING.md).

## Architectural Invariants

1. **Viewport Isolation & Explicit `CoordinateMode`**: All perception and actions stay inside `TargetInfo` (`Rect(x, y, width, height)`, `native_handle`, `TargetType`) using local `(0, 0) -> (W, H)` coordinates. `CoordinateProjector` projects coordinates under an explicit `CoordinateMode` (`PIXEL` default, `RATIO`, `NORMALIZED_1000`) with DPI scale compensation. Never pass raw global coordinates.
2. **Single `ActionBackend` Boundary**: `PythonReplEngine`, `GuardedActionEngine`, `ChatSession`, and `WorkflowRunner` dispatch GUI/browser actions exclusively through `ActionBackend` (`OSGuiBackend` / `CDPActionBackend`). Do not import `actions.driver.driver` or `CoordinateProjector` directly in engines, sessions, or workflows.
3. **Execution Safety**:
   - `PythonReplEngine` enforces an AST validator (`validate_sandbox_code`) and a restricted `_SAFE_BUILTINS` allowlist (`SandboxViolationError` on imports, dunder escapes, or filesystem/process access).
   - `GuardedActionEngine` requires an explicit `Approver` callback (defaulting to non-interactive `deny_all_approver`) so headless runs never block on stdin.
4. **Module Layering & API Contract**: `sdk.py` must never import `cli.py` or `cli_commands/`. `openapi.json` is the single REST schema source of truth for `AgentEverywhereFlow-UI`, regenerated and verified with `scripts/export_openapi.py`.
5. **Repo Hygiene**: Never commit temp scripts, screenshots, or host-specific paths. Keep `agenteverywhereflow/server/webui_dist/index.html` intact for wheel packaging (`ci.yml` asserts it).

## Repository Layout

```text
AgentEverywhereFlow/
├── agenteverywhereflow/
│   ├── actions/       # backend.py, cdp_backend.py, coords.py, driver.py, drivers/{win32,x11,macos}.py
│   ├── agent/         # helpers.py (shared VLM/parsing helpers), loop.py, prompts.py
│   ├── capturer/      # base.py, windows.py, linux.py, macos.py, selector.py
│   ├── cli.py         # Typer entrypoint (`aef`) delegating to cli_commands/
│   ├── cli_commands/  # common.py, setup.py, chat.py, server_ui.py, session_wf.py, updater.py
│   ├── config.py      # Pydantic AppConfig & canonical mode coercion
│   ├── engine/        # python_repl.py (CodeAct sandbox), guarded.py (JSON + Approver)
│   ├── runtime/       # daemon.py (shared daemon lifecycle & port checks)
│   ├── sdk.py         # Python SDK (`aef.run`, `aef.Agent`, `aef.serve`)
│   ├── security/      # permission.py, cdp_policy.py
│   ├── server/        # app.py, runtime.py, schemas.py, webui.py, routes/{system,targets,sessions}.py
│   ├── session/       # session.py, manager.py, models.py, storage.py
│   └── workflow/      # exporter.py, models.py, runner.py
├── scripts/           # export_openapi.py (deterministic OpenAPI schema generator/checker)
├── openapi.json       # Exported FastAPI OpenAPI schema for AgentEverywhereFlow-UI
├── tests/             # pytest unit, sandbox, contract, and architecture-guard tests
├── benchmarks/        # End-to-end GUI automation benchmarks
└── docs/              # Architecture, engine, headless, and API integration guides
```

## Essential Commands

```bash
uv run pytest tests/ -v                                      # Unit + architecture-guard tests
xvfb-run -a uv run pytest tests/ -v                          # Linux headless X11 test run
uv run ruff check . && uv run ruff format --check .          # Lint & formatting
uv run mypy agenteverywhereflow                              # Strict static typing
uv run python scripts/export_openapi.py --check --output openapi.json  # Verify OpenAPI schema sync
uv run aef --help && uv run aef version                      # CLI entrypoint smoke check
```

## Deep-Dive Pointers

- `.agents/skills/aeflow-dev/SKILL.md` — CLI/WebUI operational runbooks and OS troubleshooting (X11/Xvfb, Win32 DPI-v2, GBK encoding).
- `docs/architecture.md` — Viewport isolation, `ActionBackend` dispatch, and `CoordinateProjector` math.
- `docs/dual_mode_engine.md` — CodeAct REPL sandbox rules and Guarded JSON action schema.
- `docs/webui_and_integration.md` — REST/WebSocket protocol and `AgentEverywhereFlow-UI` integration.
- `docs/headless_guide.md` — Zero-disturbance headless setups (CDP, Windows VDD, Docker + Xvfb).

## Verification Checklist

- [ ] `pytest`, `ruff check`, `ruff format --check`, `mypy`, and `export_openapi.py --check` all pass.
- [ ] `test_architecture_and_hygiene.py` passes (no host paths, no `sdk -> cli` import, no direct driver bypass).
- [ ] No untracked temp files at repo root; commits use Conventional Commits (`feat/fix/refactor/docs/test`).
