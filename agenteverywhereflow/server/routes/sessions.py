"""Session lifecycle, WebSocket streaming, export, and workflow replay routes."""

from __future__ import annotations

import asyncio
import io
import logging
import threading
import time
from typing import Any

from fastapi import (
    APIRouter,
    BackgroundTasks,
    HTTPException,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from fastapi.responses import Response, StreamingResponse

from agenteverywhereflow.capturer.base import TargetInfo, TargetType
from agenteverywhereflow.capturer.selector import resolve_display
from agenteverywhereflow.security.permission import ApprovalDecision, PermissionMode
from agenteverywhereflow.server.runtime import (
    ServerContext,
    resolve_request_targets,
    serialize_target,
)
from agenteverywhereflow.server.schemas import (
    ApprovalStatusResponse,
    CreateSessionRequest,
    CreateSessionResponse,
    ExportSessionResponse,
    PermissionStatusResponse,
    RunWorkflowRequest,
    RunWorkflowResponse,
    SendMessageRequest,
    SendMessageResponse,
    SessionDetailResponse,
    SessionHistoryResponse,
    SessionSummaryResponse,
    StatusMessageResponse,
    SubmitApprovalRequest,
    SwitchTargetRequest,
    SwitchTargetResponse,
    UpdatePermissionRequest,
    UpdateSessionRequest,
    UpdateSessionResponse,
)
from agenteverywhereflow.session.manager import session_manager
from agenteverywhereflow.session.state import SessionEvent, SessionEventType, SessionState
from agenteverywhereflow.workflow.exporter import WorkflowExporter
from agenteverywhereflow.workflow.runner import WorkflowRunner

logger = logging.getLogger(__name__)


def _compact_session_target(target: TargetInfo) -> dict[str, Any]:
    return {
        "target_id": target.target_id,
        "target_type": (
            target.target_type.value
            if hasattr(target.target_type, "value")
            else str(target.target_type)
        ),
        "title": target.title,
        "rect": {
            "x": target.rect.x,
            "y": target.rect.y,
            "width": target.rect.width,
            "height": target.rect.height,
        },
    }


def create_sessions_router(ctx: ServerContext) -> APIRouter:
    """Create session, workflow, and WebSocket routes."""
    router = APIRouter()

    @router.post(
        "/api/v1/sessions",
        status_code=status.HTTP_201_CREATED,
        response_model=CreateSessionResponse,
    )
    def create_session(req: CreateSessionRequest) -> dict[str, Any]:
        """Create and bind a new conversational dialogue session."""
        capturer = ctx.get_capturer()
        resolved_targets, cdp_backend, all_targets = resolve_request_targets(
            target_id=req.target_id,
            target_ids=req.target_ids,
            region=req.region,
            cdp_ws_url=req.cdp_ws_url,
            cdp_endpoint=req.cdp_endpoint,
            title=req.title,
            capturer=capturer,
            resolve_cdp_fn=ctx.resolve_cdp_target,
        )

        if (
            cdp_backend is None
            and req.region is None
            and req.move_to_display
            and resolved_targets[0].target_type == TargetType.WINDOW
        ):
            if not all_targets:
                all_targets = capturer.list_targets()
            disp = resolve_display(all_targets, req.move_to_display)
            if disp:
                capturer.move_window_to_display(resolved_targets[0], disp)

        primary_target = resolved_targets[0]
        session = session_manager.create_session(
            target=primary_target,
            targets=resolved_targets,
            session_id=req.session_id,
            mode=req.mode,
            permission_mode=req.permission_mode,
        )
        if req.title:
            session.title = req.title.strip()
        if cdp_backend is not None:
            session.set_cdp_backend(cdp_backend, target_id=primary_target.target_id)
        if req.permission_mode == PermissionMode.MANUAL:
            session.permission_gate.set_handler(session.wait_for_server_approval)

        ctx.attach_bus_listener(session)
        backend_label = "cdp" if cdp_backend is not None else "os"
        ctx.event_bus.publish(
            "session_created",
            session_id=session.session_id,
            payload={
                "session_id": session.session_id,
                "target_id": session.target.target_id,
                "title": session.title or session.target.title,
                "mode": session.mode.value,
                "permission_mode": session.permission_gate.mode.value,
                "state": session.state.value,
                "backend": backend_label,
                "target_count": len(session.targets),
            },
        )
        return {
            "session_id": session.session_id,
            "target": _compact_session_target(session.target),
            "targets": [serialize_target(t) for t in session.targets],
            "backend": backend_label,
            "mode": session.mode.value,
            "permission_mode": session.permission_gate.mode.value,
            "state": session.state.value,
        }

    @router.get("/api/v1/sessions", response_model=list[SessionSummaryResponse])
    def list_sessions() -> list[dict[str, Any]]:
        """List all active dialogue sessions (including persisted sessions from disk)."""
        active = session_manager.list_sessions()
        active_ids = {s.session_id for s in active}
        for meta in session_manager.list_all_stored():
            if meta.session_id not in active_ids:
                restored = session_manager.restore_session(meta.session_id)
                if restored:
                    restored.permission_gate.set_handler(restored.wait_for_server_approval)
                    active.append(restored)
                    active_ids.add(restored.session_id)

        return [
            {
                "session_id": s.session_id,
                "target_id": s.target.target_id,
                "title": getattr(s, "title", "") or s.target.title,
                "target_title": s.target.title,
                "mode": s.mode.value,
                "permission_mode": s.permission_gate.mode.value,
                "state": s.state.value,
                "turn_count": s.turn_count,
                "total_steps": s.total_steps,
                "created_at": getattr(s, "created_at", 0),
            }
            for s in active
        ]

    @router.get("/api/v1/sessions/{session_id}", response_model=SessionDetailResponse)
    def get_session(session_id: str) -> dict[str, Any]:
        """Get state and metadata for a specific session."""
        session = ctx.resolve_session(session_id)
        if not session:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
        pending_dict = session.pending_approval.model_dump() if session.pending_approval else None
        return {
            "session_id": session.session_id,
            "title": getattr(session, "title", "") or session.target.title,
            "target": _compact_session_target(session.target),
            "targets": [serialize_target(t) for t in getattr(session, "targets", [session.target])],
            "backend": "cdp" if getattr(session, "cdp_backend", None) is not None else "os",
            "mode": session.mode.value,
            "permission_mode": session.permission_gate.mode.value,
            "state": session.state.value,
            "turn_count": session.turn_count,
            "total_steps": session.total_steps,
            "pending_approval": pending_dict,
            "recorded_steps": getattr(session, "recorded_steps", []),
        }

    @router.get("/api/v1/sessions/{session_id}/history", response_model=SessionHistoryResponse)
    def get_session_history(session_id: str) -> dict[str, Any]:
        """Fetch past messages and recorded action steps for a session."""
        session = ctx.resolve_session(session_id)
        if not session:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
        return {
            "session_id": session.session_id,
            "events": [e.model_dump() for e in getattr(session, "events", [])],
            "recorded_steps": getattr(session, "recorded_steps", []),
            "turn_count": session.turn_count,
            "total_steps": session.total_steps,
        }

    @router.post("/api/v1/sessions/{session_id}/message", response_model=SendMessageResponse)
    def send_message(
        session_id: str,
        req: SendMessageRequest,
        background_tasks: BackgroundTasks,
    ) -> Any:
        """Send an instruction to the dialogue session."""
        _ = background_tasks
        session = ctx.resolve_session(session_id)
        if not session:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")

        if req.async_execution:

            def run_turn() -> None:
                try:
                    session.execute_turn(req.instruction, max_steps=req.max_steps)
                except Exception as exc:
                    logger.exception(
                        "Unhandled exception during execute_turn in session %s: %s",
                        session_id,
                        exc,
                    )
                    session.state = SessionState.ERROR
                    session.emit_event(
                        SessionEventType.ERROR,
                        step=session.turn_count,
                        payload={"error": f"Internal execution error: {exc}"},
                    )

            threading.Thread(target=run_turn, daemon=True).start()
            return {
                "status": "processing",
                "session_id": session_id,
                "turn": session.turn_count + 1,
            }

        return session.execute_turn(req.instruction, max_steps=req.max_steps).model_dump()

    @router.get("/api/v1/sessions/{session_id}/approval")
    def get_pending_approval(session_id: str) -> dict[str, Any] | None:
        """Fetch pending approval request for session if waiting."""
        session = ctx.resolve_session(session_id)
        if not session:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
        if not session.pending_approval:
            return None
        return dict(session.pending_approval.model_dump())

    @router.post("/api/v1/sessions/{session_id}/approval", response_model=ApprovalStatusResponse)
    def submit_approval(session_id: str, req: SubmitApprovalRequest) -> dict[str, Any]:
        """Approve or reject a pending action in manual permission mode."""
        session = ctx.resolve_session(session_id)
        if not session:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
        decision = ApprovalDecision(approved=req.approved, reason=req.reason)
        if not session.submit_approval(decision):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No pending approval request found for this session.",
            )
        return {"status": "ok", "approved": req.approved}

    @router.post(
        "/api/v1/sessions/{session_id}/permission", response_model=PermissionStatusResponse
    )
    def update_permission(session_id: str, req: UpdatePermissionRequest) -> dict[str, Any]:
        """Toggle session permission mode (auto or manual)."""
        session = ctx.resolve_session(session_id)
        if not session:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
        session.set_permission_mode(req.mode)
        if req.mode == PermissionMode.MANUAL:
            session.permission_gate.set_handler(session.wait_for_server_approval)
        else:
            session.permission_gate.set_handler(None)

        ctx.event_bus.publish(
            "session_state_changed",
            session_id=session.session_id,
            payload={
                "state": session.state.value,
                "permission_mode": req.mode.value,
                "trigger": "permission_updated",
            },
        )
        return {"status": "ok", "permission_mode": req.mode.value}

    @router.post("/api/v1/sessions/{session_id}/target", response_model=SwitchTargetResponse)
    def switch_target(session_id: str, req: SwitchTargetRequest) -> dict[str, Any]:
        """Rebind a session to new window(s), display, region, or CDP tab while preserving context."""
        session = ctx.resolve_session(session_id)
        if not session:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")

        capturer = ctx.get_capturer()
        bound_targets: list[TargetInfo] = list(getattr(session, "targets", []))
        resolved_targets, cdp_backend, _ = resolve_request_targets(
            target_id=req.target_id,
            target_ids=req.target_ids,
            region=req.region,
            cdp_ws_url=req.cdp_ws_url,
            cdp_endpoint=req.cdp_endpoint,
            title=req.title,
            capturer=capturer,
            resolve_cdp_fn=ctx.resolve_cdp_target,
            fallback_targets=bound_targets,
        )

        session.rebind_targets(
            resolved_targets,
            replace_pool=req.replace_targets,
            cdp_backend=cdp_backend,
        )

        active_backend = "cdp" if getattr(session, "cdp_backend", None) is not None else "os"
        serialized_target = serialize_target(session.target)
        serialized_targets = [serialize_target(t) for t in session.targets]
        ctx.event_bus.publish(
            "session_target_switched",
            session_id=session.session_id,
            payload={
                "session_id": session.session_id,
                "target_id": session.target.target_id,
                "title": session.target.title,
                "target": serialized_target,
                "targets": serialized_targets,
                "backend": active_backend,
                "context_preserved": True,
                "turn_count": session.turn_count,
            },
        )
        return {
            "status": "ok",
            "context_preserved": True,
            "turn_count": session.turn_count,
            "backend": active_backend,
            "target": serialized_target,
            "targets": serialized_targets,
        }

    @router.post("/api/v1/sessions/{session_id}/reset", response_model=StatusMessageResponse)
    def reset_session(session_id: str) -> dict[str, Any]:
        """Reset conversation context while keeping target window."""
        session = ctx.resolve_session(session_id)
        if not session:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
        session.reset_history()
        ctx.event_bus.publish(
            "session_state_changed",
            session_id=session.session_id,
            payload={"state": session.state.value, "trigger": "reset"},
        )
        return {"status": "ok", "message": "Session conversation history cleared."}

    @router.post("/api/v1/sessions/{session_id}/abort", response_model=StatusMessageResponse)
    def abort_session(session_id: str) -> dict[str, Any]:
        """Abort active turn execution immediately for this session."""
        session = ctx.resolve_session(session_id)
        if not session:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
        session.abort()
        ctx.event_bus.publish(
            "session_state_changed",
            session_id=session.session_id,
            payload={"state": session.state.value, "trigger": "abort"},
        )
        return {"status": "ok", "message": f"Session '{session_id}' aborted."}

    @router.get("/api/v1/sessions/{session_id}/screenshot")
    def get_screenshot(session_id: str) -> Response:
        """Capture and stream current target viewport screenshot."""
        session = ctx.resolve_session(session_id)
        if not session:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
        try:
            img = session.capture_frame()
            buffer = io.BytesIO()
            if img.mode in ("RGBA", "P"):
                img = img.convert("RGB")
            img.save(buffer, format="JPEG", quality=85)
            buffer.seek(0)
            return StreamingResponse(buffer, media_type="image/jpeg")
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to capture screenshot: {exc}",
            ) from exc

    @router.patch("/api/v1/sessions/{session_id}", response_model=UpdateSessionResponse)
    def update_session(session_id: str, req: UpdateSessionRequest) -> dict[str, Any]:
        """Update session metadata such as title / rename."""
        session = ctx.resolve_session(session_id)
        if not session:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
        if req.title is not None:
            session.title = req.title.strip()
            session.save()
        return {
            "status": "ok",
            "session_id": session.session_id,
            "title": getattr(session, "title", "") or session.target.title,
        }

    @router.get("/api/v1/sessions/{session_id}/export", response_model=ExportSessionResponse)
    def export_session(
        session_id: str,
        format: str = "python",
        workflow_name: str | None = None,
    ) -> dict[str, Any]:
        """Export recorded session trajectory to Python script, YAML workflow, or Markdown report."""
        session = ctx.resolve_session(session_id)
        if not session:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")

        exporter = WorkflowExporter()
        spec = exporter.from_session(session, name=workflow_name or f"session_{session_id}")
        fmt = format.lower().strip()
        if fmt == "python":
            content = exporter.to_python_script(spec)
        elif fmt == "yaml":
            content = exporter.to_yaml(spec)
        elif fmt == "markdown":
            content = exporter.to_markdown(spec)
        else:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Unsupported export format '{format}'. Expected 'python', 'yaml', or 'markdown'.",
            )

        return {
            "session_id": session_id,
            "format": fmt,
            "content": content,
            "step_count": len(spec.steps),
            "workflow": spec.model_dump(mode="json"),
        }

    @router.post("/api/v1/workflows/run", response_model=RunWorkflowResponse)
    def run_workflow(req: RunWorkflowRequest) -> dict[str, Any]:
        """Validate (dry-run) or execute a recorded workflow from YAML or a session ID."""
        exporter = WorkflowExporter()
        if req.workflow_yaml:
            try:
                spec = exporter.from_yaml(req.workflow_yaml)
            except Exception as exc:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Invalid workflow_yaml: {exc}",
                ) from exc
        elif req.session_id:
            session = ctx.resolve_session(req.session_id)
            if not session:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Session '{req.session_id}' not found",
                )
            spec = exporter.from_session(session)
        else:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Either 'workflow_yaml' or 'session_id' must be provided.",
            )

        if req.target_id:
            for step in spec.steps:
                step.target = req.target_id

        if req.dry_run:
            return {
                "status": "dry_run",
                "steps": len(spec.steps),
                "steps_executed": len(spec.steps),
                "workflow": spec.model_dump(mode="json"),
            }

        runner = WorkflowRunner()
        speed = max(0.1, 0.3 / max(0.05, req.step_delay))
        result = runner.play(spec, speed=speed, dry_run=False)
        return {
            "status": "completed" if result.success else "failed",
            "steps_executed": result.executed_steps,
            "total_steps": result.total_steps,
            "elapsed_seconds": result.elapsed_seconds,
            "error": result.error or None,
            "workflow": spec.model_dump(mode="json"),
        }

    @router.delete("/api/v1/sessions/{session_id}", response_model=StatusMessageResponse)
    def delete_session(session_id: str) -> dict[str, Any]:
        """Terminate and remove a dialogue session."""
        existing = session_manager.get_session(session_id)
        if existing is not None:
            cdp = getattr(existing, "cdp_backend", None)
            if cdp is not None and hasattr(cdp, "close"):
                try:
                    cdp.close()
                except Exception:
                    pass
        if not session_manager.close_session(session_id, delete_storage=True):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
        ctx.event_bus.publish(
            "session_deleted",
            session_id=session_id,
            payload={"session_id": session_id},
        )
        return {"status": "ok", "message": f"Session '{session_id}' closed."}

    @router.websocket("/api/v1/events")
    async def global_events_websocket(websocket: WebSocket) -> None:
        """Global lightweight event bus WebSocket for Desktop Tray, Status Pill, and multi-session sync."""
        await websocket.accept()
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        loop = asyncio.get_running_loop()
        ctx.event_bus.subscribe(loop, queue)

        async def _sender() -> None:
            while True:
                msg = await queue.get()
                await websocket.send_json(msg)

        send_task = asyncio.create_task(_sender())
        try:
            while True:
                raw = await websocket.receive_text()
                if raw.strip() in ("ping", '{"action":"ping"}', '{"action": "ping"}'):
                    await websocket.send_json({"event_type": "pong", "timestamp": time.time()})
        except WebSocketDisconnect:
            pass
        finally:
            send_task.cancel()
            ctx.event_bus.unsubscribe(queue)

    @router.websocket("/api/v1/sessions/{session_id}/ws")
    async def session_websocket(websocket: WebSocket, session_id: str) -> None:
        """Bidirectional WebSocket for real-time events, streaming reasoning, and approvals."""
        await websocket.accept()
        session = ctx.resolve_session(session_id)
        if not session:
            await websocket.send_json(
                {
                    "session_id": session_id,
                    "event_type": "error",
                    "step": 0,
                    "payload": {"error": f"Session '{session_id}' not found."},
                }
            )
            await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Session not found")
            return

        event_queue: asyncio.Queue[SessionEvent] = asyncio.Queue()
        loop = asyncio.get_running_loop()

        def on_event(ev: SessionEvent) -> None:
            loop.call_soon_threadsafe(event_queue.put_nowait, ev)

        session.add_listener(on_event)

        async def send_events() -> None:
            while True:
                ev = await event_queue.get()
                await websocket.send_json(ev.model_dump())

        send_task = asyncio.create_task(send_events())

        try:
            while True:
                data = await websocket.receive_json()
                action = data.get("action")
                if action == "message":
                    instruction = data.get("instruction", "")
                    max_steps = int(data.get("max_steps", 100))

                    def run_ws_turn(inst: str = instruction, steps: int = max_steps) -> None:
                        try:
                            session.execute_turn(inst, max_steps=steps)
                        except Exception as exc:
                            logger.exception(
                                "Unhandled exception during WS execute_turn in session %s: %s",
                                session.session_id,
                                exc,
                            )
                            session.state = SessionState.ERROR
                            session.emit_event(
                                SessionEventType.ERROR,
                                step=session.turn_count,
                                payload={"error": f"Internal execution error: {exc}"},
                            )

                    threading.Thread(target=run_ws_turn, daemon=True).start()
                elif action == "abort":
                    session.abort()
                elif action == "approval":
                    session.submit_approval(
                        ApprovalDecision(
                            approved=bool(data.get("approved", True)),
                            reason=data.get("reason"),
                        )
                    )
                elif action == "permission":
                    new_perm = PermissionMode(data.get("mode", "auto"))
                    session.set_permission_mode(new_perm)
                    if new_perm == PermissionMode.MANUAL:
                        session.permission_gate.set_handler(session.wait_for_server_approval)
                    else:
                        session.permission_gate.set_handler(None)
        except WebSocketDisconnect:
            pass
        finally:
            send_task.cancel()
            session.remove_listener(on_event)

    return router
