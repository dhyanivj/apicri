from typing import Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
import requests
from bs4 import BeautifulSoup
import time
import re

app = FastAPI(title="Free Live Cricket API")

# Allow frontend apps on any domain to call this API
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET"],
    allow_headers=["*"],
)

cache = {"data": None, "timestamp": 0}
CACHE_TTL = 20  # Cache for 20 seconds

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
    return {"status": "online", "endpoint": "/api/scores"}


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
