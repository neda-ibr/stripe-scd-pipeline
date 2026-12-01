"""The fixture lake's events sort into business order with the documented key."""

import json
from collections import defaultdict
from pathlib import Path

LAKE = Path(__file__).parent.parent / "fixtures" / "lake"


def _events():
    rows = []
    for f in sorted(LAKE.glob("entity=events/**/*.jsonl")):
        for line in f.read_text().splitlines():
            rows.append(json.loads(line))
    return rows


# Mirrors the ordering key documented in fixtures/README.md.
_TYPE_RANK = {
    "invoice.finalized": 2,
    "invoice.payment_failed": 3,
    "invoice.paid": 4,
    "invoice.voided": 4,
    "invoice.marked_uncollectible": 4,
}


_SUFFIX_RANK = {"created": 0, "updated": 1, "deleted": 5}


def _type_rank(event_type):
    if event_type in _TYPE_RANK:
        return _TYPE_RANK[event_type]
    suffix = event_type.rsplit(".", 1)[-1]
    if suffix not in _SUFFIX_RANK:
        raise ValueError(f"no type rank for event type {event_type}")
    return _SUFFIX_RANK[suffix]


def _key(e):
    return (e["created"], _type_rank(e["type"]), e["_run_id"], -e["_api_rank"])


def test_fixture_event_order_is_business_order():
    by_object = defaultdict(list)
    for e in _events():
        obj = e["data"]["object"]
        if obj.get("object") in (
            "customer",
            "subscription",
            "invoice",
            "product",
            "price",
        ):
            by_object[obj["id"]].append(e)
    assert by_object
    for oid, evs in by_object.items():
        ordered = sorted(evs, key=_key)
        types = [e["type"] for e in ordered]
        assert types[0].endswith(".created"), (oid, types)
        if any(t.endswith(".deleted") for t in types):
            first_del = next(i for i, t in enumerate(types) if t.endswith(".deleted"))
            assert all(t.endswith(".deleted") for t in types[first_del:]), (oid, types)

    same_second = [e for e in by_object["in_1UhsABXAMPLEacctepGkmeuM"]]
    assert [e["type"] for e in sorted(same_second, key=_key)] == [
        "invoice.created",
        "invoice.finalized",
        "invoice.paid",
    ]


def test_every_fixture_event_has_rank():
    for e in _events():
        assert isinstance(e["_api_rank"], int)
