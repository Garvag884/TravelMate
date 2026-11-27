"""Validated shared state for the TravelMate multi-agent handoffs."""
from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field, model_validator


class TripConstraints(BaseModel):
    origin: str | None = None
    destination: str | None = None
    start_date: date | None = None
    end_date: date | None = None
    # "YYYY-MM" when the traveller names only a month (e.g. "sometime in February").
    travel_month: str | None = Field(default=None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    duration_days: int | None = Field(default=None, ge=1, le=60)
    budget_total: float | None = Field(default=None, gt=0)
    budget_currency: str = "INR"
    interests: list[str] = Field(default_factory=list, max_length=12)
    travel_vibe: str | None = None
    group_size: int = Field(default=1, ge=1, le=30)
    pace: Literal["relaxed", "balanced", "packed"] = "balanced"
    transport_preference: list[str] = Field(default_factory=list)
    accommodation_preference: str | None = None
    dietary_needs: list[str] = Field(default_factory=list)
    accessibility_needs: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def derive_duration(self):
        if self.start_date and self.end_date:
            if self.end_date < self.start_date:
                raise ValueError("end_date must be on or after start_date")
            calculated = (self.end_date - self.start_date).days + 1
            if self.duration_days is not None and self.duration_days != calculated:
                raise ValueError("duration_days conflicts with the supplied dates")
            self.duration_days = calculated
        return self

    @classmethod
    def model_validate_intake(cls, value: dict) -> "TripConstraints":
        """Normalize the few common freeform shapes an LLM may return before validation."""
        data = dict(value)
        for key in ("interests", "transport_preference", "dietary_needs", "accessibility_needs"):
            item = data.get(key)
            if isinstance(item, str):
                data[key] = [part.strip() for part in item.split(",") if part.strip()]
            elif item is None:
                data[key] = []
        currency = data.get("budget_currency")
        if isinstance(currency, str):
            data["budget_currency"] = currency.strip().upper() or "INR"
        return cls.model_validate(data)


class AgentLog(BaseModel):
    agent: str
    status: Literal["complete", "needs_input"]
    message: str


class TripState(BaseModel):
    """Stable handoff object. Later specialist agents add their own state fields."""
    constraints: TripConstraints
    missing_info: list[str] = Field(default_factory=list)
    clarifying_questions: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    intake_confidence: Literal["low", "medium", "high"] = "medium"
    ready_for_planning: bool = False
    agent_logs: list[AgentLog] = Field(default_factory=list)
