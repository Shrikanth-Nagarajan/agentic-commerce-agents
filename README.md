# Agentic commerce agents

Three working prototypes for the merchant side of agentic commerce, built around one shared evidence ledger. Python standard library only, synthetic data only, 33 unit tests.

By Shri Nagarajan.

- **Clickable prototype:** https://shrikanth-nagarajan.github.io/agentic-commerce-agents/ (or open `index.html`)
- **One-page brief:** https://shrikanth-nagarajan.github.io/agentic-commerce-agents/brief.html

When an AI agent shops on a customer's behalf, a merchant has three new questions to answer:

| Question | Agent | Code |
|---|---|---|
| Is this a real, registered agent, and does our policy let this order through? | **Acceptance gateway** | `aca/gateway/` |
| Did the customer actually authorise this cart, and can we prove it if they dispute it? | **Mandate and dispute-evidence agent** | `aca/mandate/` |
| Did the money land correctly, and what do we do about the breaks? | **Payment-ops exception agent** | `aca/payops/` |

## Run it

```bash
python3 run_demo.py                          # end-to-end demo, writes to ./out/
python3 -m unittest discover -s tests -v     # 33 tests
```

Needs Python 3.10 or later. Nothing to install.

The demo pushes 54 synthetic agent checkout requests through the gateway and mandate check, reconciles the resulting orders against a simulated PSP settlement file with breaks planted in it, then builds evidence packs for six chargebacks. Sample output is committed in `out/` so you can read it without running anything. `python3 site/build.py` turns it into `index.html`, the clickable version. Start with `out/dispute_packs/DSP-002.md`.

## What each agent does

### 1. Mandate and dispute-evidence agent

A customer does not approve an agent's individual purchase. They approve a *mandate*: an instruction with a scope, a budget and a time window. This agent:

- **Verifies each cart against the mandate** before the order is placed: customer signature, agent match, validity window, merchant, categories, currency, cumulative budget, transaction count, and whether the customer needed to confirm.
- **Writes every decision to a hash-chained ledger**, so later edits are detectable.
- **Builds a dispute evidence pack** when a chargeback arrives: recommendation (FIGHT, ACCEPT or REVIEW), reasoning, cited ledger entries, evidence gaps, timeline and an integrity check.

It will recommend accepting a dispute when the merchant's own records show the agent exceeded its mandate. That is deliberate: the value is knowing quickly which disputes are winnable, not fighting all of them.

It supports **monitor mode** (record breaches, do not block) alongside **enforce mode**, because that is how a merchant would realistically roll it out.

### 2. Acceptance gateway

Sits in front of checkout. Checks agent registration and status, request signature, timestamp freshness, nonce replay, per-agent velocity, categories the merchant will not sell through agents, an order ceiling, and a step-up threshold above which the customer must confirm. Returns ALLOW, STEP_UP or DECLINE with machine-readable reasons and a full list of checks.

Every control is deterministic code. Nothing an agent or a language model says can argue past a limit.

### 3. Payment-ops exception agent

Reconciles orders against settlement lines and classifies six kinds of break: missing settlement, amount mismatch, duplicate capture, fee variance, orphan settlement and refund not processed. For each it proposes an action, a priority, and whether the action can run automatically or needs a person. Money movements above a set limit, and anything involving unexplained money, always go to a person.

### How they connect

```
agent request -> gateway -> mandate check -> order -> settlement -> reconciliation
                    |             |            |                         |
                    +-------------+------------+-----> evidence ledger <-+
                                                              |
                                              chargeback -> evidence pack
```

Reconciliation findings are written back to the ledger. So when a customer disputes a double charge, the evidence pack already knows reconciliation found a duplicate capture on that order and recommends refunding rather than contesting.

## What is real and what is simulated

Read this before showing it to anyone.

| Real | Simulated or simplified |
|---|---|
| All decision logic, with tests | Signatures use HMAC with shared secrets. Real schemes use asymmetric keys |
| Hash-chained, tamper-evident ledger | Mandates are *modelled on* the AP2 Intent Mandate idea. They are not AP2-conformant objects |
| Reconciliation and triage rules | Settlement file, PSP, delivery confirmation and customer step-up are all generated |
| Evidence pack assembly | Reason-code mapping is illustrative and unverified against current network rules |
| | No language model is called. See below |

**On the word "agent".** These are agents in the sense of software that decides and acts within limits. No language model is called anywhere. That is a design position: decisions that touch money or liability should be deterministic and explainable. The one deliberate seam for a model is the `narrator` function in `aca/mandate/dispute.py`, which drafts the pack's prose. A model could also help upstream, turning a customer's free-text instruction into a structured mandate. Neither is built yet.

More in [`docs/LIMITATIONS.md`](docs/LIMITATIONS.md) and [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

## Why these three

Context as of November 2026. Verify before relying on it; this space moves monthly.

- The payment rails for agent purchases exist and are multi-protocol: card-network programmes from Visa and Mastercard, plus open protocols for checkout (ACP) and payment consent (AP2).
- Several industry commentators argue the dispute layer is the least developed part: existing chargeback processes assume a human pressed "pay", and do not capture what an agent was permitted to do.
- Merchant preparation is running well ahead of real agent transaction volume.

Sources:

- [Electronic Payments International: payments are ready, disputes are not](https://www.electronicpaymentsinternational.com/comment/infrastructure-gap-agentic-commerce-disputes-not-ready/)
- [The Paypers: dispute risk gap in agentic payments](https://thepaypers.com/fraud-and-fincrime/news/chargebacks911-warns-of-dispute-risk-gap-in-agentic-payments)
- [Forkast: who controls a bot's permission to pay](https://forkast.news/?p=128156)
- [We The Flywheel: ACP vs AP2](https://wetheflywheel.com/en/agentic-commerce/acp-vs-ap2/)

Much of the dispute-gap commentary comes from a vendor that sells dispute tooling, so treat the size of the gap as a hypothesis to test with merchants, not a finding.

## What would make this credible

1. Replace HMAC with asymmetric signatures and verify a real signed agent request.
2. Parse real AP2 mandate objects from the published specification.
3. Check the reason-code and evidence mapping against current Visa and Mastercard dispute rules.
4. Run reconciliation against a real PSP settlement file format.
5. Put the evidence pack in front of five disputes analysts and ask whether they would submit it.

Item 5 matters most and needs no code.

## Layout

```
aca/common/      signing, data models, hash-chained ledger
aca/gateway/     acceptance gateway
aca/mandate/     mandate verifier, dispute pack builder
aca/payops/      reconciliation and exception triage
aca/pipeline.py  wires the three together
aca/scenario.py  seeded synthetic data
run_demo.py      end-to-end demo
tests/           unit and end-to-end tests
out/             sample demo output
docs/            architecture and limitations
```

## Status

Prototype. Not for production use, not reviewed for security, and not a statement of any card network's rules. All data is invented. No licence is granted.
