# TravelMate — Multi-Agent Travel Planner

TravelMate is a free-first travel planner with three connected specialists: **Intake & Parser**, **Transport & Stay**, and **Sightseeing & Route**. All three work without an AI API key or paid service. Intake uses local rules; the other stages use curated local data and public OpenStreetMap services. If a public map service is unavailable, the app keeps the trip intake and uses clearly labelled fallback suggestions.

## Run locally

1. Create and activate a Python virtual environment in this project folder.
2. Install dependencies with `pip install -r requirements.txt`.
3. Run `python server.py`.
4. Open `http://localhost:8001` and try a sample trip prompt.

No `.env` file or API key is required. Optional AI parsing is disabled by default; if you enable it, check the provider's current pricing and free-tier limits first. Keep any key in a local `.env` file and never commit it.

The AI HTTPS request uses the `certifi` CA bundle so macOS Python installations without a configured OpenSSL certificate store can still verify the provider securely. Do not disable TLS certificate verification.

The provider request identifies itself with a TravelMate user-agent instead of Python's generic `Python-urllib` signature, which can be rejected by API gateways before the API key is checked.

## Intake & Parser handoff

`POST /api/intake` accepts `{"request":"..."}` and returns:

- `trip_state.constraints`: origin, destination, dates, duration, budget/currency, interests, vibe, group size, pace, transport/stay preferences, dietary needs, and accessibility needs.
- `trip_state.missing_info`: details the user should clarify.
- `trip_state.clarifying_questions`: short, user-facing questions that resolve missing essentials or ambiguous dates.
- `trip_state.assumptions`: defaults used by the agent.
- `trip_state.intake_confidence`: the agent's confidence in the extracted details.
- `trip_state.ready_for_planning`: whether origin, destination, trip length, and budget are present for the next agents.
- `trip_state.agent_logs`: a trace entry from Intake & Parser.

Pydantic validates the result before it becomes shared trip state. Local parsing handles common city names, origin/destination phrases, trip length, dates, budget/currency, group size, pace, interests, and basic travel preferences without sending the prompt to an AI service. Unknown or ambiguous essentials are returned as questions. Optional AI parsing can be enabled with `AI_ENABLED=true` and provider settings, but is not required for parts 1–3.

## Transport & Stay handoff

After intake identifies an origin and destination, the frontend calls `POST /api/transport-stay` with `{"trip_state": <TripState>}`. The agent geocodes the cities with OpenStreetMap Nominatim, gets a driving route from OSRM, and searches nearby named hotels, hostels, and guest houses through Overpass. It returns matched locations, route distance/time, stay candidates, and sample estimates. When Overpass has no named stays or times out, the UI offers a free OpenStreetMap accommodation search instead of inventing properties. Results are cached in process memory for six hours; Nominatim requests are spaced at least one second apart.

Public map services do not provide live transport fares, room prices, or availability. Fare figures are demo-only INR formulas based on road distance (not mode-specific routes); nightly-stay figures are sample rates by lodging category. All prices are labeled as estimates, and stay listings are not confirmed bookable. The combined estimate uses the cheapest listed transport and stay and excludes food, activities, local travel, and fees. Public map services have usage limits and no production availability guarantee; Nominatim's app-wide one-request-per-second policy must be respected when hosting.

## Sightseeing & Route handoff

Once Transport & Stay returns, the frontend calls `POST /api/sightseeing`. The agent uses curated attractions in `data/attractions.json` for Delhi, Goa, Jaipur, Manali, and Mumbai. For other destinations it can use nearby named OpenStreetMap points of interest from Overpass, with the matched destination coordinates from the previous agent. It groups nearby activities by day, orders stops, respects trip pace and curated opening/closed days, and returns cost estimates. OSM entry fees and opening hours are not assumed to be free or verified; check them before visiting. If no place data is available, the UI marks generic fallback suggestions clearly.

All five agents are connected in sequence; see below.

## Render

`render.yaml` defines a free web service for a later Render deploy. Connect the repository to Render and use the Blueprint configuration; no API key or secret environment variable is required for stages 1–3. The service listens on Render's `PORT`. Public map services can throttle or time out, so the app includes partial-result and map-search fallbacks.

## Live flight and hotel prices (free)

TravelMate can show **live Google Flights and Google Hotels prices** through [SerpApi](https://serpapi.com/pricing).
The free plan gives 250 searches a month; one "Check live prices" click uses at most 2 (flights + hotels).

1. Sign up at https://serpapi.com/users/sign_up (free, no card) and copy your API key from the dashboard.
2. On Render → your service → **Environment**, add `SERPAPI_KEY` = your key, then redeploy.
   Locally, put `SERPAPI_KEY=...` in your `.env` file. Never commit the key.

How the free quota is protected (all optional environment variables):

| Variable | Default | What it does |
|---|---|---|
| `LIVE_SEARCHES_PER_DAY` | 8 | Whole-app daily cap on SerpApi searches (8 × 30 ≈ 240/month) |
| `LIVE_CACHE_HOURS` | 6 | Same route + dates within this time is answered from memory, free |
| `LIVE_RATE_PER_MINUTE` / `LIVE_RATE_PER_HOUR` | 2 / 6 | Per-visitor limits on live checks |

What is live and what is estimated:
- **Live:** flights (Google Flights, round trip, price per person × travellers) and hotels (Google Hotels,
  lowest rate, rooms assumed = travellers ÷ 2). Each result shows when it was fetched; prices can change.
- **Estimated:** buses, trains and cars (no free live fare API exists for Indian buses/trains), map stays,
  sightseeing costs. These are always labelled as estimates.
- Without `SERPAPI_KEY` the app still works fully with estimates; the live button is hidden.

Interactive page: edit days, travellers, budget, start date and pace in the trip brief and press
**Update my plan**; tap any route or stay (estimated or live) to update the trip spend ring.

Tests: `python3 -m pytest -q` (73 tests, no network).

## All five agents + coordinator

| # | Agent | Endpoint | Writes to TripState |
|---|---|---|---|
| 1 | Intake & Parser | `POST /api/intake` | `constraints`, `missing_info`, `assumptions` |
| 2 | Transport & Stay | `POST /api/transport-stay` | `transport`, `stay` |
| 3 | Sightseeing & Route | `POST /api/sightseeing` | `sightseeing` (days, activities, costs) |
| 4 | Weather | `POST /api/weather` | `weather`, plus a `weather` badge on each day in `sightseeing` |
| 5 | Budget & Rebalancer | `POST /api/budget` | `budget_ledger`, `budget_adjustments`, `selection` |
| – | Coordinator (all five, in order) | `POST /api/plan` `{"request": "..."}` | everything above + `agent_logs` |
| – | Follow-up tweaks | `POST /api/revise` `{"trip_state": ..., "message": "Cut 3,000"}` | edits + `rerun` list |

Every agent appends human-readable lines to `agent_logs`; the page shows them live in the chat.

**Budget & Rebalancer** (`agents/budget.py`, no AI or network) builds a ledger of transport, stay,
activities and food (₹600 / ₹1,000 / ₹1,600 per person per day), then the buffer left. It starts from
comfortable defaults (your preferred mode or train, a mid-priced stay, standard meals). If the plan is over
the cap, it makes the least painful change first, one step at a time, until it fits:
cheaper stay → cheaper route → budget meals → drop the priciest paid activity (each day's first stop is kept).
Every swap is logged with the exact saving. Anything you tap on the page is locked and never swapped.
If it still cannot fit, it says so instead of hiding it. If route or stay prices are missing, the total is marked incomplete.

**Follow-up tweaks** (`agents/revise.py`) re-run only the agents a change affects:
`Cut ₹3,000` / `budget 30k` → Budget only · `Make day 2 slower` → trims that day, Budget only ·
`cheaper hotel`, `go by train`, `cheap food` → Budget only · `slower pace`, `add history` → Sightseeing + Budget ·
`add a day`, `we are 5 people now` → Transport & Stay + Sightseeing + Budget.
A message about a different destination starts a new trip. Editing the trip brief works the same way.

Tests: `python3 -m pytest -q` (90 tests, no network).

## Maps, swaps, undo and sharing

- **Day map:** each day's stops appear as numbered pins on an OpenStreetMap map (Leaflet 1.9.4 from unpkg),
  joined in visiting order, with your chosen stay as "S". If the map library can't load, a simple drawn
  sketch of the stops is shown instead. Every stop, stay and day also has a Google Maps link (no key needed).
- **Swap ideas:** tap an idea under "Swap ideas nearby" to put it into that day (`POST /api/swap`). If the day is
  full for your pace, the last stop makes room and is offered back as an idea. The day is re-timed with
  opening hours and lunch, then only the Budget agent re-runs.
- **Undo:** every change (tweak, trip-brief edit, picked route or stay, swap, live prices) can be undone in one
  tap. Undo restores the earlier plan instantly; no agent has to re-run.
- **Share this plan:** the whole plan is compressed into the link itself (`#trip=...`), so there is no database,
  nothing to expire, and Render restarts don't break it. Anyone opening the link can keep editing their copy.

## Weather agent (free, no key)

`agents/weather.py` gets a daily forecast from [Open-Meteo](https://open-meteo.com) (free for
non-commercial use, no API key) for the destination's centre, then re-plans around rain. It runs after
Sightseeing and before Budget, so the totals always match the final days.

- A day counts as **wet** at a 60% or higher chance of rain, 5 mm or more of rain, or a storm.
- First choice: **swap whole days** with a drier day that has fewer outdoor stops, which keeps each day in one area.
- Then: **swap single stops**, an outdoor stop (beach, fort, viewpoint, trek, boat trip…) for an indoor one
  (museum, temple, palace, market…) on a dry day, or move it to a dry day with room. Stops only move to a day
  whose other stops are within 30 km, so nobody is sent across the state and back.
- If nothing fits, it keeps the stop and says "carry an umbrella". Affected days are re-timed with the
  Sightseeing planner (opening hours, lunch, pace).
- Every decision goes to the chat, e.g. "Day 2 (85% chance of rain, 14 mm): swapped the plans for days 2 and 3…".
- Needs a start date. Forecasts reach 16 days ahead: later trips get "check again closer to the trip",
  and if Open-Meteo doesn't answer the plan stays as it was.

## Destinations covered

- **49 curated destinations, 476 places** in `data/attractions.json`, each with coordinates, area, approximate
  entry fee for Indian visitors, best time of day and, where well known, opening hours and weekly closures.
  Covers Rajasthan, the Himalaya, Kerala, Tamil Nadu, Karnataka, the Northeast, the metros, Andaman and more.
- **Any other place** falls back to OpenStreetMap: well-known places first (those with a Wikipedia link), no
  random restaurants or memorial stones, and interests rank places rather than filtering everything else out.
  If coverage is thin and AI is configured (`AI_ENABLED=true`, `AI_BASE_URL`, `AI_API_KEY`, `AI_MODEL`, the same
  settings as Intake), the AI suggests places, which are checked on the map. Only then do general ideas appear.
- **`data/cities.json`**: 129 Indian cities with coordinates and other spellings (Bombay, Vizag, Trivandrum…).
  Intake uses it to recognise places, and Transport & Stay uses it before Nominatim, so routes work when the free
  map services are busy and "Kochi" never becomes Kōchi, Japan. If the routing service is down, the road distance
  is estimated (straight line + 30%) and labelled.
- The day planner tries every order of a day's stops when one would miss its closing time, lets sunrise
  trips (Tiger Hill, Varanasi boat ride) start early, and drops a stop you didn't ask for before one you did.
