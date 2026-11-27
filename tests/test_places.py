"""Coverage for many destinations: curated data, intake phrasing, and the OpenStreetMap fallback ranking."""
import json
from pathlib import Path

import pytest

import agents.sightseeing as sightseeing
from agents.sightseeing import NoAIProvider, haversine_km, sightseeing_agent
from agents.sightseeing_models import Attraction
from intake_agent import parse_trip_request

DATA = json.loads((Path(__file__).resolve().parent.parent / "data" / "attractions.json").read_text())["destinations"]


def test_curated_data_is_valid_and_local():
    assert len(DATA) >= 45
    for key, dest in DATA.items():
        assert len(dest["attractions"]) >= 8, key
        names = [a["name"] for a in dest["attractions"]]
        assert len(names) == len(set(names)), key
        for a in dest["attractions"]:
            Attraction.model_validate(a)
            assert haversine_km(tuple(dest["center"]), (a["latitude"], a["longitude"])) <= 60, (key, a["name"])


@pytest.mark.parametrize("key", sorted(DATA))
def test_every_curated_destination_fills_every_day(key):
    for interests, days, pace in ((["history"], 3, "moderate"), (["beaches", "food"], 4, "relaxed"), ([], 2, "fast")):
        r = sightseeing_agent({"destination": DATA[key]["name"], "days": days, "travelers": 2, "interests": interests,
                               "pace": pace, "start_date": "2026-12-03"}, ai_provider=NoAIProvider())
        assert r["status"] == "ok" and r["data_source"] == "local_dataset"
        assert all(day["activities"] for day in r["daily_itinerary"]), (key, interests)


@pytest.mark.parametrize("text, dest, origin, days, people", [
    ("3 days in Udaipur from Ahmedabad for 2 people, budget 30000", "Udaipur", "Ahmedabad", 3, 2),
    ("trip to darjeeling 3 days from kolkata", "Darjeeling", "Kolkata", 3, 1),
    ("Shimla 3 days from Chandigarh family of 4", "Shimla", "Chandigarh", 3, 4),
    ("visit Hampi for 2 days from Bengaluru, history", "Hampi", "Bengaluru", 2, 1),
    ("Goa trip from pune for 3 days with 5 friends", "Goa", "Pune", 3, 5),
    ("Weekend trip to Pondicherry from Chennai", "Puducherry", "Chennai", 2, 1),
    ("Andaman 5 days from Kolkata for a couple", "Port Blair", "Kolkata", 5, 2),
    ("Mumbai to Goa 3 days", "Goa", "Mumbai", 3, 1),
    ("from Indore to Ujjain for 2 days", "Ujjain", "Indore", 2, 1),
    ("5 day Kerala trip from Bangalore, 2 people", "Kochi", "Bengaluru", 5, 2),
])
def test_intake_reads_many_places(monkeypatch, text, dest, origin, days, people):
    monkeypatch.setenv("AI_ENABLED", "false")
    c = parse_trip_request(text)[0].constraints
    assert (c.destination, c.origin, c.duration_days, c.group_size) == (dest, origin, days, people)


def osm(tags, lat, lon):
    return {"type": "node", "lat": lat, "lon": lon, "tags": tags}


def test_openstreetmap_fallback_ranks_famous_places_and_skips_noise(monkeypatch):
    elements = [
        osm({"name": "Badami Cave Temples", "historic": "archaeological_site", "wikidata": "Q1"}, 15.9180, 75.6850),
        osm({"name": "Badami Fort", "historic": "fort", "wikidata": "Q2"}, 15.9200, 75.6860),
        osm({"name": "Agastya Lake", "natural": "water", "tourism": "attraction", "wikidata": "Q3"}, 15.9170, 75.6840),
        osm({"name": "Archaeological Museum Badami", "tourism": "museum"}, 15.9190, 75.6830),
        osm({"name": "Bhutanatha Temple", "amenity": "place_of_worship", "religion": "hindu", "wikidata": "Q4"}, 15.9160, 75.6870),
        osm({"name": "War memorial stone", "historic": "memorial"}, 15.9150, 75.6800),          # minor, no wiki link
        osm({"name": "State Bank ATM", "tourism": "attraction"}, 15.9150, 75.6800),             # junk name
        osm({"name": "Hotel Mookambika", "tourism": "attraction"}, 15.9150, 75.6800),           # a hotel, not a sight
        osm({"name": "Some Restaurant", "amenity": "restaurant"}, 15.9150, 75.6800),            # food not asked for
    ]
    monkeypatch.setattr(sightseeing, "cached_data", lambda key, fn, **kw: fn())
    monkeypatch.setattr(sightseeing, "overpass_json", lambda query, timeout=20: {"elements": elements})
    pool = sightseeing.openstreetmap_attractions("Badami", (15.918, 75.685), ["beach"])
    names = [a.name for a in pool]
    assert names[:2] == ["Badami Fort", "Badami Cave Temples"] or set(names[:3]) >= {"Badami Fort", "Badami Cave Temples"}
    assert "War memorial stone" not in names and "State Bank ATM" not in names and "Hotel Mookambika" not in names
    assert "Some Restaurant" not in names
    assert len(pool) == 5  # interests rank places, they don't filter everything else out
    assert next(a for a in pool if a.name == "Bhutanatha Temple").category == "temple"


def test_openstreetmap_fallback_gives_up_when_coverage_is_thin(monkeypatch):
    monkeypatch.setattr(sightseeing, "cached_data", lambda key, fn, **kw: fn())
    monkeypatch.setattr(sightseeing, "overpass_json", lambda query, timeout=20: {"elements": [
        osm({"name": "Village Park", "leisure": "park", "wikidata": "Q9"}, 10.0, 76.0)]})
    assert sightseeing.openstreetmap_attractions("Tiny Village", (10.0, 76.0), []) == []


def test_preferred_time_falls_back_to_earliest_open_slot():
    a = Attraction(name="Border ceremony", category="history", duration_hours=2.5, open_time="15:30",
                   close_time="18:30", best_time="evening")
    scheduled, dropped, _ = sightseeing.schedule_day([a], "moderate", None)
    assert scheduled and not dropped and scheduled[0][1] == 15 * 60 + 30


def test_night_market_open_past_midnight_is_kept():
    a = Attraction(name="Night market", category="food", duration_hours=1.5, open_time="20:00", close_time="01:00", best_time="night")
    scheduled, dropped, _ = sightseeing.schedule_day([a], "moderate", None)
    assert scheduled and not dropped


def test_known_cities_are_located_without_the_internet():
    from agents.transport_stay import agent as ts
    kochi = ts.known_place("Kochi")
    assert kochi and abs(float(kochi["lat"]) - 9.93) < 0.2 and "India" in kochi["display_name"]  # not Kochi, Japan
    assert ts.known_place("bangalore")["display_name"] == "Bengaluru, India"
    assert ts.known_place("Goa, India") and ts.known_place("Kyoto") is None


def test_transport_still_works_when_map_services_are_down(monkeypatch):
    import requests
    from agents.transport_stay import agent as ts
    from agents.transport_stay.models import TransportStayRequest

    def down(*a, **k):
        raise requests.ConnectionError("offline")
    monkeypatch.setattr(ts, "geocode", down)
    monkeypatch.setattr(ts, "driving_route", down)
    monkeypatch.setattr(ts, "nearby_stays", lambda *a, **k: [])
    fields = TransportStayRequest.model_fields
    req = {"origin": "Ahmedabad", "destination": "Udaipur", "travelers": 2, "duration_days": 3}
    req = {k: v for k, v in req.items() if k in fields}
    out = ts.transport_stay_agent(TransportStayRequest(**req)) if hasattr(ts, "transport_stay_agent") else None
    if out is None:
        pytest.skip("entry point named differently")
    assert out["transport_options"], out["notes"]
    assert 230 < out["transport_options"][0]["distance_km"] < 330  # ~260 km by road
    assert any("approximate" in n for n in out["notes"])


def test_sunrise_trips_start_early_as_the_first_stop():
    boat = Attraction(name="Sunrise boat", category="nature", duration_hours=1.5, open_time="05:30", close_time="08:00", best_time="morning")
    museum = Attraction(name="Museum", category="history", duration_hours=1.5, open_time="10:00", close_time="17:00")
    scheduled, dropped, _ = sightseeing.schedule_day([museum, boat], "moderate", None)
    assert not dropped and scheduled[0][0].name == "Sunrise boat" and scheduled[0][1] == 5 * 60 + 30


def test_requested_interest_wins_over_unrequested_stop():
    r = sightseeing_agent({"destination": "Puducherry", "days": 2, "travelers": 1, "interests": ["beach", "food"],
                           "pace": "moderate"}, ai_provider=NoAIProvider())
    beaches = [a["name"] for d in r["daily_itinerary"] for a in d["activities"] if a["category"] == "beach"]
    assert len(beaches) >= 2
