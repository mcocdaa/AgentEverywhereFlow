# Documentation & Decision Ledger

Single entry point for binding user decisions and active design/operational documentation in **AgentEverywhereFlow**. Read this ledger before proposing architectural changes, modifying contracts, or altering execution boundaries.

## User-Approved Anchors (`Authority: user-approved`)

Binding decisions approved by the owner. Never override silently; surface tradeoffs and obtain explicit approval before changing any row.

| Domain | Binding Decision / Anchor | Scope | Date | Canonical Doc |
| --- | --- | --- | --- | --- |
| Viewport Isolation | All perception and actions stay confined to `TargetInfo` local coordinates `(0, 0) -> (W, H)`; `CoordinateProjector` projects under explicit `CoordinateMode` (`PIXEL` default, `RATIO`, `NORMALIZED_1000`) with DPI scale compensation, never raw global coordinates. | `capturer/`, `actions/coords.py`, `server/`, clients | 2026-12-14 | [architecture.md](architecture.md#part-i-user-design) |
| Single `ActionBackend` | All execution entrypoints (`PythonReplEngine`, `GuardedActionEngine`, `ChatSession`, `WorkflowRunner`) dispatch exclusively through `ActionBackend` (`OSGuiBackend` / `CDPActionBackend`); never bypass to `actions.driver.driver` or `CoordinateProjector`. | `actions/`, `engine/`, `session/`, `workflow/` | 2026-12-14 | [architecture.md](architecture.md#part-i-user-design) |
| Execution Safety | `PythonReplEngine` enforces AST validation (`validate_sandbox_code`) and restricted `_SAFE_BUILTINS`; `GuardedActionEngine` defaults to fail-closed `deny_all_approver` so headless runs never block on stdin. | `engine/`, `security/` | 2026-12-14 | [dual_mode_engine.md](dual_mode_engine.md#part-i-user-design) |
| `openapi.json` SSoT & Layering | Headless core stays decoupled from GUI clients; `sdk.py` never imports `cli.py` or `cli_commands/`; root `openapi.json` is the single REST schema source of truth for `AgentEverywhereFlow-UI` (verified via `scripts/export_openapi.py --check`). | `sdk.py`, `server/`, `openapi.json` | 2026-12-14 | [webui_and_integration.md](webui_and_integration.md#part-i-user-design) |

## Active Docs Routing Table

Every tracked documentation file in `docs/` must appear here with `Status`, `Authority`, and a concrete read trigger.

| Document | Status | Authority | When to Read (Trigger) |
| --- | --- | --- | --- |
| [architecture.md](architecture.md) | `active` | `mixed (Part I user-approved; Part II ai-derived)` | Before modifying target discovery, viewport capture backends, `ActionBackend` dispatch, or `CoordinateProjector` geometry math. |
| [dual_mode_engine.md](dual_mode_engine.md) | `active` | `mixed (Part I user-approved; Part II ai-derived)` | Before changing CodeAct REPL AST/builtins sandbox rules, multi-block code extraction, Guarded JSON action schemas, or `Approver` behavior. |
| [webui_and_integration.md](webui_and_integration.md) | `active` | `mixed (Part I user-approved; Part II ai-derived)` | Before editing FastAPI routes, WebSocket events, `openapi.json` schemas, or viewport scaling contracts shared with `AgentEverywhereFlow-UI`. |
| [dialogue_and_permission.md](dialogue_and_permission.md) | `active` | `ai-derived` | Before altering `aef chat` slash commands, `PermissionGate` (`auto`/`manual`) approval flows, or session control endpoints. |
| [headless_guide.md](headless_guide.md) | `active` | `ai-derived` | Before setting up or troubleshooting zero-interference CDP tabs, Windows Virtual Display Driver, or Docker + Xvfb headless containers. |
| [multi_target_and_workflow.md](multi_target_and_workflow.md) | `active` | `ai-derived` | Before modifying multi-target session pools, CodeAct `target=`/`switch_to` routing, or YAML/Python workflow export and replay. |
| [aeflow-dev/SKILL.md](../.agents/skills/aeflow-dev/SKILL.md) | `active` | `ai-derived` | Before executing CLI/WebUI operational runbooks or troubleshooting OS-specific issues (X11/Xvfb, Win32 DPI-v2, macOS Quartz, GBK encoding). |
