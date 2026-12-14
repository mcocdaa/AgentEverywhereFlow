"""Daemon discovery metadata (`~/.aef/daemon.json`) and shared Uvicorn lifecycle runner."""

from __future__ import annotations

import atexit
import json
import os
import signal
import socket
import threading
import time
import webbrowser
from collections.abc import Callable
from pathlib import Path
from typing import Any

from agenteverywhereflow.config import get_global_config_dir


def _package_version() -> str:
    from agenteverywhereflow import __version__

    return __version__


def get_daemon_info_file() -> Path:
    """Resolve global ~/.aef/daemon.json discovery metadata path."""
    return get_global_config_dir() / "daemon.json"


def write_daemon_info(
    host: str,
    port: int,
    *,
    pid: int | None = None,
    version: str | None = None,
    path: Path | None = None,
) -> Path:
    """Persist running AEFlow daemon endpoint info to ~/.aef/daemon.json."""
    info_path = path if path is not None else get_daemon_info_file()
    info_path.parent.mkdir(parents=True, exist_ok=True)
    connect_host = "127.0.0.1" if host in ("0.0.0.0", "", "::") else host
    payload = {
        "pid": os.getpid() if pid is None else pid,
        "host": host,
        "port": port,
        "version": version or _package_version(),
        "url": f"http://{connect_host}:{port}",
    }
    info_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return info_path


def read_daemon_info(path: Path | None = None) -> dict[str, Any] | None:
    """Read ~/.aef/daemon.json metadata if present and valid."""
    info_path = path if path is not None else get_daemon_info_file()
    if not info_path.is_file():
        return None
    try:
        data = json.loads(info_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def clear_daemon_info(
    expected_pid: int | None = None,
    path: Path | None = None,
) -> bool:
    """Remove ~/.aef/daemon.json if present (and owned by expected_pid when specified)."""
    info_path = path if path is not None else get_daemon_info_file()
    if not info_path.is_file():
        return False
    if expected_pid is not None:
        existing = read_daemon_info(path=info_path)
        if existing is not None and existing.get("pid") not in (None, expected_pid):
            return False
    try:
        info_path.unlink()
        return True
    except OSError:
        return False


def check_port_available(host: str, port: int) -> tuple[bool, str]:
    """Check if ``(host, port)`` is free to bind. Returns ``(is_free, occupant_description)``."""
    test_host = "127.0.0.1" if host in ("0.0.0.0", "", "localhost") else host
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind((test_host, port))
            return True, ""
        except OSError:
            pass

    occupant_info = ""
    try:
        import psutil

        for conn in psutil.net_connections(kind="inet"):
            if conn.laddr and conn.laddr.port == port and conn.status == psutil.CONN_LISTEN:
                if conn.pid:
                    try:
                        proc = psutil.Process(conn.pid)
                        occupant_info = f"PID {conn.pid} ({proc.name()})"
                    except Exception:
                        occupant_info = f"PID {conn.pid}"
                break
    except Exception:
        pass

    return False, occupant_info


def run_daemon_server(
    *,
    host: str,
    port: int,
    open_browser: bool = False,
    reload: bool = False,
    install_sigint: bool = False,
    on_sigint: Callable[[], None] | None = None,
) -> None:
    """Run the FastAPI dialogue daemon with daemon.json lifecycle management."""
    import uvicorn

    if open_browser:
        connect_host = "127.0.0.1" if host in ("0.0.0.0", "", "::") else host
        url = f"http://{connect_host}:{port}"

        def _open() -> None:
            time.sleep(0.8)
            try:
                webbrowser.open(url)
            except Exception:
                pass

        threading.Thread(target=_open, daemon=True).start()

    current_pid = os.getpid()
    if install_sigint:

        def _sigint_handler(_signum: int, _frame: object) -> None:
            clear_daemon_info(expected_pid=current_pid)
            if on_sigint is not None:
                on_sigint()
            os._exit(0)

        try:
            signal.signal(signal.SIGINT, _sigint_handler)
        except Exception:
            pass

    write_daemon_info(host=host, port=port, pid=current_pid)
    atexit.register(clear_daemon_info, current_pid)

    try:
        uvicorn.run(
            "agenteverywhereflow.server.app:create_app",
            host=host,
            port=port,
            factory=True,
            reload=reload,
            timeout_graceful_shutdown=2,
        )
    except (KeyboardInterrupt, SystemExit):
        clear_daemon_info(expected_pid=current_pid)
        if install_sigint:
            os._exit(0)
        raise
    finally:
        clear_daemon_info(expected_pid=current_pid)
