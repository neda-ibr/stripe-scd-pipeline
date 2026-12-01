"""Extract Stripe test-mode data into the JSONL lake.

``extract_baseline`` snapshots the current state of each entity;
``extract_events`` appends the event stream incrementally, guarded by a
watermark that only advances after a partition is safely written.
"""

import argparse
import sys
from collections.abc import Iterable, Iterator
from datetime import UTC, datetime
from pathlib import Path

from dotenv import load_dotenv

from stripe_scd.config import lake_root, load_api_key, state_dir
from stripe_scd.lake import (
    baseline_complete,
    mark_baseline_complete,
    read_watermark,
    write_partition,
    write_watermark,
)
from stripe_scd.source import StripeApiSource, StripeSource

BASELINE_ENTITIES = ("customers", "products", "prices", "subscriptions", "invoices")
BASELINE_PARAMS = {"subscriptions": {"status": "all"}}

EVENT_TYPES = (
    "customer.created",
    "customer.updated",
    "customer.deleted",
    "product.created",
    "product.updated",
    "product.deleted",
    "price.created",
    "price.updated",
    "price.deleted",
    "customer.subscription.created",
    "customer.subscription.updated",
    "customer.subscription.deleted",
    "invoice.created",
    "invoice.updated",
    "invoice.finalized",
    "invoice.paid",
    "invoice.payment_failed",
    "invoice.voided",
    "invoice.marked_uncollectible",
)


def full_invoice(src: StripeSource, invoice: dict) -> dict:
    """Return ``invoice`` with every line item, paging past the embedded first page."""
    lines = invoice.get("lines") or {}
    if not lines.get("has_more"):
        return invoice
    all_lines = list(src.list_invoice_lines(invoice["id"]))
    return {**invoice, "lines": {**lines, "data": all_lines, "has_more": False}}


def _with_full_invoices(src: StripeSource, rows: Iterable[dict]) -> Iterator[dict]:
    for row in rows:
        yield full_invoice(src, row)


def _counted(rows: Iterable[dict], counter: dict) -> Iterator[dict]:
    for row in rows:
        counter["n"] += 1
        yield row


def extract_baseline(
    src: StripeSource, root: Path, run_id: str, now: datetime
) -> dict[str, int]:
    """Write one baseline partition per entity; return rows written per entity.

    The completion marker is written only after every entity succeeded.
    """
    counts: dict[str, int] = {}
    for entity in BASELINE_ENTITIES:
        rows = src.list_objects(entity, dict(BASELINE_PARAMS.get(entity, {})))
        if entity == "invoices":
            rows = _with_full_invoices(src, rows)
        counter = {"n": 0}
        write_partition(root, entity, "baseline", _counted(rows, counter), run_id, now)
        counts[entity] = counter["n"]
    mark_baseline_complete(root, run_id, now)
    return counts


def extract_events(
    src: StripeSource,
    root: Path,
    state: Path,
    run_id: str,
    now: datetime,
    since: int | None = None,
    overlap_seconds: int = 3600,
) -> int:
    """Write new events as one partition and advance the watermark; return row count."""
    previous = read_watermark(state)
    params: dict = {"types": list(EVENT_TYPES)}
    if since is not None:
        params["created"] = {"gte": since}
    elif previous is not None:
        params["created"] = {"gte": previous - overlap_seconds}

    seen = {"n": 0, "max": None}

    def stream() -> Iterator[dict]:
        # Stripe lists newest first; a higher rank therefore means older. The rank
        # breaks ties between events created in the same second.
        for rank, event in enumerate(src.list_objects("events", params)):
            obj = (event.get("data") or {}).get("object")
            if isinstance(obj, dict) and obj.get("object") == "invoice":
                event = {
                    **event,
                    "data": {**event["data"], "object": full_invoice(src, obj)},
                }
            event = {**event, "_api_rank": rank}
            seen["n"] += 1
            created = event.get("created")
            if created is not None and (seen["max"] is None or created > seen["max"]):
                seen["max"] = created
            yield event

    path = write_partition(root, "events", "incremental", stream(), run_id, now)
    if path is None or seen["max"] is None:
        return seen["n"]
    newest = seen["max"] if previous is None else max(previous, seen["max"])
    write_watermark(state, newest)
    return seen["n"]


def _run_id(now: datetime) -> str:
    return now.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")


def run(
    src: StripeSource, root: Path, state: Path, run_id: str, now: datetime
) -> tuple[dict[str, int] | None, int]:
    """Baseline if no complete one exists, then events."""
    counts = None
    if not baseline_complete(root):
        counts = extract_baseline(src, root, run_id, now)
    return counts, extract_events(src, root, state, run_id, now)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="stripe_scd.extract")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("run", help="baseline if none is complete, then new events")
    backfill = sub.add_parser("backfill", help="re-read events since a date")
    backfill.add_argument("--since", required=True, help="YYYY-MM-DD (UTC)")
    sub.add_parser("rebaseline", help="write a fresh baseline snapshot")
    args = parser.parse_args(argv)

    since = None
    if args.command == "backfill":
        try:
            since = int(
                datetime.strptime(args.since, "%Y-%m-%d")
                .replace(tzinfo=UTC)
                .timestamp()
            )
        except ValueError:
            parser.error(f"--since must be YYYY-MM-DD, got {args.since!r}")

    load_dotenv()
    api_key = load_api_key()  # key guard runs before any client is built

    root, state = lake_root(), state_dir()
    now = datetime.now(UTC)
    run_id = _run_id(now)
    src = StripeApiSource(api_key)

    if args.command == "run":
        counts, n = run(src, root, state, run_id, now)
        if counts is not None:
            print(f"baseline: {counts}")
        print(f"events: {n}")
    elif args.command == "rebaseline":
        print(f"baseline: {extract_baseline(src, root, run_id, now)}")
    else:
        print(f"events: {extract_events(src, root, state, run_id, now, since=since)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
