"""Agent 2: merchant-side agent acceptance gateway.

Answers one question before checkout: "is this a real, registered agent, and
does our own merchant policy let this order through?"

Design rule: every control here is deterministic code. Nothing an agent (or a
language model) says can talk its way past a threshold.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from ..common.models import AgentRequest, Check, Decision, money, parse_ts
from ..common.signing import verify


@dataclass
class RegisteredAgent:
    agent_id: str
    name: str
    operator: str
    key_id: str
    secret: str
    status: str = "active"  # active | suspended


class AgentRegistry:
    def __init__(self, agents=()) -> None:
        self._agents = {a.agent_id: a for a in agents}

    def get(self, agent_id: str):
        return self._agents.get(agent_id)


@dataclass
class MerchantPolicy:
    max_order_minor: int = 100_000          # hard ceiling for any agent order
    step_up_above_minor: int = 25_000       # customer must confirm above this
    blocked_categories: tuple = ("alcohol", "tobacco", "gift_cards")
    velocity_max_per_hour: int = 20         # per agent
    max_clock_skew_seconds: int = 300       # request freshness window


class Gateway:
    def __init__(self, registry: AgentRegistry, policy: MerchantPolicy) -> None:
        self.registry = registry
        self.policy = policy
        self._seen_nonces: set = set()
        self._history: dict = {}

    def evaluate(self, req: AgentRequest, now: datetime) -> Decision:
        checks: list = []
        reasons: list = []

        def record(name: str, passed: bool, detail: str, reason: str) -> bool:
            checks.append(Check(name, passed, detail))
            if not passed:
                reasons.append(reason)
            return passed

        # --- Identity: who is this agent? ---------------------------------
        agent = self.registry.get(req.agent_id)
        if not record(
            "agent_registered",
            agent is not None,
            f"agent '{req.agent_id}' " + ("found in registry" if agent else "is not in the registry"),
            "UNKNOWN_AGENT",
        ):
            return Decision("DECLINE", reasons, checks)

        record("agent_active", agent.status == "active", f"registry status is '{agent.status}'", "AGENT_SUSPENDED")

        key_ok = req.key_id == agent.key_id
        sig_ok = key_ok and verify(req.signing_payload(), agent.secret, req.signature)
        record(
            "signature_valid",
            sig_ok,
            "request signature matches registered key" if sig_ok else "signature does not match the request content or key",
            "BAD_SIGNATURE",
        )

        # --- Freshness and replay ------------------------------------------
        age = abs((now - parse_ts(req.timestamp)).total_seconds())
        record(
            "timestamp_fresh",
            age <= self.policy.max_clock_skew_seconds,
            f"request is {int(age)}s old (limit {self.policy.max_clock_skew_seconds}s)",
            "STALE_REQUEST",
        )
        nonce_key = (req.agent_id, req.nonce)
        record(
            "nonce_unused",
            nonce_key not in self._seen_nonces,
            "nonce not seen before" if nonce_key not in self._seen_nonces else "nonce already used: possible replay",
            "REPLAYED_REQUEST",
        )

        # --- Merchant policy -----------------------------------------------
        window_start = now - timedelta(hours=1)
        recent = [t for t in self._history.get(req.agent_id, []) if t > window_start]
        record(
            "velocity_ok",
            len(recent) < self.policy.velocity_max_per_hour,
            f"{len(recent)} requests from this agent in the last hour (limit {self.policy.velocity_max_per_hour})",
            "VELOCITY_EXCEEDED",
        )

        blocked = sorted(req.cart.categories & set(self.policy.blocked_categories))
        record(
            "categories_permitted",
            not blocked,
            "no blocked categories in cart" if not blocked else f"cart contains categories not sold via agents: {', '.join(blocked)}",
            "BLOCKED_CATEGORY",
        )

        total = req.cart.total_minor
        record(
            "under_order_ceiling",
            total <= self.policy.max_order_minor,
            f"cart total {money(total)} against ceiling {money(self.policy.max_order_minor)}",
            "OVER_ORDER_CEILING",
        )

        # State is only updated for requests that proved who they are, so an
        # attacker cannot burn nonces or velocity on a genuine agent's behalf.
        if sig_ok:
            self._seen_nonces.add(nonce_key)
            self._history.setdefault(req.agent_id, []).append(now)

        if reasons:
            return Decision("DECLINE", reasons, checks)

        needs_step_up = total > self.policy.step_up_above_minor
        checks.append(
            Check(
                "step_up_threshold",
                not needs_step_up,
                f"cart total {money(total)} against step-up threshold {money(self.policy.step_up_above_minor)}",
            )
        )
        if needs_step_up:
            return Decision("STEP_UP", ["CUSTOMER_CONFIRMATION_REQUIRED"], checks)
        return Decision("ALLOW", [], checks)
