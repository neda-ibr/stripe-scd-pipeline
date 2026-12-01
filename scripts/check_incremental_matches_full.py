"""Check that incremental builds match a full refresh on the same lake.

Flow: lake copy without edge runs -> full-refresh build -> add edge runs ->
incremental build (twice) -> checksum marts; then full refresh on the complete
lake -> checksum marts; compare.
"""

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parent.parent
MARTS = [
    "dim_customer",
    "dim_subscription",
    "dim_price",
    "dim_product",
    "fct_invoice_line",
]
CHECKSUM = (
    "select md5(coalesce(string_agg(md5(cast(t as varchar)), '' "
    "order by md5(cast(t as varchar))), '')) from {mart} t"
)


def dbt_build(lake: Path, db: Path, full_refresh: bool) -> None:
    cmd = ["uv", "run", "dbt", "build", "--profiles-dir", "dbt", "--project-dir", "dbt"]
    if full_refresh:
        cmd.append("--full-refresh")
    env = {**os.environ, "LAKE_ROOT": str(lake), "DUCKDB_PATH": str(db)}
    res = subprocess.run(
        cmd, check=False, cwd=ROOT, env=env, capture_output=True, text=True
    )
    if res.returncode != 0:
        print(res.stdout)
        print(res.stderr, file=sys.stderr)
        sys.exit(f"dbt build failed ({' '.join(cmd[3:])}) for {db.name}")


def checksums(db: Path) -> dict[str, str]:
    con = duckdb.connect(str(db), read_only=True)
    con.execute("SET TimeZone='UTC'")
    try:
        return {m: con.execute(CHECKSUM.format(mart=m)).fetchone()[0] for m in MARTS}
    finally:
        con.close()


def main() -> int:
    src = ROOT / "fixtures" / "lake"
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        lake = tmp / "lake"
        shutil.copytree(src, lake, ignore=shutil.ignore_patterns("run_id=edge-*"))
        inc_db, full_db = tmp / "inc.duckdb", tmp / "full.duckdb"

        print("1/4 full refresh on lake without edge runs")
        dbt_build(lake, inc_db, full_refresh=True)

        before = checksums(inc_db)

        print("2/4 add edge runs, incremental build x2")
        for edge in src.rglob("run_id=edge-*"):
            dest = lake / edge.relative_to(src)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(edge, dest)
        dbt_build(lake, inc_db, full_refresh=False)
        dbt_build(lake, inc_db, full_refresh=False)
        inc = checksums(inc_db)
        if inc["dim_customer"] == before["dim_customer"]:
            print(
                "dim_customer unchanged after edge runs: incremental path did not move"
            )
            return 1

        print("3/4 full refresh on complete lake")
        dbt_build(lake, full_db, full_refresh=True)
        full = checksums(full_db)

    print("4/4 compare")
    diff = [m for m in MARTS if inc[m] != full[m]]
    if diff:
        print("MISMATCH between incremental and full-refresh: " + ", ".join(diff))
        return 1
    print(f"incremental == full-refresh for {len(MARTS)} tables")
    return 0


if __name__ == "__main__":
    sys.exit(main())
