"""Headless deterministic replay runner for YAML GUI workflows."""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path
from typing import Literal, cast

import yaml
from rich.console import Console

from agenteverywhereflow.actions.backend import ActionBackend, BackendResolver, OSGuiBackend
from agenteverywhereflow.actions.driver import InputDriver
from agenteverywhereflow.capturer import get_capturer
from agenteverywhereflow.capturer.base import BaseCapturer, TargetInfo
from agenteverywhereflow.engine.python_repl import PythonReplEngine
from agenteverywhereflow.workflow.models import WorkflowDefinition, WorkflowStep


class WorkflowReplayResult:
    """Summary of workflow execution run."""

    def __init__(
        self,
        success: bool,
        total_steps: int,
        executed_steps: int,
        elapsed_seconds: float,
        error: str = "",
    ) -> None:
        self.success = success
        self.total_steps = total_steps
        self.executed_steps = executed_steps
        self.elapsed_seconds = elapsed_seconds
        self.error = error


class WorkflowRunner:
    """Replays declarative GUI workflows exclusively through :class:`ActionBackend`."""

    def __init__(
        self,
        console: Console | None = None,
        backend_resolver: BackendResolver | None = None,
        capturer: BaseCapturer | None = None,
        input_driver: InputDriver | None = None,
    ) -> None:
        self.capturer: BaseCapturer = capturer or get_capturer()
        self._input_driver = input_driver
        self._backend_resolver = backend_resolver
        self.console = console or Console()

    def _resolve_backend(
        self,
        target: TargetInfo,
        image_size: tuple[int, int] | None = None,
    ) -> ActionBackend:
        if self._backend_resolver is not None:
            return self._backend_resolver(target)
        return OSGuiBackend(
            target=target,
            capturer=self.capturer,
            input_driver=self._input_driver,
            image_size=image_size,
        )

    @staticmethod
    def _step_image_size(wf_step: WorkflowStep) -> tuple[int, int] | None:
        p_w = wf_step.params.get("img_width")
        p_h = wf_step.params.get("img_height")
        if p_w is not None and p_h is not None and int(p_w) > 0 and int(p_h) > 0:
            return int(p_w), int(p_h)
        return None

    def load_workflow(self, path: Path | str) -> WorkflowDefinition:
        """Load workflow definition from YAML file."""
        file_path = Path(path)
        if not file_path.exists():
            raise FileNotFoundError(f"Workflow file '{path}' not found.")
        with open(file_path, encoding="utf-8") as f:
            data = yaml.safe_load(f)
        return WorkflowDefinition.model_validate(data)

    def resolve_target(self, query: str) -> TargetInfo:
        """Locate target window on the desktop matching query."""
        all_targets = self.capturer.list_targets()
        q = query.strip().lower()
        for t in all_targets:
            if q == t.target_id.lower() or t.target_id.lower().startswith(q):
                return t
        for t in all_targets:
            if q in t.title.lower() or q in (t.process_name or "").lower():
                return t
        raise RuntimeError(f"Target window matching '{query}' not found on desktop.")

    def _focus_target(self, target: TargetInfo) -> None:
        backend = self._resolve_backend(target)
        focus_fn = getattr(backend, "focus", None)
        if callable(focus_fn):
            focus_fn()

    def play(
        self,
        workflow: WorkflowDefinition | Path | str,
        speed: float = 1.0,
        dry_run: bool = False,
        on_step: Callable[[WorkflowStep, TargetInfo | None], None] | None = None,
    ) -> WorkflowReplayResult:
        """Execute all steps of the workflow in sequence."""
        wf = self.load_workflow(workflow) if isinstance(workflow, (str, Path)) else workflow

        effective_speed = max(0.1, speed)
        delay_scale = 1.0 / effective_speed

        self.console.print(
            f"[bold green]▶ Starting Workflow Replay:[/bold green] [bold cyan]{wf.name}[/bold cyan] "
            f"({len(wf.steps)} steps, Speed: {effective_speed}x{' [DRY RUN]' if dry_run else ''})"
        )

        start_time = time.time()
        active_target: TargetInfo | None = None
        executed_count = 0

        if wf.targets:
            try:
                active_target = self.resolve_target(wf.targets[0].title)
                if not dry_run:
                    self._focus_target(active_target)
            except Exception:
                pass

        try:
            for step in wf.steps:
                executed_count += 1
                target_query = step.target or (wf.targets[0].title if wf.targets else "")

                if target_query and (
                    not active_target or target_query.lower() not in active_target.title.lower()
                ):
                    active_target = self.resolve_target(target_query)
                    if not dry_run:
                        self._focus_target(active_target)
                        time.sleep(0.3 * delay_scale)

                if on_step:
                    on_step(step, active_target)

                self.console.print(
                    f"  [dim]Step {step.step_number}/{len(wf.steps)}:[/dim] "
                    f"[bold yellow]{step.action}[/bold yellow] [dim]({step.description or ''})[/dim]"
                )

                if dry_run:
                    time.sleep(0.1 * delay_scale)
                    continue

                img_size = self._step_image_size(step)

                if step.action == "switch_target":
                    if active_target:
                        self._focus_target(active_target)
                    time.sleep(0.3 * delay_scale)

                elif step.action in ("click", "double_click", "right_click"):
                    if not active_target:
                        raise RuntimeError("No active target window bound for click action.")
                    backend = self._resolve_backend(active_target, image_size=img_size)
                    x = float(step.params.get("x", 0))
                    y = float(step.params.get("y", 0))
                    if step.action == "double_click":
                        backend.double_click(x, y)
                    elif step.action == "right_click":
                        backend.right_click(x, y)
                    else:
                        button = cast(
                            Literal["left", "middle", "right"],
                            str(step.params.get("button", "left")),
                        )
                        clicks = int(step.params.get("clicks", 1))
                        backend.click(x, y, button=button, click_count=clicks)
                    time.sleep(0.3 * delay_scale)

                elif step.action == "move":
                    if not active_target:
                        raise RuntimeError("No active target window bound for move action.")
                    backend = self._resolve_backend(active_target, image_size=img_size)
                    backend.move_to(float(step.params.get("x", 0)), float(step.params.get("y", 0)))
                    time.sleep(0.2 * delay_scale)

                elif step.action == "drag":
                    if not active_target:
                        raise RuntimeError("No active target window bound for drag action.")
                    backend = self._resolve_backend(active_target, image_size=img_size)
                    backend.drag(
                        float(step.params.get("from_x", 0)),
                        float(step.params.get("from_y", 0)),
                        float(step.params.get("to_x", 0)),
                        float(step.params.get("to_y", 0)),
                        duration=float(step.params.get("duration", 0.5)),
                    )
                    time.sleep(0.3 * delay_scale)

                elif step.action == "type":
                    if not active_target:
                        raise RuntimeError("No active target window bound for type action.")
                    text = str(step.params.get("text", ""))
                    self._resolve_backend(active_target).type_text(text)
                    time.sleep(0.3 * delay_scale)

                elif step.action == "press":
                    if not active_target:
                        raise RuntimeError("No active target window bound for press action.")
                    key = str(step.params.get("key", ""))
                    self._resolve_backend(active_target).press_key(key)
                    time.sleep(0.2 * delay_scale)

                elif step.action == "hotkey":
                    if not active_target:
                        raise RuntimeError("No active target window bound for hotkey action.")
                    keys = [str(k) for k in step.params.get("keys", [])]
                    self._resolve_backend(active_target).hotkey(*keys)
                    time.sleep(0.3 * delay_scale)

                elif step.action == "scroll":
                    if not active_target:
                        raise RuntimeError("No active target window bound for scroll action.")
                    amount = int(step.params.get("amount", 0))
                    x_raw = step.params.get("x")
                    y_raw = step.params.get("y")
                    backend = self._resolve_backend(active_target, image_size=img_size)
                    backend.scroll(
                        float(x_raw) if x_raw is not None else None,
                        float(y_raw) if y_raw is not None else None,
                        amount,
                    )
                    time.sleep(0.2 * delay_scale)

                elif step.action == "wait":
                    sec = float(step.params.get("seconds", 1.0))
                    time.sleep(sec * delay_scale)

                elif step.action == "codeact" and step.code:
                    if active_target:
                        repl = PythonReplEngine(
                            backend_resolver=self._resolve_backend,
                            capturer=self.capturer,
                            input_driver=self._input_driver,
                        )
                        res = repl.execute(step.code, active_target)
                        if not res.success:
                            raise RuntimeError(res.error or "CodeAct workflow step failed.")
                    time.sleep(0.3 * delay_scale)

            elapsed = round(time.time() - start_time, 2)
            self.console.print(
                f"[bold green]✓ Workflow Replay Finished Successfully![/bold green] "
                f"({executed_count} steps executed in {elapsed}s)"
            )
            return WorkflowReplayResult(
                success=True,
                total_steps=len(wf.steps),
                executed_steps=executed_count,
                elapsed_seconds=elapsed,
            )

        except Exception as exc:
            elapsed = round(time.time() - start_time, 2)
            self.console.print(
                f"[bold red]❌ Replay Failed at Step {executed_count}:[/bold red] {exc}"
            )
            return WorkflowReplayResult(
                success=False,
                total_steps=len(wf.steps),
                executed_steps=executed_count,
                elapsed_seconds=elapsed,
                error=str(exc),
            )
