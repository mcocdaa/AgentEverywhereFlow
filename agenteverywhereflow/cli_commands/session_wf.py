"""Session (`aef session`) and Workflow (`aef workflow`) CLI sub-apps."""

from __future__ import annotations

import datetime
import json
from pathlib import Path

import typer
import yaml
from rich.panel import Panel
from rich.table import Table

from agenteverywhereflow.cli_commands.common import CONTEXT_SETTINGS, console

session_app = typer.Typer(
    name="session",
    help="Manage persistent dialogue sessions, trajectory history, and audit exports.",
    add_completion=False,
    context_settings=CONTEXT_SETTINGS,
)

workflow_app = typer.Typer(
    name="workflow",
    help="Record, export, and replay automated GUI workflows without LLM tokens.",
    add_completion=False,
    context_settings=CONTEXT_SETTINGS,
)


@session_app.command(name="list")
def list_saved_sessions() -> None:
    """List all persisted sessions with turns, steps, and KV cache statistics."""
    from agenteverywhereflow.session import session_storage

    sessions = session_storage.list_sessions()
    if not sessions:
        console.print("[dim]No saved sessions found in ~/.aef/sessions/[/dim]")
        return

    table = Table(title="📁 Persisted AEFlow Dialogue Sessions")
    table.add_column("Session ID", style="bold cyan")
    table.add_column("Target Title", style="green")
    table.add_column("Turns", justify="right")
    table.add_column("Steps", justify="right")
    table.add_column("KV Cache Hit", style="magenta", justify="right")
    table.add_column("Permission", style="yellow")
    table.add_column("Last Updated", style="dim")

    for s in sessions:
        upd = datetime.datetime.fromtimestamp(s.updated_at).strftime("%Y-%m-%d %H:%M")
        hit_str = f"{s.token_usage.cache_hit_rate}%" if s.token_usage.prompt_tokens > 0 else "N/A"
        table.add_row(
            s.session_id,
            s.target_title[:24],
            str(s.turn_count),
            str(s.total_steps),
            hit_str,
            s.permission_mode.upper(),
            upd,
        )
    console.print(table)


@session_app.command(name="show")
def show_session(session_id: str) -> None:
    """Display detailed trajectory and token statistics for a session."""
    from agenteverywhereflow.session import session_storage

    meta = session_storage.load_metadata(session_id)
    if not meta:
        console.print(f"[bold red]Session '{session_id}' not found.[/bold red]")
        raise typer.Exit(1)

    created = datetime.datetime.fromtimestamp(meta.created_at).strftime("%Y-%m-%d %H:%M:%S")
    updated = datetime.datetime.fromtimestamp(meta.updated_at).strftime("%Y-%m-%d %H:%M:%S")

    console.print(
        Panel(
            f"[bold cyan]Session ID:[/bold cyan] {meta.session_id}\n"
            f"[bold cyan]Target:[/bold cyan] {meta.target_title} ({meta.target_id})\n"
            f"[bold cyan]Permission:[/bold cyan] {meta.permission_mode.upper()} | [bold cyan]Mode:[/bold cyan] {meta.mode.upper()}\n"
            f"[bold cyan]Turns Completed:[/bold cyan] {meta.turn_count} | [bold cyan]Total Steps:[/bold cyan] {meta.total_steps}\n"
            f"[bold cyan]Tokens:[/bold cyan] Prompt={meta.token_usage.prompt_tokens}, Cached={meta.token_usage.cached_prompt_tokens} (Hit Rate: [bold green]{meta.token_usage.cache_hit_rate}%[/bold green]), Completion={meta.token_usage.completion_tokens}\n"
            f"[bold cyan]Timeline:[/bold cyan] Created={created} | Updated={updated}\n"
            f"[bold cyan]Status:[/bold cyan] {meta.state.upper()}",
            title=f"📋 Session Audit Record: {session_id}",
            border_style="cyan",
        )
    )


@session_app.command(name="delete")
def delete_session(session_id: str) -> None:
    """Delete a saved session and its trajectory from disk."""
    from agenteverywhereflow.session import session_storage

    if session_storage.delete_session(session_id):
        console.print(
            f"[bold green]✓ Session '{session_id}' deleted from ~/.aef/sessions/[/bold green]"
        )
    else:
        console.print(f"[bold red]❌ Failed to delete session '{session_id}'.[/bold red]")


@session_app.command(name="export")
def export_session(
    session_id: str,
    output: str | None = typer.Option(None, "--output", "-o", help="Target output file path"),
) -> None:
    """Export complete session trajectory and metadata to JSON file."""
    from agenteverywhereflow.session import session_storage

    meta = session_storage.load_metadata(session_id)
    if not meta:
        console.print(f"[bold red]Session '{session_id}' not found.[/bold red]")
        raise typer.Exit(1)

    messages = session_storage.load_messages(session_id)
    export_payload = {"metadata": meta.model_dump(), "trajectory": messages}

    out_path = Path(output) if output else Path(f"session_export_{session_id}.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(export_payload, f, indent=2, ensure_ascii=False)

    console.print(
        f"[bold green]✓ Session '{session_id}' exported to {out_path.resolve()}[/bold green]"
    )


@workflow_app.command(name="list")
def list_workflows() -> None:
    """List all saved workflows in ~/.aef/workflows/."""
    wf_dir = Path.home() / ".aef" / "workflows"
    if not wf_dir.exists():
        console.print("[dim]No saved workflows found in ~/.aef/workflows/[/dim]")
        return

    files = sorted(
        [f for f in wf_dir.iterdir() if f.is_file() and f.suffix in (".yaml", ".yml", ".py")],
        key=lambda x: x.stat().st_mtime,
        reverse=True,
    )
    if not files:
        console.print("[dim]No saved workflows found in ~/.aef/workflows/[/dim]")
        return

    table = Table(title="⚡ AEFlow Automated Workflows (~/.aef/workflows/)")
    table.add_column("Filename", style="bold cyan", no_wrap=True)
    table.add_column("Format", style="magenta")
    table.add_column("Workflow Name", style="green")
    table.add_column("Steps", justify="right")
    table.add_column("Targets", style="yellow")
    table.add_column("Last Modified", style="dim")

    for f in files:
        mtime = datetime.datetime.fromtimestamp(f.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
        fmt = f.suffix.lstrip(".").upper()
        wf_name = f.stem
        steps_count = "N/A"
        targets_str = "N/A"

        if f.suffix in (".yaml", ".yml"):
            try:
                with open(f, encoding="utf-8") as yf:
                    data = yaml.safe_load(yf)
                wf_name = data.get("name", f.stem)
                steps_count = str(len(data.get("steps", [])))
                tgts = [t.get("title", "") for t in data.get("targets", [])]
                targets_str = ", ".join(t[:15] for t in tgts) if tgts else "None"
            except Exception:
                pass
        elif f.suffix == ".py":
            steps_count = "Script"
            targets_str = "Python Replay"

        table.add_row(f.name, fmt, wf_name[:24], steps_count, targets_str[:30], mtime)

    console.print(table)
    console.print("[dim]Replay with: [bold cyan]aef workflow play <filename>[/bold cyan][/dim]")


@workflow_app.command(name="export")
def export_workflow_cmd(
    session_id: str = typer.Argument(..., help="Session ID to export"),
    output: str | None = typer.Option(
        None, "--output", "-o", help="Target output file path (.yaml or .py)"
    ),
    format: str = typer.Option(
        "yaml",
        "--format",
        "-f",
        help="Export format: 'yaml' (declarative) or 'py' (standalone script)",
    ),
) -> None:
    """Export a saved session trajectory to a standalone Python script or YAML workflow."""
    from agenteverywhereflow.session import session_manager
    from agenteverywhereflow.workflow import WorkflowExporter

    session = session_manager.get_session(session_id) or session_manager.restore_session(session_id)
    if not session:
        console.print(f"[bold red]❌ Session '{session_id}' not found.[/bold red]")
        raise typer.Exit(1)

    wf = WorkflowExporter.from_session(session)
    if not wf.steps:
        console.print(f"[yellow]⚠️ No action steps recorded in session '{session_id}'.[/yellow]")
        raise typer.Exit(0)

    wf_dir = Path.home() / ".aef" / "workflows"
    wf_dir.mkdir(parents=True, exist_ok=True)

    fmt = format.lower().strip()
    if output:
        out_path = Path(output)
    else:
        ext = ".py" if fmt == "py" else ".yaml"
        out_path = wf_dir / f"workflow_{session_id}{ext}"

    if out_path.suffix.lower() == ".py" or fmt == "py":
        saved = WorkflowExporter.export_to_python(wf, out_path)
        console.print(
            f"[bold green]✓ Standalone zero-LLM Python script exported to:[/bold green] [cyan]{saved.resolve()}[/cyan]"
        )
        console.print(f"[dim]Run directly with: [bold]python {saved}[/bold][/dim]")
    else:
        saved = WorkflowExporter.export_to_yaml(wf, out_path)
        console.print(
            f"[bold green]✓ Declarative YAML workflow exported to:[/bold green] [cyan]{saved.resolve()}[/cyan]"
        )
        console.print(f"[dim]Replay with: [bold]aef workflow play {saved}[/bold][/dim]")


@workflow_app.command(name="play")
def play_workflow_cmd(
    workflow: str = typer.Argument(
        ..., help="Path to workflow YAML file or name in ~/.aef/workflows/"
    ),
    speed: float = typer.Option(
        1.0, "--speed", "-s", help="Playback speed multiplier (e.g. 1.5, 2.0)"
    ),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="Simulate replay without injecting actual input events"
    ),
) -> None:
    """Replay an automated workflow deterministically with coordinate projection."""
    from agenteverywhereflow.workflow import WorkflowRunner

    wf_path = Path(workflow)
    if not wf_path.exists():
        candidate = Path.home() / ".aef" / "workflows" / workflow
        if candidate.exists():
            wf_path = candidate
        elif candidate.with_suffix(".yaml").exists():
            wf_path = candidate.with_suffix(".yaml")
        elif candidate.with_suffix(".yml").exists():
            wf_path = candidate.with_suffix(".yml")

    if not wf_path.exists():
        console.print(f"[bold red]❌ Workflow file '{workflow}' not found.[/bold red]")
        raise typer.Exit(1)

    runner = WorkflowRunner(console=console)
    res = runner.play(wf_path, speed=speed, dry_run=dry_run)
    if not res.success:
        raise typer.Exit(1)
