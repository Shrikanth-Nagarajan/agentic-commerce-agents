"""Shared data models. All money is held in minor units (pence) as integers."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

from .signing import sign


def parse_ts(value: str) -> datetime:
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def money(minor: int, currency: str = "GBP") -> str:
    symbol = {"GBP": "£", "USD": "$", "EUR": "€"}.get(currency, currency + " ")
    return f"{symbol}{minor / 100:,.2f}"


@dataclass(frozen=True)
class CartItem:
    sku: str
    name: str
    category: str
    unit_price_minor: int
    quantity: int = 1

    def to_dict(self) -> dict:
        return {
            "sku": self.sku,
            "name": self.name,
            "category": self.category,
            "unit_price_minor": self.unit_price_minor,
            "quantity": self.quantity,
        }


@dataclass(frozen=True)
class Cart:
    order_ref: str
    merchant_id: str
    items: tuple
    currency: str = "GBP"
    shipping_minor: int = 0

    @property
    def total_minor(self) -> int:
        return sum(i.unit_price_minor * i.quantity for i in self.items) + self.shipping_minor

    @property
    def categories(self) -> set:
        return {i.category for i in self.items}

    def to_dict(self) -> dict:
        return {
            "order_ref": self.order_ref,
            "merchant_id": self.merchant_id,
            "items": [i.to_dict() for i in self.items],
            "currency": self.currency,
            "shipping_minor": self.shipping_minor,
            "total_minor": self.total_minor,
        }


@dataclass(frozen=True)
class IntentMandate:
    """What the customer authorised the agent to do.

    Modelled on the idea of an AP2 Intent Mandate (scope, budget, time window).
    It is NOT a conformant AP2 object.
    """

    mandate_id: str
    user_id: str
    agent_id: str
    description: str
    max_total_minor: int
    currency: str
    allowed_categories: tuple
    valid_from: str
    valid_until: str
    allowed_merchants: tuple = ()  # empty means any merchant
    max_transactions: int = 1
    confirm_above_minor: Optional[int] = None  # user must confirm carts above this
    signature: str = ""

    def signing_payload(self) -> dict:
        return {
            "mandate_id": self.mandate_id,
            "user_id": self.user_id,
            "agent_id": self.agent_id,
            "description": self.description,
            "max_total_minor": self.max_total_minor,
            "currency": self.currency,
            "allowed_categories": list(self.allowed_categories),
            "valid_from": self.valid_from,
            "valid_until": self.valid_until,
            "allowed_merchants": list(self.allowed_merchants),
            "max_transactions": self.max_transactions,
            "confirm_above_minor": self.confirm_above_minor,
        }

    def signed(self, user_secret: str) -> "IntentMandate":
        from dataclasses import replace

        return replace(self, signature=sign(self.signing_payload(), user_secret))

    def to_dict(self) -> dict:
        return {**self.signing_payload(), "signature": self.signature}


@dataclass(frozen=True)
class AgentRequest:
    """A checkout request presented by an AI agent on a customer's behalf."""

    request_id: str
    agent_id: str
    key_id: str
    mandate_id: str
    cart: Cart
    timestamp: str
    nonce: str
    signature: str = ""

    def signing_payload(self) -> dict:
        return {
            "request_id": self.request_id,
            "agent_id": self.agent_id,
            "key_id": self.key_id,
            "mandate_id": self.mandate_id,
            "cart": self.cart.to_dict(),
            "timestamp": self.timestamp,
            "nonce": self.nonce,
        }

    def signed(self, agent_secret: str) -> "AgentRequest":
        from dataclasses import replace

        return replace(self, signature=sign(self.signing_payload(), agent_secret))


@dataclass
class Check:
    name: str
    passed: bool
    detail: str

    def to_dict(self) -> dict:
        return {"name": self.name, "passed": self.passed, "detail": self.detail}


@dataclass
class Decision:
    outcome: str  # ALLOW | STEP_UP | DECLINE
    reasons: list = field(default_factory=list)
    checks: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "outcome": self.outcome,
            "reasons": self.reasons,
            "checks": [c.to_dict() for c in self.checks],
        }
