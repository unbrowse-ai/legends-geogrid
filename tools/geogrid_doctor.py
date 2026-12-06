#!/usr/bin/env python3
"""Local readiness check for legends-geogrid (Unbrowse-only)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

import unbrowse_client  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reports", action="store_true")
    parser.add_argument("--unbrowse", action="store_true")
    parser.add_argument("--basemaps", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    health = unbrowse_client.check_health(timeout=3)
    checks = [
        {
            "status": "ok" if (ROOT / "package.json").is_file() else "fail",
            "label": "repo-root",
            "detail": str(ROOT),
        },
        {
            "status": "ok" if health["ok"] else "warn",
            "label": "unbrowse-node",
            "detail": f"{health['node_url']} ({'reachable' if health['ok'] else health.get('error', 'unreachable')})",
        },
    ]
    payload = {
        "provider": "unbrowse",
        "ok": health["ok"] if args.unbrowse else True,
        "unbrowse": health,
        "checks": checks,
    }
    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        for c in checks:
            print(f"{c['status'].upper():4s} {c['label']}: {c['detail']}")
    return 0 if payload["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
