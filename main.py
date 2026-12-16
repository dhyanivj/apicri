import json
import os
import re
import time
from typing import Optional

from fastapi import Body, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
import requests
from bs4 import BeautifulSoup

app = FastAPI(title="Free Live Cricket API")

# Allow frontend apps on any domain to call this API
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)

cache = {"data": None, "timestamp": 0}
CACHE_TTL = 20  # Cache for 20 seconds
SELECTED_MATCH_FILE = os.path.join(os.path.dirname(__file__), "selected_match.json")
selected_state = {"match_id": None}

COMMON_TEAM_ABBR = {
    "india": "IND",
    "australia": "AUS",
    "england": "ENG",
    "pakistan": "PAK",
    "new zealand": "NZ",
    "south africa": "SA",
    "sri lanka": "SL",
    "west indies": "WI",
    "bangladesh": "BAN",
    "afghanistan": "AFG",
    "ireland": "IRE",
    "zimbabwe": "ZIM",
    "scotland": "SCO",
    "netherlands": "NED",
}

RSS_URL = "https://static.cricinfo.com/rss/livescores.xml"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; CricketScoreBot/1.0)"
}


def parse_match_title(raw_title: str):
    """Splits 'Team A 120/2 v Team B 115/4' into structured fields."""
    parts = re.split(r"\s+v\s+|\s+vs\s+", raw_title, flags=re.IGNORECASE)
    if len(parts) == 2:
        return {"team_1": parts[0].strip(), "team_2": parts[1].strip()}
    return {"team_1": raw_title, "team_2": None}


@app.get("/")
def health_check():
    return {
        "status": "online",
        "endpoint": "/api/scores",
        "watch_ui": "/watch",
        "watch_api": "/api/watch",
    }


def _load_matches():
    """Return (source, updated_seconds_ago, matches) using cache with stale fallback."""
    now = time.time()
    if cache["data"] is not None and (now - cache["timestamp"] < CACHE_TTL):
        return "cache", round(now - cache["timestamp"], 1), cache["data"]

    try:
        response = requests.get(RSS_URL, headers=HEADERS, timeout=10)
        response.raise_for_status()
    except requests.RequestException as e:
        if cache["data"] is not None:
            return "stale_cache", None, cache["data"]
        raise HTTPException(status_code=502, detail=f"Upstream feed error: {str(e)}")

    soup = BeautifulSoup(response.content, "xml")
    matches = []

    for item in soup.find_all("item"):
        title = item.title.text.strip() if item.title else ""
        description = item.description.text.strip() if item.description else ""
        link = item.link.text.strip() if item.link else ""
        guid = item.guid.text.strip() if item.guid else link

        # Extract numeric match ID from URL if available
        match_id_search = re.search(r"/(\d+)\.html", link)
        match_id = match_id_search.group(1) if match_id_search else guid

        teams = parse_match_title(title)

        matches.append({
            "match_id": match_id,
            "raw_title": title,
            "team_1": teams["team_1"],
            "team_2": teams["team_2"],
            "status_summary": description,
            "url": link,
        })

    cache["data"] = matches
    cache["timestamp"] = now
    return "live", None, matches


@app.get("/api/scores")
def get_live_scores(
    team: Optional[str] = Query(default=None, description="Case-insensitive team name filter"),
):
    source, updated_seconds_ago, matches = _load_matches()

    if team and team.strip():
        needle = team.strip().lower()
        matches = [
            m for m in matches
            if needle in (m["team_1"] or "").lower()
            or needle in (m["team_2"] or "").lower()
            or needle in (m["raw_title"] or "").lower()
        ]

    payload = {"source": source, "count": len(matches), "matches": matches}
    if updated_seconds_ago is not None:
        payload["updated_seconds_ago"] = updated_seconds_ago
    return payload


@app.get("/api/scores/{match_id}")
def get_match_by_id(match_id: str):
    source, updated_seconds_ago, matches = _load_matches()
    match = next((m for m in matches if m["match_id"] == match_id), None)
    if match is None:
        raise HTTPException(status_code=404, detail=f"Match '{match_id}' not found")

    payload = {"source": source, "match": match}
    if updated_seconds_ago is not None:
        payload["updated_seconds_ago"] = updated_seconds_ago
    return payload


def _load_selected_match_id() -> Optional[str]:
    if selected_state["match_id"] is not None:
        return selected_state["match_id"] or None
    if os.path.exists(SELECTED_MATCH_FILE):
        try:
            with open(SELECTED_MATCH_FILE, "r", encoding="utf-8") as f:
                mid = json.load(f).get("match_id")
                selected_state["match_id"] = mid or ""
                return mid or None
        except (OSError, ValueError):
            pass
    return None


def _save_selected_match_id(match_id: Optional[str]) -> Optional[str]:
    normalized = (match_id or "").strip() or None
    selected_state["match_id"] = normalized or ""
    try:
        with open(SELECTED_MATCH_FILE, "w", encoding="utf-8") as f:
            json.dump({"match_id": normalized}, f)
    except OSError:
        pass
    return normalized


def _abbreviate_team_score(team_str: Optional[str], max_len: int = 13) -> str:
    """Format 'West Indies Women 241/9' into compact watch text like 'WI-W 241/9'."""
    if not team_str:
        return ""
    s = " ".join(team_str.strip().split())
    parts = re.match(r"^(.*?)(\s+\d[\d/&*\s]*)$", s)
    if parts:
        name = parts.group(1).strip()
        score = re.sub(r"\s+", "", parts.group(2))
    else:
        name, score = s, ""

    lower_name = name.lower()
    is_women = " women" in lower_name
    base_name = re.sub(r"\s+women\b", "", lower_name).strip()

    if base_name in COMMON_TEAM_ABBR:
        abbr = COMMON_TEAM_ABBR[base_name] + ("-W" if is_women else "")
    else:
        words = [w for w in name.split() if w]
        if len(words) >= 2:
            abbr = "".join(w[0].upper() for w in words[:3])
        else:
            abbr = name[:4].upper()

    combined = f"{abbr} {score}".strip() if score else abbr
    return combined[:max_len]


def _pick_watch_match(matches: list, explicit_match_id: Optional[str] = None):
    target_id = explicit_match_id or _load_selected_match_id()
    if target_id:
        found = next((m for m in matches if m["match_id"] == target_id), None)
        if found is not None:
            return found, target_id
    return (matches[0] if matches else None), target_id


def _build_watch_response(source: str, matches: list, explicit_match_id: Optional[str] = None):
    match, selected_id = _pick_watch_match(matches, explicit_match_id)
    if match is None:
        upper_text = "NO LIVE"
        lower_text = "MATCHES"
        match_id = None
        raw_title = "No live matches"
    else:
        upper_text = _abbreviate_team_score(match.get("team_1")) or "CRICKET"
        lower_text = _abbreviate_team_score(match.get("team_2")) or "LIVE"
        match_id = match["match_id"]
        raw_title = match["raw_title"]

    gb_payload = {
        "push": {
            "set": {
                "widgetCustom0._.config.upper_text": upper_text,
                "widgetCustom0._.config.lower_text": lower_text,
            }
        }
    }
    return {
        "source": source,
        "selected_match_id": selected_id,
        "active_match_id": match_id,
        "raw_title": raw_title,
        "upper_text": upper_text,
        "lower_text": lower_text,
        "gadgetbridge_payload": gb_payload,
        "gadgetbridge_json": json.dumps(gb_payload, separators=(",", ":")),
    }


@app.get("/api/watch")
def get_watch_score(
    match_id: Optional[str] = Query(default=None, description="Optional override match_id"),
):
    source, _, matches = _load_matches()
    return _build_watch_response(source, matches, match_id)


@app.post("/api/watch/select")
def select_watch_match(
    payload: Optional[dict] = Body(default=None),
    match_id: Optional[str] = Query(default=None),
):
    chosen = match_id if match_id is not None else (payload or {}).get("match_id")
    saved_id = _save_selected_match_id(chosen)
    source, _, matches = _load_matches()
    res = _build_watch_response(source, matches)
    res["saved_match_id"] = saved_id
    return res


WATCH_HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width,initial-scale=1" />
  <title>Fossil Watch Cricket Picker</title>
  <style>
    :root { color-scheme: dark; }
    body { font-family: system-ui, -apple-system, sans-serif; background: #0f1115; color: #eef1f5; margin: 0; padding: 16px; }
    .wrap { max-width: 640px; margin: 0 auto; }
    h1 { font-size: 1.25rem; margin: 0 0 12px; }
    .preview { background: #181c23; border: 1px solid #2b3240; border-radius: 14px; padding: 14px; margin-bottom: 14px; display: flex; align-items: center; justify-content: space-between; gap: 12px; }
    .dial { width: 92px; height: 92px; border-radius: 50%; background: #000; border: 2px solid #4d5668; display: flex; flex-direction: column; align-items: center; justify-content: center; text-align: center; flex-shrink: 0; font-weight: 700; font-size: 0.78rem; line-height: 1.25; }
    .meta { font-size: 0.9rem; color: #b5becd; }
    .meta strong { color: #fff; display: block; margin-bottom: 4px; }
    .controls { display: flex; gap: 8px; margin-bottom: 12px; }
    input { flex: 1; padding: 10px 12px; border-radius: 10px; border: 1px solid #2b3240; background: #181c23; color: #fff; font-size: 0.95rem; }
    button { padding: 9px 12px; border-radius: 10px; border: 0; background: #2d6cdf; color: #fff; font-weight: 600; cursor: pointer; }
    button.secondary { background: #2b3240; }
    button.active { background: #1f8b4c; }
    .card { background: #181c23; border: 1px solid #252b36; border-radius: 12px; padding: 12px; margin-bottom: 8px; display: flex; align-items: center; justify-content: space-between; gap: 10px; }
    .card.selected { border-color: #1f8b4c; }
    .title { font-size: 0.95rem; font-weight: 600; }
    .sub { font-size: 0.8rem; color: #8c96a8; margin-top: 2px; }
  </style>
</head>
<body>
  <div class="wrap">
    <h1>Fossil Watch — Live Cricket Picker</h1>
    <div class="preview">
      <div class="dial">
        <div id="pUpper">...</div>
        <div id="pLower">...</div>
      </div>
      <div class="meta">
        <strong id="pTitle">Loading...</strong>
        <span id="pMode"></span>
      </div>
    </div>
    <div class="controls">
      <input id="search" type="search" placeholder="Filter by team (e.g. India, Karnataka)..." oninput="render()" />
      <button class="secondary" onclick="selectMatch('')">Auto</button>
    </div>
    <div id="list"></div>
  </div>
  <script>
    let allMatches = [];
    let selectedId = null;

    async function load() {
      const [scoresRes, watchRes] = await Promise.all([
        fetch('/api/scores').then(r => r.json()),
        fetch('/api/watch').then(r => r.json())
      ]);
      allMatches = scoresRes.matches || [];
      applyWatchState(watchRes);
      render();
    }

    function applyWatchState(w) {
      selectedId = w.selected_match_id;
      document.getElementById('pUpper').textContent = w.upper_text || '';
      document.getElementById('pLower').textContent = w.lower_text || '';
      document.getElementById('pTitle').textContent = w.raw_title || '';
      document.getElementById('pMode').textContent = selectedId ? ('Pinned ID: ' + selectedId) : 'Auto (Top live match)';
    }

    async function selectMatch(id) {
      const res = await fetch('/api/watch/select', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({match_id: id})
      }).then(r => r.json());
      applyWatchState(res);
      render();
    }

    function render() {
      const q = document.getElementById('search').value.trim().toLowerCase();
      const filtered = allMatches.filter(m => !q || (m.raw_title || '').toLowerCase().includes(q));
      document.getElementById('list').innerHTML = filtered.map(m => {
        const isSel = selectedId === m.match_id;
        return `<div class="card ${isSel ? 'selected' : ''}">
          <div>
            <div class="title">${m.raw_title}</div>
            <div class="sub">ID: ${m.match_id}</div>
          </div>
          <button class="${isSel ? 'active' : ''}" onclick="selectMatch('${m.match_id}')">${isSel ? 'Pinned' : 'Watch'}</button>
        </div>`;
      }).join('') || '<div class="sub">No matches found.</div>';
    }

    load();
  </script>
</body>
</html>"""


@app.get("/watch", response_class=HTMLResponse)
def watch_picker_ui():
    return WATCH_HTML
