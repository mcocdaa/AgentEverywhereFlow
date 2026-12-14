"""Agent Core Loop: single-turn wrapper delegating to :class:`ChatSession`."""

from __future__ import annotations

import json
from typing import Any

from PIL import Image
from rich.console import Console
from rich.markup import escape
from rich.panel import Panel

from agenteverywhereflow.agent.helpers import (
    create_openai_client,
    encode_image_base64,
    extract_codeact_blocks,
    prune_visual_history,
)
from agenteverywhereflow.capturer import get_capturer
from agenteverywhereflow.capturer.base import BaseCapturer, TargetInfo
from agenteverywhereflow.config import AppConfig, ExecutionMode, PermissionMode, config
from agenteverywhereflow.session.session import ChatSession
from agenteverywhereflow.session.state import SessionEvent, SessionEventType


class AgentLoop:
    """Single-turn autonomous task runner backed by :class:`ChatSession`."""

    def __init__(
        self,
        app_config: AppConfig | None = None,
        planner_func: Any | None = None,
        permission_mode: PermissionMode = PermissionMode.AUTO,
    ) -> None:
        self.config = app_config or config
        self.planner_func = planner_func
        self.permission_mode = permission_mode
        self.capturer: BaseCapturer = get_capturer()
        self.console = Console()
        self._client: Any = None
        self.last_steps: int = 0
        self.last_message: str = ""

    @property
    def client(self) -> Any:
        """Lazily initialize OpenAI-compatible client on demand."""
        if self._client is None:
            self._client = create_openai_client(self.config)
        return self._client

    def _encode_image(self, img: Image.Image) -> str:
        """Encode PIL Image to base64 JPEG string."""
        return encode_image_base64(img)

    def _prune_visual_history(self, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Prune older historical screenshots to prevent token explosion."""
        return prune_visual_history(messages, keep_n=self.config.max_visual_history_images)

    def _render_event(self, event: SessionEvent) -> None:
        """Render session lifecycle events concisely to the Rich terminal."""
        if event.event_type == SessionEventType.REASONING:
            content = str(event.payload.get("content", "")).strip()
            if content:
                self.console.print(Panel(content, title="🤖 Agent Reasoning", style="cyan"))
        elif event.event_type == SessionEventType.ACTION_PROPOSED:
            action_type = event.payload.get("type", "")
            if action_type == "codeact":
                self.console.print(
                    Panel(
                        str(event.payload.get("code", "")),
                        title="⚡ Executing CodeAct Action Block",
                        border_style="yellow",
                    )
                )
            elif action_type == "guarded":
                self.console.print(
                    Panel(
                        json.dumps(event.payload.get("payload", {}), indent=2, ensure_ascii=False),
                        title="⚡ Executing Guarded Action",
                        border_style="yellow",
                    )
                )
        elif event.event_type == SessionEventType.ACTION_EXECUTED:
            if event.payload.get("success"):
                self.console.print("  [bold green]✅ Actions Executed Successfully[/bold green]")
            elif event.payload.get("error"):
                self.console.print(
                    f"  [bold red]❌ Execution Failed:[/bold red] {event.payload['error']}"
                )
            out = str(event.payload.get("output", "")).strip()
            if out:
                self.console.print(f"  [dim]Output: {escape(out)}[/dim]")
        elif event.event_type == SessionEventType.TASK_COMPLETED:
            summary = str(event.payload.get("summary", "Task completed successfully."))
            self.console.print(
                Panel(
                    f"[bold green]{summary}[/bold green]",
                    title="🎉 Task Successfully Completed",
                    border_style="bold green",
                )
            )
        elif event.event_type == SessionEventType.ERROR:
            self.console.print(
                f"[bold red]❌ {event.payload.get('error', 'Unknown error')}[/bold red]"
            )

    def run(
        self,
        target: TargetInfo,
        user_task: str,
        mode: ExecutionMode | None = None,
        max_steps: int | None = None,
    ) -> bool:
        """Execute a single autonomous task bound to ``target`` via :class:`ChatSession`."""
        self.last_steps = 0
        self.last_message = ""
        resolved_mode = mode or self.config.default_mode
        step_budget = max_steps or self.config.max_steps

        self.console.print(
            Panel(
                f"[bold cyan]🎯 Target:[/bold cyan] {target}\n"
                f"[bold green]📋 Task:[/bold green] {user_task}\n"
                f"[bold yellow]⚙️ Mode:[/bold yellow] {resolved_mode.value.upper()}",
                title="🚀 AgentEverywhereFlow Loop Initialized",
            )
        )

        session = ChatSession(
            target=target,
            mode=resolved_mode,
            permission_mode=self.permission_mode,
            app_config=self.config,
            planner_func=self.planner_func,
            enable_streaming=False,
            capturer=self.capturer,
            persist=False,
            allow_conversational_finish=False,
            focus_before_capture=True,
            save_step_screenshots=True,
        )
        if self._client is not None:
            session._client = self._client
        session.add_listener(self._render_event)

        turn = session.execute_turn(user_task, max_steps=step_budget)
        self.last_steps = turn.steps_executed
        self.last_message = turn.response or turn.error or ""
        return bool(turn.success and turn.completed)


__all__ = ["AgentLoop", "extract_codeact_blocks"]
