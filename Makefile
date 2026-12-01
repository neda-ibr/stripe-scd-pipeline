.PHONY: install test demo extract simulate check

DBT = uv run dbt
DBT_ARGS = --profiles-dir dbt --project-dir dbt

install:
	uv sync

test:
	uv run pytest -q
	uv run ruff check .

demo:
	rm -f warehouse.duckdb
	LAKE_ROOT=$(CURDIR)/fixtures/lake DUCKDB_PATH=$(CURDIR)/warehouse.duckdb \
		$(DBT) build --full-refresh $(DBT_ARGS)
	uv run python scripts/show_demo.py warehouse.duckdb

extract:
	uv run python -m stripe_scd.extract run

simulate:
	uv run python -m stripe_scd.simulate --seed 7 --customers 9

check:
	uv run python scripts/check_incremental_matches_full.py
