# AgentEverywhereFlow (AEFlow) — AI Agent Guide

Headless Python GUI/CDP automation core, CLI (`aef`), FastAPI/WebSocket daemon, and Python SDK. Owns target discovery, viewport-isolated capture/projection, dual-mode execution engines, permission gating, workflow replay, and the canonical `openapi.json` contract. Refuses to own GUI client frontends (`AgentEverywhereFlow-UI` lives in its own repository). For user docs, see [README.md](README.md) and [CONTRIBUTING.md](CONTRIBUTING.md).

## Navigation & Pre-Decision Gate (Read First)

- **Decision & Doc Ledger**: [docs/README.md](docs/README.md) — **read before any design choice, contract edit, config change, or runtime refactor** (lists all `user-approved` anchors and every active doc with concrete read triggers).
- **Parent / Umbrella Workspace Check**: Directory-based rule loaders stop at `.git`. Before cross-repo integration (`AgentEverywhereFlow-UI`), deployment, or release tasks, inspect any umbrella `AGENTS.md` via `git rev-parse --show-superproject-working-tree` (or ancestor directories).
- **Operational Runbook Skill**: [.agents/skills/aeflow-dev/SKILL.md](.agents/skills/aeflow-dev/SKILL.md) — read before debugging OS-specific capture/input issues (X11/Xvfb, Win32 DPI-v2, macOS Quartz, GBK encoding) or executing CLI/WebUI operational procedures.

## Non-Negotiable Local Invariants

1. **Viewport Isolation & Explicit `CoordinateMode`**: Confine perception and actions to `TargetInfo` local coordinates `(0, 0) -> (W, H)` projected via `CoordinateProjector` under explicit `CoordinateMode` (`PIXEL` default, `RATIO`, `NORMALIZED_1000`); never pass raw global coordinates. See [docs/architecture.md](docs/architecture.md#part-i-user-design).
2. **Single `ActionBackend` Boundary**: Dispatch GUI/browser actions exclusively through `ActionBackend` (`OSGuiBackend` / `CDPActionBackend`); never import `actions.driver.driver` or `CoordinateProjector` in engines, sessions, or workflows. See [docs/architecture.md](docs/architecture.md#part-i-user-design).
3. **Execution Safety**: Keep `PythonReplEngine` AST validation (`validate_sandbox_code`) + restricted `_SAFE_BUILTINS`, and keep `GuardedActionEngine` defaulting to fail-closed `deny_all_approver`. See [docs/dual_mode_engine.md](docs/dual_mode_engine.md#part-i-user-design).
4. **Module Layering & `openapi.json` SSoT**: `sdk.py` must never import `cli.py` or `cli_commands/`. Keep root `openapi.json` synchronized via `scripts/export_openapi.py --check`. See [docs/webui_and_integration.md](docs/webui_and_integration.md#part-i-user-design).
5. **Repo & Doc Hygiene**: Never commit temp files, host paths, or mirror URLs. Keep `agenteverywhereflow/server/webui_dist/index.html` intact for release packaging. Every tracked `docs/**/*.md` (excluding `docs/README.md`) must declare `Status:` and `Authority:` in its first 10 lines and stay indexed in [docs/README.md](docs/README.md).

## Essential Commands

```bash
uv run pytest tests/ -v                                                # Unit + architecture-guard tests
xvfb-run -a uv run pytest tests/ -v                                    # Linux headless X11 test run
uv run ruff check . && uv run ruff format --check .                    # Lint & formatting
uv run mypy agenteverywhereflow                                        # Strict static typing
uv run python scripts/export_openapi.py --check --output openapi.json  # Verify OpenAPI schema sync
python3 scripts/check_docs_architecture.py                             # Verify docs ledger, metadata & links
```

## Verification Checklist

- [ ] `pytest`, `ruff check`, `ruff format --check`, `mypy`, `export_openapi.py --check`, and `check_docs_architecture.py` all pass.
- [ ] `test_architecture_and_hygiene.py` passes (no host paths, no `sdk -> cli` import, no direct driver bypass).
- [ ] No untracked temp files at repo root; commits use Conventional Commits (`feat/fix/refactor/docs/test`).
