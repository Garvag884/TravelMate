"""TravelMate API. The first active specialist is Intake & Parser."""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")

from intake_agent import parse_trip_request
from agents.sightseeing import NoAIProvider, sightseeing_agent
from agents.transport_stay.agent import transport_stay_agent

app = FastAPI(title="TravelMate Multi-Agent Planner", version="0.1.0")
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")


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
        "agent": "Intake & Parser",
        "mode": "optional-ai" if ai_configured else "local",
        "ai_enabled": ai_configured,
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
    result = sightseeing_agent(trip_for_agent, ai_provider=NoAIProvider(), city_center=center)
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


if __name__ == "__main__":
    import uvicorn
    # 0.0.0.0 is required on Render (and other hosts); it also works on your own laptop.
    uvicorn.run("server:app", host="0.0.0.0", port=int(os.getenv("PORT", "8001")), reload=False)
