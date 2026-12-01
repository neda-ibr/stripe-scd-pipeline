"""Atomic JSONL lake partitions and the extraction watermark.

A partition is written into a temp dir under ``<root>/.tmp/`` and renamed into
its ``run_id=`` directory only once complete, so readers never see a partial
run. Because the temp dir lives under ``.tmp`` it is never matched by
``entity=*`` globs.
"""

import json
import os
import shutil
import tempfile
from collections.abc import Iterable
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Literal


def _json_default(value: object) -> str:
    """The SDK parses decimal strings (unit_amount_decimal) into Decimal; keep the string."""
    if isinstance(value, Decimal):
        return str(value)
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


_WATERMARK_FILE = "watermark.json"


def _partition_dir(
    root: Path,
    entity: str,
    kind: str,
    dt: str,
    run_id: str,
) -> Path:
    return root / f"entity={entity}" / f"kind={kind}" / f"dt={dt}" / f"run_id={run_id}"


def write_partition(
    root: Path,
    entity: str,
    kind: Literal["baseline", "incremental"],
    records: Iterable[dict],
    run_id: str,
    extracted_at: datetime,
) -> Path | None:
    """Write ``records`` as one atomic partition and return its file path.

    Returns ``None`` (and writes nothing) when ``records`` is empty. Raises
    ``FileExistsError`` if the target ``run_id=`` directory already exists,
    since runs are never overwritten. ``extracted_at`` must be timezone-aware;
    its UTC value decides the ``dt=`` partition and the ``_extracted_at`` stamp.
    """
    if extracted_at.tzinfo is None:
        raise ValueError("extracted_at must be timezone-aware")
    utc = extracted_at.astimezone(UTC)
    dt = utc.strftime("%Y-%m-%d")
    stamp = utc.strftime("%Y-%m-%dT%H:%M:%SZ")

    target = _partition_dir(root, entity, kind, dt, run_id)
    if target.exists():
        raise FileExistsError(f"partition already exists: {target}")

    tmp_root = root / ".tmp"
    tmp_root.mkdir(parents=True, exist_ok=True)
    tmp_dir = Path(tempfile.mkdtemp(dir=tmp_root))
    try:
        part = tmp_dir / "part-0000.jsonl"
        count = 0
        with part.open("w", encoding="utf-8") as fh:
            for record in records:
                row = {**record, "_extracted_at": stamp, "_run_id": run_id}
                fh.write(json.dumps(row, default=_json_default) + "\n")
                count += 1
        if count == 0:
            shutil.rmtree(tmp_dir, ignore_errors=True)
            return None

        target.parent.mkdir(parents=True, exist_ok=True)
        os.replace(tmp_dir, target)
    except BaseException:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        raise
    return target / "part-0000.jsonl"


def read_watermark(state: Path) -> int | None:
    """Unix seconds of the newest event seen, or ``None`` if never written."""
    path = state / _WATERMARK_FILE
    if not path.exists():
        return None
    return int(json.loads(path.read_text(encoding="utf-8"))["created"])


def write_watermark(state: Path, created: int) -> None:
    """Atomically record ``created`` as the watermark, creating ``state`` if needed."""
    state.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=state, prefix=".watermark-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump({"created": int(created)}, fh)
        os.replace(tmp_name, state / _WATERMARK_FILE)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise


def has_baseline(root: Path) -> bool:
    """True if any ``kind=baseline`` partition exists under ``root``."""
    return any(p.is_dir() for p in root.glob("entity=*/kind=baseline/dt=*/run_id=*"))


_BASELINE_MARKER = "_baseline_complete.json"


def mark_baseline_complete(root: Path, run_id: str, now: datetime) -> None:
    """Atomically record that a baseline covering every entity finished.

    The marker sits directly under ``root`` (outside ``entity=*``), so lake
    globs never read it.
    """
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    root.mkdir(parents=True, exist_ok=True)
    payload = {
        "run_id": run_id,
        "completed_at": now.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    fd, tmp_name = tempfile.mkstemp(dir=root, prefix=".baseline-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh)
        os.replace(tmp_name, root / _BASELINE_MARKER)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise


def baseline_complete(root: Path) -> bool:
    """True once a full baseline has finished (see ``mark_baseline_complete``)."""
    return (root / _BASELINE_MARKER).is_file()
