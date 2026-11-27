"""Budget & Rebalancer agent (TravelMate agent 4).

Reads the shared TripState after Transport & Stay and Sightseeing, then:
  1. AUDIT     builds a category ledger: transport, stay, activities, food, buffer.
  2. REBALANCE if the total is over the budget cap, makes the least painful change first,
               one step at a time, until the plan fits (or nothing safe is left):
                 stay  -> next cheaper place to stay
                 route -> next cheaper way to travel
                 food  -> standard -> budget meals
                 days  -> drop the priciest paid activity (each day's first, top pick is kept)
  3. LOG       records every trade-off with the exact saving, so judges can see the negotiation.

Choices the traveller tapped are "locked" and never swapped. No AI or network is needed.
All amounts are INR estimates unless the option came from live prices.
"""
from __future__ import annotations

import copy
from typing import Any

# Food per person per day (INR, estimate). Street food / dhaba ... sit-down restaurants.
FOOD_TIERS = {"budget": 600, "standard": 1000, "comfort": 1600}
FOOD_LABELS = {"budget": "budget meals", "standard": "standard meals", "comfort": "comfort meals"}


def _num(value) -> float | None:
    try:
        return None if value is None or value == "" else float(value)
    except (TypeError, ValueError):
        return None


def _inr(amount: float) -> str:
    return f"₹{round(amount):,}"


# ---------------------------------------------------------------------------
# Candidates: estimated options from Transport & Stay + optional live prices
# ---------------------------------------------------------------------------
def transport_candidates(state: dict) -> list[dict]:
    out = []
    flights = ((state.get("live_prices") or {}).get("flights") or {}).get("options") or []
    for i, o in enumerate((state.get("transport") or {}).get("options") or []):
        cost = _num(o.get("estimated_cost"))
        if flights and "flight" in str(o.get("mode", "")).lower():
            continue  # real Google Flights prices replace the sample flight estimate
        if cost is not None:
            out.append({"ref": f"est:{i}", "label": o.get("mode") or "Transport", "cost": cost, "source": "estimate",
                        "preferred": bool(o.get("preference_match"))})
    for i, o in enumerate(flights):
        cost = _num(o.get("total_price"))
        if cost is not None:
            out.append({"ref": f"live:{i}", "label": f"{o.get('airline') or 'Flight'} flight", "cost": cost,
                        "source": "live", "preferred": False})
    return out


def stay_candidates(state: dict) -> list[dict]:
    out = []
    for i, o in enumerate((state.get("stay") or {}).get("options") or []):
        cost = _num(o.get("estimated_total"))
        if cost is not None:
            label = o.get("name") or "Stay"
            if o.get("category"):
                label += f" ({o['category']})"
            out.append({"ref": f"est:{i}", "label": label, "cost": cost, "source": "estimate"})
    hotels = ((state.get("live_prices") or {}).get("hotels") or {}).get("options") or []
    for i, o in enumerate(hotels):
        cost = _num(o.get("total_price"))
        if cost is not None:
            out.append({"ref": f"live:{i}", "label": o.get("name") or "Hotel", "cost": cost, "source": "live"})
    return out


def _default_transport(cands: list[dict]) -> dict | None:
    """What a sensible planner picks before money is tight: the traveller's preference, else train, else cheapest."""
    if not cands:
        return None
    for test in (lambda c: c["preferred"], lambda c: c["source"] == "estimate" and "train" in c["label"].lower()):
        hits = [c for c in cands if test(c)]
        if hits:
            return min(hits, key=lambda c: c["cost"])
    return min(cands, key=lambda c: c["cost"])


def _default_stay(cands: list[dict]) -> dict | None:
    """A mid-priced (median) stay: comfortable but not the most expensive."""
    if not cands:
        return None
    ordered = sorted(cands, key=lambda c: c["cost"])
    return ordered[(len(ordered) - 1) // 2]


def _pick(cands: list[dict], selection: dict | None, default) -> tuple[dict | None, bool]:
    """Returns (picked candidate, locked). Earlier rebalancer swaps are re-decided from the default."""
    selection = selection or {}
    if selection.get("by") == "rebalancer" and not selection.get("locked"):
        return default(cands), False
    ref = selection.get("ref")
    hit = next((c for c in cands if c["ref"] == ref), None)
    if hit:
        return hit, bool(selection.get("locked"))
    return default(cands), False


def _next_cheaper(cands: list[dict], current: dict | None) -> dict | None:
    if current is None:
        return None
    cheaper = [c for c in cands if c["cost"] < current["cost"] - 0.5]
    return max(cheaper, key=lambda c: c["cost"]) if cheaper else None  # smallest step down


# ---------------------------------------------------------------------------
# Sightseeing trims
# ---------------------------------------------------------------------------
def _trim_candidates(sight: dict) -> list[tuple[int, int, float]]:
    """(day_index, activity_index, saving) for paid activities that are not the day's first, top pick."""
    out = []
    for di, day in enumerate(sight.get("daily_itinerary") or []):
        for ai, act in enumerate(day.get("activities") or []):
            entry = _num(act.get("estimated_entry_cost")) or 0
            if ai == 0 or entry <= 0:
                continue
            saving = entry + (_num(act.get("estimated_local_transport_cost")) or 0)
            out.append((di, ai, saving))
    return sorted(out, key=lambda t: -t[2])


def _drop_activity(sight: dict, di: int, ai: int) -> tuple[str, float]:
    day = sight["daily_itinerary"][di]
    act = day["activities"].pop(ai)
    saving = (_num(act.get("estimated_entry_cost")) or 0) + (_num(act.get("estimated_local_transport_cost")) or 0)
    day["daily_estimated_cost"] = round(max(0.0, (_num(day.get("daily_estimated_cost")) or 0) - saving), 2)
    day.setdefault("alternatives", [])
    note = f"{act.get('name')} (dropped to save {_inr(saving)})"
    day["alternatives"] = [note] + [a for a in day["alternatives"] if a != note]
    sight["total_estimated_cost"] = round(max(0.0, (_num(sight.get("total_estimated_cost")) or 0) - saving), 2)
    return act.get("name") or "an activity", saving


# ---------------------------------------------------------------------------
# The agent
# ---------------------------------------------------------------------------
def budget_agent(state: dict) -> dict:
    """Audit and (if needed) rebalance. Returns {'ledger', 'adjustments', 'selection', 'sightseeing', 'logs', ...}."""
    state = copy.deepcopy(state or {})
    c = state.get("constraints") or {}
    currency = str(c.get("budget_currency") or "INR").upper()
    budget = _num(c.get("budget_total")) if currency == "INR" else None
    people = max(1, int(_num(c.get("group_size")) or 1))
    days = max(1, int(_num(c.get("duration_days")) or 1))
    selection = state.get("selection") or {}

    t_cands, s_cands = transport_candidates(state), stay_candidates(state)
    transport, t_locked = _pick(t_cands, selection.get("transport"), _default_transport)
    stay, s_locked = _pick(s_cands, selection.get("stay"), _default_stay)
    food_locked = bool(selection.get("food_locked"))
    food_tier = selection.get("food_tier") if food_locked and selection.get("food_tier") in FOOD_TIERS else "standard"
    sight = copy.deepcopy(state.get("sightseeing") or {})
    if (sight.get("status") or "ok") != "ok":
        sight = {}

    def totals() -> dict:
        parts = {
            "transport": transport["cost"] if transport else 0.0,
            "stay": stay["cost"] if stay else 0.0,
            "activities": _num(sight.get("total_estimated_cost")) or 0.0,
            "food": FOOD_TIERS[food_tier] * people * days,
        }
        parts["total"] = round(sum(parts.values()), 2)
        return parts

    logs: list[str] = []
    adjustments: list[dict] = []
    start = totals()
    if budget is None:
        logs.append(f"Audit: estimated trip cost {_inr(start['total'])}. "
                    + ("No budget was given, so nothing was changed." if currency == "INR"
                       else f"Estimates are in INR, so they were not compared with the {currency} budget."))
    else:
        over = start["total"] - budget
        logs.append(f"Audit: {_inr(start['total'])} planned against a {_inr(budget)} budget "
                    + (f"→ over by {_inr(over)}. Rebalancing." if over > 0 else f"→ fits with {_inr(-over)} to spare."))
        trims = _trim_candidates(sight) if sight else []
        safety = 40
        while totals()["total"] > budget and safety:
            safety -= 1
            over_now = totals()["total"] - budget
            step = None
            nxt = None if s_locked else _next_cheaper(s_cands, stay)
            if nxt:
                step = {"category": "stay", "action": "swap", "from": stay["label"], "to": nxt["label"],
                        "saved": round(stay["cost"] - nxt["cost"], 2)}
                stay = nxt
            else:
                nxt = None if t_locked else _next_cheaper(t_cands, transport)
                if nxt:
                    step = {"category": "transport", "action": "swap", "from": transport["label"], "to": nxt["label"],
                            "saved": round(transport["cost"] - nxt["cost"], 2)}
                    transport = nxt
                elif not food_locked and food_tier != "budget":
                    lower = "standard" if food_tier == "comfort" else "budget"
                    saved = (FOOD_TIERS[food_tier] - FOOD_TIERS[lower]) * people * days
                    step = {"category": "food", "action": "downgrade", "from": FOOD_LABELS[food_tier],
                            "to": FOOD_LABELS[lower], "saved": float(saved)}
                    food_tier = lower
                elif trims:
                    di, ai, _ = trims.pop(0)
                    name, saved = _drop_activity(sight, di, ai)
                    trims = _trim_candidates(sight)  # indices moved
                    step = {"category": "activities", "action": "cut", "from": f"Day {di + 1}: {name}",
                            "to": "free time or a free nearby alternative", "saved": round(saved, 2)}
            if not step:
                break
            step["reason"] = f"Plan was {_inr(over_now)} over budget"
            adjustments.append(step)
            verb = {"swap": "Swapped", "downgrade": "Switched", "cut": "Cut"}[step["action"]]
            logs.append(f"{verb} {step['category']}: {step['from']} → {step['to']} (saves {_inr(step['saved'])}).")
        end = totals()
        if end["total"] > budget:
            logs.append(f"Still {_inr(end['total'] - budget)} over after every safe change"
                        + (" (your own picks were kept)" if t_locked or s_locked else "")
                        + ". Consider a bigger budget or fewer days.")
        elif adjustments:
            kept = sum(1 for d in sight.get("daily_itinerary") or [] if d.get("activities"))
            logs.append(f"Rebalanced: now {_inr(end['total'])}, {_inr(budget - end['total'])} buffer left. "
                        f"Top sightseeing pick kept on {kept} day{'s' if kept != 1 else ''}.")
        if t_locked or s_locked:
            kept = [n for n, flag in (("your route", t_locked), ("your stay", s_locked)) if flag]
            logs.append(f"Kept {' and '.join(kept)} as chosen.")

    end = totals()
    lines = [
        {"category": "transport", "label": transport["label"] if transport else "Not chosen yet", "amount": end["transport"],
         "source": transport["source"] if transport else None},
        {"category": "stay", "label": stay["label"] if stay else "Not chosen yet", "amount": end["stay"],
         "source": stay["source"] if stay else None},
        {"category": "activities", "label": "Entry fees and local travel", "amount": end["activities"], "source": "estimate"},
        {"category": "food", "label": f"{FOOD_LABELS[food_tier].capitalize()}, {_inr(FOOD_TIERS[food_tier])} per person per day",
         "amount": end["food"], "source": "estimate"},
    ]
    remaining = round(budget - end["total"], 2) if budget is not None else None
    missing = [name for name, item in (("transport", transport), ("stay", stay)) if item is None]
    for line in lines:
        if line["category"] in missing:
            line["amount"], line["label"] = None, "No price yet"
    if missing:
        logs.append(f"No {' or '.join(missing)} prices were available, so this total is incomplete.")
    status = "no_budget" if budget is None else ("over" if remaining < 0 else "incomplete" if missing else "within")
    ledger = {
        "currency": "INR", "budget": budget, "lines": lines, "total": end["total"], "remaining": remaining,
        "status": status, "missing": missing,
        "travelers": people, "days": days, "food_tier": food_tier,
        "starting_total": start["total"], "saved_by_rebalancer": round(start["total"] - end["total"], 2),
    }
    swapped = {a["category"] for a in adjustments}
    def _sel(item, locked, cat):
        if not item:
            return None
        by = "you" if locked else "rebalancer" if cat in swapped else (selection.get(cat) or {}).get("by") or "default"
        return {"ref": item["ref"], "locked": locked, "by": by}
    new_selection = {
        "transport": _sel(transport, t_locked, "transport"),
        "stay": _sel(stay, s_locked, "stay"),
        "food_tier": food_tier, "food_locked": food_locked,
    }
    return {"status": "ok", "ledger": ledger, "adjustments": adjustments, "selection": new_selection,
            "sightseeing": sight or None, "logs": logs}
