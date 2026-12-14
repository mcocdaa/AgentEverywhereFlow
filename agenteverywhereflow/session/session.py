"""Interactive ChatSession engine for multi-turn GUI agent dialogues.

Routes every viewport capture and action execution through the unified
:class:`~agenteverywhereflow.actions.backend.ActionBackend` boundary
(:class:`OSGuiBackend` or :class:`CDPActionBackend`).
"""

from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PIL import Image
from pydantic import BaseModel

from agenteverywhereflow.actions.backend import ActionBackend, OSGuiBackend
from agenteverywhereflow.agent.helpers import (
    ThinkStreamRouter,
    clean_conversational_text,
    create_openai_client,
    encode_image_base64,
    extract_codeact_blocks,
    extract_json_block,
    extract_think_and_talk,
    is_conversational_turn,
    prune_visual_history,
)
from agenteverywhereflow.agent.prompts import get_prompt_for_targets
from agenteverywhereflow.capturer import get_capturer
from agenteverywhereflow.capturer.base import BaseCapturer, Rect, TargetInfo, TargetType
from agenteverywhereflow.config import AppConfig, ConfigurationError, ExecutionMode, config
from agenteverywhereflow.engine import allow_all_approver, get_engine
from agenteverywhereflow.security.permission import (
    ApprovalDecision,
    ApprovalRequest,
    PermissionGate,
    PermissionMode,
)
from agenteverywhereflow.session.state import SessionEvent, SessionEventType, SessionState
from agenteverywhereflow.session.storage import TokenUsageStats, session_storage

logger = logging.getLogger(__name__)

# Re-export helper aliases for existing callers/tests
_ThinkStreamRouter = ThinkStreamRouter


class StreamDeltaEvent(SessionEvent):
    """Ephemeral token-level streaming delta event (reasoning_delta / talk_delta)."""

    event_type: str  # type: ignore[assignment]


def _parse_target_type(raw_type: Any) -> TargetType:
    """Safely parse a persisted TargetType string (display, window, or region)."""
    if isinstance(raw_type, TargetType):
        return raw_type
    val = str(raw_type or "window").strip().lower()
    try:
        return TargetType(val)
    except ValueError:
        return TargetType.WINDOW


class TurnResult(BaseModel):
    """Outcome of a single dialogue turn."""

    success: bool
    completed: bool
    response: str
    steps_executed: int
    error: str | None = None


class ChatSession:
    """Stateful multi-turn conversational session bound to designated target window(s) or screen."""

    def __init__(
        self,
        target: TargetInfo | None = None,
        targets: list[TargetInfo] | None = None,
        session_id: str | None = None,
        mode: ExecutionMode = ExecutionMode.MINIMAL_PYTHON,
        permission_mode: PermissionMode = PermissionMode.AUTO,
        app_config: AppConfig | None = None,
        planner_func: Any | None = None,
        approval_timeout: float = 300.0,
        title: str = "",
        cdp_backend: Any | None = None,
        enable_streaming: bool = True,
        capturer: BaseCapturer | None = None,
        persist: bool = True,
        allow_conversational_finish: bool = True,
        focus_before_capture: bool = False,
        save_step_screenshots: bool = False,
    ) -> None:
        self.session_id = session_id or uuid.uuid4().hex[:10]
        if targets:
            self.targets = list(targets)
            self.target = target or self.targets[0]
        elif target:
            self.target = target
            self.targets = [target]
        else:
            raise ValueError("Either target or targets must be specified.")

        self.title = title or (self.target.title if self.target else "")
        self.mode = mode
        self.config = app_config or config
        self.planner_func = planner_func
        self.approval_timeout = approval_timeout
        self.enable_streaming = enable_streaming
        self.persist = persist
        self.allow_conversational_finish = allow_conversational_finish
        self.focus_before_capture = focus_before_capture
        self.save_step_screenshots = save_step_screenshots

        self.cdp_backend: Any | None = cdp_backend
        self._cdp_backends: dict[str, Any] = {}
        self._custom_backends: dict[str, ActionBackend] = {}
        if cdp_backend is not None:
            self._cdp_backends[self.target.target_id] = cdp_backend
            self._custom_backends[self.target.target_id] = cdp_backend

        self.capturer: BaseCapturer = capturer or get_capturer()
        self.engine = get_engine(mode, approver=allow_all_approver)
        self.permission_gate = PermissionGate(mode=permission_mode)

        self.state = SessionState.IDLE
        self.turn_count = 0
        self.total_steps = 0
        self.created_at = time.time()
        self.token_usage = TokenUsageStats()

        self.messages: list[dict[str, Any]] = []
        self.recorded_steps: list[dict[str, Any]] = []
        self.events: list[SessionEvent] = []
        self._init_system_prompt()

        self.pending_approval: ApprovalRequest | None = None
        self._approval_event = threading.Event()
        self._approval_decision: ApprovalDecision | None = None
        self._approval_lock = threading.Lock()
        self._turn_lock = threading.Lock()
        self._abort_requested = threading.Event()

        self.listeners: list[Callable[[SessionEvent], None]] = []
        self._client: Any = None

    def _init_system_prompt(self) -> None:
        """Initialize or refresh system prompt based on active target(s) and execution mode."""
        is_minimal = self.mode == ExecutionMode.MINIMAL_PYTHON
        base_prompt = get_prompt_for_targets(
            self.targets, active_target=self.target, is_minimal_mode=is_minimal
        )
        dialogue_instruction = (
            "\nInteractive Dialogue Mode Active:\n"
            "- You are participating in a multi-turn conversation with the operator.\n"
            "- Focus solely on executing the user's latest instruction.\n"
            "- TASK_COMPLETED is the terminal signal: emit 'TASK_COMPLETED: <summary_or_answer>' ONLY when the entire user instruction has been 100% fulfilled.\n"
            "- Never emit TASK_COMPLETED during intermediate action steps or if you still need to observe the UI response.\n"
        )
        sys_content = (
            base_prompt + dialogue_instruction if self.allow_conversational_finish else base_prompt
        )
        if not self.messages:
            self.messages.append({"role": "system", "content": sys_content})
        else:
            self.messages[0] = {"role": "system", "content": sys_content}

    @property
    def client(self) -> Any:
        """Lazily initialize OpenAI-compatible client."""
        if self._client is None:
            self._client = create_openai_client(self.config)
        return self._client

    def add_listener(self, listener: Callable[[SessionEvent], None]) -> None:
        """Register an event listener for session notifications."""
        self.listeners.append(listener)

    def remove_listener(self, listener: Callable[[SessionEvent], None]) -> None:
        """Remove a previously registered event listener."""
        if listener in self.listeners:
            self.listeners.remove(listener)

    def emit_event(
        self,
        event_type: SessionEventType,
        step: int = 0,
        payload: dict[str, Any] | None = None,
    ) -> None:
        """Broadcast session lifecycle event to all subscribed listeners."""
        event = SessionEvent(
            session_id=self.session_id,
            event_type=event_type,
            step=step,
            payload=payload or {},
        )
        self.events.append(event)
        for listener in list(self.listeners):
            try:
                listener(event)
            except Exception as exc:
                logger.warning("Error notifying session listener: %s", exc)

    def emit_stream_delta(
        self,
        delta_type: str,
        step: int,
        delta: str,
    ) -> None:
        """Broadcast an ephemeral token-level streaming delta to active listeners."""
        if not delta:
            return
        payload: dict[str, Any] = {
            "delta": delta,
            "content": delta,
            "text": delta,
        }
        if delta_type == "reasoning_delta":
            payload["thinking"] = delta
        event = StreamDeltaEvent(
            session_id=self.session_id,
            event_type=delta_type,
            step=step,
            payload=payload,
        )
        for listener in list(self.listeners):
            try:
                listener(event)
            except Exception as exc:
                logger.warning("Error notifying session stream listener: %s", exc)

    def set_backend(self, backend: ActionBackend | None, target_id: str | None = None) -> None:
        """Bind or clear a custom :class:`ActionBackend` for a target in this session."""
        tid = target_id or self.target.target_id
        if backend is None:
            self._custom_backends.pop(tid, None)
        else:
            self._custom_backends[tid] = backend

    def set_cdp_backend(self, backend: Any | None, target_id: str | None = None) -> None:
        """Bind or clear a headless CDPActionBackend for this session or a specific target."""
        tid = target_id or self.target.target_id
        self.set_backend(backend, target_id=tid)
        if backend is None:
            self._cdp_backends.pop(tid, None)
            if tid == self.target.target_id:
                self.cdp_backend = None
        else:
            self._cdp_backends[tid] = backend
            if tid == self.target.target_id or self.cdp_backend is None:
                self.cdp_backend = backend

    def _get_cdp_backend(self, target: TargetInfo | None = None) -> Any | None:
        """Resolve an attached CDPActionBackend for the given target, if any."""
        tgt = target or self.target
        if tgt.target_id in self._cdp_backends:
            return self._cdp_backends[tgt.target_id]
        if self.cdp_backend is not None and (
            tgt.target_id.startswith("cdp:") or tgt.target_id == self.target.target_id
        ):
            return self.cdp_backend
        return None

    def _resolve_backend(
        self,
        target: TargetInfo,
        image_sizes: dict[str, tuple[int, int]] | None = None,
    ) -> ActionBackend:
        """Resolve the single :class:`ActionBackend` bound to ``target``."""
        custom = self._custom_backends.get(target.target_id)
        if custom is not None:
            return custom
        cdp = self._get_cdp_backend(target)
        if cdp is not None:
            return cdp  # type: ignore[no-any-return]
        img_size = image_sizes.get(target.target_id) if image_sizes else None
        return OSGuiBackend(
            target=target,
            capturer=self.capturer,
            image_size=img_size,
        )

    def _capture_target(self, target: TargetInfo) -> Image.Image:
        """Capture a target frame exclusively through its resolved :class:`ActionBackend`."""
        backend = self._resolve_backend(target)
        if self.focus_before_capture:
            focus_fn = getattr(backend, "focus", None)
            if callable(focus_fn):
                focus_fn()
        img = backend.capture()
        if img.width > 0 and img.height > 0:
            target.last_capture_size = (img.width, img.height)
            if self._get_cdp_backend(target) is not None and (
                target.rect.width != img.width or target.rect.height != img.height
            ):
                target.rect = Rect(x=0, y=0, width=img.width, height=img.height)
        return img

    def _record_usage(self, usage: Any) -> None:
        """Accumulate prompt, completion, and KV cache hit token metrics."""
        if not usage:
            return
        p_tok = getattr(usage, "prompt_tokens", 0) or 0
        c_tok = getattr(usage, "completion_tokens", 0) or 0
        cached_tok = getattr(usage, "prompt_cache_hit_tokens", 0) or 0
        if not cached_tok:
            ptd = getattr(usage, "prompt_tokens_details", None)
            if ptd:
                cached_tok = getattr(ptd, "cached_tokens", 0) or 0

        self.token_usage.prompt_tokens += int(p_tok)
        self.token_usage.completion_tokens += int(c_tok)
        self.token_usage.total_tokens += int(p_tok) + int(c_tok)
        self.token_usage.cached_prompt_tokens += int(cached_tok)

    def _invoke_vlm(self, step: int) -> tuple[str, str]:
        """Call the configured Vision-LLM with token-level streaming and graceful fallback."""
        if not self.enable_streaming:
            non_stream_resp = self.client.chat.completions.create(
                model=self.config.model_name,
                messages=self.messages,  # type: ignore[arg-type]
                temperature=0.2,
            )
            return self._extract_non_streaming_response(non_stream_resp)

        response: Any = None
        try:
            response = self.client.chat.completions.create(
                model=self.config.model_name,
                messages=self.messages,  # type: ignore[arg-type]
                temperature=0.2,
                stream=True,
                stream_options={"include_usage": True},
            )
        except Exception as exc:
            err_lower = str(exc).lower()
            if isinstance(exc, TypeError) or "stream_options" in err_lower:
                try:
                    response = self.client.chat.completions.create(
                        model=self.config.model_name,
                        messages=self.messages,  # type: ignore[arg-type]
                        temperature=0.2,
                        stream=True,
                    )
                except Exception as exc2:
                    if isinstance(exc2, TypeError) or "stream" in str(exc2).lower():
                        response = self.client.chat.completions.create(
                            model=self.config.model_name,
                            messages=self.messages,  # type: ignore[arg-type]
                            temperature=0.2,
                        )
                    else:
                        raise
            elif "stream" in err_lower:
                response = self.client.chat.completions.create(
                    model=self.config.model_name,
                    messages=self.messages,  # type: ignore[arg-type]
                    temperature=0.2,
                )
            else:
                raise

        choices_attr = getattr(response, "choices", None)
        if isinstance(choices_attr, (list, tuple)) and len(choices_attr) > 0:
            return self._extract_non_streaming_response(response)

        if not hasattr(response, "__iter__"):
            fallback_resp = self.client.chat.completions.create(
                model=self.config.model_name,
                messages=self.messages,  # type: ignore[arg-type]
                temperature=0.2,
            )
            return self._extract_non_streaming_response(fallback_resp)

        content_parts: list[str] = []
        raw_thinking_parts: list[str] = []
        router = ThinkStreamRouter()

        for chunk in response:
            if self._abort_requested.is_set():
                break
            chunk_usage = getattr(chunk, "usage", None)
            if chunk_usage is not None:
                self._record_usage(chunk_usage)

            chunk_choices = getattr(chunk, "choices", None)
            if not chunk_choices:
                continue
            delta = getattr(chunk_choices[0], "delta", None)
            if delta is None:
                continue

            r_piece = getattr(delta, "reasoning_content", None) or getattr(delta, "reasoning", None)
            if isinstance(r_piece, str) and r_piece:
                raw_thinking_parts.append(r_piece)
                self.emit_stream_delta("reasoning_delta", step=step, delta=r_piece)

            c_piece = getattr(delta, "content", None)
            if isinstance(c_piece, str) and c_piece:
                content_parts.append(c_piece)
                for delta_type, part in router.feed(c_piece):
                    self.emit_stream_delta(delta_type, step=step, delta=part)

        for delta_type, part in router.flush():
            self.emit_stream_delta(delta_type, step=step, delta=part)

        return "".join(content_parts), "".join(raw_thinking_parts)

    def _extract_non_streaming_response(self, response: Any) -> tuple[str, str]:
        """Extract assistant text, structured reasoning, and usage from a standard completion."""
        choice = response.choices[0]
        assistant_text = choice.message.content or ""
        raw_thinking = (
            getattr(choice.message, "reasoning_content", None)
            or getattr(choice.message, "reasoning", None)
            or ""
        )
        self._record_usage(getattr(response, "usage", None))
        return assistant_text, str(raw_thinking)

    def set_permission_mode(self, mode: PermissionMode) -> None:
        """Update permission mode (auto or manual) dynamically."""
        self.permission_gate.mode = mode

    def add_target(self, new_target: TargetInfo) -> None:
        """Add a new target window or display to the multi-window session pool."""
        for t in self.targets:
            if t.target_id == new_target.target_id:
                return
        self.targets.append(new_target)
        self._init_system_prompt()
        self.messages.append(
            {
                "role": "user",
                "content": [
                    {
                        "type": "text",
                        "text": f"[Target Added] Added target to multi-window session: '{new_target.title}' (ID: {new_target.target_id})",
                    }
                ],
            }
        )

    def remove_target(self, target_id_or_title: str) -> bool:
        """Remove a target from the session pool."""
        query = target_id_or_title.strip().lower()
        found = None
        for t in self.targets:
            if query == t.target_id.lower() or query in t.title.lower():
                found = t
                break
        if not found or len(self.targets) <= 1:
            return False
        self.targets.remove(found)
        self._custom_backends.pop(found.target_id, None)
        self._cdp_backends.pop(found.target_id, None)
        if self.target.target_id == found.target_id:
            self.target = self.targets[0]
        self._init_system_prompt()
        return True

    def _close_cdp_backends(self, *, exclude: Any | None = None) -> None:
        """Close tracked CDP backends cleanly, ignoring shutdown errors."""
        seen_ids: set[int] = set()
        candidates: list[Any] = list(self._cdp_backends.values())
        if self.cdp_backend is not None:
            candidates.append(self.cdp_backend)
        for backend in candidates:
            if backend is None or backend is exclude:
                continue
            bid = id(backend)
            if bid in seen_ids:
                continue
            seen_ids.add(bid)
            close_fn = getattr(backend, "close", None)
            if callable(close_fn):
                try:
                    close_fn()
                except Exception:
                    pass

    def rebind_targets(
        self,
        new_targets: list[TargetInfo],
        active_target: TargetInfo | None = None,
        *,
        replace_pool: bool = True,
        cdp_backend: Any | None = None,
    ) -> TargetInfo:
        """Rebind the session to new target(s) while preserving full conversation context."""
        if not new_targets:
            raise ValueError("new_targets must contain at least one TargetInfo.")

        deduped: list[TargetInfo] = []
        seen_ids: set[str] = set()
        for tgt in new_targets:
            if tgt.target_id not in seen_ids:
                deduped.append(tgt)
                seen_ids.add(tgt.target_id)

        chosen = active_target or deduped[0]

        if replace_pool:
            self.targets = list(deduped)
            if not any(t.target_id == chosen.target_id for t in self.targets):
                self.targets.insert(0, chosen)
        else:
            for tgt in deduped:
                replaced = False
                for idx, existing in enumerate(self.targets):
                    if existing.target_id == tgt.target_id:
                        self.targets[idx] = tgt
                        replaced = True
                        break
                if not replaced:
                    self.targets.append(tgt)
            if not any(t.target_id == chosen.target_id for t in self.targets):
                self.targets.append(chosen)

        self.target = chosen

        if cdp_backend is not None:
            if replace_pool:
                self._close_cdp_backends(exclude=cdp_backend)
                self._cdp_backends.clear()
                self._custom_backends.clear()
            else:
                prev = self._cdp_backends.get(self.target.target_id)
                if prev is not None and prev is not cdp_backend:
                    close_fn = getattr(prev, "close", None)
                    if callable(close_fn):
                        try:
                            close_fn()
                        except Exception:
                            pass
            self._cdp_backends[self.target.target_id] = cdp_backend
            self._custom_backends[self.target.target_id] = cdp_backend
            self.cdp_backend = cdp_backend
        elif replace_pool or self.target.target_id not in self._cdp_backends:
            self._close_cdp_backends()
            self.cdp_backend = None
            self._cdp_backends.clear()
            if replace_pool:
                self._custom_backends.clear()
        else:
            self.cdp_backend = self._cdp_backends[self.target.target_id]

        self._init_system_prompt()
        target_type_val = (
            self.target.target_type.value
            if hasattr(self.target.target_type, "value")
            else str(self.target.target_type)
        )
        self.messages.append(
            {
                "role": "user",
                "content": [
                    {
                        "type": "text",
                        "text": (
                            f"[Target Switch] Active viewport switched to '{self.target.title}' "
                            f"(type={target_type_val}, id={self.target.target_id}, "
                            f"{self.target.rect.width}x{self.target.rect.height}). "
                            "Previous conversation context is preserved."
                        ),
                    }
                ],
            }
        )
        self._save_if_enabled()
        return self.target

    def switch_target(
        self,
        target_or_query: TargetInfo | str,
        *,
        replace_pool: bool = False,
    ) -> TargetInfo:
        """Dynamically switch current active target window or display."""
        if isinstance(target_or_query, TargetInfo):
            new_target: TargetInfo = target_or_query
            if replace_pool:
                return self.rebind_targets(
                    [new_target], active_target=new_target, replace_pool=True
                )
            if not any(t.target_id == new_target.target_id for t in self.targets):
                self.targets.append(new_target)
        else:
            query = str(target_or_query).strip().lower()
            found_target: TargetInfo | None = None
            for t in self.targets:
                if (
                    query == t.target_id.lower()
                    or query in t.title.lower()
                    or query in (t.process_name or "").lower()
                ):
                    found_target = t
                    break
            if not found_target:
                all_os = self.capturer.list_targets()
                for t in all_os:
                    if (
                        query == t.target_id.lower()
                        or query in t.title.lower()
                        or query in (t.process_name or "").lower()
                    ):
                        found_target = t
                        if not replace_pool:
                            self.targets.append(t)
                        break
            if not found_target:
                return self.target
            new_target = found_target
            if replace_pool:
                return self.rebind_targets(
                    [new_target], active_target=new_target, replace_pool=True
                )

        self.target = new_target
        self._init_system_prompt()
        self.messages.append(
            {
                "role": "user",
                "content": [
                    {
                        "type": "text",
                        "text": f"[Target Switch] Current active target has been switched to: '{new_target.title}' (ID: {new_target.target_id})",
                    }
                ],
            }
        )
        return self.target

    def _on_engine_switch_target(self, tgt: TargetInfo) -> None:
        """Engine callback when agent code calls switch_to()."""
        if self.target.target_id != tgt.target_id:
            self.target = tgt
            if not any(t.target_id == tgt.target_id for t in self.targets):
                self.targets.append(tgt)
            self._init_system_prompt()

    def reset_history(self) -> None:
        """Reset conversation context while retaining system prompt and current target."""
        self.messages.clear()
        self.recorded_steps.clear()
        self.events.clear()
        self._init_system_prompt()
        self.state = SessionState.IDLE
        self.turn_count = 0
        self.total_steps = 0

    def capture_frame(self) -> Image.Image:
        """Capture live viewport frame of the target without altering window focus."""
        return self._capture_target(self.target)

    def _encode_image(self, img: Image.Image) -> str:
        """Encode PIL Image to base64 JPEG."""
        return encode_image_base64(img)

    def _prune_visual_history(self, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Keep only the most recent N screenshots across conversational turns."""
        return prune_visual_history(messages, keep_n=self.config.max_visual_history_images)

    def freeze_completed_turn(self) -> None:
        """Freeze and compact screenshots of completed turns into immutable text markers."""
        for i in range(len(self.messages)):
            content = self.messages[i].get("content")
            if isinstance(content, list):
                new_content = []
                has_img = False
                for part in content:
                    if isinstance(part, dict) and part.get("type") == "image_url":
                        has_img = True
                        new_content.append(
                            {
                                "type": "text",
                                "text": "[Historical viewport observation screenshot frozen in KV cache]",
                            }
                        )
                    else:
                        new_content.append(part)
                if has_img:
                    self.messages[i]["content"] = new_content

    def _save_if_enabled(self) -> None:
        if self.persist:
            self.save()

    def save(self) -> Path:
        """Persist current session metadata and trajectory to disk."""
        return session_storage.save_session(
            session_id=self.session_id,
            target=self.target,
            targets=self.targets,
            mode=self.mode,
            permission_mode=self.permission_gate.mode,
            state=self.state.value,
            turn_count=self.turn_count,
            total_steps=self.total_steps,
            messages=self.messages,
            token_usage=self.token_usage,
            created_at=self.created_at,
            recorded_steps=self.recorded_steps,
            title=self.title,
            events=[e.model_dump() for e in self.events],
        )

    @classmethod
    def restore(cls, session_id: str, app_config: AppConfig | None = None) -> ChatSession | None:
        """Restore a previously saved session from disk storage."""
        meta = session_storage.load_metadata(session_id)
        if not meta:
            return None
        raw_messages = session_storage.load_messages(session_id)

        targets_list: list[TargetInfo] = []
        if getattr(meta, "targets", None):
            for t_dict in meta.targets:
                r_dict = t_dict.get("target_rect") or t_dict.get("rect") or {}
                rect = Rect(
                    x=r_dict.get("x", 0),
                    y=r_dict.get("y", 0),
                    width=r_dict.get("width", 800),
                    height=r_dict.get("height", 600),
                )
                targets_list.append(
                    TargetInfo(
                        target_id=t_dict.get("target_id", ""),
                        target_type=_parse_target_type(t_dict.get("target_type", "window")),
                        title=t_dict.get("title", ""),
                        process_name=t_dict.get("process_name", ""),
                        rect=rect,
                        native_handle=t_dict.get("native_handle", 0),
                    )
                )

        if not targets_list:
            rect = Rect(
                x=meta.target_rect.get("x", 0),
                y=meta.target_rect.get("y", 0),
                width=meta.target_rect.get("width", 800),
                height=meta.target_rect.get("height", 600),
            )
            target = TargetInfo(
                target_id=meta.target_id,
                target_type=_parse_target_type(meta.target_type),
                title=meta.target_title,
                process_name=meta.process_name,
                rect=rect,
                native_handle=meta.native_handle,
            )
            targets_list = [target]

        active_target = next(
            (t for t in targets_list if t.target_id == meta.target_id),
            targets_list[0],
        )

        session = cls(
            target=active_target,
            targets=targets_list,
            session_id=meta.session_id,
            mode=ExecutionMode(meta.mode),
            permission_mode=PermissionMode(meta.permission_mode),
            app_config=app_config,
        )
        session.turn_count = meta.turn_count
        session.total_steps = meta.total_steps
        session.token_usage = meta.token_usage
        session.created_at = meta.created_at
        session.state = SessionState(meta.state)
        session.title = getattr(meta, "title", "") or meta.target_title
        if raw_messages:
            session.messages = raw_messages
        session.recorded_steps = session_storage.load_recorded_steps(session_id)
        raw_events = session_storage.load_events(session_id)
        if raw_events:
            session.events = [SessionEvent.model_validate(e) for e in raw_events]
        return session

    def wait_for_server_approval(self, request: ApprovalRequest) -> ApprovalDecision:
        """Block and wait for external approval via submit_approval() or timeout."""
        with self._approval_lock:
            self.pending_approval = request
            self._approval_decision = None
            self._approval_event.clear()
            self.state = SessionState.WAITING_APPROVAL

        self.emit_event(
            SessionEventType.APPROVAL_REQUIRED,
            step=request.step,
            payload=request.model_dump(),
        )

        ok = self._approval_event.wait(timeout=self.approval_timeout)
        with self._approval_lock:
            self.state = SessionState.RUNNING
            self.pending_approval = None
            if not ok or self._approval_decision is None:
                decision = ApprovalDecision(
                    approved=False,
                    reason=f"Approval request timed out after {self.approval_timeout}s.",
                )
            else:
                decision = self._approval_decision

        self.emit_event(
            SessionEventType.APPROVAL_RESOLVED,
            step=request.step,
            payload=decision.model_dump(),
        )
        return decision

    def submit_approval(self, decision: ApprovalDecision) -> bool:
        """Resolve a pending approval request (called by API or external controller)."""
        with self._approval_lock:
            if self.pending_approval is None:
                return False
            self._approval_decision = decision
            self._approval_event.set()
            return True

    def abort(self) -> bool:
        """Signal the running turn to immediately abort execution."""
        self._abort_requested.set()
        with self._approval_lock:
            if self.pending_approval is not None:
                self._approval_decision = ApprovalDecision(
                    approved=False, reason="Aborted by operator"
                )
                self._approval_event.set()
        return True

    def _aborted_result(self, turn_steps: int) -> TurnResult:
        self.state = SessionState.IDLE
        self.emit_event(
            SessionEventType.ABORTED,
            step=turn_steps,
            payload={"message": "Execution aborted by operator."},
        )
        return TurnResult(
            success=False,
            completed=False,
            response="Execution aborted by operator.",
            steps_executed=turn_steps,
            error="Execution aborted by operator.",
        )

    def _build_observation(
        self, turn_steps: int
    ) -> tuple[dict[str, Any], dict[str, tuple[int, int]], int, int]:
        """Capture screenshot(s) via ActionBackend and construct the VLM observation message."""
        captured_image_sizes: dict[str, tuple[int, int]] = {}
        if len(self.targets) <= 1:
            img = self._capture_target(self.target)
            img_b64 = self._encode_image(img)
            if img.width > 0 and img.height > 0:
                captured_image_sizes[self.target.target_id] = (img.width, img.height)
            if self.save_step_screenshots:
                try:
                    self.config.screenshot_dir.mkdir(parents=True, exist_ok=True)
                    img.save(self.config.screenshot_dir / f"step_{turn_steps}.png")
                except Exception:
                    pass
            step_message = {
                "role": "user",
                "content": [
                    {
                        "type": "text",
                        "text": f"Current screenshot of {self.target.title} ({img.width}x{img.height}). What is your next action?",
                    },
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/jpeg;base64,{img_b64}"},
                    },
                ],
            }
            return step_message, captured_image_sizes, img.width, img.height

        obs_content: list[dict[str, Any]] = []
        last_img: Image.Image | None = None
        for t in self.targets:
            is_active = t.target_id == self.target.target_id
            active_tag = " [ACTIVE FOCUS]" if is_active else ""
            try:
                t_img = self._capture_target(t)
                last_img = t_img
                if t_img.width > 0 and t_img.height > 0:
                    captured_image_sizes[t.target_id] = (t_img.width, t_img.height)
                t_b64 = self._encode_image(t_img)
                obs_content.append(
                    {
                        "type": "text",
                        "text": f"Screenshot of target '{t.title}' (ID: {t.target_id}, Resolution: {t_img.width}x{t_img.height}){active_tag}:",
                    }
                )
                obs_content.append(
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/jpeg;base64,{t_b64}"},
                    }
                )
            except Exception as exc:
                obs_content.append(
                    {
                        "type": "text",
                        "text": f"[Failed to capture target '{t.title}': {exc}]",
                    }
                )
        obs_content.append(
            {
                "type": "text",
                "text": f"Active target is '{self.target.title}' (ID: {self.target.target_id}). What is your next action?",
            }
        )
        obs_width = last_img.width if last_img else self.target.rect.width
        obs_height = last_img.height if last_img else self.target.rect.height
        return {"role": "user", "content": obs_content}, captured_image_sizes, obs_width, obs_height

    def execute_turn(
        self,
        user_instruction: str,
        max_steps: int | None = None,
    ) -> TurnResult:
        """Execute a conversational dialogue turn against the target."""
        with self._turn_lock:
            return self._execute_turn_locked(user_instruction, max_steps=max_steps)

    def _execute_turn_locked(
        self,
        user_instruction: str,
        max_steps: int | None = None,
    ) -> TurnResult:
        self._abort_requested.clear()
        effective_max_steps = max_steps if max_steps is not None else self.config.max_steps
        self.turn_count += 1
        self.state = SessionState.RUNNING
        logger.info(
            "Session %s (target='%s' [%s], %dx%d) starting turn %d: %s",
            self.session_id,
            self.target.title,
            self.target.target_id,
            self.target.rect.width,
            self.target.rect.height,
            self.turn_count,
            user_instruction,
        )
        self.emit_event(
            SessionEventType.TURN_START,
            payload={
                "turn": self.turn_count,
                "instruction": user_instruction,
                "target_title": self.target.title,
                "target_id": self.target.target_id,
            },
        )

        self.messages.append(
            {
                "role": "user",
                "content": [{"type": "text", "text": f"User instruction: {user_instruction}"}],
            }
        )

        is_minimal = self.mode == ExecutionMode.MINIMAL_PYTHON
        turn_steps = 0

        while turn_steps < effective_max_steps:
            if self._abort_requested.is_set():
                return self._aborted_result(turn_steps)

            turn_steps += 1
            self.total_steps += 1

            self.emit_event(
                SessionEventType.STEP_FINISHED,
                step=turn_steps,
                payload={"status": "step_start", "total_steps": self.total_steps},
            )

            try:
                step_message, captured_image_sizes, obs_width, obs_height = self._build_observation(
                    turn_steps
                )
            except Exception as exc:
                err_msg = f"Failed to capture target viewport: {exc}"
                self.state = SessionState.ERROR
                self.emit_event(SessionEventType.ERROR, step=turn_steps, payload={"error": err_msg})
                return TurnResult(
                    success=False,
                    completed=False,
                    response="",
                    steps_executed=turn_steps,
                    error=err_msg,
                )

            self.messages.append(step_message)
            self.messages = self._prune_visual_history(self.messages)

            self.emit_event(
                SessionEventType.OBSERVE,
                step=turn_steps,
                payload={"width": obs_width, "height": obs_height},
            )

            raw_thinking = ""
            if self.planner_func:
                try:
                    assistant_text = self.planner_func(self.messages, self.target, turn_steps)
                except ConfigurationError:
                    raise
                except Exception as exc:
                    err_msg = f"Planner Error: {exc}"
                    self.state = SessionState.ERROR
                    return TurnResult(
                        success=False,
                        completed=False,
                        response="",
                        steps_executed=turn_steps,
                        error=err_msg,
                    )
            else:
                try:
                    assistant_text, raw_thinking = self._invoke_vlm(step=turn_steps)
                except ConfigurationError:
                    raise
                except Exception as exc:
                    err_msg = f"LLM API Error: {exc}"
                    self.state = SessionState.ERROR
                    self.emit_event(
                        SessionEventType.ERROR, step=turn_steps, payload={"error": err_msg}
                    )
                    return TurnResult(
                        success=False,
                        completed=False,
                        response="",
                        steps_executed=turn_steps,
                        error=err_msg,
                    )

            thinking_text, talk_text = extract_think_and_talk(
                assistant_text=assistant_text,
                raw_thinking=raw_thinking,
            )

            self.messages.append({"role": "assistant", "content": assistant_text})

            if thinking_text:
                self.emit_event(
                    SessionEventType.REASONING,
                    step=turn_steps,
                    payload={"thinking": thinking_text, "content": thinking_text},
                )

            has_task_completed = "TASK_COMPLETED" in assistant_text
            if talk_text and not has_task_completed:
                clean_talk = clean_conversational_text(talk_text)
                self.emit_event(
                    SessionEventType.MESSAGE,
                    step=turn_steps,
                    payload={"text": clean_talk, "content": clean_talk},
                )

            executed_action = False
            action_success = False

            def _step_backend_resolver(
                tgt: TargetInfo,
                _sizes: dict[str, tuple[int, int]] = captured_image_sizes,
            ) -> ActionBackend:
                return self._resolve_backend(tgt, image_sizes=_sizes)

            if is_minimal:
                code_to_exec = extract_codeact_blocks(assistant_text)
                if code_to_exec:
                    self.emit_event(
                        SessionEventType.ACTION_PROPOSED,
                        step=turn_steps,
                        payload={"type": "codeact", "code": code_to_exec},
                    )
                    req = ApprovalRequest(
                        session_id=self.session_id,
                        step=turn_steps,
                        action_type="codeact",
                        description=f"Execute Python CodeAct block on target '{self.target.title}'",
                        code_snippet=code_to_exec,
                    )
                    decision = self.permission_gate.request_approval(req)
                    if not decision.approved:
                        rej_feedback = (
                            f"Action execution REJECTED by operator: {decision.reason or 'User denied permission'}. "
                            "Please acknowledge this rejection and choose an alternative action or explain your plan."
                        )
                        self.messages.append(
                            {"role": "user", "content": [{"type": "text", "text": rej_feedback}]}
                        )
                        self.emit_event(
                            SessionEventType.ACTION_EXECUTED,
                            step=turn_steps,
                            payload={
                                "approved": False,
                                "rejected": True,
                                "reason": decision.reason,
                            },
                        )
                        continue

                    result = self.engine.execute(
                        code_to_exec,
                        self.target,
                        targets=self.targets,
                        on_switch_target=self._on_engine_switch_target,
                        image_sizes=captured_image_sizes,
                        backend_resolver=_step_backend_resolver,
                    )
                    executed_action = True
                    action_success = result.success
                    if result.success:
                        self.recorded_steps.append(
                            {
                                "turn": self.turn_count,
                                "step": turn_steps,
                                "total_step": self.total_steps,
                                "mode": "minimal",
                                "code": code_to_exec,
                                "target_id": self.target.target_id,
                                "target_title": self.target.title,
                            }
                        )

                    self.emit_event(
                        SessionEventType.ACTION_EXECUTED,
                        step=turn_steps,
                        payload={
                            "type": "codeact",
                            "success": result.success,
                            "output": result.output,
                            "error": result.error,
                            "tool_calls": result.data.get("tool_calls", []),
                        },
                    )

                    if self._abort_requested.is_set():
                        return self._aborted_result(turn_steps)

                    feedback = (
                        f"Action execution result: success={result.success}\n"
                        f"Output: {result.output.strip() or 'None'}\n"
                        f"Error: {result.error or 'None'}"
                    )
                    self.messages.append(
                        {"role": "user", "content": [{"type": "text", "text": feedback}]}
                    )
            else:
                payload_data = extract_json_block(assistant_text)
                if payload_data:
                    action_name = str(payload_data.get("action", ""))
                    if action_name == "finish":
                        msg = str(payload_data.get("message", "Task finished."))
                        self.state = SessionState.WAITING_INPUT
                        self.freeze_completed_turn()
                        self.emit_event(
                            SessionEventType.TASK_COMPLETED,
                            step=turn_steps,
                            payload={"summary": msg},
                        )
                        self.emit_event(
                            SessionEventType.TURN_FINISHED,
                            step=turn_steps,
                            payload={"status": "completed", "conversational": False},
                        )
                        self._save_if_enabled()
                        return TurnResult(
                            success=True,
                            completed=True,
                            response=msg,
                            steps_executed=turn_steps,
                        )

                    self.emit_event(
                        SessionEventType.ACTION_PROPOSED,
                        step=turn_steps,
                        payload={"type": "guarded", "payload": payload_data},
                    )
                    req = ApprovalRequest(
                        session_id=self.session_id,
                        step=turn_steps,
                        action_type=action_name or "guarded",
                        details=payload_data,
                        description=f"Execute guarded action '{action_name}' on '{self.target.title}'",
                        code_snippet=json.dumps(payload_data, indent=2, ensure_ascii=False),
                    )
                    decision = self.permission_gate.request_approval(req)
                    if not decision.approved:
                        rej_feedback = (
                            f"Action execution REJECTED by operator: {decision.reason or 'User denied permission'}. "
                            "Please provide an alternative action."
                        )
                        self.messages.append(
                            {"role": "user", "content": [{"type": "text", "text": rej_feedback}]}
                        )
                        self.emit_event(
                            SessionEventType.ACTION_EXECUTED,
                            step=turn_steps,
                            payload={
                                "approved": False,
                                "rejected": True,
                                "reason": decision.reason,
                            },
                        )
                        continue

                    result = self.engine.execute(
                        payload_data,
                        self.target,
                        targets=self.targets,
                        on_switch_target=self._on_engine_switch_target,
                        image_sizes=captured_image_sizes,
                        backend_resolver=_step_backend_resolver,
                        approver=allow_all_approver,
                    )
                    executed_action = True
                    action_success = result.success
                    if result.success:
                        self.recorded_steps.append(
                            {
                                "turn": self.turn_count,
                                "step": turn_steps,
                                "total_step": self.total_steps,
                                "mode": "guarded",
                                "action": payload_data,
                                "target_id": self.target.target_id,
                                "target_title": self.target.title,
                            }
                        )

                    self.emit_event(
                        SessionEventType.ACTION_EXECUTED,
                        step=turn_steps,
                        payload={
                            "type": "guarded",
                            "success": result.success,
                            "output": result.output,
                            "error": result.error,
                        },
                    )

                    if self._abort_requested.is_set():
                        return self._aborted_result(turn_steps)

                    feedback = (
                        f"Action execution result: success={result.success}\n"
                        f"Output: {result.output.strip() or 'None'}\n"
                        f"Error: {result.error or 'None'}"
                    )
                    self.messages.append(
                        {"role": "user", "content": [{"type": "text", "text": feedback}]}
                    )

            if has_task_completed:
                if not executed_action or action_success:
                    raw_summary = assistant_text.split("TASK_COMPLETED")[-1].strip(": \n")
                    summary = (
                        clean_conversational_text(raw_summary)
                        if not executed_action
                        else raw_summary
                    )
                    final_resp = summary or talk_text or "Instruction completed."
                    is_conv = is_conversational_turn(executed_action, final_resp)

                    self.state = SessionState.WAITING_INPUT
                    self.freeze_completed_turn()

                    if is_conv:
                        self.emit_event(
                            SessionEventType.MESSAGE,
                            step=turn_steps,
                            payload={"text": final_resp, "content": final_resp},
                        )

                    self.emit_event(
                        SessionEventType.TASK_COMPLETED,
                        step=turn_steps,
                        payload={"summary": final_resp, "conversational": is_conv},
                    )
                    self.emit_event(
                        SessionEventType.TURN_FINISHED,
                        step=turn_steps,
                        payload={"status": "completed", "conversational": is_conv},
                    )
                    self._save_if_enabled()
                    return TurnResult(
                        success=True,
                        completed=True,
                        response=final_resp,
                        steps_executed=turn_steps,
                    )

            if not executed_action and not has_task_completed:
                if self.allow_conversational_finish and talk_text:
                    clean_talk = clean_conversational_text(talk_text)
                    self.state = SessionState.WAITING_INPUT
                    self.freeze_completed_turn()
                    self.emit_event(
                        SessionEventType.TASK_COMPLETED,
                        step=turn_steps,
                        payload={"summary": clean_talk, "conversational": True},
                    )
                    self.emit_event(
                        SessionEventType.TURN_FINISHED,
                        step=turn_steps,
                        payload={"status": "completed", "conversational": True},
                    )
                    self._save_if_enabled()
                    return TurnResult(
                        success=True,
                        completed=True,
                        response=clean_talk,
                        steps_executed=turn_steps,
                    )
                self.messages.append(
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "text",
                                "text": (
                                    "No executable code block or completion signal was found. "
                                    "Please provide an action or conclude with TASK_COMPLETED."
                                ),
                            }
                        ],
                    }
                )
                self.emit_event(
                    SessionEventType.STEP_FINISHED,
                    step=turn_steps,
                    payload={
                        "status": "retry_prompted",
                        "message": "No actionable code or completion found. Prompted agent to take action.",
                    },
                )

        self.state = SessionState.WAITING_INPUT
        self.freeze_completed_turn()
        self.emit_event(
            SessionEventType.TURN_FINISHED,
            step=turn_steps,
            payload={"status": "step_limit_reached"},
        )
        self._save_if_enabled()
        return TurnResult(
            success=True,
            completed=False,
            response="Step limit reached for this turn.",
            steps_executed=turn_steps,
        )
