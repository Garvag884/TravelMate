"""Tests for agent 4 (Budget & Rebalancer) and follow-up tweaks. No network needed."""
import copy

from agents.budget import FOOD_TIERS, budget_agent
from agents.revise import revise_plan


def make_state(budget=24000, people=4, days=3):
    return {
        "constraints": {"origin": "Bangalore", "destination": "Goa", "duration_days": days, "group_size": people,
                        "budget_total": budget, "budget_currency": "INR", "pace": "balanced", "interests": ["beach"]},
        "transport": {"options": [
            {"mode": "Bus", "estimated_cost": 7000}, {"mode": "Train", "estimated_cost": 9000},
            {"mode": "Flight", "estimated_cost": 30000}]},
        "stay": {"options": [
            {"name": "Hostel A", "category": "Hostel", "estimated_total": 3000},
            {"name": "Guest B", "category": "Guest House", "estimated_total": 7000},
            {"name": "Hotel C", "category": "Hotel", "estimated_total": 14000}]},
        "sightseeing": {"status": "ok", "total_estimated_cost": 4000, "daily_itinerary": [
            {"day": 1, "daily_estimated_cost": 2500, "activities": [
                {"name": "Fort", "estimated_entry_cost": 400, "estimated_local_transport_cost": 100},
                {"name": "Boat trip", "estimated_entry_cost": 1600, "estimated_local_transport_cost": 400}]},
            {"day": 2, "daily_estimated_cost": 1500, "activities": [
                {"name": "Beach", "estimated_entry_cost": 0, "estimated_local_transport_cost": 300},
                {"name": "Market", "estimated_entry_cost": 0, "estimated_local_transport_cost": 200},
                {"name": "Museum", "estimated_entry_cost": 800, "estimated_local_transport_cost": 200}]}]},
    }


def ledger_amounts(result):
    return {line["category"]: line["amount"] for line in result["ledger"]["lines"]}


def test_ledger_has_every_category_and_adds_up():
    r = budget_agent(make_state(budget=100000))
    amounts = ledger_amounts(r)
    assert set(amounts) == {"transport", "stay", "activities", "food"}
    assert amounts["food"] == FOOD_TIERS["standard"] * 4 * 3
    assert r["ledger"]["total"] == sum(amounts.values())
    assert r["ledger"]["remaining"] == 100000 - r["ledger"]["total"]
    assert r["ledger"]["status"] == "within" and r["adjustments"] == []


def test_defaults_are_train_and_mid_priced_stay():
    amounts = ledger_amounts(budget_agent(make_state(budget=100000)))
    assert amounts["transport"] == 9000 and amounts["stay"] == 7000


def test_rebalances_least_painful_first_and_stops_when_it_fits():
    # start: 9000 + 7000 + 4000 + 12000 = 32000, budget 27000 -> over 5000
    r = budget_agent(make_state(budget=27000))
    cats = [a["category"] for a in r["adjustments"]]
    assert cats == ["stay", "transport"]          # guest house -> hostel, then train -> bus
    assert r["ledger"]["status"] == "within"
    assert all(a["saved"] > 0 and a["reason"] for a in r["adjustments"])
    assert r["ledger"]["saved_by_rebalancer"] == 32000 - r["ledger"]["total"]
    assert any("Rebalanced" in line for line in r["logs"])


def test_cuts_paid_activities_last_and_keeps_each_days_top_pick():
    r = budget_agent(make_state(budget=18500))
    cats = [a["category"] for a in r["adjustments"]]
    assert cats.index("food") < cats.index("activities")
    days = r["sightseeing"]["daily_itinerary"]
    assert days[0]["activities"][0]["name"] == "Fort"             # first stop of each day kept
    assert days[1]["activities"][0]["name"] == "Beach"
    assert "Boat trip" not in [a["name"] for a in days[0]["activities"]]
    assert any("dropped" in alt for alt in days[0]["alternatives"])


def test_impossible_budget_is_reported_honestly():
    r = budget_agent(make_state(budget=5000))
    assert r["ledger"]["status"] == "over"
    assert any("Still" in line and "over" in line for line in r["logs"])


def test_locked_choice_is_never_swapped():
    state = make_state(budget=20000)
    state["selection"] = {"stay": {"ref": "est:2", "locked": True}}  # the expensive hotel, chosen by the user
    r = budget_agent(state)
    assert ledger_amounts(r)["stay"] == 14000
    assert all(a["category"] != "stay" for a in r["adjustments"])
    assert any("Kept your stay" in line for line in r["logs"])


def test_live_prices_are_candidates():
    state = make_state(budget=100000)
    state["live_prices"] = {"flights": {"options": [{"airline": "IndiGo", "total_price": 15000}]},
                            "hotels": {"options": [{"name": "Live Inn", "total_price": 5000}]}}
    state["selection"] = {"transport": {"ref": "live:0"}, "stay": {"ref": "live:0"}}
    r = budget_agent(state)
    lines = {l["category"]: l for l in r["ledger"]["lines"]}
    assert lines["transport"]["source"] == "live" and lines["transport"]["amount"] == 15000
    assert lines["stay"]["label"] == "Live Inn"


def test_no_budget_and_foreign_currency_change_nothing():
    s = make_state(budget=None)
    assert budget_agent(s)["ledger"]["status"] == "no_budget"
    s = make_state(budget=500)
    s["constraints"]["budget_currency"] = "USD"
    r = budget_agent(s)
    assert r["ledger"]["status"] == "no_budget" and r["adjustments"] == []


def test_input_state_is_not_modified():
    state = make_state(budget=18500)
    before = copy.deepcopy(state)
    budget_agent(state)
    assert state == before


# ---------------------------------------------------------------- follow-up tweaks
def test_cut_budget_reruns_budget_only():
    r = revise_plan(make_state(), "Cut 3,000")
    assert r["understood"] and r["rerun"] == ["budget"]
    assert r["trip_state"]["constraints"]["budget_total"] == 21000


def test_amount_units():
    assert revise_plan(make_state(), "budget 30k")["trip_state"]["constraints"]["budget_total"] == 30000
    assert revise_plan(make_state(), "set the budget to 1.5 lakh")["trip_state"]["constraints"]["budget_total"] == 150000
    assert revise_plan(make_state(), "increase budget by 2000")["trip_state"]["constraints"]["budget_total"] == 26000


def test_day_counts_are_not_mistaken_for_money():
    r = revise_plan(make_state(), "reduce to 2 days")
    assert r["trip_state"]["constraints"]["budget_total"] == 24000
    assert r["trip_state"]["constraints"]["duration_days"] == 2
    assert r["rerun"] == ["transport", "sightseeing", "weather", "budget"]


def test_make_day_slower_trims_only_that_day():
    r = revise_plan(make_state(), "Make day 2 slower")
    days = r["trip_state"]["sightseeing"]["daily_itinerary"]
    assert [a["name"] for a in days[1]["activities"]] == ["Beach", "Market"]
    assert len(days[0]["activities"]) == 2
    assert r["rerun"] == ["budget"]


def test_pace_people_food_route_and_interests():
    assert revise_plan(make_state(), "slower pace please")["trip_state"]["constraints"]["pace"] == "relaxed"
    assert revise_plan(make_state(), "we are 6 people now")["trip_state"]["constraints"]["group_size"] == 6
    r = revise_plan(make_state(), "go by bus and cheap food")
    sel = r["trip_state"]["selection"]
    assert sel["transport"] == {"ref": "est:0", "locked": True} and sel["food_tier"] == "budget"
    r = revise_plan(make_state(), "add history")
    assert "history" in r["trip_state"]["constraints"]["interests"] and r["rerun"] == ["sightseeing", "weather", "budget"]


def test_no_change_explains_itself():
    r = revise_plan(make_state(), "make it 3 days")
    assert not r["understood"] and "already 3 days" in r["reply"]
    assert revise_plan(make_state(), "hello there")["understood"] is False


def test_missing_prices_make_the_total_incomplete_not_fine():
    state = make_state(budget=100000)
    state["transport"], state["stay"] = {"options": []}, {"options": []}
    r = budget_agent(state)
    assert r["ledger"]["status"] == "incomplete"
    assert {l["category"]: l["amount"] for l in r["ledger"]["lines"]}["transport"] is None
    assert any("incomplete" in line for line in r["logs"])
