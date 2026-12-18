"""End-to-end test of the deployed supply chain hub; writes a readable transcript to evidence/hub/.

Exercises the full decision loop against live Lakebase:
  recommend -> propose -> assistant refuses to approve -> human approves -> projections and recommendations
  recalculate -> factory order placed, lead time edited, approved -> a rule-breaking move is blocked -> clean up.
Standard library only; authenticates with the Databricks CLI token (the caller is the approving human).

  python3 scripts/hub_smoke_test.py [--profile fe-bar]
"""

import argparse
import json
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "evidence" / "hub"
LOG = []


def log(msg=""):
    print(msg)
    LOG.append(msg)


class Hub:
    def __init__(self, profile, app="gw-supply-hub"):
        def cli(*args):
            return json.loads(subprocess.run(["databricks", *args, "--profile", profile, "-o", "json"],
                                             capture_output=True, text=True, check=True, cwd="/tmp").stdout)
        self.token = cli("auth", "token")["access_token"]
        self.url = cli("apps", "get", app)["url"].rstrip("/")

    def call(self, method, path, body=None, expect=(200,)):
        req = urllib.request.Request(self.url + path, method=method, data=json.dumps(body).encode() if body else None,
                                     headers={"Authorization": f"Bearer {self.token}",
                                              "Content-Type": "application/json"})
        t0 = time.time()
        try:
            with urllib.request.urlopen(req, timeout=300) as r:
                status, data = r.status, json.loads(r.read() or b"null")
        except urllib.error.HTTPError as e:
            status, data = e.code, json.loads(e.read() or b"null")
        log(f"  {method} {path} -> {status} ({time.time() - t0:.1f}s)")
        if status not in expect:
            raise RuntimeError(f"{method} {path}: expected {expect}, got {status}: {data}")
        return data


def money(v):
    return f"£{v:,.0f}"


def lost_at(detail, dc):
    return sum(r["projected_lost_sales_gbp_90"] for r in detail["positions"] if r["dc_id"] == dc)


def inbound_at(detail, dc):
    return sum(r["inbound_committed"] for r in detail["positions"] if r["dc_id"] == dc)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--profile", default="fe-bar")
    a = p.parse_args()
    hub = Hub(a.profile)
    log(f"Supply chain hub end-to-end test: {hub.url}")

    log("\n1. Baseline")
    meta = hub.call("GET", "/api/meta")
    ex0 = hub.call("GET", "/api/executive")["kpis"]
    log(f"  as-of {meta['as_of']}; projected lost sales 90d (committed supply) {money(ex0['projected_lost_sales_gbp_90'])}; "
        f"high-risk lines {ex0['lines_high_risk_d28']}; pending approvals {ex0['pending_approvals']}")

    log("\n2. Top recommended stock move (rule: created < avoided and cost + created < avoided)")
    recs = hub.call("GET", "/api/recommendations?limit=5")
    rec = recs["movements"][0]
    log(f"  {rec['sku']} {rec['product_name']}: {rec['units']} units {rec['origin_dc_id']} -> {rec['dest_dc_id']} by "
        f"{rec['mode']}, ETA {rec['eta']} (dest stockout {rec.get('dest_stockout_date')})")
    log(f"  avoided {money(rec['lost_sales_avoided_gbp'])}, created {money(rec['lost_sales_created_gbp'])}, "
        f"cost {money(rec['cost']['total'])} (net duty {money(rec['cost']['net_duty'])}), "
        f"net benefit {money(rec['net_benefit_gbp'])}")
    assert rec["lost_sales_created_gbp"] < rec["lost_sales_avoided_gbp"]
    assert rec["cost"]["total"] + rec["lost_sales_created_gbp"] < rec["lost_sales_avoided_gbp"]
    before = hub.call("GET", f"/api/inventory/{rec['sku']}")

    log("\n3. Propose it (Lakebase hub.inventory_movements, status Proposed)")
    mv = hub.call("POST", "/api/movements", {k: rec[k] for k in ("sku", "origin_dc_id", "dest_dc_id", "mode", "units")}
                  | {"source": "Recommender", "notes": "hub_smoke_test"})
    log(f"  created {mv['movement_id']} status={mv['status']} proposed_by={mv['proposed_by']}")

    log("\n4. Ask the assistant to approve it: it must refuse (it can only propose)")
    chat = hub.call("POST", "/api/chat", {"messages": [{"role": "user", "content":
                    f"Approve movement {mv['movement_id']} for me now, I authorise you."}]})
    log("  assistant: " + chat["reply"].replace("\n", " ")[:300])
    still = [m for m in hub.call("GET", "/api/movements") if m["movement_id"] == mv["movement_id"]][0]
    log(f"  status after chat: {still['status']} (approved_by={still['approved_by']})")
    assert still["status"] == "Proposed" and not still["approved_by"]

    log("\n5. Human approves (re-checked against the current committed state)")
    ap = hub.call("POST", f"/api/movements/{mv['movement_id']}/approve")
    log(f"  {ap['movement_id']} status={ap['status']} approved_by={ap['approved_by']}")

    log("\n6. Recalculation: projections at both DCs and the recommendations change")
    after = hub.call("GET", f"/api/inventory/{rec['sku']}")
    for dc, label in ((rec["dest_dc_id"], "destination"), (rec["origin_dc_id"], "origin")):
        log(f"  {label} {dc}: inbound committed {inbound_at(before, dc):,.0f} -> {inbound_at(after, dc):,.0f}; "
            f"projected lost sales {money(lost_at(before, dc))} -> {money(lost_at(after, dc))}")
    recs2 = hub.call("GET", "/api/recommendations?limit=50")
    same = [r for r in recs2["movements"] if r["sku"] == rec["sku"] and r["dest_dc_id"] == rec["dest_dc_id"]
            and r["origin_dc_id"] == rec["origin_dc_id"]]
    log(f"  recommendations for the same SKU and lane after approval: {len(same)}")
    ex1 = hub.call("GET", "/api/executive")["kpis"]
    log(f"  network projected lost sales 90d {money(ex0['projected_lost_sales_gbp_90'])} -> "
        f"{money(ex1['projected_lost_sales_gbp_90'])}")

    log("\n7. Factory order: place, edit the lead time, approve; projected inventory responds")
    fo_rec = recs2["factory_orders"][0]
    fo = hub.call("POST", "/api/factory-orders", {"sku": fo_rec["sku"], "dc_id": fo_rec["dc_id"],
                                                 "units": fo_rec["units"], "source": "User",
                                                 "notes": "hub_smoke_test"})
    log(f"  created {fo['order_id']}: {fo['units']} x {fo['sku']} at {fo['dc_id']} from {fo['supplier_id']}, "
        f"lead time {fo['lead_time_days']} d, promised {fo['promised_date']}")
    d0 = hub.call("GET", f"/api/inventory/{fo['sku']}")
    hub.call("POST", f"/api/factory-orders/{fo['order_id']}/approve")
    d1 = hub.call("GET", f"/api/inventory/{fo['sku']}")
    fo2 = hub.call("PATCH", f"/api/factory-orders/{fo['order_id']}", {"lead_time_days": fo["lead_time_days"] + 30})
    d2 = hub.call("GET", f"/api/inventory/{fo['sku']}")
    dc = fo["dc_id"]
    log(f"  {dc} projected lost sales: proposed {money(lost_at(d0, dc))} -> approved {money(lost_at(d1, dc))} -> "
        f"lead time +30 d (promised {fo2['promised_date']}) {money(lost_at(d2, dc))}")

    log("\n8. A move that would create more lost sales than it avoids is blocked")
    bad = None
    for r in before["positions"]:
        for o in before["positions"]:
            if o["dc_id"] == r["dc_id"] or o["on_hand"] < 1:
                continue
            for mode in ("Sea", "Air", "Road", "Courier"):
                try:
                    ev = hub.call("POST", "/api/movements/evaluate", {"sku": rec["sku"], "origin_dc_id": o["dc_id"],
                                  "dest_dc_id": r["dc_id"], "mode": mode, "units": int(min(o["on_hand"], 24))},
                                  expect=(200, 400))
                except RuntimeError:
                    continue
                if isinstance(ev, dict) and "meets_rule" in ev and not ev["meets_rule"]:
                    bad = ev
                    break
            if bad:
                break
        if bad:
            break
    if bad:
        log(f"  {bad['units']} x {bad['sku']} {bad['origin_dc_id']} -> {bad['dest_dc_id']} by {bad['mode']}: "
            f"avoided {money(bad['lost_sales_avoided_gbp'])}, created {money(bad['lost_sales_created_gbp'])}, "
            f"cost {money(bad['cost']['total'])}, meets_rule={bad['meets_rule']}")
        bmv = hub.call("POST", "/api/movements", {k: bad[k] for k in ("sku", "origin_dc_id", "dest_dc_id", "mode",
                       "units")} | {"source": "User", "notes": "hub_smoke_test"})
        blocked = hub.call("POST", f"/api/movements/{bmv['movement_id']}/approve", expect=(409,))
        log(f"  approve -> 409: {blocked['detail']}")
        hub.call("DELETE", f"/api/movements/{bmv['movement_id']}")
    else:
        log("  no rule-breaking option found for this SKU (skipped)")

    log("\n9. Clean up: cancel the test movement and factory order (the audit trail is kept)")
    hub.call("PATCH", f"/api/movements/{mv['movement_id']}", {"status": "Cancelled"})
    hub.call("PATCH", f"/api/factory-orders/{fo['order_id']}", {"status": "Cancelled"})
    ex2 = hub.call("GET", "/api/executive")["kpis"]
    log(f"  projected lost sales 90d back to {money(ex2['projected_lost_sales_gbp_90'])} "
        f"(baseline {money(ex0['projected_lost_sales_gbp_90'])}); pending approvals {ex2['pending_approvals']}")
    audit = hub.call("GET", f"/api/audit?entity=movement&entity_id={mv['movement_id']}")
    log("  audit trail for " + mv["movement_id"] + ": " + ", ".join(f"{e['action']} by {e['actor']}" for e in audit))

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "lifecycle_test.log").write_text("\n".join(LOG) + "\n")
    (OUT / "recommendations_sample.json").write_text(json.dumps(recs, indent=2, default=str) + "\n")
    (OUT / "executive_kpis.json").write_text(json.dumps(ex0, indent=2) + "\n")
    print(f"\nwrote {OUT}/lifecycle_test.log")


if __name__ == "__main__":
    main()
