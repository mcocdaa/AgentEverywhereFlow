#!/usr/bin/env python3
"""Mechanical CI guard for the Four-Layer Repo Documentation Architecture."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LINK_RE = re.compile(r"\[[^\]]+\]\(([^)]+)\)")
SKIP_PREFIXES = ("http://", "https://", "mailto:", "file://", "#")


def resolve_links(md: Path, errors: list[str]) -> set[Path]:
    targets: set[Path] = set()
    for raw in LINK_RE.findall(md.read_text(encoding="utf-8")):
        href = raw.strip().split()[0].split("#", 1)[0]
        if href and not href.startswith(SKIP_PREFIXES):
            target = (md.parent / href).resolve()
            if not target.exists():
                errors.append(f"broken link in {md.relative_to(ROOT)}: {raw}")
            targets.add(target)
    return targets


def main() -> int:
    errors: list[str] = []
    agents = ROOT / "AGENTS.md"
    ledger = ROOT / "docs" / "README.md"

    if not ledger.exists():
        print("FAIL: missing docs/README.md", file=sys.stderr)
        return 1

    if not agents.exists() or ledger.resolve() not in resolve_links(agents, errors):
        errors.append("AGENTS.md missing or does not link to docs/README.md")

    indexed = resolve_links(ledger, errors)
    tracked_all = subprocess.check_output(
        ["git", "ls-files", "docs/"],
        cwd=ROOT,
        text=True,
    ).splitlines()
    tracked_docs = [rel for rel in tracked_all if rel.endswith(".md") and rel != "docs/README.md"]

    for rel in tracked_docs:
        doc = (ROOT / rel).resolve()
        if not doc.exists():
            continue
        resolve_links(doc, errors)
        if doc not in indexed:
            errors.append(f"orphan doc not linked in docs/README.md: {rel}")
        header = "\n".join(doc.read_text(encoding="utf-8").splitlines()[:10])
        if any(key not in header for key in ("Status:", "Authority:")):
            errors.append(f"missing Status:/Authority: in first 10 lines: {rel}")

    if errors:
        print("FAIL:\n- " + "\n- ".join(errors), file=sys.stderr)
        return 1

    print(f"OK: {len(tracked_docs)} tracked docs verified against docs/README.md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
