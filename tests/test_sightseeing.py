"""
Tests for the Sightseeing & Route Agent.

Run from the project folder (the one that contains agents/ and data/):
    python3 -m pytest -v

These tests never call a real AI or the internet: they use fake providers.
"""
import copy
import json
import math

import pytest

from agents.sightseeing import (
    AIError,
    AIProvider,
    AnthropicProvider,
    GeminiProvider,
    NoAIProvider,
    OpenAICompatibleProvider,
    PACE_SETTINGS,
    extract_json,
    get_ai_provider,
    haversine_km,
    sightseeing_agent,
)
from agents.sightseeing_models import SightseeingResult

GOA = {
    "origin": "Bangalore", "destination": "Goa", "days": 3, "travelers": 4, "budget": 20000,
    "interests": ["beaches", "adventure"], "pace": "moderate", "transport": {}, "stay": {},
}


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Make sure tests never use a real AI key or OpenStreetMap."""
    monkeypatch.setenv("AI_PROVIDER", "none")
    monkeypatch.setenv("USE_NOMINATIM", "false")


# ---------- fake AI providers ----------
class FakeAI(AIProvider):
    name = "fake"

    def __init__(self, reply):
        self.reply = reply

    def complete(self, prompt):
        return self.reply


class BrokenAI(AIProvider):
    name = "broken"

    def complete(self, prompt):
        raise AIError("simulated network failure")


GOOD_AI_REPLY = json.dumps({"attractions": [
    {"name": "Virupaksha Temple", "category": "temples", "area": "Hampi Bazaar", "description": "Living temple",
     "duration_hours": 1.5, "entry_cost_per_person": 0, "best_time": "morning", "popularity": 5,
     "latitude": 10.0, "longitude": 10.0},
    {"name": "Vittala Temple", "category": "heritage", "area": "Vittala", "description": "Stone chariot",
     "duration_hours": 2, "entry_cost_per_person": 40, "best_time": "morning", "popularity": 5},
    {"name": "Matanga Hill", "category": "trekking", "area": "Hampi Bazaar", "duration_hours": 1.5,
     "best_time": "evening", "popularity": 4},
    {"name": "Lotus Mahal", "category": "history", "area": "Royal Centre", "duration_hours": 1, "popularity": 4},
]})


def all_activities(result):
    return [a for d in result["daily_itinerary"] for a in d["activities"]]


def minutes(hhmm):
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


# =========================================================================
# 1. Goa itinerary generation
# =========================================================================
def test_goa_itinerary_is_generated():
    r = sightseeing_agent(GOA)
    assert r["status"] == "ok"
    assert r["destination"] == "Goa"
    assert r["data_source"] == "local_dataset"
    assert len(r["daily_itinerary"]) == 3
    assert [d["day"] for d in r["daily_itinerary"]] == [1, 2, 3]
    assert all(d["activities"] for d in r["daily_itinerary"])
    categories = {a["category"] for a in all_activities(r)}
    assert "beach" in categories and "adventure" in categories


def test_no_attraction_is_repeated():
    names = [a["name"] for a in all_activities(sightseeing_agent(GOA))]
    assert len(names) == len(set(names))


def test_costs_add_up():
    r = sightseeing_agent(GOA)
    assert r["total_estimated_cost"] == pytest.approx(sum(d["daily_estimated_cost"] for d in r["daily_itinerary"]))
    b = r["cost_breakdown"]
    assert b["entry_fees"] + b["local_transport"] == pytest.approx(r["total_estimated_cost"])
    for d in r["daily_itinerary"]:
        day_sum = sum(a["estimated_entry_cost"] + a["estimated_local_transport_cost"] for a in d["activities"])
        assert d["daily_estimated_cost"] == pytest.approx(day_sum + d["return_to_base_transport_cost"])


def test_input_state_is_not_modified():
    state = copy.deepcopy(GOA)
    sightseeing_agent(state)
    assert state == GOA


def test_times_are_valid_and_do_not_overlap():
    r = sightseeing_agent({**GOA, "pace": "fast", "days": 2})
    for d in r["daily_itinerary"]:
        previous_end = 0
        for a in d["activities"]:
            start, end = minutes(a["start_time"]), minutes(a["end_time"])
            assert start < end
            assert start >= previous_end
            previous_end = end


def test_nearby_attractions_are_grouped_together():
    """Every day should stay in one part of the destination (no cross-region zig-zag)."""
    for dest in ("Goa", "Jaipur", "Delhi", "Mumbai"):
        r = sightseeing_agent({**GOA, "destination": dest, "budget": 50000})
        for d in r["daily_itinerary"]:
            pts = [(a["latitude"], a["longitude"]) for a in d["activities"] if a["latitude"] is not None]
            for i in range(len(pts)):
                for j in range(i + 1, len(pts)):
                    assert haversine_km(pts[i], pts[j]) < 45, (dest, d["day"])


# =========================================================================
# 2. Different destinations
# =========================================================================
@pytest.mark.parametrize("destination", ["Jaipur", "New Delhi", "Bombay", "Manali", "panjim"])
def test_other_destinations_and_aliases(destination):
    r = sightseeing_agent({**GOA, "destination": destination, "interests": ["history", "nature"]})
    assert r["status"] == "ok"
    assert r["data_source"] == "local_dataset"
    assert r["destination"] == destination
    assert all_activities(r)


def test_closed_days_are_respected():
    # 2026-12-14 is a Monday: Red Fort, National Museum, Lotus Temple, Akshardham are closed.
    r = sightseeing_agent({**GOA, "destination": "Delhi", "days": 1, "start_date": "2026-12-14",
                           "interests": ["history", "temples"]})
    day1 = [a["name"] for a in r["daily_itinerary"][0]["activities"]]
    for closed in ("Red Fort", "National Museum", "Lotus Temple", "Akshardham Temple"):
        assert closed not in day1
    assert r["daily_itinerary"][0]["date"] == "2026-12-14"


def test_departure_date_from_transport_agent_is_used():
    r = sightseeing_agent({**GOA, "destination": "Delhi", "days": 2, "departure_date": "2026-12-14"})
    assert [d["date"] for d in r["daily_itinerary"]] == ["2026-12-14", "2026-12-15"]


def test_opening_hours_are_respected():
    for dest in ("Jaipur", "Delhi", "Mumbai"):
        r = sightseeing_agent({**GOA, "destination": dest, "interests": ["history"], "pace": "fast"})
        for a in all_activities(r):
            if a["opening_hours"]:
                open_t, close_t = a["opening_hours"].split("-")
                assert minutes(a["start_time"]) >= minutes(open_t)
                assert minutes(a["end_time"]) <= minutes(close_t)


# =========================================================================
# 3. Different travel interests
# =========================================================================
def _share(result, category):
    acts = all_activities(result)
    return sum(a["category"] == category for a in acts) / len(acts)


def test_interests_change_the_plan():
    beach = sightseeing_agent({**GOA, "interests": ["beaches"], "budget": 100000})
    history = sightseeing_agent({**GOA, "interests": ["history"], "budget": 100000})
    assert _share(beach, "beach") > _share(history, "beach")
    assert _share(history, "history") > _share(beach, "history")


@pytest.mark.parametrize("interest,category", [
    ("temples", "temple"), ("shopping", "shopping"), ("food", "food"), ("nightlife", "nightlife"),
    ("nature", "nature"), ("street food", "food"), ("trekking", "adventure"),
])
def test_each_interest_is_understood(interest, category):
    r = sightseeing_agent({**GOA, "destination": "Delhi" if category != "adventure" else "Manali",
                           "interests": [interest], "budget": 100000})
    assert category in {a["category"] for a in all_activities(r)}


def test_unknown_interest_gives_a_note_not_an_error():
    r = sightseeing_agent({**GOA, "interests": ["underwater basket weaving"]})
    assert r["status"] == "ok"
    assert any("Did not recognise" in n for n in r["agent_notes"])


def test_interests_as_comma_string_are_accepted():
    r = sightseeing_agent({**GOA, "interests": "beaches, food"})
    assert r["status"] == "ok"


# =========================================================================
# 4. One-day trips and pace
# =========================================================================
def test_one_day_trip():
    r = sightseeing_agent({**GOA, "days": 1})
    assert r["status"] == "ok"
    assert len(r["daily_itinerary"]) == 1
    assert 1 <= len(r["daily_itinerary"][0]["activities"]) <= PACE_SETTINGS["moderate"]["max_activities"]


@pytest.mark.parametrize("pace", ["relaxed", "moderate", "fast"])
def test_days_are_never_overloaded(pace):
    r = sightseeing_agent({**GOA, "destination": "Jaipur", "pace": pace, "budget": 100000})
    limits = PACE_SETTINGS[pace]
    for d in r["daily_itinerary"]:
        assert len(d["activities"]) <= limits["max_activities"]
        assert sum(a["estimated_duration_hours"] for a in d["activities"]) <= limits["max_activity_hours"]


def test_unknown_pace_falls_back_to_moderate():
    r = sightseeing_agent({**GOA, "pace": "turbo"})
    assert r["pace"] == "moderate"
    assert any("Unknown pace" in n for n in r["agent_notes"])


def test_more_days_than_attractions():
    r = sightseeing_agent({**GOA, "destination": "Jaipur", "days": 10})
    assert r["status"] == "ok"
    assert len(r["daily_itinerary"]) == 10


# =========================================================================
# 5. Invalid inputs
# =========================================================================
@pytest.mark.parametrize("bad_state", [
    {"days": 3, "travelers": 2},                            # destination missing
    {**GOA, "destination": "   "},                          # empty destination
    {**GOA, "days": 0},                                     # zero days
    {**GOA, "days": "three"},                               # not a number
    {**GOA, "travelers": -2},                               # negative travellers
    {**GOA, "budget": -500},                                # negative budget
])
def test_invalid_inputs_return_error_not_crash(bad_state):
    r = sightseeing_agent(bad_state)
    assert r["status"] == "error"
    assert r["daily_itinerary"] == []
    assert r["agent_notes"]
    json.dumps(r)


def test_missing_destination_asks_for_it():
    r = sightseeing_agent({"days": 2})
    assert "destination" in r["needs_input"]


def test_non_dict_input():
    for bad in (None, "Goa", 42, ["Goa"]):
        assert sightseeing_agent(bad)["status"] == "error"


def test_missing_optional_fields_are_fine():
    r = sightseeing_agent({"destination": "Goa", "days": 2})
    assert r["status"] == "ok"
    assert r["budget_guidance"]["suggested_sightseeing_limit"] is None


# =========================================================================
# 6. API failure and local fallback
# =========================================================================
def test_ai_failure_uses_generic_fallback():
    r = sightseeing_agent({**GOA, "destination": "Badami"}, ai_provider=BrokenAI())
    assert r["status"] == "ok"
    assert r["data_source"] == "generic_fallback"
    assert all_activities(r)
    assert any("AI unavailable" in n for n in r["agent_notes"])


@pytest.mark.parametrize("reply", [
    "Sure! Here are some great places to visit in Badami...",   # no JSON at all
    '{"attractions": [ {"name": "Broken", ',                   # cut-off JSON
    '{"attractions": []}',                                      # empty list
    '{"attractions": [{"category": "history"}]}',               # missing name
    '{"places": [{"name": "X", "category": "history"}]}',       # wrong key
])
def test_malformed_ai_reply_uses_fallback(reply):
    r = sightseeing_agent({**GOA, "destination": "Badami"}, ai_provider=FakeAI(reply))
    assert r["status"] == "ok"
    assert r["data_source"] == "generic_fallback"


def test_no_ai_configured_uses_fallback():
    r = sightseeing_agent({**GOA, "destination": "Badami"}, ai_provider=NoAIProvider())
    assert r["data_source"] == "generic_fallback"


def test_valid_ai_reply_is_used_and_coordinates_are_not_trusted():
    r = sightseeing_agent({**GOA, "destination": "Badami", "days": 2}, ai_provider=FakeAI(GOOD_AI_REPLY))
    assert r["data_source"] == "ai_generated (fake)"
    names = {a["name"] for a in all_activities(r)}
    assert "Virupaksha Temple" in names
    assert all(a["latitude"] is None for a in all_activities(r))  # AI coordinates were removed
    assert {a["category"] for a in all_activities(r)} <= {"temple", "history", "adventure"}


def test_geocoder_fills_coordinates_for_ai_places():
    class FakeGeocoder:
        def geocode(self, query):
            return {"Badami": (15.335, 76.46)}.get(query, (15.33, 76.46))

    r = sightseeing_agent({**GOA, "destination": "Badami", "days": 2}, ai_provider=FakeAI(GOOD_AI_REPLY),
                          geocoder=FakeGeocoder())
    assert all(a["latitude"] is not None for a in all_activities(r))


def test_local_data_does_not_need_ai():
    """Known destinations never call the AI, so a broken AI changes nothing."""
    assert sightseeing_agent(GOA, ai_provider=BrokenAI()) == sightseeing_agent(GOA, ai_provider=NoAIProvider())


def test_extract_json_helper():
    assert extract_json('```json\n{"a": 1}\n```') == {"a": 1}
    with pytest.raises(AIError):
        extract_json("no json here")
    with pytest.raises(AIError):
        extract_json("")


def test_provider_is_configured_from_environment(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "gemini")
    monkeypatch.delenv("AI_API_KEY", raising=False)
    assert isinstance(get_ai_provider(), NoAIProvider)          # no key -> no AI
    monkeypatch.setenv("AI_API_KEY", "test-key")
    assert isinstance(get_ai_provider(), GeminiProvider)
    monkeypatch.setenv("AI_PROVIDER", "groq")
    assert isinstance(get_ai_provider(), OpenAICompatibleProvider)
    monkeypatch.setenv("AI_PROVIDER", "anthropic")
    assert isinstance(get_ai_provider(), AnthropicProvider)
    monkeypatch.setenv("AI_PROVIDER", "none")
    assert isinstance(get_ai_provider(), NoAIProvider)


# =========================================================================
# 7. Budget-related activity selection
# =========================================================================
EXPENSIVE = {"Parasailing at Calangute", "Grande Island boat and snorkelling trip"}


def test_low_budget_avoids_expensive_activities():
    r = sightseeing_agent({**GOA, "interests": ["adventure"], "budget": 8000})
    names = {a["name"] for a in all_activities(r)}
    assert not names & EXPENSIVE
    assert any("Skipped to stay within" in n for n in r["agent_notes"])


def test_high_budget_allows_paid_activities():
    r = sightseeing_agent({**GOA, "interests": ["adventure"], "budget": 300000})
    assert any(a["estimated_entry_cost"] > 0 for a in all_activities(r) if a["category"] == "adventure")


def test_cheaper_alternative_preferred_in_jaipur():
    """The Rs.12,000 balloon ride must never beat cheaper adventure options on a normal budget."""
    r = sightseeing_agent({**GOA, "destination": "Jaipur", "interests": ["adventure"], "budget": 30000})
    assert "Hot air balloon ride" not in {a["name"] for a in all_activities(r)}


def test_budget_limit_uses_transport_and_stay_when_known():
    r = sightseeing_agent({**GOA, "transport": {"total_cost": 6000}, "stay": {"total_cost": 6000}})
    # (20000 - 6000 - 6000) * 0.45 = 3600
    assert r["budget_guidance"]["suggested_sightseeing_limit"] == pytest.approx(3600)
    assert "left after transport and stay" in r["budget_guidance"]["how_calculated"]


def test_agent_does_not_change_the_budget():
    r = sightseeing_agent(GOA)
    assert r["budget_guidance"]["trip_budget"] == GOA["budget"]
    assert "Budget" in r["budget_guidance"]["note"]


# =========================================================================
# 8. Correct JSON output structure
# =========================================================================
REQUIRED_TOP = {"status", "destination", "daily_itinerary", "total_estimated_cost", "route_summary",
                "agent_notes", "cost_breakdown", "budget_guidance", "data_source"}
REQUIRED_DAY = {"day", "theme", "activities", "daily_estimated_cost"}
REQUIRED_ACTIVITY = {"name", "category", "description", "estimated_duration_hours", "estimated_entry_cost",
                     "estimated_local_transport_cost", "latitude", "longitude", "start_time", "end_time"}


@pytest.mark.parametrize("state", [GOA, {**GOA, "destination": "Badami"}, {"days": 1}])
def test_output_is_json_and_matches_schema(state):
    r = sightseeing_agent(state)
    text = json.dumps(r)                      # must not raise
    assert json.loads(text) == r
    SightseeingResult.model_validate(r)       # matches the Pydantic model
    assert REQUIRED_TOP <= set(r)
    for d in r["daily_itinerary"]:
        assert REQUIRED_DAY <= set(d)
        for a in d["activities"]:
            assert REQUIRED_ACTIVITY <= set(a)
            assert len(a["start_time"]) == 5 and a["start_time"][2] == ":"
            assert not math.isnan(a["estimated_entry_cost"])


def test_no_budget_does_not_add_pricey_extras_nobody_asked_for():
    r = sightseeing_agent({"destination": "Jaipur", "days": 4, "travelers": 2})
    assert "Hot air balloon ride" not in {a["name"] for a in all_activities(r)}


# ---------------------------------------------------------------- swap an idea into a day
from agents.sightseeing import swap_into_day  # noqa: E402


def _jaipur_plan(pace="relaxed"):
    trip = {"destination": "Jaipur", "days": 2, "travelers": 2, "budget": 35000, "interests": ["history"], "pace": pace}
    return trip, sightseeing_agent(trip)


def test_swap_adds_an_idea_and_makes_room_on_a_full_day():
    trip, plan = _jaipur_plan()
    day = plan["daily_itinerary"][0]
    idea = day["alternatives"][0]
    out = swap_into_day(trip, plan, 1, idea)
    assert out["ok"], out["message"]
    names = [a["name"] for a in out["sightseeing"]["daily_itinerary"][0]["activities"]]
    assert idea.split(" (")[0] in names and len(names) <= 2              # relaxed pace: max 2 stops
    alts = out["sightseeing"]["daily_itinerary"][0]["alternatives"]
    assert any("swapped out" in a for a in alts)                           # the removed stop is offered back
    assert out["sightseeing"]["total_estimated_cost"] == pytest.approx(
        sum(d["daily_estimated_cost"] for d in out["sightseeing"]["daily_itinerary"]))
    assert plan["daily_itinerary"][0]["activities"] != out["sightseeing"]["daily_itinerary"][0]["activities"]


def test_swap_refuses_duplicates_unknown_places_and_bad_days():
    trip, plan = _jaipur_plan()
    planned = plan["daily_itinerary"][1]["activities"][0]["name"]
    assert not swap_into_day(trip, plan, 1, planned)["ok"]
    assert "Couldn't find" in swap_into_day(trip, plan, 1, "Eiffel Tower")["message"]
    assert "no day 5" in swap_into_day(trip, plan, 5, "Hawa Mahal")["message"]


def test_swap_ignores_notes_in_the_idea_label():
    trip, plan = _jaipur_plan(pace="fast")
    alt = plan["daily_itinerary"][0]["alternatives"][0]
    out = swap_into_day(trip, plan, 1, f"{alt.split(' (')[0]} (higher cost, ~Rs.200/person)")
    assert out["ok"], out["message"]
