"""Exercise real paper engine, quote parser, SQLite and API with offline services."""
import os
import socket
import tempfile
import time
import unittest
from pathlib import Path
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("SIA_RESEARCH_OFFLINE", "1")

from fastapi.testclient import TestClient
from config.settings import settings
from core.models import MarketContext, MarketRegime, Signal, TradeRecord
from core.paper_research import net_closed_pnl
from core.paper_services import PaperServices
from data.binance_stream import BinanceWebSocketStream
from engine import QuantEngine
from storage.database import Database
from ui import web_server


class FixtureMarket:
    def __init__(self):
        self.contexts = {
            symbol: MarketContext(symbol=symbol, price=100, atr=2,
                                  observed_at=time.monotonic(), data_ready=True,
                                  regime=MarketRegime.RANGING, rsi_5m=50)
            for symbol in ("BTCUSDT", "ETHUSDT")
        }

    def get_market_context(self, symbol):
        return self.contexts[symbol]

    peek_market_context = get_market_context

    def cache_stats(self):
        return {}


class PaperEngineIntegration(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(socket.socket, "connect", side_effect=AssertionError("Network forbidden")))
        self.stack.enter_context(patch.object(socket.socket, "connect_ex", side_effect=AssertionError("Network forbidden")))
        for key, value in {
            "ACTIVE_SYMBOLS": ["BTCUSDT", "ETHUSDT"],
            "MAX_PER_SYMBOL_POSITIONS": 1,
            "GEMINI_AUTO_TRADE": False,
            "PROFIT_PROTECT_ENABLED": False,
            "TRAILING_STOP": False,
        }.items():
            self.stack.enter_context(patch.object(settings, key, value))
        tmp = self.stack.enter_context(tempfile.TemporaryDirectory())
        self.journal = Database(str(Path(tmp) / "fixture.db"))
        self.market = FixtureMarket()
        self.stream = BinanceWebSocketStream()
        self.telegram = Mock(paused=False)
        micro = Mock()
        micro.check_liquidation_cascade.return_value = None
        micro.get_order_flow_imbalance.return_value = 0
        self.hybrid = Mock()
        self.hybrid.tier1_fast_gate.return_value = (True, 0, "Fixture gate")
        services = PaperServices(
            journal=self.journal, market=self.market, stream=self.stream,
            microstructure=micro, hybrid_ai=self.hybrid,
            gemini=SimpleNamespace(rotator=SimpleNamespace(get_status=lambda: {})),
            telegram=self.telegram, whatsapp=Mock(), polymarket=Mock(), news=Mock(),
        )
        self.engine = QuantEngine(services_factory=lambda queue: services)
        self.addCleanup(self.engine.notifications.close)
        self.stack.enter_context(patch.object(web_server, "engine_ref", self.engine))
        self.start_cash = self.engine.paper_account.cash
        self.quote()

    def quote(self, bid=100, ask=100.2, symbol="BTCUSDT"):
        self.stream._handle_message({
            "stream": f"{symbol.lower()}@bookTicker",
            "data": {"s": symbol, "b": str(bid), "a": str(ask), "B": "5", "A": "5"},
        })

    def request(self, direction="LONG", size=20, symbol="BTCUSDT"):
        self.engine.inject_manual_trade(symbol, direction, size, True)
        self.engine._process_signal_batch()

    def position(self):
        self.assertEqual(len(self.engine.positions), 1)
        return next(iter(self.engine.positions.values()))

    def expected_net(self, pos, exit_price, fraction=1):
        qty = pos.qty * fraction
        gross = qty * (exit_price - pos.entry) * (1 if pos.direction == "LONG" else -1)
        return net_closed_pnl(gross, pos.usdt_size * pos.leverage * fraction,
                              qty * exit_price, self.engine.paper_account.taker_fee_pct)

    def test_live_mode_cannot_construct_or_toggle(self):
        factory = Mock()
        with self.assertRaises(ValueError):
            QuantEngine(live_mode=True, services_factory=factory)
        factory.assert_not_called()
        self.assertFalse(self.engine.live_mode)
        with self.assertRaises(AttributeError):
            self.engine.live_mode = True
        with TestClient(web_server.app) as c:
            response = c.post("/api/mode/toggle")
            self.assertEqual(response.json()["status"], "error")
            self.assertFalse(response.json()["live_mode"])

    def test_breakout_observation_cannot_change_positions_or_cash(self):
        from core.breakout_model import HOUR, MODEL_PATH, Model
        from core.shadow import read_shadow

        self.request()
        pos = self.position()
        cash = self.engine.paper_account.cash
        before = (pos.id, pos.qty, pos.entry)
        end = Model.load(MODEL_PATH).cutoff_ms + 1000*HOUR
        self.market.klines = Mock(return_value=[
            dict(time=end-(1000-i)*HOUR, open=100, high=101, low=99, close=100, volume=2)
            for i in range(1000)])
        with TestClient(web_server.app) as c, patch("core.shadow.time.time_ns", return_value=end*1_000_000):
            self.assertIn("Check closed hour", c.get("/").text)
            self.market.klines.assert_not_called()
            response = c.get("/api/research/breakout")
            self.assertEqual(response.status_code,200)
            self.assertEqual(response.json(), read_shadow(self.market, end))
            self.assertEqual(response.headers["cache-control"],"no-store")
            self.assertEqual(c.post("/api/research/breakout").status_code,405)
        pos = self.position()
        self.assertEqual(before, (pos.id, pos.qty, pos.entry))
        self.assertEqual(cash, self.engine.paper_account.cash)
        self.assertEqual(self.journal.get_recent_trades(), [])

    def test_entry_bid_ask_and_full_close_reconciles_fees(self):
        self.request()
        pos = self.position()
        self.assertEqual(pos.entry, 100.2)
        self.assertAlmostEqual(self.engine.paper_account.cash,
                               self.start_cash - 20 - 20 * pos.leverage * self.engine.paper_account.taker_fee_pct)
        self.quote(103, 103.2)
        expected = self.expected_net(pos, 103)
        self.assertTrue(self.engine._close_position(pos, "fixture exit"))
        self.assertFalse(self.engine._close_position(pos, "duplicate"))
        self.assertAlmostEqual(self.engine.paper_account.cash, self.start_cash + expected)
        self.assertAlmostEqual(self.engine.paper_account.realized_pnl, expected)
        records = self.journal.get_recent_trades()
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["id"], f"{pos.id}:close")
        self.assertEqual(records[0]["exit"], 103)
        self.assertAlmostEqual(records[0]["pnl"], expected, places=7)
        self.assertAlmostEqual(records[0]["equity"], round(self.engine.get_equity(), 2))
        self.assertEqual(records[0]["live"], 0)

    def test_short_uses_bid_entry_ask_exit(self):
        self.request("SHORT")
        pos = self.position()
        self.assertEqual(pos.entry, 100)
        self.quote(98, 98.2)
        expected = self.expected_net(pos, 98.2)
        self.assertTrue(self.engine._close_position(pos, "fixture exit"))
        self.assertAlmostEqual(self.engine.get_equity(), self.start_cash + expected)
        self.assertEqual(self.journal.get_recent_trades()[0]["exit"], 98.2)

    def test_stale_context_and_quotes_reject_entry(self):
        self.market.contexts["BTCUSDT"].observed_at -= 60
        self.request()
        self.assertIn("stale", self.engine.last_admission["reason"])
        self.market.contexts["BTCUSDT"].observed_at = time.monotonic()
        self.stream._book_tickers["BTCUSDT"]["received_at"] -= 60
        self.request()
        self.assertIn("quote", self.engine.last_admission["reason"])
        self.assertFalse(self.engine.positions)
        self.assertEqual(self.engine.paper_account.cash, self.start_cash)

    def test_duplicate_and_oversize_request_cannot_bypass_gate(self):
        self.request()
        pos = self.position()
        cash = self.engine.paper_account.cash
        self.request()
        self.assertIs(self.position(), pos)
        self.assertFalse(self.engine.last_admission["accepted"])
        self.quote(symbol="ETHUSDT")
        self.request(size=100000, symbol="ETHUSDT")
        self.assertFalse(self.engine.last_admission["accepted"])
        self.assertEqual(self.engine.paper_account.cash, cash)

    def test_partial_and_final_net_pnl_reconcile(self):
        self.request()
        pos = self.position()
        opening = pos.model_copy(deep=True)
        tp_price = pos.tp + .01
        self.quote(tp_price, tp_price + .2)
        expected_partial = self.expected_net(opening, tp_price, .5)
        self.engine._check_positions_health()
        self.assertTrue(pos.tp1_done)
        self.assertAlmostEqual(pos.usdt_size, opening.usdt_size / 2)
        self.assertAlmostEqual(pos.qty, opening.qty / 2)
        self.assertEqual(pos.sl, pos.entry)
        self.engine._check_positions_health()
        self.assertEqual(len(self.journal.get_recent_trades()), 1)
        self.assertAlmostEqual(self.journal.get_recent_trades()[0]["pnl"], expected_partial, places=7)
        expected_final = self.expected_net(pos, pos.tp2 + .01)
        self.quote(pos.tp2 + .01, pos.tp2 + .21)
        self.engine._check_positions_health()
        self.assertFalse(self.engine.positions)
        self.assertEqual(len(self.journal.get_recent_trades()), 2)
        self.assertAlmostEqual(self.engine.get_equity(), self.start_cash + expected_partial + expected_final)
        self.assertAlmostEqual(self.engine.paper_account.realized_pnl, expected_partial + expected_final)
        self.assertEqual({r["id"] for r in self.journal.get_recent_trades()}, {f"{pos.id}:tp1", f"{pos.id}:close"})

    def test_failed_full_journal_leaves_position_and_cash_for_retry(self):
        self.request()
        pos = self.position()
        cash = self.engine.paper_account.cash
        with patch.object(self.journal, "record_trade", side_effect=OSError("fixture failure")):
            with self.assertRaises(OSError):
                self.engine._close_position(pos, "fixture exit")
        self.assertIs(self.position(), pos)
        self.assertEqual(self.engine.paper_account.cash, cash)
        self.assertEqual(self.engine.paper_account.realized_pnl, 0)
        self.assertEqual(self.journal.get_recent_trades(), [])
        self.assertTrue(self.engine._close_position(pos, "retry"))
        self.assertEqual(len(self.journal.get_recent_trades()), 1)

    def test_failed_partial_journal_keeps_margin_and_quantity(self):
        self.request()
        pos = self.position()
        qty, margin, cash = pos.qty, pos.usdt_size, self.engine.paper_account.cash
        self.quote(pos.tp + .01, pos.tp + .21)
        with patch.object(self.journal, "record_trade", side_effect=OSError("fixture failure")):
            with self.assertRaises(OSError):
                self.engine._check_positions_health()
        self.assertFalse(pos.tp1_done)
        self.assertEqual((pos.qty, pos.usdt_size, self.engine.paper_account.cash), (qty, margin, cash))
        self.engine._check_positions_health()
        self.assertTrue(pos.tp1_done)
        self.assertEqual(len(self.journal.get_recent_trades()), 1)

    def test_api_entry_state_close_and_stale_mark(self):
        with TestClient(web_server.app) as c:
            response = c.post("/api/trade", json={"symbol":"BTCUSDT", "direction":"LONG", "size":20})
            self.assertEqual(response.json()["status"], "ok")
            self.engine._process_signal_batch()
            state = c.get("/api/state").json()
            self.assertEqual(state["positions_count"], 1)
            self.assertTrue(state["equity_mark_complete"])
            self.stream._book_tickers["BTCUSDT"]["received_at"] -= 60
            state = c.get("/api/state").json()
            self.assertFalse(state["equity_mark_complete"])
            self.assertTrue(state["positions"][0]["price_stale"])
            self.assertFalse(self.engine._close_position(self.position(), "stale"))
            self.quote()
            c.post("/api/close", json={"symbol":"BTCUSDT"})
            self.assertEqual(c.get("/api/state").json()["positions_count"], 0)
            self.assertEqual(len(c.get("/api/trades").json()), 1)

    def test_automated_confluence_uses_hard_admission(self):
        ctx = self.market.contexts["BTCUSDT"]
        ctx.rsi_1h = 80
        signal = Signal(symbol="BTCUSDT", direction="LONG", source="fixture", reason="test signal", score=8)
        self.engine.queue.add(signal)
        self.engine._process_signal_batch()
        self.assertFalse(self.engine.positions)
        self.hybrid.tier1_fast_gate.assert_not_called()
        ctx.rsi_1h = 50
        ctx.momentum_4h = "LONG"
        self.engine.queue.add(signal)
        self.engine._process_signal_batch()
        self.assertEqual(self.position().direction, "LONG")
        self.assertEqual(self.engine.latest_ai_event["confidence"], 0)
        self.hybrid.tier2_async_update.assert_not_called()

    def test_unknown_manual_symbol_does_not_abort_valid_request(self):
        self.engine.inject_manual_trade("UNKNOWN", "LONG", 20, True)
        self.request()
        self.assertEqual(self.position().symbol, "BTCUSDT")

    def test_daily_report_on_demand_and_replacement(self):
        def record(id, day, pnl, equity):
            self.journal.record_trade(TradeRecord(id=id, timestamp=f"{day} 00:00:00 UTC",
                symbol="BTCUSDT", direction="LONG", entry=100, exit=101, pnl=pnl,
                equity=equity, reason="fixture"))
        record("old", "2025-01-01", 1.2, 1001.2)
        record("new", "2025-01-02", -0.5, 1000.7)
        # Replace a historical record; report reflects the change exactly once.
        record("old", "2025-01-01", 2.1, 1002.1)
        with TestClient(web_server.app) as c:
            daily = c.get("/api/daily-income").json()
        self.assertEqual([r["realized_income"] for r in daily], [2.1, -0.5])
        self.assertEqual([r["cumulative_income"] for r in daily], [2.1, 1.6])
        self.assertEqual([r["total_trades"] for r in daily], [1, 1])
        repeated = self.journal.get_all_daily_income()
        self.assertEqual([r["cumulative_income"] for r in repeated], [2.1, 1.6])

    def test_equity_history_returns_most_recent_in_chronological_order(self):
        for n in range(4):
            self.journal.record_equity_snapshot(1000+n, 1000+n, 0, 0)
        self.assertEqual([r["equity"] for r in self.journal.get_equity_history(2)], [1002, 1003])

    def test_rsi_protector_sees_previous_observation(self):
        self.request()
        pos = self.position()
        pos.last_rsi5 = 70
        self.market.contexts["BTCUSDT"].rsi_5m = 60
        self.quote(101, 101.2)
        seen = []
        def evaluate(p, price, pnl, ctx):
            seen.append((p.last_rsi5, ctx.rsi_5m))
            return None, []
        with patch("engine.ProfitProtector.evaluate", side_effect=evaluate):
            self.engine._check_positions_health()
        self.assertEqual(seen, [(70, 60)])
        self.assertEqual(pos.last_rsi5, 60)


if __name__ == "__main__":
    unittest.main()
