"""Architecture invariant, OpenAPI contract, and repository hygiene guard tests."""

from __future__ import annotations

import ast
import subprocess
from pathlib import Path

from agenteverywhereflow.server.schemas import CreateSessionRequest
from scripts.export_openapi import render_openapi_json

REPO_ROOT = Path(__file__).resolve().parents[1]
PKG_ROOT = REPO_ROOT / "agenteverywhereflow"

_BINARY_SUFFIXES = {
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".ico",
    ".webp",
    ".woff",
    ".woff2",
    ".ttf",
    ".otf",
    ".zip",
    ".whl",
    ".pdf",
    ".mp4",
}

# Split literals intentionally so raw repository greps stay at zero hits.
_FORBIDDEN_HOST_MARKERS = (
    "/" + "home/" + "mcoc" + "daa",
    "/" + "Us" + "ers/",
    "C:" + "\\" + "Us" + "ers" + "\\",
    "C:" + "\\\\" + "Us" + "ers" + "\\\\",
)


def _iter_imported_symbols(py_file: Path) -> set[tuple[str, str]]:
    tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
    found: set[tuple[str, str]] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found.add((alias.name, "*"))
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            for alias in node.names:
                found.add((mod, alias.name))
    return found


def test_sdk_does_not_import_cli() -> None:
    imports = _iter_imported_symbols(PKG_ROOT / "sdk.py")
    forbidden = {
        (mod, sym)
        for mod, sym in imports
        if mod.startswith("agenteverywhereflow.cli")
        or mod in {"cli", "cli_commands"}
        or sym in {"cli", "cli_commands"}
    }
    assert not forbidden, f"sdk.py must not import CLI modules: {forbidden}"


def test_single_action_backend_boundary() -> None:
    checked_files = (
        PKG_ROOT / "engine" / "python_repl.py",
        PKG_ROOT / "engine" / "guarded.py",
        PKG_ROOT / "session" / "session.py",
        PKG_ROOT / "workflow" / "runner.py",
    )
    for path in checked_files:
        imports = _iter_imported_symbols(path)
        assert ("agenteverywhereflow.actions.coords", "CoordinateProjector") not in imports, (
            f"{path.name} must delegate coordinate projection to ActionBackend"
        )
        assert ("agenteverywhereflow.actions.driver", "driver") not in imports, (
            f"{path.name} must dispatch via ActionBackend, not the global driver singleton"
        )
        assert ("agenteverywhereflow.actions.driver", "*") not in imports, (
            f"{path.name} must not import actions.driver module directly"
        )

    session_tree = ast.parse((PKG_ROOT / "session" / "session.py").read_text(encoding="utf-8"))
    cdp_exec_methods = [
        node.name
        for node in ast.walk(session_tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name.startswith("_execute_cdp_")
    ]
    assert not cdp_exec_methods, f"Unexpected CDP bypass methods in session.py: {cdp_exec_methods}"


def test_dead_vision_pipeline_retired() -> None:
    assert not (PKG_ROOT / "agent" / "vision.py").exists()


def test_openapi_schema_matches_live_app() -> None:
    committed = (REPO_ROOT / "openapi.json").read_text(encoding="utf-8")
    assert committed == render_openapi_json(), (
        "openapi.json is out of sync; regenerate with "
        "`uv run python scripts/export_openapi.py --output openapi.json`"
    )


def test_readme_create_session_payload_is_valid() -> None:
    req = CreateSessionRequest.model_validate(
        {
            "target_id": "window:0x3400012",
            "mode": "minimal",
            "permission_mode": "auto",
        }
    )
    assert req.target_id == "window:0x3400012"
    assert req.mode == "minimal"
    assert req.permission_mode == "auto"


def test_agent_instructions_concise_and_linked() -> None:
    agents_md = REPO_ROOT / "AGENTS.md"
    claude_md = REPO_ROOT / "CLAUDE.md"
    assert agents_md.is_file()
    assert len(agents_md.read_text(encoding="utf-8").splitlines()) <= 80
    assert claude_md.exists()
    assert claude_md.resolve() == agents_md.resolve()


def test_no_host_specific_paths_in_tracked_files() -> None:
    result = subprocess.run(
        ["git", "ls-files", "-z"],
        cwd=REPO_ROOT,
        check=True,
        capture_output=True,
    )
    leaks: list[str] = []
    for raw_rel in result.stdout.split(b"\x00"):
        if not raw_rel:
            continue
        rel = raw_rel.decode("utf-8")
        path = REPO_ROOT / rel
        if not path.is_file() or path.suffix.lower() in _BINARY_SUFFIXES:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        for marker in _FORBIDDEN_HOST_MARKERS:
            if marker in text:
                leaks.append(f"{rel} contains {marker!r}")
    assert not leaks, "Host-specific path leaks detected:\n" + "\n".join(leaks)
