"""Builds index.html, the clickable version of the demo, from the files in out/.

Run after run_demo.py:  python3 site/build.py
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "out"

ledger = [json.loads(line) for line in (OUT / "evidence_ledger.jsonl").read_text().splitlines() if line.strip()]
decisions = json.loads((OUT / "checkout_decisions.json").read_text())
ops = json.loads((OUT / "ops_report.json").read_text())
disputes = [json.loads(p.read_text()) for p in sorted((OUT / "dispute_packs").glob("DSP-*.json"))]

by_ref: dict = {}
for e in ledger:
    by_ref.setdefault(e["ref"], []).append(e)

for d in decisions:
    entries = by_ref.get(d["order_ref"], [])
    gate = next((e for e in entries if e["event_type"] == "gateway_decision"), None)
    mand = next((e for e in entries if e["event_type"] == "mandate_check"), None)
    order = next((e for e in entries if e["event_type"] == "order_placed"), None)
    d["gateway"] = gate["payload"] if gate else None
    d["mandate"] = mand["payload"] if mand else None
    d["cart"] = order["payload"]["cart"] if order else None
    d["ledger_seqs"] = [e["seq"] for e in entries]

mandates = {e["payload"]["mandate_id"]: e["payload"] for e in ledger if e["event_type"] == "mandate_registered"}

data = {"decisions": decisions, "ops": ops, "disputes": disputes, "ledger": ledger, "mandates": mandates}
blob = json.dumps(data, sort_keys=True, separators=(",", ":")).replace("</", "<\\/")

template = (ROOT / "site" / "template.html").read_text()
(ROOT / "index.html").write_text(template.replace("/*__DATA__*/null", blob))
print(f"Wrote index.html ({len(decisions)} requests, {len(ledger)} ledger entries, {len(disputes)} disputes)")
