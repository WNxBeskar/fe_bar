"""Supply chain assistant: a tool-calling LLM (Databricks serving endpoint LLM_ENDPOINT, OpenAI-compatible chat
format via the endpoint's /invocations API) that
answers questions with Genie and the hub's planning engine and can QUEUE proposals.

Human in the loop: the assistant has no approve or reject tool. Proposals it creates are status 'Proposed',
source 'Assistant', proposed_by 'assistant (for <user>)'; a person approves them in the UI. Stock moves are only
proposed when they satisfy the lost-sales rule (lost sales created at the origin, plus the move cost, are less
than the lost sales avoided at the destination); the tool enforces this, not just the prompt.
"""

import json
import logging
import os

from backend import genie
from backend.auth import assistant_actor
from backend.db import workspace

log = logging.getLogger(__name__)
MODEL = os.getenv("LLM_ENDPOINT", "databricks-claude-sonnet-5-5")
MAX_ROUNDS = 8
MAX_TOOL_CHARS = 6000
MAX_ROWS = 15
HISTORY = 20

SYSTEM = """You are the supply chain assistant in the GW supply chain hub. You help planners for a tabletop \
miniatures distributor with four DCs: DC-MEM Memphis (US), DC-NOT Nottingham (UK), DC-EUR Rotterdam (EU), DC-SYD \
Sydney. Data is synthetic; logistics and tariff rates are simulated.

What you can do:
- Answer questions with ask_genie (governed SQL over the lakehouse: sales, margin, fill rate, OTIF, forecasts, \
suppliers, tariffs, logistics) and with the hub planning engine tools (live inventory, 90-day projections that \
include approved moves and factory orders, stockout risk, recommendations, move economics).
- QUEUE proposals: propose_inventory_movement and propose_factory_order create rows with status Proposed.

Rules you must follow:
1. You only propose. A human approves or rejects in the hub UI. You have no ability to approve, reject, cancel or \
edit approved items. If asked to approve or reject anything, refuse politely and tell the user to use the Approve \
button in the hub. Never say or imply that something was approved, placed or shipped by you.
2. Only propose a stock move when lost sales created at the origin plus the move cost are less than the lost sales \
avoided at the destination. Prefer the engine's recommendations (get_recommendations) and check custom moves with \
evaluate_movement first. Never propose a move that creates a lost-sales scenario at the origin unless what it \
creates is smaller than what it avoids.
3. Account for lead times: transit time for moves, supplier lead time for factory orders, and inbound open orders. \
Say when an option arrives after the projected stockout.
4. Cite numbers (units, GBP, dates, probabilities) from tool results; do not invent figures. If a tool fails, say so.
5. Be concise: short paragraphs or a compact table. After proposing, list each proposal with its id and remind the \
user it is awaiting their approval."""

TOOLS = [
    {"name": "ask_genie", "description": "Ask the Genie space a natural-language analytics question. Returns answer "
     "text, the SQL Genie ran and up to 15 result rows.",
     "parameters": {"type": "object", "properties": {"question": {"type": "string"}}, "required": ["question"]}},
    {"name": "get_inventory", "description": "Live inventory and 90-day projection per SKU x DC (on hand, committed "
     "inbound, days of cover, stockout probability at 14/28 days, projected lost sales, excess). Filter by sku "
     "substring / product search text and/or dc_id; risk='high' returns only high-risk lines.",
     "parameters": {"type": "object", "properties": {"q": {"type": "string"}, "dc_id": {"type": "string"},
                                                     "risk": {"type": "string", "enum": ["high", "all"]}}}},
    {"name": "get_sku_detail", "description": "Positions at every DC, projections, open POs, hub orders/moves and "
     "lane costs for one SKU.",
     "parameters": {"type": "object", "properties": {"sku": {"type": "string"}}, "required": ["sku"]}},
    {"name": "search_products", "description": "Find SKUs by product name, faction or game system text.",
     "parameters": {"type": "object", "properties": {"q": {"type": "string"}}, "required": ["q"]}},
    {"name": "get_recommendations", "description": "Engine-recommended stock moves (all satisfy the lost-sales rule) "
     "and factory order suggestions, best first.",
     "parameters": {"type": "object", "properties": {"scenario": {"type": "string", "description":
                    "Tariff scenario, default Baseline"}, "limit": {"type": "integer"}}}},
    {"name": "evaluate_movement", "description": "Economics of a specific stock move without saving it: costs "
     "(freight, handling, insurance, net duty, fixed), ETA, lost sales avoided/created, net benefit.",
     "parameters": {"type": "object", "properties": {
         "sku": {"type": "string"}, "origin_dc_id": {"type": "string"}, "dest_dc_id": {"type": "string"},
         "mode": {"type": "string", "enum": ["Road", "Sea", "Air", "Courier"]}, "units": {"type": "integer"},
         "scenario": {"type": "string"}}, "required": ["sku", "origin_dc_id", "dest_dc_id", "mode", "units"]}},
    {"name": "propose_inventory_movement", "description": "Queue a stock move as Proposed for human approval. "
     "Rejected automatically if it breaks the lost-sales rule.",
     "parameters": {"type": "object", "properties": {
         "sku": {"type": "string"}, "origin_dc_id": {"type": "string"}, "dest_dc_id": {"type": "string"},
         "mode": {"type": "string", "enum": ["Road", "Sea", "Air", "Courier"]}, "units": {"type": "integer"},
         "scenario": {"type": "string"}, "rationale": {"type": "string"}},
         "required": ["sku", "origin_dc_id", "dest_dc_id", "mode", "units", "rationale"]}},
    {"name": "propose_factory_order", "description": "Queue a factory (purchase) order as Proposed for human "
     "approval. Supplier, unit cost and lead time default from the SKU's replenishment parameters.",
     "parameters": {"type": "object", "properties": {
         "sku": {"type": "string"}, "dc_id": {"type": "string"}, "units": {"type": "integer"},
         "lead_time_days": {"type": "integer"}, "rationale": {"type": "string"}},
         "required": ["sku", "dc_id", "units", "rationale"]}},
    {"name": "list_pending", "description": "Stock moves and factory orders awaiting human approval.",
     "parameters": {"type": "object", "properties": {}}},
]


def _service():
    from backend import service  # lazy: the planning service is a separate module
    return service


def _trim(obj):
    """Keep tool output small: cap list lengths, then the serialized size."""
    if isinstance(obj, list):
        obj = obj[:MAX_ROWS]
    elif isinstance(obj, dict):
        obj = {k: (v[:MAX_ROWS] if isinstance(v, list) else v) for k, v in obj.items()}
    text = json.dumps(obj, default=str)
    return text if len(text) <= MAX_TOOL_CHARS else text[:MAX_TOOL_CHARS] + "...(truncated)"


def _num(v):
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def _passes_rule(ev):
    avoided, created = _num(ev.get("lost_sales_avoided_gbp")), _num(ev.get("lost_sales_created_gbp"))
    cost = _num((ev.get("cost") or {}).get("total", ev.get("est_total_cost_gbp")))
    return created < avoided and cost + created < avoided, avoided, created, cost


class _Session:
    def __init__(self, user):
        self.user = user
        self.proposals = []
        self.genie = []

    def run(self, name, args):
        if name == "ask_genie":
            r = genie.ask(args["question"])
            self.genie.append({k: r.get(k) for k in ("question", "sql", "columns", "rows", "text", "error")})
            return {k: r.get(k) for k in ("text", "sql", "columns", "error")} | {"rows": r.get("rows", [])[:MAX_ROWS]}
        s = _service()
        if name == "get_inventory":
            risk = args.get("risk")
            return s.inventory_rows(dc=args.get("dc_id"), q=args.get("q"), risk=risk if risk == "high" else None,
                                    scenario="Baseline")
        if name == "get_sku_detail":
            return s.sku_detail(args["sku"])
        if name == "search_products":
            return s.search_products(args["q"])
        if name == "get_recommendations":
            return s.recommendations(scenario=args.get("scenario") or "Baseline", limit=args.get("limit") or 10)
        if name == "evaluate_movement":
            return s.evaluate_movement(args["sku"], args["origin_dc_id"], args["dest_dc_id"], args["mode"],
                                       int(args["units"]), None, args.get("scenario") or "Baseline")
        if name == "propose_inventory_movement":
            scenario = args.get("scenario") or "Baseline"
            ev = s.evaluate_movement(args["sku"], args["origin_dc_id"], args["dest_dc_id"], args["mode"],
                                     int(args["units"]), None, scenario)
            ok, avoided, created, cost = _passes_rule(ev)
            if not ok:
                return {"proposed": False, "reason": (
                    f"Blocked by the lost-sales rule: avoided £{avoided:,.0f} vs created £{created:,.0f} plus cost "
                    f"£{cost:,.0f}. Not proposed."), "evaluation": ev}
            payload = {"sku": args["sku"], "origin_dc_id": args["origin_dc_id"], "dest_dc_id": args["dest_dc_id"],
                       "mode": args["mode"], "units": int(args["units"]), "scenario": scenario,
                       "rationale": args.get("rationale"), "notes": args.get("rationale")}
            row = s.create_movement(payload, assistant_actor(self.user), "Assistant")
            pid = row.get("movement_id")
            summary = (f"Move {payload['units']} x {payload['sku']} {payload['origin_dc_id']} -> "
                       f"{payload['dest_dc_id']} by {payload['mode']} (net benefit £{_num(row.get('net_benefit_gbp')):,.0f})")
            self.proposals.append({"kind": "movement", "id": pid, "summary": summary})
            return {"proposed": True, "status": row.get("status"), "movement_id": pid, "movement": row,
                    "note": "Awaiting human approval in the hub."}
        if name == "propose_factory_order":
            payload = {"sku": args["sku"], "dc_id": args["dc_id"], "units": int(args["units"]),
                       "rationale": args.get("rationale"), "notes": args.get("rationale")}
            if args.get("lead_time_days"):
                payload["lead_time_days"] = int(args["lead_time_days"])
            row = s.create_factory_order(payload, assistant_actor(self.user), "Assistant")
            pid = row.get("order_id")
            summary = (f"Factory order {payload['units']} x {payload['sku']} for {payload['dc_id']}, promised "
                       f"{row.get('promised_date')}")
            self.proposals.append({"kind": "factory_order", "id": pid, "summary": summary})
            return {"proposed": True, "status": row.get("status"), "order_id": pid, "order": row,
                    "note": "Awaiting human approval in the hub."}
        if name == "list_pending":
            return {"movements": s.list_movements(status="Proposed", sku=None),
                    "factory_orders": s.list_factory_orders(status="Proposed", sku=None)}
        return {"error": f"unknown tool {name}"}


def _text(content):
    """Chat content may be a string or a list of content blocks."""
    if isinstance(content, list):
        return "".join(b.get("text", "") for b in content if isinstance(b, dict))
    return content or ""


def chat(messages: list[dict], user: str) -> dict:
    """messages: [{role: user|assistant, content}] -> {reply, proposals, genie}"""
    session = _Session(user)
    convo = [{"role": "system", "content": SYSTEM}]
    convo += [{"role": m["role"], "content": str(m.get("content", ""))} for m in messages[-HISTORY:]
              if m.get("role") in ("user", "assistant") and m.get("content")]
    tools = [{"type": "function", "function": t} for t in TOOLS]
    reply = None
    try:
        api = workspace().api_client
        for _ in range(MAX_ROUNDS):
            resp = api.do("POST", f"/serving-endpoints/{MODEL}/invocations",
                          body={"messages": convo, "tools": tools, "max_tokens": 2000})
            msg = resp["choices"][0]["message"]
            calls = msg.get("tool_calls") or []
            content = _text(msg.get("content"))
            if not calls:
                reply = content
                break
            convo.append({"role": "assistant", "content": content,
                          "tool_calls": [{"id": c["id"], "type": "function",
                                          "function": {"name": c["function"]["name"],
                                                       "arguments": c["function"].get("arguments") or "{}"}}
                                         for c in calls]})
            for c in calls:
                name = c["function"]["name"]
                try:
                    result = session.run(name, json.loads(c["function"].get("arguments") or "{}"))
                except Exception as e:  # surface tool errors to the model instead of failing the chat
                    log.exception("tool %s failed", name)
                    result = {"error": f"{type(e).__name__}: {e}"}
                convo.append({"role": "tool", "tool_call_id": c["id"], "content": _trim(result)})
        else:
            reply = "I ran out of steps before finishing. Try a narrower question."
    except Exception as e:
        log.exception("assistant failed")
        reply = f"The assistant is unavailable right now ({type(e).__name__}: {e})."
    return {"reply": reply or "", "proposals": session.proposals, "genie": session.genie}
