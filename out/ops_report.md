# Payment-ops exception report (as of 2026-11-15T12:00:00Z)

56 orders: 49 matched, 2 pending inside the settlement window, **7 exceptions** worth £209.04. 5 can be actioned automatically; 2 need a person.

| Priority | Type | Order | Channel | Value | What happened | Proposed action | Handling |
|---|---|---|---|---|---|---|---|
| high | REFUND_NOT_PROCESSED | ORD-1019 | agent | £67.00 | refund of £67.00 requested 8 days ago, not seen in settlement | Re-submit the refund | HUMAN_APPROVAL |
| high | DUPLICATE_CAPTURE | ORD-1011 | agent | £39.20 | 2 capture lines settled for one order; customer overcharged by £39.20 | Refund the duplicate capture | AUTO |
| high | AMOUNT_MISMATCH | HUM-0004 | human | £10.00 | settled £83.00 against order £73.00: overcaptured by £10.00 | Refund the overcaptured amount | AUTO |
| medium | ORPHAN_SETTLEMENT | PSP-UNKNOWN01 | unknown | £49.99 | settlement of £49.99 with no matching order | Investigate the source of this settlement | HUMAN_APPROVAL |
| medium | MISSING_SETTLEMENT | ORD-1003 | agent | £37.00 | captured 9 days ago, no settlement line received | Raise a settlement query with the PSP | AUTO |
| low | AMOUNT_MISMATCH | ORD-1007 | agent | £5.00 | settled £14.90 against order £19.90: short by £5.00 | Query the short settlement with the PSP | AUTO |
| low | FEE_VARIANCE | ORD-1015 | agent | £0.85 | fee £1.58 against expected £0.73 | Log for the PSP fee review | AUTO |

_Prototype output on synthetic data. Fee rates and thresholds are illustrative._
