"""Export deterministic OpenAPI 3.1 JSON schema for AgentEverywhereFlow.

Usage:
    uv run python scripts/export_openapi.py --output openapi.json
    uv run python scripts/export_openapi.py --check openapi.json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from agenteverywhereflow.server.app import create_app


def render_openapi_json() -> str:
    """Build the FastAPI app and serialize its OpenAPI schema deterministically."""
    app = create_app()
    schema = app.openapi()
    return json.dumps(schema, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Export deterministic AEFlow OpenAPI JSON schema.")
    parser.add_argument(
        "--output",
        "-o",
        type=Path,
        default=Path("openapi.json"),
        help="Destination path for OpenAPI JSON (default: openapi.json)",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify that --output matches the live OpenAPI schema without modifying it.",
    )
    args = parser.parse_args(argv)

    rendered = render_openapi_json()

    if args.check:
        if not args.output.is_file():
            sys.stderr.write(f"OpenAPI schema file not found: {args.output}\n")
            return 1
        existing = args.output.read_text(encoding="utf-8")
        if existing != rendered:
            sys.stderr.write(
                f"OpenAPI schema drift detected in {args.output}. "
                "Regenerate with: uv run python scripts/export_openapi.py\n"
            )
            return 1
        return 0

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(rendered, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
