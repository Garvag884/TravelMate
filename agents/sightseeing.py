"""
sightseeing.py - TravelMate Sightseeing & Route Agent
=====================================================

How the Coordinator uses it:

    from agents.sightseeing import sightseeing_agent
    result = sightseeing_agent(trip_state)      # returns a JSON-safe dict

What it does, step by step:
  1. Validate the shared trip_state (Pydantic).            -> validate_trip_state()
  2. Find attractions: local JSON data first, then the AI,
     then a generic fallback, so it ALWAYS returns a plan.  -> find_attractions()
  3. Pick attractions that match the interests and fit a
     sensible share of the budget.                         -> select_attractions()
  4. Group nearby attractions into the same day.           -> group_into_days()
  5. Order each day nearest-first, then by best time.      -> order_day()
  6. Give start/end times, respect opening hours, add a
     lunch break, never overload a day.                    -> schedule_day()
  7. Estimate entry fees + local transport costs.          -> build_day_plan()
  8. Return the result for the Budget Agent and Coordinator.

Rules this agent follows:
  * It never edits the trip_state it receives (it works on a copy).
  * Every cost is an ESTIMATE and is labelled as one.
  * Distances come from coordinates (straight line x road factor), never invented.
  * It suggests a budget share but the Budget Agent makes final decisions.
"""
from __future__ import annotations

import copy
import itertools
import json
import math
import os
import re
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import requests
from pydantic import ValidationError
from agents.osm_services import cached_data, overpass_json

from agents.sightseeing_models import (
    CATEGORIES,
    Activity,
    AIAttractionList,
    Attraction,
    DayPlan,
    SightseeingResult,
    TripState,
)

# Load a .env file if python-dotenv is installed (optional).
try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass

# =============================================================================
# 1. SETTINGS
# =============================================================================
DATA_FILE = Path(__file__).resolve().parent.parent / "data" / "attractions.json"

# How full a day can be, for each pace.
PACE_SETTINGS = {
    "relaxed": {"max_activities": 2, "max_activity_hours": 5.5, "day_start": "10:00", "gap_minutes": 40},
    "moderate": {"max_activities": 3, "max_activity_hours": 7.0, "day_start": "09:30", "gap_minutes": 30},
    "fast": {"max_activities": 4, "max_activity_hours": 9.0, "day_start": "08:30", "gap_minutes": 25},
}
PACE_SYNONYMS = {
    "slow": "relaxed", "chill": "relaxed", "easy": "relaxed", "leisurely": "relaxed",
    "normal": "moderate", "medium": "moderate", "balanced": "moderate",
    "packed": "fast", "busy": "fast", "quick": "fast", "intense": "fast",
}

# Words users type -> our 8 categories.
INTEREST_SYNONYMS = {
    "beach": ["beach", "beaches", "sea", "coast", "seaside"],
    "adventure": ["adventure", "adventures", "trek", "trekking", "hiking", "water sports",
                  "watersports", "paragliding", "rafting", "thrill", "sports"],
    "history": ["history", "historical", "heritage", "fort", "forts", "museum", "museums",
                "palace", "palaces", "monuments", "culture", "architecture"],
    "temple": ["temple", "temples", "religious", "spiritual", "church", "churches",
               "mosque", "pilgrimage", "gurudwara"],
    "shopping": ["shopping", "shop", "markets", "market", "bazaar", "souvenirs"],
    "nature": ["nature", "parks", "park", "waterfall", "waterfalls", "mountains", "lakes",
               "wildlife", "scenery", "views", "sunset"],
    "food": ["food", "foodie", "cuisine", "street food", "eating", "restaurants", "local food"],
    "nightlife": ["nightlife", "party", "parties", "clubs", "clubbing", "bars", "pubs", "night life"],
}

THEME_NAMES = {
    "beach": "Beaches and relaxation", "adventure": "Adventure and outdoors",
    "history": "History and heritage", "temple": "Temples and spiritual sites",
    "shopping": "Shopping and markets", "nature": "Nature and scenic spots",
    "food": "Local food", "nightlife": "Nightlife",
}

# Only evening/night places are pushed to the end of the day; the rest keep the route order.
BEST_TIME_ORDER = {"morning": 0, "any": 0, "afternoon": 0, "evening": 1, "night": 2}

ROAD_FACTOR = 1.3            # roads are longer than a straight line
NO_COORDS_TRIP_KM = 8        # assumed hop length when coordinates are missing
DEFAULT_ACTIVITY_SHARE = 0.20  # suggested share of total budget for sightseeing
SHARE_OF_REMAINING = 0.45      # if transport+stay are known: share of what is left
DEFAULT_TRANSPORT = {"mode": "local taxi / auto", "base_per_trip": 120, "per_km": 18, "seats_per_vehicle": 4,
                     "day_hire_per_vehicle": 2000}
MAX_SAME_DAY_KM = 25         # places further apart than this are not forced into the same day
WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


# =============================================================================
# 2. AI PROVIDER LAYER (configurable, never hardcoded keys)
# =============================================================================
class AIError(Exception):
    """Raised when the AI is not configured, fails, or returns bad data."""


class AIProvider:
    """Base class. Every provider has one method: complete(prompt) -> text."""

    name = "none"

    def complete(self, prompt: str) -> str:
        raise AIError("No AI provider configured (set AI_PROVIDER in .env)")


class NoAIProvider(AIProvider):
    name = "none"


class OpenAICompatibleProvider(AIProvider):
    """Works with OpenAI, Groq, OpenRouter, Ollama and any OpenAI-style API."""

    def __init__(self, api_key: str, model: str, base_url: str, name: str = "openai", timeout: int = 30):
        self.api_key, self.model, self.base_url = api_key, model, base_url.rstrip("/")
        self.name, self.timeout = name, timeout

    def complete(self, prompt: str) -> str:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        body = {
            "model": self.model,
            "temperature": 0.2,
            "messages": [
                {"role": "system", "content": "You are a careful travel data assistant. Reply with JSON only."},
                {"role": "user", "content": prompt},
            ],
        }
        try:
            r = requests.post(f"{self.base_url}/chat/completions", json=body, headers=headers, timeout=self.timeout)
            r.raise_for_status()
            return r.json()["choices"][0]["message"]["content"]
        except (requests.RequestException, KeyError, IndexError, ValueError) as e:
            raise AIError(f"{self.name} request failed: {e}") from e


class GeminiProvider(AIProvider):
    name = "gemini"

    def __init__(self, api_key: str, model: str, timeout: int = 30):
        self.api_key, self.model, self.timeout = api_key, model, timeout

    def complete(self, prompt: str) -> str:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent"
        body = {"contents": [{"role": "user", "parts": [{"text": prompt}]}],
                "generationConfig": {"temperature": 0.2}}
        try:
            r = requests.post(url, json=body, headers={"x-goog-api-key": self.api_key}, timeout=self.timeout)
            r.raise_for_status()
            return r.json()["candidates"][0]["content"]["parts"][0]["text"]
        except (requests.RequestException, KeyError, IndexError, ValueError) as e:
            raise AIError(f"gemini request failed: {e}") from e


class AnthropicProvider(AIProvider):
    name = "anthropic"

    def __init__(self, api_key: str, model: str, timeout: int = 30):
        self.api_key, self.model, self.timeout = api_key, model, timeout

    def complete(self, prompt: str) -> str:
        headers = {"x-api-key": self.api_key, "anthropic-version": "2023-06-01",
                   "content-type": "application/json"}
        body = {"model": self.model, "max_tokens": 3000,
                "messages": [{"role": "user", "content": prompt}]}
        try:
            r = requests.post("https://api.anthropic.com/v1/messages", json=body, headers=headers,
                              timeout=self.timeout)
            r.raise_for_status()
            return "".join(part.get("text", "") for part in r.json()["content"])
        except (requests.RequestException, KeyError, ValueError) as e:
            raise AIError(f"anthropic request failed: {e}") from e


OPENAI_STYLE = {
    # provider name: (default base URL, default model, needs key?)
    "openai": ("https://api.openai.com/v1", "gpt-4o-mini", True),
    "groq": ("https://api.groq.com/openai/v1", "llama-3.3-70b-versatile", True),
    "openrouter": ("https://openrouter.ai/api/v1", "openai/gpt-4o-mini", True),
    "ollama": ("http://localhost:11434/v1", "llama3.1", False),
}


def get_ai_provider() -> AIProvider:
    """Build the AI provider from environment variables (see .env.example)."""
    provider = os.getenv("AI_PROVIDER", "none").strip().lower()
    key = os.getenv("AI_API_KEY", "").strip()
    model = os.getenv("AI_MODEL", "").strip()
    timeout = int(os.getenv("AI_TIMEOUT", "30") or 30)

    if provider in ("", "none", "off"):
        return NoAIProvider()
    if provider in OPENAI_STYLE:
        base, default_model, needs_key = OPENAI_STYLE[provider]
        if needs_key and not key:
            return NoAIProvider()
        return OpenAICompatibleProvider(key, model or default_model, os.getenv("AI_BASE_URL") or base,
                                        provider, timeout)
    if provider == "gemini" and key:
        return GeminiProvider(key, model or "gemini-2.5-flash", timeout)
    if provider in ("anthropic", "claude") and key:
        return AnthropicProvider(key, model or "claude-haiku-5-5", timeout)
    return NoAIProvider()


def extract_json(text: str) -> dict:
    """Pull the first {...} JSON object out of an AI reply (handles ```json fences)."""
    if not text:
        raise AIError("empty AI reply")
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        raise AIError("AI reply contained no JSON object")
    try:
        return json.loads(text[start:end + 1])
    except json.JSONDecodeError as e:
        raise AIError(f"AI reply was not valid JSON: {e}") from e


def ask_ai_for_attractions(ai: AIProvider, destination: str, interests: List[str], count: int) -> List[Attraction]:
    """Ask the AI for attractions and VALIDATE the answer with Pydantic."""
    prompt = (
        f"List {count} real, well-known tourist attractions or activities in {destination}.\n"
        f"Prefer these interests: {', '.join(interests) or 'a balanced mix'}.\n"
        "Return ONLY a JSON object in exactly this shape:\n"
        '{"attractions": [{"name": "string", "category": "one of: ' + ", ".join(CATEGORIES) + '", '
        '"area": "neighbourhood or part of the city", "description": "max 20 words", '
        '"duration_hours": number, "entry_cost_per_person": approximate cost in INR (0 if free), '
        '"best_time": "morning|afternoon|evening|night|any", "popularity": 1-5}]}\n'
        f"Every place must be inside {destination} or within 30 km of its centre - no day trips to other towns.\n"
        "Do NOT include coordinates, opening hours or distances. Only include places you are confident exist."
    )
    data = extract_json(ai.complete(prompt))
    # Normalise categories the AI may spell differently, before validating.
    for item in data.get("attractions", []) if isinstance(data, dict) else []:
        if isinstance(item, dict) and "category" in item:
            item["category"] = map_interest(str(item["category"])) or "nature"
    try:
        parsed = AIAttractionList.model_validate(data)
    except ValidationError as e:
        raise AIError(f"AI reply failed validation: {e.error_count()} error(s)") from e
    # Never trust AI coordinates / hours: strip them (Nominatim may fill coordinates later).
    return [a.model_copy(update={"latitude": None, "longitude": None, "open_time": None,
                                 "close_time": None, "closed_days": [], "open_days": []})
            for a in parsed.attractions]


# =============================================================================
# 3. OPTIONAL LOCATION LOOKUP (OpenStreetMap Nominatim)
# =============================================================================
class NominatimGeocoder:
    """Free OpenStreetMap lookup. Policy: max 1 request/second and a real User-Agent."""

    URL = "https://nominatim.openstreetmap.org/search"

    def __init__(self, email: str = "", delay: float = 1.1, max_lookups: int = 15):
        self.email, self.delay, self.max_lookups = email, delay, max_lookups
        self._last_call, self._count, self._cache = 0.0, 0, {}

    def geocode(self, query: str) -> Optional[Tuple[float, float]]:
        if query in self._cache:
            return self._cache[query]
        if self._count >= self.max_lookups:
            return None
        wait = self.delay - (time.time() - self._last_call)
        if wait > 0:
            time.sleep(wait)
        self._last_call, self._count = time.time(), self._count + 1
        try:
            r = requests.get(self.URL, params={"q": query, "format": "json", "limit": 1}, timeout=10,
                             headers={"User-Agent": f"TravelMate-Hackathon/1.0 ({self.email or 'student project'})"})
            r.raise_for_status()
            rows = r.json()
            result = (float(rows[0]["lat"]), float(rows[0]["lon"])) if rows else None
        except (requests.RequestException, ValueError, KeyError, IndexError):
            result = None
        self._cache[query] = result
        return result


def get_geocoder():
    if os.getenv("USE_NOMINATIM", "false").strip().lower() in ("1", "true", "yes"):
        return NominatimGeocoder(email=os.getenv("NOMINATIM_EMAIL", ""))
    return None


# =============================================================================
# 4. SMALL HELPERS
# =============================================================================
def haversine_km(a: Tuple[float, float], b: Tuple[float, float]) -> float:
    """Straight-line distance between two (lat, lon) points in km."""
    lat1, lon1, lat2, lon2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * 6371 * math.asin(math.sqrt(h))


def coords(a: Attraction) -> Optional[Tuple[float, float]]:
    return (a.latitude, a.longitude) if a.latitude is not None and a.longitude is not None else None


def to_minutes(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def fmt(minutes: float) -> str:
    minutes = int(round(minutes))
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def round10(x: float) -> float:
    return float(int(round(x / 10.0)) * 10)


def map_interest(word: str) -> Optional[str]:
    w = word.strip().lower()
    for category, words in INTEREST_SYNONYMS.items():
        if w == category or w in words:
            return category
    for category, words in INTEREST_SYNONYMS.items():  # partial match, e.g. "beach hopping"
        if any(s in w for s in words):
            return category
    return None


def load_destination(name: str) -> Optional[dict]:
    """Find a destination in data/attractions.json by name or alias."""
    try:
        with open(DATA_FILE, encoding="utf-8") as f:
            all_data = json.load(f)["destinations"]
    except (OSError, ValueError, KeyError):
        return None
    key = name.strip().lower()
    for dest_key, dest in all_data.items():
        if key == dest_key or key == dest["name"].lower() or key in dest.get("aliases", []):
            return dest
    return None


OSM_GOOD_HISTORIC = {"castle", "fort", "palace", "monument", "ruins", "archaeological_site", "city_gate",
                     "citywalls", "temple", "monastery", "manor", "tomb", "mosque", "church", "stepwell", "memorial"}
OSM_SKIP_WORDS = re.compile(r"\b(atm|bank|school|college|hospital|clinic|office|police|petrol|bus stop|parking|"
                            r"toilet|apartment|society|pvt|ltd|hotel|lodge|guest ?house)\b", re.I)
OSM_TYPE_DEFAULTS = {  # (hours, typical fee per person in INR) when OSM has nothing better
    "museum": (1.5, 50), "gallery": (1, 30), "zoo": (2.5, 60), "aquarium": (1.5, 150), "theme_park": (4, 800),
    "viewpoint": (0.75, 0), "attraction": (1.5, 0), "beach": (2, 0), "park": (1, 20),
    "castle": (2, 50), "fort": (2, 50), "palace": (1.5, 100), "ruins": (1.5, 25), "archaeological_site": (1.5, 25),
    "monument": (1, 25), "place_of_worship": (1, 0), "food": (1.5, 300),
}


def openstreetmap_attractions(destination: str, center: Tuple[float, float], interests: List[str]) -> List[Attraction]:
    """Find well-known visitor places near the destination from OpenStreetMap (Overpass, no API key).

    Ranking favours places with a Wikipedia/Wikidata link (a good sign that visitors actually go there),
    then tourist tags. Restaurants only appear when the traveller asked for food, and minor features
    (memorial stones, office buildings, unnamed parks) are skipped. Interests rank places; they don't filter
    everything else out, so a beach-lover in a city without beaches still gets a full plan.
    """
    lat, lon = center
    r = 15000
    around = f"(around:{r},{lat},{lon})"
    food = "food" in interests
    query = (
        "[out:json][timeout:25];("
        f"nwr[\"tourism\"~\"^(attraction|museum|viewpoint|gallery|zoo|aquarium|theme_park)$\"][\"name\"]{around};"
        f"nwr[\"historic\"~\"^({'|'.join(sorted(OSM_GOOD_HISTORIC))})$\"][\"name\"]{around};"
        f"nwr[\"natural\"~\"^(beach|waterfall|peak)$\"][\"name\"]{around};"
        f"nwr[\"leisure\"~\"^(park|garden|nature_reserve)$\"][\"name\"][\"wikidata\"]{around};"
        f"nwr[\"amenity\"=\"place_of_worship\"][\"name\"][\"wikidata\"]{around};"
        f"nwr[\"shop\"=\"mall\"][\"name\"][\"wikidata\"]{around};"
        f"nwr[\"amenity\"=\"marketplace\"][\"name\"]{around};"
        + (f"nwr[\"amenity\"~\"^(restaurant|cafe|food_court)$\"][\"name\"][\"wikidata\"]{around};" if food else "")
        + ");out center tags 300;"
    )
    cache_key = f"sightseeing2:{lat:.3f}:{lon:.3f}:{int(food)}"
    try:
        elements = cached_data(cache_key, lambda: overpass_json(query, timeout=20).get("elements", []))
    except (requests.RequestException, ValueError, TypeError):
        return []

    wanted = set(interests)
    scored = []
    seen = set()
    for element in elements:
        tags = element.get("tags") or {}
        name = (tags.get("name:en") or tags.get("name") or "").strip()
        key = re.sub(r"[^a-z0-9]", "", name.casefold())
        if not name or key in seen or len(name) < 3 or OSM_SKIP_WORDS.search(name):
            continue
        tourism, historic = tags.get("tourism", ""), tags.get("historic", "")
        amenity, natural, leisure = tags.get("amenity", ""), tags.get("natural", ""), tags.get("leisure", "")
        notable = bool(tags.get("wikidata") or tags.get("wikipedia"))
        if historic == "memorial" and not notable:
            continue
        if natural == "beach":
            category, kind = "beach", "beach"
        elif amenity in {"restaurant", "cafe", "food_court"}:
            if not (food and notable):
                continue  # only well-known eateries, and only for food lovers
            category, kind = "food", "food"
        elif amenity == "marketplace" or tags.get("shop") == "mall":
            category, kind = "shopping", "attraction"
        elif amenity == "place_of_worship" or historic in {"temple", "monastery", "mosque", "church"}:
            religion = tags.get("religion", "").casefold()
            category = "temple" if religion in {"hindu", "buddhist", "jain", "sikh"} or re.search(r"temple|mandir|math|gompa|monastery", name, re.I) else "history"
            kind = "place_of_worship"
        elif historic or tourism in {"museum", "gallery"}:
            category, kind = "history", historic if historic in OSM_TYPE_DEFAULTS else (tourism or "monument")
        elif tourism == "theme_park":
            category, kind = "adventure", "theme_park"
        elif natural == "peak":
            category, kind = "adventure", "viewpoint"
        elif leisure or natural or tourism in {"zoo", "aquarium", "viewpoint", "attraction"}:
            category, kind = "nature", tourism or ("park" if leisure else "attraction")
        else:
            continue
        point = element.get("center") or element
        try:
            point_lat, point_lon = float(point["lat"]), float(point["lon"])
        except (KeyError, TypeError, ValueError):
            continue
        hours, fee = OSM_TYPE_DEFAULTS.get(kind, (1.5, 0))
        try:
            hours = min(6.0, max(0.5, float(tags["duration"]))) if "duration" in tags else hours
        except (TypeError, ValueError):
            pass
        fee_tag = str(tags.get("fee", "")).casefold()
        if fee_tag in {"no", "free", "0"}:
            fee = 0
        score = (3 if notable else 0) + (2 if tourism in {"attraction", "museum", "viewpoint"} else 0) \
            + (1 if historic in {"fort", "castle", "palace", "archaeological_site"} else 0) \
            + (2 if category in wanted else 0) - min(2.0, haversine_km(center, (point_lat, point_lon)) / 8)
        popularity = 5 if notable and score >= 4 else 4 if notable or score >= 3 else 3
        area = tags.get("addr:suburb") or tags.get("addr:neighbourhood") or tags.get("addr:city") or destination
        description = tags.get("description") or tags.get("description:en") or (
            f"{kind.replace('_', ' ').capitalize()} listed on OpenStreetMap" + (" with a Wikipedia entry." if notable else "."))
        scored.append((score, Attraction(
            name=name, category=category, area=area, description=description[:240],
            latitude=point_lat, longitude=point_lon, duration_hours=hours,
            entry_cost_per_person=fee, best_time="any", popularity=popularity)))
        seen.add(key)
    scored.sort(key=lambda x: -x[0])
    pool = [a for _, a in scored[:45]]
    # Too few well-known places means OSM coverage is thin here; let the next source try instead.
    return pool if sum(1 for a in pool if a.popularity >= 4) >= 3 else []


# =============================================================================
# 5. STEP 1 - VALIDATE INPUT
# =============================================================================
def validate_trip_state(trip_state) -> Tuple[Optional[TripState], List[str], List[str]]:
    """Returns (state, errors, needs_input)."""
    if not isinstance(trip_state, dict):
        return None, ["trip_state must be a dictionary"], []
    data = copy.deepcopy(trip_state)  # never touch the caller's dict
    # Accept departure_date from the Transport agent as the trip start date.
    if not data.get("start_date") and data.get("departure_date"):
        data["start_date"] = data["departure_date"]
    try:
        return TripState.model_validate(data), [], []
    except ValidationError as e:
        errors, needs = [], []
        for err in e.errors():
            field = ".".join(str(p) for p in err["loc"]) or "trip_state"
            errors.append(f"{field}: {err['msg']}")
            if err["type"] == "missing" or field == "destination":
                needs.append(field)
        return None, errors, sorted(set(needs))


def normalise_pace(pace: str, notes: List[str]) -> str:
    p = (pace or "moderate").strip().lower()
    p = PACE_SYNONYMS.get(p, p)
    if p not in PACE_SETTINGS:
        notes.append(f"Unknown pace '{pace}', using 'moderate'.")
        return "moderate"
    return p


def normalise_interests(interests: List[str], notes: List[str]) -> List[str]:
    result, unknown = [], []
    for word in interests:
        cat = map_interest(str(word))
        if cat and cat not in result:
            result.append(cat)
        elif not cat:
            unknown.append(str(word))
    if unknown:
        notes.append(f"Did not recognise interest(s) {unknown}; supported: {', '.join(CATEGORIES)}.")
    if not result:
        notes.append("No usable interests given, so the plan uses a balanced mix of popular places.")
    return result


# =============================================================================
# 6. STEP 2 - FIND ATTRACTIONS (local data -> AI -> generic fallback)
# =============================================================================
def generic_attractions(destination: str, interests: List[str]) -> List[Attraction]:
    """Last-resort placeholders so the app still works. Clearly labelled as generic."""
    templates = {
        "history": ("Main museum or heritage site", 2, 100, "morning"),
        "temple": ("A major temple or place of worship", 1, 0, "morning"),
        "nature": ("Popular park, lake or viewpoint", 1.5, 50, "afternoon"),
        "shopping": ("Main market area", 1.5, 0, "evening"),
        "food": ("Local food tasting walk", 1.5, 300, "evening"),
        "beach": ("Nearest beach or waterfront", 2, 0, "afternoon"),
        "adventure": ("Local adventure activity (check availability)", 2, 800, "morning"),
        "nightlife": ("Popular evening hangout area", 2, 500, "night"),
    }
    order = interests + [c for c in ("history", "nature", "shopping", "food", "temple") if c not in interests]
    out = []
    for cat in order:
        title, hours, cost, best = templates[cat]
        for n in (1, 2):
            out.append(Attraction(name=f"{title} in {destination}" + (" (second option)" if n == 2 else ""),
                                  category=cat, area=f"{destination} (area unknown)",
                                  description="Generic suggestion - check local guides for the exact place.",
                                  duration_hours=hours, entry_cost_per_person=cost, best_time=best,
                                  popularity=3 if n == 1 else 2))
    return out


def find_attractions(state: TripState, interests: List[str], ai: AIProvider, geocoder,
                     notes: List[str], city_center: Optional[Tuple[float, float]] = None) -> Tuple[List[Attraction], Optional[Tuple[float, float]], dict, str]:
    """Returns (attractions, city_center, local_transport_settings, data_source)."""
    local = load_destination(state.destination)
    if local:
        attractions = []
        for raw in local["attractions"]:
            try:
                attractions.append(Attraction.model_validate(raw))
            except ValidationError:
                notes.append(f"Skipped a malformed entry in attractions.json: {raw.get('name', '?')}")
        return attractions, tuple(local["center"]), local.get("local_transport", DEFAULT_TRANSPORT), "local_dataset"

    center = city_center or (geocoder.geocode(state.destination) if geocoder else None)
    if center:
        osm_attractions = openstreetmap_attractions(state.destination, center, interests)
        if osm_attractions:
            notes.append("Attractions came from OpenStreetMap community data. Entry fees and opening hours were not verified; check before visiting.")
            return osm_attractions, center, DEFAULT_TRANSPORT, "openstreetmap"
        notes.append("OpenStreetMap returned no named attractions for this area; trying the configured fallback.")

    count = min(18, max(8, state.days * 4))
    try:
        attractions = ask_ai_for_attractions(ai, state.destination, interests, count)
        source = f"ai_generated ({ai.name})"
        notes.append(f"'{state.destination}' is not in the local dataset; attractions were suggested by AI "
                     "and should be double-checked.")
    except AIError as e:
        notes.append(f"No local data for '{state.destination}' and AI unavailable ({e}). "
                     "Using generic placeholder activities - add the city to data/attractions.json "
                     "or configure an AI provider for real suggestions.")
        return generic_attractions(state.destination, interests), None, DEFAULT_TRANSPORT, "generic_fallback"

    if geocoder:
        center = geocoder.geocode(state.destination)
        filled = 0
        for i, a in enumerate(attractions):
            point = geocoder.geocode(f"{a.name}, {state.destination}")
            if point and center and haversine_km(point, center) > 60:  # too far for a city itinerary
                notes.append(f"Removed {a.name}: OpenStreetMap places it about "
                             f"{haversine_km(point, center):.0f} km from {state.destination}.")
                attractions[i] = None
                continue
            if point:
                attractions[i] = a.model_copy(update={"latitude": point[0], "longitude": point[1]})
                filled += 1
        attractions = [a for a in attractions if a is not None]
        notes.append(f"OpenStreetMap located {filled} of {len(attractions)} AI-suggested places.")
    return attractions, center, DEFAULT_TRANSPORT, source


# =============================================================================
# 7. STEP 3 - CHOOSE ATTRACTIONS (interests + budget)
# =============================================================================
def activity_budget(state: TripState, notes: List[str]) -> Tuple[Optional[float], str]:
    """Suggested spending limit for sightseeing. A suggestion only - the Budget Agent decides."""
    if state.budget is None:
        return None, "No budget given, so no limit applied."
    t_cost, s_cost = state.transport.get("total_cost"), state.stay.get("total_cost")
    if isinstance(t_cost, (int, float)) and isinstance(s_cost, (int, float)):
        remaining = max(0.0, state.budget - t_cost - s_cost)
        return round(remaining * SHARE_OF_REMAINING, 2), (
            f"{int(SHARE_OF_REMAINING * 100)}% of the budget left after transport and stay "
            f"(the rest is kept for food and other costs).")
    return round(state.budget * DEFAULT_ACTIVITY_SHARE, 2), (
        f"{int(DEFAULT_ACTIVITY_SHARE * 100)}% of the total budget (transport, stay and food need the rest).")


def vehicles_needed(travelers: int, transport: dict) -> int:
    return max(1, math.ceil(travelers / transport.get("seats_per_vehicle", 4)))


def distance_from(center: Optional[Tuple[float, float]], a: Attraction) -> float:
    """Approximate road km from the centre (straight line x road factor)."""
    return haversine_km(center, coords(a)) * ROAD_FACTOR if (center and coords(a)) else NO_COORDS_TRIP_KM


def estimated_cost(a: Attraction, state: TripState, transport: dict, center) -> float:
    """Group cost of one stop: entry fees + getting there and back (rough, used only for choosing)."""
    vehicles = vehicles_needed(state.travelers, transport)
    there_and_back = 2 * vehicles * (transport["base_per_trip"] + transport["per_km"] * distance_from(center, a))
    day_hire = transport.get("day_hire_per_vehicle")
    if day_hire:
        there_and_back = min(there_and_back, vehicles * day_hire)
    return a.entry_cost_per_person * state.travelers + there_and_back


def select_attractions(pool: List[Attraction], interests: List[str], state: TripState, pace: str,
                       cap: Optional[float], transport: dict, center, notes: List[str]
                       ) -> Tuple[List[Attraction], List[Attraction], float]:
    """Returns (selected, skipped_because_of_budget, estimated_spend)."""
    settings = PACE_SETTINGS[pace]
    needed = state.days * settings["max_activities"]

    # How tight is the budget? (per person per day for sightseeing)
    tight_per_person_day = cap / (state.travelers * state.days) if cap is not None else None

    def score(a: Attraction) -> float:
        s = a.popularity
        if a.category in interests:
            s += 10 - interests.index(a.category)  # first interest matters most
        if tight_per_person_day is not None and a.entry_cost_per_person > 0:
            s -= 4 * a.entry_cost_per_person / max(tight_per_person_day, 1)  # cheaper wins when money is tight
        if tight_per_person_day is not None:
            s -= distance_from(center, a) / 25  # far-away trips cost more in transport
        if tight_per_person_day is None and a.entry_cost_per_person > 1500 and a.category not in interests:
            s -= 8  # no budget given: don't add pricey extras the traveller didn't ask for
        if a.duration_hours > settings["max_activity_hours"]:
            s -= 100  # cannot fit in one day at this pace
        return s

    ranked = sorted(pool, key=score, reverse=True)
    # Interleave interest categories so a "beaches + history" trip gets both.
    queues = {c: [a for a in ranked if a.category == c] for c in interests}
    ordered: List[Attraction] = []
    while any(queues.values()):
        for c in interests:
            if queues[c]:
                ordered.append(queues[c].pop(0))
    ordered += [a for a in ranked if a not in ordered]

    selected, skipped, spent = [], [], 0.0
    for a in ordered:
        if len(selected) >= needed:
            break
        if a.duration_hours > settings["max_activity_hours"]:
            continue
        cost = estimated_cost(a, state, transport, center)
        far = distance_from(center, a) > MAX_SAME_DAY_KM
        if cap is not None and (a.entry_cost_per_person > 0 or far) and spent + cost > cap:
            skipped.append(a)
            continue
        selected.append(a)
        spent += cost
    if len(selected) < needed:
        notes.append(f"Only {len(selected)} suitable activities found for {needed} slots, so some days have free time.")
    return selected, skipped, spent


# =============================================================================
# 8. STEP 4 - GROUP NEARBY ATTRACTIONS INTO DAYS
# =============================================================================
def _centroid(items: List[Attraction]) -> Optional[Tuple[float, float]]:
    pts = [coords(a) for a in items if coords(a)]
    if not pts:
        return None
    return (sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts))


def group_into_days(items: List[Attraction], days: int, pace: str,
                    center: Optional[Tuple[float, float]]) -> Tuple[List[List[Attraction]], List[Attraction]]:
    """Cluster by location (simple k-means) so each day stays in one part of the city.
    Returns (days, overflow). Overflow = places that did not fit near any day (no backtracking)."""
    settings = PACE_SETTINGS[pace]
    max_n, max_h = settings["max_activities"], settings["max_activity_hours"]
    with_xy = [a for a in items if coords(a)]
    without_xy = [a for a in items if not coords(a)]
    k = min(days, len(items)) or 1
    groups: List[List[Attraction]] = [[] for _ in range(k)]

    if len(with_xy) >= k:
        # Farthest-point seeding: start with the most popular place, then pick far-apart seeds.
        seeds = [coords(max(with_xy, key=lambda a: a.popularity))]
        while len(seeds) < k:
            far = max(with_xy, key=lambda a: min(haversine_km(coords(a), s) for s in seeds))
            seeds.append(coords(far))
        for _ in range(15):  # k-means iterations
            groups = [[] for _ in range(k)]
            for a in with_xy:
                groups[min(range(k), key=lambda i: haversine_km(coords(a), seeds[i]))].append(a)
            seeds = [_centroid(g) or seeds[i] for i, g in enumerate(groups)]
    else:
        without_xy = items[:]

    # Places without coordinates: keep the same area together.
    by_area: Dict[str, List[Attraction]] = {}
    for a in without_xy:
        by_area.setdefault(a.area, []).append(a)
    for area_items in sorted(by_area.values(), key=len, reverse=True):
        for a in area_items:
            same_area = [g for g in groups if any(x.area == a.area for x in g)
                         and len(g) < max_n and sum(x.duration_hours for x in g) + a.duration_hours <= max_h]
            target = same_area[0] if same_area else min(groups, key=lambda g: (len(g), sum(x.duration_hours for x in g)))
            target.append(a)

    # Balance: no day may exceed the pace limits; empty days borrow from the fullest day.
    def hours(g):
        return sum(x.duration_hours for x in g)

    overflow: List[Attraction] = []
    for _ in range(len(items) * 2):
        over = [g for g in groups if len(g) > max_n or (hours(g) > max_h and len(g) > 1)]
        empty = [g for g in groups if not g]
        if not over and not (empty and any(len(g) > 1 for g in groups)):
            break
        src = over[0] if over else max(groups, key=len)
        c = _centroid(src)
        mover = max(src, key=lambda a: haversine_km(coords(a), c) if (c and coords(a)) else 0)
        room = [g for g in groups if g is not src and len(g) < max_n and hours(g) + mover.duration_hours <= max_h]
        mc = coords(mover)
        if mc:  # only move to a day that is close by (or still empty)
            room = [g for g in room if not g or not _centroid(g)
                    or haversine_km(mc, _centroid(g)) <= MAX_SAME_DAY_KM]
        if not room:
            if over:  # too far from every other day: drop the least popular place of this day
                victim = min(src, key=lambda a: (a.popularity, -a.entry_cost_per_person))
                src.remove(victim)
                overflow.append(victim)
                continue
            break
        src.remove(mover)
        dest = min(room, key=lambda g: haversine_km(mc, _centroid(g)) if (mc and _centroid(g)) else len(g) * 100)
        dest.append(mover)

    # Order the days themselves: nearest-first chain starting from the city centre.
    start = center or _centroid(items)
    if start:
        remaining, ordered, here = [g for g in groups if g], [], start
        while remaining:
            nxt = min(remaining, key=lambda g: haversine_km(here, _centroid(g)) if _centroid(g) else 9999)
            ordered.append(nxt)
            remaining.remove(nxt)
            here = _centroid(nxt) or here
        groups = ordered
    groups = [g for g in groups if g]
    while len(groups) < days:
        groups.append([])
    return groups, overflow


# =============================================================================
# 9. STEP 5 + 6 - ORDER AND SCHEDULE EACH DAY
# =============================================================================
def route_length(route: List[Attraction], start: Optional[Tuple[float, float]]) -> float:
    """Approximate km: start -> each stop -> back to start."""
    points = ([start] if start else []) + [coords(a) for a in route] + ([start] if start else [])
    return sum(haversine_km(points[i], points[i + 1]) for i in range(len(points) - 1))


def order_day(items: List[Attraction], start: Optional[Tuple[float, float]]) -> List[Attraction]:
    """Shortest loop from the start point (tries every order for small days),
    then evening/night places are moved to the end."""
    if items and len(items) <= 6 and all(coords(a) for a in items):
        best = min(itertools.permutations(items), key=lambda r: route_length(list(r), start))
        return sorted(best, key=lambda a: BEST_TIME_ORDER[a.best_time])
    remaining, route = items[:], []
    here = start
    while remaining:
        if here and all(coords(a) for a in remaining):
            nxt = min(remaining, key=lambda a: haversine_km(here, coords(a)))
        else:
            nxt = remaining[0]
        route.append(nxt)
        remaining.remove(nxt)
        here = coords(nxt) or here
    return sorted(route, key=lambda a: BEST_TIME_ORDER[a.best_time])  # stable sort keeps the route order


def available_on(a: Attraction, day_date: Optional[date]) -> Tuple[bool, str]:
    if day_date is None:
        return True, ""
    weekday = WEEKDAYS[day_date.weekday()]
    if weekday in a.closed_days:
        return False, f"{a.name} is closed on {weekday}s"
    if a.open_days and weekday not in a.open_days:
        return False, f"{a.name} only runs on {', '.join(a.open_days)}"
    return True, ""


def schedule_day(items: List[Attraction], pace: str, day_date: Optional[date]):
    """Gives times to each stop. Returns (scheduled [(attraction, start, end)], dropped [(attraction, reason)], lunch).

    If a stop would miss its closing time in the planned order, it also tries that stop earlier in the day
    and keeps whichever order fits more stops (ties keep the shorter-route order).
    """
    best = _schedule_in_order(items, pace, day_date)
    if any("closes at" in reason for _, reason in best[1]) and len(items) <= 5:
        for order in itertools.permutations(items):  # at most 120 tries, usually 6-24
            trial = _schedule_in_order(list(order), pace, day_date)
            if len(trial[0]) > len(best[0]):
                best = trial
                if not best[1]:
                    break
    return best


def _schedule_in_order(items: List[Attraction], pace: str, day_date: Optional[date]):
    s = PACE_SETTINGS[pace]
    now, used_hours, lunch = to_minutes(s["day_start"]), 0.0, None
    scheduled, dropped = [], []
    for a in items:
        ok, reason = available_on(a, day_date)
        if not ok:
            dropped.append((a, reason))
            continue
        if len(scheduled) >= s["max_activities"] or used_hours + a.duration_hours > s["max_activity_hours"]:
            dropped.append((a, f"{a.name} would make the day too packed"))
            continue
        earliest = now + (s["gap_minutes"] if scheduled else 0)
        t = earliest
        if a.best_time == "evening":
            t = max(t, 16 * 60 + 30)
        elif a.best_time == "night":
            t = max(t, 19 * 60 + 30)
        if a.open_time:
            t = max(t, to_minutes(a.open_time))
            if not scheduled and a.close_time and to_minutes(a.close_time) <= 11 * 60 \
                    and to_minutes(a.close_time) > to_minutes(a.open_time):
                t = to_minutes(a.open_time)  # sunrise boat, dawn market: an early start is the point
        if lunch is None and scheduled and t >= 12 * 60 and a.category != "food":
            lunch_start = max(earliest, 12 * 60)   # use free time in the gap if there is any
            lunch = (lunch_start, lunch_start + 60)
            t = max(t, lunch_start + 60)
        end = t + a.duration_hours * 60
        close = None
        if a.close_time:
            close = to_minutes(a.close_time)
            if a.open_time and close <= to_minutes(a.open_time):
                close += 24 * 60  # open past midnight, e.g. a night market 20:00-01:00
        if close is not None and end > close and lunch is None and t > earliest:
            # the preferred time of day was too late; try the earliest time it's open instead
            t = max(earliest, to_minutes(a.open_time) if a.open_time else earliest)
            end = t + a.duration_hours * 60
        if close is not None and end > close:
            dropped.append((a, f"{a.name} closes at {a.close_time}, not enough time left that day"))
            continue
        if end > 23 * 60:
            dropped.append((a, f"{a.name} would end too late"))
            continue
        scheduled.append((a, t, end))
        now, used_hours = end, used_hours + a.duration_hours
    if lunch is None and scheduled and 13 * 60 + 30 <= now <= 15 * 60 + 30:  # ran through lunchtime
        lunch = (now, now + 60)
    return scheduled, dropped, lunch


# =============================================================================
# 10. STEP 7 - COSTS AND THE FINAL DAY PLAN
# =============================================================================
def trip_cost(frm: Optional[Tuple[float, float]], to: Optional[Tuple[float, float]], state: TripState,
              transport: dict) -> float:
    km = haversine_km(frm, to) * ROAD_FACTOR if (frm and to) else NO_COORDS_TRIP_KM
    return round10(vehicles_needed(state.travelers, transport) * (transport["base_per_trip"] + transport["per_km"] * km))


def theme_for(items: List[Attraction]) -> str:
    if not items:
        return "Free day to rest or explore on your own"
    counts: Dict[str, int] = {}
    for a in items:
        counts[a.category] = counts.get(a.category, 0) + 1
    top = sorted(counts, key=lambda c: -counts[c])
    if len(top) == 1:
        return THEME_NAMES[top[0]]
    return f"{THEME_NAMES[top[0]]} with {THEME_NAMES[top[1]].lower()}"


def build_day_plan(day_no: int, day_date: Optional[date], scheduled, lunch, alternatives: List[str],
                   state: TripState, transport: dict, base: Optional[Tuple[float, float]]) -> DayPlan:
    activities, here = [], base
    for a, start, end in scheduled:
        travel = trip_cost(here, coords(a), state, transport)
        desc = a.description
        if a.open_days and day_date is None:
            desc += f" (Runs only on {', '.join(a.open_days)} - check your dates.)"
        activities.append(Activity(
            name=a.name, category=a.category, description=desc, area=a.area,
            estimated_duration_hours=a.duration_hours,
            estimated_entry_cost=round(a.entry_cost_per_person * state.travelers, 2),
            estimated_local_transport_cost=travel,
            latitude=a.latitude, longitude=a.longitude,
            start_time=fmt(start), end_time=fmt(end),
            opening_hours=f"{a.open_time}-{a.close_time}" if a.open_time and a.close_time else None,
        ))
        here = coords(a) or here
    back = trip_cost(here, base, state, transport) if activities and base else (
        trip_cost(None, None, state, transport) if activities else 0.0)
    # If short trips add up to more than hiring a vehicle for the whole day, assume a day hire.
    day_hire = transport.get("day_hire_per_vehicle")
    trips_total = sum(x.estimated_local_transport_cost for x in activities) + back
    if day_hire and trips_total > 0:
        hire = vehicles_needed(state.travelers, transport) * day_hire
        if trips_total > hire:
            factor = hire / trips_total
            for x in activities:
                x.estimated_local_transport_cost = round10(x.estimated_local_transport_cost * factor)
            back = round10(hire - sum(x.estimated_local_transport_cost for x in activities))
    total = sum(x.estimated_entry_cost + x.estimated_local_transport_cost for x in activities) + back
    plan = DayPlan(
        day=day_no, date=day_date.isoformat() if day_date else None,
        theme=theme_for([a for a, _, _ in scheduled]),
        areas=list(dict.fromkeys(a.area for a, _, _ in scheduled)),
        activities=activities, alternatives=alternatives[:3],
        lunch_break=f"{fmt(lunch[0])}-{fmt(lunch[1])}" if lunch else None,
        return_to_base_transport_cost=back,
        daily_estimated_cost=round(total, 2),
    )
    return plan


def error_result(destination: str, errors: List[str], needs_input: List[str]) -> dict:
    return SightseeingResult(status="error", destination=destination or "", needs_input=needs_input,
                             route_summary="No itinerary created because the input was invalid.",
                             agent_notes=errors).model_dump()


# =============================================================================
# 11. THE AGENT (entry point for the Coordinator)
# =============================================================================
def sightseeing_agent(trip_state: dict, ai_provider: Optional[AIProvider] = None, geocoder=None,
                     city_center: Optional[Tuple[float, float]] = None) -> dict:
    """
    Build a day-wise sightseeing plan from the shared trip_state.

    Args:
        trip_state:  the shared TravelMate state (never modified).
        ai_provider: optional, for testing. Default: built from environment variables.
        geocoder:    optional, for testing. Default: Nominatim if USE_NOMINATIM=true.
        city_center: optional destination (latitude, longitude), e.g. from Transport & Stay.
    Returns:
        A JSON-serialisable dict (see SightseeingResult in sightseeing_models.py).
    """
    state, errors, needs = validate_trip_state(trip_state)
    if state is None:
        dest = trip_state.get("destination", "") if isinstance(trip_state, dict) else ""
        return error_result(str(dest or ""), errors, needs)

    notes: List[str] = []
    ai = ai_provider if ai_provider is not None else get_ai_provider()
    geocoder = geocoder if geocoder is not None else get_geocoder()
    pace = normalise_pace(state.pace, notes)
    interests = normalise_interests(state.interests, notes)

    pool, center, transport, source = find_attractions(state, interests, ai, geocoder, notes, city_center)
    cap, cap_method = activity_budget(state, notes)
    selected, skipped, spent = select_attractions(pool, interests, state, pace, cap, transport, center, notes)
    groups, overflow = group_into_days(selected, state.days, pace, center)
    if overflow:
        notes.append("Left out to avoid long back-and-forth travel: " + ", ".join(a.name for a in overflow) + ".")

    used = {a.name for a in selected if a not in overflow}
    spare = [a for a in pool if a.name not in used]  # includes budget skips: they may fit next to a day trip
    max_n = PACE_SETTINGS[pace]["max_activities"]
    days_out: List[DayPlan] = []

    def try_add(scheduled, cand, base, day_date):
        """Re-plan the day with one more place. Returns the new schedule, or None if it does not fit."""
        trial = [a for a, _, _ in scheduled] + [cand]
        new_sched, new_drop, new_lunch = schedule_day(order_day(trial, base), pace, day_date)
        return None if new_drop else (new_sched, new_lunch)

    for i, group in enumerate(groups, start=1):
        day_date = state.start_date + timedelta(days=i - 1) if state.start_date else None
        base = center or _centroid(group)
        scheduled, dropped, lunch = schedule_day(order_day(group, base), pace, day_date)
        # A place the traveller asked for (by interest) beats one they didn't: swap them if that makes it fit.
        for want, _ in [d for d in dropped if d[0].category in interests and "closes at" in d[1]]:
            extras = sorted((a for a, _, _ in scheduled if a.category not in interests), key=lambda a: a.popularity)
            for extra in extras:
                trial = [a for a, _, _ in scheduled if a is not extra] + [want]
                t_sched, t_drop, t_lunch = schedule_day(order_day(trial, base), pace, day_date)
                if len(t_sched) == len(scheduled) and not t_drop:
                    notes.append(f"Day {i}: kept {want.name} (you asked for {want.category}) and moved {extra.name} to the ideas list.")
                    dropped = [d for d in dropped if d[0] is not want] + [(extra, f"{extra.name} made room for {want.name}")]
                    scheduled, lunch = t_sched, t_lunch
                    break
        alternatives = []
        for bad, reason in dropped:
            if "made room for" not in reason:
                notes.append(f"Day {i}: {reason}.")
            alternatives.append(f"{bad.name} (not scheduled: {reason.replace(bad.name + ' ', '')})")
            used.discard(bad.name)

        # Fill free slots with nearby spare places (closest first, cheapest first).
        while len(scheduled) < max_n:
            gc = _centroid([a for a, _, _ in scheduled]) or _centroid(group) or base
            added = False
            for cand in sorted(spare, key=lambda a: (haversine_km(gc, coords(a)) if (gc and coords(a)) else 999,
                                                       a.entry_cost_per_person)):
                if cand.name in used or not available_on(cand, day_date)[0]:
                    continue
                if gc and coords(cand) and haversine_km(gc, coords(cand)) > MAX_SAME_DAY_KM:
                    continue
                # Extra cost = entry fees + a short hop from where the group already is.
                hop = haversine_km(gc, coords(cand)) * ROAD_FACTOR if (gc and coords(cand)) else NO_COORDS_TRIP_KM
                cost = cand.entry_cost_per_person * state.travelers + vehicles_needed(state.travelers, transport) * (
                    transport["base_per_trip"] + transport["per_km"] * hop)
                if cap is not None and cand.entry_cost_per_person > 0 and spent + cost > cap:
                    continue
                if cap is None and cand.entry_cost_per_person > 1500 and cand.category not in interests:
                    continue  # no budget given: don't fill free time with pricey extras
                fit = try_add(scheduled, cand, base, day_date)
                if fit:
                    scheduled, lunch = fit
                    used.add(cand.name)
                    spent += cost
                    if dropped:
                        notes.append(f"Day {i}: added {cand.name} instead.")
                    added = True
                    break
            if not added:
                break

        # Alternatives: unused places near this day's area (cheap first), then one budget skip.
        gc = _centroid([a for a, _, _ in scheduled]) or base
        nearby = sorted([a for a in spare if a.name not in used],
                        key=lambda a: (haversine_km(gc, coords(a)) if (gc and coords(a)) else 999, a.entry_cost_per_person))
        alternatives += [a.name for a in nearby if a not in skipped][:3]
        alternatives += [f"{a.name} (higher cost, ~Rs.{a.entry_cost_per_person:,.0f}/person)"
                         for a in skipped if a.name not in used and a.entry_cost_per_person > 0][:1]
        days_out.append(build_day_plan(i, day_date, scheduled, lunch, list(dict.fromkeys(alternatives)),
                                       state, transport, base))

    notable = [a for a in skipped if a.name not in used
               and (a.entry_cost_per_person >= 200 or distance_from(center, a) > MAX_SAME_DAY_KM)]
    if notable:
        notes.insert(0, "Skipped to stay within the suggested activity budget: " + ", ".join(
            f"{a.name} (" + (f"~Rs.{a.entry_cost_per_person:,.0f}/person" if a.entry_cost_per_person else "free entry")
            + (", far from the centre" if distance_from(center, a) > MAX_SAME_DAY_KM else "") + ")"
            for a in notable[:4]) + ".")
    overflow_left = [a.name for a in overflow if a.name not in used]
    notes = [n for n in notes if not n.startswith("Left out to avoid")]
    if overflow_left:
        notes.append("Left out to avoid long back-and-forth travel: " + ", ".join(overflow_left) + ".")

    entry = sum(x.estimated_entry_cost for d in days_out for x in d.activities)
    local = sum(x.estimated_local_transport_cost for d in days_out for x in d.activities) + \
        sum(d.return_to_base_transport_cost for d in days_out)
    total = round(entry + local, 2)

    route_parts = [f"Day {d.day}: {', '.join(d.areas) or 'free day'}" for d in days_out]
    route_summary = ("; ".join(route_parts) + ". Nearby attractions are grouped into the same day and visited "
                     "nearest-first to avoid backtracking. ")
    route_summary += ("Distances are approximate straight-line estimates, not live routing."
                      if center else "No coordinates were available, so places are grouped by area name only.")

    if source == "local_dataset" and not state.start_date:
        notes.append("Add 'start_date' (or 'departure_date') to check weekly opening days and closures.")
    if cap is not None and total > cap:
        notes.append(f"Estimated sightseeing cost (Rs.{total:,.0f}) is above the suggested limit (Rs.{cap:,.0f}), "
                     "mostly local transport. Renting scooters or using public transport can reduce it; "
                     "the Budget Agent can rebalance.")
    notes.append(f"All costs are estimates in INR for {state.travelers} traveller(s): entry fees plus "
                 f"{transport.get('mode', 'local transport')} ({vehicles_needed(state.travelers, transport)} vehicle(s)). "
                 "Food and shopping are not included.")
    if source == "openstreetmap":
        notes.append("Map data © OpenStreetMap contributors (ODbL). OSM listing does not confirm current access or opening hours.")

    result = SightseeingResult(
        destination=state.destination, days=state.days, travelers=state.travelers, pace=pace,
        daily_itinerary=days_out, total_estimated_cost=total,
        cost_breakdown={"entry_fees": round(entry, 2), "local_transport": round(local, 2),
                        "per_person": round(total / state.travelers, 2), "currency": "INR", "estimated": True},
        budget_guidance={"trip_budget": state.budget, "suggested_sightseeing_limit": cap,
                         "how_calculated": cap_method,
                         "within_suggestion": None if cap is None else total <= cap,
                         "note": "Suggestion only. Final budget decisions belong to the Budget & Rebalancer Agent."},
        route_summary=route_summary, data_source=source, agent_notes=notes,
    )
    return result.model_dump(mode="json")


if __name__ == "__main__":
    sample = {"origin": "Bangalore", "destination": "Goa", "days": 3, "travelers": 4, "budget": 20000,
              "interests": ["beaches", "adventure"], "pace": "moderate", "transport": {}, "stay": {}}
    print(json.dumps(sightseeing_agent(sample), indent=2, ensure_ascii=False))


# =============================================================================
# 12. SWAP AN IDEA INTO A DAY (used by POST /api/swap)
# =============================================================================
def _strip_note(label: str) -> str:
    """'Parasailing at Calangute (higher cost, ~Rs.1,200/person)' -> 'Parasailing at Calangute'."""
    return re.sub(r"\s*\(.*\)\s*$", "", str(label or "")).strip()


def _activity_to_attraction(act: dict, travelers: int) -> Attraction:
    """Rebuild an Attraction from a planned activity when the original record is not available."""
    hours = str(act.get("opening_hours") or "")
    open_t, close_t = (hours.split("-") + [None, None])[:2] if hours else (None, None)
    category = act.get("category") if act.get("category") in CATEGORIES else "nature"
    return Attraction(
        name=act.get("name") or "Stop", category=category, area=act.get("area") or "Central",
        description=act.get("description") or "", latitude=act.get("latitude"), longitude=act.get("longitude"),
        duration_hours=max(0.5, min(10, float(act.get("estimated_duration_hours") or 1.5))),
        entry_cost_per_person=float(act.get("estimated_entry_cost") or 0) / max(1, travelers),
        open_time=open_t or None, close_time=close_t or None)


def _place_pool(destination: str, interests: List[str], center) -> Tuple[List[Attraction], Optional[Tuple[float, float]], dict]:
    """The same places the planner chose from: curated data, then cached OpenStreetMap places, then general ideas."""
    local = load_destination(destination)
    if local:
        pool = []
        for raw in local["attractions"]:
            try:
                pool.append(Attraction.model_validate(raw))
            except ValidationError:
                pass
        return pool, tuple(local["center"]), local.get("local_transport", DEFAULT_TRANSPORT)
    if center:
        try:
            osm = openstreetmap_attractions(destination, center, interests)
        except Exception:
            osm = []
        if osm:
            return osm, center, DEFAULT_TRANSPORT
    return generic_attractions(destination, interests), center, DEFAULT_TRANSPORT


def swap_into_day(trip_state: dict, sightseeing: dict, day_no: int, idea: str,
                  city_center: Optional[Tuple[float, float]] = None) -> dict:
    """Put one 'swap idea' into a day. If the day is full, the day's last stop makes room.

    Returns {"ok": bool, "message": str, "sightseeing": updated result}. The day is re-ordered, re-timed
    (opening hours, lunch, pace limits) and re-costed exactly like the planner does it.
    """
    state, errors, _ = validate_trip_state(trip_state)
    if state is None:
        return {"ok": False, "message": "; ".join(errors), "sightseeing": sightseeing}
    result = copy.deepcopy(sightseeing or {})
    days = result.get("daily_itinerary") or []
    if not 1 <= day_no <= len(days):
        return {"ok": False, "message": f"There is no day {day_no} in this plan.", "sightseeing": sightseeing}
    notes: List[str] = []
    pace = normalise_pace(state.pace, notes)
    interests = normalise_interests(state.interests, notes)
    pool, center, transport = _place_pool(state.destination, interests, city_center)
    by_name = {a.name.casefold(): a for a in pool}
    wanted = _strip_note(idea)
    cand = by_name.get(wanted.casefold())
    if cand is None:
        return {"ok": False, "message": f"Couldn't find the details for {wanted}.", "sightseeing": sightseeing}
    planned = {a.get("name", "").casefold() for d in days for a in d.get("activities") or []}
    if cand.name.casefold() in planned:
        return {"ok": False, "message": f"{cand.name} is already in your plan.", "sightseeing": sightseeing}

    day = days[day_no - 1]
    current = [by_name.get(str(a.get("name", "")).casefold()) or _activity_to_attraction(a, state.travelers)
               for a in day.get("activities") or []]
    day_date = state.start_date + timedelta(days=day_no - 1) if state.start_date else None
    if not available_on(cand, day_date)[0]:
        return {"ok": False, "message": available_on(cand, day_date)[1] + ".", "sightseeing": sightseeing}
    base = center or _centroid(current + [cand])
    removed: List[Attraction] = []
    if len(current) >= PACE_SETTINGS[pace]["max_activities"]:
        removed.append(current.pop())
    scheduled, dropped, lunch = schedule_day(order_day(current + [cand], base), pace, day_date)
    while any(a is cand for a, _ in dropped) and current:
        removed.append(current.pop())  # make more room, last stop first
        scheduled, dropped, lunch = schedule_day(order_day(current + [cand], base), pace, day_date)
    if any(a is cand for a, _ in dropped):
        reason = next(r for a, r in dropped if a is cand)
        return {"ok": False, "message": f"{cand.name} doesn't fit into day {day_no}: {reason}.", "sightseeing": sightseeing}
    removed += [a for a, _ in dropped]

    alternatives = [a for a in (day.get("alternatives") or []) if _strip_note(a).casefold() != cand.name.casefold()]
    alternatives = [f"{a.name} (swapped out)" for a in removed] + alternatives
    new_day = build_day_plan(day_no, day_date, scheduled, lunch, list(dict.fromkeys(alternatives)), state, transport, base)
    days[day_no - 1] = new_day.model_dump(mode="json")
    entry = sum(x.get("estimated_entry_cost") or 0 for d in days for x in d.get("activities") or [])
    total = round(sum(d.get("daily_estimated_cost") or 0 for d in days), 2)
    result["total_estimated_cost"] = total
    breakdown = dict(result.get("cost_breakdown") or {})
    breakdown.update({"entry_fees": round(entry, 2), "local_transport": round(total - entry, 2),
                      "per_person": round(total / max(1, state.travelers), 2)})
    result["cost_breakdown"] = breakdown
    result["daily_itinerary"] = days
    swapped = f", replacing {', '.join(a.name for a in removed)}" if removed else ""
    return {"ok": True, "message": f"Added {cand.name} to day {day_no}{swapped}.", "sightseeing": result}


def rebuild_days(trip_state: dict, sightseeing: dict, new_stops: Dict[int, List[str]],
                 city_center: Optional[Tuple[float, float]] = None) -> Tuple[Optional[dict], str]:
    """Re-order, re-time and re-cost the given days with new stop lists ({day_no: [names]}).

    Returns (updated sightseeing, "") or (None, reason) if any stop would not fit (e.g. it closes too early).
    """
    state, errors, _ = validate_trip_state(trip_state)
    if state is None:
        return None, "; ".join(errors)
    result = copy.deepcopy(sightseeing or {})
    days = result.get("daily_itinerary") or []
    notes: List[str] = []
    pace = normalise_pace(state.pace, notes)
    pool, center, transport = _place_pool(state.destination, normalise_interests(state.interests, notes), city_center)
    by_name = {a.name.casefold(): a for a in pool}
    planned = {str(a.get("name", "")).casefold(): a for d in days for a in d.get("activities") or []}
    for day_no, names in new_stops.items():
        items = [by_name.get(n.casefold()) or _activity_to_attraction(planned.get(n.casefold(), {"name": n}), state.travelers)
                 for n in names]
        day_date = state.start_date + timedelta(days=day_no - 1) if state.start_date else None
        base = center or _centroid(items)
        scheduled, dropped, lunch = schedule_day(order_day(items, base), pace, day_date)
        if dropped:
            return None, dropped[0][1]
        old = days[day_no - 1]
        plan = build_day_plan(day_no, day_date, scheduled, lunch, old.get("alternatives") or [], state, transport, base)
        new_day = plan.model_dump(mode="json")
        for key in ("weather",):
            if key in old:
                new_day[key] = old[key]
        days[day_no - 1] = new_day
    entry = sum(x.get("estimated_entry_cost") or 0 for d in days for x in d.get("activities") or [])
    total = round(sum(d.get("daily_estimated_cost") or 0 for d in days), 2)
    result["total_estimated_cost"] = total
    breakdown = dict(result.get("cost_breakdown") or {})
    breakdown.update({"entry_fees": round(entry, 2), "local_transport": round(total - entry, 2)})
    result["cost_breakdown"] = breakdown
    result["daily_itinerary"] = days
    return result, ""
