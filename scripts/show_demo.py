"""Print mart row counts and one customer's SCD2 history from a built warehouse."""

import sys

import duckdb

MARTS = [
    "dim_customer",
    "dim_subscription",
    "dim_price",
    "dim_product",
    "fct_invoice_line",
]
CUSTOMER = "cus_VjKpPufKlejjxa"


def table(headers, rows):
    rows = [["" if v is None else str(v) for v in r] for r in rows]
    widths = [
        max(len(h), *(len(r[i]) for r in rows)) if rows else len(h)
        for i, h in enumerate(headers)
    ]
    line = "  ".join(h.ljust(w) for h, w in zip(headers, widths))
    print(line)
    print("  ".join("-" * w for w in widths))
    for r in rows:
        print("  ".join(v.ljust(w) for v, w in zip(r, widths)))


def main(path):
    con = duckdb.connect(path, read_only=True)
    con.execute("SET TimeZone='UTC'")
    print("\nMart row counts")
    table(
        ["mart", "rows"],
        [(m, con.execute(f"select count(*) from {m}").fetchone()[0]) for m in MARTS],
    )
    print(f"\nHistory of {CUSTOMER} (dim_customer)")
    cols = ["valid_from", "valid_to", "address_city", "currency", "email", "is_current"]
    rows = con.execute(
        f"select {', '.join(cols)} from dim_customer where customer_id = ? order by valid_from",
        [CUSTOMER],
    ).fetchall()
    table(cols, rows)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "warehouse.duckdb")
