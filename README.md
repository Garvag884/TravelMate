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
