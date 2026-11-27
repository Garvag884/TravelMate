"""Live flight and hotel prices from SerpApi (Google Flights + Google Hotels).

Free plan: 250 searches per month (https://serpapi.com/pricing). One "Check live prices" click uses
at most 2 searches (1 flights + 1 hotels). To stay inside the free plan this module:
  * caches every answer for LIVE_CACHE_HOURS (default 6) so repeat checks cost nothing,
  * stops after LIVE_SEARCHES_PER_DAY searches per day (default 8, about 240 a month).

Set SERPAPI_KEY in the environment (Render -> Environment). Without it, the app keeps working with
the clearly-labelled sample estimates from the Transport & Stay agent.

Prices are what Google Flights / Google Hotels showed at the time of the search. They are not
bookings and can change; the response always includes the time they were fetched.
"""
from __future__ import annotations

import math
import os
import threading
import time
from datetime import date, datetime, timedelta, timezone

import requests

SERPAPI_URL = "https://serpapi.com/search.json"
TIMEOUT_SECONDS = 25

# City -> airport codes (comma-separated codes are allowed by Google Flights).
AIRPORTS = {
    "delhi": "DEL", "new delhi": "DEL", "mumbai": "BOM", "bombay": "BOM", "bangalore": "BLR", "bengaluru": "BLR",
    "chennai": "MAA", "kolkata": "CCU", "hyderabad": "HYD", "pune": "PNQ", "ahmedabad": "AMD", "goa": "GOI,GOX",
    "north goa": "GOX,GOI", "south goa": "GOI,GOX", "panaji": "GOI,GOX", "jaipur": "JAI", "udaipur": "UDR",
    "jodhpur": "JDH", "jaisalmer": "JSA", "kochi": "COK", "cochin": "COK", "kerala": "COK,TRV",
    "trivandrum": "TRV", "thiruvananthapuram": "TRV", "munnar": "COK", "alleppey": "COK", "alappuzha": "COK",
    "manali": "KUU", "kullu": "KUU", "shimla": "SLV", "dharamshala": "DHM", "amritsar": "ATQ", "chandigarh": "IXC",
    "srinagar": "SXR", "kashmir": "SXR", "leh": "IXL", "ladakh": "IXL", "varanasi": "VNS", "lucknow": "LKO",
    "agra": "AGR", "rishikesh": "DED", "dehradun": "DED", "haridwar": "DED", "mussoorie": "DED",
    "darjeeling": "IXB", "gangtok": "IXB", "sikkim": "IXB", "guwahati": "GAU", "shillong": "SHL",
    "bhubaneswar": "BBI", "puri": "BBI", "indore": "IDR", "bhopal": "BHO", "nagpur": "NAG", "coimbatore": "CJB",
    "ooty": "CJB", "madurai": "IXM", "mangalore": "IXE", "mangaluru": "IXE", "mysore": "MYQ", "mysuru": "MYQ",
    "port blair": "IXZ", "andaman": "IXZ", "visakhapatnam": "VTZ", "vizag": "VTZ", "pondicherry": "PNY",
    "puducherry": "PNY", "patna": "PAT", "ranchi": "IXR", "raipur": "RPR", "surat": "STV", "vadodara": "BDQ",
    "rajkot": "HSR", "aurangabad": "IXU", "tirupati": "TIR", "vijayawada": "VGA", "kozhikode": "CCJ", "calicut": "CCJ",
}


def airport_for(city: str | None) -> str | None:
    if not city:
        return None
    key = city.strip().lower()
    if key in AIRPORTS:
        return AIRPORTS[key]
    if len(key) == 3 and key.isalpha():  # user typed an airport code
        return key.upper()
    return None


class LivePriceBudget:
    """Daily cap + response cache that keeps the app inside the free SerpApi plan."""

    def __init__(self) -> None:
        self.per_day = max(0, int(os.getenv("LIVE_SEARCHES_PER_DAY", "8") or 8))
        self.cache_seconds = max(0, float(os.getenv("LIVE_CACHE_HOURS", "6") or 6)) * 3600
        self._lock = threading.Lock()
        self._day = date.today().isoformat()
        self._used = 0
        self._cache: dict[tuple, tuple[float, dict]] = {}

    def _roll(self) -> None:
        today = date.today().isoformat()
        if today != self._day:
            self._day, self._used = today, 0

    def cached(self, key: tuple) -> dict | None:
        with self._lock:
            hit = self._cache.get(key)
            if hit and time.time() - hit[0] < self.cache_seconds:
                return hit[1]
            return None

    def take(self) -> bool:
        with self._lock:
            self._roll()
            if self._used >= self.per_day:
                return False
            self._used += 1
            return True

    def store(self, key: tuple, value: dict) -> None:
        with self._lock:
            self._cache[key] = (time.time(), value)
            if len(self._cache) > 500:
                oldest = sorted(self._cache, key=lambda k: self._cache[k][0])[:100]
                for k in oldest:
                    del self._cache[k]

    def status(self) -> dict:
        with self._lock:
            self._roll()
            return {"searches_used_today": self._used, "daily_limit": self.per_day,
                    "searches_left_today": max(0, self.per_day - self._used)}


BUDGET = LivePriceBudget()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _serpapi(params: dict) -> dict:
    key = os.getenv("SERPAPI_KEY", "").strip()
    response = requests.get(SERPAPI_URL, params={**params, "api_key": key}, timeout=TIMEOUT_SECONDS,
                            headers={"User-Agent": "TravelMate/0.3"})
    data = response.json() if response.headers.get("content-type", "").startswith("application/json") else {}
    if response.status_code >= 400 or data.get("error"):
        raise RuntimeError(data.get("error") or f"SerpApi answered HTTP {response.status_code}")
    return data


def _cached_search(kind: str, params: dict) -> tuple[dict | None, str | None, bool]:
    """Returns (data, error_message, from_cache)."""
    key = (kind, tuple(sorted(params.items())))
    hit = BUDGET.cached(key)
    if hit is not None:
        return hit, None, True
    if not BUDGET.take():
        return None, "Today's free live-price checks are used up. Showing estimates until tomorrow.", False
    try:
        data = _serpapi(params)
    except (requests.RequestException, ValueError, RuntimeError) as exc:
        return None, f"Live prices are unavailable right now ({str(exc)[:120]}).", False
    data["_fetched_at"] = _now()
    BUDGET.store(key, data)
    return data, None, False


def _hm(minutes) -> str | None:
    try:
        m = int(minutes)
    except (TypeError, ValueError):
        return None
    return f"{m // 60}h {m % 60:02d}m"


def live_flights(origin: str, destination: str, outbound: date, return_date: date | None, travelers: int,
                 currency: str = "INR") -> dict:
    dep, arr = airport_for(origin), airport_for(destination)
    base = {"source": "Google Flights via SerpApi", "travelers": travelers, "currency": currency,
            "outbound_date": outbound.isoformat(), "return_date": return_date.isoformat() if return_date else None}
    if not dep or not arr:
        missing = origin if not dep else destination
        return {**base, "status": "no_airport", "options": [],
                "message": f"No airport code is known for {missing}, so live flight prices can't be checked."}
    if dep == arr:
        return {**base, "status": "same_city", "options": [], "message": "Origin and destination share an airport."}
    params = {"engine": "google_flights", "departure_id": dep, "arrival_id": arr, "outbound_date": outbound.isoformat(),
              "currency": currency, "hl": "en", "gl": "in", "adults": 1, "sort_by": 2}
    if return_date:
        params.update({"type": 1, "return_date": return_date.isoformat()})
    else:
        params["type"] = 2
    data, error, from_cache = _cached_search("flights", params)
    if error:
        return {**base, "status": "unavailable", "options": [], "message": error}
    options = []
    for item in (data.get("best_flights") or []) + (data.get("other_flights") or []):
        legs = item.get("flights") or []
        price = item.get("price")
        if not legs or not isinstance(price, (int, float)):
            continue
        first, last = legs[0], legs[-1]
        options.append({
            "airline": ", ".join(dict.fromkeys(l.get("airline", "") for l in legs if l.get("airline"))),
            "flight_numbers": [l.get("flight_number") for l in legs if l.get("flight_number")],
            "departs": first.get("departure_airport", {}).get("time"),
            "arrives": last.get("arrival_airport", {}).get("time"),
            "from_airport": first.get("departure_airport", {}).get("id"),
            "to_airport": last.get("arrival_airport", {}).get("id"),
            "duration": _hm(item.get("total_duration")),
            "stops": max(0, len(legs) - 1),
            "price_per_person": price,
            "total_price": price * travelers,
            "airline_logo": item.get("airline_logo") if str(item.get("airline_logo", "")).startswith("https://") else None,
        })
    options.sort(key=lambda o: o["price_per_person"])
    insights = data.get("price_insights") or {}
    url = (data.get("search_metadata") or {}).get("google_flights_url")
    return {**base, "status": "ok" if options else "no_results", "options": options[:6],
            "trip_type": "round trip" if return_date else "one way",
            "price_level": insights.get("price_level"), "typical_range": insights.get("typical_price_range"),
            "search_url": url if str(url or "").startswith("https://") else None,
            "fetched_at": data.get("_fetched_at"), "from_cache": from_cache,
            "message": None if options else "Google Flights returned no flights for these dates."}


def live_hotels(destination: str, check_in: date, check_out: date, travelers: int, currency: str = "INR") -> dict:
    nights = max(1, (check_out - check_in).days)
    rooms = max(1, math.ceil(travelers / 2))
    base = {"source": "Google Hotels via SerpApi", "check_in": check_in.isoformat(), "check_out": check_out.isoformat(),
            "nights": nights, "rooms_assumed": rooms, "currency": currency}
    params = {"engine": "google_hotels", "q": f"hotels in {destination}", "check_in_date": check_in.isoformat(),
              "check_out_date": check_out.isoformat(), "adults": 2 if travelers >= 2 else 1, "currency": currency,
              "hl": "en", "gl": "in", "sort_by": 3}
    data, error, from_cache = _cached_search("hotels", params)
    if error:
        return {**base, "status": "unavailable", "options": [], "message": error}
    options = []
    for p in data.get("properties") or []:
        nightly = (p.get("rate_per_night") or {}).get("extracted_lowest")
        total = (p.get("total_rate") or {}).get("extracted_lowest")
        if not isinstance(nightly, (int, float)):
            continue
        if not isinstance(total, (int, float)):
            total = nightly * nights
        link = p.get("link")
        options.append({
            "name": p.get("name"), "type": p.get("type"), "hotel_class": p.get("hotel_class"),
            "rating": p.get("overall_rating"), "reviews": p.get("reviews"),
            "price_per_night": nightly, "price_per_room_stay": total, "total_price": total * rooms,
            "link": link if str(link or "").startswith("https://") else None,
            "latitude": (p.get("gps_coordinates") or {}).get("latitude"),
            "longitude": (p.get("gps_coordinates") or {}).get("longitude"),
        })
    options.sort(key=lambda o: o["price_per_night"])
    return {**base, "status": "ok" if options else "no_results", "options": options[:6],
            "fetched_at": data.get("_fetched_at"), "from_cache": from_cache,
            "message": None if options else "Google Hotels returned no prices for these dates."}


def live_prices(trip: dict, start: date, end: date) -> dict:
    """Check flights and hotels for one trip. `end` is the last day of the trip."""
    if not os.getenv("SERPAPI_KEY", "").strip():
        return {"status": "not_configured", "message": "Live prices are off. Add a free SERPAPI_KEY to turn them on.",
                "flights": None, "hotels": None, "quota": BUDGET.status()}
    travelers = max(1, int(trip.get("travelers") or 1))
    return_date = end if end > start else None
    flights = None
    if trip.get("origin"):
        flights = live_flights(trip["origin"], trip["destination"], start, return_date, travelers)
    check_out = end if end > start else start + timedelta(days=1)
    hotels = live_hotels(trip["destination"], start, check_out, travelers)
    return {"status": "ok", "flights": flights, "hotels": hotels, "quota": BUDGET.status()}
