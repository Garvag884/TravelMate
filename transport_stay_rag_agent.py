import json
import math
import os
import re
from typing import Any, Dict, List, Literal, Optional, Tuple
from pydantic import BaseModel, Field


# =====================================================================
# 1. PYDANTIC SCHEMAS (TripState & Sub-Models)
# =====================================================================
class TripConstraints(BaseModel):
    origin: str = "Bengaluru"
    destination: str = "Goa"
    days: int = Field(default=3, ge=1)
    budget_cap_inr: int = Field(default=15000, ge=1000)
    travel_vibe: str = "relaxed"
    group_size: int = Field(default=2, ge=1)
    pace: Literal["slow", "moderate", "fast"] = "moderate"
    round_trip: bool = True


class TransportOption(BaseModel):
    chunk_id: str
    mode: Literal["train", "flight", "bus", "cab"]
    name: str
    tier: Literal["budget", "mid", "comfort"]
    duration_hours: float
    cost_per_person_inr: int
    total_cost_inr: int
    evidence_snippet: str


class StayOption(BaseModel):
    chunk_id: str
    name: str
    tier: Literal["budget", "mid", "comfort"]
    nightly_rate_inr: int
    nights: int
    total_cost_inr: int
    area_or_vibe: str
    evidence_snippet: str


class BudgetLedger(BaseModel):
    budget_cap_inr: int = 0
    transport_cost_inr: int = 0
    stay_cost_inr: int = 0
    activities_food_cost_inr: int = 0
    total_spent_inr: int = 0
    remaining_buffer_inr: int = 0


class TripState(BaseModel):
    constraints: TripConstraints
    transport: Optional[TransportOption] = None
    transport_alternatives: List[TransportOption] = Field(default_factory=list)
    stay: Optional[StayOption] = None
    stay_alternatives: List[StayOption] = Field(default_factory=list)
    days: List[Dict[str, Any]] = Field(default_factory=list)
    budget_ledger: BudgetLedger = Field(default_factory=BudgetLedger)
    agent_logs: List[str] = Field(default_factory=list)


# =====================================================================
# 2. EMBEDDED RAG KNOWLEDGE BASE (Transport & Stay Chunks)
# =====================================================================
TRAVEL_KB: Dict[str, List[Dict[str, Any]]] = {
    "transport": [
        {
            "chunk_id": "TR-BLR-GOA-01",
            "origin": "Bengaluru",
            "destination": "Goa",
            "mode": "bus",
            "name": "VRL / Seabird AC Sleeper Overnight Bus",
            "tier": "budget",
            "duration_hours": 11.5,
            "one_way_fare_inr": 1100,
            "description": "Overnight AC sleeper bus from Bengaluru Majestic/Indiranagar to Panjim and Mapusa. Reliable budget option saving a hotel night.",
        },
        {
            "chunk_id": "TR-BLR-GOA-02",
            "origin": "Bengaluru",
            "destination": "Goa",
            "mode": "train",
            "name": "Vasco Da Gama Express (3AC)",
            "tier": "mid",
            "duration_hours": 14.0,
            "one_way_fare_inr": 1450,
            "description": "Scenic rail route via Dudhsagar corridor in 3-tier AC coach. Comfortable group travel with luggage space and predictable fares.",
        },
        {
            "chunk_id": "TR-BLR-GOA-03",
            "origin": "Bengaluru",
            "destination": "Goa",
            "mode": "flight",
            "name": "IndiGo / Akasa Direct Flight (BLR-GOI/GOX)",
            "tier": "comfort",
            "duration_hours": 1.3,
            "one_way_fare_inr": 3600,
            "description": "Fast 80-minute nonstop flight from Kempegowda International Airport to Goa Mopa/Dabolim. Best for short weekend trips.",
        },
        {
            "chunk_id": "TR-BLR-COORG-01",
            "origin": "Bengaluru",
            "destination": "Coorg",
            "mode": "bus",
            "name": "KSRTC Airavat Club Class Bus",
            "tier": "budget",
            "duration_hours": 6.0,
            "one_way_fare_inr": 750,
            "description": "Direct Volvo AC seater bus from Bengaluru Satellite Bus Stand to Madikeri with frequent morning and night departures.",
        },
        {
            "chunk_id": "TR-BLR-COORG-02",
            "origin": "Bengaluru",
            "destination": "Coorg",
            "mode": "cab",
            "name": "Private Sedan Outstation Cab (Round-trip Package)",
            "tier": "comfort",
            "duration_hours": 5.5,
            "one_way_fare_inr": 2600,
            "description": "Door-to-door private cab via Mysuru Expressway, ideal for families or groups exploring plantation homestays.",
        },
        {
            "chunk_id": "TR-DEL-JAI-01",
            "origin": "Delhi",
            "destination": "Jaipur",
            "mode": "train",
            "name": "Ajmer Shatabdi / Double Decker AC Chair Car",
            "tier": "mid",
            "duration_hours": 4.5,
            "one_way_fare_inr": 950,
            "description": "Fast morning intercity train from New Delhi to Jaipur Junction with onboard meals and high punctuality.",
        },
        {
            "chunk_id": "TR-DEL-JAI-02",
            "origin": "Delhi",
            "destination": "Jaipur",
            "mode": "bus",
            "name": "RSRTC Volvo AC Seater",
            "tier": "budget",
            "duration_hours": 5.5,
            "one_way_fare_inr": 650,
            "description": "Frequent highway Volvo coach via NH48 from Bikaner House / Kashmere Gate to Sindhi Camp Jaipur.",
        },
    ],
    "stay": [
        {
            "chunk_id": "ST-GOA-01",
            "city": "Goa",
            "name": "Zostel / Backpacker Hostel Anjuna",
            "tier": "budget",
            "nightly_rate_inr": 1100,
            "area_or_vibe": "Anjuna - social, backpacker, beachside",
            "description": "Clean AC dorms and compact private pods near Anjuna Flea Market with rooftop cafe and high-speed Wi-Fi.",
        },
        {
            "chunk_id": "ST-GOA-02",
            "city": "Goa",
            "name": "Casa Candolim Boutique Stay",
            "tier": "mid",
            "nightly_rate_inr": 2800,
            "area_or_vibe": "Candolim - relaxed, walkable cafes, calm beach",
            "description": "Portuguese-style boutique guesthouse 6 minutes walk from Candolim beach with pool access and breakfast included.",
        },
        {
            "chunk_id": "ST-GOA-03",
            "city": "Goa",
            "name": "Palolem Beachfront Cottages",
            "tier": "comfort",
            "nightly_rate_inr": 5200,
            "area_or_vibe": "South Goa Palolem - scenic, quiet, luxury nature",
            "description": "Wooden sea-facing cottages right on Palolem crescent bay, ideal for slow scenic mornings and sunset dining.",
        },
        {
            "chunk_id": "ST-COORG-01",
            "city": "Coorg",
            "name": "Madikeri Hillview Homestay",
            "tier": "budget",
            "nightly_rate_inr": 1500,
            "area_or_vibe": "Madikeri - cozy, local Kodava hospitality",
            "description": "Family-run homestay overlooking misty valleys near Raja's Seat with homemade Coorgi breakfast.",
        },
        {
            "chunk_id": "ST-COORG-02",
            "city": "Coorg",
            "name": "Silver Oak Coffee Estate Villa",
            "tier": "mid",
            "nightly_rate_inr": 3200,
            "area_or_vibe": "Pollibetta - serene coffee plantation, nature",
            "description": "Private plantation cottage surrounded by pepper vines and Arabica coffee estates with guided estate walk.",
        },
        {
            "chunk_id": "ST-JAI-01",
            "city": "Jaipur",
            "name": "Moustache Heritage Hostel Jaipur",
            "tier": "budget",
            "nightly_rate_inr": 1000,
            "area_or_vibe": "MI Road - central, heritage rooftop, social",
            "description": "Rajasthani haveli-style hostel near Pink City bazaars with rooftop fort views and stepwell lounge.",
        },
        {
            "chunk_id": "ST-JAI-02",
            "city": "Jaipur",
            "name": "Pearl Palace Heritage Boutique Hotel",
            "tier": "mid",
            "nightly_rate_inr": 2600,
            "area_or_vibe": "Hari Kishan Somani Marg - cultural, artful, boutique",
            "description": "Award-winning heritage boutique hotel featuring hand-carved Jharokha rooms and Peacock Rooftop Restaurant.",
        },
    ],
}


# =====================================================================
# 3. HYBRID METADATA + TF-IDF RAG RETRIEVER
# =====================================================================
def _tokenize(text: str) -> List[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


class LocalHybridRAGRetriever:
    def __init__(self, kb: Optional[Dict[str, List[Dict[str, Any]]]] = None):
        self.kb = kb or TRAVEL_KB

    def _score_doc(self, query_tokens: List[str], doc_text: str) -> float:
        doc_tokens = _tokenize(doc_text)
        if not doc_tokens or not query_tokens:
            return 0.0
        freq: Dict[str, int] = {}
        for t in doc_tokens:
            freq[t] = freq.get(t, 0) + 1
        score = 0.0
        for qt in set(query_tokens):
            if qt in freq:
                score += 1.0 + math.log(1 + freq[qt])
        return score / math.sqrt(len(doc_tokens))

    def retrieve_transport(
        self, origin: str, destination: str, query_text: str, top_k: int = 5
    ) -> List[Dict[str, Any]]:
        all_items = self.kb.get("transport", [])
        matched = [
            item
            for item in all_items
            if item["origin"].strip().lower() == origin.strip().lower()
            and item["destination"].strip().lower() == destination.strip().lower()
        ]
        if not matched:
            matched = [
                item
                for item in all_items
                if item["destination"].strip().lower() == destination.strip().lower()
            ]
        if not matched:
            matched = sorted(all_items, key=lambda x: x["one_way_fare_inr"])[:top_k]

        q_tokens = _tokenize(f"{origin} {destination} {query_text}")
        return sorted(
            matched,
            key=lambda item: self._score_doc(
                q_tokens, f"{item['mode']} {item['name']} {item['tier']} {item['description']}"
            ),
            reverse=True,
        )[:top_k]

    def retrieve_stay(
        self, destination: str, query_text: str, top_k: int = 5
    ) -> List[Dict[str, Any]]:
        all_items = self.kb.get("stay", [])
        matched = [
            item
            for item in all_items
            if item["city"].strip().lower() == destination.strip().lower()
        ]
        if not matched:
            matched = sorted(all_items, key=lambda x: x["nightly_rate_inr"])[:top_k]

        q_tokens = _tokenize(f"{destination} {query_text}")
        return sorted(
            matched,
            key=lambda item: self._score_doc(
                q_tokens, f"{item['name']} {item['tier']} {item['area_or_vibe']} {item['description']}"
            ),
            reverse=True,
        )[:top_k]


# =====================================================================
# 4. TRANSPORT & STAY RAG AGENT (Gemini Flash -> Groq -> Offline Fallback)
# =====================================================================
TIER_RANK = {"budget": 0, "mid": 1, "comfort": 2}


class TransportAndStayRAGAgent:
    def __init__(self, retriever: Optional[LocalHybridRAGRetriever] = None):
        self.retriever = retriever or LocalHybridRAGRetriever()

    def _build_transport_option(
        self, chunk: Dict[str, Any], group_size: int, round_trip: bool
    ) -> TransportOption:
        multiplier = 2 if round_trip else 1
        per_person = int(chunk["one_way_fare_inr"]) * multiplier
        total = per_person * group_size
        trip_label = "round-trip" if round_trip else "one-way"
        return TransportOption(
            chunk_id=chunk["chunk_id"],
            mode=chunk["mode"],
            name=f"{chunk['name']} ({trip_label})",
            tier=chunk["tier"],
            duration_hours=float(chunk["duration_hours"]),
            cost_per_person_inr=per_person,
            total_cost_inr=total,
            evidence_snippet=chunk["description"],
        )

    def _build_stay_option(self, chunk: Dict[str, Any], nights: int) -> StayOption:
        nightly = int(chunk["nightly_rate_inr"])
        total = nightly * nights
        return StayOption(
            chunk_id=chunk["chunk_id"],
            name=chunk["name"],
            tier=chunk["tier"],
            nightly_rate_inr=nightly,
            nights=nights,
            total_cost_inr=total,
            area_or_vibe=chunk["area_or_vibe"],
            evidence_snippet=chunk["description"],
        )

    def _llm_select_chunks(
        self,
        state: TripState,
        transport_chunks: List[Dict[str, Any]],
        stay_chunks: List[Dict[str, Any]],
        target_cap_inr: int,
    ) -> Optional[Tuple[str, str, str]]:
        prompt = (
            "You are the Transport & Stay RAG Agent. Pick ONE transport chunk_id and ONE stay chunk_id "
            "STRICTLY from the retrieved context below that best fit the traveler's vibe and target budget.\n"
            f"Constraints: {state.constraints.model_dump_json()}\n"
            f"Target combined Transport+Stay budget cap (INR): {target_cap_inr}\n"
            f"Retrieved Transport Chunks: {json.dumps(transport_chunks)}\n"
            f"Retrieved Stay Chunks: {json.dumps(stay_chunks)}\n"
            'Return strict JSON: {"transport_chunk_id": "...", "stay_chunk_id": "...", "rationale": "..."}'
        )

        # Primary: Google Gemini Flash
        gemini_key = os.getenv("GEMINI_API_KEY")
        if gemini_key:
            try:
                from google import genai
                client = genai.Client(api_key=gemini_key)
                resp = client.models.generate_content(
                    model="gemini-2.5-flash",
                    contents=prompt,
                    config={"response_mime_type": "application/json"},
                )
                data = json.loads(resp.text)
                return data["transport_chunk_id"], data["stay_chunk_id"], data["rationale"]
            except Exception:
                pass

        # Fallback: Groq Free Tier
        groq_key = os.getenv("GROQ_API_KEY")
        if groq_key:
            try:
                from groq import Groq
                client = Groq(api_key=groq_key)
                resp = client.chat.completions.create(
                    model="llama-3.3-70b-versatile",
                    messages=[{"role": "user", "content": prompt}],
                    response_format={"type": "json_object"},
                )
                data = json.loads(resp.choices[0].message.content)
                return data["transport_chunk_id"], data["stay_chunk_id"], data["rationale"]
            except Exception:
                pass

        return None

    def run(self, state: TripState, force_lower_tier: bool = False) -> TripState:
        c = state.constraints
        nights = max(1, c.days - 1)
        ts_budget_target = int(c.budget_cap_inr * 0.65)

        query = f"{c.travel_vibe} {c.pace} group of {c.group_size} budget {c.budget_cap_inr}"
        raw_transport = self.retriever.retrieve_transport(c.origin, c.destination, query, top_k=5)
        raw_stay = self.retriever.retrieve_stay(c.destination, query, top_k=5)

        transport_opts = [
            self._build_transport_option(ch, c.group_size, c.round_trip) for ch in raw_transport
        ]
        stay_opts = [self._build_stay_option(ch, nights) for ch in raw_stay]

        transport_opts_sorted = sorted(transport_opts, key=lambda x: x.total_cost_inr)
        stay_opts_sorted = sorted(stay_opts, key=lambda x: x.total_cost_inr)

        selected_t = transport_opts_sorted[0]
        selected_s = stay_opts_sorted[0]
        rationale = ""

        if force_lower_tier and state.transport and state.stay:
            current_total = state.transport.total_cost_inr + state.stay.total_cost_inr
            best_pair = None
            for t in transport_opts_sorted:
                for s in stay_opts_sorted:
                    pair_cost = t.total_cost_inr + s.total_cost_inr
                    if pair_cost < current_total:
                        if best_pair is None or pair_cost > (
                            best_pair[0].total_cost_inr + best_pair[1].total_cost_inr
                        ):
                            best_pair = (t, s)
            if best_pair:
                selected_t, selected_s = best_pair
                saved = current_total - (selected_t.total_cost_inr + selected_s.total_cost_inr)
                rationale = (
                    f"Rebalanced to lower retrieved tier [{selected_t.chunk_id} + {selected_s.chunk_id}], "
                    f"saving INR {saved:,}."
                )
            else:
                rationale = "Already at lowest available retrieved transport and stay tier."
        else:
            llm_pick = self._llm_select_chunks(state, raw_transport, raw_stay, ts_budget_target)
            t_map = {t.chunk_id: t for t in transport_opts}
            s_map = {s.chunk_id: s for s in stay_opts}

            if llm_pick and llm_pick[0] in t_map and llm_pick[1] in s_map:
                cand_t = t_map[llm_pick[0]]
                cand_s = s_map[llm_pick[1]]
                if cand_t.total_cost_inr + cand_s.total_cost_inr <= ts_budget_target:
                    selected_t, selected_s, rationale = cand_t, cand_s, llm_pick[2]

            if not rationale:
                feasible_pairs = [
                    (t, s)
                    for t in transport_opts_sorted
                    for s in stay_opts_sorted
                    if (t.total_cost_inr + s.total_cost_inr) <= ts_budget_target
                ]
                if feasible_pairs:
                    selected_t, selected_s = max(
                        feasible_pairs,
                        key=lambda p: (
                            TIER_RANK[p[0].tier] + TIER_RANK[p[1].tier],
                            p[0].total_cost_inr + p[1].total_cost_inr,
                        ),
                    )
                    rationale = (
                        f"Selected best retrieved fit within INR {ts_budget_target:,} T&S target "
                        f"matching '{c.travel_vibe}' vibe."
                    )
                else:
                    selected_t = transport_opts_sorted[0]
                    selected_s = stay_opts_sorted[0]
                    rationale = (
                        f"Tight budget guard: picked cheapest retrieved options "
                        f"({selected_t.chunk_id}, {selected_s.chunk_id})."
                    )

        state.transport = selected_t
        state.transport_alternatives = [t for t in transport_opts if t.chunk_id != selected_t.chunk_id]
        state.stay = selected_s
        state.stay_alternatives = [s for s in stay_opts if s.chunk_id != selected_s.chunk_id]

        state.budget_ledger.budget_cap_inr = c.budget_cap_inr
        state.budget_ledger.transport_cost_inr = selected_t.total_cost_inr
        state.budget_ledger.stay_cost_inr = selected_s.total_cost_inr
        state.budget_ledger.total_spent_inr = (
            selected_t.total_cost_inr
            + selected_s.total_cost_inr
            + state.budget_ledger.activities_food_cost_inr
        )
        state.budget_ledger.remaining_buffer_inr = (
            c.budget_cap_inr - state.budget_ledger.total_spent_inr
        )

        log_msg = (
            f"[Transport & Stay RAG] Picked {selected_t.name} [{selected_t.chunk_id}] "
            f"(INR {selected_t.total_cost_inr:,}) + {selected_s.name} [{selected_s.chunk_id}] "
            f"for {nights} nights (INR {selected_s.total_cost_inr:,}). {rationale}"
        )
        state.agent_logs.append(log_msg)
        return state


# =====================================================================
# 5. FASTAPI ENDPOINT & CLI DEMO RUNNER
# =====================================================================
agent = TransportAndStayRAGAgent()


class PlanRequest(BaseModel):
    constraints: TripConstraints
    force_lower_tier: bool = False


def run_transport_stay(req: PlanRequest) -> TripState:
    state = TripState(constraints=req.constraints)
    return agent.run(state, force_lower_tier=req.force_lower_tier)


try:
    from fastapi import FastAPI

    app = FastAPI(title="TravelMate - Transport & Stay RAG Agent")

    @app.post("/agent/transport-stay", response_model=TripState)
    def api_run_transport_stay(req: PlanRequest):
        return run_transport_stay(req)
except ImportError:
    app = None


if __name__ == "__main__":
    demo_constraints = TripConstraints(
        origin="Bengaluru",
        destination="Goa",
        days=3,
        budget_cap_inr=18000,
        travel_vibe="relaxed",
        group_size=2,
        pace="slow",
        round_trip=True,
    )
    state = TripState(constraints=demo_constraints)
    state = agent.run(state)
    print("=== 1. INITIAL RAG RUN ===")
    print("Transport:", state.transport.model_dump_json(indent=2))
    print("Stay:", state.stay.model_dump_json(indent=2))
    print("Ledger:", state.budget_ledger.model_dump_json(indent=2))
    print("Log:", state.agent_logs[-1])

    state = agent.run(state, force_lower_tier=True)
    print("\n=== 2. AFTER BUDGET REBALANCE DOWNGRADE ===")
    print("Transport:", state.transport.model_dump_json(indent=2))
    print("Stay:", state.stay.model_dump_json(indent=2))
    print("Ledger:", state.budget_ledger.model_dump_json(indent=2))
    print("Log:", state.agent_logs[-1])