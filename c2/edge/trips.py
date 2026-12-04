"""Trip plans for the simulated cars: each car drives its own route and raises its own alerts.

trips.json gives every simulated car a short story that repeats every `cycleS` seconds from the
moment the simulator starts:

    sounds   [{"at": 150, "class": "siren"}]                      the clip the car sends at that second
    holds    [{"from": 200, "to": 290, "mode": "parked"}]          what the car does for a while:
             parked  = speed 0, ignition off (C3 sees PARKED)
             stopped = speed 0, ignition on (pulled over; C3 sees PARKED because speed <= 5)
             moving  = at least 25 km/h (C3 sees MOVING)

Between the planned sounds the car only sends background clips (traffic, environmental), so the
alerts on the map and in the alert monitor are the ones of the plan. The times are staggered so
that the cars take turns: in the default plan one alert every 90 s.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

MODES = ("parked", "stopped", "moving")
BACKGROUND = {"traffic": 4, "environmental": 3}
TRIPS_FILE = Path(__file__).resolve().parent / "trips.json"


def load(path: Optional[str] = None) -> Dict[str, Any]:
    """{"cycleS": int, "trips": {vehicle: plan}}; empty trips when the file is missing or invalid."""
    try:
        data = json.loads(Path(path or TRIPS_FILE).read_text(encoding="utf-8"))
        cycle = int(data.get("cycleS", 420))
        trips = {code: validate(plan, cycle) for code, plan in data.get("trips", {}).items()}
        return {"cycleS": cycle, "trips": trips}
    except (OSError, ValueError, TypeError, KeyError):
        return {"cycleS": 420, "trips": {}}


def validate(plan: Dict[str, Any], cycle: int) -> Dict[str, Any]:
    sounds = sorted(({"at": float(s["at"]), "class": str(s["class"])} for s in plan.get("sounds", [])),
                    key=lambda s: s["at"])
    holds = [{"from": float(h["from"]), "to": float(h["to"]), "mode": str(h["mode"])} for h in plan.get("holds", [])]
    for s in sounds:
        if not 0 <= s["at"] < cycle:
            raise ValueError(f"sound at {s['at']} s is outside the {cycle} s cycle")
    for h in holds:
        if h["mode"] not in MODES or not 0 <= h["from"] < h["to"] <= cycle:
            raise ValueError(f"bad hold {h}")
    return {"name": str(plan.get("name", "")), "sounds": sounds, "holds": holds}


def mode_at(plan: Dict[str, Any], t: float, cycle: float) -> Optional[str]:
    """The hold mode at t seconds after the start (None: drive as usual)."""
    s = t % cycle
    for h in plan["holds"]:
        if h["from"] <= s < h["to"]:
            return h["mode"]
    return None


def due(plan: Dict[str, Any], t_prev: float, t_now: float, cycle: float) -> List[str]:
    """The classes of the planned sounds whose time falls in (t_prev, t_now], across cycle boundaries."""
    out: List[str] = []
    if t_now <= t_prev:
        return out
    first = int(t_prev // cycle)
    for k in range(first, int(t_now // cycle) + 1):
        for s in plan["sounds"]:
            when = k * cycle + s["at"]
            if t_prev < when <= t_now:
                out.append(s["class"])
    return out


def next_sound(plan: Dict[str, Any], t: float, cycle: float) -> Optional[Dict[str, Any]]:
    """{"class", "in"}: the next planned sound and the seconds until it (for the log)."""
    if not plan["sounds"]:
        return None
    s = t % cycle
    upcoming = [x for x in plan["sounds"] if x["at"] > s] or plan["sounds"]
    nxt = upcoming[0]
    wait = nxt["at"] - s if nxt["at"] > s else cycle - s + nxt["at"]
    return {"class": nxt["class"], "in": round(wait)}
