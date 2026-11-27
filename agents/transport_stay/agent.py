"""Transport and accommodation suggestions backed by public OSM data.

OpenStreetMap supplies route/place facts, not fares, room prices, or availability.
Any monetary values returned here are explicitly illustrative planning estimates.
"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path
import os
import threading
import time
from datetime import date
from typing import Any
from urllib.parse import quote

import requests

from agents.transport_stay.models import (
    StayOption,
    TransportOption,
    TransportStayRequest,
    TransportStayResult,
)
from agents.osm_services import overpass_json

USER_AGENT = "TravelMate/0.2 (https://github.com/Garvag884/TravelMate)"
NOMINATIM_URL = os.getenv("NOMINATIM_URL", "https://nominatim.openstreetmap.org/search").strip()
OSRM_URL = os.getenv("OSRM_URL", "https://router.project-osrm.org/route/v1/driving").strip().rstrip("/")
CACHE_TTL_SECONDS = 6 * 60 * 60
MAX_CACHE_ENTRIES = 500
_cache: dict[str, tuple[float, Any]] = {}
_cache_lock = threading.Lock()
_nominatim_lock = threading.Lock()
_last_nominatim_request = 0.0

# Demonstration-only reference rates in INR. They are not quotes or live fares.
SAMPLE_FARE_RATES = {
    "Train": {"per_person_km": 1.8, "minimum": 300},
    "Bus": {"per_person_km": 1.4, "minimum": 200},
    "Flight": {"per_person_km": 5.5, "minimum": 3500},
}
SAMPLE_STAY_RATES = {"hostel": 800, "guest_house": 1800, "hotel": 3500, "other": 2500}


def _cached_json(key: str, fetch, ttl: int = CACHE_TTL_SECONDS):
    now = time.monotonic()
    with _cache_lock:
        entry = _cache.get(key)
        if entry and entry[0] > now:
            return entry[1]
    value = fetch()
    with _cache_lock:
        now = time.monotonic()
        for expired_key in [name for name, (expires, _) in _cache.items() if expires <= now]:
            _cache.pop(expired_key, None)
        if key not in _cache and len(_cache) >= MAX_CACHE_ENTRIES:
            _cache.pop(next(iter(_cache)))
        _cache[key] = (time.monotonic() + ttl, value)
    return value


def _get_json(url: str, *, params: dict | None = None, timeout: int = 20):
    response = requests.get(url, params=params, headers={"User-Agent": USER_AGENT}, timeout=timeout)
    response.raise_for_status()
    return response.json()


def geocode(place: str) -> dict | None:
    global _last_nominatim_request
    key = f"nominatim:{place.strip().casefold()}"

    def fetch():
        global _last_nominatim_request
        # Respect the public Nominatim service's one-request-per-second guidance.
        with _nominatim_lock:
            delay = 1.0 - (time.monotonic() - _last_nominatim_request)
            if delay > 0:
                time.sleep(delay)
            result = _get_json(NOMINATIM_URL, params={"q": place, "format": "jsonv2", "limit": 1})
            _last_nominatim_request = time.monotonic()
        return result[0] if result else None

    return _cached_json(key, fetch)


_CITIES_FILE = Path(__file__).resolve().parents[2] / "data" / "cities.json"
_known_cache: dict | None = None


def known_place(place: str) -> dict | None:
    """Built-in coordinates for common Indian cities and curated destinations.

    Checked before Nominatim: it is instant, works when the free map services are busy, and avoids
    look-alike names abroad (e.g. "Kochi" in Kerala, not Kōchi in Japan).
    """
    global _known_cache
    name = re.sub(r"\s+", " ", (place or "").strip(" ,.").casefold())
    name = re.sub(r",?\s*(india|bharat)$", "", name).strip()
    if not name:
        return None
    try:
        from agents.sightseeing import load_destination
        curated = load_destination(name)
    except Exception:  # noqa: BLE001 - optional helper
        curated = None
    if curated:
        lat, lon = curated["center"]
        return {"lat": str(lat), "lon": str(lon), "display_name": f"{curated['name']}, India", "source": "built_in"}
    if _known_cache is None:
        try:
            cities = json.loads(_CITIES_FILE.read_text(encoding="utf-8"))["cities"]
        except (OSError, ValueError, KeyError):
            cities = {}
        _known_cache = {}
        for city, info in cities.items():
            for alias in [city, *info.get("aliases", [])]:
                _known_cache[alias.casefold()] = (city, info["lat"], info["lon"])
    hit = _known_cache.get(name)
    if not hit:
        return None
    city, lat, lon = hit
    return {"lat": str(lat), "lon": str(lon), "display_name": f"{city}, India", "source": "built_in"}


def locate(place: str) -> dict | None:
    """Known city first, then OpenStreetMap Nominatim."""
    return known_place(place) or geocode(place)


def approximate_route(origin: dict, destination: dict) -> dict:
    """Straight-line distance x 1.3 for winding roads, at about 45 km/h door to door. Used only when OSRM is down."""
    lat1, lon1, lat2, lon2 = map(math.radians, (float(origin["lat"]), float(origin["lon"]), float(destination["lat"]), float(destination["lon"])))
    km = 2 * 6371 * math.asin(math.sqrt(math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2)) * 1.3
    return {"distance": km * 1000, "duration": km / 45 * 3600, "approximate": True}


def driving_route(origin: dict, destination: dict) -> dict | None:
    coords = f"{origin['lon']},{origin['lat']};{destination['lon']},{destination['lat']}"
    key = f"osrm:{coords}"

    def fetch():
        data = _get_json(f"{OSRM_URL}/{coords}", params={"overview": "false", "alternatives": "false"})
        routes = data.get("routes") or []
        return routes[0] if data.get("code") == "Ok" and routes else None

    return _cached_json(key, fetch)


def nearby_stays(place: dict, radius_m: int = 3500) -> list[dict]:
    lat, lon = float(place["lat"]), float(place["lon"])
    key = f"overpass:stays:{lat:.4f}:{lon:.4f}:{radius_m}"
    query = (
        "[out:json][timeout:20];("
        f"node[\"tourism\"~\"^(hotel|hostel|guest_house)$\"](around:{radius_m},{lat},{lon});"
        f"way[\"tourism\"~\"^(hotel|hostel|guest_house)$\"](around:{radius_m},{lat},{lon});"
        f"relation[\"tourism\"~\"^(hotel|hostel|guest_house)$\"](around:{radius_m},{lat},{lon});"
        ");out center tags 60;"
    )

    def fetch():
        return overpass_json(query, timeout=8).get("elements", [])

    return _cached_json(key, fetch)


STAY_SEARCH_RADII_M = (3500, 9000, 20000)


def _curated_center(place: str) -> tuple[float, float] | None:
    """Town centre from data/attractions.json (e.g. Goa -> Panaji), better than a state's midpoint."""
    try:
        from agents.sightseeing import load_destination
        local = load_destination(place)
        return (float(local["center"][0]), float(local["center"][1])) if local else None
    except Exception:
        return None


def stay_search_point(place: str, geocoded: dict) -> dict:
    """Where to look for stays: the curated town centre if we know one, else the map result."""
    center = _curated_center(place)
    if center:
        return {**geocoded, "lat": str(center[0]), "lon": str(center[1])}
    return geocoded


def find_stays(point: dict, wide_area: bool) -> list[dict]:
    """Ask OpenStreetMap for named stays, widening the circle until a few turn up."""
    radii = STAY_SEARCH_RADII_M if not wide_area else STAY_SEARCH_RADII_M[1:]
    found: list[dict] = []
    for radius in radii:
        found = nearby_stays(point, radius) or []
        named = [e for e in found if (e.get("tags") or {}).get("name")]
        if len(named) >= 3:
            return found
    return found


def maps_search_url(query: str) -> str:
    """Google Maps search link (official Maps URLs format, free, no key)."""
    return f"https://www.google.com/maps/search/?api=1&query={quote(query)}"


def _stay_candidate(element: dict) -> StayOption | None:
    tags = element.get("tags") or {}
    name = (tags.get("name") or "").strip()
    if not name:
        return None
    category = tags.get("tourism", "other")
    if category not in SAMPLE_STAY_RATES:
        category = "other"
    center = element.get("center") or element
    lat, lon = center.get("lat"), center.get("lon")
    try:
        lat = float(lat) if lat is not None else None
        lon = float(lon) if lon is not None else None
    except (ValueError, TypeError):
        lat = lon = None
    area = ", ".join(filter(None, [tags.get("addr:suburb"), tags.get("addr:city")])) or None
    return StayOption(
        name=name,
        category=category.replace("_", " ").title(),
        area=area,
        latitude=lat,
        longitude=lon,
        estimated_nightly_cost=SAMPLE_STAY_RATES[category],
        currency="INR",
        source="OpenStreetMap listing; sample nightly rate",
        booking_url=tags.get("website") or tags.get("contact:website"),
    )


def _nights(request: TransportStayRequest) -> tuple[int, str]:
    if request.start_date and request.end_date:
        try:
            start, end = date.fromisoformat(request.start_date), date.fromisoformat(request.end_date)
            return max(1, (end - start).days), "Nights are calculated from the supplied dates (minimum one night)."
        except ValueError:
            pass
    if request.duration_days:
        return max(1, request.duration_days - 1), "Dates were not supplied; stay cost assumes trip days minus one night."
    return 1, "Trip length was not supplied; stay cost is shown for one assumed night."


def transport_stay_agent(trip: dict | TransportStayRequest) -> dict:
    """Return route, illustrative transport prices, and nearby stay candidates."""
    try:
        request = trip if isinstance(trip, TransportStayRequest) else TransportStayRequest.model_validate(trip)
    except Exception as exc:
        return TransportStayResult(status="needs_input", origin="", destination="", notes=[f"Trip details are incomplete: {exc}"]).model_dump(mode="json")

    notes = [
        "Map data © OpenStreetMap contributors (ODbL).",
        "OpenStreetMap listings do not confirm room availability, quality, or booking status.",
        "Transport amounts use demo formulas based on road distance, not mode-specific routes or live carrier fares. Confirm current prices before booking.",
        "Stay amounts are sample INR nightly rates by accommodation category, not property quotes.",
    ]
    try:
        origin = locate(request.origin)
        destination = locate(request.destination)
        if not origin or not destination:
            missing = [name for name, value in (("origin", origin), ("destination", destination)) if not value]
            return TransportStayResult(
                status="needs_input", origin=request.origin, destination=request.destination,
                notes=notes + ["Could not locate " + " and ".join(missing) + ". Add a city and country for a more precise match."],
            ).model_dump(mode="json")
        notes.append(
            f"Location match: {origin.get('display_name', request.origin)} → "
            f"{destination.get('display_name', request.destination)}. Check that these are the intended places."
        )
        try:
            route = driving_route(origin, stay_search_point(request.destination, destination))
        except requests.RequestException as exc:
            route = None
            notes.append(f"Driving route service is temporarily unavailable ({type(exc).__name__}).")
        if route is None:
            route = approximate_route(origin, stay_search_point(request.destination, destination))
            notes.append("Road distance is approximate (straight line + 30%) because the routing service didn't answer.")
        distance_km = round(float(route["distance"]) / 1000, 1) if route else None
        duration_minutes = round(float(route["duration"]) / 60) if route else None
        if route is None:
            notes.append("A road route was not available from OSRM; distance-based sample fares are omitted.")

        transport_options = []
        if distance_km is not None:
            round_trip_km = distance_km * 2
            if request.currency.upper() == "INR":
                for mode, rates in SAMPLE_FARE_RATES.items():
                    cost = round(max(rates["minimum"], round_trip_km * rates["per_person_km"]) * request.travelers)
                    transport_options.append(TransportOption(
                        mode=mode,
                        summary=f"Illustrative round-trip estimate at ₹{rates['per_person_km']}/km/person; not a live fare.",
                        distance_km=distance_km,
                        duration_minutes=None,
                        estimated_cost=cost,
                        currency="INR",
                        estimated=True,
                        preference_match=any(mode.casefold() in item.casefold() or item.casefold() in mode.casefold() for item in request.transport_preferences),
                        source="TravelMate demo rate formula; road distance from OSRM",
                    ))
                road_cost = round(round_trip_km * 12 * math.ceil(request.travelers / 4))
                transport_options.append(TransportOption(
                    mode="Road (car)",
                    summary="Illustrative round-trip fuel/vehicle estimate at ₹12/km per car (up to 4 travelers).",
                    distance_km=distance_km,
                    duration_minutes=duration_minutes,
                    estimated_cost=road_cost,
                    currency="INR",
                    estimated=True,
                    preference_match=any("road" in item.casefold() or "car" in item.casefold() or "drive" in item.casefold() for item in request.transport_preferences),
                    source="TravelMate demo rate formula; road distance and time from OSRM",
                ))
                transport_options.sort(key=lambda item: (not item.preference_match, item.estimated_cost or math.inf))
            else:
                notes.append(f"Sample fares are only configured for INR; no transport prices were estimated in {request.currency.upper()}.")

        point = stay_search_point(request.destination, destination)
        wide_area = point is destination and (
            str(destination.get("addresstype", "")).lower() in {"state", "region", "province", "county", "state_district", "district", "country"}
            or (isinstance(destination.get("place_rank"), int) and destination["place_rank"] <= 12))
        try:
            raw_stays = find_stays(point, wide_area)
        except requests.RequestException as exc:
            raw_stays = []
            notes.append(f"Nearby stay search is temporarily unavailable ({type(exc).__name__}); retry later.")
        stays = [candidate for element in raw_stays if (candidate := _stay_candidate(element)) is not None]
        # Deduplicate repeated OSM objects and return a compact list.
        unique = {}
        for stay in stays:
            unique.setdefault((stay.name.casefold(), stay.latitude, stay.longitude), stay)
        stays = list(unique.values())
        preference = " ".join(request.accommodation_preferences).casefold()
        if preference:
            stays.sort(key=lambda item: (preference not in (item.category or "").casefold(), item.estimated_nightly_cost or math.inf, item.name.casefold()))
        else:
            stays.sort(key=lambda item: (item.estimated_nightly_cost or math.inf, item.name.casefold()))
        stays = stays[:8]
        has_named_stays = bool(stays)
        if not stays:
            notes.append("No named hotel, hostel, or guest-house listings were returned near the destination.")
            # Keep the stay step useful during public Overpass outages or sparse
            # map coverage, without inventing property names, prices, or availability.
            stays = [StayOption(
                name=f"Hotels in {request.destination}",
                category="Map search",
                area="Opens Google Maps with places to stay; check prices and availability with each property.",
                source="Google Maps search link, not a verified property listing",
                booking_url=maps_search_url(f"hotels in {request.destination}"),
            )]
        nights, night_note = _nights(request)
        notes.append(night_note)
        rooms = math.ceil(request.travelers / 2)
        if request.currency.upper() == "INR":
            if any(stay.estimated_nightly_cost is not None for stay in stays):
                notes.append(f"Stay totals assume {rooms} room(s) for {request.travelers} traveler(s), with two people per room, for {nights} night(s).")
            for stay in stays:
                if stay.estimated_nightly_cost is not None:
                    stay.estimated_total = stay.estimated_nightly_cost * rooms * nights
                    stay.rooms_assumed = rooms
                    stay.nights_assumed = nights
        else:
            for stay in stays:
                stay.estimated_nightly_cost = None
                stay.currency = request.currency.upper()
                stay.estimated_total = None
        estimated_total = None
        available_transport = [item.estimated_cost for item in transport_options if item.estimated_cost is not None]
        available_stay = [item.estimated_total for item in stays if item.estimated_total is not None]
        if available_transport and available_stay:
            estimated_total = round(min(available_transport) + min(available_stay), 2)
        over_budget = estimated_total > request.budget if estimated_total is not None and request.budget is not None else None
        if over_budget is True:
            notes.append("The lowest combined sample estimate is above the stated trip budget; this comparison excludes food, activities, local travel, and fees.")
        elif over_budget is False:
            notes.append("The lowest combined sample estimate is within the stated trip budget; this comparison excludes food, activities, local travel, and fees.")
        return TransportStayResult(
            status="ok" if route and has_named_stays else "partial",
            origin=request.origin,
            destination=request.destination,
            matched_origin=origin.get("display_name"),
            matched_destination=destination.get("display_name"),
            destination_latitude=float(stay_search_point(request.destination, destination)["lat"]),
            destination_longitude=float(stay_search_point(request.destination, destination)["lon"]),
            transport_options=transport_options,
            stay_options=stays,
            estimated_total=estimated_total,
            budget_total=request.budget,
            over_budget=over_budget,
            currency=request.currency.upper(),
            notes=notes,
        ).model_dump(mode="json")
    except requests.RequestException as exc:
        return TransportStayResult(
            status="unavailable", origin=request.origin, destination=request.destination,
            notes=notes + [f"Public map service is temporarily unavailable ({type(exc).__name__}). Try again later."],
        ).model_dump(mode="json")
    except (KeyError, TypeError, ValueError) as exc:
        return TransportStayResult(
            status="unavailable", origin=request.origin, destination=request.destination,
            notes=notes + [f"A public map service returned incomplete data ({type(exc).__name__}). Try again later."],
        ).model_dump(mode="json")
