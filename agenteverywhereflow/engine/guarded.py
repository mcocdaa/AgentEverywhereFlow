"""Control Execution Mode: Guarded atomic tool calls with explicit approval gates.

Dispatches every viewport interaction through :class:`~agenteverywhereflow.actions.backend.ActionBackend`
and requires an injected :class:`Approver` callback whenever human confirmation is needed,
avoiding interactive ``stdin`` deadlocks in headless runs.
"""

from __future__ import annotations

import sys
import time
from typing import Any, Literal, Protocol, cast

from rich.console import Console
from rich.prompt import Confirm

from agenteverywhereflow.actions.backend import (
    ActionBackend,
    BackendResolver,
    make_os_backend_resolver,
    resolve_target_in_pool,
)
from agenteverywhereflow.actions.coords import CoordinateMode
from agenteverywhereflow.actions.driver import InputDriver
from agenteverywhereflow.capturer import get_capturer
from agenteverywhereflow.capturer.base import BaseCapturer, TargetInfo
from agenteverywhereflow.config import config
from agenteverywhereflow.engine.base import BaseExecutionEngine, ExecutionResult


class Approver(Protocol):
    """Callback deciding whether a guarded action requiring confirmation may execute."""

    def __call__(self, payload: dict[str, Any], target: TargetInfo) -> bool:
        """Return True to allow execution, False to reject."""
        ...


def deny_all_approver(payload: dict[str, Any], target: TargetInfo) -> bool:
    """Default non-interactive approver that rejects actions requiring confirmation."""
    _ = payload, target
    return False


def allow_all_approver(payload: dict[str, Any], target: TargetInfo) -> bool:
    """Approver for callers that already enforced an upstream approval gate (e.g. PermissionGate)."""
    _ = payload, target
    return True


def terminal_confirm_approver(payload: dict[str, Any], target: TargetInfo) -> bool:
    """Interactive terminal approver via Rich Confirm; denies when stdin is not a TTY."""
    _ = payload, target
    if not sys.stdin or not sys.stdin.isatty():
        return False
    return bool(Confirm.ask("Allow this action to execute?", default=False))


class GuardedActionEngine(BaseExecutionEngine):
    """Executes atomic, strictly validated tool calls over :class:`ActionBackend`."""

    def __init__(
        self,
        approver: Approver | None = None,
        backend_resolver: BackendResolver | None = None,
        capturer: BaseCapturer | None = None,
        input_driver: InputDriver | None = None,
    ) -> None:
        self.approver: Approver = approver or deny_all_approver
        self.capturer: BaseCapturer = capturer or get_capturer()
        self._input_driver = input_driver
        self._backend_resolver = backend_resolver
        self.console = Console(file=sys.__stdout__ or sys.stdout)

    def _print_action(self, text: str) -> None:
        try:
            self.console.print(text)
        except Exception:
            pass

    def execute(
        self, payload: dict[str, Any], target: TargetInfo, **kwargs: Any
    ) -> ExecutionResult:
        """Execute a structured action object through the resolved :class:`ActionBackend`."""
        action = str(payload.get("action", "")).lower().strip()
        if not action:
            return ExecutionResult(success=False, error="No action specified in payload")

        all_targets: list[TargetInfo] = kwargs.get("targets") or [target]
        act_target = resolve_target_in_pool(payload.get("target"), all_targets, target)

        if config.require_human_confirmation or self._is_sensitive_action(payload):
            self._print_action(
                f"[bold yellow]⚠️ Safety Gate:[/bold yellow] Agent requests action: [cyan]{payload}[/cyan]"
            )
            active_approver: Approver = kwargs.get("approver") or self.approver
            if not active_approver(payload, act_target):
                return ExecutionResult(
                    success=False,
                    error="Action cancelled by safety gate (approval denied or unavailable in headless mode).",
                    output="Action rejected by operator.",
                )

        image_sizes: dict[str, tuple[int, int]] = dict(kwargs.get("image_sizes") or {})
        explicit_size = kwargs.get("img_size") or kwargs.get("image_size")
        if (
            explicit_size is None
            and kwargs.get("img_width") is not None
            and kwargs.get("img_height") is not None
        ):
            explicit_size = (int(kwargs["img_width"]), int(kwargs["img_height"]))
        if explicit_size is not None:
            image_sizes.setdefault(target.target_id, (int(explicit_size[0]), int(explicit_size[1])))

        coord_mode: CoordinateMode = kwargs.get("coordinate_mode", CoordinateMode.PIXEL)
        resolver: BackendResolver = (
            kwargs.get("backend_resolver")
            or self._backend_resolver
            or make_os_backend_resolver(
                capturer=self.capturer,
                input_driver=self._input_driver,
                image_sizes=image_sizes,
                coordinate_mode=coord_mode,
            )
        )

        def _backend() -> ActionBackend:
            return resolver(act_target)

        try:
            if action in ("switch_target", "switch_to"):
                on_switch = kwargs.get("on_switch_target")
                if on_switch:
                    on_switch(act_target)
                focus_fn = getattr(_backend(), "focus", None)
                if callable(focus_fn):
                    focus_fn()
                self._print_action(
                    f"  [bold yellow]⚡ [Tool Call][/bold yellow] [bold cyan]switch_target[/bold cyan]({repr(act_target.title)}) "
                    f"[dim]──▶ Focused: '{act_target.title}' [ID: {act_target.target_id}][/dim]"
                )
                return ExecutionResult(
                    success=True, output=f"Switched active target to: {act_target.title}"
                )

            if action == "click":
                x = float(payload.get("x", 0))
                y = float(payload.get("y", 0))
                button = cast(
                    Literal["left", "middle", "right"], str(payload.get("button", "left"))
                )
                clicks = int(payload.get("clicks", 1))
                self._print_action(
                    f"  [bold yellow]⚡ [Tool Call][/bold yellow] [bold cyan]click[/bold cyan](x={int(x)}, y={int(y)}) "
                    f"[dim][button={button}, clicks={clicks}, window='{act_target.title}'][/dim]"
                )
                _backend().click(x, y, button=button, click_count=clicks)
                return ExecutionResult(success=True, output=f"Clicked at ({x}, {y})")

            if action == "double_click":
                x = float(payload.get("x", 0))
                y = float(payload.get("y", 0))
                self._print_action(
                    f"  [bold yellow]⚡ [Tool Call][/bold yellow] [bold cyan]double_click[/bold cyan](x={int(x)}, y={int(y)})"
                )
                _backend().double_click(x, y)
                return ExecutionResult(success=True, output=f"Double-clicked at ({x}, {y})")

            if action == "right_click":
                x = float(payload.get("x", 0))
                y = float(payload.get("y", 0))
                self._print_action(
                    f"  [bold yellow]⚡ [Tool Call][/bold yellow] [bold cyan]right_click[/bold cyan](x={int(x)}, y={int(y)})"
                )
                _backend().right_click(x, y)
                return ExecutionResult(success=True, output=f"Right-clicked at ({x}, {y})")

            if action == "move":
                x = float(payload.get("x", 0))
                y = float(payload.get("y", 0))
                self._print_action(
                    f"  [bold yellow]⚡ [Tool Call][/bold yellow] [bold cyan]move[/bold cyan](x={int(x)}, y={int(y)})"
                )
                _backend().move_to(x, y)
                return ExecutionResult(success=True, output=f"Moved to ({x}, {y})")

            if action == "drag":
                from_x = float(payload.get("from_x", 0))
                from_y = float(payload.get("from_y", 0))
                to_x = float(payload.get("to_x", 0))
                to_y = float(payload.get("to_y", 0))
                duration = float(payload.get("duration", 0.5))
                _backend().drag(from_x, from_y, to_x, to_y, duration=duration)
                return ExecutionResult(
                    success=True, output=f"Dragged ({from_x}, {from_y}) -> ({to_x}, {to_y})"
                )

            if action == "type":
                text = str(payload.get("text", ""))
                self._print_action(
                    f"  [bold yellow]⚡ [Tool Call][/bold yellow] [bold cyan]type_text[/bold cyan]({repr(text)}) "
                    f"[dim][window='{act_target.title}'][/dim]"
                )
                _backend().type_text(text)
                return ExecutionResult(success=True, output=f"Typed text: {text}")

            if action == "press":
                key = str(payload.get("key", ""))
                self._print_action(
                    f"  [bold yellow]⚡ [Tool Call][/bold yellow] [bold cyan]press[/bold cyan]({repr(key)}) [dim][window='{act_target.title}'][/dim]"
                )
                _backend().press_key(key)
                return ExecutionResult(success=True, output=f"Pressed key: {key}")

            if action == "hotkey":
                keys = [str(k) for k in payload.get("keys", [])]
                self._print_action(
                    f"  [bold yellow]⚡ [Tool Call][/bold yellow] [bold cyan]hotkey[/bold cyan]({', '.join(repr(k) for k in keys)}) [dim][window='{act_target.title}'][/dim]"
                )
                _backend().hotkey(*keys)
                return ExecutionResult(success=True, output=f"Sent hotkey: {keys}")

            if action == "scroll":
                amount = int(payload.get("amount", 0))
                gx = payload.get("x")
                gy = payload.get("y")
                pos_info = f" at ({gx}, {gy})" if gx is not None and gy is not None else ""
                self._print_action(
                    f"  [bold yellow]⚡ [Tool Call][/bold yellow] [bold cyan]scroll[/bold cyan](amount={amount}{pos_info}) [dim][window='{act_target.title}'][/dim]"
                )
                _backend().scroll(
                    float(gx) if gx is not None else None,
                    float(gy) if gy is not None else None,
                    amount,
                )
                return ExecutionResult(success=True, output=f"Scrolled {amount}{pos_info}")

            if action == "wait":
                seconds = float(payload.get("seconds", 1.0))
                self._print_action(
                    f"  [bold yellow]⚡ [Tool Call][/bold yellow] [bold cyan]wait[/bold cyan]({seconds}s)"
                )
                time.sleep(seconds)
                return ExecutionResult(success=True, output=f"Waited {seconds}s")

            if action == "finish":
                msg = payload.get("message", "")
                self._print_action(
                    f"  [bold yellow]⚡ [Tool Call][/bold yellow] [bold green]finish[/bold green]({repr(msg)})"
                )
                return ExecutionResult(
                    success=True,
                    output="Task marked as completed.",
                    data={"finished": True, "message": msg},
                )

            return ExecutionResult(success=False, error=f"Unknown action: '{action}'")

        except Exception as exc:
            return ExecutionResult(success=False, error=str(exc))

    def _is_sensitive_action(self, payload: dict[str, Any]) -> bool:
        """Heuristic check for sensitive key combos or destructive patterns."""
        action = str(payload.get("action", "")).lower()
        if action == "hotkey":
            keys = [str(k).lower() for k in payload.get("keys", [])]
            has_os_mod = any(m in keys for m in ("win", "command", "cmd", "super", "meta"))
            if "delete" in keys or (has_os_mod and any(k in keys for k in ("d", "q", "backspace"))):
                return True
        return False
