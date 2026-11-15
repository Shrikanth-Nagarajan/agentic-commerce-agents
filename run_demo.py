"""End-to-end demo on synthetic data. Standard library only.

    python3 run_demo.py

Writes everything to ./out/.
"""
from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

from aca import scenario
from aca.common.models import iso, money
from aca.mandate.dispute import build_pack, render_markdown as render_pack
from aca.payops.reconcile import reconcile, render_markdown as render_ops
from aca.pipeline import Pipeline

OUT = Path(__file__).parent / "out"


def main() -> None:
    OUT.mkdir(exist_ok=True)
    (OUT / "dispute_packs").mkdir(exist_ok=True)
    s = scenario.build()
    pipe = Pipeline(s["registry"], s["policy"], s["user_secrets"])

    for m in s["mandates"]:
        pipe.register_mandate(m, m.valid_from)

    # ---- Agents 2 and 1a: every agent request through gateway + mandate check
    print("\n=== 1. Checkout: acceptance gateway + mandate check ===\n")
    rows, tally = [], {}
    for label, req, now, kwargs in s["steps"]:
        result = pipe.process(req, now, **kwargs)
        tally[result["status"]] = tally.get(result["status"], 0) + 1
        rows.append({"request_id": req.request_id, "order_ref": req.cart.order_ref, "agent_id": req.agent_id,
                     "total_minor": req.cart.total_minor, "scenario": label, **result})
        if not label.startswith("Routine"):
            why = f" ({', '.join(result['reasons'])})" if result["reasons"] else ""
            print(f"  {req.cart.order_ref}  {result['status']:<24}{label}{why}")
    print(f"\n  Totals: {tally}")
    (OUT / "checkout_decisions.json").write_text(json.dumps(rows, indent=2))

    # ---- Agent 3: reconciliation
    print("\n=== 2. Payment ops: reconciliation and exception triage ===\n")
    orders = pipe.orders + s["human_orders"]
    settlement, refund_requests = scenario.build_settlement(orders, s["plants"])
    report = reconcile(orders, settlement, refund_requests, s["as_of"])
    for e in report["exceptions"]:
        if e["order_ref"].startswith("ORD-"):
            pipe.ledger.append("recon_exception", e["order_ref"],
                               {"type": e["type"], "detail": e["detail"], "value_minor": e["value_minor"]},
                               iso(s["as_of"] - timedelta(days=2)))
    done = s["plants"]["refund_processed"]
    pipe.ledger.append("refund_processed", done, {"source": "PSP settlement file"},
                       iso(s["as_of"] - timedelta(days=4)))
    sm = report["summary"]
    print(f"  {sm['orders']} orders, {sm['matched']} matched, {sm['pending_within_lag']} pending, "
          f"{sm['exceptions']} exceptions worth {money(sm['value_at_risk_minor'])}")
    for e in report["exceptions"]:
        print(f"  [{e['priority']:<6}] {e['type']:<22}{e['order_ref'] or e['psp_reference']:<14}"
              f"{money(e['value_minor']):>9}  {e['handling']}")
    (OUT / "ops_report.json").write_text(json.dumps(report, indent=2))
    (OUT / "ops_report.md").write_text(render_ops(report))

    # ---- Agent 1b: dispute evidence packs
    print("\n=== 3. Disputes: evidence packs ===\n")
    for d in s["disputes"]:
        if not d["amount_minor"]:
            d["amount_minor"] = next(o["amount_minor"] for o in orders if o["order_ref"] == d["order_ref"])
        pack = build_pack(d, pipe.ledger)
        (OUT / "dispute_packs" / f"{d['dispute_id']}.md").write_text(render_pack(pack))
        (OUT / "dispute_packs" / f"{d['dispute_id']}.json").write_text(json.dumps(pack, indent=2))
        strength = f" ({pack['strength']})" if pack["strength"] != "n/a" else ""
        print(f"  {d['dispute_id']}  {d['order_ref']}  {pack['reason_label']:<44}{pack['recommendation']}{strength}")

    pipe.ledger.save(OUT / "evidence_ledger.jsonl")
    ok, _ = pipe.ledger.verify_chain()
    print(f"\n  Ledger: {len(pipe.ledger.entries)} entries, chain valid: {ok}, head {pipe.ledger.head[:16]}...")
    print(f"\nOutputs written to {OUT}/\n")


if __name__ == "__main__":
    main()
