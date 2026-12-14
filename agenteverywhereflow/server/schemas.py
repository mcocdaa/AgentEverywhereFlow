"""Pydantic request and response schemas for the AEFlow HTTP API (OpenAPI source of truth)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from agenteverywhereflow.config import (
    ExecutionMode,
    PermissionMode,
    coerce_execution_mode,
    coerce_permission_mode,
)
from agenteverywhereflow.session.session import TurnResult

# ---------------------------------------------------------------------------
# Shared Models
# ---------------------------------------------------------------------------


class RectModel(BaseModel):
    """Rectangular bounds in screen pixels."""

    x: int
    y: int
    width: int
    height: int


class TargetModel(BaseModel):
    """Serialized OS window, display, or region target descriptor."""

    target_id: str
    target_type: Literal["display", "window", "region", "cdp"] | str
    title: str
    native_handle: int = 0
    process_name: str = ""
    pid: int | None = None
    is_minimized: bool = False
    rect: RectModel


class SessionTargetModel(BaseModel):
    """Compact target descriptor embedded inside session responses."""

    target_id: str
    target_type: Literal["display", "window", "region", "cdp"] | str
    title: str
    rect: RectModel


class RegionSpec(BaseModel):
    """Custom rectangular screen region specification."""

    x: int = Field(description="Left X coordinate in virtual screen pixels")
    y: int = Field(description="Top Y coordinate in virtual screen pixels")
    width: int = Field(gt=0, description="Region width in pixels")
    height: int = Field(gt=0, description="Region height in pixels")
    title: str | None = Field(default=None, description="Optional human-readable region title")
    parent_target_id: str | None = Field(
        default=None, description="Optional parent window/display target ID reference"
    )


class CdpTargetModel(BaseModel):
    """Discovered headless Chrome DevTools Protocol page target."""

    id: str
    title: str = ""
    url: str = ""
    ws_url: str
    target_id: str
    target_type: str = "page"
    description: str = ""


# ---------------------------------------------------------------------------
# Request Models
# ---------------------------------------------------------------------------


class CreateSessionRequest(BaseModel):
    target_id: str | None = Field(
        default=None,
        description="Target ID, native handle, table index, 'cdp:<id>', or process/title query",
    )
    target_ids: list[str] | None = Field(
        default=None,
        description="Optional list of multiple target IDs/queries to bind into a multi-target session",
    )
    region: RegionSpec | None = Field(
        default=None,
        description="Optional custom screen crop region target ({x, y, width, height, title?})",
    )
    cdp_ws_url: str | None = Field(
        default=None,
        description="Optional Chrome DevTools Protocol WebSocket URL for headless browser control",
    )
    cdp_endpoint: str = Field(
        default="http://127.0.0.1:9222",
        description="CDP discovery HTTP endpoint used when resolving 'cdp:*' target_id",
    )
    title: str | None = Field(default=None, description="Optional initial custom session title")
    mode: ExecutionMode = Field(default=ExecutionMode.MINIMAL_PYTHON)
    permission_mode: PermissionMode = Field(default=PermissionMode.AUTO)
    session_id: str | None = Field(default=None)
    move_to_display: str | None = Field(
        default=None,
        description="Optional display ID/number to automatically relocate the window target to",
    )

    @field_validator("mode", mode="before")
    @classmethod
    def normalize_mode(cls, v: Any) -> Any:
        if isinstance(v, (ExecutionMode, str)):
            try:
                return coerce_execution_mode(v)
            except ValueError:
                return v
        return v

    @field_validator("permission_mode", mode="before")
    @classmethod
    def normalize_permission_mode(cls, v: Any) -> Any:
        if isinstance(v, (PermissionMode, str)):
            try:
                return coerce_permission_mode(v)
            except ValueError:
                return v
        return v


class UpdateConfigRequest(BaseModel):
    """Partial configuration update payload for ``PATCH /api/v1/config``."""

    api_key: str | None = Field(default=None, description="Provider API key (write-only)")
    model_name: str | None = Field(default=None, description="Vision-LLM model identifier")
    base_url: str | None = Field(default=None, description="OpenAI-compatible API base URL")
    default_mode: str | None = Field(default=None, description="Default execution mode")
    default_permission: str | None = Field(
        default=None, description="Default permission mode ('auto' or 'manual')"
    )
    default_permission_mode: str | None = Field(
        default=None, description="Alias for default_permission"
    )
    summon_hotkey: str | None = Field(default=None, description="Global desktop summon hotkey")


class MoveTargetRequest(BaseModel):
    display_id: str = Field(
        description="Target display ID or index to move the window to, e.g. 'display:2' or '2'"
    )


class UpdateSessionRequest(BaseModel):
    title: str | None = Field(default=None, description="Custom title / rename for session")


class SendMessageRequest(BaseModel):
    instruction: str = Field(description="Instruction or task to execute in this dialogue turn")
    max_steps: int = Field(default=100, description="Max steps for this turn")
    async_execution: bool = Field(
        default=False, description="Whether to execute in background and return immediately"
    )


class SubmitApprovalRequest(BaseModel):
    approved: bool = Field(description="Whether to approve the pending action")
    reason: str | None = Field(default=None, description="Optional rejection reason or guidance")


class UpdatePermissionRequest(BaseModel):
    mode: PermissionMode = Field(description="New permission mode: auto or manual")


class SwitchTargetRequest(BaseModel):
    """Payload for rebinding a session's active viewport(s) while preserving context."""

    target_id: str | None = Field(
        default=None,
        description="Target ID, native handle, table index, 'cdp:<id>', 'region:x,y,w,h', or process/title query",
    )
    target_ids: list[str] | None = Field(
        default=None,
        description="Optional list of multiple target IDs/queries to bind into the session",
    )
    region: RegionSpec | None = Field(
        default=None,
        description="Optional custom screen crop region target ({x, y, width, height, title?})",
    )
    cdp_ws_url: str | None = Field(
        default=None,
        description="Optional Chrome DevTools Protocol WebSocket URL for headless browser control",
    )
    cdp_endpoint: str = Field(
        default="http://127.0.0.1:9222",
        description="CDP discovery HTTP endpoint used when resolving 'cdp:*' target_id",
    )
    title: str | None = Field(default=None, description="Optional custom target title override")
    replace_targets: bool = Field(
        default=True,
        description="Whether to replace the session's bound target pool instead of keeping stale targets",
    )


class RunWorkflowRequest(BaseModel):
    workflow_yaml: str | None = Field(
        default=None, description="Declarative YAML workflow definition to execute"
    )
    session_id: str | None = Field(
        default=None, description="Source session ID to build and replay workflow from"
    )
    target_id: str | None = Field(
        default=None, description="Optional target ID or window title override for execution"
    )
    dry_run: bool = Field(
        default=False, description="Validate and inspect planned steps without GUI side effects"
    )
    step_delay: float = Field(default=0.5, description="Delay between workflow steps in seconds")


# ---------------------------------------------------------------------------
# Response Models
# ---------------------------------------------------------------------------


class HealthResponse(BaseModel):
    status: str
    version: str
    active_sessions: int


class AppConfigResponse(BaseModel):
    model_name: str
    base_url: str
    api_key_set: bool
    api_key_preview: str
    default_mode: ExecutionMode
    default_permission: PermissionMode
    summon_hotkey: str


class WebUIStatusResponse(BaseModel):
    installed: bool
    path: str | None = None
    has_index: bool
    asset_count: int
    is_embedded: bool
    source: str | None = None
    version: str | None = None


class TargetAtPointResponse(BaseModel):
    target: TargetModel | None = None


class CdpTargetsResponse(BaseModel):
    endpoint: str
    targets: list[CdpTargetModel]


class MovedTargetRef(BaseModel):
    target_id: str
    title: str
    rect: RectModel


class MoveTargetResponse(BaseModel):
    success: bool
    target: MovedTargetRef
    display: MovedTargetRef


class CreateSessionResponse(BaseModel):
    session_id: str
    target: SessionTargetModel
    targets: list[TargetModel]
    backend: Literal["os", "cdp"]
    mode: ExecutionMode
    permission_mode: PermissionMode
    state: str


class SessionSummaryResponse(BaseModel):
    session_id: str
    target_id: str
    title: str
    target_title: str
    mode: ExecutionMode
    permission_mode: PermissionMode
    state: str
    turn_count: int
    total_steps: int
    created_at: float


class SessionDetailResponse(BaseModel):
    session_id: str
    title: str
    target: SessionTargetModel
    targets: list[TargetModel]
    backend: Literal["os", "cdp"]
    mode: ExecutionMode
    permission_mode: PermissionMode
    state: str
    turn_count: int
    total_steps: int
    pending_approval: dict[str, Any] | None = None
    recorded_steps: list[dict[str, Any]] = Field(default_factory=list)


class SessionHistoryResponse(BaseModel):
    session_id: str
    events: list[dict[str, Any]]
    recorded_steps: list[dict[str, Any]]
    turn_count: int
    total_steps: int


class AsyncMessageAckResponse(BaseModel):
    status: Literal["processing"] = "processing"
    session_id: str
    turn: int


SendMessageResponse = AsyncMessageAckResponse | TurnResult


class ApprovalStatusResponse(BaseModel):
    status: str
    approved: bool


class PermissionStatusResponse(BaseModel):
    status: str
    permission_mode: PermissionMode


class SwitchTargetResponse(BaseModel):
    status: str
    context_preserved: bool
    turn_count: int
    backend: Literal["os", "cdp"]
    target: TargetModel
    targets: list[TargetModel]


class StatusMessageResponse(BaseModel):
    status: str
    message: str


class UpdateSessionResponse(BaseModel):
    status: str
    session_id: str
    title: str


class ExportSessionResponse(BaseModel):
    session_id: str
    format: Literal["python", "yaml", "markdown"]
    content: str
    step_count: int
    workflow: dict[str, Any]


class RunWorkflowResponse(BaseModel):
    status: str
    steps: int | None = None
    steps_executed: int
    total_steps: int | None = None
    elapsed_seconds: float | None = None
    error: str | None = None
    workflow: dict[str, Any]
