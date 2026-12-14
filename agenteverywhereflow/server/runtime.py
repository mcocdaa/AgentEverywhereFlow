"""Shared server runtime primitives: thumbnail cache, event bus, target & config helpers."""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi import HTTPException, status

import agenteverywhereflow.config as cfg_mod
from agenteverywhereflow.actions.cdp_backend import CDPActionBackend
from agenteverywhereflow.capturer.base import Rect, TargetInfo, TargetType
from agenteverywhereflow.capturer.selector import resolve_target
from agenteverywhereflow.config import coerce_execution_mode, coerce_permission_mode
from agenteverywhereflow.server.schemas import RegionSpec
from agenteverywhereflow.session.manager import session_manager
from agenteverywhereflow.session.state import SessionEvent, SessionEventType

_THUMBNAIL_CACHE_TTL_SECONDS = 0.5
_THUMBNAIL_CACHE_MAX_ENTRIES = 64


class ThumbnailCache:
    """Thread-safe in-memory TTL cache for target JPEG thumbnails."""

    def __init__(
        self,
        ttl_seconds: float = _THUMBNAIL_CACHE_TTL_SECONDS,
        max_entries: int = _THUMBNAIL_CACHE_MAX_ENTRIES,
    ) -> None:
        self._ttl = ttl_seconds
        self._max_entries = max_entries
        self._lock = threading.Lock()
        self._entries: dict[tuple[str, int, int], tuple[float, bytes]] = {}

    def get(self, key: tuple[str, int, int]) -> bytes | None:
        now = time.monotonic()
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return None
            ts, payload = entry
            if now - ts <= self._ttl:
                return payload
            self._entries.pop(key, None)
            return None

    def set(self, key: tuple[str, int, int], payload: bytes) -> None:
        now = time.monotonic()
        with self._lock:
            if len(self._entries) >= self._max_entries:
                expired = [k for k, (ts, _) in self._entries.items() if now - ts > self._ttl]
                for k in expired:
                    self._entries.pop(k, None)
                if len(self._entries) >= self._max_entries:
                    oldest_key = min(self._entries, key=lambda k: self._entries[k][0])
                    self._entries.pop(oldest_key, None)
            self._entries[key] = (now, payload)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()


class GlobalEventBus:
    """Thread-safe lightweight pub/sub bus powering ``WS /api/v1/events``."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._subscribers: list[
            tuple[asyncio.AbstractEventLoop, asyncio.Queue[dict[str, Any]]]
        ] = []

    def subscribe(
        self,
        loop: asyncio.AbstractEventLoop,
        queue: asyncio.Queue[dict[str, Any]],
    ) -> None:
        with self._lock:
            self._subscribers.append((loop, queue))

    def unsubscribe(self, queue: asyncio.Queue[dict[str, Any]]) -> None:
        with self._lock:
            self._subscribers = [(lp, q) for lp, q in self._subscribers if q is not queue]

    def publish(
        self,
        event_type: str,
        session_id: str | None = None,
        payload: dict[str, Any] | None = None,
    ) -> None:
        message: dict[str, Any] = {
            "event_type": event_type,
            "session_id": session_id,
            "payload": payload or {},
            "timestamp": time.time(),
        }
        with self._lock:
            subs = list(self._subscribers)
        for loop, queue in subs:
            if loop.is_closed():
                continue
            try:
                loop.call_soon_threadsafe(queue.put_nowait, message)
            except RuntimeError:
                pass


@dataclass
class ServerContext:
    """Injected server state and dynamic provider hooks shared across route modules."""

    event_bus: GlobalEventBus
    thumbnail_cache: ThumbnailCache
    get_capturer: Callable[[], Any]
    discover_cdp_targets: Callable[..., list[Any]]
    resolve_cdp_target: Callable[..., Any]
    get_webui_dist_path: Callable[[], Path | None]
    attached_session_ids: set[tuple[str, int]]

    def attach_bus_listener(self, session: Any) -> None:
        key = (session.session_id, id(session))
        if key in self.attached_session_ids:
            return
        self.attached_session_ids.add(key)

        def _on_session_event(ev: SessionEvent) -> None:
            ev_type = str(ev.event_type.value if hasattr(ev.event_type, "value") else ev.event_type)
            if ev_type == SessionEventType.APPROVAL_REQUIRED.value:
                self.event_bus.publish(
                    "approval_required",
                    session_id=session.session_id,
                    payload=ev.payload,
                )
                self.event_bus.publish(
                    "session_state_changed",
                    session_id=session.session_id,
                    payload={"state": session.state.value, "step": ev.step, "trigger": ev_type},
                )
            elif ev_type in (
                SessionEventType.TURN_START.value,
                SessionEventType.APPROVAL_RESOLVED.value,
                SessionEventType.TASK_COMPLETED.value,
                SessionEventType.TURN_FINISHED.value,
                SessionEventType.ABORTED.value,
                SessionEventType.ERROR.value,
            ):
                self.event_bus.publish(
                    "session_state_changed",
                    session_id=session.session_id,
                    payload={"state": session.state.value, "step": ev.step, "trigger": ev_type},
                )

        session.add_listener(_on_session_event)

    def resolve_session(self, session_id: str) -> Any:
        """Retrieve an active session from memory or restore a persisted session from disk."""
        session = session_manager.get_session(session_id)
        if session is None:
            session = session_manager.restore_session(session_id)
            if session:
                session.permission_gate.set_handler(session.wait_for_server_approval)
        if session is not None:
            self.attach_bus_listener(session)
        return session


def serialize_target(t: TargetInfo) -> dict[str, Any]:
    """Serialize a :class:`TargetInfo` into a standard API dict."""
    return {
        "target_id": t.target_id,
        "target_type": t.target_type.value
        if hasattr(t.target_type, "value")
        else str(t.target_type),
        "title": t.title,
        "native_handle": t.native_handle,
        "process_name": t.process_name,
        "pid": t.pid,
        "is_minimized": t.is_minimized,
        "rect": {
            "x": t.rect.x,
            "y": t.rect.y,
            "width": t.rect.width,
            "height": t.rect.height,
        },
    }


def get_masked_config_payload() -> dict[str, Any]:
    """Return masked runtime configuration directly from ``config.get_masked_config``."""
    raw = cfg_mod.get_masked_config(cfg_mod.config)
    return {
        "model_name": str(raw["model_name"]),
        "base_url": str(raw["base_url"]),
        "api_key_set": bool(raw["api_key_set"]),
        "api_key_preview": str(raw["api_key_preview"]),
        "default_mode": str(raw["default_mode"]),
        "default_permission": str(raw["default_permission"]),
        "summon_hotkey": str(raw["summon_hotkey"]),
    }


def apply_config_patch(updates: dict[str, Any]) -> dict[str, Any]:
    """Validate and apply partial configuration updates directly via ``config.update_env_config``."""
    normalized_updates: dict[str, Any] = {}

    for key in ("api_key", "model_name", "base_url", "summon_hotkey"):
        if key in updates and updates[key] is not None:
            normalized_updates[key] = str(updates[key]).strip()

    if "default_mode" in updates and updates["default_mode"] is not None:
        try:
            normalized_updates["default_mode"] = coerce_execution_mode(
                str(updates["default_mode"])
            ).value
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    perm_raw = updates.get("default_permission")
    if perm_raw is None:
        perm_raw = updates.get("default_permission_mode")
    if perm_raw is not None:
        try:
            normalized_updates["default_permission_mode"] = coerce_permission_mode(
                str(perm_raw)
            ).value
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    if normalized_updates:
        cfg_mod.update_env_config(normalized_updates, env_path=cfg_mod.get_global_env_file())

    return get_masked_config_payload()


def parse_region_target_id(target_id: str) -> TargetInfo | None:
    """Parse ``region:x,y,w,h`` into a synthetic :class:`TargetInfo`."""
    if not target_id.lower().startswith("region:"):
        return None
    parts = target_id.split(":", 1)[1].split(",")
    if len(parts) != 4:
        return None
    try:
        x, y, w, h = (int(p.strip()) for p in parts)
    except ValueError:
        return None
    if w <= 0 or h <= 0:
        return None
    return TargetInfo(
        target_id=f"region:{x},{y},{w},{h}",
        target_type=TargetType.REGION,
        title=f"Region ({w}x{h} at {x},{y})",
        process_name="region",
        rect=Rect(x=x, y=y, width=w, height=h),
        native_handle=0,
    )


def resolve_request_targets(
    *,
    target_id: str | None,
    target_ids: list[str] | None,
    region: RegionSpec | None,
    cdp_ws_url: str | None,
    cdp_endpoint: str,
    title: str | None,
    capturer: Any,
    resolve_cdp_fn: Callable[..., Any],
    fallback_targets: list[TargetInfo] | None = None,
) -> tuple[list[TargetInfo], CDPActionBackend | None, list[TargetInfo]]:
    """Resolve CDP, custom region, multi-target, or single OS targets for session bind/rebind."""
    resolved_targets: list[TargetInfo] = []
    all_os_targets: list[TargetInfo] = []

    is_cdp_request = bool(cdp_ws_url) or (
        bool(target_id) and str(target_id).strip().lower().startswith("cdp:")
    )
    if is_cdp_request:
        ws_url = (cdp_ws_url or "").strip()
        cdp_info = None
        if not ws_url and target_id and target_id.strip().lower().startswith("cdp:"):
            cdp_info = resolve_cdp_fn(target_id, endpoint=cdp_endpoint)
            if cdp_info is not None:
                ws_url = cdp_info.ws_url
        if not ws_url:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"No CDP page target matching '{target_id}' found at {cdp_endpoint}.",
            )
        if cdp_info is None:
            raw_id = (
                target_id[4:]
                if target_id and target_id.lower().startswith("cdp:")
                else ws_url.rstrip("/").split("/")[-1]
            )
            cdp_target = TargetInfo(
                target_id=f"cdp:{raw_id}",
                target_type=TargetType.WINDOW,
                title=title or f"CDP Page ({raw_id})",
                process_name="cdp",
                rect=Rect(x=0, y=0, width=1280, height=800),
                native_handle=0,
            )
        else:
            cdp_target = cdp_info.to_target_info()
            if title:
                cdp_target.title = title
        cdp_backend = CDPActionBackend(ws_url=ws_url, target_info=cdp_info)
        return [cdp_target], cdp_backend, all_os_targets

    if region is not None:
        r = region
        region_target = TargetInfo(
            target_id=f"region:{r.x},{r.y},{r.width},{r.height}",
            target_type=TargetType.REGION,
            title=r.title or title or f"Region ({r.width}x{r.height} at {r.x},{r.y})",
            process_name="region",
            rect=Rect(x=r.x, y=r.y, width=r.width, height=r.height),
            native_handle=0,
        )
        return [region_target], None, all_os_targets

    queries: list[str] = []
    if target_id:
        queries.append(target_id)
    if target_ids:
        for q in target_ids:
            if q and q not in queries:
                queries.append(q)

    if not queries:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="One of 'target_id', 'target_ids', 'region', or 'cdp_ws_url' must be provided.",
        )

    fetched_os = False
    seen_ids: set[str] = set()
    for q in queries:
        q_clean = q.strip()
        if q_clean.lower().startswith("region:"):
            reg_t = parse_region_target_id(q_clean)
            if reg_t is None:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Invalid region target query '{q}'.",
                )
            if title and len(queries) == 1:
                reg_t.title = title
            matched = reg_t
        else:
            if not fetched_os:
                all_os_targets = capturer.list_targets()
                fetched_os = True
            matched_opt = resolve_target(all_os_targets, q_clean)
            if matched_opt is None and fallback_targets:
                matched_opt = resolve_target(fallback_targets, q_clean)
            if matched_opt is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"No window or screen matching query '{q}' found.",
                )
            matched = matched_opt
        if matched.target_id not in seen_ids:
            resolved_targets.append(matched)
            seen_ids.add(matched.target_id)

    return resolved_targets, None, all_os_targets
