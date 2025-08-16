
# fpl_proxy.py
#
# Minimal FPL proxy for Custom GPT Actions.
# - No auth required (only public FPL endpoints used)
# - Defaults wired to your League ID and Entry ID via env vars
#
# Deploy: pip install fastapi uvicorn requests
# Start:  uvicorn fpl_proxy:app --host 0.0.0.0 --port $PORT
#
import os
import functools
from fastapi import FastAPI, Query
from pydantic import BaseModel
import requests
from typing import Optional, List, Dict

BASE = "https://fantasy.premierleague.com/api"
DEFAULT_LEAGUE = int(os.getenv("DEFAULT_LEAGUE", "986900"))
DEFAULT_ENTRY = int(os.getenv("DEFAULT_ENTRY", "7222176"))

app = FastAPI(title="FPL Proxy for Custom GPT", version="1.0.0", description="Public FPL API proxy tailored for your league.")

def j(url: str):
    r = requests.get(url, timeout=25)
    r.raise_for_status()
    return r.json()

@functools.lru_cache(maxsize=1)
def bootstrap():
    return j(f"{BASE}/bootstrap-static/")

def current_gw() -> int:
    return next(e["id"] for e in bootstrap()["events"] if e["is_current"])

def next_gw() -> int:
    cur = current_gw()
    events = bootstrap()["events"]
    nxt = next((e["id"] for e in events if e["id"] > cur and not e["finished"]), cur + 1)
    return nxt

def league_entries(league_id: int):
    page, out = 1, []
    while True:
        d = j(f"{BASE}/leagues-classic/{league_id}/standings?page_standings={page}")
        out += d["standings"]["results"]
        if not d["standings"]["has_next"]:
            break
        page += 1
    return [{"entry": r["entry"], "entry_name": r["entry_name"], "player_name": r["player_name"]} for r in out]

class LiveRow(BaseModel):
    team: str
    manager: str
    entry_id: int
    gw_live: int
    hits: int
    captain: str
    chip: str
    total_proj: int

class LiveBoard(BaseModel):
    gw: int
    leaders: List[LiveRow]

@app.get("/health")
def health():
    return {"ok": True}

@app.get("/state")
def state():
    ev = bootstrap()["events"]
    cur = next(e for e in ev if e["is_current"])
    nxt = next((e for e in ev if not e["finished"] and e["id"] > cur["id"]), None)
    return {
        "current_gw": cur["id"],
        "deadline_time": cur["deadline_time"],
        "chip_playable": ["wildcard", "freehit", "benchboost", "triplecaptain"],
        "next_gw": nxt["id"] if nxt else None,
        "next_deadline": nxt["deadline_time"] if nxt else None,
    }

@app.get("/liveboard", response_model=LiveBoard)
def liveboard(league_id: int = DEFAULT_LEAGUE):
    gw = current_gw()
    live = j(f"{BASE}/event/{gw}/live/")["elements"]
    live_pts = {p["id"]: p["stats"]["total_points"] for p in live}
    names = {e["id"]: e["web_name"] for e in bootstrap()["elements"]}
    table = []
    for m in league_entries(league_id):
        hist = j(f"{BASE}/entry/{m['entry']}/history/")
        # points before this GW
        prev = [r for r in hist["current"] if r["event"] < gw]
        prev_total = prev[-1]["total_points"] if prev else 0
        cur_row = next((r for r in hist["current"] if r["event"] == gw), None)
        hits = cur_row.get("event_transfers_cost", 0) if cur_row else 0
        picks = j(f"{BASE}/entry/{m['entry']}/event/{gw}/picks/")
        gw_live = sum(live_pts.get(p["element"], 0) * p["multiplier"] for p in picks.get("picks", []))
        cap_el = next((p["element"] for p in picks.get("picks", []) if p.get("is_captain")), None)
        cap = names.get(cap_el, "-")
        chip = picks.get("active_chip") or "-"
        total_now = prev_total + gw_live - hits
        table.append({
            "team": m["entry_name"],
            "manager": m["player_name"],
            "entry_id": m["entry"],
            "gw_live": gw_live,
            "hits": hits,
            "captain": cap,
            "chip": chip,
            "total_proj": total_now,
        })
    table.sort(key=lambda r: r["total_proj"], reverse=True)
    return {"gw": gw, "leaders": table}

@app.get("/picks")
def picks(entry_id: int = DEFAULT_ENTRY, gw: Optional[int] = None):
    gw = gw or current_gw()
    return j(f"{BASE}/entry/{entry_id}/event/{gw}/picks/")

@app.get("/transfers")
def transfers(entry_id: int = DEFAULT_ENTRY):
    return j(f"{BASE}/entry/{entry_id}/transfers/")

@app.get("/chipplan")
def chipplan(entry_id: int = DEFAULT_ENTRY):
    # detect blanks/doubles from fixtures alone
    fixtures = j(f"{BASE}/fixtures/")
    from collections import defaultdict
    per_gw_count = defaultdict(lambda: defaultdict(int))
    for f in fixtures:
        gw = f.get("event")
        if gw is None: 
            continue
        per_gw_count[gw][f["team_h"]] += 1
        per_gw_count[gw][f["team_a"]] += 1

    doubles = sorted(gw for gw, d in per_gw_count.items() if any(v > 1 for v in d.values()))
    blanks  = sorted(gw for gw, d in per_gw_count.items() if len(d) < 20)  # fewer than 10 fixtures

    # simple heuristic recs; GPT can refine
    rec = {
        "free_hit": blanks[:1] if blanks else [],
        "bench_boost": doubles[:1] if doubles else [],
        "triple_captain": doubles[1:2] if len(doubles) > 1 else doubles[:1],
        "wildcard_hint": "Use 1–2 weeks before your bench boost double to load up doubles."
    }

    # quick squad depth markers
    hist = j(f"{BASE}/entry/{entry_id}/history/")
    current = hist.get("current", [])
    chips_used = hist.get("chips", [])
    return {"blanks": blanks, "doubles": doubles, "recommendation": rec, "chips_used": chips_used}

@app.get("/edge")
def edge(entry_id: int = DEFAULT_ENTRY, rivals: Optional[List[int]] = Query(default=None), gw: Optional[int] = None):
    # Skeleton endpoint for 'who do I need to beat X this week?'
    # For now returns your cap vs rivals' caps and live totals.
    gw = gw or current_gw()
    live = j(f"{BASE}/event/{gw}/live/")["elements"]
    live_pts = {p["id"]: p["stats"]["total_points"] for p in live}
    names = {e["id"]: e["web_name"] for e in bootstrap()["elements"]}

    def summary(eid: int):
        hist = j(f"{BASE}/entry/{eid}/history/")
        prev = [r for r in hist["current"] if r["event"] < gw]
        prev_total = prev[-1]["total_points"] if prev else 0
        cur_row = next((r for r in hist["current"] if r["event"] == gw), None)
        hits = cur_row.get("event_transfers_cost", 0) if cur_row else 0
        picks = j(f"{BASE}/entry/{eid}/event/{gw}/picks/")
        gw_live = sum(live_pts.get(p["element"], 0) * p["multiplier"] for p in picks.get("picks", []))
        cap_el = next((p["element"] for p in picks.get("picks", []) if p.get("is_captain")), None)
        return {
            "entry_id": eid,
            "gw_live": gw_live,
            "hits": hits,
            "captain": names.get(cap_el, "-"),
            "total_proj": prev_total + gw_live - hits
        }

    data = {"you": summary(entry_id)}
    if rivals:
        data["rivals"] = [summary(int(x)) for x in rivals]
    return data
