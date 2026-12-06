#!/usr/bin/env python3
"""Unbrowse-only retrieval client for legends-geogrid.

Replaces DataForSEO (Google Maps & organic SERP), Firecrawl (website branding
scrape), and local headless browser automation (basemap capture) with the
vendored official zero-dependency `unbrowse` Python SDK (`./unbrowse`) talking
to a local Unbrowse node (`UNBROWSE_NODE`, default `http://127.0.0.1:7788`).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from unbrowse import Unbrowse, UnbrowseError  # noqa: E402

DEFAULT_NODE_URL = "http://127.0.0.1:7788"
DEFAULT_TIMEOUT = 90
MAX_UNAVAILABLE_RETRIES = 3

GOOGLE_MAPS_GOAL = (
    "Google Maps local business search results near coordinates "
    "(title, category, address, rating, reviews, coordinates, place_id, cid, url)"
)
GOOGLE_ORGANIC_GOAL = (
    "Google organic search results for a keyword "
    "(titles, urls, snippets, people also ask)"
)
GOOGLE_AUTOCOMPLETE_GOAL = "Google search autocomplete suggestions for a keyword"
PAGE_CONTENT_GOAL = "Read page title, text content, headings, and links"

_CHALLENGE_TITLES = (
    "just a moment",
    "attention required",
    "verify you are human",
    "are you a robot",
    "access denied",
    "security check",
    "unusual traffic",
)

_MAPS_DOM_JS = (
    "JSON.stringify((function(){"
    "const out=[]; const seen=new Set();"
    "const links=Array.from(document.querySelectorAll('a[href*=\"/maps/place/\"]'));"
    "for(const a of links){"
    "  const href=a.href||''; if(!href||seen.has(href)) continue;"
    "  const card=a.closest('[role=\"article\"]')||a.parentElement;"
    "  const label=(a.getAttribute('aria-label')||a.innerText||'').trim();"
    "  if(!label||label.length<2) continue;"
    "  seen.add(href);"
    "  const raw=(card?card.innerText:label).replace(/\\s+/g,' ').trim();"
    "  const rm=raw.match(/([0-9]\\.[0-9])\\s*\\(([0-9,]+)\\)/);"
    "  const cm=href.match(/@(-?[0-9]+\\.[0-9]+),(-?[0-9]+\\.[0-9]+)/);"
    "  const dm=href.match(/!3d(-?[0-9]+\\.[0-9]+)!4d(-?[0-9]+\\.[0-9]+)/);"
    "  const cidm=href.match(/0x[0-9a-f]+:0x([0-9a-f]+)/i);"
    "  out.push({"
    "    title: label.slice(0,200),"
    "    url: href,"
    "    raw: raw.slice(0,400),"
    "    rating: rm ? parseFloat(rm[1]) : null,"
    "    votes_count: rm ? parseInt(rm[2].replace(/,/g,''),10) : null,"
    "    latitude: dm ? parseFloat(dm[1]) : (cm ? parseFloat(cm[1]) : null),"
    "    longitude: dm ? parseFloat(dm[2]) : (cm ? parseFloat(cm[2]) : null),"
    "    cid_hex: cidm ? cidm[1] : null"
    "  });"
    "  if(out.length>=40) break;"
    "}"
    "return {title: document.title||'', url: location.href, items: out};"
    "})())"
)

_PAGE_DOM_JS = (
    'JSON.stringify({'
    'title: document.title || "", '
    'url: location.href, '
    'description: (document.querySelector("meta[name=\\"description\\"]") || {}).content || "", '
    'h1: Array.from(document.querySelectorAll("h1")).slice(0,5).map(h=>(h.innerText||"").trim()).filter(Boolean), '
    'links: Array.from(document.querySelectorAll("a[href]")).slice(0,120).map(a=>({text:(a.innerText||"").trim().slice(0,160),url:a.href})).filter(l=>/^https?:/i.test(l.url)), '
    'text: (document.body ? document.body.innerText : "").slice(0,40000)'
    '})'
)

_CRUMB_RE = re.compile(r"(https?://[^\s›]+(?:\s*›\s*[^\s›]+)*)", re.IGNORECASE)
_NOISE_TEXT = re.compile(
    r"^(read more|privacy policy|terms|about|settings|help|feedback|sign in|next|previous|images|videos|news|shopping|maps)$",
    re.IGNORECASE,
)


class UnbrowseGeoError(RuntimeError):
    """Raised when the local Unbrowse node cannot satisfy a scan request."""


def get_node_url() -> str:
    raw = (os.environ.get("UNBROWSE_NODE") or os.environ.get("UNBROWSE_URL") or DEFAULT_NODE_URL).strip()
    parsed = urllib.parse.urlparse(raw)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return DEFAULT_NODE_URL
    return f"{parsed.scheme}://{parsed.netloc}"


def get_agent_token() -> str:
    tok = (os.environ.get("UNBROWSE_AGENT_TOKEN") or "").strip()
    if tok and tok != "your_agent_token_here":
        return tok
    for candidate in (
        shutil.which("unbrowse-node"),
        shutil.which("unbrowse"),
        "/Applications/Unbrowse.app/Contents/MacOS/unbrowse-node",
    ):
        if not candidate or not Path(candidate).is_file():
            continue
        try:
            proc = subprocess.run([candidate, "agent", "token"], text=True, capture_output=True, timeout=5)
            if proc.returncode == 0 and proc.stdout.strip():
                return proc.stdout.strip().splitlines()[-1].strip()
        except Exception:
            continue
    return ""


def get_client(timeout: int = DEFAULT_TIMEOUT) -> Unbrowse:
    return Unbrowse(token=get_agent_token() or None, base_url=get_node_url(), timeout=float(timeout))


def check_health(timeout: int = 15) -> dict[str, Any]:
    url = get_node_url()
    try:
        info = get_client(timeout=timeout).whoami()
        return {
            "ok": True,
            "node_url": url,
            "agent": getattr(info, "agent", ""),
            "browser": getattr(info, "browser", ""),
            "browser_fetch": bool(getattr(info, "browser_fetch", False)),
        }
    except Exception as exc:
        return {"ok": False, "node_url": url, "error": str(exc)}


def _is_challenge(title: str) -> bool:
    low = (title or "").strip().lower()
    return any(tok in low for tok in _CHALLENGE_TITLES)


def _unwrap_eval_json(raw: Any) -> dict[str, Any]:
    val = raw
    for _ in range(3):
        if isinstance(val, dict):
            return val
        if isinstance(val, str):
            s = val.strip()
            if not s:
                return {}
            try:
                val = json.loads(s)
                continue
            except Exception:
                return {"text": s}
        break
    return {}


def parse_location_coordinate(coord: str) -> tuple[float, float, int]:
    parts = [p.strip() for p in (coord or "").split(",") if p.strip()]
    if len(parts) < 2:
        raise ValueError(f"Invalid location_coordinate: {coord!r}")
    lat = float(parts[0])
    lng = float(parts[1])
    zoom = 15
    if len(parts) >= 3:
        z_str = parts[2].rstrip("zZ").strip()
        try:
            zoom = int(float(z_str))
        except ValueError:
            zoom = 15
    return lat, lng, zoom


def _normalize_domain(url: str) -> str | None:
    if not url:
        return None
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    return host or None


def normalize_maps_items(raw_items: list[dict[str, Any]], *, depth: int = 20) -> list[dict[str, Any]]:
    """Convert raw Google Maps DOM/route rows into legends-geogrid `maps_search` item dicts."""
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in raw_items:
        if not isinstance(row, dict):
            continue
        title = str(row.get("title") or row.get("name") or "").strip()
        if not title:
            continue
        key = title.lower()
        if key in seen:
            continue
        seen.add(key)
        rank = len(out) + 1
        cid = row.get("cid")
        if not cid and row.get("cid_hex"):
            try:
                cid = str(int(str(row["cid_hex"]), 16))
            except ValueError:
                cid = None
        rating_val = row.get("rating")
        votes_val = row.get("votes_count")
        rating_obj = None
        if isinstance(rating_val, dict):
            rating_obj = rating_val
        elif rating_val is not None or votes_val is not None:
            rating_obj = {"value": rating_val, "votes_count": votes_val}
        raw_text = str(row.get("raw") or "")
        category = row.get("category")
        address = row.get("address")
        if (not category or not address) and "·" in raw_text:
            segs = [s.strip() for s in raw_text.split("·") if s.strip()]
            if len(segs) >= 2 and not category:
                cand = segs[1]
                if not re.match(r"^\$+", cand) and len(cand) <= 60:
                    category = cand
            if len(segs) >= 3 and not address:
                cand_a = segs[2]
                if len(cand_a) <= 120:
                    address = cand_a
        site_url = str(row.get("website") or "")
        out.append({
            "type": "maps_search",
            "is_paid": False,
            "rank_group": rank,
            "rank_absolute": rank,
            "title": title,
            "category": category,
            "domain": _normalize_domain(site_url) if site_url else row.get("domain"),
            "url": str(row.get("url") or site_url or ""),
            "address": address,
            "rating": rating_obj,
            "cid": cid,
            "place_id": row.get("place_id"),
            "latitude": row.get("latitude"),
            "longitude": row.get("longitude"),
            "source": "unbrowse",
        })
        if len(out) >= depth:
            break
    return out


def _do_with_retry(goal: str, url: str, *, browser: str | None = None, timeout: int = DEFAULT_TIMEOUT) -> tuple[Any, str]:
    client = get_client(timeout=timeout)
    last_exc: Exception | None = None
    for attempt in range(MAX_UNAVAILABLE_RETRIES):
        try:
            kwargs: dict[str, Any] = {
                "url": url,
                "fields": ["*"],
                "wait_ms": min(timeout * 1000, 180000),
            }
            if browser:
                kwargs["browser"] = browser
            res = client.do(goal, **kwargs)
            how = str(getattr(res, "how", "called") or "called")
            if how == "browse":
                raise UnbrowseGeoError(f"Page requires interaction ({getattr(res, 'why', '') or 'browse'})")
            inner = getattr(res, "result", None)
            if not inner or not getattr(inner, "ok", False):
                err = getattr(inner, "error", None) if inner else "empty response"
                raise UnbrowseGeoError(f"Unbrowse call failed: {err}")
            data = inner.data
            if isinstance(data, dict) and _is_challenge(str(data.get("title") or "")):
                raise UnbrowseGeoError(f"Challenge page returned: {data.get('title')!r}")
            return data, how
        except UnbrowseError as exc:
            last_exc = exc
            if (getattr(exc, "code", "") or "").lower() == "unavailable" and attempt + 1 < MAX_UNAVAILABLE_RETRIES:
                time.sleep(1.5 * (attempt + 1))
                continue
            raise UnbrowseGeoError(f"Unbrowse error ({getattr(exc, 'code', 'error')}): {exc}") from exc
    raise UnbrowseGeoError(f"Unbrowse unavailable after retries: {last_exc}")


def _extract_organic_links(data: Any) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    links = data.get("links") if isinstance(data, dict) and isinstance(data.get("links"), list) else []
    for item in links:
        if not isinstance(item, dict):
            continue
        text = re.sub(r"\s+", " ", str(item.get("text") or item.get("title") or "")).strip()
        href = str(item.get("url") or item.get("href") or "").strip()
        if not text or _NOISE_TEXT.match(text):
            continue
        if "google.com/goto" in href or "google.com/url" in href:
            m = _CRUMB_RE.search(text)
            if not m:
                continue
            before = text[:m.start()].strip()
            base = re.split(r"\s*›\s*", m.group(1))[0].rstrip("….")
            if base.startswith(("http://", "https://")) and "google.com" not in base:
                words = before.split()
                if len(words) >= 2 and len(words) % 2 == 0 and words[:len(words)//2] == words[len(words)//2:]:
                    before = " ".join(words[:len(words)//2])
                rows.append({"title": before or base, "url": base, "website": base})
        elif href.startswith(("http://", "https://")) and "google.com" not in (urllib.parse.urlparse(href).hostname or ""):
            rows.append({"title": text, "url": href, "website": href})
    return rows


def maps_search_task(task: dict[str, Any], *, timeout: int = DEFAULT_TIMEOUT) -> dict[str, Any]:
    """Execute one geogrid coordinate task via local Unbrowse node."""
    keyword = str(task.get("keyword") or "").strip()
    coord = str(task.get("location_coordinate") or "0,0,15z")
    depth = int(task.get("depth") or 20)
    hl = str(task.get("language_code") or "en")
    lat, lng, zoom = parse_location_coordinate(coord)
    sampled_at = datetime.now(timezone.utc).isoformat()
    q_enc = urllib.parse.quote_plus(keyword)
    maps_url = f"https://www.google.com/maps/search/{q_enc}/@{lat:.7f},{lng:.7f},{zoom}z?hl={urllib.parse.quote(hl)}"

    items: list[dict[str, Any]] = []
    how = "browse"
    error_msg: str | None = None

    # 1. Try cached browserless Google Maps route first
    try:
        cached, c_how = _do_with_retry(GOOGLE_MAPS_GOAL, maps_url, browser="never", timeout=min(timeout, 20))
        raw_list: list[dict[str, Any]] = []
        if isinstance(cached, dict):
            for k in ("items", "results", "places", "local_results"):
                if isinstance(cached.get(k), list) and cached[k]:
                    raw_list = [x for x in cached[k] if isinstance(x, dict)]
                    break
        elif isinstance(cached, list):
            raw_list = [x for x in cached if isinstance(x, dict)]
        if raw_list:
            items = normalize_maps_items(raw_list, depth=depth)
            how = c_how
    except Exception:
        pass

    # 2. Fall back to Unbrowse node's own browser on Google Maps @lat,lng,zoom
    if not items:
        try:
            client = get_client(timeout=timeout)
            open_reply = client.browse(
                ["open", maps_url],
                site="www.google.com",
                goal=GOOGLE_MAPS_GOAL,
                timeout=min(timeout, 60),
            )
            if getattr(open_reply, "needs_owner", False):
                error_msg = f"Google Maps requires owner interaction: {str(getattr(open_reply, 'output', ''))[:160]}"
            else:
                time.sleep(2.0)
                eval_reply = client.browse(["eval", _MAPS_DOM_JS], site="www.google.com", timeout=min(timeout, 30))
                parsed = _unwrap_eval_json(getattr(eval_reply, "output", ""))
                if _is_challenge(str(parsed.get("title") or "")):
                    error_msg = f"Google Maps returned challenge page: {parsed.get('title')!r}"
                else:
                    raw_items = parsed.get("items") if isinstance(parsed.get("items"), list) else []
                    items = normalize_maps_items(raw_items, depth=depth)
                    how = "browse"
        except Exception as exc:
            error_msg = str(exc)

    # 3. Return structured task envelope (compatible with local_heatmap_poc.extract_items/parse_results)
    if error_msg and not items:
        return {
            "status_code": 50000,
            "status_message": error_msg,
            "source": "unbrowse",
            "how": how,
            "cost": 0.0,
            "time": "0",
            "data": dict(task),
            "result": [],
        }
    return {
        "status_code": 20000,
        "status_message": "Ok.",
        "source": "unbrowse",
        "how": how,
        "cost": 0.0,
        "time": "0",
        "data": dict(task),
        "result": [
            {
                "keyword": keyword,
                "location_coordinate": coord,
                "datetime": sampled_at,
                "check_url": maps_url,
                "items_count": len(items),
                "items": items,
            }
        ],
    }


def organic_search_task(task: dict[str, Any], *, timeout: int = DEFAULT_TIMEOUT) -> dict[str, Any]:
    keyword = str(task.get("keyword") or "").strip()
    depth = int(task.get("depth") or 10)
    url = "https://www.google.com/search?" + urllib.parse.urlencode({"q": keyword, "hl": "en", "gl": "us", "num": min(max(depth, 10), 20)})
    data, how = _do_with_retry(GOOGLE_ORGANIC_GOAL, url, timeout=timeout)
    rows = _extract_organic_links(data)[:depth]
    items = [
        {
            "type": "organic",
            "rank_group": i + 1,
            "rank_absolute": i + 1,
            "title": r["title"],
            "url": r["url"],
            "domain": _normalize_domain(r["url"]),
            "source": "unbrowse",
        }
        for i, r in enumerate(rows)
    ]
    return {
        "status_code": 20000,
        "status_message": "Ok.",
        "source": "unbrowse",
        "how": how,
        "cost": 0.0,
        "tasks": [{"status_code": 20000, "status_message": "Ok.", "cost": 0.0, "data": task, "result": [{"items": items}]}],
    }


def autocomplete(seed: str, *, timeout: int = DEFAULT_TIMEOUT) -> list[str]:
    url = "https://www.google.com/complete/search?" + urllib.parse.urlencode({"client": "firefox", "hl": "en", "gl": "us", "q": seed.strip()})
    data, _ = _do_with_retry(GOOGLE_AUTOCOMPLETE_GOAL, url, timeout=timeout)
    if isinstance(data, list) and len(data) >= 2 and isinstance(data[1], list):
        return [str(s).strip() for s in data[1] if isinstance(s, str) and s.strip()]
    if isinstance(data, dict) and isinstance(data.get("text"), str):
        try:
            parsed = json.loads(data["text"].strip())
            if isinstance(parsed, list) and len(parsed) >= 2 and isinstance(parsed[1], list):
                return [str(s).strip() for s in parsed[1] if isinstance(s, str) and s.strip()]
        except Exception:
            pass
    return []


def scrape_page(url: str, *, include_html: bool = False, timeout: int = 60) -> dict[str, Any]:
    """Fetch rendered website title, text, and optional HTML via Unbrowse (replaces Firecrawl)."""
    if not url.startswith(("http://", "https://")):
        url = f"https://{url}"
    host = urllib.parse.urlparse(url).hostname or ""
    client = get_client(timeout=timeout)
    open_reply = client.browse(["open", url], site=host, goal=PAGE_CONTENT_GOAL, timeout=min(timeout, 60))
    if getattr(open_reply, "needs_owner", False):
        raise UnbrowseGeoError(f"Page requires owner interaction: {str(getattr(open_reply, 'output', ''))[:160]}")
    eval_reply = client.browse(["eval", _PAGE_DOM_JS], site=host, timeout=min(timeout, 30))
    parsed = _unwrap_eval_json(getattr(eval_reply, "output", ""))
    title = str(parsed.get("title") or "").strip()
    if _is_challenge(title):
        raise UnbrowseGeoError(f"Challenge page returned for {url}: {title!r}")
    html_out = ""
    if include_html:
        hr = client.browse(
            ["eval", "(document.documentElement ? document.documentElement.outerHTML : '').slice(0, 80000)"],
            site=host,
            timeout=min(timeout, 30),
        )
        raw_h = getattr(hr, "output", "")
        if isinstance(raw_h, str) and raw_h.startswith('"'):
            try:
                raw_h = json.loads(raw_h)
            except Exception:
                pass
        html_out = str(raw_h or "")
    return {
        "source": "unbrowse",
        "url": str(parsed.get("url") or url),
        "title": title,
        "description": str(parsed.get("description") or "").strip(),
        "text": str(parsed.get("text") or "").strip(),
        "html": html_out,
        "links": parsed.get("links") if isinstance(parsed.get("links"), list) else [],
    }


def screenshot_file(file_url: str, output_path: str | Path, *, timeout: int = 60) -> Path:
    """Render a local HTML/map URL via local Unbrowse node's browser and save a screenshot."""
    out = Path(output_path).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    client = get_client(timeout=timeout)
    client.browse(["open", file_url], site="localhost", goal="Render geogrid street basemap screenshot", timeout=min(timeout, 45))
    time.sleep(1.5)
    client.browse(["screenshot", str(out)], site="localhost", timeout=min(timeout, 30))
    if not out.is_file():
        raise UnbrowseGeoError(f"Unbrowse screenshot did not produce {out}")
    return out
