"""Tests for live prices (SerpApi Google Flights + Google Hotels). No network: SerpApi is faked."""
from datetime import date

import pytest

from agents import live_prices as lp

FLIGHTS = {
    "best_flights": [
        {"flights": [{"airline": "IndiGo", "flight_number": "6E 2171",
                      "departure_airport": {"id": "DEL", "time": "2027-02-12 06:10"},
                      "arrival_airport": {"id": "JAI", "time": "2027-02-12 07:15"}}],
         "total_duration": 65, "price": 9840, "airline_logo": "https://www.gstatic.com/x.png"},
    ],
    "other_flights": [
        {"flights": [{"airline": "SpiceJet", "flight_number": "SG 1", "departure_airport": {"id": "DEL", "time": "x 18:30"},
                      "arrival_airport": {"id": "JAI", "time": "x 19:40"}},
                     {"airline": "SpiceJet", "flight_number": "SG 2", "departure_airport": {"id": "X", "time": "x"},
                      "arrival_airport": {"id": "JAI", "time": "x 21:55"}}],
         "total_duration": 205, "price": 8890, "airline_logo": "http://not-https/logo.png"},
        {"flights": [], "price": 100},                      # no legs -> skipped
        {"flights": [{"airline": "X"}], "price": "n/a"},    # no numeric price -> skipped
    ],
    "price_insights": {"price_level": "typical", "typical_price_range": [8000, 12500]},
    "search_metadata": {"google_flights_url": "https://www.google.com/travel/flights"},
}
HOTELS = {"properties": [
    {"name": "Hotel A", "type": "hotel", "overall_rating": 4.6, "link": "https://a.example",
     "rate_per_night": {"extracted_lowest": 2650}, "total_rate": {"extracted_lowest": 7950}},
    {"name": "Hostel B", "type": "hostel", "link": "http://insecure.example", "rate_per_night": {"extracted_lowest": 899}},
    {"name": "No price", "type": "hotel"},
]}


@pytest.fixture
def fake_serpapi(monkeypatch):
    calls = []

    def fake(params):
        calls.append(params)
        return dict(FLIGHTS if params["engine"] == "google_flights" else HOTELS)

    monkeypatch.setenv("SERPAPI_KEY", "test-key")
    monkeypatch.setenv("LIVE_SEARCHES_PER_DAY", "3")
    monkeypatch.setattr(lp, "_serpapi", fake)
    monkeypatch.setattr(lp, "BUDGET", lp.LivePriceBudget())
    return calls


TRIP = {"origin": "Delhi", "destination": "Jaipur", "travelers": 2}


def test_no_key_means_not_configured(monkeypatch):
    monkeypatch.delenv("SERPAPI_KEY", raising=False)
    assert lp.live_prices(TRIP, date(2027, 2, 12), date(2027, 2, 15))["status"] == "not_configured"


def test_flights_are_parsed_sorted_and_multiplied(fake_serpapi):
    r = lp.live_prices(TRIP, date(2027, 2, 12), date(2027, 2, 15))
    f = r["flights"]
    assert f["status"] == "ok" and f["trip_type"] == "round trip"
    assert [o["airline"] for o in f["options"]] == ["SpiceJet", "IndiGo"]          # cheapest first
    assert f["options"][0]["total_price"] == 8890 * 2 and f["options"][0]["stops"] == 1
    assert f["options"][0]["airline_logo"] is None                                   # non-https dropped
    params = next(p for p in fake_serpapi if p["engine"] == "google_flights")
    assert params["departure_id"] == "DEL" and params["arrival_id"] == "JAI" and params["type"] == 1
    assert params["return_date"] == "2027-02-15" and params["currency"] == "INR" and params["adults"] == 1


def test_hotels_are_parsed_and_unsafe_links_removed(fake_serpapi):
    h = lp.live_prices(TRIP, date(2027, 2, 12), date(2027, 2, 15))["hotels"]
    assert h["nights"] == 3 and h["rooms_assumed"] == 1
    assert [o["name"] for o in h["options"]] == ["Hostel B", "Hotel A"]
    assert h["options"][0]["link"] is None and h["options"][1]["link"] == "https://a.example"
    assert h["options"][0]["total_price"] == 899 * 3          # no total from Google -> nightly x nights


def test_repeat_check_is_served_from_cache(fake_serpapi):
    lp.live_prices(TRIP, date(2027, 2, 12), date(2027, 2, 15))
    again = lp.live_prices(TRIP, date(2027, 2, 12), date(2027, 2, 15))
    assert len(fake_serpapi) == 2
    assert again["flights"]["from_cache"] and again["hotels"]["from_cache"]


def test_daily_cap_protects_the_free_plan(fake_serpapi):
    lp.live_prices(TRIP, date(2027, 2, 12), date(2027, 2, 15))                       # 2 searches
    r = lp.live_prices({**TRIP, "destination": "Goa"}, date(2027, 2, 12), date(2027, 2, 15))  # 3rd ok, 4th blocked
    assert len(fake_serpapi) == 3
    assert r["hotels"]["status"] == "unavailable" and "used up" in r["hotels"]["message"]
    assert r["quota"]["searches_left_today"] == 0


def test_one_day_trip_is_one_way_with_one_night(fake_serpapi):
    r = lp.live_prices(TRIP, date(2027, 2, 12), date(2027, 2, 12))
    assert r["flights"]["trip_type"] == "one way" and r["hotels"]["nights"] == 1


def test_unknown_airport_explains_itself(fake_serpapi):
    r = lp.live_prices({**TRIP, "origin": "Hampi"}, date(2027, 2, 12), date(2027, 2, 13))
    assert r["flights"]["status"] == "no_airport" and "Hampi" in r["flights"]["message"]
    assert all(p["engine"] != "google_flights" for p in fake_serpapi)


def test_api_error_becomes_a_message(monkeypatch):
    monkeypatch.setenv("SERPAPI_KEY", "test-key")
    monkeypatch.setattr(lp, "BUDGET", lp.LivePriceBudget())

    def boom(params):
        raise RuntimeError("Invalid API key")
    monkeypatch.setattr(lp, "_serpapi", boom)
    r = lp.live_prices(TRIP, date(2027, 2, 12), date(2027, 2, 13))
    assert r["flights"]["status"] == "unavailable" and "Invalid API key" in r["flights"]["message"]


def test_airport_lookup():
    assert lp.airport_for("Goa") == "GOI,GOX"
    assert lp.airport_for(" bengaluru ") == "BLR"
    assert lp.airport_for("ixz") == "IXZ"
    assert lp.airport_for("Somewhere Else") is None
