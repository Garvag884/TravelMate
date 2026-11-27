"""
sightseeing_models.py
=====================
Pydantic models (data shapes) used by the Sightseeing & Route Agent.

Why Pydantic?  It checks that data has the right fields and types.
If the input or an AI response is wrong, we get a clear error instead
of a confusing crash later.
"""
from __future__ import annotations

from datetime import date
from typing import List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

# Categories the agent understands. Every attraction belongs to one of these.
CATEGORIES = ("beach", "adventure", "history", "temple", "shopping", "nature", "food", "nightlife")

Pace = Literal["relaxed", "moderate", "fast"]
BestTime = Literal["morning", "afternoon", "evening", "night", "any"]


# ---------------------------------------------------------------------------
# INPUT: the shared trip_state used by every TravelMate agent
# ---------------------------------------------------------------------------
class TripState(BaseModel):
    """The agreed shared trip state. Extra fields from other agents are allowed."""

    model_config = ConfigDict(extra="allow")

    origin: Optional[str] = None
    destination: str = Field(..., min_length=1)
    days: int = Field(..., ge=1, le=30)
    travelers: int = Field(1, ge=1, le=50)
    budget: Optional[float] = Field(None, ge=0)
    interests: List[str] = Field(default_factory=list)
    pace: str = "moderate"
    transport: dict = Field(default_factory=dict)
    stay: dict = Field(default_factory=dict)
    # Optional extra field (our addition): first day of the trip, used for opening days.
    start_date: Optional[date] = None

    @field_validator("destination")
    @classmethod
    def clean_destination(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("destination cannot be empty")
        return v

    @field_validator("interests", mode="before")
    @classmethod
    def interests_to_list(cls, v):
        if v is None:
            return []
        if isinstance(v, str):  # "beaches, food" -> ["beaches", "food"]
            return [part.strip() for part in v.split(",") if part.strip()]
        return v

    @field_validator("transport", "stay", mode="before")
    @classmethod
    def none_to_dict(cls, v):
        return v or {}


# ---------------------------------------------------------------------------
# DATA: one attraction (from data/attractions.json or from the AI)
# ---------------------------------------------------------------------------
class Attraction(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str = Field(..., min_length=1)
    category: Literal["beach", "adventure", "history", "temple", "shopping", "nature", "food", "nightlife"]
    area: str = "Central"
    description: str = ""
    latitude: Optional[float] = Field(None, ge=-90, le=90)
    longitude: Optional[float] = Field(None, ge=-180, le=180)
    duration_hours: float = Field(2.0, gt=0, le=10)
    entry_cost_per_person: float = Field(0, ge=0)
    open_time: Optional[str] = None    # "09:00" - only when reliable data exists
    close_time: Optional[str] = None   # "17:30"
    closed_days: List[str] = Field(default_factory=list)  # e.g. ["Monday"]
    open_days: List[str] = Field(default_factory=list)    # e.g. ["Wednesday"] for weekly markets
    best_time: BestTime = "any"
    popularity: int = Field(3, ge=1, le=5)

    @field_validator("open_time", "close_time")
    @classmethod
    def check_time(cls, v):
        if v is None or v == "":
            return None
        hours, minutes = v.split(":")
        if not (0 <= int(hours) <= 23 and 0 <= int(minutes) <= 59):
            raise ValueError(f"bad time {v}")
        return f"{int(hours):02d}:{int(minutes):02d}"


class AIAttractionList(BaseModel):
    """What we expect the AI to return. Anything else is rejected."""

    attractions: List[Attraction] = Field(..., min_length=1)


# ---------------------------------------------------------------------------
# OUTPUT: what the agent returns to the Coordinator
# ---------------------------------------------------------------------------
class Activity(BaseModel):
    name: str
    category: str
    description: str
    area: str
    estimated_duration_hours: float
    estimated_entry_cost: float           # for the whole group
    estimated_local_transport_cost: float  # for the whole group, to reach this stop
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    start_time: str
    end_time: str
    opening_hours: Optional[str] = None


class DayPlan(BaseModel):
    day: int
    date: Optional[str] = None
    theme: str
    areas: List[str]
    activities: List[Activity]
    alternatives: List[str] = Field(default_factory=list)
    lunch_break: Optional[str] = None
    return_to_base_transport_cost: float = 0
    daily_estimated_cost: float


class SightseeingResult(BaseModel):
    status: Literal["ok", "error"] = "ok"
    destination: str
    days: int = 0
    travelers: int = 0
    pace: str = "moderate"
    daily_itinerary: List[DayPlan] = Field(default_factory=list)
    total_estimated_cost: float = 0
    cost_breakdown: dict = Field(default_factory=dict)
    budget_guidance: dict = Field(default_factory=dict)
    route_summary: str = ""
    data_source: str = ""
    needs_input: List[str] = Field(default_factory=list)
    agent_notes: List[str] = Field(default_factory=list)
