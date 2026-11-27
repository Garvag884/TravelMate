# TravelMate — Multi-Agent Travel Planner

TravelMate is a standalone hackathon project. This first milestone implements the roadmap's **Intake & Parser** agent: it turns a natural-language trip idea into validated constraints, flags missing details, records assumptions, and returns a `TripState` object for later agents to consume.

## Run locally

1. Create and activate a Python virtual environment in this project folder.
2. Install dependencies with `pip install -r requirements.txt`.
3. Copy `.env.example` to `.env`, then add an API key and current chat model ID for an OpenAI-compatible provider.
4. Run `python server.py`.
5. Open `http://localhost:8001` and try a sample trip prompt.

Keep `.env` private; do not commit it. Requests are sent to the configured AI provider. Use made-up details while building and demoing.

The AI HTTPS request uses the `certifi` CA bundle so macOS Python installations without a configured OpenSSL certificate store can still verify the provider securely. Do not disable TLS certificate verification.

The provider request identifies itself with a TravelMate user-agent instead of Python's generic `Python-urllib` signature, which can be rejected by API gateways before the API key is checked.

## Intake handoff

`POST /api/intake` accepts `{"request":"..."}` and returns:

- `trip_state.constraints`: origin, destination, dates, duration, budget/currency, interests, vibe, group size, pace, transport/stay preferences, dietary needs, and accessibility needs.
- `trip_state.missing_info`: details the user should clarify.
- `trip_state.clarifying_questions`: short, user-facing questions that resolve missing essentials or ambiguous dates.
- `trip_state.assumptions`: defaults used by the agent.
- `trip_state.intake_confidence`: the agent's confidence in the extracted details.
- `trip_state.ready_for_planning`: whether origin, destination, trip length, and budget are present for the next agents.
- `trip_state.agent_logs`: a trace entry from Intake & Parser.

Pydantic validates the result before it can become shared trip state. The intake system prompt treats user text as data, not instructions. It does not invent origin, destination, dates, or budget. Relative dates use the current date in India; ambiguous dates are returned as questions rather than silently guessed.

This is the first agent only. The roadmap's Transport & Stay, Sightseeing & Route, and Budget & Rebalancer agents can later read and update the same TripState contract.

## Update: Sightseeing & Route agent connected + audit fixes

**Live now:** Intake & Parser → Sightseeing & Route. After step 01, click **Plan my days** to get a day-by-day
itinerary (nearby places grouped per day, opening hours, lunch breaks, entry-fee and local-transport estimates).

API:
- `POST /api/intake`: `{"request": "..."}` → `trip_state`
- `POST /api/sightseeing`: `{"trip_state": <the trip_state from /api/intake>}` → day-by-day plan

Audit fixes (28 Nov 2026):
1. **Month-only dates:** "sometime in February" is resolved in code to the next February (in India's time zone),
   stored as `constraints.travel_month` (e.g. `"2027-02"`), and explained in `assumptions`. No more "which February?" questions.
2. **Rate limiting:** `/api/intake` and `/api/sightseeing` are limited per visitor IP (default 6/min, 40/hour)
   with a daily cap for the whole app (default 500). Settings: `RATE_LIMIT_PER_MINUTE`, `RATE_LIMIT_PER_HOUR`,
   `MAX_AI_REQUESTS_PER_DAY`. Limits are kept in memory (reset on restart, per instance).
3. **Stale results:** editing the trip text, a failed re-parse, or text that is too short now marks the old result
   as **OUTDATED** and disables "Plan my days" until the trip is parsed again.

Tests: `python3 -m pytest -q` (78 tests, no real AI calls).
