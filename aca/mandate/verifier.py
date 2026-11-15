"""Agent 1 (part A): mandate verification.

Answers: "did the customer actually authorise THIS cart?" by testing the cart
against the scope, budget and time window of the customer's mandate.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from ..common.models import Cart, Check, IntentMandate, money, parse_ts
from ..common.signing import verify


@dataclass
class MandateResult:
    conformant: bool
    findings: list = field(default_factory=list)   # failed-check codes
    checks: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "conformant": self.conformant,
            "findings": self.findings,
            "checks": [c.to_dict() for c in self.checks],
        }


class MandateVerifier:
    def __init__(self, user_secrets: dict) -> None:
        self._user_secrets = user_secrets
        self._mandates: dict = {}
        self._spend: dict = {}   # mandate_id -> committed minor units
        self._count: dict = {}   # mandate_id -> committed transactions

    def register(self, mandate: IntentMandate) -> None:
        self._mandates[mandate.mandate_id] = mandate

    def get(self, mandate_id: str):
        return self._mandates.get(mandate_id)

    def commit(self, mandate_id: str, amount_minor: int) -> None:
        """Call once an order is actually placed, so budgets are cumulative."""
        self._spend[mandate_id] = self._spend.get(mandate_id, 0) + amount_minor
        self._count[mandate_id] = self._count.get(mandate_id, 0) + 1

    def verify(self, mandate_id: str, agent_id: str, cart: Cart, now: datetime,
               user_confirmed: bool = False) -> MandateResult:
        checks: list = []
        findings: list = []

        def record(name: str, passed: bool, detail: str, code: str) -> None:
            checks.append(Check(name, passed, detail))
            if not passed:
                findings.append(code)

        mandate = self._mandates.get(mandate_id)
        if mandate is None:
            record("mandate_exists", False, f"no mandate '{mandate_id}' on file", "NO_MANDATE")
            return MandateResult(False, findings, checks)
        record("mandate_exists", True, f"mandate '{mandate_id}' on file", "NO_MANDATE")

        secret = self._user_secrets.get(mandate.user_id, "")
        record(
            "mandate_signature_valid",
            bool(secret) and verify(mandate.signing_payload(), secret, mandate.signature),
            "mandate carries the customer's valid signature",
            "MANDATE_SIGNATURE_INVALID",
        )
        record(
            "agent_matches_mandate",
            mandate.agent_id == agent_id,
            f"mandate was granted to '{mandate.agent_id}', presented by '{agent_id}'",
            "AGENT_NOT_AUTHORISED",
        )
        start, end = parse_ts(mandate.valid_from), parse_ts(mandate.valid_until)
        record(
            "within_validity_window",
            start <= now <= end,
            f"valid {mandate.valid_from} to {mandate.valid_until}",
            "MANDATE_EXPIRED_OR_NOT_YET_VALID",
        )
        record(
            "merchant_in_scope",
            not mandate.allowed_merchants or cart.merchant_id in mandate.allowed_merchants,
            f"merchant '{cart.merchant_id}'; mandate allows "
            + (", ".join(mandate.allowed_merchants) if mandate.allowed_merchants else "any merchant"),
            "MERCHANT_OUT_OF_SCOPE",
        )
        outside = sorted(cart.categories - set(mandate.allowed_categories))
        record(
            "categories_in_scope",
            not outside,
            "all cart categories are within the mandate" if not outside
            else f"cart contains categories outside the mandate: {', '.join(outside)}",
            "CATEGORY_OUT_OF_SCOPE",
        )
        record(
            "currency_matches",
            cart.currency == mandate.currency,
            f"cart {cart.currency}, mandate {mandate.currency}",
            "CURRENCY_MISMATCH",
        )
        spent = self._spend.get(mandate_id, 0)
        record(
            "within_budget",
            spent + cart.total_minor <= mandate.max_total_minor,
            f"already spent {money(spent)} + this cart {money(cart.total_minor)} "
            f"against budget {money(mandate.max_total_minor)}",
            "BUDGET_EXCEEDED",
        )
        used = self._count.get(mandate_id, 0)
        record(
            "within_transaction_count",
            used < mandate.max_transactions,
            f"{used} of {mandate.max_transactions} permitted transactions already used",
            "TRANSACTION_LIMIT_REACHED",
        )
        needs_confirm = mandate.confirm_above_minor is not None and cart.total_minor > mandate.confirm_above_minor
        record(
            "confirmation_satisfied",
            (not needs_confirm) or user_confirmed,
            "no confirmation needed" if not needs_confirm
            else ("customer confirmed this cart" if user_confirmed else "mandate requires customer confirmation for this amount; none recorded"),
            "CONFIRMATION_MISSING",
        )
        return MandateResult(not findings, findings, checks)
