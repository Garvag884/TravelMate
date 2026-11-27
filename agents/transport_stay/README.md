# Transport & Stay agent

This folder is the standalone home for TravelMate's second specialist. It is
kept separate from Intake & Parser and Sightseeing & Route so the coordinator
can connect it as its own step.

## Responsibilities

- Compare transport choices from the trip origin to the destination.
- Find accommodation candidates that fit the travel dates, party size, and
  stated preferences.
- Return cost estimates with their source and clearly mark them as estimates.
- Flag missing trip details and avoid claiming that a route, room, or price is
  bookable unless a booking provider confirms it.

## Current files

- `models.py` defines the request, transport option, stay option, and result
  contracts for this agent.
- `__init__.py` marks this as a Python package.

The agent is available through `POST /api/transport-stay`. Send the complete
`trip_state` object returned by `/api/intake` as `{"trip_state": ...}`.
The response includes an OSRM road route, illustrative sample fare options,
and nearby named accommodation listings from OpenStreetMap.

## Free data-source direction

The implementation uses Nominatim for geocoding, Overpass for nearby
accommodation candidates, and OSRM for driving distance and duration. Endpoint
URLs can be changed with `NOMINATIM_URL`, `OVERPASS_URL`, `OVERPASS_FALLBACK_URL`, and `OSRM_URL`.
Responses are cached in process memory for six hours, and Nominatim calls are
spaced by at least one second per process. A multi-worker deployment needs a
shared rate limiter to enforce the service's one-request-per-second app-wide
limit. Public endpoints have usage policies and are not a production SLA. They
do not provide dependable live fares, room prices, or availability: all amounts
are explicitly labelled demo estimates, and no result is represented as a
confirmed booking or quote. Display OpenStreetMap attribution with the results.
