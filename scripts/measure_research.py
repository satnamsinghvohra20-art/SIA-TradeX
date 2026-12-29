"""Read-only report for a fresh v3 paper journal; does not connect to Binance."""
import argparse
import json
from pathlib import Path
import sqlite3
from core.research_metrics import summarize


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=Path("sia_tradex_research.db"))
    args = parser.parse_args()
    if not args.db.is_file():
        parser.error("No research journal exists yet; run paper mode first.")
    with sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True) as conn:
        rows = conn.execute("SELECT pnl FROM trades WHERE live=0 ORDER BY created_at, rowid").fetchall()
    result = summarize(row[0] for row in rows)
    print(json.dumps(result, indent=2, allow_nan=False))
    print("Metrics describe closed slices, including partial exits; not full mark-to-market risk or future returns.")
    print("Use a fresh v3 journal only; legacy journals store gross PnL.")


if __name__ == "__main__":
    main()
