#!/usr/bin/env python3
"""Standing contract: live E2E verification of legends-geogrid via local unbrowse-node."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TOOLS = REPO / "tools"


def _resolve_token() -> str:
    tok = (os.environ.get("UNBROWSE_AGENT_TOKEN") or "").strip()
    if tok:
        return tok
    node_bin = "/Applications/Unbrowse.app/Contents/MacOS/unbrowse-node"
    if Path(node_bin).is_file():
        out = subprocess.run([node_bin, "agent", "token"], capture_output=True, text=True, timeout=10)
        if out.returncode == 0 and out.stdout.strip():
            return out.stdout.strip()
    return ""


def main() -> int:
    os.environ.setdefault("UNBROWSE_NODE", "http://127.0.0.1:7788")
    tok = _resolve_token()
    if tok:
        os.environ["UNBROWSE_AGENT_TOKEN"] = tok

    sys.path.insert(0, str(TOOLS))
    try:
        import local_heatmap_poc as lhp
        import unbrowse_client
    except Exception as exc:
        print(f"FAIL: import failed: {exc}")
        return 1

    health = unbrowse_client.check_health()
    if not health.get("ok"):
        print(f"FAIL: local unbrowse-node unreachable: {health}")
        return 1

    # 1. Single-point live Google Maps / local rank query through local_heatmap_poc
    task = {
        "keyword": "coffee shop",
        "location_coordinate": "39.9375000,-75.1636000,15z",
        "language_code": "en",
        "device": "desktop",
        "depth": 10,
        "tag": "r0c0",
    }
    payload = lhp.call_unbrowse_live([task], timeout=60)
    tasks = payload.get("tasks") or []
    if not tasks or tasks[0].get("status_code") != 20000:
        print(f"FAIL: live maps task did not succeed: {payload}")
        return 1
    items, err = lhp.extract_items(tasks[0])
    if err or len(items) < 1:
        print(f"FAIL: live maps returned 0 items (err={err}): {tasks[0]}")
        return 1

    # 2. Live branding page fetch (replaces Firecrawl) via unbrowse_client
    page = unbrowse_client.scrape_page("https://www.rust-lang.org", timeout=60)
    if "rust" not in (page.get("title") or "").lower():
        print(f"FAIL: scrape_page unexpected title: {page.get('title')!r}")
        return 1

    # 3. geogrid_doctor --json confirms Unbrowse readiness
    doc = subprocess.run(
        [sys.executable, str(TOOLS / "geogrid_doctor.py"), "--json"],
        capture_output=True,
        text=True,
        timeout=30,
    )
    if doc.returncode != 0:
        print(f"FAIL: geogrid_doctor exited {doc.returncode}: {doc.stderr[-300:]}")
        return 1

    titles = [str(i.get("title") or "")[:45] for i in items[:4]]
    print(
        f"PASS: legends-geogrid live E2E verified "
        f"(source=unbrowse, maps_items={len(items)}, how={tasks[0].get('how')}, "
        f"sample_places={titles}, scrape_title={page['title']!r}, cost_usd=0.0)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
