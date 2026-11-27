"""Follow-up tweaks for an existing plan ("Cut 3,000", "Make day 2 slower", "Add a day", ...).

Rule-based on purpose: instant, free, and predictable in a live demo. Each tweak edits the shared
TripState and reports which agents must re-run, so only the affected agents re-optimise:

  budget changes ............ Budget & Rebalancer only
  "make day 2 slower" ....... trims that day here, then Budget only
  cheaper stay / route, food  Budget only (the new pick is locked in)
  pace, interests ........... Sightseeing + Budget
  days, travellers .......... Transport & Stay + Sightseeing + Budget
"""
from __future__ import annotations

import copy
import re

from agents.budget import stay_candidates, transport_candidates
from agents.sightseeing import map_interest

AGENT_ORDER = ["transport", "sightseeing", "weather", "budget"]
AGENT_NAMES = {"transport": "Transport & Stay", "sightseeing": "Sightseeing & Route", "weather": "Weather", "budget": "Budget & Rebalancer"}
WORD_NUMBERS = {"one": 1, "a": 1, "an": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
                "eight": 8, "nine": 9, "ten": 10}
PACES = ["relaxed", "balanced", "packed"]
# A money amount: "3,000", "₹3k", "1.5 lakh". Never a count of days, nights or people.
AMOUNT = (r"(?:₹|rs\.?|inr)?\s*(\d[\d,]*(?:\.\d+)?)\s*(k|thousand|lakh|lac|l)?\b"
          r"(?!\s*(?:days?|nights?|people|persons?|travell?ers?|adults?|friends|stops?))")


def _amount(number: str, unit: str | None) -> float:
    value = float(number.replace(",", ""))
    unit = (unit or "").lower()
    if unit in ("k", "thousand"):
        value *= 1000
    elif unit in ("lakh", "lac", "l"):
        value *= 100000
    return value


def _inr(v: float) -> str:
    return f"₹{round(v):,}"


def _count(token: str) -> int | None:
    token = token.lower()
    return int(token) if token.isdigit() else WORD_NUMBERS.get(token)


def revise_plan(state: dict, message: str) -> dict:
    """Returns {'understood', 'changes', 'rerun', 'reply', 'trip_state'}."""
    state = copy.deepcopy(state or {})
    c = state.setdefault("constraints", {})
    sel = state.setdefault("selection", {})
    text = " " + (message or "").lower().strip() + " "
    # A message about a different destination is a new trip, not a tweak of this one.
    current = str(c.get("destination") or "").lower().strip()
    m = re.search(r"\b(?:trip|travel|go|going|fly|visit|vacation|holiday|plan|getaway|weekend)\b[^.]{0,40}?\b(?:to|in)\s+"
                  r"([a-z][a-z .'-]{1,30}?)(?=\s*(?:,|\.|!|\bfor\b|\bfrom\b|\bwith\b|\bon\b|\bnext\b|\bthis\b|$))", text) \
        or re.search(r"\bvisit\s+([a-z][a-z .'-]{1,30}?)(?=\s*(?:,|\.|\bfor\b|\bfrom\b|\bwith\b|$))", text)
    if m and current:
        place = m.group(1).strip()
        if place and place not in current and current not in place and place not in ("a", "the", "budget"):
            return {"understood": False, "new_trip": True, "changes": [], "rerun": [], "reply": "",
                    "problems": [], "trip_state": state}
    changes: list[str] = []
    rerun: set[str] = set()
    problems: list[str] = []

    # ---- budget -------------------------------------------------------------
    budget = c.get("budget_total")
    cut = re.search(r"\b(cut|reduce|lower|trim|decrease|drop|save)\b[^\d₹]{0,25}" + AMOUNT, text)
    inc = re.search(r"\b(increase|raise|add|extend|top up)\b[^\d₹]{0,25}" + AMOUNT, text) if "budget" in text else None
    put = re.search(r"\bbudget\b[^\d₹]{0,25}" + AMOUNT, text) or re.search(AMOUNT + r"\s*budget\b", text)
    if cut and _amount(cut.group(2), cut.group(3)) >= 100:
        amt = _amount(cut.group(2), cut.group(3))
        if budget:
            new = max(0.0, float(budget) - amt)
            changes.append(f"budget {_inr(budget)} → {_inr(new)}")
            c["budget_total"], c["budget_currency"] = new, c.get("budget_currency") or "INR"
            rerun.add("budget")
        else:
            problems.append("There is no budget to cut yet. Say, for example, “budget 20000”.")
    elif inc and budget and _amount(inc.group(2), inc.group(3)) >= 100:
        new = float(budget) + _amount(inc.group(2), inc.group(3))
        changes.append(f"budget {_inr(budget)} → {_inr(new)}")
        c["budget_total"] = new
        rerun.add("budget")
    elif put and _amount(put.group(1), put.group(2)) >= 500:
        new = _amount(put.group(1), put.group(2))
        changes.append(f"budget {(_inr(budget) + ' → ') if budget else 'set to '}{_inr(new)}")
        c["budget_total"], c["budget_currency"] = new, "INR"
        rerun.add("budget")

    # ---- make day N slower (trim that day only) ------------------------------
    m = re.search(r"\bday\s*(\d+)\b[^.]{0,30}\b(slow|slower|lighter|relax|relaxed|easier|easy|less packed|fewer)", text) or \
        re.search(r"\b(slow|slower|lighter|relax|relaxed|easier|ease|less packed|fewer)\b[^.]{0,20}\bday\s*(\d+)\b", text)
    if m:
        day_no = int(m.group(1) if m.group(1).isdigit() else m.group(2))
        sight = state.get("sightseeing") or {}
        days = sight.get("daily_itinerary") or []
        if 1 <= day_no <= len(days):
            day = days[day_no - 1]
            acts = day.get("activities") or []
            if len(acts) > 1:
                act = acts.pop()  # the last, lowest-priority stop of the day
                saving = (act.get("estimated_entry_cost") or 0) + (act.get("estimated_local_transport_cost") or 0)
                day["daily_estimated_cost"] = round(max(0.0, (day.get("daily_estimated_cost") or 0) - saving), 2)
                day["alternatives"] = [f"{act.get('name')} (moved out to slow the day down)"] + (day.get("alternatives") or [])
                sight["total_estimated_cost"] = round(max(0.0, (sight.get("total_estimated_cost") or 0) - saving), 2)
                changes.append(f"day {day_no}: dropped {act.get('name')} for a slower day")
                rerun.add("budget")
            else:
                problems.append(f"Day {day_no} already has just one stop.")
        else:
            problems.append(f"There is no day {day_no} in this plan.")

    # ---- whole-trip pace -----------------------------------------------------
    elif re.search(r"\b(slower|more relaxed|relaxed pace|slow pace|take it easy|less packed|fewer activities)\b", text):
        old = c.get("pace") or "balanced"
        new = PACES[max(0, PACES.index(old) - 1)] if old in PACES else "relaxed"
        if new != old:
            c["pace"] = new
            changes.append(f"pace {old} → {new}")
            rerun.update({"sightseeing", "budget"})
    elif re.search(r"\b(faster|packed|more activities|busier|fit more|see more)\b", text):
        old = c.get("pace") or "balanced"
        new = PACES[min(2, PACES.index(old) + 1)] if old in PACES else "packed"
        if new != old:
            c["pace"] = new
            changes.append(f"pace {old} → {new}")
            rerun.update({"sightseeing", "budget"})

    # ---- trip length ---------------------------------------------------------
    days_now = int(c.get("duration_days") or 1)
    new_days = None
    if re.search(r"\b(add|one more|extra|another)\s+(a\s+)?day\b", text):
        new_days = days_now + 1
    elif re.search(r"\b(remove|drop|cut|one less|one fewer)\s+(a\s+|one\s+)?day\b|\bshorter\b", text):
        new_days = days_now - 1
    else:
        m = re.search(r"\b(?:make it|for|change to|only|reduce to|cut to|down to|shorten to|extend to|increase to)\s+(\d+|one|two|three|four|five|six|seven|eight|nine|ten)\s+days?\b", text) or \
            re.search(r"^\s*(\d+)\s+days?\s*$", text)
        if m:
            new_days = _count(m.group(1))
    if new_days is not None:
        new_days = max(1, min(30, new_days))
        if new_days == days_now:
            problems.append(f"The trip is already {days_now} day{'s' if days_now != 1 else ''}.")
        else:
            c["duration_days"] = new_days
            if c.get("start_date"):
                from datetime import date, timedelta
                c["end_date"] = (date.fromisoformat(str(c["start_date"])) + timedelta(days=new_days - 1)).isoformat()
            changes.append(f"trip length {days_now} → {new_days} days")
            rerun.update({"transport", "sightseeing", "budget"})

    # ---- travellers ----------------------------------------------------------
    people_now = int(c.get("group_size") or 1)
    new_people = None
    if re.search(r"\b(add|one more|another|extra)\s+(person|traveller|traveler|friend|adult)\b", text):
        new_people = people_now + 1
    elif re.search(r"\b(one less|one fewer|remove a|minus one)\s+(person|traveller|traveler|friend)\b", text):
        new_people = people_now - 1
    else:
        m = re.search(r"\b(?:we are|we're|now|for|make it)\s+(\d+|two|three|four|five|six|seven|eight|nine|ten)\s+(?:people|persons|travell?ers|adults|friends|of us)\b", text)
        if m:
            new_people = _count(m.group(1))
    if new_people is not None:
        new_people = max(1, min(30, new_people))
        if new_people != people_now:
            c["group_size"] = new_people
            changes.append(f"travellers {people_now} → {new_people}")
            rerun.update({"transport", "sightseeing", "budget"})

    # ---- choose a cheaper stay / a specific way to travel ---------------------
    if re.search(r"\b(cheaper|budget|cheapest)\s+(hotel|stay|room|place|accommodation)\b|\bhostel\b", text):
        cands = sorted(stay_candidates(state), key=lambda x: x["cost"])
        if "hostel" in text:
            cands = [x for x in cands if "hostel" in x["label"].lower()] or cands
        current = next((x for x in cands if x["ref"] == (sel.get("stay") or {}).get("ref")), None)
        pick = cands[0] if ("cheapest" in text or "hostel" in text or not current) else \
            max([x for x in cands if x["cost"] < current["cost"]] or [current], key=lambda x: x["cost"])
        if not cands:
            problems.append("There are no places to stay to choose from yet.")
        elif pick and (not current or pick["ref"] != current["ref"]):
            sel["stay"] = {"ref": pick["ref"], "locked": True}
            changes.append(f"stay → {pick['label']}")
            rerun.add("budget")
        else:
            problems.append(f"{current['label']} is already the cheapest stay found.")
    for mode in ("train", "bus", "flight", "car"):
        if re.search(rf"\b(by|take( the)?|go by|switch to|prefer)\s+(a\s+)?{mode}\b", text):
            cands = [x for x in transport_candidates(state) if mode in x["label"].lower()]
            if cands:
                pick = min(cands, key=lambda x: x["cost"])
                sel["transport"] = {"ref": pick["ref"], "locked": True}
                changes.append(f"travel by {pick['label']}")
                rerun.add("budget")
            else:
                problems.append(f"No {mode} option is available for this route.")
            break
    if re.search(r"\bcheaper\s+(transport|travel|route|ticket|way)\b", text):
        cands = sorted(transport_candidates(state), key=lambda x: x["cost"])
        if cands:
            sel["transport"] = {"ref": cands[0]["ref"], "locked": True}
            changes.append(f"travel by {cands[0]['label']} (cheapest)")
            rerun.add("budget")

    # ---- food ---------------------------------------------------------------
    if re.search(r"\b(cheap|cheaper|budget|street)\s+(food|meals|eating)\b", text):
        sel["food_tier"], sel["food_locked"] = "budget", True
        changes.append("food → budget meals")
        rerun.add("budget")
    elif re.search(r"\b(better|nicer|comfort|fancy|good)\s+(food|meals|restaurants)\b", text):
        sel["food_tier"], sel["food_locked"] = "comfort", True
        changes.append("food → comfort meals")
        rerun.add("budget")

    # ---- interests ------------------------------------------------------------
    interests = list(c.get("interests") or [])
    for verb, add in (("add|include|more|also", True), ("skip|no|remove|less|without", False)):
        for m in re.finditer(rf"\b(?:{verb})\s+([a-z ]{{3,20}}?)(?=[,.!]| and |\s*$)", text):
            cat = map_interest(m.group(1))
            if not cat or "day" in m.group(1):
                continue
            label = m.group(1).strip()
            if add and cat not in [map_interest(i) for i in interests]:
                interests.append(label)
                changes.append(f"added {label}")
                rerun.update({"sightseeing", "budget"})
            elif add:
                problems.append(f"{label.capitalize()} is already part of the plan.")
            else:
                kept = [i for i in interests if map_interest(i) != cat]
                if len(kept) != len(interests):
                    interests = kept
                    changes.append(f"removed {label}")
                    rerun.update({"sightseeing", "budget"})
                else:
                    problems.append(f"{label.capitalize()} wasn't in the plan anyway.")
    c["interests"] = interests

    if "sightseeing" in rerun:
        rerun.add("weather")  # a new day plan needs a fresh rain check
    ordered = [a for a in AGENT_ORDER if a in rerun]
    if changes:
        reply = "Done: " + "; ".join(changes) + ". Re-running " + ", ".join(AGENT_NAMES[a] for a in ordered) + " only."
        if problems:
            reply += " " + " ".join(problems)
        logs = list(state.get("agent_logs") or [])
        logs.append({"agent": "coordinator", "status": "complete",
                     "message": f"Follow-up “{message.strip()}”: {', '.join(changes)}. Re-running {', '.join(AGENT_NAMES[a] for a in ordered)}."})
        state["agent_logs"] = logs
    else:
        reply = " ".join(problems) if problems else ""
    return {"understood": bool(changes), "new_trip": False, "changes": changes, "rerun": ordered, "reply": reply,
            "problems": problems, "trip_state": state}
