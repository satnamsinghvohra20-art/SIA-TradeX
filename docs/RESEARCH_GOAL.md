# SIA-TradeX research goal

**Objective:** make the paper-trading research system more reliable, measurable and evidence-driven. Do not promote untested rules, enable real-money execution, or represent simulation results as expected returns.

## Current checklist

- [x] Preserve the original main branch and isolate research changes in a review branch.
- [x] Consolidate hard paper-entry admission and reject stale data.
- [x] Bound signal and AI work; improve fee accounting and decision visibility.
- [x] Add a causal OHLCV replay model with costs, uncertain intrabar ordering, gap-aware stops, chronological train/test separation, and a baseline comparison.
- [x] Research candidate MACD and completed higher-timeframe confirmation as a separate offline model.
- [x] Benchmark mock concurrent-cache refreshes and report process-local timings at runtime.
- [x] Move entry/exit notifications off the position-state path; bound the queue and expose dropped/error counts.
- [x] Add offline tests, synthetic smoke runs and documented limitations.
- [x] Exercise the actual paper-engine admission, synthetic quote parsing, deterministic position monitoring, SQLite settlement and local FastAPI endpoints with injected offline service fixtures.
- [x] Make full and partial settlements journal-first, with deterministic per-position exit IDs and retry tests.
- [x] Remove full-history daily reporting from the exit path; benchmark journal writes independently and label incomplete marks visibly.
- [ ] Implement and test durable process-restart recovery of open positions, paper cash and pending settlements.
- [x] Obtain real BTCUSDT hourly OHLCV and funding history. Freeze a candidate on development and validation periods, then compare 14 active rules and two references on a chronological test.
- [x] Rebuild the selected strategy with independent decimal arithmetic, cross-check four months against exchange archives, and measure concentration and sensitivity.
- [x] Check the frozen rules through November 2026 on BTC and ETH and independently audit the leading two-market strategy.
- [x] Train a BTC and ETH breakout filter and compare it against the original rule, including on LTC. Keep the model under observation because it failed three evaluation checks.
- [x] Test the fixed refit on December 2026 and compare all 1,488 dashboard observations against continuous historical replay. See the [model report](MODEL.md).
- [ ] Continue collecting new, unexamined periods for the unchanged rules. Treat previously inspected periods as exploratory for any further tuning.
- [ ] Validate actual integrations with dependencies installed, using a controlled paper environment and no broker credentials.
- [ ] Replay the complete paper engine, including asynchronous sources, checked against synchronized historical order-book, funding and open-interest data where available.
- [x] Evaluate which rules merit further paper research. See the [hourly study and audit](BTC_STUDY.md). No candidate was promoted to live execution.

## ZIP reconciliation

The provided project archive differs from the older repository snapshot. It adds MACD, multi-timeframe, open-interest, adaptive sizing, and volatility/funding ideas. The research branch intentionally does not replace the central engine with the archive or publish its private configuration, account data, or other unreviewed source. MACD and completed higher-timeframe confirmation are implemented independently as offline candidates. The hourly study uses recorded funding events for simulated settlement. Open interest and other inputs still need time-aligned observations. Adaptive sizing based on an unvalidated recent win rate is not adopted. The replay proxy is **not** the full paper engine and does not validate the ZIP's existing strategy.

## Reproducible local tests

```sh
SIA_RESEARCH_OFFLINE=1 python -m unittest tests.test_research tests.test_replay tests.test_runtime_telemetry tests.test_candle_import tests.test_paper_engine_integration tests.test_hourly_study tests.test_btc_audit tests.test_breakout_model -v
SIA_RESEARCH_OFFLINE=1 python -m pytest -q
python -m compileall -q .
python -m scripts.benchmark_research
python -m scripts.benchmark_journal
python -m scripts.backtest_research --synthetic
```

The full 142-test pytest suite passed in this development environment, including 15 paper-engine integration tests with temporary SQLite databases, synthetic book-ticker messages, in-process HTTP requests and blocked outbound socket connections. These tests use fixtures for external services. A separate public market data check reproduced a December observation. Authenticated integrations were not exercised. The synthetic replay uses 2,400 fabricated five-minute candles with a deterministic seed; 900 training bars followed by 300 test bars per fold. The test periods are non-overlapping. Parameters are illustrative research assumptions, not recommendations. The cost-stress run holds selected strategies fixed and doubles modeled fees and slippage.

| Fabricated sample only | Baseline EMA | Train-selected candidate |
|---|---:|---:|
| Closed test trades | 128 | 41 |
| Test net change (initial simulated 1,000 units) | +7.90 | -1.56 |
| Test return | +0.79% | -0.16% |
| Close-mark test drawdown | 1.41% | 1.48% |
| Return with doubled modeled costs | -1.16% | -0.65% |

This demonstration **does not establish a trading edge**. The more complex candidate underperformed the baseline at nominal modeled costs; both lost under the higher-cost scenario. It illustrates why performance must be verified on real held-out observations.

The local benchmark ran 16 concurrent same-key mock requests, with 16 loader calls without caching versus 1 with caching on each of three trials. This is reduced duplicate work, not a claim about exchange-latency improvement. Timing depends on the machine and load.

## Run on actual authorized historical data

Prepare a local CSV containing regularly spaced, complete candles of one instrument and interval, in increasing UTC order:

```csv
timestamp,open,high,low,close,volume
2025-01-01T00:00:00Z,100,101,99,100.5,120
2025-01-01T00:05:00Z,100.5,102,100,101,130
```

The numbers above are a fabricated format example. The timestamp is the **open** of the candle, as an ISO timestamp with explicit time zone or Unix milliseconds. No account keys, trades, or user identification are needed.

```sh
python -m scripts.backtest_research --csv path/to/authorized_candles.csv --train-bars 900 --test-bars 300
```

For [Binance public USD-M futures kline archives](https://github.com/binance/binance-public-data), download files for a single instrument and fixed interval from an authorized source, then normalize them locally (no account API keys needed). Example filenames below illustrate syntax, not an instrument or trading recommendation:

```sh
python -m scripts.import_futures_candles --symbol BTCUSDT --interval 5m --output research_candles.csv BTCUSDT-5m-2025-01.zip BTCUSDT-5m-2025-02.zip
python -m scripts.backtest_research --csv research_candles.csv
```

The importer accepts matching named CSV or ZIP archives, reads the documented futures kline column layout, checks close timestamps and fixed intervals, and never extracts files or overwrites an existing output. Archive authenticity is not independently verified.

The program rejects missing/irregular bars, duplicates and invalid prices. It enters at the next open after a completed candle, chooses the stop on unknown intrabar ordering if both barriers touch, fills unfavorable stop gaps at the opening price, and charges configurable modeled fees and slippage. It compares a fixed EMA baseline with a predeclared candidate grid and allows the candidate to abstain. Each segment is flat at its beginning and end. Model inputs must be deduplicated and correctly time-aligned; the tool cannot independently confirm the provenance of the supplied CSV or whether it actually contains closed candles.

## Runtime measurements

The local dashboard and state API report bounded rolling P50/P95 processing time for entry paths, signal batches, position monitoring and snapshots; counters for hard entry admission; REST/context cache refreshes; and queued, completed, exception and dropped notification callbacks. Local callback completion is not confirmation that a remote messaging provider delivered an alert. Metrics reset on process restart. Timings include lock waits/dependencies but are not exchange-order latency. Notification delivery is best-effort; a full queue drops alerts explicitly without blocking the paper simulation.

Known limitations: OHLCV cannot establish fill sequence or liquidity, and the generic OHLCV command has no actual historical funding, liquidation, order book, exchange leverage or portfolio interactions. The separate BTC study incorporates historical funding. It models one unleveraged synthetic position; its fees, simulated slippage and adverse funding stress are assumptions. Close-mark drawdown is not worst intrabar drawdown. Repeated experimentation against published test results would invalidate their status as untouched holdout data. Full integration benchmarks and a replay of the complete multi-source engine remain outstanding.

## Paper engine integration and journal benchmark

The supported engine now composes injectable paper services and does not import or construct a live order executor during offline tests. The mode is read-only false; both construction with live mode and the mode-toggle endpoint reject live execution. Entry and exit consume simulated executable quote sides. A failed full or partial journal write leaves the relevant paper cash and position quantities intact; the exit can be retried. The database stores one deterministic ID per position exit slice. Cash and open positions are still in memory, **not** transactionally durable with SQLite across process crashes. Reported equity is marked to fresh mid-prices; stale positions are valued provisionally at entry, and the dashboard marks their PnL unavailable. This is not executable liquidation value.

The new journal path omits a full daily-report rebuild on each exit. SQLite connections are closed deterministically, and daily metrics are aggregated in SQL. The reporting API and explicit export rebuild the derived daily table from the authoritative trades table; direct external reads of that derived table may be stale until it is refreshed. The report retains the old ending-balance proxy based on last recorded equity, not an independently reconciled cash balance.

A repeatable local synthetic SQLite benchmark seeded 5,000 fabricated records and took 25 timings for each scenario:

| Operation | Median local wall time |
|---|---:|
| Journal insert only | 0.277 ms |
| Journal insert plus synchronous report refresh | 2.359 ms |

The second scenario represents the removed coupling, not a measured older release; the result is approximately 8.5x faster for this isolated journal operation versus insert-plus-report on this machine. It does not establish total engine, exchange, market execution, or profit performance. Larger reporting reads can still contend with SQLite writes. The historical equity endpoint now returns the newest requested snapshots in chronological order.
