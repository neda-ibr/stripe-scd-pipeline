# Fixture lake

`fixtures/lake` is an anonymised copy of a real Stripe test-mode run
(`uv run python -m stripe_scd.simulate --seed 7 --customers 9`, then
`uv run python -m stripe_scd.extract run`, then `scripts/anonymise_lake.py`).
Ids, amounts, timestamps and statuses are the real ones; names, emails,
phones, addresses and tax ids are deterministic fakes (`@example.com`).
Stripe account ids become `acct_EXAMPLE`, and the 10-character account fragment that
Stripe embeds in object ids is replaced by `XAMPLEacct` (so `in_1UhsAB<fragment>...`
becomes `in_1UhsABXAMPLEacct...`; ids stay unique). The anonymiser learns the fragment
from `acct_...` values or takes `--account-fragment`, and its leak guard fails if the
real fragment remains.

## Captured run (`run_id=20261201T143804Z`, `dt=2026-12-01`)

- `entity=products` and `entity=prices` baseline: 2 products, 4 prices.
- `entity=events` incremental: 181 events (9 customers, 9 subscriptions,
  25 invoices, price and product changes, one failed payment, one deleted
  customer, three cancelled subscriptions).
- Customers, subscriptions and invoices have no baseline rows: Stripe's list
  endpoints leave out objects that belong to a test clock, so their history
  comes from events only.
- `event.created` is real time, not simulated clock time, and the order in the
  lake matches the order of the script.

## Event ordering

Every event line carries `_api_rank`, its 0-based position in the API listing
of its run (Stripe lists newest first, so a higher rank is older). The
fixtures are exactly what Stripe returned; nothing was edited by hand.

Order events by: `event.created` asc, then `type_rank` asc, then `_run_id`
asc, then `_api_rank` desc, where `type_rank` is `*.created` 0, `*.updated` 1,
`invoice.finalized` 2, `invoice.payment_failed` 3, `invoice.paid` /
`invoice.voided` / `invoice.marked_uncollectible` 4, `*.deleted` 5.

Why the type rank: Stripe does not always list same-second events newest
first. In the capture, the three events of invoice `in_1UhsABXAMPLEacctepGkmeuM`
(all at `created=1796135773`) were listed as paid, created, finalized, so
`_api_rank` alone would put `invoice.finalized` before `invoice.created`.

Customers, subscriptions and invoices have no baseline rows (see above); their
history comes from their `*.created` events. This is accepted.

## Edge-case runs (`dt=2026-12-02`, later than the capture)

All under `entity=events/kind=incremental/`.

| run_id | What it contains |
|---|---|
| `edge-duplicate` | Re-delivers two events already in the capture, with the same event ids: `evt_1Uhs9yXAMPLEacct0dwceL6d` and `evt_1Uhs9xXAMPLEacct3y2LT55k` (two `customer.created`). |
| `edge-late` | `evt_edge_late_1`: a `customer.updated` for `cus_VjKpPufKlejjxa` (city changed) with `created=1796135747`, strictly between that customer's `customer.created` (1796135746) and its next `customer.updated` (1796135748). It arrives in a later run. |
| `edge-noop` | `evt_edge_noop_1`: a `customer.updated` for `cus_VjKpPufKlejjxa` at `created=1796135927` (after everything captured) where only `metadata` changes. |
| `edge-unknown-type` | `evt_edge_unknown_1`: one `invoiceitem.created` event (`ii_edge_1`, `created=1796135987`), a type the pipeline does not model. |
