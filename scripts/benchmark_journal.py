"""Synthetic SQLite benchmark: journal-only vs synchronous report refresh.

No broker, real account history, or network is used. The second scenario
represents the removed coupling, not a timing of an older release.
"""
import os
os.environ.setdefault("SIA_RESEARCH_OFFLINE", "1")
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter
import json

from core.models import TradeRecord
from storage.database import Database


def run(history=5000, samples=25):
    with TemporaryDirectory() as tmp:
        db = Database(str(Path(tmp) / "synthetic.db"))
        start = datetime(2025, 1, 1, tzinfo=timezone.utc)
        # Seed fabricated records in one transaction, not measured.
        with db._get_connection() as conn:
            conn.executemany("""
                INSERT INTO trades (id,timestamp,symbol,direction,entry,exit,pnl,reason,equity,created_at)
                VALUES (?,?,?,?,?,?,?,?,?,?)
            """, [(f"seed-{i}", (start + timedelta(minutes=i*10)).strftime("%Y-%m-%d %H:%M:%S UTC"),
                   "FIXTURE", "LONG", 100, 101, 0.01, "synthetic", 1000+i*.01, start.timestamp()+i*600)
                  for i in range(history)])
        times = {False: [], True: []}
        for i in range(samples):
            # Alternate scenario order to reduce systematic warmup bias.
            for refresh in ([False, True] if i % 2 == 0 else [True, False]):
                record = TradeRecord(id=f"sample-{i}-{refresh}",
                    timestamp="2025-03-01 00:00:00 UTC", symbol="FIXTURE", direction="LONG",
                    entry=100, exit=101, pnl=.01, reason="synthetic", equity=1050)
                t = perf_counter()
                db.record_trade(record)
                if refresh:
                    db.get_all_daily_income()
                times[refresh].append((perf_counter()-t)*1000)
        report = db.get_all_daily_income()
        assert sum(row["total_trades"] for row in report) == history + 2*samples
        assert report[-1]["cumulative_income"] == round((history+2*samples)*.01, 2)
        return {
            "scope": "synthetic SQLite local benchmark; not order/exchange latency",
            "seeded_records": history,
            "samples_per_scenario": samples,
            "journal_only_median_ms": round(median(times[False]), 3),
            "journal_plus_report_median_ms": round(median(times[True]), 3),
            "report_total_records": history + 2*samples,
        }


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
