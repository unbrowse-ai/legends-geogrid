#!/usr/bin/env python3
"""Standing contract: legends-geogrid must be Unbrowse-only (no DataForSEO, Firecrawl, or Playwright)."""

from __future__ import annotations

import py_compile
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TOOLS = REPO / "tools"

REQUIRED_FILES = [
    TOOLS / "unbrowse" / "client.py",
    TOOLS / "unbrowse" / "__init__.py",
    TOOLS / "unbrowse_client.py",
]

FORBIDDEN_PATHS = [
    REPO / "requirements-dataforseo.txt",
    REPO / "requirements-basemaps.txt",
]

FORBIDDEN_RX = re.compile(
    r"api\.dataforseo\.com|legends_dataforseo|legends-dataforseo|"
    r"DATAFORSEO_(?:USERNAME|PASSWORD|LOGIN)|"
    r"api\.firecrawl\.dev|FIRECRAWL_API_KEY|"
    r"\bsync_playwright\b|\bfrom playwright\b|\bimport playwright\b|playwright install",
    re.IGNORECASE,
)


def main() -> int:
    errors: list[str] = []
    for req in REQUIRED_FILES:
        if not req.is_file():
            errors.append(f"MISSING required file: {req.relative_to(REPO)}")
    for path in FORBIDDEN_PATHS:
        if path.exists():
            errors.append(f"FORBIDDEN legacy file still exists: {path.relative_to(REPO)}")

    env_ex = REPO / ".env.example"
    if env_ex.is_file():
        et = env_ex.read_text(encoding="utf-8", errors="ignore")
        for m in FORBIDDEN_RX.finditer(et):
            errors.append(f"FORBIDDEN token {m.group(0)!r} in .env.example")

    py_files = sorted(TOOLS.rglob("*.py"))
    for py in py_files:
        rel = py.relative_to(REPO).as_posix()
        if rel.startswith("tools/unbrowse/"):
            continue
        txt = py.read_text(encoding="utf-8", errors="ignore")
        for m in FORBIDDEN_RX.finditer(txt):
            ln = txt.count("\n", 0, m.start()) + 1
            errors.append(f"FORBIDDEN token {m.group(0)!r} in {rel}:{ln}")
            if len(errors) > 40:
                break
        if len(errors) <= 40:
            try:
                py_compile.compile(str(py), doraise=True)
            except py_compile.PyCompileError as exc:
                errors.append(f"SYNTAX error in {rel}: {exc}")

    if errors:
        print(f"FAIL: legends-geogrid unbrowse-only check found {len(errors)} issue(s):")
        for e in errors[:40]:
            print(f"  - {e}")
        return 1

    print(
        f"PASS: legends-geogrid is Unbrowse-only "
        f"(checked {len(FORBIDDEN_PATHS)} removed legacy requirement files, {len(py_files)} Python files compile cleanly)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
