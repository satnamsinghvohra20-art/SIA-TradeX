"""
SIA-TradeX Pro: High-Speed Unified Engine Orchestrator
Coordinates WebSocket streams, microstructure alpha, maker-first routing, and decoupled hybrid AI.
"""

import time
import copy
import threading
import asyncio
import logging
from datetime import datetime
from typing import Dict, List, Any, Optional

from config.settings import settings
from core.models import (
    Signal, Position, TradeRecord, MarketContext, MarketRegime, AISignalDecision
)
from core.queue import SignalQueue
from core.paper_research import admission_reason, positive
from core.telemetry import ResearchTelemetry
from core.notifications import NotificationDispatcher
from storage.database import db
from data.market_data import market_data
from data.binance_stream import binance_stream
from data.polymarket import PolymarketFeed
from data.news_client import NewsFeed
from ai.gemini_service import gemini_service
from ai.hybrid_pipeline import hybrid_ai
from strategies.confluence import confluence_strategy
from strategies.indicators import Indicators
from strategies.regime import MarketRegimeDetector
from strategies.microstructure import microstructure_alpha
from execution.paper_account import PaperAccount
from execution.risk_manager import risk_manager
from execution.profit_protector import ProfitProtector
from execution.binance_executor import BinanceExecutor
from execution.smart_router import SmartOrderRouter
from ui.telegram_service import telegram_service
from ui.whatsapp_service import whatsapp_service
from ui.web_server import set_engine, broadcast_state

logger = logging.getLogger("SIA-TradeX.Engine")


class QuantEngine:
    def __init__(self, live_mode: bool = False):
        if live_mode:
            raise ValueError("Live execution is disabled on the research branch")
        self.live_mode = False
        self.running = False
        self.consecutive_losses = 0
        self.positions: Dict[str, Position] = {}
        self._positions_lock = threading.RLock()
        self._state_change_lock = threading.RLock()
        self.last_admission = {}
        self.telemetry = ResearchTelemetry()
        self.notifications = NotificationDispatcher()
        self.latest_ai_event: Optional[Dict[str, Any]] = None
        self.ai_trading_active: bool = True

        # Core subsystems
        self.queue = SignalQueue()
        self.paper_account = PaperAccount()
        self.binance = BinanceExecutor()
        self.stream = binance_stream
        self.router = SmartOrderRouter(self.binance)
        self.microstructure = microstructure_alpha
        self.hybrid_ai = hybrid_ai

        # Ingestion Feeds
        self.polymarket = PolymarketFeed(self.queue)
        self.news = NewsFeed(self.queue)

        # Wire Telegram callbacks
        telegram_service.cb_status = self.get_status_text
        telegram_service.cb_balance = self.get_balance_text
        telegram_service.cb_close = self.force_close_symbol
        telegram_service.cb_panic = self.force_close_all
        telegram_service.cb_trade = self.inject_manual_trade
        telegram_service.cb_regime = self.get_regime_text

        # Link engine reference to FastAPI
        set_engine(self)

    def toggle_ai_trading(self) -> bool:
        return self.set_ai_trading(not self.ai_trading_active)

    def set_ai_trading(self, active: bool) -> bool:
        with self._state_change_lock:
            self.ai_trading_active = active
            if not active:
                self.queue.clear()
            return self.ai_trading_active

    def get_equity(self) -> float:
        if self.live_mode:
            return self.binance.get_live_balance()
        with self._positions_lock:
            return self.paper_account.total_equity(self.positions, self._get_fast_price)

    def _get_fast_price(self, symbol: str) -> Optional[float]:
        """Non-blocking, freshness-checked mid-price for marks only."""
        return self.stream.get_mid_price(symbol)

    def _fill_price(self, symbol: str, direction: str, closing: bool = False):
        bid, ask = self.stream.get_best_bid_ask(symbol)
        return (bid if closing else ask) if direction == "LONG" else (ask if closing else bid)

    def get_dashboard_snapshot(self) -> Dict[str, Any]:
        equity = self.get_equity()
        metrics = db.get_daily_metrics()

        pos_list = []
        with self._positions_lock:
            for pos_id, p in self.positions.items():
                cur_price = self._get_fast_price(p.symbol) or p.entry
                mult = p.leverage * p.usdt_size
                pnl = ((cur_price - p.entry) / p.entry * mult) if p.direction == "LONG" else ((p.entry - cur_price) / p.entry * mult)
                pos_list.append({
                    "id": p.id,
                    "symbol": p.symbol,
                    "direction": p.direction,
                    "entry": p.entry,
                    "current_price": cur_price,
                    "pnl": round(pnl, 2),
                    "tp": p.tp,
                    "tp2": p.tp2,
                    "sl": p.sl,
                    "usdt_size": p.usdt_size,
                    "leverage": p.leverage,
                    "age_mins": round((time.time() - p.ts) / 60, 1),
                })

        # Calculate current regime on BTC
        btc_ctx = market_data.peek_market_context("BTCUSDT")
        current_heat = sum(p["usdt_size"] for p in pos_list) / max(equity, 1.0)

        now_utc = datetime.utcnow()
        now_local = datetime.now()

        return {
            "live_mode": self.live_mode,
            "ai_trading_active": self.ai_trading_active,
            "equity": round(equity, 2),
            "daily_pnl": metrics["pnl"],
            "wins": metrics["wins"],
            "losses": metrics["losses"],
            "win_rate": metrics["win_rate"],
            "positions_count": len(pos_list),
            "max_positions": settings.MAX_OPEN_TRADES,
            "portfolio_heat": round(current_heat, 2),
            "regime": btc_ctx.regime.value if btc_ctx else "UNKNOWN",
            "positions": pos_list,
            "ticker_prices": self.stream.get_all_prices(),
            "recent_liquidations": self.stream.get_recent_liquidations(8),
            "latest_ai_event": self.latest_ai_event,
            "last_admission": self.last_admission,
            "research_telemetry": self.telemetry.snapshot(),
            "cache_stats": market_data.cache_stats(),
            "notification_stats": self.notifications.snapshot(),
            "gemini_rotator": gemini_service.rotator.get_status(),
            "world_time_utc": now_utc.strftime("%Y-%m-%d %H:%M:%S UTC"),
            "local_time": now_local.strftime("%H:%M:%S"),
            "timestamp": now_utc.strftime("%H:%M:%S UTC")
        }

    def get_status_text(self) -> str:
        snap = self.get_dashboard_snapshot()
        mode = "LIVE" if self.live_mode else "PAPER"
        lines = [
            f"<b>SIA-TradeX Pro Status ({mode})</b>",
            f"Equity: <code>${snap['equity']:,.2f}</code> | Today P&L: <b>{'+' if snap['daily_pnl']>=0 else ''}${snap['daily_pnl']:.2f}</b>",
            f"Win Rate: <b>{snap['win_rate']}%</b> ({snap['wins']}W / {snap['losses']}L)",
            f"Active Regime: <code>{snap['regime']}</code>",
            f"Open Positions ({snap['positions_count']}/{snap['max_positions']}):"
        ]
        if not snap["positions"]:
            lines.append("  <i>No active positions. High-frequency WebSocket streaming...</i>")
        else:
            for p in snap["positions"]:
                tag = "🟢" if p["direction"] == "LONG" else "🔴"
                lines.append(
                    f"  {tag} <b>{p['symbol']}</b> {p['direction']} PnL: <b>${p['pnl']:+.2f}</b> (in: ${p['entry']:,.4f})"
                )
        return "\n".join(lines)

    def get_balance_text(self) -> str:
        eq = self.get_equity()
        mode = "LIVE FUTURES" if self.live_mode else "PAPER SIMULATOR"
        return f"<b>Wallet Balance ({mode}):</b>\nAvailable Equity: <code>${eq:,.2f} USDT</code>"

    def get_regime_text(self) -> str:
        btc_ctx = market_data.get_market_context("BTCUSDT")
        return (
            f"<b>Market Regime Analysis:</b>\n"
            f"BTC Regime: <code>{btc_ctx.regime.value}</code>\n"
            f"1h Trend: <code>{btc_ctx.momentum_1h or 'neutral'}</code>\n"
            f"4h Trend: <code>{btc_ctx.momentum_4h or 'neutral'}</code>\n"
            f"RSI 1h: <code>{btc_ctx.rsi_1h or 'N/A'}</code> | Funding: <code>{btc_ctx.funding_rate or 0.0:.5f}</code>"
        )

    def send_portfolio_summary_to_owner(self) -> str:
        """Dispatches full portfolio, invested capital, remaining balance, and PnL breakdown to owner."""
        equity = self.get_equity()
        open_pos_list = []
        with self._positions_lock:
            invested = sum(p.usdt_size for p in self.positions.values())
            for p in self.positions.values():
                cur = self._get_fast_price(p.symbol) or p.entry
                mult = p.leverage * p.usdt_size
                p_pnl = ((cur - p.entry) / p.entry * mult) if p.direction == "LONG" else ((p.entry - cur) / p.entry * mult)
                open_pos_list.append({
                    "symbol": p.symbol,
                    "direction": p.direction,
                    "usdt_size": p.usdt_size,
                    "entry": p.entry,
                    "current_price": cur,
                    "pnl": round(p_pnl, 2)
                })

        cash = self.paper_account.cash if not self.live_mode else (equity - invested)
        metrics = db.get_daily_metrics()
        unrealized = sum(p["pnl"] for p in open_pos_list)
        btc_ctx = market_data.get_market_context("BTCUSDT")

        whatsapp_service.notify_portfolio_status(
            equity=equity,
            cash=cash,
            invested=invested,
            unrealized_pnl=unrealized,
            daily_pnl=metrics["pnl"],
            wins=metrics["wins"],
            losses=metrics["losses"],
            open_positions=open_pos_list,
            regime=btc_ctx.regime.value if btc_ctx else "NORMAL"
        )
        return "Portfolio status sent to Owner WhatsApp."

    def force_close_symbol(self, target: str) -> str:
        target_clean = target.strip()
        closed_count = 0
        with self._positions_lock:
            matching = [
                p for p in self.positions.values()
                if p.symbol.upper() == target_clean.upper() or p.id.lower() == target_clean.lower()
            ]
        if not matching:
            return f"No open positions matching {target_clean}."
        for pos in matching:
            if self._close_position(pos, "MANUAL / FORCE CLOSE"):
                closed_count += 1
        return f"Closed {closed_count} of {len(matching)} position(s) for {target_clean}; unfilled positions remain open."

    def force_close_all(self) -> str:
        self.set_ai_trading(False)
        with self._positions_lock:
            open_positions = list(self.positions.values())
        if not open_positions:
            return "No positions currently open."
        closed = sum(bool(self._close_position(pos, "PANIC / EMERGENCY CLOSE ALL")) for pos in open_positions)
        whatsapp_service.notify_panic(closed)
        return f"Emergency closed {closed} of {len(open_positions)} positions; unfilled positions remain open."

    def stop_ai_and_flatten_all(self) -> str:
        """Immediately pauses AI and emergency-closes all open positions."""
        self.set_ai_trading(False)
        msg = self.force_close_all()
        return f"AI Stopped & {msg}"

    def reset_all_trades_and_account(self) -> str:
        """Flattens all positions, clears database trade journal, and resets paper account balance to $1,000."""
        self.set_ai_trading(False)
        with self._positions_lock:
            open_positions = list(self.positions.values())
        for pos in open_positions:
            self._close_position(pos, "ACCOUNT RESET")
        with self._positions_lock:
            if self.positions:
                return "Reset blocked: positions remain open without fresh quotes."
        self.paper_account.reset(settings.PAPER_STARTING_BALANCE)
        db.clear_all_trades()
        self.consecutive_losses = 0
        return f"All positions closed, history wiped, paper account reset to ${settings.PAPER_STARTING_BALANCE:,.2f}."

    def set_live_mode(self, live: bool) -> str:
        if live:
            return "Live execution is disabled in the research branch."
        return "Remaining in PAPER Simulation mode."

    def scan_universe_confluence(self) -> int:
        """Immediate full scan across universe symbols for high-confluence setups."""
        opened = 0
        equity = self.get_equity()
        for sym in settings.ACTIVE_SYMBOLS:
            with self._positions_lock:
                sym_count = sum(1 for p in self.positions.values() if p.symbol == sym)
                if sym_count >= settings.MAX_PER_SYMBOL_POSITIONS:
                    continue
                if len(self.positions) >= settings.MAX_OPEN_TRADES:
                    break

            try:
                ctx = market_data.get_market_context(sym)
                hint = ctx.momentum_1h if ctx.momentum_1h in ("LONG", "SHORT") else ("LONG" if (ctx.rsi_1h or 50) > 50 else "SHORT")
                strat_eval = confluence_strategy.evaluate(sym, hint, ctx, equity)
                if strat_eval["blocked"]:
                    continue

                fast_ok, fast_bonus, fast_reason = self.hybrid_ai.tier1_fast_gate(sym, hint, ctx)
                if not fast_ok:
                    continue

                ai_dec = AISignalDecision(
                    signal=hint,
                    confidence=0,  # heuristic, not a calibrated probability
                    regime=ctx.regime.value,
                    reason=f"Scan Now: {fast_reason}",
                    key_drivers=["Multi-Asset Scanner", "Microstructure Confluence"]
                )
                self.latest_ai_event = {
                    "symbol": sym,
                    "signal": ai_dec.signal,
                    "confidence": ai_dec.confidence,
                    "reason": ai_dec.reason
                }

                accepted = self._open_position(
                    sym, hint, 5 + fast_bonus, strat_eval["position_size"],
                    [f"Scan Now Confluence ({fast_reason})"], ["universe_scan"], ai_dec, ctx
                )
                opened += int(bool(accepted))
            except Exception as e:
                logger.warning(f"[ScanNow] Error scanning {sym}: {e}")
        return opened


    def inject_manual_trade(self, symbol: str, direction: str, size: Optional[float], force: bool):
        self.queue.add(Signal(
            symbol=symbol,
            direction=direction,
            source="manual",
            reason=f"Manual user trigger {'[FORCE]' if force else ''}",
            score=10 if force else 5,
            manual=True,
            size_override=size,
            force=force
        ))

    def _open_position(
        self,
        symbol: str,
        direction: str,
        score: int,
        usdt_size: float,
        reasons: List[str],
        sources: List[str],
        ai_decision: AISignalDecision,
        ctx: MarketContext
    ):
        started = time.perf_counter()
        try:
            with self._state_change_lock:
                return self._admit_and_open(symbol, direction, score, usdt_size, reasons, sources, ai_decision, ctx)
        except Exception:
            self.telemetry.record_error("entry_path")
            raise
        finally:
            self.telemetry.duration("entry_path", time.perf_counter() - started)

    def _reject(self, symbol, reason):
        self.last_admission = {"symbol": symbol, "accepted": False, "reason": reason}
        self.telemetry.record_admission(False, reason)
        return False

    def _admit_and_open(self, symbol, direction, score, usdt_size, reasons, sources, ai_decision, ctx):
        if self.live_mode or not self.ai_trading_active or telegram_service.paused:
            return self._reject(symbol, "Entry paused or live mode disabled")
        if symbol not in settings.ACTIVE_SYMBOLS or ctx.symbol != symbol:
            return self._reject(symbol, "Unknown or mismatched symbol")
        if not ctx.data_ready or not 0 <= time.monotonic() - ctx.observed_at <= 10:
            return self._reject(symbol, "Market context is stale or incomplete")
        price = self._fill_price(symbol, direction)
        atr_val = ctx.atr
        if not positive(price) or not positive(atr_val):
            return self._reject(symbol, "No fresh executable quote or ATR")
        sign = 1 if direction == "LONG" else -1
        tp1 = price + sign * atr_val * settings.ATR_TP1_MULT
        tp2 = price + sign * atr_val * settings.ATR_TP2_MULT
        sl = price - sign * atr_val * settings.ATR_SL_MULT
        if not positive(tp2):
            return self._reject(symbol, "Invalid second target")
        with self._positions_lock:
            if any(self._get_fast_price(p.symbol) is None for p in self.positions.values()):
                return self._reject(symbol, "Cannot value existing positions with fresh quotes")
            equity = self.get_equity()
            metrics = db.get_daily_metrics()
            allowed, why = risk_manager.check_guardrails(metrics["pnl"], self.consecutive_losses, equity)
            if not allowed:
                return self._reject(symbol, why)
            why = admission_reason(
                symbol=symbol, direction=direction, size=usdt_size, equity=equity,
                price=price, atr=atr_val, stop=sl, target=tp1,
                leverage=settings.DEFAULT_LEVERAGE, fee_rate=self.paper_account.taker_fee_pct,
                risk_pct=settings.RISK_PER_TRADE_PCT, min_size=settings.MIN_TRADE_USDT,
                max_size=settings.MAX_TRADE_USDT, positions=self.positions.values(),
                max_positions=settings.MAX_OPEN_TRADES, max_per_symbol=settings.MAX_PER_SYMBOL_POSITIONS,
                max_heat=settings.MAX_PORTFOLIO_HEAT, correlation_groups=settings.CORRELATION_GROUPS,
                correlation_limit=settings.CORRELATION_LIMIT_PCT)
            if why:
                return self._reject(symbol, why)
        qty = (usdt_size * settings.DEFAULT_LEVERAGE) / price
        if not self.paper_account.reserve_margin(usdt_size):
            return self._reject(symbol, "Insufficient paper cash including entry fee")

        new_pos = Position(
            symbol=symbol,
            direction=direction,
            entry=price,
            tp=tp1,
            tp2=tp2,
            sl=sl,
            atr=atr_val,
            qty=qty,
            usdt_size=usdt_size,
            reason=" | ".join(reasons[:2]),
            sources=sources,
            score=score,
            ai_reason=ai_decision.reason,
            leverage=settings.DEFAULT_LEVERAGE
        )

        with self._positions_lock:
            self.positions[new_pos.id] = new_pos
            self.last_admission = {"symbol": symbol, "accepted": True, "reason": "Paper admission passed"}
            self.telemetry.record_admission(True)
            invested_margin = sum(p.usdt_size for p in self.positions.values())

        equity = self.get_equity()
        remaining_balance = self.paper_account.cash if not self.live_mode else (equity - invested_margin)
        daily_metrics = db.get_daily_metrics()

        # Notify via Telegram & WhatsApp (Owner Only)
        self.notifications.submit(telegram_service.notify_trade_open,
                                  new_pos.model_copy(deep=True), score, ctx.regime.value, ai_decision.reason)
        self.notifications.submit(whatsapp_service.notify_trade_open,
            pos=new_pos.model_copy(deep=True),
            score=score,
            regime=ctx.regime.value,
            reason=ai_decision.reason,
            equity=equity,
            invested_margin=invested_margin,
            remaining_balance=remaining_balance,
            daily_pnl=daily_metrics["pnl"]
        )
        return True

    def _close_position(self, pos: Position, reason: str, protect_reasons: Optional[List[str]] = None):
        with self._state_change_lock:
            return self._settle_position(pos, reason, protect_reasons)

    def _settle_position(self, pos, reason, protect_reasons=None):
        symbol = pos.symbol
        with self._positions_lock:
            if pos.id not in self.positions:
                return False
        price = self._fill_price(symbol, pos.direction, closing=True)
        if not positive(price):
            return False
        mult = pos.leverage * pos.usdt_size
        pnl = ((price - pos.entry) / pos.entry * mult) if pos.direction == "LONG" else ((pos.entry - price) / pos.entry * mult)

        if self.live_mode:
            self.binance.close_market_position(symbol, pos.direction, pos.qty)
        else:
            pnl = self.paper_account.release_margin(pos.usdt_size, pnl, pos.qty * price, pos.leverage)

        with self._positions_lock:
            self.positions.pop(pos.id, None)

        if pnl < 0:
            self.consecutive_losses += 1
        else:
            self.consecutive_losses = 0

        # Persist trade record with real world UTC timestamp
        equity = self.get_equity()
        record = TradeRecord(
            timestamp=datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S UTC"),
            symbol=symbol,
            direction=pos.direction,
            entry=pos.entry,
            exit=price,
            pnl=round(pnl, 8),
            reason=reason,
            sources=pos.sources,
            score=pos.score,
            ai_reason=pos.ai_reason,
            equity=round(equity, 2),
            profit_protected=bool(protect_reasons),
            live=self.live_mode,
            leverage=pos.leverage
        )
        db.record_trade(record)

        # Notify
        daily_metrics = db.get_daily_metrics()
        with self._positions_lock:
            active_invested = sum(p.usdt_size for p in self.positions.values())
        remaining_balance = self.paper_account.cash if not self.live_mode else (equity - active_invested)

        if protect_reasons:
            self.notifications.submit(telegram_service.notify_profit_protect,
                symbol, pos.direction, pnl, pos.peak_pnl, protect_reasons, equity
            )
            self.notifications.submit(whatsapp_service.send_owner_alert,
                f"🛡️ *SIA-TradeX: Capital Protected!* 💖\n\n"
                f"Satnam ji, position securely closed:\n"
                f"• *Asset:* {symbol} ({pos.direction})\n"
                f"• *Realized Trade PnL:* {pnl:+,.2f} USDT\n"
                f"• *Released Margin Back to Cash:* ${pos.usdt_size:,.2f} USDT\n"
                f"• *Active Invested in Other Trades:* ${active_invested:,.2f} USDT\n"
                f"• *Remaining Available Balance:* ${remaining_balance:,.2f} USDT\n"
                f"• *Total Account Equity:* ${equity:,.2f} USDT\n"
                f"• *Today's Cumulative Profit:* {'+' if daily_metrics['pnl']>=0 else ''}${daily_metrics['pnl']:.2f} USDT\n"
                f"• *Protection Reason:* {', '.join(protect_reasons)}"
            )
        else:
            self.notifications.submit(telegram_service.notify_trade_close,
                symbol, pos.direction, pnl, reason, daily_metrics["pnl"], equity
            )
            self.notifications.submit(whatsapp_service.notify_trade_close,
                symbol=symbol,
                side=pos.direction,
                pnl=pnl,
                reason=reason,
                daily_pnl=daily_metrics["pnl"],
                equity=equity,
                remaining_balance=remaining_balance,
                released_margin=pos.usdt_size,
                invested_margin=active_invested,
                wins=daily_metrics["wins"],
                losses=daily_metrics["losses"]
            )

        return True

    def _process_signal_batch(self):
        equity = self.get_equity()
        metrics = db.get_daily_metrics()

        # Guardrails check
        can_trade, guard_reason = risk_manager.check_guardrails(
            metrics["pnl"], self.consecutive_losses, equity
        )
        if not can_trade or telegram_service.paused or not self.ai_trading_active:
            self.queue.clear()
            return

        # Manual requests still pass the same hard admission gate.
        manual_signals = self.queue.pop_manual()
        for sig in manual_signals:
            ctx = market_data.get_market_context(sig.symbol)
            ai_decision = AISignalDecision(signal=sig.direction, confidence=0,
                                          reason="Manual request; no calibrated probability")
            size = sig.size_override if sig.size_override is not None else settings.MIN_TRADE_USDT
            self._open_position(
                sig.symbol, sig.direction, sig.score, size,
                [sig.reason], [sig.source], ai_decision, ctx
            )

        # Automated pipeline runs ONLY when AI trading is active
        if not self.ai_trading_active:
            self.queue.flush_merged()
            return

        # 0. Check Microstructure Liquidation Cascades (Leading Alpha)
        for sym in settings.ACTIVE_SYMBOLS:
            liq_sig = self.microstructure.check_liquidation_cascade(sym)
            if liq_sig:
                self.queue.add(liq_sig)

        # 2. Process automated confluence signals
        merged_signals = self.queue.flush_merged()


        for item in merged_signals:
            sym = item["symbol"]
            direction = item["direction"]

            with self._positions_lock:
                sym_count = sum(1 for p in self.positions.values() if p.symbol == sym)
                if sym_count >= settings.MAX_PER_SYMBOL_POSITIONS:
                    continue
                if len(self.positions) >= settings.MAX_OPEN_TRADES:
                    break

            ctx = market_data.get_market_context(sym)

            # Quantitative Confluence Strategy Evaluation
            strat_eval = confluence_strategy.evaluate(sym, direction, ctx, equity)
            if strat_eval["blocked"]:
                continue

            # Risk & Correlation Check
            with self._positions_lock:
                corr_blocked, _ = risk_manager.check_correlation_exposure(
                    sym, direction, self.positions, equity
                )
                if corr_blocked:
                    continue

                heat_ok, _ = risk_manager.check_portfolio_heat(
                    self.positions, strat_eval["position_size"], equity
                )
                if not heat_ok:
                    continue

            # Tier-1 Local Fast Gate (<200 µs hot path verification)
            fast_ok, fast_bonus, fast_reason = self.hybrid_ai.tier1_fast_gate(sym, direction, ctx)
            if not fast_ok:
                continue

            # Trigger Tier-2 Asynchronous Gemini Update in background
            if settings.GEMINI_AUTO_TRADE:
                self.hybrid_ai.tier2_async_update(sym, ctx, direction=direction)

            ai_decision = AISignalDecision(
                signal=direction,
                confidence=0,  # heuristic, not a calibrated probability
                regime=ctx.regime.value,
                reason=fast_reason,
                key_drivers=["Microstructure", "Tier-1 Fast Gate"]
            )
            self.latest_ai_event = {
                "symbol": sym,
                "signal": ai_decision.signal,
                "confidence": ai_decision.confidence,
                "reason": ai_decision.reason
            }

            total_score = item["score"] + strat_eval["score_bonus"] + fast_bonus
            if total_score >= settings.MIN_SIGNAL_SCORE:
                self._open_position(
                    sym, direction, total_score, strat_eval["position_size"],
                    item["reasons"], item["sources"], ai_decision, ctx
                )

    def _check_positions_health(self):
        with self._state_change_lock:
            self._monitor_positions()

    def _monitor_positions(self):
        """Monitors open positions for Take Profit, Stop Loss, Trailing Stops, and Smart Exits."""
        with self._positions_lock:
            active_positions = list(self.positions.values())

        for pos in active_positions:
            sym = pos.symbol
            price = self._fill_price(sym, pos.direction, closing=True)
            if not positive(price):
                continue

            mult = pos.leverage * pos.usdt_size
            pnl_usd = ((price - pos.entry) / pos.entry * mult) if pos.direction == "LONG" else ((pos.entry - price) / pos.entry * mult)

            # Update Peak PnL
            if pnl_usd > pos.peak_pnl:
                pos.peak_pnl = pnl_usd

            # Check hard stops before any indicator-based decision.
            if (pos.direction == "LONG" and price <= pos.sl) or (pos.direction == "SHORT" and price >= pos.sl):
                self._close_position(pos, "STOP LOSS HIT")
                continue
            ctx = market_data.peek_market_context(sym)
            if ctx and ctx.data_ready:
                if ctx.rsi_5m is not None:
                    pos.last_rsi5 = ctx.rsi_5m
                pp_title, pp_reasons = ProfitProtector.evaluate(pos, price, pnl_usd, ctx)
                if pp_title:
                    self._close_position(pos, pp_title, protect_reasons=pp_reasons)
                    continue

            # 1.5 Partial TP1: Lock 50% Profit at Target 1 and shift Stop-Loss to Breakeven
            if not pos.tp1_done:
                tp1_hit = (pos.direction == "LONG" and price >= pos.tp) or (pos.direction == "SHORT" and price <= pos.tp)
                if tp1_hit:
                    half_usdt = pos.usdt_size * 0.5
                    half_qty = pos.qty * 0.5
                    half_pnl = pnl_usd * 0.5

                    if self.live_mode:
                        self.binance.close_market_position(sym, pos.direction, half_qty)
                        # Replace exchange SL order with breakeven SL for remaining half quantity
                        if self.binance.client:
                            try:
                                self.binance.client.futures_cancel_all_open_orders(symbol=sym)
                                opp_side = "SELL" if pos.direction == "LONG" else "BUY"
                                sl_rounded = self.binance.round_price(sym, pos.entry)
                                self.binance.client.futures_create_order(
                                    symbol=sym,
                                    side=opp_side,
                                    type="STOP_MARKET",
                                    stopPrice=sl_rounded,
                                    closePosition=True
                                )
                            except Exception as e:
                                logger.warning(f"[Binance] Could not set breakeven SL order on {sym}: {e}")
                    else:
                        half_pnl = self.paper_account.release_margin(half_usdt, half_pnl, half_qty * price, pos.leverage)

                    pos.tp1_done = True
                    pos.usdt_size = half_usdt
                    pos.qty = half_qty
                    # Move SL to entry price (fees and gaps can still cause losses)
                    pos.sl = pos.entry
                    pos.peak_pnl = max(0.0, pnl_usd * 0.5)

                    # Record Partial Win to DB
                    db.record_trade(TradeRecord(
                        timestamp=datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S UTC"),
                        symbol=sym, direction=pos.direction, entry=pos.entry, exit=price,
                        pnl=round(half_pnl, 8), reason="PARTIAL TP1 (50% locked)",
                        sources=pos.sources, score=pos.score, ai_reason=pos.ai_reason,
                        equity=self.get_equity(), profit_protected=True, live=self.live_mode, leverage=pos.leverage
                    ))
                    equity = self.get_equity()
                    with self._positions_lock:
                        active_invested = sum(p.usdt_size for p in self.positions.values())
                    remaining_balance = self.paper_account.cash if not self.live_mode else (equity - active_invested)
                    daily_metrics = db.get_daily_metrics()

                    self.notifications.submit(telegram_service.send_message,
                        f"🎯 <b>[TP1 HIT] {sym} ({pos.direction})</b>\n"
                        f"Locked 50% Gain: <b>+${half_pnl:.2f}</b>\n"
                        f"SL moved to Breakeven (<code>${pos.entry:,.4f}</code>). Fees and price gaps can still result in losses."
                    )
                    self.notifications.submit(whatsapp_service.notify_tp1_hit,
                        symbol=sym,
                        side=pos.direction,
                        entry=pos.entry,
                        exit_price=price,
                        locked_pnl=half_pnl,
                        released_margin=half_usdt,
                        remaining_margin=half_usdt,
                        remaining_balance=remaining_balance,
                        equity=equity,
                        daily_pnl=daily_metrics["pnl"]
                    )
                    continue

            # 2. Hard Take Profit & Stop Loss
            if pos.direction == "LONG":
                if price >= pos.tp2:
                    self._close_position(pos, "TAKE PROFIT (Target 2 Hit)")
                    continue
                elif price <= pos.sl:
                    self._close_position(pos, "STOP LOSS HIT")
                    continue
            else:
                if price <= pos.tp2:
                    self._close_position(pos, "TAKE PROFIT (Target 2 Hit)")
                    continue
                elif price >= pos.sl:
                    self._close_position(pos, "STOP LOSS HIT")
                    continue

            # 3. Trailing Stop
            if settings.TRAILING_STOP:
                trig_usd = pos.usdt_size * (settings.TRAILING_TRIGGER_PCT / 100.0)
                dist_usd = pos.usdt_size * (settings.TRAILING_DISTANCE_PCT / 100.0)
                if pos.peak_pnl >= trig_usd and pnl_usd <= (pos.peak_pnl - dist_usd):
                    self._close_position(pos, "TRAILING STOP TRIGGERED")
                    continue

            # Cloud model calls do not belong on the position-monitoring thread.
            age_min = (time.time() - pos.ts) / 60.0

            # 5. Dynamic Scalp Profit Lock & Microstructure Reversal
            ofi = self.microstructure.get_order_flow_imbalance(sym)
            if age_min >= 2.0:
                # Strong adverse microstructure shift
                if pos.direction == "LONG" and ofi < -0.35:
                    self._close_position(pos, f"OFI ADVERSE REVERSAL ({ofi:+.2f})")
                    continue
                elif pos.direction == "SHORT" and ofi > 0.35:
                    self._close_position(pos, f"OFI ADVERSE REVERSAL ({ofi:+.2f})")
                    continue

            # 6. Time-based Capital Rotation Exit (Prevents indefinitely stalled trades)
            # If trade has been open > 15 mins and is in green (+0.30% gain or more), lock profit
            if age_min >= 15.0 and pnl_usd >= (pos.usdt_size * 0.003):
                self._close_position(pos, f"SCALP PROFIT HARVEST (+${pnl_usd:.2f} at {age_min:.0f}m)")
                continue

            # If trade has been open > 35 mins without hitting TP, rotate capital
            if age_min >= 35.0:
                self._close_position(pos, f"MAX DURATION ROTATION ({age_min:.0f}m limit)")
                continue


    def _autonomous_quant_scalper(self):
        """Continuous high-frequency quant scalper scanning 5m microstructure rapidly across all active symbols."""
        idx = 0
        while self.running:
            if not self.ai_trading_active:
                time.sleep(1.0)
                continue
            try:
                sym = settings.ACTIVE_SYMBOLS[idx % len(settings.ACTIVE_SYMBOLS)]
                idx += 1
                with self._positions_lock:
                    sym_count = sum(1 for p in self.positions.values() if p.symbol == sym)
                if sym_count >= settings.MAX_PER_SYMBOL_POSITIONS:
                    time.sleep(0.05)
                    continue

                ctx = market_data.get_market_context(sym)
                ofi = self.microstructure.get_order_flow_imbalance(sym)

                # High-Expectancy Microstructure Scalp Trigger
                if ctx.momentum_1h == "LONG" and ctx.rsi_5m and (35.0 <= ctx.rsi_5m <= 65.0) and ofi > 0.05:
                    self.queue.add(Signal(
                        symbol=sym,
                        direction="LONG",
                        source="quant_scalper",
                        reason=f"Quant Scalp Long: Trend + OFI {ofi:+.2f} + RSI {ctx.rsi_5m:.0f}",
                        score=3,
                        confidence=0
                    ))
                elif ctx.momentum_1h == "SHORT" and ctx.rsi_5m and (35.0 <= ctx.rsi_5m <= 65.0) and ofi < -0.05:
                    self.queue.add(Signal(
                        symbol=sym,
                        direction="SHORT",
                        source="quant_scalper",
                        reason=f"Quant Scalp Short: Trend + OFI {ofi:+.2f} + RSI {ctx.rsi_5m:.0f}",
                        score=3,
                        confidence=0
                    ))
            except Exception:
                logger.exception("Engine worker cycle failed")
            time.sleep(0.5)

    def _autonomous_gemini_scanner(self):
        """Rotates through active symbols periodically to detect AI setups."""
        idx = 0
        while self.running:
            if not self.ai_trading_active:
                time.sleep(1.0)
                continue
            try:
                sym = settings.ACTIVE_SYMBOLS[idx % len(settings.ACTIVE_SYMBOLS)]
                idx += 1
                ctx = market_data.get_market_context(sym)
                hint = ctx.momentum_1h if ctx.momentum_1h in ("LONG", "SHORT") else ("LONG" if (ctx.rsi_1h or 50) > 50 else "SHORT")
                decision = gemini_service.evaluate_signal(sym, hint, ctx)
                if decision.signal in ("LONG", "SHORT") and decision.confidence >= settings.GEMINI_AUTO_MIN_CONF:
                    self.queue.add(Signal(
                        symbol=sym,
                        direction=decision.signal,
                        source="gemini_auto",
                        reason=f"Gemini [{decision.confidence}%]: {decision.reason}",
                        score=3 if decision.confidence >= 75 else 2,
                        confidence=decision.confidence
                    ))
            except Exception:
                logger.exception("Engine worker cycle failed")
            time.sleep(max(5.0, settings.GEMINI_AUTO_SCAN_SEC))

    def _autonomous_alpha_alarm_scanner(self):
        """
        Continuous 24/7 background alpha trader and scanner:
        Evaluates prime assets using institutional confluence (TTM Squeeze, Sweeps, ADX, EMAs).
        When a high-conviction setup (>= 85%) is identified:
        - Automatically enters a paper trade if symbol not already in trade
        - Sets asymmetric TP1 (50% scale-out + BE), TP2, SL
        - Automatically notifies Satnam ji on WhatsApp
        """
        universe = ["PAXGUSDT", "BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "AVAXUSDT", "SUIUSDT"]
        while self.running:
            if not self.ai_trading_active:
                time.sleep(2.0)
                continue
            try:
                for sym in universe:
                    with self._positions_lock:
                        if any(p.symbol == sym for p in self.positions.values()):
                            continue
                        if len(self.positions) >= settings.MAX_OPEN_TRADES:
                            break

                    ctx = market_data.get_market_context(sym)
                    if not ctx or not ctx.price:
                        continue

                    price = ctx.price
                    candles_1h = market_data.klines(sym, interval="1h", limit=50)
                    if not candles_1h or len(candles_1h) < 25:
                        continue

                    closes = [c["close"] for c in candles_1h]
                    ema20 = Indicators.ema(closes, 20)
                    ema50 = Indicators.ema(closes, 50)
                    rsi14 = ctx.rsi_1h or Indicators.rsi(closes, 14) or 50.0
                    atr14 = ctx.atr or Indicators.atr(candles_1h, 14) or (price * 0.015)
                    squeeze_info = Indicators.ttm_squeeze(candles_1h, 20)
                    sweep_info = Indicators.liquidity_sweep(candles_1h, 20)
                    adx_score = ctx.adx or 20.0

                    trend = "BULLISH" if price > ema20 and ema20 > ema50 else ("BEARISH" if price < ema20 and ema20 < ema50 else "CHOP")
                    bias = "NEUTRAL"
                    confidence = 50

                    if sweep_info:
                        if sweep_info.get("direction") == "LONG":
                            bias = "LONG"
                            confidence += 28
                        elif sweep_info.get("direction") == "SHORT":
                            bias = "SHORT"
                            confidence += 28

                    if trend == "BULLISH" and bias != "SHORT":
                        bias = "LONG"
                        confidence += 20
                    elif trend == "BEARISH" and bias != "LONG":
                        bias = "SHORT"
                        confidence += 20

                    if not squeeze_info["squeeze_on"]:
                        mom = squeeze_info.get("momentum", 0.0)
                        if bias == "LONG" and mom > 0:
                            confidence += 15
                        elif bias == "SHORT" and mom < 0:
                            confidence += 15

                    if adx_score >= 25.0:
                        confidence += 10

                    confidence = max(40, min(96, confidence))

                    if bias in ("LONG", "SHORT") and confidence >= 85:
                        reason = f"Institutional Alpha: {trend} | ADX {adx_score:.1f} | {'Squeeze ON' if squeeze_info['squeeze_on'] else 'Squeeze Fired'}"
                        ai_dec = AISignalDecision(
                            signal=bias,
                            confidence=0,
                            regime=ctx.regime.value if ctx.regime else "UNKNOWN",
                            reason=reason,
                            key_drivers=["Institutional Confluence", "TTM Squeeze", "ADX Trend"]
                        )
                        size = min(settings.MAX_TRADE_USDT, max(settings.MIN_TRADE_USDT, self.get_equity() * (settings.RISK_PER_TRADE_PCT / 100.0) * 2.0))
                        accepted = self._open_position(
                            symbol=sym,
                            direction=bias,
                            score=confidence // 10,
                            usdt_size=round(size, 2),
                            reasons=[reason],
                            sources=["alpha_alarm_scanner"],
                            ai_decision=ai_dec,
                            ctx=ctx
                        )
                        if accepted:
                            logger.info("[AlphaScanner] Paper entry accepted for %s %s", sym, bias)
            except Exception as e:
                logger.warning(f"[AlphaScanner] Error: {e}")

            time.sleep(30.0)

    def _position_monitor_loop(self):
        while self.running:
            started = time.perf_counter()
            try:
                self._check_positions_health()
            except Exception:
                self.telemetry.record_error("position_monitor")
                logger.exception("Position monitor cycle failed")
            finally:
                self.telemetry.duration("position_monitor", time.perf_counter() - started)
            time.sleep(0.05)

    def run(self):
        self.running = True

        # Position monitoring must not share a worker with blocking REST/AI analysis.
        threads = [
            ("position_monitor", self._position_monitor_loop),
            ("websocket_stream", self.stream.start),
            ("quant_scalper", self._autonomous_quant_scalper),
            ("alpha_alarm_scanner", self._autonomous_alpha_alarm_scanner),
            ("polymarket", self.polymarket.run_loop),
            ("news", self.news.run_loop),
            ("telegram", telegram_service.run_loop),
        ]
        if settings.GEMINI_AUTO_TRADE:
            threads.append(("gemini_scanner", self._autonomous_gemini_scanner))
        for name, target in threads:
            t = threading.Thread(target=target, name=name, daemon=True)
            t.start()

        last_snap = 0.0
        while self.running:
            started = time.perf_counter()
            try:
                self._process_signal_batch()
            except Exception:
                self.telemetry.record_error("signal_batch")
                logger.exception("Signal batch failed")
            finally:
                self.telemetry.duration("signal_batch", time.perf_counter() - started)
            now = time.monotonic()
            if now - last_snap >= 5.0:
                started = time.perf_counter()
                try:
                    with self._positions_lock:
                        self.paper_account.snapshot(self.positions, self._get_fast_price)
                    last_snap = now
                except Exception:
                    self.telemetry.record_error("snapshot")
                    logger.exception("Equity snapshot failed")
                    last_snap = now  # Do not hammer a failing database.
                finally:
                    self.telemetry.duration("snapshot", time.perf_counter() - started)
            time.sleep(0.05)  # Target cadence; actual cycle timing is measured.

    def stop(self):
        self.running = False
        self.stream.stop()
        self.polymarket.stop()
        self.news.stop()
        telegram_service.stop()
        self.notifications.close()
