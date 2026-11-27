"""Tests for the audit fixes: month-only dates, rate limiting, and the intake -> sightseeing handoff.

Run from the project folder:  python3 -m pytest -q
No real AI calls are made (the AI call is replaced with fixed answers).
"""
from datetime import date

import pytest

import intake_agent
from intake_agent import parse_trip_request, resolve_month_only
from rate_limit import RateLimiter, client_ip

TODAY = date(2026, 11, 28)


# ---------- Finding 1: month without a year ----------
@pytest.mark.parametrize("text,expected", [
    ("6 day trip to Kerala, travel sometime in February", (2027, 2)),   # next occurrence is next year
    ("Goa in December with friends", (2026, 12)),                        # later this year
    ("a trip this November", (2026, 11)),                                # current month
    ("Kerala in Feb 2027", (2027, 2)),                                   # explicit year wins
    ("Manali in june '27", (2027, 6)),
    ("Trip in May to Ooty", (2027, 5)),
    ("early march trek", (2027, 3)),
])
def test_month_only_is_resolved(text, expected):
    assert resolve_month_only(text, TODAY) == expected


@pytest.mark.parametrize("text", [
    "Jaipur on 12 Feb", "Jaipur on Feb 12", "Dec 25th Goa",   # exact dates are not month-only
    "We may go to Goa", "Goa in January or February", "no month here",
])
def test_not_month_only(text):
    assert resolve_month_only(text, TODAY) is None


def test_kerala_example_gets_a_month_and_no_february_question(monkeypatch):
    """The built-in Kerala example from the audit."""
    llm_reply = {
        "origin": "Mumbai", "destination": "Kerala", "start_date": None, "end_date": None, "duration_days": 6,
        "budget_total": 75000, "budget_currency": "INR", "interests": ["nature", "food"], "group_size": 3,
        "missing_info": ["exact travel dates"],
        "clarifying_questions": ["Which dates in February would you like to travel?"],
        "assumptions": [], "confidence": "medium",
    }
    monkeypatch.setattr(intake_agent, "_call_llm", lambda text: (llm_reply, "test-model"))
    monkeypatch.setattr(intake_agent, "india_today", lambda: TODAY)
    text = ("I want a 6 day nature and food trip to Kerala for 3 people. Starting from Mumbai. "
            "Budget around ₹75,000, travel sometime in February.")
    state, _ = parse_trip_request(text)
    assert state.constraints.travel_month == "2027-02"
    assert any("February 2027" in a for a in state.assumptions)
    assert not any("february" in q.lower() for q in state.clarifying_questions)
    assert state.ready_for_planning


def test_exact_dates_from_ai_are_kept(monkeypatch):
    reply = {"origin": "Delhi", "destination": "Jaipur", "start_date": "2027-02-12", "end_date": "2027-02-14",
             "budget_total": 30000, "group_size": 2}
    monkeypatch.setattr(intake_agent, "_call_llm", lambda text: (reply, "test-model"))
    state, _ = parse_trip_request("Jaipur from Delhi, Feb 12 to Feb 14, budget 30000")
    assert state.constraints.travel_month is None
    assert str(state.constraints.start_date) == "2027-02-12"


# ---------- Finding 2: rate limiting ----------
def test_rate_limit_per_minute():
    limiter = RateLimiter(per_minute=3, per_hour=100, per_day_total=1000)
    results = [limiter.check("1.2.3.4", now=1000 + i)[0] for i in range(4)]
    assert results == [True, True, True, False]
    assert limiter.check("5.6.7.8", now=1004)[0]          # other visitors are not affected
    assert limiter.check("1.2.3.4", now=1000 + 61)[0]     # allowed again after a minute


def test_rate_limit_per_hour_and_daily_cap():
    limiter = RateLimiter(per_minute=100, per_hour=2, per_day_total=3)
    assert limiter.check("a", now=10)[0] and limiter.check("a", now=20)[0]
    allowed, retry, _ = limiter.check("a", now=30)
    assert not allowed and retry > 0
    assert limiter.check("b", now=40)[0]
    allowed, _, reason = limiter.check("c", now=50)       # 4th request of the day overall
    assert not allowed and "today" in reason


def test_client_ip_uses_forwarded_header():
    assert client_ip({"x-forwarded-for": "203.0.113.9, 10.0.0.1"}, "10.0.0.1") == "203.0.113.9"
    assert client_ip({}, "10.0.0.5") == "10.0.0.5"


# ---------- Intake -> Sightseeing handoff ----------
def test_intake_state_is_translated_for_sightseeing():
    server = pytest.importorskip("server")
    state = {"constraints": {"origin": "Delhi", "destination": "Jaipur", "duration_days": 3, "budget_total": 35000,
                             "budget_currency": "INR", "interests": ["food"], "group_size": 2, "pace": "packed",
                             "start_date": "2026-12-14"}}
    out = server.intake_to_sightseeing_state(state)
    assert out["days"] == 3 and out["travelers"] == 2 and out["budget"] == 35000 and out["pace"] == "packed"
    state["constraints"]["budget_currency"] = "USD"
    assert server.intake_to_sightseeing_state(state)["budget"] is None   # agent estimates in INR only
