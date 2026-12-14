"""System routes: health, configuration, WebUI status, and default landing page."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from fastapi.responses import HTMLResponse

from agenteverywhereflow import __version__
from agenteverywhereflow.server.runtime import (
    ServerContext,
    apply_config_patch,
    get_masked_config_payload,
)
from agenteverywhereflow.server.schemas import (
    AppConfigResponse,
    HealthResponse,
    UpdateConfigRequest,
    WebUIStatusResponse,
)
from agenteverywhereflow.server.webui import get_webui_status
from agenteverywhereflow.session.manager import session_manager


def _landing_html() -> str:
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>AgentEverywhereFlow Daemon Online</title>
    <style>
        body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: #0b0f19; color: #f1f5f9; margin: 0; padding: 40px 20px; display: flex; justify-content: center; align-items: center; min-height: 80vh; }}
        .card {{ max-width: 640px; width: 100%; background: #131b2e; border: 1px solid #1e293b; border-radius: 20px; padding: 36px; text-align: center; }}
        .badge {{ display: inline-flex; align-items: center; gap: 6px; padding: 5px 12px; background: rgba(16, 185, 129, 0.15); border: 1px solid rgba(16, 185, 129, 0.4); border-radius: 9999px; color: #34d399; font-size: 12px; font-weight: 600; margin-bottom: 20px; }}
        .actions {{ display: flex; gap: 12px; justify-content: center; flex-wrap: wrap; margin-bottom: 28px; }}
        .btn {{ display: inline-flex; align-items: center; padding: 10px 20px; border-radius: 10px; font-size: 13px; font-weight: 600; text-decoration: none; background: #1e293b; color: #cbd5e1; border: 1px solid #334155; }}
        .btn-primary {{ background: #4f46e5; color: white; border-color: #4f46e5; }}
        .guide-box {{ background: #0a0f1d; border: 1px solid #1e293b; border-radius: 12px; padding: 16px; text-align: left; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 12px; color: #cbd5e1; }}
    </style>
</head>
<body>
    <div class="card">
        <div class="badge">BACKEND DAEMON ONLINE • v{__version__}</div>
        <h1>AgentEverywhereFlow</h1>
        <p>The headless dialogue service &amp; viewport isolation engine is active.</p>
        <div class="actions">
            <a href="/docs" class="btn btn-primary">Swagger API Docs</a>
            <a href="/api/v1/health" class="btn">Health Check API</a>
            <a href="/api/v1/targets" class="btn">List System Targets</a>
        </div>
        <div class="guide-box">
            <div># Install &amp; launch interactive WebUI Studio:</div>
            <div>aef ui install</div>
            <div>aef ui</div>
        </div>
    </div>
</body>
</html>"""


def create_system_router(ctx: ServerContext, *, include_root_landing: bool) -> APIRouter:
    """Create routes for health, configuration, and WebUI status."""
    _ = ctx
    router = APIRouter()

    @router.get("/api/v1/webui/status", response_model=WebUIStatusResponse)
    def webui_status() -> dict[str, Any]:
        """Status of prebuilt WebUI assets."""
        return get_webui_status()

    if include_root_landing:

        @router.get("/", response_class=HTMLResponse, include_in_schema=False)
        def root_overview() -> str:
            """Friendly root landing page with service status and WebUI guidance."""
            return _landing_html()

    @router.get("/api/v1/health", response_model=HealthResponse)
    def health_check() -> dict[str, Any]:
        """System health and readiness check."""
        return {
            "status": "ok",
            "version": __version__,
            "active_sessions": len(session_manager.list_sessions()),
        }

    @router.get("/api/v1/config", response_model=AppConfigResponse)
    def get_config() -> dict[str, Any]:
        """Return current runtime configuration with masked API key."""
        return get_masked_config_payload()

    @router.patch("/api/v1/config", response_model=AppConfigResponse)
    def patch_config(req: UpdateConfigRequest) -> dict[str, Any]:
        """Partially update runtime configuration and persist changes to ~/.aef/.env."""
        return apply_config_patch(req.model_dump(exclude_none=True))

    return router
