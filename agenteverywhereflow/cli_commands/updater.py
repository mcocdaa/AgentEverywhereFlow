"""Self-updater command (`aef update` / `aef upgrade`)."""

from __future__ import annotations

import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

from rich.panel import Panel

from agenteverywhereflow import __version__
from agenteverywhereflow.cli_commands.common import console


def resolve_latest_release_tag() -> str | None:
    """Query GitHub releases API for the latest stable release tag."""
    try:
        import httpx

        url = "https://api.github.com/repos/mcocdaa/AgentEverywhereFlow/releases/latest"
        resp = httpx.get(url, timeout=3.0, headers={"User-Agent": "AEFlow-Updater"})
        if resp.status_code == 200:
            tag = resp.json().get("tag_name")
            if tag:
                return str(tag)
        url_tags = "https://api.github.com/repos/mcocdaa/AgentEverywhereFlow/tags"
        resp_tags = httpx.get(url_tags, timeout=3.0, headers={"User-Agent": "AEFlow-Updater"})
        if resp_tags.status_code == 200 and resp_tags.json():
            return str(resp_tags.json()[0].get("name"))
    except Exception:
        pass
    return None


def _run_utf8(cmd: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def _is_windows_shim_lock(err_text: str, combined_output: str) -> bool:
    return (
        sys.platform == "win32"
        and ("os error 32" in err_text or "进程无法访问" in err_text)
        and ("Installed" in combined_output or "+ agenteverywhereflow" in combined_output)
    )


def execute_update(
    *,
    channel: str | None = None,
    edge: bool = False,
    force: bool = False,
    resolve_tag_fn: Callable[[], str | None] = resolve_latest_release_tag,
) -> None:
    """Update AgentEverywhereFlow to the latest stable release tag or bleeding-edge main."""
    target_ref = "main" if edge else (channel or None)
    is_stable = not edge and channel is None

    if is_stable:
        target_ref = resolve_tag_fn() or "main"
    elif not target_ref:
        target_ref = "main"

    console.print(
        Panel(
            f"[bold cyan]🔄 Updating AgentEverywhereFlow[/bold cyan]\n"
            f"[dim]Current version:[/dim] [bold yellow]v{__version__}[/bold yellow]\n"
            f"[dim]Target release:[/dim]  [bold green]{target_ref}[/bold green] "
            f"({'latest stable tag' if is_stable else 'bleeding-edge/custom'})",
            title="AEFlow Self-Updater",
            border_style="cyan",
        )
    )

    norm_curr = f"v{__version__}".lower()
    norm_target = target_ref.lower()
    if is_stable and (norm_curr == norm_target or norm_curr == f"v{norm_target}") and not force:
        console.print(
            f"[bold green]✓ AgentEverywhereFlow is already up to date ({target_ref})![/bold green]\n"
            "[dim]To test the bleeding-edge development build, use: [cyan]aef update --edge[/cyan]\n"
            "To force reinstall the current version, use: [cyan]aef update --force[/cyan][/dim]"
        )
        return

    # 1. Local Git checkout update
    repo_dir = Path(__file__).resolve().parents[2]
    if (repo_dir / ".git").exists() and shutil.which("git"):
        try:
            console.print(
                f"[bold yellow]Found local Git repository at {repo_dir}. Checking out '{target_ref}'...[/bold yellow]"
            )
            _run_utf8(["git", "fetch", "--tags", "origin"], cwd=repo_dir)
            git_cmd = (
                ["git", "pull", "origin", "main"]
                if target_ref == "main"
                else ["git", "checkout", target_ref]
            )
            res = _run_utf8(git_cmd, cwd=repo_dir)
            if res.returncode == 0:
                console.print(
                    f"[bold green]✓ Successfully updated local Git repository to {target_ref}![/bold green]"
                )
                return
        except Exception as exc:
            console.print(f"[dim]Git fallback: {exc}[/dim]")

    # 2. uv tool upgrade / install
    uv_path = shutil.which("uv")
    edge_git_url = "git+https://github.com/mcocdaa/AgentEverywhereFlow.git"
    if uv_path:
        git_install_target = edge_git_url if edge else f"{edge_git_url}@{target_ref}"

        if is_stable:
            console.print(
                "[bold yellow]Upgrading via 'uv tool upgrade agenteverywhereflow' ...[/bold yellow]"
            )
            try:
                res_upg = _run_utf8([uv_path, "tool", "upgrade", "agenteverywhereflow"])
                if res_upg.returncode == 0:
                    msg = res_upg.stdout.strip() or res_upg.stderr.strip()
                    console.print(
                        f"[bold green]✓ Successfully upgraded AgentEverywhereFlow via uv tool upgrade![/bold green]\n{msg}"
                    )
                    return
                err_upg = res_upg.stderr.strip() or res_upg.stdout.strip()
                if _is_windows_shim_lock(err_upg, f"{res_upg.stdout}\n{res_upg.stderr}"):
                    console.print(
                        "[bold green]✓ Successfully upgraded AgentEverywhereFlow via uv tool upgrade![/bold green]\n"
                        "[dim](Package libraries upgraded; active entrypoint shim preserved)[/dim]"
                    )
                    return
                console.print(
                    f"[dim]uv tool upgrade fallback ({err_upg or 'retrying via install'})...[/dim]"
                )
            except Exception as exc:
                console.print(f"[dim]uv tool upgrade error: {exc}[/dim]")

        install_target = git_install_target if (edge or channel) else "agenteverywhereflow"
        console.print(f"[bold yellow]Installing via 'uv tool' ({install_target}) ...[/bold yellow]")

        if sys.platform == "win32":
            res_pip = _run_utf8(
                [
                    uv_path,
                    "pip",
                    "install",
                    "--python",
                    sys.executable,
                    "--upgrade",
                    "--refresh",
                    install_target,
                ]
            )
            if res_pip.returncode == 0:
                console.print(
                    f"[bold green]✓ Successfully updated to {target_ref} via uv![/bold green]"
                )
                return

        try:
            res = _run_utf8([uv_path, "tool", "install", "--force", "--reinstall", install_target])
            if res.returncode == 0:
                msg = res.stdout.strip() or res.stderr.strip()
                console.print(
                    f"[bold green]✓ Successfully updated to {target_ref} via uv tool![/bold green]\n{msg}"
                )
                return
            err_msg = res.stderr.strip() or res.stdout.strip()
            if _is_windows_shim_lock(err_msg, f"{res.stdout}\n{res.stderr}"):
                console.print(
                    f"[bold green]✓ Successfully updated to {target_ref} via uv tool![/bold green]\n"
                    "[dim](Package libraries upgraded; active entrypoint shim preserved)[/dim]"
                )
                return
            if is_stable and install_target == "agenteverywhereflow":
                console.print(
                    f"[dim]PyPI install unavailable ({err_msg}); falling back to {git_install_target} ...[/dim]"
                )
                res_git = _run_utf8(
                    [uv_path, "tool", "install", "--force", "--reinstall", git_install_target]
                )
                if res_git.returncode == 0:
                    msg = res_git.stdout.strip() or res_git.stderr.strip()
                    console.print(
                        f"[bold green]✓ Successfully updated to {target_ref} via GitHub uv tool install![/bold green]\n{msg}"
                    )
                    return
                err_msg = res_git.stderr.strip() or res_git.stdout.strip()
            console.print(f"[yellow]⚠️ uv tool install failed: {err_msg}[/yellow]")
        except Exception as exc:
            console.print(f"[dim]uv tool error: {exc}[/dim]")

    # 3. Fallback to pip or uv pip
    pip_exe = shutil.which("pip") or shutil.which("pip3")
    has_pip = bool(pip_exe)
    if not has_pip:
        try:
            has_pip = _run_utf8([sys.executable, "-m", "pip", "--version"]).returncode == 0
        except Exception:
            has_pip = False

    git_ref_url = f"{edge_git_url}@{target_ref}"
    if has_pip:
        pip_cmd = (
            [pip_exe, "install", "--upgrade", git_ref_url]
            if pip_exe
            else [sys.executable, "-m", "pip", "install", "--upgrade", git_ref_url]
        )
        try:
            console.print(f"[bold yellow]Updating via pip to {target_ref} ...[/bold yellow]")
            res_pip = _run_utf8(pip_cmd)
            if res_pip.returncode == 0:
                console.print(
                    f"[bold green]✓ Successfully updated to {target_ref} via pip![/bold green]"
                )
                return
            console.print(f"[bold red]❌ Pip update failed: {res_pip.stderr.strip()}[/bold red]")
        except Exception as exc:
            console.print(f"[bold red]❌ Pip error: {exc}[/bold red]")
    elif uv_path:
        try:
            console.print(f"[bold yellow]Updating via uv pip to {target_ref} ...[/bold yellow]")
            res_uv_pip = _run_utf8([uv_path, "pip", "install", "--upgrade", git_ref_url])
            if res_uv_pip.returncode == 0:
                console.print(
                    f"[bold green]✓ Successfully updated to {target_ref} via uv pip![/bold green]"
                )
        except Exception as exc:
            console.print(f"[dim]uv pip fallback error: {exc}[/dim]")
