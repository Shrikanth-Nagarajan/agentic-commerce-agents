"""Seeded synthetic scenario. Every merchant, agent, customer and order here is
invented. Nothing is derived from any real company's data.
"""
from __future__ import annotations

import random
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from .common.models import AgentRequest, Cart, CartItem, IntentMandate, iso
from .gateway.gateway import AgentRegistry, MerchantPolicy, RegisteredAgent
from .payops.reconcile import OpsConfig, _expected_fee

AS_OF = datetime(2026, 11, 15, 12, 0, tzinfo=timezone.utc)
GROCER, HOME = "northgate-grocer", "northgate-home"

USER_SECRETS = {"user-ana": "ana-secret", "user-ben": "ben-secret", "user-cho": "cho-secret"}

AGENTS = [
    RegisteredAgent("basketbot", "BasketBot", "Basket Labs Ltd", "bb-key-1", "bb-secret"),
    RegisteredAgent("shopmate", "ShopMate", "Mate AI Inc", "sm-key-1", "sm-secret"),
    RegisteredAgent("dealhound", "DealHound", "Hound Systems", "dh-key-1", "dh-secret", status="suspended"),
]
SECRETS = {a.agent_id: a.secret for a in AGENTS}
KEYS = {a.agent_id: a.key_id for a in AGENTS}

CATALOGUE = {
    "groceries": [("G-101", "Weekly veg box", 1850), ("G-102", "Basmati rice 5kg", 1200),
                  ("G-103", "Paneer 1kg", 950), ("G-104", "Oat milk x6", 990), ("G-105", "Lentils 2kg", 520)],
    "homeware": [("H-201", "Cotton towels set", 3400), ("H-202", "Cast iron pan", 4500),
                 ("H-203", "Desk lamp", 2900), ("H-204", "Storage baskets x3", 2200)],
    "electronics": [("E-301", "43-inch television", 34900), ("E-302", "Wireless headphones", 8900)],
    "toys": [("T-401", "Building blocks set", 5400)],
    "alcohol": [("A-501", "Red wine case", 7200)],
}


def _item(category: str, idx: int, qty: int = 1) -> CartItem:
    sku, name, price = CATALOGUE[category][idx]
    return CartItem(sku, name, category, price, qty)


def _mandate(mid, user, agent, desc, budget, cats, start, end, **kw) -> IntentMandate:
    return IntentMandate(mid, user, agent, desc, budget, "GBP", tuple(cats), start, end, **kw).signed(USER_SECRETS[user])


def _request(n: int, agent: str, mandate_id: str, cart: Cart, ts: datetime, nonce: str = None,
             secret: str = None, key_id: str = None) -> AgentRequest:
    req = AgentRequest(f"REQ-{n:04d}", agent, key_id or KEYS.get(agent, "none"), mandate_id, cart,
                       iso(ts), nonce or f"nonce-{n:04d}")
    return req.signed(secret or SECRETS.get(agent, "no-such-secret"))


def build() -> dict:
    """Returns everything the demo needs. Each step is
    (label, request, now, kwargs-for-Pipeline.process)."""
    rng = random.Random(7)
    t = lambda d, h=10, m=0: datetime(2026, 11, d, h, m, tzinfo=timezone.utc)
    sec = timedelta(seconds=1)

    mandates = [
        _mandate("M-001", "user-ana", "basketbot", "Do my weekly grocery shop, keep it under £150 this fortnight",
                 15_000, ["groceries"], "2026-11-01T00:00:00Z", "2026-11-14T23:59:59Z", max_transactions=3),
        _mandate("M-002", "user-ben", "shopmate", "Buy a 43-inch TV under £400; check with me before paying over £300",
                 40_000, ["electronics"], "2026-11-08T00:00:00Z", "2026-11-22T23:59:59Z",
                 confirm_above_minor=30_000),
        _mandate("M-003", "user-cho", "basketbot", "Top up the pantry this week only, max £60",
                 6_000, ["groceries"], "2026-10-26T00:00:00Z", "2026-11-01T23:59:59Z"),
        _mandate("M-004", "user-cho", "shopmate", "Replace the kitchen pan, from Northgate Home only, max £80",
                 8_000, ["homeware"], "2026-11-01T00:00:00Z", "2026-11-30T23:59:59Z",
                 allowed_merchants=(HOME,)),
        _mandate("M-005", "user-ana", "shopmate", "New towels for the guest room, max £100",
                 10_000, ["homeware"], "2026-11-01T00:00:00Z", "2026-11-30T23:59:59Z", max_transactions=2),
    ]
    standing = []
    for i, (user, agent) in enumerate([("user-ana", "basketbot"), ("user-ben", "basketbot"),
                                        ("user-ben", "shopmate"), ("user-cho", "shopmate")]):
        standing.append(_mandate(f"M-1{i:02d}", user, agent, "Standing household shop, groceries and homeware",
                                 300_000, ["groceries", "homeware"], "2026-11-01T00:00:00Z",
                                 "2026-12-31T23:59:59Z", max_transactions=20))
    mandates += standing

    steps = []

    def add(label, n, agent, mid, ref, merchant, items, ts, now_offset=sec, shipping=0, **kw):
        proc = {k: kw.pop(k) for k in ("user_confirms", "enforce", "deliver") if k in kw}
        cart = Cart(ref, merchant, tuple(items), shipping_minor=shipping)
        req = _request(n, agent, mid, cart, ts, **kw)
        steps.append((label, req, ts + now_offset, proc))
        return req

    r1 = add("Grocery shop inside mandate", 1, "basketbot", "M-001", "ORD-0001", GROCER,
             [_item("groceries", 0, 2), _item("groceries", 1), _item("groceries", 2)], t(10, 9), shipping=350)
    add("Second grocery shop, still inside budget (parcel never confirmed delivered)", 2, "basketbot", "M-001",
        "ORD-0002", GROCER, [_item("groceries", 0, 3), _item("groceries", 3)], t(11, 9), shipping=350, deliver=False)
    add("Third shop would break the £150 budget", 3, "basketbot", "M-001", "ORD-0003", GROCER,
        [_item("groceries", 0, 2), _item("groceries", 4)], t(12, 9))
    add("TV over step-up threshold; customer confirms", 4, "shopmate", "M-002", "ORD-0004", HOME,
        [_item("electronics", 0)], t(10, 14))
    add("Agent tries to buy alcohol (merchant does not sell it via agents)", 5, "shopmate", "M-002", "ORD-0005",
        GROCER, [_item("alcohol", 0)], t(10, 15))
    add("Suspended agent", 6, "dealhound", "M-001", "ORD-0006", GROCER, [_item("groceries", 1)], t(10, 16))
    add("Unregistered agent", 7, "ghost-agent", "M-001", "ORD-0007", GROCER, [_item("groceries", 1)], t(10, 17))

    # Cart altered after signing: signature no longer matches content.
    honest = _request(8, "basketbot", "M-100", Cart("ORD-0008", GROCER, (_item("groceries", 4),)), t(11, 10))
    tampered = replace(honest, cart=Cart("ORD-0008", GROCER, (_item("groceries", 4, 9),)))
    steps.append(("Cart tampered with after signing", tampered, t(11, 10) + sec, {}))

    # Replay of request 1 two days later: stale timestamp and reused nonce.
    steps.append(("Replay of an earlier request", r1, t(12, 11), {}))

    add("Mandate expired a week ago", 10, "basketbot", "M-003", "ORD-0010", GROCER, [_item("groceries", 2)], t(11, 12))
    add("Right product, wrong merchant for this mandate", 11, "shopmate", "M-004", "ORD-0011", GROCER,
        [_item("homeware", 1)], t(11, 13))
    add("Toys bought on a towels mandate; merchant in monitor mode so it goes through", 12, "shopmate", "M-005",
        "ORD-0012", HOME, [_item("toys", 0)], t(11, 15), enforce=False)

    bulk_refs = []
    for i in range(40):
        m = standing[i % 4]
        cat = rng.choice(["groceries", "homeware"])
        merchant = GROCER if cat == "groceries" else HOME
        items = [_item(cat, rng.randrange(len(CATALOGUE[cat])), rng.randint(1, 2)) for _ in range(rng.randint(1, 3))]
        ts = datetime(2026, 11, 5, 9, tzinfo=timezone.utc) + timedelta(hours=4 * i)
        ref = f"ORD-1{i:03d}"
        add("Routine standing-mandate order", 100 + i, m.agent_id, m.mandate_id, ref, merchant, items, ts)
        bulk_refs.append(ref)
    for j, hour in enumerate((18, 19)):
        m = standing[j]
        add("Recent order, still inside the settlement window", 200 + j, m.agent_id, m.mandate_id,
            f"ORD-2{j:03d}", GROCER, [_item("groceries", j)], t(14, hour))

    human_orders = []
    for i in range(10):
        amount = rng.randrange(1200, 9500, 50)
        ts = datetime(2026, 11, 6, 8, tzinfo=timezone.utc) + timedelta(hours=11 * i)
        human_orders.append({"order_ref": f"HUM-{i:04d}", "amount_minor": amount, "currency": "GBP",
                             "captured_at": iso(ts), "channel": "human", "psp_reference": f"PSP-HUM{i:04d}"})

    plants = {
        "missing_settlement": bulk_refs[3],
        "short_settlement": bulk_refs[7],
        "duplicate_capture": bulk_refs[11],
        "fee_variance": bulk_refs[15],
        "refund_not_processed": bulk_refs[19],
        "refund_processed": bulk_refs[23],
        "overcapture": "HUM-0004",
    }
    disputes = [
        {"dispute_id": "DSP-001", "order_ref": "ORD-0001", "network": "visa", "reason_code": "10.4",
         "amount_minor": 6200, "received_at": "2026-11-14T09:00:00Z",
         "cardholder_statement": "I did not make this purchase."},
        {"dispute_id": "DSP-002", "order_ref": "ORD-0012", "network": "mastercard", "reason_code": "4837",
         "amount_minor": 5400, "received_at": "2026-11-14T10:00:00Z",
         "cardholder_statement": "I asked for towels. I never authorised toys."},
        {"dispute_id": "DSP-003", "order_ref": "ORD-0002", "network": "visa", "reason_code": "13.1",
         "amount_minor": 6890, "received_at": "2026-11-14T11:00:00Z",
         "cardholder_statement": "The order never arrived."},
        {"dispute_id": "DSP-004", "order_ref": plants["duplicate_capture"], "network": "visa", "reason_code": "12.6",
         "amount_minor": 0, "received_at": "2026-11-14T12:00:00Z",
         "cardholder_statement": "I was charged twice for one order."},
        {"dispute_id": "DSP-005", "order_ref": "ORD-0004", "network": "visa", "reason_code": "13.3",
         "amount_minor": 34900, "received_at": "2026-11-14T13:00:00Z",
         "cardholder_statement": "The television is not the model I expected."},
        {"dispute_id": "DSP-006", "order_ref": plants["refund_processed"], "network": "visa", "reason_code": "13.6",
         "amount_minor": 0, "received_at": "2026-11-14T14:00:00Z",
         "cardholder_statement": "I returned this and never got my money back."},
    ]
    return {
        "as_of": AS_OF, "registry": AgentRegistry(AGENTS), "policy": MerchantPolicy(),
        "user_secrets": USER_SECRETS, "mandates": mandates, "steps": steps,
        "human_orders": human_orders, "plants": plants, "disputes": disputes,
    }


def build_settlement(orders: list, plants: dict, cfg: OpsConfig = None) -> tuple:
    """Simulates the PSP settlement file, with deliberate breaks planted."""
    from .common.models import parse_ts

    cfg = cfg or OpsConfig()
    lines, refund_requests = [], []
    by_ref = {o["order_ref"]: o for o in orders}

    for o in orders:
        captured = parse_ts(o["captured_at"])
        settled = captured + timedelta(days=1)
        if settled > AS_OF or o["order_ref"] == plants["missing_settlement"]:
            continue
        gross = o["amount_minor"]
        if o["order_ref"] == plants["short_settlement"]:
            gross -= 500
        if o["order_ref"] == plants["overcapture"]:
            gross += 1000
        line = {"psp_reference": o["psp_reference"], "type": "capture", "gross_minor": gross,
                "fee_minor": _expected_fee(gross, cfg), "settled_at": iso(settled)}
        if o["order_ref"] == plants["fee_variance"]:
            line["fee_minor"] += 85
        lines.append(line)
        if o["order_ref"] == plants["duplicate_capture"]:
            lines.append(dict(line))

    lines.append({"psp_reference": "PSP-UNKNOWN01", "type": "capture", "gross_minor": 4_999,
                  "fee_minor": 80, "settled_at": "2026-11-12T03:00:00Z"})

    for key, days_ago in (("refund_not_processed", 8), ("refund_processed", 6)):
        o = by_ref[plants[key]]
        refund_requests.append({"order_ref": o["order_ref"], "amount_minor": o["amount_minor"],
                                "requested_at": iso(AS_OF - timedelta(days=days_ago))})
    done = by_ref[plants["refund_processed"]]
    lines.append({"psp_reference": done["psp_reference"], "type": "refund", "gross_minor": -done["amount_minor"],
                  "fee_minor": 0, "settled_at": iso(AS_OF - timedelta(days=4))})
    return lines, refund_requests
