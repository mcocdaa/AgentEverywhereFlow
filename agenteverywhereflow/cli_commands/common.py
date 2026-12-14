"""Shared CLI console, Typer settings, and Rich formatting helpers."""

from __future__ import annotations

from rich.console import Console
from rich.panel import Panel

from agenteverywhereflow.config import ConfigurationError

CONTEXT_SETTINGS = {"help_option_names": ["-h", "--help"]}
console = Console()


def print_configuration_error(err: ConfigurationError) -> None:
    """Render a friendly Rich guidance panel when LLM configuration is missing."""
    console.print(
        Panel(
            f"[bold red]❌ {err}[/bold red]\n\n"
            "[bold cyan]Recommended (Interactive Setup Wizard):[/bold cyan]\n"
            "  [yellow]aef init[/yellow]\n\n"
            "[bold cyan]Alternative (Direct CLI Flags):[/bold cyan]\n"
            '  [yellow]aef config --set-key "sk-your-api-key" --set-base "https://api.openai.com/v1" --set-model "gpt-4o"[/yellow]\n\n'
            "[bold cyan]Or via Environment Variable:[/bold cyan]\n"
            "  [dim]OPENAI_API_KEY / DEEPSEEK_API_KEY / OPENROUTER_API_KEY / OLLAMA_HOST / AEF_API_KEY[/dim]\n\n"
            "[dim]Tip: Run [bold cyan]aef doctor[/bold cyan] to verify your full setup.[/dim]",
            title="🔑 LLM Configuration Required",
            border_style="red",
        )
    )
