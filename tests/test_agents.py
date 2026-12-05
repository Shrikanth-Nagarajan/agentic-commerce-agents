"""Run with: python3 -m unittest discover -s tests -v"""
import copy
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from aca import scenario
from aca.common.ledger import Ledger
from aca.common.models import AgentRequest, Cart, CartItem, IntentMandate, iso
from aca.gateway.gateway import AgentRegistry, Gateway, MerchantPolicy, RegisteredAgent
from aca.mandate.dispute import assess, build_pack
from aca.mandate.verifier import MandateVerifier
from aca.payops.reconcile import OpsConfig, _expected_fee, reconcile
from aca.pipeline import Pipeline

NOW = datetime(2026, 11, 10, 12, 0, tzinfo=timezone.utc)
AGENT = RegisteredAgent("bot", "Bot", "Bot Ltd", "k1", "s1")


def cart(total=5000, category="groceries", ref="ORD-1", merchant="shop"):
    return Cart(ref, merchant, (CartItem("X", "Thing", category, total, 1),))


def request(c=None, agent="bot", secret="s1", key="k1", nonce="n1", ts=NOW, mandate="M1"):
    return AgentRequest("R1", agent, key, mandate, c or cart(), iso(ts), nonce).signed(secret)


def mandate(**kw):
    base = dict(mandate_id="M1", user_id="u1", agent_id="bot", description="groceries under £100",
                max_total_minor=10_000, currency="GBP", allowed_categories=("groceries",),
                valid_from="2026-11-01T00:00:00Z", valid_until="2026-11-30T00:00:00Z")
    base.update(kw)
    return IntentMandate(**base).signed("u1-secret")


class GatewayTests(unittest.TestCase):
    def setUp(self):
        self.gw = Gateway(AgentRegistry([AGENT, replace(AGENT, agent_id="susp", status="suspended")]), MerchantPolicy())

    def test_allows_valid_request(self):
        self.assertEqual(self.gw.evaluate(request(), NOW).outcome, "ALLOW")

    def test_declines_unknown_agent(self):
        d = self.gw.evaluate(request(agent="nobody"), NOW)
        self.assertEqual((d.outcome, d.reasons), ("DECLINE", ["UNKNOWN_AGENT"]))

    def test_declines_suspended_agent(self):
        self.assertIn("AGENT_SUSPENDED", self.gw.evaluate(request(agent="susp"), NOW).reasons)

    def test_declines_tampered_cart(self):
        tampered = replace(request(), cart=cart(total=1))
        self.assertIn("BAD_SIGNATURE", self.gw.evaluate(tampered, NOW).reasons)

    def test_declines_replay(self):
        self.gw.evaluate(request(), NOW)
        self.assertIn("REPLAYED_REQUEST", self.gw.evaluate(request(), NOW).reasons)

    def test_declines_stale_request(self):
        self.assertIn("STALE_REQUEST", self.gw.evaluate(request(), NOW + timedelta(minutes=10)).reasons)

    def test_forged_request_cannot_burn_a_real_agents_nonce(self):
        self.gw.evaluate(request(secret="wrong"), NOW)
        self.assertEqual(self.gw.evaluate(request(), NOW).outcome, "ALLOW")

    def test_blocked_category_and_ceiling(self):
        self.assertIn("BLOCKED_CATEGORY", self.gw.evaluate(request(cart(category="alcohol")), NOW).reasons)
        self.assertIn("OVER_ORDER_CEILING", self.gw.evaluate(request(cart(total=200_000), nonce="n2"), NOW).reasons)

    def test_step_up_above_threshold(self):
        self.assertEqual(self.gw.evaluate(request(cart(total=30_000)), NOW).outcome, "STEP_UP")

    def test_velocity_limit(self):
        gw = Gateway(AgentRegistry([AGENT]), MerchantPolicy(velocity_max_per_hour=2))
        outcomes = [gw.evaluate(request(nonce=f"n{i}"), NOW).outcome for i in range(3)]
        self.assertEqual(outcomes, ["ALLOW", "ALLOW", "DECLINE"])


class MandateTests(unittest.TestCase):
    def verifier(self, m=None):
        v = MandateVerifier({"u1": "u1-secret"})
        v.register(m or mandate())
        return v

    def test_conformant_cart(self):
        self.assertTrue(self.verifier().verify("M1", "bot", cart(), NOW).conformant)

    def test_missing_mandate(self):
        self.assertEqual(self.verifier().verify("nope", "bot", cart(), NOW).findings, ["NO_MANDATE"])

    def test_scope_failures(self):
        v = self.verifier(mandate(allowed_merchants=("other",)))
        f = v.verify("M1", "someone-else", cart(category="toys", total=20_000), NOW + timedelta(days=60)).findings
        for code in ("AGENT_NOT_AUTHORISED", "MANDATE_EXPIRED_OR_NOT_YET_VALID", "MERCHANT_OUT_OF_SCOPE",
                     "CATEGORY_OUT_OF_SCOPE", "BUDGET_EXCEEDED"):
            self.assertIn(code, f)

    def test_budget_is_cumulative(self):
        v = self.verifier(mandate(max_transactions=5))
        v.commit("M1", 6000)
        self.assertIn("BUDGET_EXCEEDED", v.verify("M1", "bot", cart(total=5000), NOW).findings)
        self.assertTrue(v.verify("M1", "bot", cart(total=4000), NOW).conformant)

    def test_transaction_count(self):
        v = self.verifier()
        v.commit("M1", 100)
        self.assertIn("TRANSACTION_LIMIT_REACHED", v.verify("M1", "bot", cart(total=100), NOW).findings)

    def test_edited_mandate_fails_signature(self):
        v = self.verifier(replace(mandate(), max_total_minor=999_999))
        self.assertIn("MANDATE_SIGNATURE_INVALID", v.verify("M1", "bot", cart(), NOW).findings)

    def test_confirmation_requirement(self):
        v = self.verifier(mandate(confirm_above_minor=1000))
        self.assertIn("CONFIRMATION_MISSING", v.verify("M1", "bot", cart(), NOW).findings)
        self.assertTrue(v.verify("M1", "bot", cart(), NOW, user_confirmed=True).conformant)


class LedgerTests(unittest.TestCase):
    def test_chain_detects_edit_and_deletion(self):
        ledger = Ledger()
        for i in range(4):
            ledger.append("e", "r", {"i": i}, "2026-11-10T00:00:00Z")
        self.assertEqual(ledger.verify_chain(), (True, None))
        edited = copy.deepcopy(ledger)
        edited.entries[1]["payload"]["i"] = 99
        self.assertEqual(edited.verify_chain(), (False, 2))
        del ledger.entries[1]
        self.assertFalse(ledger.verify_chain()[0])


class DisputeTests(unittest.TestCase):
    def pipeline(self, enforce=True, deliver=True, category="groceries"):
        p = Pipeline(AgentRegistry([AGENT]), MerchantPolicy(), {"u1": "u1-secret"})
        p.register_mandate(mandate(), "2026-11-01T00:00:00Z")
        p.process(request(cart(category=category)), NOW, enforce=enforce, deliver=deliver)
        return p

    def dispute(self, code="10.4"):
        return {"dispute_id": "D1", "order_ref": "ORD-1", "network": "visa", "reason_code": code,
                "amount_minor": 5000, "received_at": "2026-11-12T00:00:00Z"}

    def test_fight_when_authorised_and_delivered(self):
        a = assess(self.dispute(), self.pipeline().ledger)
        self.assertEqual((a.recommendation, a.strength), ("FIGHT", "strong"))

    def test_moderate_without_delivery(self):
        self.assertEqual(assess(self.dispute(), self.pipeline(deliver=False).ledger).strength, "moderate")

    def test_accept_when_agent_exceeded_mandate(self):
        a = assess(self.dispute(), self.pipeline(enforce=False, category="toys").ledger)
        self.assertEqual(a.recommendation, "ACCEPT")

    def test_accept_explains_monitor_mode(self):
        a = assess(self.dispute(), self.pipeline(enforce=False, category="toys").ledger)
        self.assertTrue(any("monitor mode" in r for r in a.rationale))

    def test_not_received(self):
        self.assertEqual(assess(self.dispute("13.1"), self.pipeline().ledger).recommendation, "FIGHT")
        self.assertEqual(assess(self.dispute("13.1"), self.pipeline(deliver=False).ledger).recommendation, "ACCEPT")

    def test_tampered_ledger_forces_review(self):
        ledger = self.pipeline().ledger
        ledger.entries[2]["payload"]["conformant"] = False
        self.assertEqual(assess(self.dispute(), ledger).recommendation, "REVIEW")

    def test_unknown_order_forces_review(self):
        d = {**self.dispute(), "order_ref": "ORD-404"}
        self.assertEqual(build_pack(d, self.pipeline().ledger)["recommendation"], "REVIEW")

    def test_pack_always_requires_human_signoff(self):
        self.assertTrue(build_pack(self.dispute(), self.pipeline().ledger)["requires_human_signoff"])


class ReconcileTests(unittest.TestCase):
    AS_OF = datetime(2026, 11, 15, 12, 0, tzinfo=timezone.utc)

    def order(self, ref="O1", amount=10_000, day=10):
        return {"order_ref": ref, "amount_minor": amount, "currency": "GBP", "channel": "agent",
                "captured_at": f"2026-11-{day:02d}T10:00:00Z", "psp_reference": "P-" + ref}

    def line(self, ref="O1", gross=10_000, fee=None, type_="capture"):
        return {"psp_reference": "P-" + ref, "type": type_, "gross_minor": gross,
                "fee_minor": _expected_fee(gross, OpsConfig()) if fee is None else fee}

    def types(self, orders, lines, refunds=()):
        return [e["type"] for e in reconcile(orders, lines, list(refunds), self.AS_OF)["exceptions"]]

    def test_clean_match(self):
        r = reconcile([self.order()], [self.line()], [], self.AS_OF)
        self.assertEqual((r["summary"]["matched"], r["summary"]["exceptions"]), (1, 0))

    def test_missing_versus_pending(self):
        self.assertEqual(self.types([self.order()], []), ["MISSING_SETTLEMENT"])
        r = reconcile([self.order(day=14)], [], [], self.AS_OF)
        self.assertEqual((r["summary"]["pending_within_lag"], r["summary"]["exceptions"]), (1, 0))

    def test_break_types(self):
        self.assertEqual(self.types([self.order()], [self.line(), self.line()]), ["DUPLICATE_CAPTURE"])
        self.assertEqual(self.types([self.order()], [self.line(gross=9_000)]), ["AMOUNT_MISMATCH"])
        self.assertEqual(self.types([self.order()], [self.line(fee=999)]), ["FEE_VARIANCE"])
        self.assertEqual(self.types([], [self.line("ZZ")]), ["ORPHAN_SETTLEMENT"])

    def test_refund_sla(self):
        req = [{"order_ref": "O1", "amount_minor": 10_000, "requested_at": "2026-11-05T00:00:00Z"}]
        self.assertEqual(self.types([self.order()], [self.line()], req), ["REFUND_NOT_PROCESSED"])
        self.assertEqual(self.types([self.order()], [self.line(), self.line(gross=-10_000, fee=0, type_="refund")], req), [])

    def test_money_movement_above_limit_needs_a_person(self):
        big = reconcile([self.order(amount=20_000)], [self.line(gross=20_000)] * 2, [], self.AS_OF)["exceptions"][0]
        small = reconcile([self.order(amount=2_000)], [self.line(gross=2_000)] * 2, [], self.AS_OF)["exceptions"][0]
        self.assertEqual((big["handling"], small["handling"]), ("HUMAN_APPROVAL", "AUTO"))

    def test_orphan_always_needs_a_person(self):
        e = reconcile([], [self.line("ZZ", gross=100)], [], self.AS_OF)["exceptions"][0]
        self.assertEqual(e["handling"], "HUMAN_APPROVAL")


class EndToEndTests(unittest.TestCase):
    def test_scenario_is_deterministic_and_chain_valid(self):
        heads = []
        for _ in range(2):
            s = scenario.build()
            p = Pipeline(s["registry"], s["policy"], s["user_secrets"])
            for m in s["mandates"]:
                p.register_mandate(m, m.valid_from)
            statuses = [p.process(req, now, **kw)["status"] for _, req, now, kw in s["steps"]]
            self.assertTrue(p.ledger.verify_chain()[0])
            heads.append(p.ledger.head)
        self.assertEqual(heads[0], heads[1])
        self.assertEqual(statuses.count("PLACED"), 45)
        self.assertEqual(statuses.count("DECLINED"), 5)
        self.assertEqual(statuses.count("BLOCKED"), 3)


if __name__ == "__main__":
    unittest.main()
