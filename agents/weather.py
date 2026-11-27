"""Weather agent (TravelMate agent 5): rain-aware re-planning with free Open-Meteo forecasts.

Runs after Sightseeing & Route and before Budget:
  1. FORECAST  daily rain chance, rain amount, conditions and temperatures for each trip day
               (https://open-meteo.com, free, no key; forecasts reach 16 days ahead).
  2. DECIDE    a day is "wet" when rain chance >= 60 % or >= 5 mm of rain or a thunderstorm is expected.
  3. RE-PLAN   on wet days, outdoor stops (beaches, forts, viewpoints, treks, boat trips...) swap with
               indoor stops from dry days; if that's impossible, an outdoor stop moves to a dry day with room.
               Affected days are re-timed by the Sightseeing planner (opening hours, lunch, pace).
  4. EXPLAIN   every move and every warning is logged in plain words.

Needs trip dates. Without them, or for dates beyond the forecast range, it says so and changes nothing.
"""
from __future__ import annotations

import copy
import re
from datetime import date, timedelta
from typing import Callable

import requests

from agents.osm_services import cached_data
from agents.sightseeing import PACE_SETTINGS, haversine_km, normalise_pace, rebuild_days

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
FORECAST_DAYS = 16
WET_CHANCE = 60      # % chance of rain
WET_MM = 5.0         # mm of rain in the day
NEAR_KM = 30         # a stop only moves to a day whose other stops are this close (no backtracking)

OUTDOOR_CATEGORIES = {"beach", "nature", "adventure"}
OUTDOOR_WORDS = re.compile(
    r"\b(fort|beach|viewpoint|view point|falls|waterfall|trek|trail|garden|gardens|valley|lake|park|cliff|boat|island|"
    r"safari|rafting|paragliding|parasailing|balloon|ghat|walk|caves|bagh|bazaar|market|promenade|drive|hill|sunset|point)\b", re.I)
INDOOR_WORDS = re.compile(r"\b(museum|gallery|mall|cathedral|church|basilica|mosque|gurudwara|temple|mandir|"
                          r"palace|haveli|planetarium|aquarium|theatre|cafe|cafes|food|restaurant)\b", re.I)

WMO = {0: "Clear", 1: "Mostly clear", 2: "Partly cloudy", 3: "Cloudy", 45: "Fog", 48: "Fog",
       51: "Light drizzle", 53: "Drizzle", 55: "Heavy drizzle", 56: "Freezing drizzle", 57: "Freezing drizzle",
       61: "Light rain", 63: "Rain", 65: "Heavy rain", 66: "Freezing rain", 67: "Freezing rain",
       71: "Light snow", 73: "Snow", 75: "Heavy snow", 77: "Snow grains",
       80: "Rain showers", 81: "Rain showers", 82: "Violent showers", 85: "Snow showers", 86: "Snow showers",
       95: "Thunderstorm", 96: "Thunderstorm with hail", 99: "Thunderstorm with hail"}


def is_outdoor(activity: dict) -> bool:
    name = str(activity.get("name", ""))
    if INDOOR_WORDS.search(name) and not re.search(r"\bfort\b", name, re.I):
        return False
    return activity.get("category") in OUTDOOR_CATEGORIES or bool(OUTDOOR_WORDS.search(name))


def fetch_forecast(lat: float, lon: float, start: date, end: date) -> dict:
    """Open-Meteo daily forecast, cached for 3 hours per place and date range."""
    key = f"weather:{lat:.2f}:{lon:.2f}:{start}:{end}"

    def fetch():
        r = requests.get(FORECAST_URL, timeout=10, headers={"User-Agent": "TravelMate/0.3"}, params={
            "latitude": round(lat, 4), "longitude": round(lon, 4), "timezone": "auto",
            "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_sum,precipitation_probability_max",
            "start_date": start.isoformat(), "end_date": end.isoformat()})
        r.raise_for_status()
        return r.json()

    return cached_data(key, fetch, ttl=3 * 60 * 60)


def _day_weather(daily: dict, i: int) -> dict:
    def pick(name):
        values = daily.get(name) or []
        return values[i] if i < len(values) else None
    code = pick("weather_code")
    chance = pick("precipitation_probability_max")
    mm = pick("precipitation_sum")
    wet = bool((chance is not None and chance >= WET_CHANCE) or (mm is not None and mm >= WET_MM)
               or (code is not None and int(code) in (65, 82, 95, 96, 99)))
    return {"date": (daily.get("time") or [None] * (i + 1))[i], "summary": WMO.get(int(code), "Mixed") if code is not None else "Unknown",
            "rain_chance": chance, "rain_mm": mm, "temp_max": pick("temperature_2m_max"),
            "temp_min": pick("temperature_2m_min"), "wet": wet}


def weather_agent(trip: dict, sightseeing: dict, center: tuple[float, float] | None,
                  forecast: Callable | None = None, today: date | None = None) -> dict:
    """trip: {destination, days, travelers, pace, start_date, interests}. Returns status, days, moves, logs, sightseeing."""
    today = today or date.today()
    forecast = forecast or fetch_forecast
    sight = copy.deepcopy(sightseeing or {})
    days = sight.get("daily_itinerary") or []
    out = {"status": "ok", "days": [], "moves": [], "warnings": [], "logs": [], "sightseeing": sight}
    if not days or (sight.get("status") or "ok") != "ok":
        out.update(status="no_plan"); out["logs"].append("No day plan yet, so there was nothing to check.")
        return out
    if not trip.get("start_date"):
        out.update(status="no_dates")
        out["logs"].append("Add a start date to get a rain forecast for each day.")
        return out
    if not center:
        out.update(status="no_location"); out["logs"].append("Couldn't place the destination on the map, so no forecast was checked.")
        return out
    start = date.fromisoformat(str(trip["start_date"])[:10])
    end = start + timedelta(days=len(days) - 1)
    last = today + timedelta(days=FORECAST_DAYS - 1)
    if start > last:
        out.update(status="too_far")
        out["logs"].append(f"Forecasts only reach {FORECAST_DAYS} days ahead (until {last:%d %b}). Check again closer to the trip.")
        return out
    try:
        data = forecast(center[0], center[1], max(start, today), min(end, last))
    except (requests.RequestException, ValueError) as exc:
        out.update(status="unavailable"); out["logs"].append(f"The forecast service didn't answer ({type(exc).__name__}). The plan is unchanged.")
        return out
    daily = data.get("daily") or {}
    times = daily.get("time") or []
    by_date = {t: _day_weather(daily, i) for i, t in enumerate(times)}
    for n, day in enumerate(days, start=1):
        d = (start + timedelta(days=n - 1)).isoformat()
        w = by_date.get(d)
        day["weather"] = w or {"date": d, "summary": "No forecast yet", "wet": False}
        out["days"].append({"day": n, **day["weather"]})

    wet = [n for n, d in enumerate(days, 1) if d["weather"].get("wet")]
    dry = [n for n, d in enumerate(days, 1) if d["weather"].get("summary") != "No forecast yet" and not d["weather"].get("wet")]
    covered = [n for n, d in enumerate(days, 1) if d["weather"].get("summary") != "No forecast yet"]
    if not wet:
        out["logs"].append(f"Forecast checked for {len(covered)} day{'s' if len(covered) != 1 else ''}: no heavy rain expected, so the plan stays as it is.")
        return out

    stops = {n: [a["name"] for a in d.get("activities") or []] for n, d in enumerate(days, 1)}
    by_name = {a["name"]: a for d in days for a in d.get("activities") or []}
    max_n = PACE_SETTINGS[normalise_pace(trip.get("pace") or "moderate", [])]["max_activities"]
    moved = set()

    def try_plan(plan: dict) -> bool:
        nonlocal sight
        new, _ = rebuild_days(trip, sight, plan, city_center=center)
        if new is None:
            return False
        sight = new
        return True

    def point(name):
        a = by_name.get(name) or {}
        return (a["latitude"], a["longitude"]) if a.get("latitude") is not None and a.get("longitude") is not None else None

    def near(name, day_stops):
        """True if `name` is within NEAR_KM of the middle of the other stops that day (unknown positions pass)."""
        p = point(name)
        pts = [q for q in (point(s) for s in day_stops) if q]
        if not p or not pts:
            return True
        mid = (sum(q[0] for q in pts) / len(pts), sum(q[1] for q in pts) / len(pts))
        return haversine_km(p, mid) <= NEAR_KM

    def label(n):
        w = days[n - 1]["weather"]
        bits = [f"{w['rain_chance']:.0f}% chance of rain" if w.get("rain_chance") is not None else None,
                f"{w['rain_mm']:.0f} mm" if w.get("rain_mm") else None]
        return f"day {n} ({', '.join(b for b in bits if b) or w['summary'].lower()})"

    def outdoor_count(n):
        return sum(1 for s in stops[n] if is_outdoor(by_name[s]))

    swapped_days = set()
    # 1) whole-day swap: a wet day full of outdoor stops trades places with a drier, more indoor day.
    #    Keeps each day's stops together in one area, so nothing backtracks across the map.
    for w in wet:
        options = sorted((d for d in dry if d not in swapped_days and outdoor_count(d) < outdoor_count(w)), key=outdoor_count)
        for d in options:
            plan = {w: list(stops[d]), d: list(stops[w])}
            if try_plan(plan):
                out["moves"].append({"stop": f"day {w} plan", "from_day": w, "to_day": d, "swapped_with": f"day {d} plan", "whole_day": True})
                lo, hi = sorted((w, d))
                names = stops[w][0] if len(stops[w]) == 1 else f"{stops[w][0]} and {stops[w][1]}" + (" and more" if len(stops[w]) > 2 else "")
                out["logs"].append(f"{label(w).capitalize()}: swapped the plans for days {lo} and {hi}, so {names} "
                                   f"{'happens' if len(stops[w]) == 1 else 'happen'} on the drier day {d}.")
                stops.update(plan); swapped_days.update({w, d})
                break

    for w in wet:
        for name in [s for s in stops[w] if is_outdoor(by_name[s]) and s not in moved]:
            done = False
            # 1) swap with an indoor stop on a dry day
            for d in dry:
                indoor = next((s for s in stops[d] if not is_outdoor(by_name[s]) and s not in moved
                               and near(s, [x for x in stops[w] if x != name])), None)
                if not indoor or not near(name, [x for x in stops[d] if x != indoor]):
                    continue
                plan = {w: [indoor if s == name else s for s in stops[w]], d: [name if s == indoor else s for s in stops[d]]}
                if try_plan(plan):
                    stops.update(plan); moved.update({name, indoor})
                    out["moves"].append({"stop": name, "from_day": w, "to_day": d, "swapped_with": indoor})
                    out["logs"].append(f"{label(w).capitalize()}: moved {name} to day {d} and brought {indoor} (indoors) to day {w}.")
                    done = True
                    break
            # 2) move it to a dry day that still has room
            if not done:
                for d in dry:
                    if len(stops[d]) >= max_n or len(stops[w]) <= 1 or not near(name, stops[d]):
                        continue
                    plan = {w: [s for s in stops[w] if s != name], d: stops[d] + [name]}
                    if try_plan(plan):
                        stops.update(plan); moved.add(name)
                        out["moves"].append({"stop": name, "from_day": w, "to_day": d, "swapped_with": None})
                        out["logs"].append(f"{label(w).capitalize()}: moved {name} to day {d}, which should be drier.")
                        done = True
                        break
            if not done:
                out["warnings"].append({"day": w, "stop": name})
                out["logs"].append(f"{label(w).capitalize()}: {name} is outdoors and couldn't move to a drier day nearby. Pack an umbrella or check the weather that morning.")
    if not out["moves"] and not out["warnings"]:
        out["logs"].append(f"Rain expected on {', '.join(f'day {n}' for n in wet)}, but "
                           f"{'that day is' if len(wet) == 1 else 'those days are'} already mostly indoors.")
    # keep the weather badges on the rebuilt days, with one line of advice for each wet day
    warned = {x["day"] for x in out["warnings"]}
    for n, day in enumerate(sight.get("daily_itinerary") or [], 1):
        day["weather"] = dict(days[n - 1]["weather"])
        if n in wet:
            day["weather"]["advice"] = ("Some stops are outdoors, so carry an umbrella." if n in warned
                                        else "Outdoor stops moved to drier days." if any(m["from_day"] == n for m in out["moves"])
                                        else "This day is mostly indoors.")
    out["days"] = [{"day": n, **d["weather"]} for n, d in enumerate(sight.get("daily_itinerary") or [], 1)]
    out["sightseeing"] = sight
    return out
