# SIA-TradeX Pro v3 — Research preview

A modular cryptocurrency futures strategy research and paper-trading engine. This branch is deliberately **paper-only** in its supported modular entry point, `run.py`. It does not demonstrate a profitable strategy, and it must not be deployed with real funds. Legacy scripts and live executor classes are retained for compatibility/reference and are **not** covered by the paper-only safety boundary; do not run them with exchange credentials.

## Expanded 2025–2026 comparison

[Compare 56 active variants and two references](docs/STRATEGY_LAB.md). The trend-filtered 20-day breakout led the two-year BTC and ETH simulation at +6.82% with 1.73% hourly-close drawdown. The quarterly model gained 5.72%. This offline experiment leaves the paper dashboard and execution settings unchanged.

## Trained breakout model

Open **Breakout model → Check closed hour** on the local paper dashboard to inspect BTC and ETH decisions and their reasons. The model runs on request and has no execution path. It trailed the original rule in the longer test. A new fit on 404 historical breakouts gained 0.57% in December 2026 over just five simulated trades. See the [training report, losses, decision rules and reproduction steps](docs/MODEL.md).

## Historical comparison

[Read the BTC and ETH report and trade audit](docs/BTC_STUDY.md). Across January 2025 through November 2026, the exploratory equal-capital test ranked the 20-day breakout first at +5.62% cumulative after modeled costs and funding. The independently nominated 7/28-day EMA rule led on BTC in the original test. The two-market ranking was assembled after reviewing the individual markets. These are hourly research models and the trading defaults remain unchanged.

## Changes in this preview

- **Less redundant work:** bounded, per-key single-flight REST cache; short-lived market-context cache; thread-local HTTP sessions; independent position-monitor loop. Stop/target simulation no longer waits on a cloud-model call. Excel export is explicit instead of synchronously rewriting the workbook after each exit.
- **Cleaner signals:** repeats from the same source no longer multiply the signal score. Queues are bounded, expired signals are dropped and fast/manual requests expire after 15 seconds. Source scores are heuristic, not calibrated probabilities.
- **One hard paper-admission gate:** every modular engine entry, including manual and scanner entries, checks pause state, fresh executable bid/ask, usable recent context, current equity, position and correlation caps, actual requested margin, estimated stop loss plus fees and target economics. A rejection reason is exposed in the dashboard.
- **More honest paper fills and PnL:** buy at ask, sell at bid, and refuse a simulated exit when bid/ask is unavailable or stale. The default assumed taker fee is 0.05% per side; fee schedules vary. Each closed slice journals PnL net of allocated entry and actual simulated exit fees. Moving the stop to entry does not guarantee breakeven.
- **Bounded background AI:** at most two tier-2 workers, per-symbol refresh cooldown, expiring cached model decisions. The blocking Gemini smart-exit call is intentionally disabled in this preview; deterministic exits still operate.
- **Testable paper architecture:** injected fixture services support actual engine and API integration tests without external connections, while the supported engine has no live-order adapter. Full and partial exits write their journal record before mutating simulated cash and margin. Process-crash recovery is not yet implemented.
- **Journal performance and mark visibility:** daily reporting is refreshed on report/export requests rather than each exit; stale quotes are labeled and provisional equity is identified on the dashboard.
- **Separate research data:** default SQLite file `sia_tradex_research.db` and explicit research Excel export, leaving the original journal and workbook untouched by default.

## Run locally

Requires Python 3.10+. Install dependencies:

```powershell
python -m pip install -r requirements.txt
```

Use a fresh environment or a copy of `.env.example`; leave exchange API keys empty for paper research. The market data feed uses public Binance futures data when accessible. Optional AI/news/notification keys can be configured in your private environment, not committed to Git. Disable optional Gemini scans with `GEMINI_AUTO_TRADE=false` (notifications also require their own credentials).

```powershell
python run.py --paper
```

Dashboard: http://127.0.0.1:8080. Keep the dashboard local; it has control endpoints and is not a hardened authenticated service. The modular engine rejects `--live` and live-mode toggles. The original branch and legacy scripts are unchanged by this preview.

Verify offline components:

```powershell
python -m unittest tests.test_research -v
python -m pytest
```

The first command tests core aggregation, concurrent cache reuse, quote validity, portfolio admission, simulated fee arithmetic and descriptive metrics without market data or API keys. The concurrent-cache test makes 16 simultaneous clients share one loader invocation. This is not an exchange-latency benchmark.

Once paper trades have been recorded, measure the research journal:

```powershell
python -m scripts.measure_research
python scripts/export_excel_ledger.py
```

The report shows net realized PnL, mean net PnL, winning/losing/flat closed slices, profit factor (null when undefined) and realized drawdown. Partial exits are counted as separate slices, not complete round trips. Explicit Excel export uses `SIA_TradeX_Research_Ledger.xlsx`. Do not point v3 at the old gross-PnL journal.

## Validation and known limitations

The separate [BTC historical study](docs/BTC_STUDY.md) includes signed funding, walk-forward comparisons and cost stress. Full-engine validation, realistic depth and queue fills, liquidation, robust recovery on restart, exchange order reconciliation and authentication remain open. The simulator uses the displayed top of book, not guaranteed fills. Missing/stale prices can leave positions open until valid quotes return. Equity is marked at midpoint, and the closed-slice report is not full mark-to-market drawdown. Existing configured exposure limits are preserved; they may be inappropriate for any real account.

Latency improvements are architectural; measure end-to-end timings under representative feed conditions before interpreting them as actual performance gains. Network timeouts, locks, notifications and database writes can still delay processing. The strategy scores and model scores are not probabilities of profit. No live order or exchange deployment is required to evaluate the preview.

The legacy directory, scripts and live execution components are outside the scope of this research preview.

## Project structure

- `core/`: typed signals/positions, bounded queues, cache, paper risk and metrics.
- `data/`: market data and public feeds.
- `strategies/`: indicators, regime and confluence analysis.
- `ai/`: optional Gemini evaluation.
- `execution/`: paper accounting, risk and legacy live components.
- `storage/`: SQLite and Excel export.
- `ui/`: local dashboard and optional notifications.

## Offline strategy evaluation and operational timing

See [the research goal and validation plan](docs/RESEARCH_GOAL.md) for the current checklist, data format, limitations and synthetic results.

```powershell
$env:SIA_RESEARCH_OFFLINE = "1"
python -m unittest tests.test_research tests.test_replay tests.test_runtime_telemetry tests.test_candle_import tests.test_paper_engine_integration tests.test_hourly_study tests.test_btc_audit -v
python -m scripts.benchmark_research
python -m scripts.benchmark_journal
python -m scripts.backtest_research --synthetic
python -m scripts.backtest_research --csv path/to/authorized_candles.csv
```

The replay is an independent one-position OHLCV research proxy: it enters on the next bar, applies modeled fees and slippage, selects candidates on chronological training windows, and compares them on non-overlapping test windows. It is not a backtest of the full engine. No exchange connection or credentials are needed. To normalize locally downloaded Binance USD-M futures kline archives, see the archive-import command in the validation plan. For the fabricated dataset, the train-selected MACD/multi-timeframe model underperformed the simpler EMA baseline at nominal costs. These synthetic results are not evidence of profitability.

The paper dashboard now shows process-local entry/monitor timings, cache activity and notification drops. Entry/exit alerts are dispatched through a bounded best-effort worker; the entry/exit state path no longer waits for remote provider delivery. Local callback completion is not guaranteed notification delivery.
