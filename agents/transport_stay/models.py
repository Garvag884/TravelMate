"""Input and output contracts for the Transport & Stay agent.

These models define the specialist request and response payloads. The API
coordinator places the resulting options under TripState's transport and stay
handoff fields for later agents.
"""
from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class TransportStayRequest(BaseModel):
    """Normalized trip details needed to compare transport and accommodation."""

    model_config = ConfigDict(extra="allow")

    origin: str = Field(..., min_length=1)
    destination: str = Field(..., min_length=1)
    travelers: int = Field(default=1, ge=1, le=50)
    start_date: str | None = None
    end_date: str | None = None
    duration_days: int | None = Field(default=None, ge=1, le=60)
    budget: float | None = Field(default=None, ge=0)
    currency: str = "INR"
    transport_preferences: list[str] = Field(default_factory=list)
    accommodation_preferences: list[str] = Field(default_factory=list)


class TransportOption(BaseModel):
    """A transport suggestion; costs must be marked as estimates."""

    mode: str
    summary: str
    distance_km: float | None = Field(default=None, ge=0)
    duration_minutes: int | None = Field(default=None, ge=0)
    estimated_cost: float | None = Field(default=None, ge=0)
    currency: str = "INR"
    estimated: bool = True
    preference_match: bool = False
    source: str | None = None
    booking_url: str | None = None


class StayOption(BaseModel):
    """A lodging suggestion; presence in map data does not imply availability."""

    name: str
    category: str | None = None
    area: str | None = None
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    estimated_nightly_cost: float | None = Field(default=None, ge=0)
    estimated_total: float | None = Field(default=None, ge=0)
    rooms_assumed: int | None = Field(default=None, ge=1)
    nights_assumed: int | None = Field(default=None, ge=1)
    currency: str = "INR"
    source: str | None = None
    booking_url: str | None = None


class TransportStayResult(BaseModel):
    """Result contract returned to TravelMate's coordinator and frontend."""

    status: str = "needs_setup"
    origin: str
    destination: str
    matched_origin: str | None = None
    matched_destination: str | None = None
    destination_latitude: float | None = Field(default=None, ge=-90, le=90)
    destination_longitude: float | None = Field(default=None, ge=-180, le=180)
    transport_options: list[TransportOption] = Field(default_factory=list)
    stay_options: list[StayOption] = Field(default_factory=list)
    estimated_total: float | None = Field(default=None, ge=0)
    budget_total: float | None = Field(default=None, ge=0)
    over_budget: bool | None = None
    currency: str = "INR"
    notes: list[str] = Field(default_factory=list)
