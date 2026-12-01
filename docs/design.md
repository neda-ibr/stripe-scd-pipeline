# Stripe to DuckDB SCD Type 2 pipeline: design

Date: 2026-12-01

## Intent and why

A public reference project that shows production-grade API ingestion and slowly
changing dimension (SCD Type 2) modelling in a fintech domain. It reads billing data
from the Stripe API (test mode only), lands it raw in a partitioned data lake, and
builds a dbt star schema where customers, subscriptions and prices keep their full
history with validity windows.

The point is depth, not breadth: history dated by when a change actually happened
in Stripe (not when the pipeline ran), correct handling of late and out-of-order
changes, idempotent reruns, backfills, and a full rebuild of history from the raw
lake. Anyone must be able to clone it and see it work with one command, without a
Stripe account or a cloud account.

## Goals

- Extract from Stripe test mode: a one-time baseline of objects, plus incremental
  reads of the event log.
- Land raw API responses unchanged in a Hive-partitioned local lake (JSONL).
- dbt (dbt-duckdb) models in layers: staging → intermediate → marts.
- SCD2 dimensions `dim_customer`, `dim_subscription`, `dim_price`, `dim_product`, built from the
  event log, `valid_from` = Stripe event time.
- Fact table `fct_invoice_line`, joined to the dimension version that was valid at the
  invoice's time.
- A simulator script that creates and then changes test data in Stripe, so the
  history has something to show.
- Bundled fixture data so `make demo` runs end to end offline.
- Tests (pytest + dbt data tests + dbt unit tests) and GitHub Actions CI that runs
  the full pipeline on fixtures on every PR.
- README with Mermaid design diagrams (list below) and a short "how it handles X"
  section per edge case.

## Non-goals

- Stripe live mode, real money, real customer data.
- BI dashboards, orchestrators (Airflow, Dagster), webhooks or streaming.
- Supporting several warehouses. DuckDB only; the SQL is kept portable but that is
  not tested.
- Every Stripe object type. Only customers, products, prices, subscriptions,
  invoices.

## Anti-goals (failure even if it runs)

- Looks like a tutorial: a dbt snapshot over a table and nothing else.
- History dated by pipeline run time, or wrong after a missed or repeated run.
- Any secret committed, or any code path that can run against a live key.
- Demo that needs credentials to see anything.

## Constraints

- Python 3.12, managed with `uv`. Stripe official Python SDK.
- dbt-core 1.8+ with dbt-duckdb (needed for dbt unit tests).
- `STRIPE_API_KEY` from env / `.env` (gitignored). The extractor and simulator
  refuse to start unless the key begins with `sk_test_` or `rk_test_`.
- No network access in CI; CI uses the committed fixture lake.
- MIT licence.

## Approaches considered

- **A. dbt snapshots** (check strategy on a column hash). Simple and standard, but
  `dbt_valid_from` is the snapshot run time. Stripe objects have no "updated at"
  field, so the real change time cannot be used; a missed run gives wrong dates and
  history cannot be rebuilt from raw data. Rejected.
- **B. SCD2 built from the Stripe event log (chosen).** Baseline snapshot sets the
  starting version; each `*.created/updated/deleted` event carries the full object
  and becomes a candidate version dated by `event.created`. An incremental dbt model
  with hash-based change detection builds the versions. Handles late/out-of-order
  events and rebuilds from the lake on full refresh. More code, shows more.
- **C. Both combined.** Doubles the logic, no extra story. Rejected.

## Design

### Architecture

```
simulate.py ──(Stripe test API)──┐
                                 ▼
extract.py ── baseline lists + /v1/events (incremental) ──► data/lake (JSONL, Hive-partitioned)
                                                               │
                                     dbt-duckdb: sources read the lake with read_json
                                                               ▼
                         staging ─► intermediate (change stream) ─► marts (SCD2 dims + fact)
```

### Extraction (`src/stripe_scd/extract.py`)

- **Baseline:** list all objects of each of the five entities (auto-pagination), taken on the
  first run only (or on an explicit `python -m stripe_scd.extract rebaseline`), written to
  `data/lake/entity=<name>/kind=baseline/dt=YYYY-MM-DD/run_id=<uuid>/part-0000.jsonl`.
  Each line is the raw object plus `_extracted_at` and `_run_id`. Stripe's list
  endpoints exclude objects that belong to a test clock, so in the committed fixtures the
  baseline holds only products and prices; customers, subscriptions and invoices appear
  only through events. A baseline row is
  the object's state *at extraction time*, so it is only used to fill in history the
  event log cannot (rule below).
- **Events:** `GET /v1/events` filtered to the relevant types, `created[gte]` from a
  watermark minus an overlap window (default 1 hour), written to
  `entity=events/kind=incremental/dt=.../run_id=.../`. Duplicates from the overlap
  are expected and removed downstream by event id. Each event line carries `_api_rank`,
  its 0-based position in the API listing of its run (Stripe lists newest first).
- **Watermark:** `data/state/watermark.json`, updated only after the files are
  fully written (write to temp, then rename). Rerunning a run is safe. Extracts must not
  run concurrently.
- **Backfill:** `python -m stripe_scd.extract backfill --since <date>` re-reads events for a past
  range (bounded by Stripe's 30-day event retention) into new partitions; dedup
  downstream makes it idempotent.
- Retries with backoff on 429/5xx via the SDK's `max_network_retries`.

### Simulator (`src/stripe_scd/simulate.py`)

Creates products and prices, a set of customers, and subscriptions; then applies a
scripted series of changes: address/email changes, plan upgrades and downgrades,
price changes (new price, old one archived), cancellations, a deleted customer, and
failed payments using Stripe test cards. Uses test clocks where needed to advance
time and generate invoices. Seeded so runs are repeatable in shape.

### Fixture lake (`fixtures/lake/`)

A committed, anonymised capture of one simulator + extract run, plus hand-made
files for edge cases (names, emails, phones, addresses and tax ids are deterministic
fakes; the account id and the fragment of it that Stripe embeds in object ids are
replaced with placeholders): an event delivered in a later run than a newer event
(out-of-order), a duplicate event across overlapping runs, an update that changes
no tracked column, and a delete. `make demo` points dbt at this lake.

### dbt models

- **Sources:** external sources over the lake globs (`read_json` with
  `hive_partitioning=true`).
- **Staging:** `stg_stripe__baseline` (baseline rows of all entities) and
  `stg_stripe__events` (deduped on event id, keeping first load; event types the
  pipeline does not model are dropped). Flatten and type
  columns; money in minor units as integers plus currency.
- **Event order key.** Events are ordered by `event.created`, then a lifecycle
  `type_rank` (`*.created` < `*.updated` < `invoice.finalized` < `invoice.payment_failed`
  < `invoice.paid` / `voided` / `marked_uncollectible` < `*.deleted`), then run, then
  position in Stripe's listing (`_api_rank`, higher is older). Event ids are not
  chronological and events have second resolution; Stripe sometimes lists same-second
  events out of order, so the type rank decides them. If several versions share a
  second, only the last one is kept.
- **Intermediate** (`int_<entity>__changes` for customers, subscriptions, prices and
  products; `int_invoice__latest` for invoices): the change stream per entity, with
  `changed_at`, `source` (event / baseline / inferred), `is_deleted`,
  `history_complete`, and `row_hash` = hash of the tracked columns (listed per
  entity in model YAML). Consecutive rows with the same hash for the same id
  collapse into one. Which rows go in, per object id:
  - **Has a `*.created` event in the lake:** events only, each event's
    `data.object` dated by `event.created`. Baseline ignored.
    `history_complete = true`.
  - **No created event, but has later events** (object older than the 30-day
    event window): the earliest held event's `data.object` with its
    `data.previous_attributes` applied back gives the state before that event;
    that state is dated from the object's `created` (`source = inferred`). Events
    follow as normal. `history_complete = false`, since earlier unseen changes may
    exist.
  - **No events at all:** the baseline row, dated from the object's `created`
    (`source = baseline`), `history_complete = false`.
  Events always win over the baseline; the baseline never adds a version where
  events exist.
  `int_invoice__latest` keeps one row per invoice (its latest state by the same order key)
  with `invoice_created_at` (real time of the invoice's first event, else the object's
  `created`) and `invoice_date` (the object's own `created`, which is simulated clock
  time for test-clock invoices).
- **Marts, SCD2 dims** (`dim_customer`, `dim_subscription`, `dim_price`, `dim_product`): columns
  `<entity>_sk` (hash of id + valid_from), natural id, tracked attributes,
  `valid_from`, `valid_to` (null for current), `is_current`, `is_deleted`,
  `history_complete`, `row_hash`, `_loaded_at`.
  - Incremental with `delete+insert` keyed on natural id: find ids that have new
    change rows since the last load (by `_loaded_at`), rebuild those ids' whole
    version chains from the intermediate model, replace them. This is how late and
    out-of-order events end up in the right place.
  - `dbt build --full-refresh` rebuilds everything from the lake.
  - Delete events (`customer.deleted`, `product.deleted`) close the last version
    and add a final version with `is_deleted = true`, `is_current = true`,
    `valid_to` null. So every id always has exactly one current row and no gaps.
  - A cancelled subscription (`customer.subscription.deleted` in Stripe's naming)
    is an ordinary status change to `canceled`, not a delete. Prices are archived
    (`active = false`), also an ordinary change.
- **`dim_product`** is a fourth SCD2 dimension, built the same way. `dim_price`
  tracks price attributes and `product_id`; product changes do not create price
  versions. `dim_subscription` tracks `customer_id` among its columns.
- **Fact** `fct_invoice_line`: one row per invoice line item (latest state of
  the invoice). Columns: invoice id and line id, invoice status, currency, line
  amount, proration flag, period start/end, `invoice_created_at`, `invoice_date`,
  `price_id`, `product_id`, `is_adhoc_price`, plus `customer_sk`, `subscription_sk`
  (null for one-off invoices), `price_sk` and `product_sk`. Each `_sk` is chosen by
  `valid_from <= invoice_created_at < coalesce(valid_to, infinity)`, where
  `invoice_created_at` is the real time of the invoice's first event (matching the
  dimensions' real-time `valid_from`); Stripe's own date is kept as `invoice_date`.
  An invoice earlier than an id's first version joins that id's earliest version; one
  issued after a customer was deleted or a subscription cancelled joins to that final
  version. Inline `price_data` prices and their products never emit events, so they have
  no dimension row: such lines keep `price_id` / `product_id`, are flagged
  `is_adhoc_price`, and have null `price_sk` (and null `product_sk` unless the product
  exists in `dim_product`).
  Invoice lines are taken from the invoice object's embedded `lines`, paging
  through `/v1/invoices/{id}/lines` when `has_more` is true.

### Tests

- pytest: extractor against recorded API responses (no network), key-prefix guard,
  watermark/overlap logic, atomic writes.
- dbt data tests: not_null/unique on surrogate keys; unique (id, valid_from);
  exactly one current row per id; no overlapping or gapped windows per id
  (custom generic test); `valid_from < valid_to`; fact foreign keys resolve.
- dbt unit tests on the SCD2 dims: out-of-order event, duplicate event, no-op
  update, delete, and a rerun producing identical output.
- An idempotency check in CI: run `dbt build` twice, compare dim tables.

### CI (GitHub Actions)

On push/PR: `ruff`, `pytest`, `dbt build` on the fixture lake, idempotency check.
No secrets needed.

### README

Plain intro, quick start (`make demo`), then Mermaid diagrams:

1. Architecture: Stripe, extractor, lake, dbt layers, marts.
2. dbt lineage: sources, staging, intermediate, marts.
3. Star schema (ER diagram): `fct_invoice_line` with the four SCD2 dimensions.
4. SCD2 timeline for one example customer (plan upgrade, address change, late
   event inserted in the middle, delete), shown as a diagram plus the resulting
   table rows.

Then a "How it handles…" section: late/out-of-order events, duplicates, reruns,
backfills, deletes, the 30-day event retention limit, and why not dbt snapshots.
Finally, how to run against your own Stripe test account.

## Decisions taken while building

- Tracked-column lists per entity live in the `int_*__changes` models; the change
  hash and SCD2 chaining are shared macros (`stripe_change_stream`, `scd2_from_changes`).
- The simulator uses test clocks to generate invoices. Stripe stamps events with real
  time even for test-clock objects, while the objects' own `created` is simulated time.
  Dimensions are dated by `event.created` (real time), and the fact joins on
  `invoice_created_at` for the same reason.
- Incremental dimension builds pick ids by the maximum load time already in each
  dimension, so extracts must not run concurrently.
- Same-second events are ordered by lifecycle rank, so for example `invoice.updated`
  sorts before `invoice.payment_failed` even if the API listed them the other way.
