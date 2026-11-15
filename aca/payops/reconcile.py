"""Agent 3: payment-ops exception agent.

Reconciles orders against PSP settlement lines, classifies every break,
proposes a next action, and decides whether that action may run automatically
or needs a person. Anything that moves money above a set limit always goes to
a person.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from ..common.models import money, parse_ts


@dataclass
class OpsConfig:
    settlement_lag_days: int = 2          # captures should settle within this
    refund_sla_days: int = 5              # refunds should appear within this
    fee_rate_bps: int = 120               # ILLUSTRATIVE blended fee: 1.20%
    fee_fixed_minor: int = 20             # plus 20p
    fee_tolerance_minor: int = 5
    auto_action_limit_minor: int = 5_000  # money movements above this need approval


@dataclass
class OpsException:
    type: str
    order_ref: str
    psp_reference: str
    channel: str
    value_minor: int
    detail: str
    proposed_action: str
    moves_money: bool
    handling: str = ""      # AUTO | HUMAN_APPROVAL
    priority: str = ""      # high | medium | low
    dispute_risk: bool = False

    def to_dict(self) -> dict:
        return self.__dict__.copy()


def _expected_fee(gross_minor: int, cfg: OpsConfig) -> int:
    return round(gross_minor * cfg.fee_rate_bps / 10_000) + cfg.fee_fixed_minor


def reconcile(orders: list, settlement: list, refund_requests: list,
              as_of: datetime, cfg: OpsConfig = None) -> dict:
    cfg = cfg or OpsConfig()
    exceptions: list = []
    matched = pending = 0

    captures: dict = {}
    refunds: dict = {}
    for line in settlement:
        bucket = captures if line["type"] == "capture" else refunds
        bucket.setdefault(line["psp_reference"], []).append(line)

    by_psp = {o["psp_reference"]: o for o in orders}

    def add(type_, order, value, detail, action, moves_money, dispute_risk=False):
        exceptions.append(OpsException(
            type=type_, order_ref=order.get("order_ref", ""), psp_reference=order.get("psp_reference", ""),
            channel=order.get("channel", "unknown"), value_minor=value, detail=detail,
            proposed_action=action, moves_money=moves_money, dispute_risk=dispute_risk))

    for o in orders:
        lines = captures.get(o["psp_reference"], [])
        age = as_of - parse_ts(o["captured_at"])
        if not lines:
            if age > timedelta(days=cfg.settlement_lag_days):
                add("MISSING_SETTLEMENT", o, o["amount_minor"],
                    f"captured {age.days} days ago, no settlement line received",
                    "Raise a settlement query with the PSP", False)
            else:
                pending += 1
            continue
        if len(lines) > 1:
            extra = sum(l["gross_minor"] for l in lines[1:])
            add("DUPLICATE_CAPTURE", o, extra,
                f"{len(lines)} capture lines settled for one order; customer overcharged by {money(extra)}",
                "Refund the duplicate capture", True, dispute_risk=True)
            continue
        line = lines[0]
        if line["gross_minor"] != o["amount_minor"]:
            diff = line["gross_minor"] - o["amount_minor"]
            if diff > 0:
                add("AMOUNT_MISMATCH", o, diff,
                    f"settled {money(line['gross_minor'])} against order {money(o['amount_minor'])}: overcaptured by {money(diff)}",
                    "Refund the overcaptured amount", True, dispute_risk=True)
            else:
                add("AMOUNT_MISMATCH", o, -diff,
                    f"settled {money(line['gross_minor'])} against order {money(o['amount_minor'])}: short by {money(-diff)}",
                    "Query the short settlement with the PSP", False)
            continue
        expected = _expected_fee(line["gross_minor"], cfg)
        if line["fee_minor"] > expected + cfg.fee_tolerance_minor:
            add("FEE_VARIANCE", o, line["fee_minor"] - expected,
                f"fee {money(line['fee_minor'])} against expected {money(expected)}",
                "Log for the PSP fee review", False)
            continue
        matched += 1

    for psp_ref, lines in captures.items():
        if psp_ref not in by_psp:
            total = sum(l["gross_minor"] for l in lines)
            add("ORPHAN_SETTLEMENT", {"psp_reference": psp_ref}, total,
                f"settlement of {money(total)} with no matching order",
                "Investigate the source of this settlement", False)

    by_ref = {o["order_ref"]: o for o in orders}
    for r in refund_requests:
        o = by_ref.get(r["order_ref"])
        if o is None:
            continue
        age = as_of - parse_ts(r["requested_at"])
        if not refunds.get(o["psp_reference"]) and age > timedelta(days=cfg.refund_sla_days):
            add("REFUND_NOT_PROCESSED", o, r["amount_minor"],
                f"refund of {money(r['amount_minor'])} requested {age.days} days ago, not seen in settlement",
                "Re-submit the refund", True, dispute_risk=True)

    for e in exceptions:
        if e.type == "ORPHAN_SETTLEMENT":
            e.handling = "HUMAN_APPROVAL"           # unknown money: never automated
        elif e.moves_money and e.value_minor > cfg.auto_action_limit_minor:
            e.handling = "HUMAN_APPROVAL"
        else:
            e.handling = "AUTO"
        if e.dispute_risk or e.value_minor >= 10_000:
            e.priority = "high"
        elif e.value_minor >= 2_000:
            e.priority = "medium"
        else:
            e.priority = "low"

    order_ = {"high": 0, "medium": 1, "low": 2}
    exceptions.sort(key=lambda e: (order_[e.priority], -e.value_minor))

    by_type: dict = {}
    for e in exceptions:
        by_type[e.type] = by_type.get(e.type, 0) + 1
    return {
        "as_of": as_of.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "summary": {
            "orders": len(orders),
            "matched": matched,
            "pending_within_lag": pending,
            "exceptions": len(exceptions),
            "value_at_risk_minor": sum(e.value_minor for e in exceptions),
            "auto_handled": sum(1 for e in exceptions if e.handling == "AUTO"),
            "needs_approval": sum(1 for e in exceptions if e.handling == "HUMAN_APPROVAL"),
            "by_type": by_type,
        },
        "exceptions": [e.to_dict() for e in exceptions],
    }


def render_markdown(report: dict) -> str:
    s = report["summary"]
    out = [
        f"# Payment-ops exception report (as of {report['as_of']})",
        "",
        f"{s['orders']} orders: {s['matched']} matched, {s['pending_within_lag']} pending inside the settlement window, "
        f"**{s['exceptions']} exceptions** worth {money(s['value_at_risk_minor'])}. "
        f"{s['auto_handled']} can be actioned automatically; {s['needs_approval']} need a person.",
        "",
        "| Priority | Type | Order | Channel | Value | What happened | Proposed action | Handling |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for e in report["exceptions"]:
        out.append(
            f"| {e['priority']} | {e['type']} | {e['order_ref'] or e['psp_reference']} | {e['channel']} | "
            f"{money(e['value_minor'])} | {e['detail']} | {e['proposed_action']} | {e['handling']} |")
    out += ["", "_Prototype output on synthetic data. Fee rates and thresholds are illustrative._", ""]
    return "\n".join(out)
