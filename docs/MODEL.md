# Breakout model research

**Decision as of 1 January 2027** — Keep the trained model under observation. The original 20-day breakout earned more in the longer BTC and ETH comparison. The December refit did better for one month, with only five simulated trades. No live execution or automatic promotion is enabled.

## What the tests found

Cumulative changes below include simulated fees, slippage and historical funding. Each row starts with no open trades. The BTC and ETH portfolio starts with 500 USDT per market and no transfers. LTC uses a separate simulated account.

| Evaluation window (UTC) | Training examples | Model trades | Model return | Original breakout | Model drawdown at hourly closes |
|---|---:|---:|---:|---:|---:|
| BTC + ETH, 2024 validation | 145 | 67 | −2.15% | −1.37% | 4.42% |
| BTC + ETH, Jan 2025 to Nov 2026 | 245 | 88 | +1.62% | +5.62% | 2.01% |
| LTC, Jan 2025 to Nov 2026 | 245 | 34 | −6.62% | −2.49% | 6.62% |
| BTC + ETH, Dec 2026 only | 404 | 5 | +0.57% | −0.35% | 0.52% |

The model with 245 examples gained 16.16 USDT on 1,000 simulated USDT during the 23-month comparison. The original rule gained 56.18 USDT with a 2.15% drawdown. Doubling fees and slippage reduced the respective gains to 0.91% and 4.16%. A separate test delayed both strategies by another hour. The [evaluation file](model_evaluation.json) includes these scenarios, results per market, input hashes and the earlier coefficients.

Three of six checks failed. The model trailed the original rule, lost money in 2024 and lost money on LTC. It met the trade-count, doubled-cost and relative drawdown checks. Earlier rule comparisons had already used the main BTC and ETH periods. These comparisons are exploratory. LTC was excluded from every fit.

### The saved refit

The [dashboard model](../models/breakout.json) uses 206 BTC and 198 ETH examples with a 1 December 2026 UTC cutoff. The last full label window ended on 28 November at 15:00 UTC. Its only later test here covers December. The model file was held fixed before fetching those observations. The [December report](model_forward.json) records the input and model hashes, decisions, prices, times and realized simulated results. Entry and exit times identify the hour containing the fill.

| Entry hour (UTC) | Market and direction | Maximum hold | Exit | Net USDT in the paired account |
|---|---|---:|---|---:|
| Dec 3, 10:00 | BTC short | 14 days | Target | +5.95 |
| Dec 3, 10:00 | ETH short | 7 days | Stop | −1.56 |
| Dec 4, 23:00 | ETH short | 7 days | Target | +4.43 |
| Dec 31, 01:00 | BTC long | 7 days | Stop | −1.59 |
| Dec 31, 01:00 | ETH long | 7 days | Stop | −1.57 |

The five trades together gained 5.66 USDT after costs. Removing the two winning trades leaves a 4.72 USDT loss. A one-hour entry delay reduced the model gain to 0.21%. Simultaneous BTC and ETH positions can lose together. With only two winning trades, the result is sensitive to individual trades.

## Reading the panel

Start the modular research build with `python run.py --paper`. In the local dashboard open **Breakout model** and click **Check closed hour**. A separate read-only request to `GET /api/research/breakout` fetches closed public hourly bars. This feature does not call the Gemini scanner, trade router or account ledger. It cannot change the engine's existing positions. The separate paper scanner has its own controls.

| State | Interpretation |
|---|---|
| WAIT | No new qualifying breakout, insufficient estimated edge, unusual features or unusable data. The panel shows the recent price range when available. |
| PAPER ENTRY | The last closed candle qualified. The simulation assumes a fill at the next hourly open with adverse slippage. The displayed signal may already be historical when viewed. |
| HOLD | A reconstructed position remains open. The displayed stop, target, expiry and feature effects belong to the original entry decision. |
| EXIT | A simulated stop, target or time limit was reached during the most recent closed hour. A simultaneous fresh signal also retains the prior exit details. |

The panel uses up to 1,000 bars, excludes the forming candle, checks for gaps and expires the display at the next hour. It starts flat on each reconstruction. Older positions and signal spacing outside this window can change the reconstructed state. The panel omits ongoing funding payments and displays no simulated account profit. Historical tests use recorded funding. The rolling decisions matched the full simulation on all 1,488 symbol-hours in December. This check is limited to this sample.

## What is learned

1. The rule generates a candidate after a close above the previous 480 hourly highs or below the previous 480 hourly lows. It requires a new transition and at least 24 hours since the previous candidate.
2. Each example compares the same hypothetical next-open entry with two exits. The shorter plan uses a 3% stop, 9% target and 168-hour limit. The longer one uses 4%, 12% and 336 hours. The original rule always takes the longer plan.
3. Ten inputs describe direction, one-day and one-week momentum, trend efficiency, volatility, volatility ratio, relative volume, breakout distance, closing strength and range expansion. Inputs use only observations available at the signal close. Both outcomes must have had time to mature strictly before fitting. Example windows may overlap.
4. Ridge regression estimates net percentage points of entry value for each plan. It scales inputs on training data, clips standardized inputs at ±3 and uses a fixed penalty equal to the number of samples. The panel lists the three largest signed contributions to the higher estimate. These estimates do not measure a probability of profit.
5. The model skips a candidate if an input exceeds six training standard deviations or the higher estimate is at most 0.14 percentage points after modeled costs. The exit plan stays fixed while a position is open. No refitting occurs on dashboard refresh.

Each simulation allocates 10% of the market account per position without leverage and holds at most one position per market. Assumptions include 0.05% fees and 0.02% adverse slippage on each side, signed funding at scheduled events using the hourly open as a mark proxy, and unfavorable stop gaps filled at the open. An ambiguous bar hits the stop first. The research run closes any open trade at the window end. Intrabar drawdown, depth, latency, liquidation, taxes and full scanner interactions remain unmodeled. No simulation guarantees profit or limits a real loss to the stop.

## Reproduce and extend

Run from the research branch root after installing the project requirements. Public data access must be available. Leave account credentials empty.

```sh
python -m scripts.train_breakout --data-dir .research-data --download --workers 3 --output .research-data/run-01
python -m scripts.forward_breakout --data-dir .research-data --through 2026-12 --download --check-dashboard
```

The first command writes `breakout.json` and `evaluation.json` in a new directory. It refuses to overwrite an existing run. The second always uses the saved repository model and prints JSON. Change the month to a later completed UTC month to extend the continuous test from December without fitting again. The optional dashboard check replays every hour. Omit `--download` for a cached rerun. The reference files reproduced byte for byte in the development environment. Floating-point libraries can produce small differences on other systems.

Training and comparison data include 43,080 hourly bars each for BTC and ETH from January 2022 through November 2026, plus 17,520 LTC hours beginning December 2024 for warm-up and evaluation. The [earlier study](BTC_STUDY.md) documents the pinned BTC mirror and sample cross-checks. The remaining monthly files use [Binance public archives](https://github.com/binance/binance-public-data) and matching checksums. December uses the [public USD-M market data API](https://developers.binance.com/en/docs/catalog/core-trading-derivatives-trading-usd-s-m-futures/api/rest-api/market-data) with 744 candles and 93 funding events per market. The forward checker expects a regular eight-hour schedule and rejects incomplete or changed schedules. API response hashes record the bytes received. No raw data, credentials or private journals are bundled.
