"""Offline coverage for the free, three-stage TravelMate workflow."""
from datetime import date

import pytest

import intake_agent
from agents import sightseeing
from agents.sightseeing_models import Attraction
from agents.transport_stay import agent as transport_agent


def test_local_intake_extracts_trip_without_ai(monkeypatch):
    monkeypatch.setenv("AI_ENABLED", "false")
    monkeypatch.setattr(intake_agent, "_call_llm", lambda *_: pytest.fail("AI must stay off"))
    state, model = intake_agent.parse_trip_request(
        "Plan a relaxed 3-day trip to Jaipur for two people, leaving from Delhi. "
        "Budget INR 35,000. We love history, food, and markets."
    )
    constraints = state.constraints
    assert model == "local-rules"
    assert constraints.origin == "Delhi"
    assert constraints.destination == "Jaipur"
    assert constraints.duration_days == 3
    assert constraints.group_size == 2
    assert constraints.budget_total == 35000
    assert constraints.interests == ["history", "shopping", "food"]
    assert constraints.pace == "relaxed"


def test_intake_asks_exact_dates_for_month_only(monkeypatch):
    monkeypatch.setenv("AI_ENABLED", "false")
    state, _ = intake_agent.parse_trip_request("Trip from Delhi to Jaipur in March 2027 for 2 days")
    assert state.constraints.start_date is None
    assert state.constraints.duration_days == 2
    assert any("what dates" in question.casefold() for question in state.clarifying_questions)


def test_transport_stay_composes_route_and_stay_estimates(monkeypatch):
    monkeypatch.setattr(transport_agent, "geocode", lambda place: {
        "lat": "26.9" if place == "Jaipur" else "28.6",
        "lon": "75.8" if place == "Jaipur" else "77.2",
        "display_name": place + ", India",
    })
    monkeypatch.setattr(transport_agent, "driving_route", lambda *_: {"distance": 280000, "duration": 24000})
    monkeypatch.setattr(transport_agent, "nearby_stays", lambda *_: [
        {"type": "node", "lat": 26.9, "lon": 75.8, "tags": {"name": "Example Hostel", "tourism": "hostel"}}
    ])
    result = transport_agent.transport_stay_agent({
        "origin": "Delhi", "destination": "Jaipur", "travelers": 2,
        "duration_days": 3, "budget": 35000, "currency": "INR",
    })
    assert result["status"] == "ok"
    assert result["transport_options"]
    assert result["stay_options"][0]["estimated_total"] == 1600
    assert abs(result["destination_latitude"] - 26.9) < 0.05  # curated town centre (data/attractions.json)
    assert result["estimated_total"] is not None


def test_transport_stay_keeps_partial_results_when_map_services_fail(monkeypatch):
    monkeypatch.setattr(transport_agent, "geocode", lambda place: {
        "lat": "26.9", "lon": "75.8", "display_name": place
    })
    def failed(*_args, **_kwargs):
        import requests
        raise requests.Timeout("offline")
    monkeypatch.setattr(transport_agent, "driving_route", failed)
    monkeypatch.setattr(transport_agent, "nearby_stays", failed)
    result = transport_agent.transport_stay_agent({"origin": "Delhi", "destination": "Jaipur"})
    assert result["status"] == "partial"
    assert any("temporarily unavailable" in note for note in result["notes"])
    assert result["stay_options"][0]["category"] == "Map search"
    assert result["stay_options"][0]["estimated_total"] is None
    # A Google Maps search that always shows places (the old OpenStreetMap query opened an empty map).
    assert result["stay_options"][0]["booking_url"].startswith("https://www.google.com/maps/search/?api=1&query=hotels%20in%20Jaipur")


def test_unknown_destination_uses_openstreetmap_pois(monkeypatch):
    pois = [
        Attraction(name="City History Museum", category="history", area="Center", description="Museum",
                   duration_hours=2, entry_cost_per_person=0, best_time="morning", popularity=4,
                   latitude=1.0, longitude=1.0),
        Attraction(name="Central Park", category="nature", area="Center", description="Park",
                   duration_hours=1, entry_cost_per_person=0, best_time="afternoon", popularity=3,
                   latitude=1.01, longitude=1.01),
    ]
    monkeypatch.setattr(sightseeing, "openstreetmap_attractions", lambda *_args, **_kwargs: pois)
    result = sightseeing.sightseeing_agent(
        {"destination": "Exampleville", "days": 2, "travelers": 2, "interests": ["history"], "pace": "moderate"},
        ai_provider=sightseeing.NoAIProvider(), city_center=(1.0, 1.0),
    )
    assert result["status"] == "ok"
    assert result["data_source"] == "openstreetmap"
    assert result["daily_itinerary"]
    assert any("OpenStreetMap" in note for note in result["agent_notes"])


def test_stays_are_searched_near_the_town_not_the_middle_of_a_state(monkeypatch):
    # Nominatim's "Goa" is the middle of the state (inland). The curated centre is Panaji.
    monkeypatch.setattr(transport_agent, "geocode", lambda place: {
        "lat": "15.35", "lon": "74.05", "display_name": place, "addresstype": "state", "place_rank": 8})
    monkeypatch.setattr(transport_agent, "driving_route", lambda *_: {"distance": 560000, "duration": 36000})
    seen = []
    def stays(point, radius=3500):
        seen.append((round(float(point["lat"]), 2), radius))
        return [{"tags": {"name": f"Stay {i}", "tourism": "hotel"}, "lat": 15.49, "lon": 73.83} for i in range(3)]
    monkeypatch.setattr(transport_agent, "nearby_stays", stays)
    result = transport_agent.transport_stay_agent({"origin": "Bangalore", "destination": "Goa", "travelers": 2})
    assert seen[0][0] == 15.49                      # Panaji, from data/attractions.json
    assert round(result["destination_latitude"], 2) == 15.49
    assert len(result["stay_options"]) == 3


def test_stay_search_widens_until_places_are_found(monkeypatch):
    monkeypatch.setattr(transport_agent, "geocode", lambda place: {"lat": "11.0", "lon": "76.0", "display_name": place})
    monkeypatch.setattr(transport_agent, "driving_route", lambda *_: {"distance": 300000, "duration": 18000})
    radii = []
    def stays(point, radius=3500):
        radii.append(radius)
        return [] if radius < 20000 else [{"tags": {"name": f"Lodge {i}", "tourism": "guest_house"}, "lat": 11, "lon": 76} for i in range(4)]
    monkeypatch.setattr(transport_agent, "nearby_stays", stays)
    result = transport_agent.transport_stay_agent({"origin": "Bangalore", "destination": "Ooty"})
    assert radii == [3500, 9000, 20000]
    assert result["stay_options"][0]["name"].startswith("Lodge")
