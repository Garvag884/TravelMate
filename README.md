# TravelMate

**Five AI agents plan your trip together, and keep it inside your budget.**

Type one sentence, like *"3 day beach trip to Goa for 4 friends from Mumbai, budget ₹24,000"*. A crew of five agents
compares ways to get there and places to stay, plans every day around opening hours, moves outdoor stops off rainy
days, and rebalances the plan until it fits your budget. You can watch each handoff in the chat.

Live demo: **https://travelmate-at4i.onrender.com** (free hosting sleeps when idle, so the first load can take ~30 s)

Built for the AgentVerse multi-agent hackathon, November 2026.

![TravelMate home screen: chat on the left, the travel crew on the right](docs/home.jpg)

## What it does

- **Plain-language requests.** "Shimla 3 days from Chandigarh, family of 4", "Mumbai to Goa 3 days", "visit Hampi
  for 2 days" and lowercase or old names (Bombay, Vizag, Trivandrum) all work.
- **Getting there and where to stay.** Bus, train, car and flight compared on real road distance. Stays come from
  OpenStreetMap around the town centre. Optional live Google Flights and Hotels prices.
- **Day-by-day plans.** Stops grouped by area, timed to opening hours and weekly closures, with a lunch break,
  pace (relaxed, balanced, packed), entry fees and local travel costs.
- **Rain-aware.** With a start date, the Weather agent checks the forecast and moves outdoor stops to drier days.
- **Fits the budget.** The Budget agent audits the total and swaps choices (hostel instead of guest house, bus
  instead of train, budget meals) until it fits. Every saving is explained. Anything you tap yourself is locked.
- **Follow-up changes.** "Cut ₹3,000", "make day 2 slower", "add a day", "cheaper hotel". Only the agents a change
  affects run again.
- **Made to use.** Day maps with numbered stops, Google Maps directions, one-tap swap ideas, undo for every change,
  and share links that carry the whole plan (no account, no database).
- **Honest numbers.** Every price is marked live or estimated, and every fallback is labelled.

## The crew

| # | Agent | What it does | Endpoint | Writes to the shared trip |
|---|---|---|---|---|
| 1 | Intake & Parser | Reads the request: places, dates, days, people, budget, interests, pace | `POST /api/intake` | `constraints`, `missing_info`, `assumptions` |
| 2 | Transport & Stay | Compares ways to travel; finds stays near the town centre | `POST /api/transport-stay` | `transport`, `stay`, `destination_location` |
| 3 | Sightseeing & Route | Picks places by interest and budget, groups them by area, times each day | `POST /api/sightseeing` | `sightseeing` |
| 4 | Weather | Gets the forecast; swaps or moves outdoor stops off rainy days | `POST /api/weather` | `weather`, a forecast on each day |
| 5 | Budget & Rebalancer | Builds the ledger, then swaps choices until the plan fits | `POST /api/budget` | `budget_ledger`, `budget_adjustments`, `selection` |
| – | Coordinator | Runs all five in order in one call | `POST /api/plan` | everything above |
| – | Follow-up tweaks | Applies a change and says which agents must re-run | `POST /api/revise` | edited trip + `rerun` list |

Other endpoints: `POST /api/live-prices` (Google Flights and Hotels via SerpApi), `POST /api/swap` (add an idea to a
day), `GET /api/status` (health and live-price quota).

### How they work together

```
request ──► Intake ──► Transport & Stay ──► Sightseeing & Route ──► Weather ──► Budget & Rebalancer ──► plan
                 \___________________ shared TripState (+ agent_logs) ___________________/
```

Every agent reads the trip so far, adds its part and appends a plain-language line to `agent_logs`. The page shows
those lines in the chat as each agent finishes:

<img src="docs/agents-chat.jpg" alt="Chat showing each agent's log line" width="520">

When you change something, the coordinator re-runs only what's affected:

| You change | Agents that re-run |
|---|---|
| Budget ("Cut ₹3,000") | Budget |
| Pace of one day ("Make day 2 slower") | Budget |
| Start date or pace | Sightseeing, Weather, Budget |
| Days or travellers ("Add a day") | Transport, Sightseeing, Weather, Budget |
| A route or stay you tap | Budget (your pick is locked) |

## Agents in detail

**Budget & Rebalancer** (`agents/budget.py`). Ledger lines are transport, stay, sightseeing (entry fees and local
travel) and food (₹600, ₹1,000 or ₹1,600 per person per day). It starts from comfortable defaults. If the plan is
over budget, it takes the next-cheaper stay, transport or meals one step at a time, then trims extra stops. It
always keeps each day's top pick. If you raise the budget later, it moves back up to comfort. It reports
"incomplete" rather than "fits" when a price is missing.

<img src="docs/budget.jpg" alt="Budget card with ledger and the rebalancer's changes" width="360">

**Weather** (`agents/weather.py`). Free [Open-Meteo](https://open-meteo.com) daily forecast, up to 16 days ahead. A
day counts as wet at a 60% or higher chance of rain, 5 mm of rain, or a storm. It first swaps whole days with a
drier one (each day stays in one area). Then it swaps single outdoor stops (beaches, forts, viewpoints, treks) for
indoor ones (museums, temples, palaces, markets), or moves them to a dry day with room, only within 30 km. Anything
left gets an umbrella warning. Without a date, too far ahead, or with the service down, it says so and leaves the
plan unchanged.

<img src="docs/days-weather.jpg" alt="Day plan with forecast badges and a rain note" width="620">

**Sightseeing & Route** (`agents/sightseeing.py`). Where places come from, in order:

1. **Curated data**: 49 destinations, 476 places (`data/attractions.json`) with map points, area, entry fee for
   Indian visitors, best time of day, and hours and weekly closures where well known.
2. **OpenStreetMap** for anywhere else: well-known places first (those with a Wikipedia or Wikidata link), skipping
   hotels, offices and unknown restaurants. Interests rank places rather than filter everything else out.
3. **AI suggestions**, if AI is configured, each checked on the map (anything more than 60 km away is dropped).
4. **General ideas**, clearly labelled, as a last resort.

Scheduling tries every order of a day's stops when one would miss closing time. Sunrise trips (Tiger Hill, the
Varanasi boat ride) can start early, and a stop you asked for beats one you didn't.

**Transport & Stay** (`agents/transport_stay/`). Places are located from a built-in list of 129 Indian cities
(`data/cities.json`) before Nominatim. That is instant, works when the free map services are busy, and keeps
"Kochi" in Kerala. Road distance comes from OSRM, or straight line + 30% (labelled) if OSRM is down. Stays are
searched around the curated town centre, widening from 3.5 to 9 to 20 km.

**Intake** (`intake_agent.py`). Rule-based by default, so no key is needed. Optional AI parsing uses any
OpenAI-compatible provider (for example Groq).

## Coverage

Curated destinations: Goa, Jaipur, Delhi, Mumbai, Manali, Udaipur, Agra, Varanasi, Rishikesh, Haridwar, Shimla,
Amritsar, Jodhpur, Jaisalmer, Pushkar, Mount Abu, Leh, Srinagar, Dharamshala, Nainital, Mussoorie, Kolkata,
Darjeeling, Gangtok, Shillong, Puri, Bhubaneswar, Bengaluru, Mysuru, Coorg, Hampi, Hyderabad, Chennai, Puducherry,
Kochi, Munnar, Alleppey, Ooty, Kodaikanal, Madurai, Pune, Lonavala, Mahabaleshwar, Gokarna, Ahmedabad, Port Blair
(Andaman), Lucknow, Chandigarh and Khajuraho.

## Free stack

| Piece | Used for | Cost |
|---|---|---|
| Python, FastAPI, Pydantic | Agents, coordinator, API | Free |
| OpenStreetMap: Nominatim, OSRM, Overpass | Places, road routes, stays | Free, no key |
| Open-Meteo | Forecasts | Free for non-commercial use, no key |
| SerpApi free plan (optional) | Live Google Flights and Hotels prices | 250 searches/month; capped and cached |
| Groq or any OpenAI-compatible API (optional) | AI intake and place suggestions | Free tier |
| Leaflet + OpenStreetMap tiles | Day maps (falls back to a drawn sketch) | Free |
| Render | Hosting, auto-deploy from GitHub | Free plan |

## Run locally

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python server.py                   # or: uvicorn server:app --port 8001
```

Open http://localhost:8001 and try one of the example trips. No `.env` file or key is needed.

### Optional settings (`.env` locally, Environment on Render)

| Variable | Purpose |
|---|---|
| `SERPAPI_KEY` | Turns on "Check live prices" |
| `LIVE_SEARCHES_PER_DAY` (8), `LIVE_CACHE_HOURS` (6) | Protect the free SerpApi quota |
| `LIVE_RATE_PER_MINUTE` (2), `LIVE_RATE_PER_HOUR` (6), `LIVE_RATE_PER_DAY` (200) | Per-visitor limits for live prices |
| `AI_ENABLED=true`, `AI_BASE_URL`, `AI_API_KEY`, `AI_MODEL` | Optional AI for Intake and for places outside the curated list |
| `NOMINATIM_URL`, `OVERPASS_URL`, `OVERPASS_FALLBACK_URL`, `OSRM_URL` | Alternative map service endpoints |

Never commit `.env` or paste keys into code, issues or chat.

## Deploy on Render

`render.yaml` is included. Create a new **Web Service** from this repo. It uses
`pip install -r requirements.txt` as the build command and `uvicorn server:app --host 0.0.0.0 --port $PORT` as the
start command, with the health check at `/api/status`. Add any optional variables under **Environment**. The free plan
sleeps after inactivity, so open the site a minute before a demo.

## Tests

```bash
pip install pytest
python -m pytest -q
```

172 tests cover parsing, routes and stays, every curated destination (no empty days), scheduling rules, the weather
re-planner, budget rebalancing, follow-up tweaks, live prices and the OpenStreetMap fallback. Network services are
mocked.

## Project structure

```
server.py                  FastAPI app: agent endpoints, coordinator, static site
intake_agent.py            Agent 1: Intake & Parser
trip_state.py              Shared TripState models
rate_limit.py              Per-visitor limits for live prices
agents/
  transport_stay/          Agent 2: Transport & Stay
  sightseeing.py           Agent 3: Sightseeing & Route (+ swap and day rebuild helpers)
  sightseeing_models.py    Data models for places and day plans
  weather.py               Agent 4: Weather
  budget.py                Agent 5: Budget & Rebalancer
  revise.py                Follow-up tweaks and selective re-runs
  live_prices.py           Optional SerpApi flights and hotels
  osm_services.py          Shared OpenStreetMap helpers and cache
data/
  attractions.json         49 curated destinations, 476 places
  cities.json              129 Indian cities with coordinates and other spellings
static/                    index.html, styles.css, app.js (no build step)
tests/                     pytest suite
docs/                      README screenshots
DEMO.md                    2-minute demo script
render.yaml                Render deployment
```

## Limits

- Transport fares and stay prices are estimates unless marked live. Always confirm before booking.
- OpenStreetMap listings don't confirm availability or quality; hours and fees can change.
- Forecasts reach 16 days ahead; later trips get forecasts closer to the date.
- Free public map services can be slow or rate-limited; the app falls back and says so.

## Credits

Map data © OpenStreetMap contributors (ODbL). Forecasts by Open-Meteo. Live prices via SerpApi.
Interface inspired by a Tubik Studio travel app concept on Dribbble.

## Team Akashvaani

shivam sachin patil-2392608013
Garv Agarwala-2392608055
Bhavya Bansal-2392608052
kartikey kumawat-2392608034
sishant saini-2392608019
