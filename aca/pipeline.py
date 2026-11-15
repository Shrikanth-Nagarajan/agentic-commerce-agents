"""Wires the three agents together around one shared evidence ledger.

    agent request -> gateway (agent 2) -> mandate check (agent 1a) -> order
                  -> settlement -> reconciliation (agent 3)
                  -> dispute -> evidence pack (agent 1b)
"""
from __future__ import annotations

from datetime import datetime, timedelta

from .common.ledger import Ledger
from .common.models import AgentRequest, IntentMandate, iso
from .common.signing import digest
from .gateway.gateway import AgentRegistry, Gateway, MerchantPolicy
from .mandate.verifier import MandateVerifier


class Pipeline:
    def __init__(self, registry: AgentRegistry, policy: MerchantPolicy, user_secrets: dict,
                 ledger: Ledger = None) -> None:
        self.ledger = ledger or Ledger()
        self.gateway = Gateway(registry, policy)
        self.verifier = MandateVerifier(user_secrets)
        self.orders: list = []

    def register_mandate(self, mandate: IntentMandate, ts: str) -> None:
        self.verifier.register(mandate)
        self.ledger.append("mandate_registered", mandate.mandate_id, mandate.to_dict(), ts)

    def process(self, req: AgentRequest, now: datetime, user_confirms: bool = True,
                enforce: bool = True, deliver: bool = True) -> dict:
        """Returns {"status": ..., "stage": ..., "reasons": [...]}.

        enforce=False is "monitor mode": mandate breaches are recorded but do
        not block the order. Merchants typically start there; the demo uses it
        to show what a breach looks like when it later turns into a dispute.
        """
        ref, ts = req.cart.order_ref, iso(now)
        decision = self.gateway.evaluate(req, now)
        self.ledger.append("gateway_decision", ref, {
            "request_id": req.request_id,
            "agent_id": req.agent_id,
            "request_digest": digest(req.signing_payload()),
            **decision.to_dict(),
        }, ts)
        if decision.outcome == "DECLINE":
            return {"status": "DECLINED", "stage": "gateway", "reasons": decision.reasons}

        confirmed = False
        if decision.outcome == "STEP_UP":
            if not user_confirms:
                return {"status": "ABANDONED", "stage": "step_up", "reasons": decision.reasons}
            confirmed = True
            self.ledger.append("step_up_confirmed", ref, {
                "method": "customer confirmed in merchant app (simulated)",
                "cart_digest": digest(req.cart.to_dict()),
            }, ts)

        result = self.verifier.verify(req.mandate_id, req.agent_id, req.cart, now, user_confirmed=confirmed)
        self.ledger.append("mandate_check", ref, {
            "mandate_id": req.mandate_id,
            "enforcement": "enforce" if enforce else "monitor",
            **result.to_dict(),
        }, ts)
        if not result.conformant and enforce:
            return {"status": "BLOCKED", "stage": "mandate", "reasons": result.findings}

        psp_reference = "PSP-" + digest(ref)[:10].upper()
        self.ledger.append("order_placed", ref, {
            "agent_id": req.agent_id,
            "mandate_id": req.mandate_id,
            "cart": req.cart.to_dict(),
            "placed_at": ts,
            "psp_reference": psp_reference,
        }, ts)
        self.verifier.commit(req.mandate_id, req.cart.total_minor)
        self.orders.append({
            "order_ref": ref,
            "amount_minor": req.cart.total_minor,
            "currency": req.cart.currency,
            "captured_at": ts,
            "channel": "agent",
            "psp_reference": psp_reference,
        })
        if deliver:
            self.ledger.append("delivery_confirmed", ref, {
                "carrier_ref": "TRK-" + digest(ref + "d")[:8].upper(),
                "method": "signed for (simulated)",
            }, iso(now + timedelta(days=1)))
        status = "PLACED" if result.conformant else "PLACED_IN_MONITOR_MODE"
        return {"status": status, "stage": "order", "reasons": result.findings}
