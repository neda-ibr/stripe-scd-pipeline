# Stripe SCD2 pipeline

Stripe test-mode billing data, landed raw as JSONL, modelled with dbt and DuckDB into
slowly changing dimensions (SCD Type 2) plus an invoice-line fact table.

History is dated by when a change happened in Stripe, not by when the pipeline ran.
It is built from Stripe's event log, so late, duplicate and out-of-order events end up
in the right place, reruns give the same result, and everything can be rebuilt from the
raw lake. Test mode only: the extractor and simulator refuse any key that is not
`sk_test_` or `rk_test_`.

## Quick start

No Stripe account needed. The repo ships an anonymised fixture lake.

```bash
make install demo     # uv sync, then build everything on the fixtures and print a history
make test             # pytest + ruff
make check            # incremental builds must equal a full refresh
```

Requires [uv](https://docs.astral.sh/uv/) (Python 3.12). `make demo` runs
`dbt build --full-refresh` (116 nodes: models, data tests, unit tests) against
`fixtures/lake` into `warehouse.duckdb`.

`make check` builds the lake without the late-arriving edge runs, adds them, runs
incremental builds, and proves the five marts equal a full refresh on the complete lake.
It also fails if the late data did not change `dim_customer`.

## Architecture

```mermaid
flowchart LR
    SIM["simulate<br/>creates and changes test data"] --> API["Stripe test API"]
    API --> EXT["extract<br/>baseline + events"]
    EXT --> BASE[("lake: baseline<br/>list endpoints")]
    EXT --> EVT[("lake: events<br/>incremental runs")]
    BASE --> STG["dbt staging<br/>typed, deduped"]
    EVT --> STG
    STG --> INT["dbt intermediate<br/>change streams"]
    INT --> MART["dbt marts<br/>SCD2 dims + fact"]
```

The lake is Hive-partitioned JSONL:
`entity=<name>/kind=baseline|incremental/dt=YYYY-MM-DD/run_id=<id>/part-0000.jsonl`.
dbt reads it directly with DuckDB `read_json`.

## dbt lineage

```mermaid
flowchart LR
    L1[("lake baseline")] --> SB["stg_stripe__baseline"]
    L2[("lake events")] --> SE["stg_stripe__events"]

    SB --> IC["int_customer__changes"]
    SE --> IC
    SB --> IS["int_subscription__changes"]
    SE --> IS
    SB --> IP["int_price__changes"]
    SE --> IP
    SB --> IR["int_product__changes"]
    SE --> IR
    SB --> II["int_invoice__latest"]
    SE --> II

    IC --> DC["dim_customer"]
    IS --> DS["dim_subscription"]
    IP --> DP["dim_price"]
    IR --> DR["dim_product"]

    II --> F["fct_invoice_line"]
    DC --> F
    DS --> F
    DP --> F
    DR --> F
```

The four `int_*__changes` models share one macro (`stripe_change_stream`): it lists the
tracked columns per entity, hashes them, and drops rows that change nothing. A second
macro (`scd2_from_changes`) turns a change stream into versions with `valid_from` and
`valid_to`.

## Star schema

```mermaid
erDiagram
    fct_invoice_line }o--|| dim_customer : customer_sk
    fct_invoice_line }o--o| dim_subscription : subscription_sk
    fct_invoice_line }o--o| dim_price : price_sk
    fct_invoice_line }o--o| dim_product : product_sk

    fct_invoice_line {
        string invoice_line_id PK
        string invoice_id
        string invoice_status
        timestamptz invoice_created_at "real time of first event"
        timestamptz invoice_date "Stripe clock date"
        string currency
        bigint amount "minor units"
        boolean is_proration
        timestamptz period_start
        timestamptz period_end
        string price_id "natural id kept"
        string product_id "natural id kept"
        boolean is_adhoc_price
        string customer_sk FK
        string subscription_sk FK
        string price_sk FK
        string product_sk FK
    }
    dim_customer {
        string customer_sk PK
        string customer_id "natural id"
        string email "tracked"
        string name "tracked"
        string address_city "tracked"
        timestamptz valid_from "SCD2"
        timestamptz valid_to "SCD2, null if current"
        boolean is_current "SCD2"
        boolean is_deleted
        boolean history_complete
    }
    dim_subscription {
        string subscription_sk PK
        string subscription_id "natural id"
        string customer_id "tracked"
        string status "tracked"
        string primary_price_id "tracked"
        timestamptz valid_from "SCD2"
        timestamptz valid_to "SCD2, null if current"
        boolean is_current "SCD2"
        boolean is_deleted
        boolean history_complete
    }
    dim_price {
        string price_sk PK
        string price_id "natural id"
        string product_id "tracked"
        bigint unit_amount "tracked"
        boolean active "tracked"
        timestamptz valid_from "SCD2"
        timestamptz valid_to "SCD2, null if current"
        boolean is_current "SCD2"
        boolean is_deleted
        boolean history_complete
    }
    dim_product {
        string product_sk PK
        string product_id "natural id"
        string name "tracked"
        boolean active "tracked"
        timestamptz valid_from "SCD2"
        timestamptz valid_to "SCD2, null if current"
        boolean is_current "SCD2"
        boolean is_deleted
        boolean history_complete
    }
```

The `_sk` is `md5(id || '|' || valid_from)`. Each fact row stores the `_sk` of the
dimension version that was in force at `invoice_created_at`
(`valid_from <= ts < coalesce(valid_to, infinity)`). An invoice earlier than an id's first
version (timestamps are second-resolution) joins that id's earliest version. Only the main tracked columns are
drawn; see `dbt/models/intermediate/` for the full lists.

## Example: one customer's history

Customer `cus_VjKpPufKlejjxa` from the fixtures. Versions are seconds apart because the
simulator runs fast. The red bar is the late event: it was delivered in a later run than
the events around it, and it still lands between the two versions it belongs to.

```mermaid
gantt
    title dim_customer versions of cus_VjKpPufKlejjxa (UTC)
    dateFormat HH:mm:ss
    axisFormat %H:%M:%S
    section Versions
    1 Rivertown 65             :v1, 14:35:46, 14:35:47
    2 Lateford (late event)    :crit, v2, 14:35:47, 14:35:48
    3 Rivertown 65             :v3, 14:35:48, 14:36:01
    4 Rivertown 65, usd        :v4, 14:36:01, 14:36:59
    5 Westmere 99 (current)    :active, v5, 14:36:59, 14:37:30
```

Output of `make demo`:

```text
valid_from                 valid_to                   address_city  currency  email                            is_current
-------------------------  -------------------------  ------------  --------  -------------------------------  ----------
2026-12-01 14:35:46+00:00  2026-12-01 14:35:47+00:00  Rivertown 65            hazel.calloway.2061@example.com  False     
2026-12-01 14:35:47+00:00  2026-12-01 14:35:48+00:00  Lateford                hazel.calloway.2061@example.com  False     
2026-12-01 14:35:48+00:00  2026-12-01 14:36:01+00:00  Rivertown 65            hazel.calloway.2061@example.com  False     
2026-12-01 14:36:01+00:00  2026-12-01 14:36:59+00:00  Rivertown 65  usd       hazel.calloway.2061@example.com  False     
2026-12-01 14:36:59+00:00                             Westmere 99   usd       hazel.calloway.2061@example.com  True      
```

Version 3 equals version 1 because the hand-made late event (Lateford) sits between
them: the real event at 14:35:48 changed only untracked fields, so on its own it would
collapse into version 1 and add no row. Rows 3 and 4 differ only by `currency`, which
Stripe sets once the customer is billed.
The last bar has no `valid_to`; its drawn end is only for the chart.

## How it handles...

- **Late or out-of-order events.** Events are ordered by a fixed key (see Design decisions),
  not by arrival. A late event changes the id's change stream, so that id's whole chain is
  rebuilt and the event slots into place. Shown above.
- **Duplicates.** Events are deduped on event id, keeping the first load. The extractor
  re-reads a one-hour overlap on every run, so duplicates are expected.
- **No-op updates.** Versions are made from a hash of the tracked columns. An update that
  changes none of them (for example only `metadata`) adds no version.
- **Unknown event types.** Event types the pipeline does not model (such as
  `invoiceitem.created`) are dropped in staging and change nothing.
- **Reruns.** The same lake always builds the same marts. The watermark moves only after
  all files of a run are written. A baseline counts as complete only when its
  `_baseline_complete.json` marker exists, so a crashed baseline is retaken.
- **Backfills.** `uv run python -m stripe_scd.extract backfill --since YYYY-MM-DD`
  re-reads events into new partitions. Dedup makes it safe to overlap earlier runs.
- **Deletes vs cancellations.** A deleted customer or product gets a final version with
  `is_deleted = true`, so every id has exactly one current row and no gaps. A cancelled
  subscription is an ordinary status change, and an archived price is `active = false`.
- **Full rebuild.** `make demo` rebuilds all history from the fixture lake. For your own
  lake, run this from the repo root, with `LAKE_ROOT` and `DUCKDB_PATH` set (as `make demo`
  does):
  `uv run dbt build --full-refresh --profiles-dir dbt --project-dir dbt`.

## Design decisions

**Event log, not dbt snapshots.** A snapshot dates a change by when it ran, and a missed
run gives wrong dates. Stripe objects have no "updated at" field, and history cannot be
rebuilt from raw data. Each `*.created`, `*.updated` and `*.deleted` event carries the
full object, so it can be a version dated by the event.

**Real event time.** Stripe stamps events with real time, even for objects on a test
clock, while those objects' own `created` is simulated time. Dimensions are therefore
dated by real event time. `fct_invoice_line` joins on `invoice_created_at` (the real time
of the invoice's first event). Stripe's own date is kept as `invoice_date`.

**Event order key.** `event.created` ascending, then lifecycle rank
(`created` < `updated` < `invoice.finalized` < `invoice.payment_failed` <
`invoice.paid` / `voided` / `marked_uncollectible` < `deleted`), then run, then position in
Stripe's listing. Events are second-resolution and event ids are not chronological. Stripe
also returned one invoice's paid, created and finalized events in the wrong order within a
single second (see `fixtures/README.md`), so a single timestamp or listing position is not
enough. If several versions share a second, only the last one is kept.

**Incremental re-chaining.** The dimensions are incremental with `delete+insert` keyed on
the natural id. Ids with change rows loaded since the last build get their whole version
chain rebuilt and replaced. Re-chaining a whole id is what lets a late event fix the
`valid_to` of its neighbour. `make check` proves this equals a full refresh.

**Lists miss test-clock objects.** The extractor lists all five entities for the
baseline, but Stripe's list endpoints exclude objects that belong to a test clock. The
simulator uses test clocks, so in the fixtures the baseline holds only products and
prices, and customers, subscriptions and invoices come from their `*.created` events
(`history_complete = true`). Against an account with ordinary objects the baseline
holds those too.

**Ad-hoc prices.** Inline `price_data` prices and products never emit events. The fact
keeps `price_id` and `product_id` and sets `is_adhoc_price`. Its `price_sk` is null, and
so is `product_sk` unless the product exists in `dim_product`; `customer_sk` still
resolves.

## Limitations

- **30-day event retention.** Stripe keeps events for 30 days. An object whose creation
  has aged out gets its earliest state inferred from the oldest held event, or from the
  baseline, and is marked `history_complete = false`. Earlier changes may be missing.
- **Second resolution.** Several changes in one second collapse to the last one.
- **Same-second ordering** uses a lifecycle rank, so for example `invoice.updated` sorts
  before `invoice.payment_failed` in the same second even if the API listed them the other
  way. This has no effect on the fixture results.
- **No concurrent extracts.** Incremental selection uses the maximum load time already in
  each dimension, so do not run two extracts at once.
- **Ad-hoc prices** have no dimension row (see above).
- Test mode only, DuckDB only, and only customers, products, prices, subscriptions and
  invoices.

## Fixtures

`fixtures/lake` is an anonymised capture of one simulator and extract run, plus small
hand-made edge-case runs (duplicate, late, no-op, unknown type). Values are fakes that
keep changes visible: Stripe account ids, the 10-character account fragment that Stripe
embeds in object ids (replaced by `XAMPLEacct`) and Stripe URLs are scrubbed, and a leak
guard fails the run on any email that is not `@example.com`, any account id, or a
configured real fragment that remains. Details are in `fixtures/README.md`; the design
is in [`docs/design.md`](docs/design.md).

## Run against your own Stripe test account

```bash
cp .env.example .env            # set STRIPE_API_KEY=sk_test_...
make simulate                   # creates and changes test data (seed 7, 9 customers)
make extract                    # baseline on first run, then new events
LAKE_ROOT=data/lake DUCKDB_PATH=warehouse.duckdb \
  uv run dbt build --profiles-dir dbt --project-dir dbt
```

Later runs of `make extract` read events since the watermark. Use
`uv run python -m stripe_scd.extract backfill --since YYYY-MM-DD` to re-read a range and
`rebaseline` for a fresh baseline snapshot. Real data stays out of git: `data/` is ignored.

## Project layout

```text
.
├── Makefile                      install, demo, test, check, simulate, extract
├── src/stripe_scd/
│   ├── config.py                 key guard (test keys only), paths
│   ├── simulate.py               creates and changes test data in Stripe
│   ├── extract.py                baseline + incremental events, watermark, backfill
│   ├── source.py, lake.py        Stripe source wrapper, atomic JSONL writes
│   └── anonymise.py              fake-but-realistic values for fixtures
├── dbt/
│   ├── models/staging/           stg_stripe__baseline, stg_stripe__events
│   ├── models/intermediate/      int_*__changes, int_invoice__latest
│   ├── models/marts/             dim_customer, dim_subscription, dim_price, dim_product,
│   │                             fct_invoice_line
│   ├── macros/                   stripe_change_stream, scd2_from_changes, lake reader
│   └── tests/                    singular and generic data tests
├── fixtures/lake/                anonymised lake used by make demo and CI
├── scripts/
│   ├── show_demo.py              row counts and one customer's history
│   ├── check_incremental_matches_full.py
│   └── anonymise_lake.py
└── tests/                        pytest, no network
```

## Licence

MIT. See `LICENSE`.
