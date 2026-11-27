"""TravelMate API. The first active specialist is Intake & Parser."""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from intake_agent import parse_trip_request

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")

app = FastAPI(title="TravelMate Multi-Agent Planner", version="0.1.0")
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")


class IntakeRequest(BaseModel):
    request: str = Field(min_length=5, max_length=5000)


@app.get("/")
def home():
    return FileResponse(ROOT / "static" / "index.html")


@app.get("/api/status")
def status():
    return {"ready": bool(os.getenv("AI_API_KEY") and os.getenv("AI_MODEL")), "agent": "Intake & Parser"}


@app.post("/api/intake")
def intake(body: IntakeRequest):
    try:
        state, model = parse_trip_request(body.request.strip())
        return {"agent": "intake_parser", "model": model, "trip_state": state.model_dump(mode="json")}
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


if __name__ == "__main__":
    import uvicorn
    # 0.0.0.0 is required on Render (and other hosts); it also works on your own laptop.
    uvicorn.run("server:app", host="0.0.0.0", port=int(os.getenv("PORT", "8001")), reload=False)
