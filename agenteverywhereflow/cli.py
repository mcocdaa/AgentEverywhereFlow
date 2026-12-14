"""Command-line interface entrypoint for AgentEverywhereFlow (AEFlow)."""

from __future__ import annotations

import typer
from rich.panel import Panel

from agenteverywhereflow import __version__
from agenteverywhereflow.cli_commands.chat import chat
from agenteverywhereflow.cli_commands.common import (
    CONTEXT_SETTINGS,
    console,
    print_configuration_error,
)
from agenteverywhereflow.cli_commands.server_ui import serve, ui_app
from agenteverywhereflow.cli_commands.session_wf import session_app, workflow_app
from agenteverywhereflow.cli_commands.setup import doctor, init_config, manage_config
from agenteverywhereflow.cli_commands.updater import (
    execute_update,
    resolve_latest_release_tag,
)
from agenteverywhereflow.config import ConfigurationError, ExecutionMode
from agenteverywhereflow.runtime.daemon import (
    clear_daemon_info,
    get_daemon_info_file,
    read_daemon_info,
    write_daemon_info,
)

# Re-exported for tests/callers expecting daemon helpers on cli
_resolve_latest_release_tag = resolve_latest_release_tag

app = typer.Typer(
    name="aef",
    help="AgentEverywhereFlow: Summon an autonomous GUI agent on any screen or window.",
    add_completion=False,
    context_settings=CONTEXT_SETTINGS,
)

app.add_typer(ui_app, name="ui")
app.add_typer(session_app, name="session")
app.add_typer(workflow_app, name="workflow")

app.command(name="config")(manage_config)
app.command(name="init")(init_config)
app.command(name="doctor")(doctor)
app.command(name="chat")(chat)
app.command(name="serve")(serve)


@app.command(name="version")
def version() -> None:
    """Show version and information."""
    console.print(
        Panel(
            f"[bold magenta]AgentEverywhereFlow (AEFlow)[/bold magenta] v{__version__}\n"
            "[cyan]Family: *Flow | Agent on Everywhere[/cyan]",
            title="System Info",
        )
    )


@app.command(name="update")
def update(
    channel: str | None = typer.Option(
        None,
        "--channel",
        "-c",
        help="Specific release tag or branch to update to (default: latest stable release tag)",
    ),
    edge: bool = typer.Option(
        False,
        "--edge",
        "--main",
        "--nightly",
        help="Update to the latest bleeding-edge commit on 'main' branch",
    ),
    force: bool = typer.Option(
        False, "--force", "-f", help="Force reinstall even if already on the latest version"
    ),
) -> None:
    """Update AgentEverywhereFlow to the latest stable release tag (default) or bleeding-edge main."""
    execute_update(
        channel=channel,
        edge=edge,
        force=force,
        resolve_tag_fn=_resolve_latest_release_tag,
    )


app.command(name="upgrade")(update)


@app.command(name="list-targets")
def list_targets(
    displays_only: bool = typer.Option(False, "--displays-only", "-d", help="Only list displays"),
    windows_only: bool = typer.Option(False, "--windows-only", "-w", help="Only list windows"),
) -> None:
    """List all available physical displays and active application windows."""
    from agenteverywhereflow.capturer import get_capturer
    from agenteverywhereflow.capturer.selector import TargetSelector

    capturer = get_capturer()
    targets = capturer.list_targets(
        include_displays=not windows_only,
        include_windows=not displays_only,
    )
    TargetSelector().display_selection_menu(targets)


@app.command(name="move")
def move(
    target_query: str = typer.Argument(
        ...,
        help="Target window ID, title substring, or process name (e.g. 'Chrome' or 'hwnd:0x40960')",
    ),
    to_display: str = typer.Option(
        ...,
        "--to-display",
        "-d",
        help="Destination display ID, number, or title substring (e.g. '2' or 'display:2')",
    ),
) -> None:
    """Move an application window to a specific physical or virtual display."""
    from agenteverywhereflow.capturer import get_capturer
    from agenteverywhereflow.capturer.base import TargetType
    from agenteverywhereflow.capturer.selector import resolve_display, resolve_target

    capturer = get_capturer()
    all_targets = capturer.list_targets()
    tgt = resolve_target(all_targets, target_query)
    if not tgt:
        console.print(f"[bold red]❌ Target window '{target_query}' not found.[/bold red]")
        raise typer.Exit(1)
    if tgt.target_type != TargetType.WINDOW:
        console.print("[bold red]❌ Only window targets can be relocated to a display.[/bold red]")
        raise typer.Exit(1)

    disp = resolve_display(all_targets, to_display)
    if not disp:
        console.print(f"[bold red]❌ Target display '{to_display}' not found.[/bold red]")
        raise typer.Exit(1)

    if capturer.move_window_to_display(tgt, disp):
        console.print(
            f"[bold green]✅ Relocated window '{tgt.title}' to {disp.title} at ({tgt.rect.x}, {tgt.rect.y}).[/bold green]"
        )
    else:
        console.print(
            f"[bold red]❌ Failed to move window '{tgt.title}' to {disp.title}.[/bold red]"
        )
        raise typer.Exit(1)


@app.command(name="summon")
def summon(
    task: str = typer.Option(None, "--task", "-t", help="Task description to execute"),
    mode: ExecutionMode = typer.Option(
        ExecutionMode.MINIMAL_PYTHON,
        "--mode",
        "-m",
        help="Execution mode (minimal: Python REPL / guarded: atomic calls)",
    ),
    debug: bool = typer.Option(
        False, "--debug", "-d", help="Enable verbose debug logging and diagnostics"
    ),
) -> None:
    """Interactive screen-share style target picker and agent summoner."""
    from agenteverywhereflow.agent.loop import AgentLoop
    from agenteverywhereflow.capturer.selector import TargetSelector
    from agenteverywhereflow.config import config

    if debug:
        config.debug = True

    target = TargetSelector().interactive_select()
    if not target:
        console.print("[yellow]Summon cancelled.[/yellow]")
        raise typer.Exit(0)

    if not task:
        task = console.input(
            "[bold green]📝 Enter task for Agent to accomplish: [/bold green]"
        ).strip()
        if not task:
            console.print("[yellow]No task provided, aborting.[/yellow]")
            raise typer.Exit(0)

    loop = AgentLoop()
    try:
        loop.run(target=target, user_task=task, mode=mode)
    except ConfigurationError as err:
        print_configuration_error(err)
        raise typer.Exit(1) from None


@app.command(name="run")
def run(
    target_query: str = typer.Option(
        ...,
        "--target",
        "-t",
        help="Target ID (e.g. hwnd:0x1b0a4, display:1), Table index (e.g. 1), Process, or Title substring",
    ),
    task: str = typer.Option(..., "--task", help="Task description"),
    mode: ExecutionMode = typer.Option(
        ExecutionMode.MINIMAL_PYTHON, "--mode", "-m", help="Execution mode"
    ),
    to_display: str | None = typer.Option(
        None,
        "--to-display",
        "-D",
        help="Optionally relocate the target window to a specific display (e.g. '2' or 'display:2') before running",
    ),
    debug: bool = typer.Option(
        False, "--debug", "-d", help="Enable verbose debug logging and diagnostics"
    ),
) -> None:
    """Directly summon agent onto a matching display or window."""
    from agenteverywhereflow.agent.loop import AgentLoop
    from agenteverywhereflow.capturer import get_capturer
    from agenteverywhereflow.capturer.base import TargetType
    from agenteverywhereflow.capturer.selector import resolve_display, resolve_target
    from agenteverywhereflow.config import config

    if debug:
        config.debug = True

    capturer = get_capturer()
    all_targets = capturer.list_targets()
    selected = resolve_target(all_targets, target_query)
    if not selected:
        console.print(f"[bold red]❌ No target found matching query: '{target_query}'[/bold red]")
        console.print(
            "[dim]Tip: Run 'aef list-targets' to view all available Target IDs, handles, and indices.[/dim]"
        )
        raise typer.Exit(1)

    if to_display and selected.target_type == TargetType.WINDOW:
        disp = resolve_display(all_targets, to_display)
        if disp:
            if capturer.move_window_to_display(selected, disp):
                console.print(
                    f"[bold green]🖥️ Relocated '{selected.title}' to {disp.title} ({selected.rect.x}, {selected.rect.y})[/bold green]"
                )
        else:
            console.print(
                f"[yellow]⚠️ Target display '{to_display}' not found, skipping relocation.[/yellow]"
            )

    if debug:
        handle_hex = f"0x{selected.native_handle:x}" if selected.native_handle else "N/A"
        console.print(
            Panel(
                f"[bold cyan]Query:[/bold cyan] {target_query}\n"
                f"[bold cyan]Matched Target:[/bold cyan] {selected.title}\n"
                f"[bold cyan]Target ID:[/bold cyan] {selected.target_id}\n"
                f"[bold cyan]Native Handle:[/bold cyan] {handle_hex} ({selected.native_handle})\n"
                f"[bold cyan]Bounds:[/bold cyan] ({selected.rect.x}, {selected.rect.y}, {selected.rect.width}, {selected.rect.height})\n"
                f"[bold cyan]Process Name:[/bold cyan] {selected.process_name or 'N/A'}\n"
                f"[bold cyan]Is Minimized:[/bold cyan] {selected.is_minimized}",
                title="🔍 Target Diagnostics (Debug Mode)",
                border_style="magenta",
            )
        )

    loop = AgentLoop()
    try:
        loop.run(target=selected, user_task=task, mode=mode)
    except ConfigurationError as err:
        print_configuration_error(err)
        raise typer.Exit(1) from None


def main() -> None:
    app()


__all__ = [
    "app",
    "clear_daemon_info",
    "console",
    "get_daemon_info_file",
    "main",
    "read_daemon_info",
    "write_daemon_info",
]


if __name__ == "__main__":
    main()
