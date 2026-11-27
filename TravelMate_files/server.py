"""TravelMate API. The first active specialist is Intake & Parser."""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from intake_agent import parse_trip_request
from agents.sightseeing import sightseeing_agent
from rate_limit import RateLimiter, client_ip

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")

app = FastAPI(title="TravelMate Multi-Agent Planner", version="0.1.0")
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")
limiter = RateLimiter()  # protects the AI provider quota (see rate_limit.py)


def enforce_rate_limit(request: Request) -> None:
    allowed, retry_after, reason = limiter.check(client_ip(request.headers, request.client.host if request.client else None))
    if not allowed:
        raise HTTPException(status_code=429, detail=reason, headers={"Retry-After": str(retry_after)})


class IntakeRequest(BaseModel):
    request: str = Field(min_length=5, max_length=5000)


class SightseeingRequest(BaseModel):
    trip_state: dict  # the TripState returned by /api/intake


def intake_to_sightseeing_state(trip_state: dict) -> dict:
    """Translate the Intake agent's TripState into the Sightseeing agent's input format."""
    c = trip_state.get("constraints") or {}
    currency = (c.get("budget_currency") or "INR").upper()
    return {
        "origin": c.get("origin"),
        "destination": c.get("destination"),
        "days": c.get("duration_days"),
        "travelers": c.get("group_size") or 1,
        # The sightseeing agent estimates in INR, so only pass an INR budget.
        "budget": c.get("budget_total") if currency == "INR" else None,
        "interests": c.get("interests") or [],
        "pace": c.get("pace") or "moderate",   # balanced -> moderate, packed -> fast (handled by the agent)
        "start_date": c.get("start_date"),
        "transport": trip_state.get("transport") or {},
        "stay": trip_state.get("stay") or {},
    }


@app.get("/")
def home():
    return FileResponse(ROOT / "static" / "index.html")


@app.get("/api/status")
def status():
    return {"ready": bool(os.getenv("AI_API_KEY") and os.getenv("AI_MODEL")), "agent": "Intake & Parser"}


@app.post("/api/intake")
def intake(body: IntakeRequest, request: Request):
    enforce_rate_limit(request)
    try:
        state, model = parse_trip_request(body.request.strip())
        return {"agent": "intake_parser", "model": model, "trip_state": state.model_dump(mode="json")}
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.post("/api/sightseeing")
def sightseeing(body: SightseeingRequest, request: Request):
    enforce_rate_limit(request)
    state = intake_to_sightseeing_state(body.trip_state)
    missing = [name for name, key in (("destination", "destination"), ("trip length", "days")) if not state.get(key)]
    if missing:
        raise HTTPException(status_code=422, detail=f"Add the {' and '.join(missing)} first, then plan the days.")
    result = sightseeing_agent(state)
    if result.get("status") != "ok":
        raise HTTPException(status_code=422, detail="; ".join(result.get("agent_notes") or ["Could not plan the days."]))
    return {"agent": "sightseeing_route", "sightseeing": result}


if __name__ == "__main__":
    import uvicorn
    # 0.0.0.0 is required on Render (and other hosts); it also works on your own laptop.
    uvicorn.run("server:app", host="0.0.0.0", port=int(os.getenv("PORT", "8001")), reload=False)
