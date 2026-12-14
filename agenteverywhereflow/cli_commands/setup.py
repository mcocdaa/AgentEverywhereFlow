"""Configuration, onboarding (`aef init`), and diagnostics (`aef doctor`) commands."""

from __future__ import annotations

import importlib.util
import os
import platform
import shutil
import sys
from typing import Any

import typer
from rich.panel import Panel
from rich.table import Table

from agenteverywhereflow.cli_commands.common import console
from agenteverywhereflow.config import (
    PROVIDER_PRESETS,
    get_global_env_file,
    get_masked_config,
    update_env_config,
)
from agenteverywhereflow.config import config as live_config
from agenteverywhereflow.runtime.daemon import read_daemon_info
from agenteverywhereflow.server.webui import get_webui_status


def manage_config(
    set_key: str | None = typer.Option(
        None, "--set-key", "-k", help="Set and persist API key into global ~/.aef/.env"
    ),
    set_base: str | None = typer.Option(
        None, "--set-base", "-b", help="Set and persist Base URL into global ~/.aef/.env"
    ),
    set_model: str | None = typer.Option(
        None, "--set-model", "-m", help="Set and persist Model Name into global ~/.aef/.env"
    ),
) -> None:
    """View current configuration or persist global options in ~/.aef/.env."""
    env_file = get_global_env_file()
    updates: dict[str, Any] = {}
    if set_key is not None:
        updates["api_key"] = set_key.strip()
    if set_base is not None:
        updates["base_url"] = set_base.strip()
    if set_model is not None:
        updates["model_name"] = set_model.strip()

    if updates:
        update_env_config(updates, env_path=env_file)
        console.print(
            f"[bold green]✓ Successfully updated global configuration in {env_file}![/bold green]"
        )

    masked = get_masked_config(live_config)
    key_display = (
        f"[green]{masked['api_key_preview']}[/green]"
        if masked["api_key_set"]
        else "[bold red]Not Configured (Missing — run 'aef init')[/bold red]"
    )

    env_overrides = [
        name
        for name in (
            "AEF_API_KEY",
            "AEF_BASE_URL",
            "AEF_MODEL_NAME",
            "OPENAI_API_KEY",
            "DEEPSEEK_API_KEY",
            "OPENROUTER_API_KEY",
            "OLLAMA_HOST",
        )
        if os.environ.get(name)
    ]
    override_note = (
        f"\n[yellow]⚠️ Active shell env overrides:[/yellow] {', '.join(env_overrides)}"
        if env_overrides
        else ""
    )

    console.print(
        Panel(
            f"[bold cyan]Model Name:[/bold cyan] {masked['model_name']}\n"
            f"[bold cyan]Base URL:[/bold cyan] {masked['base_url']}\n"
            f"[bold cyan]API Key:[/bold cyan] {key_display}\n"
            f"[bold cyan]Global Config File:[/bold cyan] {env_file}\n"
            f"[bold cyan]Screenshots Dir:[/bold cyan] {live_config.screenshot_dir}\n"
            f"[bold cyan]Execution Mode:[/bold cyan] {masked['default_mode']}\n"
            f"[bold cyan]Permission Mode:[/bold cyan] {masked['default_permission']}\n"
            f"[bold cyan]Debug Mode:[/bold cyan] {masked['debug']}"
            f"{override_note}",
            title="⚙️ AgentEverywhereFlow Configuration",
            border_style="cyan",
        )
    )


def init_config(
    provider: str | None = typer.Option(
        None,
        "--provider",
        "-p",
        help="Provider preset: openai, deepseek, openrouter, ollama, or custom",
    ),
    api_key: str | None = typer.Option(
        None,
        "--api-key",
        "-k",
        help="Provider API key (optional for local Ollama)",
    ),
    base_url: str | None = typer.Option(
        None,
        "--base-url",
        "-b",
        help="Custom OpenAI-compatible base URL",
    ),
    model: str | None = typer.Option(
        None,
        "--model",
        "-m",
        help="Vision-LLM model name",
    ),
) -> None:
    """Interactive onboarding wizard to configure your LLM provider in ~/.aef/.env."""
    preset_order = ["openai", "deepseek", "openrouter", "ollama", "custom"]

    console.print(
        Panel(
            "[bold cyan]Welcome to AgentEverywhereFlow (AEFlow) Setup![/bold cyan]\n"
            "[dim]Choose a Vision-LLM provider preset to save credentials to ~/.aef/.env.[/dim]",
            title="✨ AEFlow Quick Init",
            border_style="magenta",
        )
    )

    selected_key: str
    if provider is not None:
        normalized_provider = provider.strip().lower()
        if normalized_provider not in PROVIDER_PRESETS:
            console.print(
                f"[bold red]❌ Unknown provider '{provider}'. "
                f"Choose from: {', '.join(preset_order)}[/bold red]"
            )
            raise typer.Exit(1)
        selected_key = normalized_provider
    else:
        for idx, key in enumerate(preset_order, 1):
            preset = PROVIDER_PRESETS[key]
            endpoint_hint = preset["base_url"] or "custom URL"
            model_hint = preset["model_name"] or "custom model"
            console.print(
                f"  [bold cyan]{idx}.[/bold cyan] [bold]{preset['label']}[/bold] "
                f"[dim]({endpoint_hint} · {model_hint})[/dim]"
            )
        raw_choice = typer.prompt("Select provider [1-5]", default="1").strip().lower()
        if raw_choice.isdigit() and 1 <= int(raw_choice) <= len(preset_order):
            selected_key = preset_order[int(raw_choice) - 1]
        elif raw_choice in PROVIDER_PRESETS:
            selected_key = raw_choice
        else:
            console.print(f"[bold red]❌ Invalid provider choice: '{raw_choice}'[/bold red]")
            raise typer.Exit(1)

    preset = PROVIDER_PRESETS[selected_key]

    resolved_base_url = base_url
    if resolved_base_url is None:
        if selected_key == "custom":
            resolved_base_url = typer.prompt(
                "Enter Base URL (OpenAI-compatible)",
                default="https://api.openai.com/v1",
            ).strip()
        elif selected_key == "ollama":
            resolved_base_url = typer.prompt(
                "Enter Ollama Base URL",
                default=preset["base_url"],
            ).strip()
        else:
            resolved_base_url = preset["base_url"]

    resolved_api_key = api_key
    if resolved_api_key is None:
        if selected_key == "ollama":
            resolved_api_key = "ollama"
        else:
            resolved_api_key = typer.prompt(
                f"Enter {preset['label']} API Key",
                hide_input=True,
            ).strip()

    resolved_model = model
    if resolved_model is None:
        default_model = preset["model_name"] or "gpt-4o"
        resolved_model = typer.prompt(
            "Enter Vision-LLM model name",
            default=default_model,
        ).strip()

    env_file = get_global_env_file()
    updated_cfg = update_env_config(
        {
            "api_key": resolved_api_key,
            "base_url": resolved_base_url,
            "model_name": resolved_model,
        },
        env_path=env_file,
    )
    masked = get_masked_config(updated_cfg)

    console.print(
        Panel(
            f"[bold green]✓ Configuration saved to {env_file}[/bold green]\n\n"
            f"[bold cyan]Provider:[/bold cyan]  {preset['label']}\n"
            f"[bold cyan]Base URL:[/bold cyan]  {masked['base_url']}\n"
            f"[bold cyan]Model:[/bold cyan]     {masked['model_name']}\n"
            f"[bold cyan]API Key:[/bold cyan]   {masked['api_key_preview'] or 'Not Set'}\n\n"
            "[dim]Next steps:[/dim]\n"
            "  • [cyan]aef doctor[/cyan]   — Verify OS capture, input, and API readiness\n"
            "  • [cyan]aef ui[/cyan]       — Launch the browser WebUI Studio\n"
            "  • [cyan]aef summon[/cyan]   — Pick a window/screen and run an autonomous task",
            title="🚀 AEFlow Ready",
            border_style="green",
        )
    )


def doctor() -> None:
    """Run environment diagnostics (Python, OS backend, API config, WebUI, daemon)."""
    table = Table(title="🩺 AgentEverywhereFlow Environment Doctor", show_lines=True)
    table.add_column("Check", style="bold cyan", no_wrap=True)
    table.add_column("Status", justify="center", no_wrap=True)
    table.add_column("Details", style="white")

    py_ver = platform.python_version()
    py_ok = sys.version_info >= (3, 11)
    table.add_row(
        "Python",
        "[bold green]PASS[/bold green]" if py_ok else "[bold red]FAIL[/bold red]",
        f"{py_ver} ({'meets >=3.11' if py_ok else 'requires Python 3.11+'})",
    )

    os_label = f"{platform.system()} {platform.release()} ({platform.machine()})"
    table.add_row("OS", "[bold green]INFO[/bold green]", os_label)

    if sys.platform.startswith("linux"):
        session_type = (os.environ.get("XDG_SESSION_TYPE") or "").strip().lower()
        has_wayland = bool(os.environ.get("WAYLAND_DISPLAY")) or session_type == "wayland"
        has_display = bool(os.environ.get("DISPLAY"))
        has_wmctrl = bool(shutil.which("wmctrl"))
        has_clip = bool(shutil.which("xclip") or shutil.which("xsel"))
        has_xlib = importlib.util.find_spec("Xlib") is not None

        if has_wayland and not has_display:
            disp_status = "[bold yellow]WARN[/bold yellow]"
            disp_detail = (
                "Wayland session detected without X11 DISPLAY. "
                "Switch to Xorg or run inside Docker + Xvfb (`docker compose up -d`)."
            )
        elif has_wayland:
            disp_status = "[bold yellow]WARN[/bold yellow]"
            disp_detail = (
                f"Wayland session (XWayland DISPLAY={os.environ.get('DISPLAY')}). "
                "Native X11 window listing/input works best under an Xorg session or Xvfb."
            )
        elif has_display:
            disp_status = "[bold green]PASS[/bold green]"
            disp_detail = f"X11 active (DISPLAY={os.environ.get('DISPLAY')})"
        else:
            disp_status = "[bold yellow]WARN[/bold yellow]"
            disp_detail = "No DISPLAY env var detected (headless shell). Use `xvfb-run -a ...` for headless X11."
        table.add_row("Linux Display", disp_status, disp_detail)

        missing_tools: list[str] = []
        if not has_wmctrl:
            missing_tools.append("wmctrl")
        if not has_clip:
            missing_tools.append("xclip")
        tools_ok = has_wmctrl and has_clip and has_xlib
        tools_detail = (
            f"wmctrl={'ok' if has_wmctrl else 'missing'}, "
            f"xclip/xsel={'ok' if has_clip else 'missing'}, "
            f"python-xlib={'ok' if has_xlib else 'missing'}"
        )
        if missing_tools:
            tools_detail += (
                f" — install via: sudo apt-get install -y {' '.join(missing_tools)} python3-tk"
            )
        table.add_row(
            "Linux X11 Tools",
            "[bold green]PASS[/bold green]" if tools_ok else "[bold yellow]WARN[/bold yellow]",
            tools_detail,
        )
    elif sys.platform == "darwin":
        has_quartz = importlib.util.find_spec("Quartz") is not None
        has_appkit = importlib.util.find_spec("AppKit") is not None
        mac_ok = has_quartz and has_appkit
        mac_detail = (
            f"Quartz={'ok' if has_quartz else 'missing'}, AppKit={'ok' if has_appkit else 'missing'}. "
            "Grant Screen Recording & Accessibility permissions in "
            "System Settings → Privacy & Security."
        )
        table.add_row(
            "macOS Quartz / TCC",
            "[bold green]PASS[/bold green]" if mac_ok else "[bold yellow]WARN[/bold yellow]",
            mac_detail,
        )
    elif sys.platform == "win32":
        has_win32 = importlib.util.find_spec("win32gui") is not None
        table.add_row(
            "Windows Win32",
            "[bold green]PASS[/bold green]" if has_win32 else "[bold yellow]WARN[/bold yellow]",
            "pywin32 available" if has_win32 else "pywin32 missing — reinstall agenteverywhereflow",
        )

    masked = get_masked_config(live_config)
    api_ok = bool(masked["api_key_set"])
    api_details = (
        f"model={masked['model_name']}, base_url={masked['base_url']}, "
        f"key={masked['api_key_preview']} (config: {get_global_env_file()})"
        if api_ok
        else f"API key missing (model={masked['model_name']}, base_url={masked['base_url']}). Run `aef init`."
    )
    table.add_row(
        "LLM API Config",
        "[bold green]PASS[/bold green]" if api_ok else "[bold yellow]WARN[/bold yellow]",
        api_details,
    )

    ui_st = get_webui_status()
    ui_ok = bool(ui_st.get("installed"))
    ui_source = ui_st.get("source") or ("embedded" if ui_st.get("is_embedded") else "user")
    ui_details = (
        f"source={ui_source}, assets={ui_st.get('asset_count', 0)}, path={ui_st.get('path')}"
        if ui_ok
        else "Not installed — run `aef ui install`"
    )
    table.add_row(
        "WebUI Studio",
        "[bold green]PASS[/bold green]" if ui_ok else "[bold yellow]WARN[/bold yellow]",
        ui_details,
    )

    daemon = read_daemon_info()
    if daemon:
        pid = daemon.get("pid")
        alive = False
        if isinstance(pid, int):
            try:
                import psutil

                alive = psutil.pid_exists(pid)
            except Exception:
                alive = False
        if alive:
            table.add_row(
                "Local Daemon",
                "[bold green]RUNNING[/bold green]",
                f"{daemon.get('url')} (PID {pid}, v{daemon.get('version', '?')})",
            )
        else:
            table.add_row(
                "Local Daemon",
                "[bold yellow]STALE[/bold yellow]",
                f"Stale daemon.json found for PID {pid} ({daemon.get('url')}). Restart with `aef serve`.",
            )
    else:
        table.add_row(
            "Local Daemon",
            "[dim]STOPPED[/dim]",
            "Not running (start with `aef serve` or `aef ui`).",
        )

    console.print(table)
