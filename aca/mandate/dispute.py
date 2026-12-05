"""Agent 1 (part B): dispute evidence pack builder.

Given a chargeback, pulls every ledger entry for the order, checks the ledger
has not been tampered with, recommends FIGHT / ACCEPT / REVIEW, and writes an
evidence pack a disputes analyst can act on.

The recommendation is rule-based and fully explained. The narrative is produced
by a pluggable `narrator` function: the default is a deterministic template, and
that is the single seam where a language model can be introduced to draft
prose. A model should never be the thing that decides the recommendation.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Optional

from ..common.ledger import Ledger
from ..common.models import money

# ILLUSTRATIVE mapping only. Network reason codes and their evidence
# requirements change; verify against current Visa and Mastercard dispute
# rules before relying on any of this.
REASON_CODES = {
    ("visa", "10.4"): ("unauthorised", "Other Fraud: Card-Absent Environment"),
    ("visa", "13.1"): ("not_received", "Merchandise / Services Not Received"),
    ("visa", "13.3"): ("not_as_described", "Not as Described or Defective"),
    ("visa", "12.6"): ("duplicate", "Duplicate Processing / Paid by Other Means"),
    ("visa", "13.6"): ("credit_not_processed", "Credit Not Processed"),
    ("mastercard", "4837"): ("unauthorised", "No Cardholder Authorisation"),
    ("mastercard", "4853"): ("not_as_described", "Cardholder Dispute"),
    ("mastercard", "4834"): ("duplicate", "Point-of-Interaction Error"),
}


@dataclass
class Assessment:
    recommendation: str            # FIGHT | ACCEPT | REVIEW
    strength: str                  # strong | moderate | weak | n/a
    rationale: list = field(default_factory=list)
    evidence: list = field(default_factory=list)   # (label, ledger seq)
    gaps: list = field(default_factory=list)


def _first(events: list):
    return events[0] if events else None


def assess(dispute: dict, ledger: Ledger) -> Assessment:
    ref = dispute["order_ref"]
    claim = dispute.get("claim_type") or REASON_CODES.get(
        (dispute.get("network", ""), dispute.get("reason_code", "")), ("unknown", "")
    )[0]

    chain_ok, bad_seq = ledger.verify_chain()
    if not chain_ok:
        return Assessment("REVIEW", "n/a",
                          [f"Evidence ledger failed its integrity check at entry {bad_seq}. Do not submit evidence until this is investigated."])

    events = ledger.for_ref(ref)
    order = _first(ledger.for_ref(ref, "order_placed"))
    if order is None:
        return Assessment("REVIEW", "n/a",
                          [f"No order record found for {ref}. Cannot evidence this transaction."],
                          gaps=["order record"])

    a = Assessment("REVIEW", "n/a")
    gate = _first(ledger.for_ref(ref, "gateway_decision"))
    mand = _first(ledger.for_ref(ref, "mandate_check"))
    confirm = _first(ledger.for_ref(ref, "step_up_confirmed"))
    delivery = _first(ledger.for_ref(ref, "delivery_confirmed"))
    refund = _first(ledger.for_ref(ref, "refund_processed"))
    dup = [e for e in ledger.for_ref(ref, "recon_exception") if e["payload"].get("type") == "DUPLICATE_CAPTURE"]

    def cite(label: str, event) -> None:
        if event is not None:
            a.evidence.append((label, event["seq"]))

    cite("Order record with cart contents", order)

    if claim == "unauthorised":
        cite("Agent identity and policy decision", gate)
        cite("Mandate conformance check", mand)
        cite("Customer step-up confirmation", confirm)
        cite("Delivery confirmation", delivery)
        identity_ok = gate is not None and gate["payload"]["outcome"] in ("ALLOW", "STEP_UP")
        if gate is not None and gate["payload"]["outcome"] == "STEP_UP" and confirm is None:
            identity_ok = False
            a.gaps.append("step-up was required but no customer confirmation is recorded")
        mandate_ok = mand is not None and mand["payload"]["conformant"]
        if mand is None:
            a.gaps.append("no mandate check was recorded for this order")
        if identity_ok and mandate_ok:
            a.recommendation = "FIGHT"
            a.strength = "strong" if delivery else "moderate"
            a.rationale.append("The agent was verified and the cart sat inside a mandate signed by the customer, so the purchase was authorised by delegation.")
            if confirm:
                a.rationale.append("The customer also explicitly confirmed this cart at step-up.")
            if not delivery:
                a.gaps.append("no delivery confirmation on file")
        elif mand is not None and not mandate_ok:
            a.recommendation = "ACCEPT"
            a.strength = "n/a"
            a.rationale.append(
                "The cart fell outside the customer's mandate ("
                + ", ".join(mand["payload"]["findings"])
                + "), so the customer's claim that they did not authorise it is supported by our own records.")
            if mand["payload"].get("enforcement") == "monitor":
                a.rationale.append(
                    "The mandate check ran in monitor mode, so the breach was recorded but the order was not blocked. "
                    "In enforce mode this order would not have been placed.")
            a.rationale.append("Refund the customer and raise the breach with the agent's operator: the agent exceeded its remit.")
        else:
            a.rationale.append("Authorisation evidence is incomplete. A person should review before responding.")

    elif claim == "not_received":
        cite("Delivery confirmation", delivery)
        if delivery:
            a.recommendation, a.strength = "FIGHT", "strong"
            a.rationale.append("Delivery is confirmed on file.")
        else:
            a.recommendation = "ACCEPT"
            a.rationale.append("There is no delivery confirmation on file, so the claim cannot be rebutted.")
            a.gaps.append("delivery confirmation")

    elif claim == "duplicate":
        if dup:
            cite("Reconciliation finding: duplicate capture", dup[0])
            a.recommendation = "ACCEPT"
            a.rationale.append("Reconciliation independently found a duplicate capture on this order. Refund the duplicate rather than contest.")
        else:
            a.recommendation, a.strength = "FIGHT", "moderate"
            a.rationale.append("Reconciliation shows a single capture for this order; no duplicate was found.")

    elif claim == "credit_not_processed":
        cite("Refund record", refund)
        if refund:
            a.recommendation, a.strength = "FIGHT", "strong"
            a.rationale.append("A refund for this order was processed and is on file.")
        else:
            a.recommendation = "ACCEPT"
            a.rationale.append("No refund is recorded for this order.")
            a.gaps.append("refund record")

    else:  # not_as_described, unknown
        cite("Mandate conformance check", mand)
        cite("Delivery confirmation", delivery)
        a.rationale.append("This claim turns on product quality or description, which records alone cannot settle. A person should compare what was ordered with the customer's complaint.")

    return a


def template_narrator(dispute: dict, a: Assessment, order_payload: dict, mandate: Optional[dict]) -> str:
    cart = order_payload["cart"]
    lines = [
        f"On {order_payload['placed_at']} the agent '{order_payload['agent_id']}' placed order "
        f"{cart['order_ref']} for {money(cart['total_minor'], cart['currency'])} at {cart['merchant_id']}.",
    ]
    if mandate:
        lines.append(
            f"The customer's mandate ({mandate['mandate_id']}) reads: \"{mandate['description']}\", "
            f"with a budget of {money(mandate['max_total_minor'], mandate['currency'])}, "
            f"valid {mandate['valid_from']} to {mandate['valid_until']}."
        )
    lines.extend(a.rationale)
    return " ".join(lines)


def build_pack(dispute: dict, ledger: Ledger,
               narrator: Callable = template_narrator) -> dict:
    a = assess(dispute, ledger)
    ref = dispute["order_ref"]
    order = _first(ledger.for_ref(ref, "order_placed"))
    mandate_event = None
    if order is not None:
        mandate_event = _first(ledger.for_ref(order["payload"]["mandate_id"], "mandate_registered"))
    mandate = mandate_event["payload"] if mandate_event else None
    label = REASON_CODES.get((dispute.get("network", ""), dispute.get("reason_code", "")), ("", "unmapped"))[1]

    narrative = narrator(dispute, a, order["payload"], mandate) if order else " ".join(a.rationale)
    timeline = [
        {"seq": e["seq"], "ts": e["ts"], "event": e["event_type"], "hash": e["hash"][:16]}
        for e in ledger.for_ref(ref)
    ]
    chain_ok, _ = ledger.verify_chain()
    return {
        "dispute": dispute,
        "reason_label": label,
        "recommendation": a.recommendation,
        "strength": a.strength,
        "narrative": narrative,
        "rationale": a.rationale,
        "evidence": [{"label": l, "ledger_seq": s} for l, s in a.evidence],
        "gaps": a.gaps,
        "mandate": mandate,
        "cart": order["payload"]["cart"] if order else None,
        "timeline": timeline,
        "ledger_integrity": {"chain_valid": chain_ok, "head_hash": ledger.head},
        "requires_human_signoff": True,
    }


def render_markdown(pack: dict) -> str:
    d = pack["dispute"]
    out = [
        f"# Dispute evidence pack: {d['dispute_id']}",
        "",
        f"**Recommendation: {pack['recommendation']}**"
        + (f" (evidence strength: {pack['strength']})" if pack["strength"] != "n/a" else ""),
        "",
        "| | |",
        "|---|---|",
        f"| Order | {d['order_ref']} |",
        f"| Network / reason code | {d.get('network', '')} {d.get('reason_code', '')} ({pack['reason_label']}) |",
        f"| Disputed amount | {money(d['amount_minor'])} |",
        f"| Received | {d['received_at']} |",
        f"| Cardholder statement | {d.get('cardholder_statement', '')} |",
        "",
        "## Summary",
        "",
        pack["narrative"],
        "",
    ]
    if pack["cart"]:
        out += ["## What was ordered", "", "| Item | Category | Qty | Unit price |", "|---|---|---|---|"]
        for i in pack["cart"]["items"]:
            out.append(f"| {i['name']} | {i['category']} | {i['quantity']} | {money(i['unit_price_minor'])} |")
        out.append("")
    if pack["mandate"]:
        m = pack["mandate"]
        out += [
            "## What the customer authorised",
            "",
            f"- Instruction: \"{m['description']}\"",
            f"- Budget: {money(m['max_total_minor'], m['currency'])} across up to {m['max_transactions']} transaction(s)",
            f"- Categories: {', '.join(m['allowed_categories'])}",
            f"- Merchants: {', '.join(m['allowed_merchants']) or 'any'}",
            f"- Valid: {m['valid_from']} to {m['valid_until']}",
            "",
        ]
    out += ["## Evidence", ""]
    out += [f"- {e['label']} (ledger entry {e['ledger_seq']})" for e in pack["evidence"]] or ["- None available"]
    if pack["gaps"]:
        out += ["", "## Gaps", ""] + [f"- {g}" for g in pack["gaps"]]
    out += ["", "## Timeline", "", "| Entry | Time | Event | Hash (first 16) |", "|---|---|---|---|"]
    out += [f"| {t['seq']} | {t['ts']} | {t['event']} | `{t['hash']}` |" for t in pack["timeline"]]
    li = pack["ledger_integrity"]
    out += [
        "",
        "## Ledger integrity",
        "",
        f"Chain valid: **{li['chain_valid']}**. Head hash: `{li['head_hash']}`",
        "",
        "_Prototype output on synthetic data. A person must sign off before anything is submitted to a card network._",
        "",
    ]
    return "\n".join(out)
