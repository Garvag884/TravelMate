"""TravelMate API. The first active specialist is Intake & Parser."""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")

from intake_agent import parse_trip_request
from agents.sightseeing import NoAIProvider, OpenAICompatibleProvider, sightseeing_agent, swap_into_day
from agents.transport_stay.agent import transport_stay_agent
from agents.live_prices import BUDGET as LIVE_BUDGET, live_prices
from agents.budget import budget_agent
from agents.revise import revise_plan
from agents.weather import weather_agent
from agents.sightseeing import load_destination
from rate_limit import RateLimiter, client_ip

app = FastAPI(title="TravelMate Multi-Agent Planner", version="0.1.0")
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")

# Live prices spend the free SerpApi quota, so each visitor gets only a few checks.
live_limiter = RateLimiter(per_minute=int(os.getenv("LIVE_RATE_PER_MINUTE", "2")),
                           per_hour=int(os.getenv("LIVE_RATE_PER_HOUR", "6")),
                           per_day_total=int(os.getenv("LIVE_RATE_PER_DAY", "200")))


class IntakeRequest(BaseModel):
    request: str = Field(min_length=5, max_length=5000)


@app.get("/")
def home():
    return FileResponse(ROOT / "static" / "index.html")


@app.get("/api/status")
def status():
    ai_requested = os.getenv("AI_ENABLED", "false").lower() in {"1", "true", "yes"}
    ai_configured = ai_requested and bool(os.getenv("AI_API_KEY") and os.getenv("AI_MODEL"))
    return {
        "ready": True,
        "agent": "Coordinator + 5 agents",
        "mode": "optional-ai" if ai_configured else "local",
        "ai_enabled": ai_configured,
        "live_prices": bool(os.getenv("SERPAPI_KEY", "").strip()),
        "live_quota": LIVE_BUDGET.status(),
    }


@app.post("/api/intake")
def intake(body: IntakeRequest):
    try:
        state, model = parse_trip_request(body.request.strip())
        return {"agent": "intake_parser", "model": model, "trip_state": state.model_dump(mode="json")}
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


class TransportStayHandoff(BaseModel):
    trip_state: dict = Field(..., description="The TripState object returned by /api/intake")


@app.post("/api/transport-stay")
def transport_stay(body: TransportStayHandoff):
    """Run the Transport & Stay specialist against an intake TripState."""
    state = body.trip_state
    constraints = state.get("constraints", state)
    if not isinstance(constraints, dict):
        raise HTTPException(status_code=422, detail="trip_state.constraints must be an object")
    request = {
        "origin": constraints.get("origin"),
        "destination": constraints.get("destination"),
        "travelers": constraints.get("group_size", 1),
        "start_date": constraints.get("start_date"),
        "end_date": constraints.get("end_date"),
        "duration_days": constraints.get("duration_days"),
        "budget": constraints.get("budget_total"),
        "currency": constraints.get("budget_currency", "INR"),
        "transport_preferences": constraints.get("transport_preference", []),
        "accommodation_preferences": [constraints["accommodation_preference"]]
        if constraints.get("accommodation_preference") else [],
    }
    result = transport_stay_agent(request)
    updated_state = dict(state)
    transport_options = result.get("transport_options", [])
    stay_options = result.get("stay_options", [])
    transport_total = min(
        (item["estimated_cost"] for item in transport_options if item.get("estimated_cost") is not None),
        default=None,
    )
    stay_total = min(
        (item["estimated_total"] for item in stay_options if item.get("estimated_total") is not None),
        default=None,
    )
    updated_state["transport"] = {
        "options": transport_options,
        "total_cost": transport_total,
        "currency": result.get("currency", "INR"),
        "is_estimate": True,
    }
    updated_state["stay"] = {
        "options": stay_options,
        "total_cost": stay_total,
        "currency": result.get("currency", "INR"),
        "is_estimate": True,
    }
    if result.get("destination_latitude") is not None and result.get("destination_longitude") is not None:
        updated_state["destination_location"] = {
            "name": result.get("matched_destination", result.get("destination")),
            "latitude": result["destination_latitude"],
            "longitude": result["destination_longitude"],
            "source": "OpenStreetMap",
        }
    logs = list(updated_state.get("agent_logs", []))
    logs.append({
        "agent": "transport_stay",
        "status": "complete" if result.get("status") == "ok" else "needs_input",
        "message": "Added route and stay candidates with sample estimates." if result.get("status") == "ok" else "Returned partial route and stay data; review the agent notes.",
    })
    updated_state["agent_logs"] = logs
    return {"agent": "transport_stay", "result": result, "trip_state": updated_state}


@app.post("/api/sightseeing")
def sightseeing(body: TransportStayHandoff):
    """Run the third specialist with local curated data or free OSM POIs."""
    state = body.trip_state
    constraints = state.get("constraints", state)
    if not isinstance(constraints, dict):
        raise HTTPException(status_code=422, detail="trip_state.constraints must be an object")
    days = constraints.get("duration_days")
    if not days and constraints.get("start_date") and constraints.get("end_date"):
        try:
            from datetime import date
            days = (date.fromisoformat(str(constraints["end_date"])) - date.fromisoformat(str(constraints["start_date"]))).days + 1
        except ValueError:
            days = None
    destination = constraints.get("destination")
    if not destination or not days:
        missing = []
        if not destination:
            missing.append("destination")
        if not days:
            missing.append("trip length or dates")
        return {
            "agent": "sightseeing_route",
            "result": {"status": "needs_input", "destination": destination or "", "needs_input": missing,
                       "agent_notes": ["Add a destination and trip length before building the daily route."], "daily_itinerary": []},
            "trip_state": state,
        }

    location = state.get("destination_location") or {}
    center = None
    try:
        if location.get("latitude") is not None and location.get("longitude") is not None:
            center = (float(location["latitude"]), float(location["longitude"]))
    except (TypeError, ValueError):
        center = None
    pace = {"relaxed": "relaxed", "balanced": "moderate", "packed": "fast"}.get(constraints.get("pace"), "moderate")
    trip_for_agent = {
        "origin": constraints.get("origin"),
        "destination": destination,
        "days": days,
        "travelers": constraints.get("group_size", 1),
        "budget": constraints.get("budget_total") if str(constraints.get("budget_currency", "INR")).upper() == "INR" else None,
        "interests": constraints.get("interests", []),
        "pace": pace,
        "transport": state.get("transport", {}),
        "stay": state.get("stay", {}),
        "start_date": constraints.get("start_date"),
    }
    result = sightseeing_agent(trip_for_agent, ai_provider=_sightseeing_ai(), city_center=center)
    if constraints.get("budget_total") is not None and str(constraints.get("budget_currency", "INR")).upper() != "INR":
        result.setdefault("agent_notes", []).append(
            f"Sightseeing prices are estimated in INR; no budget comparison was made against {constraints['budget_currency']}."
        )
    updated_state = dict(state)
    updated_state["sightseeing"] = result
    logs = list(updated_state.get("agent_logs", []))
    logs.append({
        "agent": "sightseeing_route",
        "status": "complete" if result.get("data_source") in {"local_dataset", "openstreetmap"} else "needs_input",
        "message": "Built a day-by-day route from curated or OpenStreetMap places." if result.get("data_source") in {"local_dataset", "openstreetmap"} else "Used generic fallback activities; verify or add local place data.",
    })
    updated_state["agent_logs"] = logs
    return {"agent": "sightseeing_route", "result": result, "trip_state": updated_state}


class LivePricesRequest(BaseModel):
    trip_state: dict = Field(..., description="The TripState returned by /api/intake")
    start_date: str | None = Field(default=None, description="YYYY-MM-DD; overrides the trip's start date")


@app.post("/api/live-prices")
def live_prices_endpoint(body: LivePricesRequest, request: Request):
    """Live Google Flights + Google Hotels prices for the chosen dates (free SerpApi plan, cached)."""
    from datetime import date, timedelta

    c = body.trip_state.get("constraints", body.trip_state)
    if not isinstance(c, dict) or not c.get("destination"):
        raise HTTPException(status_code=422, detail="Add a destination before checking live prices.")
    try:
        start = date.fromisoformat(str(body.start_date or c.get("start_date") or ""))
    except ValueError:
        raise HTTPException(status_code=422, detail="Pick a start date to check live prices.") from None
    if start < date.today():
        raise HTTPException(status_code=422, detail="Pick a start date that is today or later.")
    if start > date.today() + timedelta(days=330):
        raise HTTPException(status_code=422, detail="Live prices are only available up to about 11 months ahead.")
    days = c.get("duration_days") or 1
    try:
        days = max(1, min(60, int(days)))
    except (TypeError, ValueError):
        days = 1
    end = start + timedelta(days=days - 1)
    # Only real price checks count towards the visitor's limit (bad input does not).
    allowed, retry_after, reason = live_limiter.check(client_ip(request.headers, request.client.host if request.client else None))
    if not allowed:
        raise HTTPException(status_code=429, detail=reason, headers={"Retry-After": str(retry_after)})
    trip = {"origin": c.get("origin"), "destination": c["destination"], "travelers": c.get("group_size") or 1}
    return live_prices(trip, start, end)


def _log(state: dict, agent: str, status: str, message: str) -> None:
    state.setdefault("agent_logs", []).append({"agent": agent, "status": status, "message": message})


@app.post("/api/budget")
def budget(body: TransportStayHandoff):
    """Agent 4: audit total spend against the budget cap and rebalance if it is over."""
    state = dict(body.trip_state)
    result = budget_agent(state)
    state["budget_ledger"] = result["ledger"]
    state["budget_adjustments"] = result["adjustments"]
    state["selection"] = result["selection"]
    if result.get("sightseeing"):
        state["sightseeing"] = result["sightseeing"]
    for line in result["logs"]:
        _log(state, "budget_rebalancer", "complete" if result["ledger"]["status"] != "over" else "needs_input", line)
    return {"agent": "budget_rebalancer", "result": result, "trip_state": state}


class ReviseRequest(BaseModel):
    trip_state: dict
    message: str = Field(min_length=2, max_length=500)


@app.post("/api/revise")
def revise(body: ReviseRequest):
    """Follow-up tweaks ("Cut 3,000", "Make day 2 slower") that say which agents must re-run."""
    return revise_plan(body.trip_state, body.message)


class SwapRequest(BaseModel):
    trip_state: dict
    day: int = Field(ge=1, le=60)
    idea: str = Field(min_length=1, max_length=200)


@app.post("/api/swap")
def swap(body: SwapRequest):
    """Put a 'swap idea' into a day (Sightseeing re-times that day); the page then re-runs Budget only."""
    state = dict(body.trip_state)
    c = state.get("constraints") or {}
    sight = state.get("sightseeing") or {}
    if not sight.get("daily_itinerary"):
        raise HTTPException(status_code=422, detail="Plan the days first, then swap ideas in.")
    pace = {"relaxed": "relaxed", "balanced": "moderate", "packed": "fast"}.get(c.get("pace"), "moderate")
    trip = {"origin": c.get("origin"), "destination": c.get("destination"), "days": c.get("duration_days") or len(sight["daily_itinerary"]),
            "travelers": c.get("group_size", 1), "interests": c.get("interests", []), "pace": pace, "start_date": c.get("start_date")}
    loc = state.get("destination_location") or {}
    try:
        center = (float(loc["latitude"]), float(loc["longitude"])) if loc.get("latitude") is not None else None
    except (TypeError, ValueError, KeyError):
        center = None
    out = swap_into_day(trip, sight, body.day, body.idea, city_center=center)
    if not out["ok"]:
        raise HTTPException(status_code=422, detail=out["message"])
    state["sightseeing"] = out["sightseeing"]
    _log(state, "sightseeing_route", "complete", out["message"])
    return {"agent": "sightseeing_route", "message": out["message"], "trip_state": state}


def _agent_trip(state: dict) -> dict:
    c = state.get("constraints") or {}
    sight = state.get("sightseeing") or {}
    pace = {"relaxed": "relaxed", "balanced": "moderate", "packed": "fast"}.get(c.get("pace"), "moderate")
    return {"origin": c.get("origin"), "destination": c.get("destination"),
            "days": c.get("duration_days") or len(sight.get("daily_itinerary") or []) or 1,
            "travelers": c.get("group_size", 1), "interests": c.get("interests", []), "pace": pace,
            "start_date": c.get("start_date")}


def _destination_center(state: dict):
    """Curated town centre if we have one (e.g. Goa -> Panaji), else the map location from Transport & Stay."""
    local = load_destination(str((state.get("constraints") or {}).get("destination") or ""))
    if local:
        return float(local["center"][0]), float(local["center"][1])
    loc = state.get("destination_location") or {}
    try:
        return (float(loc["latitude"]), float(loc["longitude"])) if loc.get("latitude") is not None else None
    except (TypeError, ValueError, KeyError):
        return None


def _sightseeing_ai():
    """Same settings as Intake (AI_ENABLED, AI_BASE_URL, AI_API_KEY, AI_MODEL). Only used for places that are
    neither in data/attractions.json nor well covered by OpenStreetMap; otherwise no AI call is made."""
    on = os.getenv("AI_ENABLED", "false").strip().lower() in {"1", "true", "yes"}
    key, model = os.getenv("AI_API_KEY", "").strip(), os.getenv("AI_MODEL", "").strip()
    if not (on and key and model):
        return NoAIProvider()
    base = os.getenv("AI_BASE_URL", "https://api.groq.com/openai/v1").strip().rstrip("/")
    return OpenAICompatibleProvider(key, model, base, "ai", int(os.getenv("AI_TIMEOUT", "25") or 25))


@app.post("/api/weather")
def weather(body: TransportStayHandoff):
    """Agent 5: free Open-Meteo forecast; moves outdoor stops off rainy days. Runs after Sightseeing, before Budget."""
    state = dict(body.trip_state)
    result = weather_agent(_agent_trip(state), state.get("sightseeing") or {}, _destination_center(state))
    state["sightseeing"] = result["sightseeing"]
    state["weather"] = {k: result[k] for k in ("status", "days", "moves", "warnings")}
    for line in result["logs"]:
        _log(state, "weather", "complete" if result["status"] == "ok" else "needs_input", line)
    return {"agent": "weather", "result": {k: v for k, v in result.items() if k != "sightseeing"}, "trip_state": state}


@app.post("/api/plan")
def plan(body: IntakeRequest):
    """Coordinator in one call: Intake -> Transport & Stay -> Sightseeing & Route -> Weather -> Budget & Rebalancer."""
    state = intake(body)["trip_state"]
    c = state.get("constraints") or {}
    if c.get("origin") and c.get("destination"):
        state = transport_stay(TransportStayHandoff(trip_state=state))["trip_state"]
    state = sightseeing(TransportStayHandoff(trip_state=state))["trip_state"]
    state = weather(TransportStayHandoff(trip_state=state))["trip_state"]
    state = budget(TransportStayHandoff(trip_state=state))["trip_state"]
    return {"agent": "coordinator", "trip_state": state}


if __name__ == "__main__":
    import uvicorn
    # 0.0.0.0 is required on Render (and other hosts); it also works on your own laptop.
    uvicorn.run("server:app", host="0.0.0.0", port=int(os.getenv("PORT", "8001")), reload=False)
