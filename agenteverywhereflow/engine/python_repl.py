"""Minimal Execution Mode: Restricted Python REPL (CodeAct Sandbox).

Provides the agent with Python action-chaining capability inside an AST-validated,
builtin-restricted sandbox, dispatching all viewport interactions exclusively through
the configured :class:`~agenteverywhereflow.actions.backend.ActionBackend`.
"""

from __future__ import annotations

import ast
import io
import sys
import time
import traceback
from typing import Any, Literal, cast

from rich.console import Console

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
from agenteverywhereflow.engine.base import BaseExecutionEngine, ExecutionResult


class SandboxViolationError(PermissionError):
    """Raised when CodeAct input violates sandbox import, builtin, or attribute rules."""


_SAFE_BUILTINS: dict[str, Any] = {
    "abs": abs,
    "all": all,
    "any": any,
    "bool": bool,
    "chr": chr,
    "dict": dict,
    "divmod": divmod,
    "enumerate": enumerate,
    "filter": filter,
    "float": float,
    "frozenset": frozenset,
    "hex": hex,
    "int": int,
    "isinstance": isinstance,
    "len": len,
    "list": list,
    "map": map,
    "max": max,
    "min": min,
    "oct": oct,
    "ord": ord,
    "pow": pow,
    "print": print,
    "range": range,
    "repr": repr,
    "reversed": reversed,
    "round": round,
    "set": set,
    "slice": slice,
    "sorted": sorted,
    "str": str,
    "sum": sum,
    "tuple": tuple,
    "zip": zip,
    "True": True,
    "False": False,
    "None": None,
    "AssertionError": AssertionError,
    "Exception": Exception,
    "IndexError": IndexError,
    "KeyError": KeyError,
    "RuntimeError": RuntimeError,
    "StopIteration": StopIteration,
    "TypeError": TypeError,
    "ValueError": ValueError,
    "ZeroDivisionError": ZeroDivisionError,
}

_FORBIDDEN_NAMES: frozenset[str] = frozenset(
    {
        "__import__",
        "__builtins__",
        "__loader__",
        "__spec__",
        "breakpoint",
        "classmethod",
        "compile",
        "delattr",
        "dir",
        "eval",
        "exec",
        "getattr",
        "globals",
        "help",
        "input",
        "locals",
        "memoryview",
        "object",
        "open",
        "property",
        "setattr",
        "staticmethod",
        "super",
        "type",
        "vars",
    }
)

_FORBIDDEN_ATTRS: frozenset[str] = frozenset(
    {
        "ag_code",
        "ag_frame",
        "cr_await",
        "cr_code",
        "cr_frame",
        "f_back",
        "f_builtins",
        "f_code",
        "f_globals",
        "f_locals",
        "format",
        "format_map",
        "gi_code",
        "gi_frame",
        "gi_yieldfrom",
        "tb_frame",
        "tb_next",
    }
)


def validate_sandbox_code(code_str: str) -> ast.Module:
    """Parse and validate CodeAct Python source against sandbox security rules.

    Rejects all ``import`` / ``from ... import`` statements, private/dunder attribute
    traversal, frame/code introspection attributes, and unsafe builtin identifiers.
    """
    tree = ast.parse(code_str, filename="<codeact>", mode="exec")
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            raise SandboxViolationError(
                "Sandbox violation: import statements are forbidden in CodeAct mode."
            )
        if isinstance(node, ast.Attribute):
            if node.attr.startswith("_") or node.attr in _FORBIDDEN_ATTRS:
                raise SandboxViolationError(
                    f"Sandbox violation: access to restricted attribute {node.attr!r} is forbidden."
                )
        if isinstance(node, ast.Name):
            if node.id.startswith("__") or node.id in _FORBIDDEN_NAMES:
                raise SandboxViolationError(
                    f"Sandbox violation: use of restricted identifier {node.id!r} is forbidden."
                )
    return tree


def _strip_code_fences(payload: str) -> str:
    """Remove optional surrounding Markdown ```python ... ``` fences."""
    code_str = payload.strip()
    if code_str.startswith("```"):
        lines = code_str.split("\n")
        if lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        code_str = "\n".join(lines).strip()
    return code_str


class PythonReplEngine(BaseExecutionEngine):
    """Executes Python CodeAct blocks inside a restricted sandbox over :class:`ActionBackend`."""

    def __init__(
        self,
        backend_resolver: BackendResolver | None = None,
        capturer: BaseCapturer | None = None,
        input_driver: InputDriver | None = None,
    ) -> None:
        self.capturer: BaseCapturer = capturer or get_capturer()
        self._input_driver = input_driver
        self._backend_resolver = backend_resolver
        self.console = Console(file=sys.__stdout__ or sys.stdout)

    def _print_action(self, text: str) -> None:
        try:
            self.console.print(text)
        except Exception:
            pass

    def _build_context(self, target: TargetInfo, **kwargs: Any) -> dict[str, Any]:
        """Construct the sandbox globals injected into Python code with multi-target coordination."""
        all_targets: list[TargetInfo] = kwargs.get("targets") or [target]
        active_target_box = [target]
        tool_log_cb = kwargs.get("tool_log_callback")

        image_sizes: dict[str, tuple[int, int]] = dict(kwargs.get("image_sizes") or {})
        explicit_img_size = kwargs.get("img_size") or kwargs.get("image_size")
        if (
            explicit_img_size is None
            and kwargs.get("img_width") is not None
            and kwargs.get("img_height") is not None
        ):
            explicit_img_size = (int(kwargs["img_width"]), int(kwargs["img_height"]))
        if explicit_img_size is not None:
            image_sizes.setdefault(
                target.target_id, (int(explicit_img_size[0]), int(explicit_img_size[1]))
            )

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

        def _log(rich_text: str, plain_text: str) -> None:
            self._print_action(rich_text)
            if tool_log_cb:
                tool_log_cb(plain_text)

        def _backend_for(tgt: TargetInfo) -> ActionBackend:
            return resolver(tgt)

        def switch_to(target_query: str | TargetInfo) -> TargetInfo:
            tgt = resolve_target_in_pool(target_query, all_targets, active_target_box[0])
            active_target_box[0] = tgt
            backend = _backend_for(tgt)
            focus_fn = getattr(backend, "focus", None)
            if callable(focus_fn):
                focus_fn()
            _log(
                f"  [bold yellow]⚡ [Tool Call][/bold yellow] [bold cyan]switch_to[/bold cyan]({repr(str(target_query))}) "
                f"[dim]──▶ Focused: '{tgt.title}' [ID: {tgt.target_id}][/dim]",
                f"⚡ [Tool Call] switch_to({repr(str(target_query))}) ──▶ Focused: '{tgt.title}' [ID: {tgt.target_id}]",
            )
            on_switch = kwargs.get("on_switch_target")
            if on_switch:
                on_switch(tgt)
            return tgt

        def click(
            x: float,
            y: float,
            button: str = "left",
            clicks: int = 1,
            target: str | TargetInfo | None = None,
        ) -> None:
            tgt = switch_to(target) if target else active_target_box[0]
            btn = cast(Literal["left", "middle", "right"], button)
            _log(
                f"  [bold yellow]⚡ [Tool Call][/bold yellow] [bold cyan]click[/bold cyan](x={int(x)}, y={int(y)}) "
                f"[dim][button={btn}, clicks={clicks}, window='{tgt.title}'][/dim]",
                f"⚡ [Tool Call] click(x={int(x)}, y={int(y)}) [button={btn}, clicks={clicks}, window='{tgt.title}']",
            )
            _backend_for(tgt).click(x, y, button=btn, click_count=clicks)

        def move(x: float, y: float, target: str | TargetInfo | None = None) -> None:
            tgt = switch_to(target) if target else active_target_box[0]
            _log(
                f"  [bold yellow]⚡ [Tool Call][/bold yellow] [bold cyan]move[/bold cyan](x={int(x)}, y={int(y)}) "
                f"[dim][window='{tgt.title}'][/dim]",
                f"⚡ [Tool Call] move(x={int(x)}, y={int(y)}) [window='{tgt.title}']",
            )
            _backend_for(tgt).move_to(x, y)

        def double_click(x: float, y: float, target: str | TargetInfo | None = None) -> None:
            tgt = switch_to(target) if target else active_target_box[0]
            _log(
                f"  [bold yellow]⚡ [Tool Call][/bold yellow] [bold cyan]double_click[/bold cyan](x={int(x)}, y={int(y)}) "
                f"[dim][window='{tgt.title}'][/dim]",
                f"⚡ [Tool Call] double_click(x={int(x)}, y={int(y)}) [window='{tgt.title}']",
            )
            _backend_for(tgt).double_click(x, y)

        def drag(
            from_x: float,
            from_y: float,
            to_x: float,
            to_y: float,
            duration: float = 0.5,
            target: str | TargetInfo | None = None,
        ) -> None:
            tgt = switch_to(target) if target else active_target_box[0]
            _log(
                f"  [bold yellow]⚡ [Tool Call][/bold yellow] [bold cyan]drag[/bold cyan]({int(from_x)}, {int(from_y)} -> {int(to_x)}, {int(to_y)}) "
                f"[dim][window='{tgt.title}'][/dim]",
                f"⚡ [Tool Call] drag({int(from_x)}, {int(from_y)} -> {int(to_x)}, {int(to_y)}) [window='{tgt.title}']",
            )
            _backend_for(tgt).drag(from_x, from_y, to_x, to_y, duration=duration)

        def right_click(x: float, y: float, target: str | TargetInfo | None = None) -> None:
            tgt = switch_to(target) if target else active_target_box[0]
            _log(
                f"  [bold yellow]⚡ [Tool Call][/bold yellow] [bold cyan]right_click[/bold cyan](x={int(x)}, y={int(y)}) "
                f"[dim][window='{tgt.title}'][/dim]",
                f"⚡ [Tool Call] right_click(x={int(x)}, y={int(y)}) [window='{tgt.title}']",
            )
            _backend_for(tgt).right_click(x, y)

        def type_text(text: str, target: str | TargetInfo | None = None) -> None:
            tgt = switch_to(target) if target else active_target_box[0]
            _log(
                f"  [bold yellow]⚡ [Tool Call][/bold yellow] [bold cyan]type_text[/bold cyan]({repr(text)}) "
                f"[dim][window='{tgt.title}'][/dim]",
                f"⚡ [Tool Call] type_text({repr(text)}) [window='{tgt.title}']",
            )
            _backend_for(tgt).type_text(text)

        def press(key: str, target: str | TargetInfo | None = None) -> None:
            tgt = switch_to(target) if target else active_target_box[0]
            _log(
                f"  [bold yellow]⚡ [Tool Call][/bold yellow] [bold cyan]press[/bold cyan]({repr(key)}) [dim][window='{tgt.title}'][/dim]",
                f"⚡ [Tool Call] press({repr(key)}) [window='{tgt.title}']",
            )
            _backend_for(tgt).press_key(key)

        def hotkey(*keys: str, target: str | TargetInfo | None = None) -> None:
            tgt = switch_to(target) if target else active_target_box[0]
            _log(
                f"  [bold yellow]⚡ [Tool Call][/bold yellow] [bold cyan]hotkey[/bold cyan]({', '.join(repr(k) for k in keys)}) [dim][window='{tgt.title}'][/dim]",
                f"⚡ [Tool Call] hotkey({', '.join(repr(k) for k in keys)}) [window='{tgt.title}']",
            )
            _backend_for(tgt).hotkey(*keys)

        def scroll(
            amount: int,
            x: float | None = None,
            y: float | None = None,
            target: str | TargetInfo | None = None,
        ) -> None:
            tgt = switch_to(target) if target else active_target_box[0]
            pos_info = f" at ({x}, {y})" if x is not None and y is not None else ""
            _log(
                f"  [bold yellow]⚡ [Tool Call][/bold yellow] [bold cyan]scroll[/bold cyan](amount={amount}{pos_info}) [dim][window='{tgt.title}'][/dim]",
                f"⚡ [Tool Call] scroll(amount={amount}{pos_info}) [window='{tgt.title}']",
            )
            _backend_for(tgt).scroll(x, y, amount)

        def wait(seconds: float) -> None:
            _log(
                f"  [bold yellow]⚡ [Tool Call][/bold yellow] [bold cyan]wait[/bold cyan]({seconds}s)",
                f"⚡ [Tool Call] wait({seconds}s)",
            )
            time.sleep(seconds)

        def screenshot(target: str | TargetInfo | None = None) -> Any:
            tgt = switch_to(target) if target else active_target_box[0]
            _log(
                f"  [bold yellow]⚡ [Tool Call][/bold yellow] [bold cyan]screenshot[/bold cyan]() [dim][window='{tgt.title}'][/dim]",
                f"⚡ [Tool Call] screenshot() [window='{tgt.title}']",
            )
            img = _backend_for(tgt).capture()
            if hasattr(img, "width") and hasattr(img, "height"):
                tgt.last_capture_size = (int(img.width), int(img.height))
                image_sizes[tgt.target_id] = (int(img.width), int(img.height))
            return img

        def get_accessibility_tree(
            max_nodes: int = 200,
            target: str | TargetInfo | None = None,
        ) -> list[dict[str, Any]]:
            tgt = switch_to(target) if target else active_target_box[0]
            _log(
                f"  [bold yellow]⚡ [Tool Call][/bold yellow] [bold cyan]get_accessibility_tree[/bold cyan](max_nodes={max_nodes})",
                f"⚡ [Tool Call] get_accessibility_tree(max_nodes={max_nodes})",
            )
            return _backend_for(tgt).get_accessibility_tree(max_nodes=max_nodes)

        return {
            "__builtins__": dict(_SAFE_BUILTINS),
            "target": active_target_box[0],
            "targets": all_targets,
            "switch_to": switch_to,
            "focus": switch_to,
            "click": click,
            "move": move,
            "double_click": double_click,
            "right_click": right_click,
            "drag": drag,
            "type_text": type_text,
            "press": press,
            "hotkey": hotkey,
            "scroll": scroll,
            "wait": wait,
            "screenshot": screenshot,
            "get_accessibility_tree": get_accessibility_tree,
        }

    def execute(self, payload: str, target: TargetInfo, **kwargs: Any) -> ExecutionResult:
        """Validate and execute a Python CodeAct block inside the restricted sandbox."""
        code_str = _strip_code_fences(payload)
        tool_logs: list[str] = []

        try:
            tree = validate_sandbox_code(code_str)
            compiled = compile(tree, filename="<codeact>", mode="exec")
        except SandboxViolationError as exc:
            return ExecutionResult(
                success=False,
                output="",
                error=str(exc),
                data={"executed_code": code_str, "tool_calls": tool_logs, "sandbox_blocked": True},
            )
        except SyntaxError:
            return ExecutionResult(
                success=False,
                output="",
                error=traceback.format_exc(),
                data={"executed_code": code_str, "tool_calls": tool_logs},
            )

        context = self._build_context(target, tool_log_callback=tool_logs.append, **kwargs)

        old_stdout = sys.stdout
        old_stderr = sys.stderr
        redirected_out = io.StringIO()
        redirected_err = io.StringIO()

        success = True
        error_msg = ""

        try:
            sys.stdout = redirected_out
            sys.stderr = redirected_err
            exec(compiled, context)
        except Exception:
            success = False
            error_msg = traceback.format_exc()
        finally:
            sys.stdout = old_stdout
            sys.stderr = old_stderr

        output_str = redirected_out.getvalue()
        if redirected_err.getvalue():
            output_str += "\n[stderr]\n" + redirected_err.getvalue()

        return ExecutionResult(
            success=success,
            output=output_str.strip(),
            error=error_msg,
            data={"executed_code": code_str, "tool_calls": tool_logs},
        )
