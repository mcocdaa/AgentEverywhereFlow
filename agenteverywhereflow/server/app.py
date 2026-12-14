"""FastAPI Dialogue Service Application factory for AgentEverywhereFlow (aef serve)."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from agenteverywhereflow import __version__
from agenteverywhereflow.actions.cdp_backend import discover_cdp_targets, resolve_cdp_target
from agenteverywhereflow.capturer import get_capturer
from agenteverywhereflow.server.routes.sessions import create_sessions_router
from agenteverywhereflow.server.routes.system import create_system_router
from agenteverywhereflow.server.routes.targets import create_targets_router
from agenteverywhereflow.server.runtime import GlobalEventBus, ServerContext, ThumbnailCache
from agenteverywhereflow.server.schemas import (
    CreateSessionRequest,
    MoveTargetRequest,
    RegionSpec,
    RunWorkflowRequest,
    SendMessageRequest,
    SubmitApprovalRequest,
    SwitchTargetRequest,
    UpdateConfigRequest,
    UpdatePermissionRequest,
    UpdateSessionRequest,
)
from agenteverywhereflow.server.webui import get_webui_dist_path


def create_app() -> FastAPI:
    """Build and configure the FastAPI dialogue service application."""
    app = FastAPI(
        title="AgentEverywhereFlow Dialogue Service",
        description="Unified conversational agent service with viewport isolation and human-in-the-loop permission gate.",
        version=__version__,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    webui_dir = get_webui_dist_path()
    thumbnail_cache = ThumbnailCache()
    event_bus = GlobalEventBus()
    app.state.event_bus = event_bus
    app.state.thumbnail_cache = thumbnail_cache

    ctx = ServerContext(
        event_bus=event_bus,
        thumbnail_cache=thumbnail_cache,
        get_capturer=lambda: get_capturer(),
        discover_cdp_targets=lambda **kw: discover_cdp_targets(**kw),
        resolve_cdp_target=lambda *args, **kw: resolve_cdp_target(*args, **kw),
        get_webui_dist_path=lambda: get_webui_dist_path(),
        attached_session_ids=set(),
    )

    app.include_router(create_system_router(ctx, include_root_landing=webui_dir is None))
    app.include_router(create_targets_router(ctx))
    app.include_router(create_sessions_router(ctx))

    if webui_dir is not None:
        from fastapi.staticfiles import StaticFiles

        app.mount("/", StaticFiles(directory=str(webui_dir), html=True), name="webui")

    return app


__all__ = [
    "CreateSessionRequest",
    "MoveTargetRequest",
    "RegionSpec",
    "RunWorkflowRequest",
    "SendMessageRequest",
    "SubmitApprovalRequest",
    "SwitchTargetRequest",
    "UpdateConfigRequest",
    "UpdatePermissionRequest",
    "UpdateSessionRequest",
    "create_app",
]
