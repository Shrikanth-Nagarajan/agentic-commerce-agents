# Limitations

A blunt list of what this does not do. If you are demoing this, lead with these before someone else finds them.

## Not validated with users

Nobody who handles disputes, runs payment operations or owns checkout risk has seen this. The three problems were chosen from desk research, much of it written by vendors with something to sell. Whether merchants feel this pain enough to pay for it is untested.

## Not protocol-conformant

- **Agent identity.** Real agent verification uses asymmetric cryptography and a registry run by a trusted party such as a card network. This uses shared secrets and a local list.
- **Mandates.** Inspired by AP2's mandate concept. Field names, structure and signing are invented for this prototype. It will not parse a real AP2 mandate.
- **No ACP, UCP, Visa or Mastercard integration** of any kind.

## Dispute logic is illustrative

- Reason codes and labels were written from general knowledge and have **not** been checked against current Visa or Mastercard rules. Do not rely on them.
- Card networks define what counts as compelling evidence for each reason code. Whether a signed mandate is accepted as proof of authorisation in an agent-initiated dispute is an open industry question. This prototype assumes it would be. That assumption may be wrong.
- Liability rules for agent-initiated transactions are unsettled and differ by network and jurisdiction.
- Recommendations cover five claim types. Real disputes have many more, plus pre-arbitration and arbitration stages, deadlines and network-specific formats, none of which are modelled.

## Reconciliation is simplified

- One currency, one PSP, one settlement format that was made up.
- No partial captures, partial refunds, chargebacks in the settlement file, reserves, or multi-currency.
- The fee model is a single illustrative blended rate.
- "AUTO" handling means "eligible to automate". No action is actually executed against any system.

## Not production software

- No persistence beyond a file, no concurrency control, no authentication, no API.
- Secrets are hard-coded in the scenario file. They are fake, but the pattern is not one to copy.
- The ledger is tamper-evident, not tamper-proof.
- No security review. Do not expose this to real traffic or real data.

## Data

All merchants, agents, customers, orders and amounts are invented and generated from a fixed seed. Nothing is derived from any real organisation's data or systems.
