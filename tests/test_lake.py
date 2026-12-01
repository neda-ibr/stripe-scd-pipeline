import json
from datetime import UTC, datetime

import pytest

from stripe_scd.lake import (
    baseline_complete,
    has_baseline,
    mark_baseline_complete,
    read_watermark,
    write_partition,
    write_watermark,
)

NOW = datetime(2026, 12, 1, 9, 30, tzinfo=UTC)


def test_writes_hive_path_and_metadata(tmp_path):
    t = datetime(2026, 12, 1, 9, 30, tzinfo=UTC)
    p = write_partition(tmp_path, "customers", "baseline", [{"id": "cus_1"}], "r1", t)
    assert (
        p
        == tmp_path
        / "entity=customers/kind=baseline/dt=2026-12-01/run_id=r1/part-0000.jsonl"
    )
    row = json.loads(p.read_text().splitlines()[0])
    assert row == {
        "id": "cus_1",
        "_extracted_at": "2026-12-01T09:30:00Z",
        "_run_id": "r1",
    }


def test_empty_records_write_nothing(tmp_path):
    assert write_partition(tmp_path, "events", "incremental", [], "r1", NOW) is None
    assert not any(tmp_path.rglob("*.jsonl"))


def test_failed_write_leaves_no_partition_and_no_watermark(tmp_path):
    def boom():
        yield {"id": "evt_1"}
        raise RuntimeError("network died")

    with pytest.raises(RuntimeError):
        write_partition(tmp_path, "events", "incremental", boom(), "r1", NOW)
    assert not list(tmp_path.glob("entity=*/**/*.jsonl"))
    assert not any((tmp_path / ".tmp").iterdir())
    assert read_watermark(tmp_path / "state") is None


def test_watermark_roundtrip(tmp_path):
    write_watermark(tmp_path, 1764580000)
    assert read_watermark(tmp_path) == 1764580000


def test_existing_run_dir_is_never_overwritten(tmp_path):
    write_partition(tmp_path, "events", "incremental", [{"id": "evt_1"}], "r1", NOW)
    with pytest.raises(FileExistsError):
        write_partition(tmp_path, "events", "incremental", [{"id": "evt_2"}], "r1", NOW)


def test_has_baseline_detects_only_baseline_partitions(tmp_path):
    assert not has_baseline(tmp_path)
    write_partition(tmp_path, "customers", "incremental", [{"id": "cus_1"}], "r1", NOW)
    assert not has_baseline(tmp_path)
    write_partition(tmp_path, "customers", "baseline", [{"id": "cus_1"}], "r2", NOW)
    assert has_baseline(tmp_path)


def test_baseline_marker_roundtrip(tmp_path):
    assert not baseline_complete(tmp_path)
    mark_baseline_complete(tmp_path, "r1", NOW)
    assert baseline_complete(tmp_path)
    data = json.loads((tmp_path / "_baseline_complete.json").read_text())
    assert data == {"run_id": "r1", "completed_at": "2026-12-01T09:30:00Z"}
    assert not list(tmp_path.glob("entity=*/**/*"))
    assert not list(tmp_path.glob(".baseline-*"))


def test_decimal_values_are_written_as_strings(tmp_path):
    import json
    from datetime import UTC, datetime
    from decimal import Decimal

    from stripe_scd.lake import write_partition

    path = write_partition(
        tmp_path,
        "prices",
        "baseline",
        [{"id": "price_1", "unit_amount_decimal": Decimal(1900)}],
        "r1",
        datetime(2026, 12, 1, tzinfo=UTC),
    )
    row = json.loads(path.read_text())
    assert row["unit_amount_decimal"] == "1900"
