"""Weather agent: forecast handling and rain-aware re-planning (Open-Meteo is mocked, no network)."""
from datetime import date, timedelta

import requests

from agents.sightseeing import sightseeing_agent
from agents.weather import is_outdoor, weather_agent

TODAY = date(2026, 11, 28)
GOA = (15.49, 73.83)


def forecast(pattern):
    """pattern: list of (weather_code, rain_chance_percent, rain_mm) repeated over the requested days."""
    def fake(lat, lon, start, end):
        n = (end - start).days + 1
        rows = [pattern[i % len(pattern)] for i in range(n)]
        return {"daily": {"time": [(start + timedelta(days=i)).isoformat() for i in range(n)],
                          "weather_code": [r[0] for r in rows], "precipitation_probability_max": [r[1] for r in rows],
                          "precipitation_sum": [r[2] for r in rows], "temperature_2m_max": [31] * n, "temperature_2m_min": [24] * n}}
    return fake


def trip(**kw):
    base = {"destination": "Goa", "days": 3, "travelers": 2, "interests": ["beaches"], "pace": "moderate", "start_date": "2026-12-01"}
    return {**base, **kw}


def outdoor_on(result, day_no):
    day = result["sightseeing"]["daily_itinerary"][day_no - 1]
    return [a["name"] for a in day["activities"] if is_outdoor(a)]


def test_classifies_outdoor_and_indoor_stops():
    assert is_outdoor({"name": "Baga Beach", "category": "beach"})
    assert is_outdoor({"name": "Amber Fort", "category": "history"})
    assert is_outdoor({"name": "Nahargarh sunset point", "category": "history"})
    assert not is_outdoor({"name": "City Palace Museum", "category": "history"})
    assert not is_outdoor({"name": "Se Cathedral", "category": "history"})


def test_rainy_day_moves_outdoor_stops_to_a_drier_day():
    t = trip()
    plan = sightseeing_agent(t)
    wet_before = outdoor_on({"sightseeing": plan}, 2)
    r = weather_agent(t, plan, GOA, forecast=forecast([(2, 10, 0), (63, 85, 14), (1, 5, 0)]), today=TODAY)
    assert r["status"] == "ok" and r["moves"]
    assert len(outdoor_on(r, 2)) < len(wet_before)
    assert any("85% chance of rain" in line for line in r["logs"])
    # every stop is still somewhere in the trip, nothing is lost
    names = lambda s: sorted(a["name"] for d in s["daily_itinerary"] for a in d["activities"])
    assert names(r["sightseeing"]) == names(plan)
    days = r["sightseeing"]["daily_itinerary"]
    assert days[1]["weather"]["wet"] and days[1]["weather"]["advice"]
    assert days[0]["weather"]["summary"] == "Partly cloudy" and not days[0]["weather"]["wet"]
    assert r["sightseeing"]["total_estimated_cost"] == round(sum(d["daily_estimated_cost"] for d in days), 2)


def test_moved_days_are_retimed_in_order():
    t = trip()
    r = weather_agent(t, sightseeing_agent(t), GOA, forecast=forecast([(2, 10, 0), (63, 85, 14), (1, 5, 0)]), today=TODAY)
    for day in r["sightseeing"]["daily_itinerary"]:
        times = [a["start_time"] for a in day["activities"]]
        assert times == sorted(times)


def test_dry_forecast_changes_nothing():
    t = trip()
    plan = sightseeing_agent(t)
    r = weather_agent(t, plan, GOA, forecast=forecast([(1, 10, 0)]), today=TODAY)
    assert not r["moves"] and not r["warnings"]
    assert [d["activities"] for d in r["sightseeing"]["daily_itinerary"]] == [d["activities"] for d in plan["daily_itinerary"]]
    assert "no heavy rain" in r["logs"][0]


def test_rain_every_day_warns_instead_of_moving():
    t = trip()
    r = weather_agent(t, sightseeing_agent(t), GOA, forecast=forecast([(63, 90, 20)]), today=TODAY)
    assert not r["moves"] and r["warnings"]
    assert any("umbrella" in line for line in r["logs"])


def test_needs_dates_and_respects_forecast_range():
    plan = sightseeing_agent(trip())
    assert weather_agent(trip(start_date=None), plan, GOA, forecast=forecast([(1, 0, 0)]), today=TODAY)["status"] == "no_dates"
    far = weather_agent(trip(start_date="2027-03-01"), plan, GOA, forecast=forecast([(1, 0, 0)]), today=TODAY)
    assert far["status"] == "too_far" and "16 days" in far["logs"][0]


def test_trip_partly_beyond_the_forecast_only_checks_known_days():
    t = trip(start_date=(TODAY + timedelta(days=15)).isoformat())
    r = weather_agent(t, sightseeing_agent(t), GOA, forecast=forecast([(1, 5, 0)]), today=TODAY)
    days = r["sightseeing"]["daily_itinerary"]
    assert days[0]["weather"]["summary"] == "Mostly clear" and days[2]["weather"]["summary"] == "No forecast yet"


def test_forecast_service_down_keeps_the_plan():
    def down(*a):
        raise requests.ConnectionError("offline")
    t = trip()
    plan = sightseeing_agent(t)
    r = weather_agent(t, plan, GOA, forecast=down, today=TODAY)
    assert r["status"] == "unavailable" and r["sightseeing"]["daily_itinerary"] == plan["daily_itinerary"]


def test_weather_endpoint_updates_trip_state(monkeypatch):
    import agents.weather as weather_module
    import server
    monkeypatch.setattr(weather_module, "fetch_forecast", forecast([(2, 10, 0), (63, 85, 14), (1, 5, 0)]))
    monkeypatch.setattr(weather_module, "date", type("D", (date,), {"today": staticmethod(lambda: TODAY)}))
    state = {"constraints": {"destination": "Goa", "duration_days": 3, "group_size": 2, "interests": ["beaches"],
                             "pace": "balanced", "start_date": "2026-12-01"}}
    state = server.sightseeing(server.TransportStayHandoff(trip_state=state))["trip_state"]
    out = server.weather(server.TransportStayHandoff(trip_state=state))
    assert out["result"]["status"] == "ok" and out["trip_state"]["weather"]["days"]
    assert any(log["agent"] == "weather" for log in out["trip_state"]["agent_logs"])
    assert out["trip_state"]["sightseeing"]["daily_itinerary"][1]["weather"]["wet"]
