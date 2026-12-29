"""
SIA-TradeX: Database & State Storage
SQLite engine configured with Write-Ahead Logging (WAL) for thread-safe, corruption-proof persistence.
"""

import sqlite3
import json
import time
from uuid import uuid4
from threading import Lock
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Dict, List, Any, Optional
from config.settings import settings
from core.models import TradeRecord


class Database:
    def __init__(self, db_path: str = settings.DB_PATH):
        self.db_path = db_path
        self._init_db()

    @contextmanager
    def _get_connection(self):
        conn = sqlite3.connect(self.db_path, timeout=15.0)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            with conn:
                yield conn
        finally:
            conn.close()

    def _init_db(self):
        with self._get_connection() as conn:
            conn.executescript("""
            CREATE TABLE IF NOT EXISTS trades (
                id TEXT PRIMARY KEY,
                timestamp TEXT NOT NULL,
                symbol TEXT NOT NULL,
                direction TEXT NOT NULL,
                entry REAL NOT NULL,
                exit REAL NOT NULL,
                pnl REAL NOT NULL,
                reason TEXT NOT NULL,
                sources TEXT,
                score INTEGER,
                ai_reason TEXT,
                equity REAL,
                profit_protected INTEGER DEFAULT 0,
                live INTEGER DEFAULT 0,
                leverage INTEGER DEFAULT 3,
                created_at REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS equity_snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                balance REAL NOT NULL,
                equity REAL NOT NULL,
                unrealized_pnl REAL NOT NULL,
                open_positions INTEGER NOT NULL,
                created_at REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS signals_history (
                id TEXT PRIMARY KEY,
                timestamp TEXT NOT NULL,
                symbol TEXT NOT NULL,
                direction TEXT NOT NULL,
                score INTEGER NOT NULL,
                source TEXT NOT NULL,
                reason TEXT,
                executed INTEGER DEFAULT 0,
                created_at REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS bot_state (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS daily_income (
                date TEXT PRIMARY KEY,
                realized_income REAL NOT NULL,
                total_trades INTEGER NOT NULL,
                wins INTEGER NOT NULL,
                losses INTEGER NOT NULL,
                win_rate REAL NOT NULL,
                profit_protected_wins INTEGER NOT NULL,
                ending_equity REAL NOT NULL,
                ending_balance REAL NOT NULL,
                cumulative_income REAL NOT NULL,
                updated_at REAL NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_trades_timestamp ON trades(created_at);
            CREATE INDEX IF NOT EXISTS idx_trades_symbol ON trades(symbol);
            CREATE INDEX IF NOT EXISTS idx_trades_day_created ON trades(substr(timestamp, 1, 10), created_at DESC, id DESC);
            CREATE INDEX IF NOT EXISTS idx_equity_created ON equity_snapshots(created_at);
            CREATE INDEX IF NOT EXISTS idx_daily_income_date ON daily_income(date);
            """)

    def _refresh_daily_income(self, conn):
        """Refresh the reporting table inside the caller's transaction.

        A journal insert is constant-work with respect to reporting history.
        The daily report (and Excel export) refreshes its own derived table.
        """
        conn.execute("DELETE FROM daily_income")
        days = conn.execute("""
            SELECT substr(timestamp, 1, 10) AS day,
                   SUM(pnl) AS pnl,
                   COUNT(*) AS total,
                   SUM(CASE WHEN pnl > 0 THEN 1 ELSE 0 END) AS wins,
                   SUM(CASE WHEN pnl < 0 THEN 1 ELSE 0 END) AS losses,
                   SUM(CASE WHEN profit_protected AND pnl >= 0 THEN 1 ELSE 0 END) AS pp_wins
            FROM trades
            GROUP BY day ORDER BY day
        """).fetchall()
        cum_pnl = 0.0
        for row in days:
            date = row["day"]
            cum_pnl += row["pnl"]
            latest = conn.execute("""
                SELECT equity FROM trades WHERE substr(timestamp, 1, 10) = ?
                ORDER BY created_at DESC, id DESC LIMIT 1
            """, (date,)).fetchone()
            latest_eq = float(latest["equity"] or 0.0)
            conn.execute("""
                INSERT INTO daily_income (
                    date, realized_income, total_trades, wins, losses, win_rate,
                    profit_protected_wins, ending_equity, ending_balance,
                    cumulative_income, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                date, round(row["pnl"], 2), row["total"], row["wins"], row["losses"],
                round(row["wins"] / row["total"] * 100, 1), row["pp_wins"],
                round(latest_eq, 2), round(latest_eq, 2), round(cum_pnl, 2), time.time()
            ))

    def record_trade(self, trade: TradeRecord) -> str:
        trade_id = trade.id or uuid4().hex
        now_ts = time.time()
        with self._get_connection() as conn:
            conn.execute("""
            INSERT OR REPLACE INTO trades (
                id, timestamp, symbol, direction, entry, exit, pnl,
                reason, sources, score, ai_reason, equity, profit_protected,
                live, leverage, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                trade_id, trade.timestamp, trade.symbol, trade.direction,
                trade.entry, trade.exit, trade.pnl, trade.reason,
                json.dumps(trade.sources), trade.score, trade.ai_reason,
                trade.equity, 1 if trade.profit_protected else 0,
                1 if trade.live else 0, trade.leverage, now_ts
            ))

        # Reports are derived on demand, not rebuilt on the exit path.
        return trade_id

    def record_equity_snapshot(self, balance: float, equity: float, unrealized_pnl: float, open_positions: int):
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self._get_connection() as conn:
            conn.execute("""
            INSERT INTO equity_snapshots (
                timestamp, balance, equity, unrealized_pnl, open_positions, created_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """, (now_str, balance, equity, unrealized_pnl, open_positions, time.time()))

    def get_recent_trades(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self._get_connection() as conn:
            rows = conn.execute("""
            SELECT * FROM trades ORDER BY created_at DESC LIMIT ?
            """, (limit,)).fetchall()
            results = []
            for r in rows:
                d = dict(r)
                if d.get("sources"):
                    try:
                        d["sources"] = json.loads(d["sources"])
                    except Exception:
                        d["sources"] = []
                results.append(d)
            return results

    def get_all_trades(self) -> List[Dict[str, Any]]:
        """Returns all trades ordered by timestamp ascending for comprehensive reporting."""
        with self._get_connection() as conn:
            rows = conn.execute("""
            SELECT * FROM trades ORDER BY created_at ASC
            """).fetchall()
            results = []
            for r in rows:
                d = dict(r)
                if d.get("sources"):
                    try:
                        d["sources"] = json.loads(d["sources"])
                    except Exception:
                        d["sources"] = []
                results.append(d)
            return results

    def get_all_daily_income(self) -> List[Dict[str, Any]]:
        """Returns all daily income records from the database ordered by date ascending."""
        with self._get_connection() as conn:
            self._refresh_daily_income(conn)
            rows = conn.execute("""
            SELECT * FROM daily_income ORDER BY date ASC
            """).fetchall()
            return [dict(r) for r in rows]

    def sync_excel_ledger(self) -> bool:
        """Synchronizes all SQLite trades and daily income data to the multi-tab Excel workbook."""
        try:
            from storage.excel_ledger import excel_ledger
            all_trades = self.get_all_trades()
            all_daily = self.get_all_daily_income()
            snaps = self.get_equity_history(limit=1)
            bal = float(snaps[-1]["balance"]) if snaps else float(settings.PAPER_STARTING_BALANCE)
            eq = float(snaps[-1]["equity"]) if snaps else float(settings.PAPER_STARTING_BALANCE)
            return excel_ledger.sync_ledger(all_trades, all_daily, bal, eq)
        except Exception:
            return False

    def get_equity_history(self, limit: int = 500) -> List[Dict[str, Any]]:
        with self._get_connection() as conn:
            rows = conn.execute("""
            SELECT timestamp, balance, equity, unrealized_pnl, open_positions, created_at
            FROM (SELECT * FROM equity_snapshots ORDER BY created_at DESC, id DESC LIMIT ?)
            ORDER BY created_at ASC, id ASC
            """, (limit,)).fetchall()
            return [dict(r) for r in rows]

    def get_daily_metrics(self) -> Dict[str, Any]:
        now_utc = datetime.now(timezone.utc)
        start_of_day_utc = now_utc.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        today_prefix = now_utc.strftime("%Y-%m-%d")

        with self._get_connection() as conn:
            row = conn.execute("""
            SELECT COALESCE(SUM(pnl), 0) AS pnl,
                   COALESCE(SUM(pnl > 0), 0) AS wins,
                   COALESCE(SUM(pnl < 0), 0) AS losses,
                   COALESCE(SUM(profit_protected AND pnl >= 0), 0) AS pp_wins
            FROM trades WHERE created_at >= ?
            """, (start_of_day_utc,)).fetchone()
            pnl_sum, wins, losses, pp_wins = row["pnl"], row["wins"], row["losses"], row["pp_wins"]
            total = wins + losses
            wr = (wins / total * 100) if total > 0 else 0.0

            return {
                "date": today_prefix,
                "pnl": round(pnl_sum, 2),
                "wins": wins,
                "losses": losses,
                "trades_count": total,
                "win_rate": round(wr, 1),
                "profit_protected_wins": pp_wins
            }

    def set_state(self, key: str, value: Any):
        val_str = json.dumps(value) if not isinstance(value, str) else value
        with self._get_connection() as conn:
            conn.execute("""
            INSERT OR REPLACE INTO bot_state (key, value, updated_at) VALUES (?, ?, ?)
            """, (key, val_str, time.time()))

    def get_state(self, key: str, default: Any = None) -> Any:
        with self._get_connection() as conn:
            row = conn.execute("SELECT value FROM bot_state WHERE key = ?", (key,)).fetchone()
            if not row:
                return default
            try:
                return json.loads(row["value"])
            except Exception:
                return row["value"]

    def clear_all_trades(self):
        """Clears all trades, daily income, equity snapshots, and signal history for a clean start."""
        with self._get_connection() as conn:
            conn.execute("DELETE FROM trades;")
            conn.execute("DELETE FROM daily_income;")
            conn.execute("DELETE FROM equity_snapshots;")
            conn.execute("DELETE FROM signals_history;")
        self.sync_excel_ledger()

class _LazyDatabase:
    """Do not open the user's database simply because a module was imported."""
    def __init__(self):
        self._instance = None
        self._lock = Lock()

    def __getattr__(self, name):
        with self._lock:
            if self._instance is None:
                self._instance = Database()
            instance = self._instance
        return getattr(instance, name)


db = _LazyDatabase()


