"""Execution engines module."""

from agenteverywhereflow.actions.backend import BackendResolver
from agenteverywhereflow.config import ExecutionMode
from agenteverywhereflow.engine.base import BaseExecutionEngine, ExecutionResult
from agenteverywhereflow.engine.guarded import (
    Approver,
    GuardedActionEngine,
    allow_all_approver,
    deny_all_approver,
    terminal_confirm_approver,
)
from agenteverywhereflow.engine.python_repl import PythonReplEngine, SandboxViolationError


def get_engine(
    mode: ExecutionMode,
    *,
    approver: Approver | None = None,
    backend_resolver: BackendResolver | None = None,
) -> BaseExecutionEngine:
    """Factory for obtaining an execution engine by mode."""
    if mode == ExecutionMode.CONTROL_GUARDED:
        return GuardedActionEngine(approver=approver, backend_resolver=backend_resolver)
    return PythonReplEngine(backend_resolver=backend_resolver)


__all__ = [
    "Approver",
    "BaseExecutionEngine",
    "ExecutionResult",
    "GuardedActionEngine",
    "PythonReplEngine",
    "SandboxViolationError",
    "allow_all_approver",
    "deny_all_approver",
    "get_engine",
    "terminal_confirm_approver",
]
