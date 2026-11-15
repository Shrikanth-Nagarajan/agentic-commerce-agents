# Architecture

Written for a reader who follows system design but does not code.

## The core idea: one ledger, three readers and writers

Each agent does a different job, but they all write to and read from the same evidence ledger. The ledger is the product. The agents are how evidence gets into it and how it gets used.

| Event | Written by | Used by |
|---|---|---|
| `mandate_registered` | Pipeline, when a customer grants a mandate | Dispute pack (shows what was authorised) |
| `gateway_decision` | Acceptance gateway | Dispute pack (proves agent identity was checked) |
| `step_up_confirmed` | Pipeline, when the customer confirms | Dispute pack (explicit consent for this cart) |
| `mandate_check` | Mandate verifier | Dispute pack (was the cart inside the mandate?) |
| `order_placed` | Pipeline | Dispute pack, reconciliation |
| `delivery_confirmed` | Fulfilment (simulated) | Dispute pack |
| `recon_exception` | Payment-ops agent | Dispute pack (for example, a known duplicate capture) |
| `refund_processed` | Payment-ops agent | Dispute pack |

## Why a hash chain

Each ledger entry includes a fingerprint of the entry before it. Change, insert or remove any entry and every fingerprint after it stops matching. The dispute agent checks the whole chain before it recommends anything, and refuses to recommend if the check fails.

Trade-off: this makes tampering *detectable*, not *impossible*. Someone with full control of the file could rebuild the whole chain. Closing that gap means publishing the latest fingerprint somewhere the merchant does not control, or using write-once storage. That is an infrastructure decision, not a code change.

## Why decisions are rules and not a language model

Three reasons:

1. **Explainability.** A disputes analyst, an auditor or a card network needs to see exactly why a decision was made. Every decision here comes with a named list of checks that passed or failed.
2. **Consistency.** The same input always gives the same output. The end-to-end test asserts the ledger's final fingerprint is identical across runs.
3. **Attack surface.** A model that decides whether to approve a payment can be argued with. A threshold cannot.

A language model earns its place where the input is messy and the stakes of a draft are low: drafting the narrative in an evidence pack, or turning "get me a telly under four hundred quid" into a structured mandate for the customer to approve. Both sit outside the decision path.

## Trade-offs made in this prototype

| Choice | Why | What it costs |
|---|---|---|
| Shared-secret signatures (HMAC) | Runs on the standard library with no dependencies | Not how real protocols work. The merchant would hold a secret that could forge agent requests. Asymmetric keys remove that |
| In-memory state for nonces, velocity and mandate spend | Simple and testable | Lost on restart and wrong across multiple servers. Production needs a shared store with atomic updates, or two requests arriving at once could both pass a budget check |
| One mandate type (intent) | Enough to show the conformance idea | AP2 separates intent, cart and payment mandates. The cart-level one is the stronger evidence |
| Monitor and enforce modes | Mirrors how merchants roll out new controls | Monitor mode lets breaches through by design |
| Reconciliation by exact reference match | Clear and deterministic | Real settlement files have partial captures, batched lines, currency conversion and timing quirks that need fuzzier matching |
| Fixed auto-action limit | Easy to reason about | A real policy would vary by exception type, customer and merchant risk appetite |

## Extending it

- **New gateway check:** add a `record(...)` call in `Gateway.evaluate`. It automatically appears in the decision and the ledger.
- **New mandate rule:** same pattern in `MandateVerifier.verify`.
- **New dispute type:** add a branch in `assess` in `aca/mandate/dispute.py` and a reason-code entry.
- **New exception type:** add detection and a proposed action in `reconcile`. Handling and priority are assigned centrally.
- **Language-model narrative:** pass a different `narrator` to `build_pack`. It receives the dispute, the assessment, the order and the mandate, and returns text. It cannot change the recommendation.
