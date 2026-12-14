"""Interactive multi-turn dialogue REPL (`aef chat`)."""

from __future__ import annotations

import datetime
import json
from pathlib import Path

import typer
from rich.markup import escape
from rich.panel import Panel
from rich.table import Table

from agenteverywhereflow.capturer import get_capturer
from agenteverywhereflow.capturer.base import TargetInfo
from agenteverywhereflow.capturer.selector import TargetSelector, resolve_target
from agenteverywhereflow.cli_commands.common import console, print_configuration_error
from agenteverywhereflow.config import ConfigurationError, ExecutionMode, PermissionMode, config
from agenteverywhereflow.session import (
    ChatSession,
    SessionEvent,
    SessionEventType,
    session_manager,
    session_storage,
)
from agenteverywhereflow.workflow import WorkflowExporter


def _render_chat_event(event: SessionEvent) -> None:
    if event.event_type == SessionEventType.REASONING:
        content = str(event.payload.get("content", ""))
        if content.strip():
            console.print(Panel(content, title="🤖 Agent Reasoning", style="cyan"))
    elif event.event_type == SessionEventType.ACTION_PROPOSED:
        action_type = event.payload.get("type", "")
        if action_type == "codeact":
            console.print(
                Panel(
                    str(event.payload.get("code", "")),
                    title=f"⚡ Executing CodeAct Block (Step {event.step})",
                    border_style="yellow",
                )
            )
        elif action_type == "guarded":
            console.print(
                Panel(
                    json.dumps(event.payload.get("payload", {}), indent=2, ensure_ascii=False),
                    title=f"⚡ Executing Guarded Action (Step {event.step})",
                    border_style="yellow",
                )
            )
    elif event.event_type == SessionEventType.ACTION_EXECUTED:
        if event.payload.get("rejected"):
            reason = event.payload.get("reason", "Operator rejected")
            console.print(f"  [bold yellow]⛔ Action Rejected by Operator:[/bold yellow] {reason}")
        else:
            success = event.payload.get("success", False)
            out = str(event.payload.get("output", ""))
            err = str(event.payload.get("error", ""))
            if success:
                console.print("  [bold green]✅ Actions Executed Successfully[/bold green]")
            else:
                console.print(f"  [bold red]❌ Execution Failed:[/bold red] {err}")
            if out.strip():
                console.print(f"  [dim]Output: {escape(out.strip())}[/dim]")
    elif event.event_type in (SessionEventType.MESSAGE, SessionEventType.TALK):
        text = str(event.payload.get("text", "") or event.payload.get("content", ""))
        if text.strip():
            console.print(Panel(text.strip(), title="💬 Agent", border_style="cyan"))
    elif event.event_type == SessionEventType.TASK_COMPLETED:
        if not event.payload.get("conversational"):
            summary = event.payload.get("summary", "Task completed.")
            console.print(
                Panel(
                    f"[bold green]{summary}[/bold green]",
                    title="🎉 Instruction Completed",
                    border_style="bold green",
                )
            )
    elif event.event_type == SessionEventType.ERROR:
        err = event.payload.get("error", "Unknown error")
        console.print(
            Panel(f"[bold red]{err}[/bold red]", title="❌ Session Error", border_style="red")
        )


def chat(
    target_queries: list[str] | None = typer.Option(
        None,
        "--target",
        "-t",
        help="Target ID, native handle, table index, or process/title substring. Can be specified multiple times or comma-separated.",
    ),
    resume: str | None = typer.Option(
        None,
        "--resume",
        "-r",
        help="Resume a saved session by ID or 'latest' to restore dialogue memory and KV cache.",
    ),
    mode: ExecutionMode = typer.Option(
        ExecutionMode.MINIMAL_PYTHON,
        "--mode",
        "-m",
        help="Execution mode (minimal: Python REPL / guarded: atomic JSON)",
    ),
    permission: PermissionMode = typer.Option(
        PermissionMode.AUTO,
        "--permission",
        "-p",
        help="Permission mode: 'auto' (fully autonomous) or 'manual' (operator approval required before every action)",
    ),
    debug: bool = typer.Option(
        False, "--debug", "-d", help="Enable verbose debug logging and diagnostics"
    ),
    max_steps: int | None = typer.Option(
        None,
        "--max-steps",
        "-s",
        help="Max agent action steps allowed per dialogue turn (default: from config)",
    ),
) -> None:
    """Launch an interactive multi-turn dialogue session with the agent bound to a window or display."""
    if debug:
        config.debug = True

    capturer = get_capturer()
    all_targets = capturer.list_targets()

    session: ChatSession
    if resume:
        if resume.lower() in ("latest", "last"):
            found_session = session_manager.get_latest_session()
            if not found_session:
                console.print("[bold red]❌ No existing saved session found to resume.[/bold red]")
                raise typer.Exit(1)
            session = found_session
        else:
            found_session = session_manager.get_session(resume) or session_manager.restore_session(
                resume
            )
            if not found_session:
                console.print(f"[bold red]❌ Saved session '{resume}' not found.[/bold red]")
                raise typer.Exit(1)
            session = found_session
        selected = session.target
        console.print(
            f"[bold green]✓ Successfully resumed session '{session.session_id}'! "
            f"(Turns: {session.turn_count}, Steps: {session.total_steps}, "
            f"KV Cache Hit Rate: {session.token_usage.cache_hit_rate}%)[/bold green]"
        )
    else:
        resolved_targets: list[TargetInfo] = []
        if target_queries:
            raw_queries = [
                q.strip() for item in target_queries for q in item.split(",") if q.strip()
            ]
            for q in raw_queries:
                tgt = resolve_target(all_targets, q)
                if not tgt:
                    console.print(f"[bold red]❌ No target found matching query: '{q}'[/bold red]")
                    console.print(
                        "[dim]Run 'aef list-targets' to view all available Target IDs and indices.[/dim]"
                    )
                    raise typer.Exit(1)
                resolved_targets.append(tgt)
        else:
            selected_single = TargetSelector().interactive_select()
            if not selected_single:
                console.print("[yellow]Dialogue session cancelled.[/yellow]")
                raise typer.Exit(0)
            resolved_targets = [selected_single]

        session = session_manager.create_session(
            targets=resolved_targets, mode=mode, permission_mode=permission
        )
        selected = session.target

    session.add_listener(_render_chat_event)

    targets_info = ""
    if len(session.targets) > 1:
        targets_info = (
            f"\n[bold cyan]🪟 Bound Targets ({len(session.targets)}):[/bold cyan]\n"
            + "\n".join(
                f"  {i}. {t.title} [dim]({t.rect.width}x{t.rect.height}, ID: {t.target_id}){' [ACTIVE]' if t.target_id == selected.target_id else ''}[/dim]"
                for i, t in enumerate(session.targets, 1)
            )
            + "\n"
        )

    console.print(
        Panel(
            f"[bold cyan]🎯 Active Target:[/bold cyan] {selected.title} [dim]({selected.rect.width}x{selected.rect.height})[/dim]\n"
            f"[bold cyan]🆔 Target ID:[/bold cyan] {selected.target_id}"
            f"{targets_info}\n"
            f"[bold cyan]🛡️ Permission:[/bold cyan] [bold magenta]{session.permission_gate.mode.value.upper()}[/bold magenta] [dim](Use /perm to toggle manual approval)[/dim]\n"
            f"[bold cyan]⚙️ Mode:[/bold cyan] {mode.value.upper()}\n\n"
            "[dim]Type instructions or slash commands: /help, /target, /export, /resume, /steps, /perm, /clear, /status, /exit[/dim]",
            title="💬 AgentEverywhereFlow Dialogue Mode",
            border_style="bold blue",
        )
    )

    while True:
        try:
            target_label = selected.title[:12] if selected.title else selected.target_id
            user_input = console.input(f"[bold green]aef [{target_label}] ❯ [/bold green]").strip()
        except (KeyboardInterrupt, EOFError):
            console.print("\n[yellow]Dialogue session closed.[/yellow]")
            break

        if not user_input:
            continue

        if user_input.startswith("/"):
            parts = user_input.split(maxsplit=1)
            cmd = parts[0].lower()
            arg = parts[1].strip() if len(parts) > 1 else ""

            if cmd in ("/exit", "/quit", "/q"):
                console.print("[yellow]Dialogue session ended. Bye![/yellow]")
                break
            elif cmd == "/help":
                console.print(
                    Panel(
                        "[bold cyan]/help[/bold cyan]                - Display this help message\n"
                        "[bold cyan]/target [query][/bold cyan]     - View, switch, add, or remove target windows\n"
                        "[bold cyan]/export [file][/bold cyan]      - Export workflow (.py zero-LLM script or .yaml)\n"
                        "[bold cyan]/resume [id|latest][/bold cyan] - Resume a saved session or list available\n"
                        "[bold cyan]/steps [number][/bold cyan]     - View or adjust max step budget per turn\n"
                        "[bold cyan]/perm [auto|manual][/bold cyan] - Toggle or display permission level\n"
                        "[bold cyan]/status[/bold cyan]              - Show session stats, targets, and viewport info\n"
                        "[bold cyan]/clear[/bold cyan]               - Clear multi-turn history while keeping targets\n"
                        "[bold cyan]/exit[/bold cyan]                - Exit dialogue session",
                        title="💡 Available Slash Commands",
                        border_style="cyan",
                    )
                )
            elif cmd == "/resume":
                if not arg:
                    sessions = session_storage.list_sessions()
                    if not sessions:
                        console.print("[dim]No saved sessions found in ~/.aef/sessions/[/dim]")
                    else:
                        table = Table(title="📁 Available Sessions to Resume")
                        table.add_column("Session ID", style="bold cyan")
                        table.add_column("Target Title", style="green")
                        table.add_column("Turns", justify="right")
                        table.add_column("Steps", justify="right")
                        table.add_column("KV Cache Hit", style="magenta", justify="right")
                        table.add_column("Last Updated", style="dim")
                        for s in sessions[:8]:
                            upd = datetime.datetime.fromtimestamp(s.updated_at).strftime(
                                "%Y-%m-%d %H:%M"
                            )
                            hit_str = (
                                f"{s.token_usage.cache_hit_rate}%"
                                if s.token_usage.prompt_tokens > 0
                                else "N/A"
                            )
                            table.add_row(
                                s.session_id,
                                s.target_title[:24],
                                str(s.turn_count),
                                str(s.total_steps),
                                hit_str,
                                upd,
                            )
                        console.print(table)
                    continue

                target_sess_id = arg.strip()
                resumed_sess: ChatSession | None = None
                if target_sess_id.lower() in ("latest", "last"):
                    resumed_sess = session_manager.get_latest_session()
                else:
                    resumed_sess = session_manager.get_session(
                        target_sess_id
                    ) or session_manager.restore_session(target_sess_id)
                    if not resumed_sess:
                        for s_meta in session_storage.list_sessions():
                            if s_meta.session_id.startswith(target_sess_id):
                                resumed_sess = session_manager.restore_session(s_meta.session_id)
                                break

                if not resumed_sess:
                    console.print(
                        f"[bold red]❌ Saved session '{target_sess_id}' not found.[/bold red]"
                    )
                    continue
                if resumed_sess.session_id == session.session_id:
                    console.print(
                        f"[yellow]Already interacting with session '{session.session_id}'.[/yellow]"
                    )
                    continue

                session.save()
                session.remove_listener(_render_chat_event)
                session = resumed_sess
                selected = session.target
                session.add_listener(_render_chat_event)
                session.capturer.focus(selected)
                console.print(
                    f"[bold green]✓ Successfully switched to session '{session.session_id}'![/bold green]"
                )
            elif cmd == "/perm":
                if arg:
                    try:
                        new_mode = PermissionMode(arg.lower())
                        session.set_permission_mode(new_mode)
                        console.print(
                            f"[bold green]✓ Permission mode updated to: {new_mode.value.upper()}[/bold green]"
                        )
                    except ValueError:
                        console.print(
                            f"[bold red]Invalid mode: '{arg}'. Choose 'auto' or 'manual'.[/bold red]"
                        )
                else:
                    console.print(
                        f"Current permission mode: [bold magenta]{session.permission_gate.mode.value.upper()}[/bold magenta]"
                    )
            elif cmd in ("/target", "/targets"):
                sub_parts = arg.split(maxsplit=1)
                sub_cmd = sub_parts[0].lower() if sub_parts else ""
                sub_arg = sub_parts[1].strip() if len(sub_parts) > 1 else ""
                if not arg or sub_cmd == "list":
                    table = Table(title="🪟 Session Multi-Window Target Pool")
                    table.add_column("No.", justify="right", style="dim")
                    table.add_column("Status", justify="center")
                    table.add_column("Target ID", style="bold cyan")
                    table.add_column("Title", style="green")
                    table.add_column("Resolution")
                    for i, t in enumerate(session.targets, 1):
                        is_active = t.target_id == session.target.target_id
                        table.add_row(
                            str(i),
                            "[bold green]▶ ACTIVE[/bold green]"
                            if is_active
                            else "[dim]STANDBY[/dim]",
                            t.target_id,
                            t.title[:30],
                            f"{t.rect.width}x{t.rect.height}",
                        )
                    console.print(table)
                elif sub_cmd == "add":
                    new_t = resolve_target(capturer.list_targets(), sub_arg) if sub_arg else None
                    if new_t:
                        session.add_target(new_t)
                        console.print(
                            f"[bold green]✓ Target added: '{new_t.title}' ({new_t.target_id})[/bold green]"
                        )
                    else:
                        console.print(f"[bold red]❌ Target '{sub_arg}' not found.[/bold red]")
                elif sub_cmd in ("rm", "remove", "delete"):
                    if sub_arg and session.remove_target(sub_arg):
                        selected = session.target
                        console.print(
                            f"[bold green]✓ Target removed. Active: '{session.target.title}'[/bold green]"
                        )
                    else:
                        console.print(f"[bold red]❌ Cannot remove '{sub_arg}'.[/bold red]")
                else:
                    query = sub_arg if sub_cmd == "switch" else arg
                    session.switch_target(query)
                    selected = session.target
                    capturer.focus(selected)
                    console.print(
                        f"[bold green]✓ Active target switched to: '{selected.title}' ({selected.target_id})[/bold green]"
                    )
            elif cmd == "/export":
                wf_dir = Path.home() / ".aef" / "workflows"
                wf_dir.mkdir(parents=True, exist_ok=True)
                default_name = f"workflow_{session.session_id}"
                wf = WorkflowExporter.from_session(session, name=default_name)
                if not wf.steps:
                    console.print("[yellow]⚠️ No actions recorded in this session yet.[/yellow]")
                    continue
                out_path = Path(arg.strip()) if arg else wf_dir / f"{default_name}.yaml"
                if out_path.suffix.lower() == ".py":
                    saved = WorkflowExporter.export_to_python(wf, out_path)
                else:
                    saved = WorkflowExporter.export_to_yaml(wf, out_path)
                console.print(
                    f"[bold green]✓ Exported workflow to:[/bold green] [cyan]{saved}[/cyan]"
                )
            elif cmd in ("/clear", "/reset"):
                session.reset_history()
                console.print("[bold green]✓ Conversational history reset.[/bold green]")
            elif cmd == "/status":
                curr_steps = max_steps or config.max_steps
                console.print(
                    Panel(
                        f"[bold]Session ID:[/bold] {session.session_id}\n"
                        f"[bold]Active Target:[/bold] {session.target.title} ({session.target.target_id})\n"
                        f"[bold]Turns:[/bold] {session.turn_count} | [bold]Steps:[/bold] {session.total_steps} | [bold]Budget:[/bold] {curr_steps}\n"
                        f"[bold]Permission:[/bold] {session.permission_gate.mode.value.upper()} | [bold]Mode:[/bold] {session.mode.value.upper()}\n"
                        f"[bold]KV Cache Hit Rate:[/bold] {session.token_usage.cache_hit_rate}%",
                        title="📊 Session Diagnostics",
                        border_style="cyan",
                    )
                )
            elif cmd in ("/steps", "/step"):
                if arg:
                    try:
                        new_steps = int(arg)
                        if new_steps <= 0:
                            raise ValueError
                        max_steps = new_steps
                        console.print(f"[bold green]✓ Step budget set to {max_steps}.[/bold green]")
                    except ValueError:
                        console.print("[bold red]❌ Usage: /steps <positive_integer>[/bold red]")
                else:
                    console.print(
                        f"[bold cyan]Current step limit:[/bold cyan] {max_steps or config.max_steps}"
                    )
            else:
                console.print(
                    f"[yellow]Unknown command '{cmd}'. Type /help for assistance.[/yellow]"
                )
            continue

        if not session.config.api_key and not session.planner_func:
            print_configuration_error(
                ConfigurationError("No LLM API key configured for chat session.")
            )
            continue

        console.rule(f"[bold blue]Turn {session.turn_count + 1}[/bold blue]")
        try:
            turn_res = session.execute_turn(user_input, max_steps=max_steps)
        except ConfigurationError as err:
            print_configuration_error(err)
            continue
        if not turn_res.success and turn_res.error:
            console.print(f"[bold red]Turn failed: {turn_res.error}[/bold red]")
        elif not turn_res.completed:
            console.print(
                f"[bold yellow]⚠️ Reached turn step limit ({turn_res.steps_executed} steps). Context preserved.[/bold yellow]"
            )
