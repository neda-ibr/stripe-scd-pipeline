import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from stripe_scd import extract
from stripe_scd.config import LiveKeyError
from stripe_scd.extract import (
    BASELINE_ENTITIES,
    EVENT_TYPES,
    extract_baseline,
    extract_events,
    full_invoice,
    run,
)
from stripe_scd.lake import baseline_complete, read_watermark, write_watermark
from tests.fakes import FakeSource

API_FIXTURES = Path(__file__).parent / "fixtures" / "api"
NOW = datetime(2026, 12, 1, 9, 30, tzinfo=UTC)
NEWEST = 1764600300


def _event_rows(root):
    files = list(root.glob("entity=events/**/*.jsonl"))
    return [json.loads(line) for f in files for line in f.read_text().splitlines()]


def test_baseline_lists_all_subscription_statuses(tmp_path):
    src = FakeSource.from_dir(API_FIXTURES)
    extract_baseline(src, tmp_path, "r1", NOW)
    assert src.calls["subscriptions"][0]["status"] == "all"


def test_baseline_writes_one_partition_per_entity(tmp_path):
    counts = extract_baseline(FakeSource.from_dir(API_FIXTURES), tmp_path, "r1", NOW)
    assert set(counts) == set(BASELINE_ENTITIES)
    assert counts["customers"] == 2
    for entity in BASELINE_ENTITIES:
        assert (
            len(list(tmp_path.glob(f"entity={entity}/kind=baseline/**/*.jsonl"))) == 1
        )


def test_event_types_within_stripe_limit():
    assert len(EVENT_TYPES) == 19


def test_events_use_watermark_minus_overlap(tmp_path):
    write_watermark(tmp_path / "s", 10_000)
    src = FakeSource.from_dir(API_FIXTURES)
    extract_events(src, tmp_path, tmp_path / "s", "r2", NOW)
    assert src.calls["events"][0]["created"] == {"gte": 10_000 - 3600}
    assert src.calls["events"][0]["types"] == list(EVENT_TYPES)


def test_events_without_watermark_have_no_created_filter(tmp_path):
    src = FakeSource.from_dir(API_FIXTURES)
    extract_events(src, tmp_path, tmp_path / "s", "r2", NOW)
    assert "created" not in src.calls["events"][0]


def test_watermark_advances_to_newest_event(tmp_path):
    src = FakeSource.from_dir(API_FIXTURES)
    assert extract_events(src, tmp_path, tmp_path / "s", "r2", NOW) == 3
    assert read_watermark(tmp_path / "s") == NEWEST
    assert len(_event_rows(tmp_path)) == 3


def test_no_events_writes_nothing(tmp_path):
    src = FakeSource(events=[])
    assert extract_events(src, tmp_path, tmp_path / "s", "r3", NOW) == 0
    assert not list(tmp_path.glob("entity=events/**/*.jsonl"))
    assert read_watermark(tmp_path / "s") is None


def test_backfill_does_not_move_watermark_back(tmp_path):
    write_watermark(tmp_path / "s", NEWEST + 5000)
    src = FakeSource.from_dir(API_FIXTURES)
    extract_events(src, tmp_path, tmp_path / "s", "r4", NOW, since=1000)
    assert src.calls["events"][0]["created"] == {"gte": 1000}
    assert read_watermark(tmp_path / "s") == NEWEST + 5000


def test_backfill_sets_watermark_when_none(tmp_path):
    src = FakeSource.from_dir(API_FIXTURES)
    extract_events(src, tmp_path, tmp_path / "s", "r4", NOW, since=1000)
    assert read_watermark(tmp_path / "s") == NEWEST


def test_watermark_not_advanced_when_write_fails(tmp_path):
    def boom():
        yield {"id": "evt_1", "created": 5, "type": "customer.created", "data": {}}
        raise RuntimeError("network down")

    write_watermark(tmp_path / "s", 100)
    src = FakeSource(events_iter=boom)
    with pytest.raises(RuntimeError):
        extract_events(src, tmp_path, tmp_path / "s", "r5", NOW)
    assert read_watermark(tmp_path / "s") == 100
    assert not list(tmp_path.glob("entity=events/**/*.jsonl"))


def test_invoice_lines_are_paged_in_full():
    inv = {"id": "in_1", "lines": {"data": [{"id": "il_1"}], "has_more": True}}
    src = FakeSource(lines={"in_1": [{"id": "il_1"}, {"id": "il_2"}]})
    out = full_invoice(src, inv)
    assert [x["id"] for x in out["lines"]["data"]] == ["il_1", "il_2"]
    assert out["lines"]["has_more"] is False


def test_invoice_without_more_lines_untouched():
    inv = {"id": "in_1", "lines": {"data": [{"id": "il_1"}], "has_more": False}}
    assert full_invoice(FakeSource(), inv) == inv


def test_event_invoice_objects_get_all_lines(tmp_path):
    src = FakeSource.from_dir(API_FIXTURES)
    extract_events(src, tmp_path, tmp_path / "s", "r6", NOW)
    inv = next(r for r in _event_rows(tmp_path) if r["type"] == "invoice.paid")
    assert [x["id"] for x in inv["data"]["object"]["lines"]["data"]] == ["il_a", "il_b"]


def test_baseline_invoices_get_all_lines(tmp_path):
    src = FakeSource(
        invoices=[{"id": "in_9", "lines": {"data": [{"id": "a"}], "has_more": True}}],
        lines={"in_9": [{"id": "a"}, {"id": "b"}]},
    )
    extract_baseline(src, tmp_path, "r1", NOW)
    f = next(tmp_path.glob("entity=invoices/**/*.jsonl"))
    assert len(json.loads(f.read_text())["lines"]["data"]) == 2


def test_cli_refuses_live_key(monkeypatch):
    monkeypatch.setenv("STRIPE_API_KEY", "sk_live_x")
    with pytest.raises(LiveKeyError):
        extract.main(["run"])


def test_partial_baseline_failure_is_retaken_on_next_run(tmp_path):
    class Flaky(FakeSource):
        fail = True

        def list_objects(self, entity, params):
            if entity == "invoices" and self.fail:
                raise RuntimeError("boom")
            return super().list_objects(entity, params)

    src = Flaky.from_dir(API_FIXTURES)
    with pytest.raises(RuntimeError):
        run(src, tmp_path, tmp_path / "s", "r1", NOW)
    assert not baseline_complete(tmp_path)
    assert list(tmp_path.glob("entity=customers/kind=baseline/**/*.jsonl"))

    src.fail = False
    src.calls.clear()
    counts, _ = run(src, tmp_path, tmp_path / "s", "r2", NOW)
    assert set(src.calls) >= set(BASELINE_ENTITIES)
    assert counts is not None
    assert baseline_complete(tmp_path)


def test_complete_baseline_is_not_repeated(tmp_path):
    src = FakeSource.from_dir(API_FIXTURES)
    run(src, tmp_path, tmp_path / "s", "r1", NOW)
    src.calls.clear()
    counts, _ = run(src, tmp_path, tmp_path / "s", "r2", NOW)
    assert counts is None
    assert "customers" not in src.calls


def test_cli_rejects_malformed_since(monkeypatch):
    monkeypatch.setenv("STRIPE_API_KEY", "sk_test_x")
    with pytest.raises(SystemExit):
        extract.main(["backfill", "--since", "yesterday"])


def test_events_carry_api_rank_in_listing_order(tmp_path):
    events = [
        {
            "id": f"evt_{i}",
            "created": 100,
            "type": "customer.updated",
            "data": {"object": {}},
        }
        for i in range(3)
    ]
    src = FakeSource(events_iter=lambda: iter(events))
    extract_events(src, tmp_path, tmp_path / "s", "r1", NOW)
    rows = _event_rows(tmp_path)
    assert [(r["id"], r["_api_rank"]) for r in rows] == [
        ("evt_0", 0),
        ("evt_1", 1),
        ("evt_2", 2),
    ]
