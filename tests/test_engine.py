"""Tests for dual-mode execution engines, REPL sandbox, headless approver, and ActionBackend dispatch."""

from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from PIL import Image

from agenteverywhereflow.actions.backend import ActionBackend
from agenteverywhereflow.capturer.base import Rect, TargetInfo, TargetType
from agenteverywhereflow.config import config
from agenteverywhereflow.engine.guarded import (
    GuardedActionEngine,
    allow_all_approver,
    deny_all_approver,
    terminal_confirm_approver,
)
from agenteverywhereflow.engine.python_repl import PythonReplEngine


def get_mock_target() -> TargetInfo:
    return TargetInfo(
        target_id="mock:1",
        target_type=TargetType.WINDOW,
        title="Mock Test Window",
        rect=Rect(x=0, y=0, width=1280, height=720),
    )


class _RecordingBackend:
    """In-memory ActionBackend test double verifying engine dispatch."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []

    def capture(self) -> Image.Image:
        self.calls.append(("capture", (), {}))
        return Image.new("RGB", (640, 480), "white")

    def click(
        self,
        x: float,
        y: float,
        button: str = "left",
        click_count: int = 1,
    ) -> None:
        self.calls.append(("click", (x, y), {"button": button, "click_count": click_count}))

    def double_click(self, x: float, y: float) -> None:
        self.calls.append(("double_click", (x, y), {}))

    def right_click(self, x: float, y: float) -> None:
        self.calls.append(("right_click", (x, y), {}))

    def move_to(self, x: float, y: float) -> None:
        self.calls.append(("move_to", (x, y), {}))

    def drag(
        self,
        from_x: float,
        from_y: float,
        to_x: float,
        to_y: float,
        duration: float = 0.5,
    ) -> None:
        self.calls.append(("drag", (from_x, from_y, to_x, to_y), {"duration": duration}))

    def scroll(self, x: float | None, y: float | None, clicks: int) -> None:
        self.calls.append(("scroll", (x, y, clicks), {}))

    def type_text(self, text: str) -> None:
        self.calls.append(("type_text", (text,), {}))

    def press_key(self, key: str) -> None:
        self.calls.append(("press_key", (key,), {}))

    def hotkey(self, *keys: str) -> None:
        self.calls.append(("hotkey", keys, {}))

    def get_accessibility_tree(self, max_nodes: int = 200) -> list[dict[str, Any]]:
        self.calls.append(("get_accessibility_tree", (max_nodes,), {}))
        return [{"role": "button", "name": "OK"}]


def test_python_repl_engine_calculation() -> None:
    engine = PythonReplEngine()
    target = get_mock_target()

    code = """
x = 10 + 20
print(f"Calculated: {x}")
"""
    result = engine.execute(code, target)
    assert result.success is True
    assert "Calculated: 30" in result.output


def test_python_repl_engine_exception_handling() -> None:
    engine = PythonReplEngine()
    target = get_mock_target()

    code = """
raise ValueError("Intentional test error")
"""
    result = engine.execute(code, target)
    assert result.success is False
    assert "Intentional test error" in result.error


@pytest.mark.parametrize(
    "malicious_code",
    [
        "import os\nos.system('echo pwned')",
        "from subprocess import check_output\ncheck_output(['id'])",
        "import socket",
        "__import__('os').listdir('.')",
        "open('/etc/passwd').read()",
        "eval('1 + 1')",
        "exec('x = 1')",
        "().__class__.__base__.__subclasses__()",
        "click.__globals__",
        "getattr(click, '__globals__')",
        "'{0.__class__}'.format(click)",
    ],
)
def test_python_repl_sandbox_rejects_escapes(malicious_code: str) -> None:
    """Sandboxed REPL must reject imports, dangerous builtins, and dunder/frame escapes."""
    backend = _RecordingBackend()
    engine = PythonReplEngine(backend_resolver=lambda _t: backend)
    target = get_mock_target()

    result = engine.execute(malicious_code, target)
    assert result.success is False
    assert "Sandbox violation" in result.error
    assert result.data.get("sandbox_blocked") is True
    assert backend.calls == []


def test_python_repl_dispatches_exclusively_via_action_backend() -> None:
    backend = _RecordingBackend()
    assert isinstance(backend, ActionBackend)
    engine = PythonReplEngine(backend_resolver=lambda _t: backend)
    target = get_mock_target()

    code = """
click(10, 20, button="right", clicks=2)
move(30, 40)
double_click(50, 60)
right_click(70, 80)
drag(1, 2, 3, 4, duration=0.1)
type_text("hi")
press("enter")
hotkey("ctrl", "a")
scroll(-3, x=15, y=25)
img = screenshot()
ax = get_accessibility_tree(max_nodes=5)
print(img.size, len(ax))
"""
    result = engine.execute(code, target)
    assert result.success is True, result.error
    assert "(640, 480) 1" in result.output
    assert [c[0] for c in backend.calls] == [
        "click",
        "move_to",
        "double_click",
        "right_click",
        "drag",
        "type_text",
        "press_key",
        "hotkey",
        "scroll",
        "capture",
        "get_accessibility_tree",
    ]


def test_guarded_action_engine_wait_and_finish() -> None:
    engine = GuardedActionEngine()
    target = get_mock_target()

    res_wait = engine.execute({"action": "wait", "seconds": 0.01}, target)
    assert res_wait.success is True

    res_finish = engine.execute({"action": "finish", "message": "All done!"}, target)
    assert res_finish.success is True
    assert res_finish.data.get("finished") is True


def test_guarded_action_engine_headless_approver_never_hangs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GuardedActionEngine must fail closed without calling interactive Confirm.ask in headless mode."""
    backend = _RecordingBackend()
    target = get_mock_target()
    monkeypatch.setattr(config, "require_human_confirmation", True)

    with patch("agenteverywhereflow.engine.guarded.Confirm.ask") as mock_confirm:
        # 1. Default approver denies without touching stdin/Confirm.ask
        default_engine = GuardedActionEngine(backend_resolver=lambda _t: backend)
        res_denied = default_engine.execute({"action": "click", "x": 10, "y": 20}, target)
        assert res_denied.success is False
        assert "rejected" in res_denied.output.lower()
        assert backend.calls == []
        mock_confirm.assert_not_called()

        # 2. Sensitive hotkey with explicit deny_all_approver denies cleanly
        res_sens = default_engine.execute(
            {"action": "hotkey", "keys": ["cmd", "q"]}, target, approver=deny_all_approver
        )
        assert res_sens.success is False
        assert backend.calls == []
        mock_confirm.assert_not_called()

        # 3. Injected custom approver callback receives payload & target and allows execution
        seen: list[tuple[dict[str, Any], str]] = []

        def custom_approver(payload: dict[str, Any], tgt: TargetInfo) -> bool:
            seen.append((payload, tgt.target_id))
            return True

        approved_engine = GuardedActionEngine(
            approver=custom_approver, backend_resolver=lambda _t: backend
        )
        res_ok = approved_engine.execute({"action": "click", "x": 10, "y": 20}, target)
        assert res_ok.success is True
        assert seen == [({"action": "click", "x": 10, "y": 20}, "mock:1")]
        assert backend.calls == [("click", (10.0, 20.0), {"button": "left", "click_count": 1})]
        mock_confirm.assert_not_called()

        # 4. allow_all_approver allows; terminal_confirm_approver fails closed on non-TTY stdin
        assert allow_all_approver({"action": "click"}, target) is True
        fake_stdin = MagicMock()
        fake_stdin.isatty.return_value = False
        monkeypatch.setattr("sys.stdin", fake_stdin)
        assert terminal_confirm_approver({"action": "click"}, target) is False
        mock_confirm.assert_not_called()


def test_python_repl_engine_tool_calls_do_not_leak_into_output() -> None:
    engine = PythonReplEngine()
    target = get_mock_target()

    code = """
wait(0.001)
"""
    result = engine.execute(code, target)
    assert result.success is True
    assert result.output == ""


def test_python_repl_engine_drag() -> None:
    backend = _RecordingBackend()
    engine = PythonReplEngine(backend_resolver=lambda _t: backend)
    target = get_mock_target()

    code = """
drag(10, 20, 30, 40, duration=0.01)
"""
    result = engine.execute(code, target)
    assert result.success is True
    assert backend.calls == [("drag", (10, 20, 30, 40), {"duration": 0.01})]
