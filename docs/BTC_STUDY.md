# BTC and ETH hourly strategy study

## Results through November 2026

The **20-day breakout** earned the highest simulated net profit across the two markets. The comparison started with 500 USDT per market on January 1, 2025, with no rebalancing. On November 30, 2026 the simulated account ended at **1,056.18 USDT**, up **5.62%** over 23 months. Maximum drawdown at hourly closes was 2.15%. Doubling both fees and slippage reduced the return to 4.16%.

The two-market analysis is exploratory. I added the equal split after examining individual market results. The [selection recorded before testing](https://github.com/satnamsinghvohra20-art/SIA-TradeX/commit/ff454dce17cf8598e33975e11dce64c761771f04) was the **7/28-day EMA crossover for BTC**. That rule ranked first in the original BTC test and earned 1.81% on 18 trades. The breakout failed the pre-test screen and lost 1.55% on BTC in 2024. It needs fresh data for confirmation. Both rules remain research candidates, with no changes to trading defaults.

### Combined historical ranking

Each strategy ran separately with 1,000 total USDT. BTC and ETH each used up to 10% of their own account per entry, without leverage. The paired curve sums both accounts at 16,776 synchronized hourly closes. The drawdown column measures the largest percentage decline from an earlier equity peak. Results include funding and trading costs. The last two columns show separate stress runs.

| Rule | Trades | Net USDT | Return | Drawdown | Double costs | Extra hour delay |
|---|---:|---:|---:|---:|---:|---:|
| breakout_20d | 95 | +56.18 | +5.62% | 2.15% | +4.16% | +6.27% |
| aligned_swing | 244 | +49.64 | +4.96% | 2.65% | +3.40% | +5.54% |
| trend_7d_28d | 43 | +24.60 | +2.46% | 1.91% | +2.18% | +2.49% |
| weekly_trend | 150 | +11.03 | +1.10% | 4.28% | +0.17% | +3.00% |
| cash | 0 | +0.00 | +0.00% | 0.00% | +0.00% | +0.00% |
| trend_pullback | 228 | -17.76 | -1.78% | 6.74% | -3.92% | -2.37% |
| rolling_original | 123 | -21.24 | -2.12% | 2.48% | -2.84% | -2.20% |
| rolling_cautious | 43 | -21.70 | -2.17% | 3.02% | -2.43% | -2.00% |
| rsi_recovery | 307 | -27.00 | -2.70% | 2.95% | -4.73% | -2.60% |
| mtf_swing | 344 | -31.18 | -3.12% | 5.63% | -5.07% | -2.65% |
| passive_long | 2 | -50.49 | -5.05% | 8.52% | -5.06% | -5.09% |
| mtf_first | 762 | -63.43 | -6.34% | 6.78% | -11.61% | -5.00% |
| ema_macd_slow_mtf4 | 2164 | -131.21 | -13.12% | 13.60% | -24.60% | -14.69% |
| ema_macd_mtf4 | 2474 | -161.35 | -16.14% | 16.72% | -28.85% | -17.31% |
| ema_macd | 3667 | -222.23 | -22.22% | 22.88% | -39.47% | -21.80% |
| ema_baseline | 4925 | -308.24 | -30.82% | 31.94% | -49.68% | -31.43% |

The breakout won 37 of 95 trades (38.9%) and finished positive in 13 of 23 months. Winners contributed 175.56 USDT and losers cost 119.37 USDT, with the difference calculated before rounding. Trading fees totaled 4.85 USDT, estimated slippage 1.94 USDT and net funding paid 0.56 USDT. These amounts are already included. Removing the two best trades from the recorded PnL leaves 43.66 USDT, holding other trades fixed. An independent decimal calculation matched all 95 simulated entries, exits, fees, funding and net results.

### Results by market and period

| Market and period | 7/28-day EMA | 20-day breakout | Trend-aligned swing |
|---|---:|---:|---:|
| BTC, Jan 2025 – Apr 2026 | +1.814% | +0.513% | +1.494% |
| BTC, May – Nov 2026 | +2.386% | +3.711% | +1.059% |
| BTC, continuous Jan 2025 – Nov 2026 | +4.244% | +4.242% | +2.568% |
| ETH, Jan 2025 – Apr 2026 | −0.280% | +2.728% | +2.806% |
| ETH, May – Nov 2026 | +0.959% | +4.153% | +4.429% |
| ETH, continuous Jan 2025 – Nov 2026 | +0.676% | +6.994% | +7.360% |

The continuous run carries positions across April 30. The two shorter rows each start flat. The original test, extension and continuous windows overlap and cannot be counted as three independent tests. The BTC continuous difference between the top two rules was only 0.014 USDT per 1,000. The crossover had 1.92% drawdown versus 2.93% for the breakout. On ETH, the aligned swing gave the highest return. The ETH transfer exercise used the same frozen rules with October–December 2024 as warm-up, without a separate selection phase.

**Fragility matters.** In the original 16-month BTC test, removing the two biggest crossover gains from the recorded PnL leaves a loss of 6.05 USDT. Varying one EMA span at a time to 6/28, 8/28, 7/24, or 7/32 days gave −0.05%, +0.09%, −1.01%, and +0.68%, respectively. These were post-test sensitivity checks. The strategy was left unchanged. Simulated stop execution, funding marks, intrabar ordering and liquidity can all differ in actual markets. The model excludes liquidation, order-book depth, outages and the full asynchronous bot. Returns are cumulative, before taxes. No real orders were sent.

### Reproduce the comparison

[Per-market metrics, audit trades and input hashes](hourly_results.json) · [Paired account, monthly returns and all 95 breakout trades](paired_results.json)

These examples use a shell with UTF-8 output redirection. First retrieve the pinned inputs with the command below. The extension and cross-check tools obtain additional monthly USD-M archives from [Binance Vision](https://data.binance.vision/?prefix=data/futures/um/monthly/) with matching SHA-256 checksum files. A missing or inconsistent month stops the run. Later runs can omit `--download` to reuse verified files. Inputs use the ignored `.research-data/` directory.

```sh
python -m scripts.study_btc --download --through test --json > .research-study.json
python -m scripts.audit_btc > .research-audit.json
python -m scripts.forward_btc --download --through 2026-11 > .research-extension.json
python -m scripts.crosscheck_btc --download --workers 4 > .research-eth.json
python -m scripts.study_snapshot .research-study.json .research-audit.json .research-extension.json .research-eth.json
python -m scripts.paired_study
```

The primary BTC run and the direct monthly extension cover 43,080 hours from January 2022 through November 2026. ETH contributes 18,984 hours including warm-up. The direct exchange data for later BTC and the ETH transfer were obtained after the pre-test selection. The paired comparison uses the continuous periods, with no internal capital transfers. Relative sizing and proportional costs allow each 1,000-USDT path to be scaled by one half. The two rolling rules can choose different signals in the two markets. The paired report records signed costs and the UTC hour of each simulated entry and exit. A negative funding cost is a credit. The archive contains candle times rather than exact execution timestamps.

For subsequent completed months the BTC extension accepts a later `--through YYYY-MM`. Use fresh months to evaluate these unchanged candidates prospectively. The fixed paired report covers the published dates only. Do not use these results as a promise of future profit.

## Pre-test protocol

The research question is whether reducing turnover improves the existing EMA and MACD replay strategies after fees, slippage and funding. All comparisons are simulations for the BTCUSDT USDT-margined perpetual. These rules run only in the research CLI. The modular paper engine, its live signal sources and its trading configuration are unchanged.

### Data and reproduction

The study uses the [public BTCUSDT mirror](https://github.com/wrightpt/proxmox-k8s-public/tree/5cce3a404471d10a405354239ccff6c6869ee5f6/services/xmr-market-data/seed-data/binance_perp) of [Binance historical data](https://github.com/binance/binance-public-data). The two fixed CSV filenames, source revision, and SHA-256 checksums are in [core/perp_history.py](../core/perp_history.py). Checksums identify the exact mirror files used. After the primary test, all 2,952 hourly candles and 369 funding events in four sampled months matched direct exchange archives (January 2022, October 2024, January 2025 and April 2026). Other mirror months were not independently reconciled. Run from the repository root with Python 3.10+ and no credentials.

```sh
python -m scripts.study_btc --download --through validation
python -m scripts.study_btc --through test
python -m scripts.study_btc --through test --json
python -m unittest tests.test_replay tests.test_hourly_study -v
```

Download mode fetches the two pinned public files into the ignored directory `.research-data`. To run offline with the same files, pass `--data-dir PATH` instead. Raw inputs are excluded from this PR.

The mirror has gaps in 2020–21. The study uses the contiguous interval from 2022-01-01 00:00 UTC through 2026-04-30 23:00 UTC, when both hourly candles and funding rates are available. It checks 37,944 hourly bars for continuity, OHLC validity and close times, and 4,743 funding events for eight-hour coverage. One flat hour with zero volume on 2024-10-28 20:00 UTC is retained for timing. It cannot fill orders or signal a fresh entry. Funding timestamps with minor millisecond delays are aligned to their scheduled UTC boundary.

### Evaluation windows

| Window (UTC) | Use |
|---|---|
| January 2022 | Warm up indicators |
| February 2022 – December 2023 | Develop candidates, including the second round of turnover controls |
| January – December 2024 | Nominate one strategy from the fixed list |
| January 2025 – April 2026 | Final chronological test. Compare the nominated rule and disclose all other outcomes separately |

Each window begins flat with 1,000 simulated USDT. Indicators retain prior history. Each position uses 10% of current equity including the entry fee, with no leverage or concurrent positions. Buy and sell signals enter at the next hourly open. Adverse slippage is 2 basis points per side and trading fees are 5 basis points per side. The model treats the hourly open as a proxy for the [funding settlement mark](https://www.binance.com/en-AE/support/faq/detail/360033525031). Carried longs pay a positive rate and shorts receive it, with signs reversed for a negative rate. Funding is settled before new entries. Actual fills and funding eligibility close to a boundary may differ.

Adverse gaps fill at the opening price plus slippage. Favorable gaps get no price improvement beyond the target. Stop takes precedence on ambiguous intrabar touches. Positions close at the time limit or the end of a window. Drawdown uses hourly closes with estimated exit costs. The study also repeats the chosen trades' signal rules with doubled fees and slippage, and separately delays entry signals by one extra hour, holding the rolling choices fixed. Trade times can change under stress. A descriptive range comes from compounding 2,000 resamples of circular three-month blocks of net monthly returns, seed 142. It is sensitive to the short history and is not a forecast or a multiple-testing correction.

### Strategy definitions

The four original hourly rules are the EMA 12/26 trend, that trend with a MACD histogram check, the same with completed 4-hour confirmation, and a slower 20/40 version with the same MACD and higher-timeframe checks. Their defaults are a 1% stop, 2% target and 24-hour maximum. All new event rules have at least 24 hours between signals and take at most one signal per contiguous run in the same direction.

| Candidate | Entry rule | Stop / target / maximum holding time |
|---|---|---|
| mtf_first | First transition into the 12/26 MACD + 4-hour setup | 1% / 2% / 24 hours |
| mtf_swing | Same signals as mtf_first | 3% / 9% / 7 days |
| trend_7d_28d | Change in direction of the 168-hour versus 672-hour EMA spread | 4% / 12% / 14 days |
| breakout_20d | Close outside the previous 480-hour high-low range | 4% / 12% / 14 days |
| trend_pullback | Wilder RSI(14) recovers above 35 in an uptrend or falls below 65 in a downtrend, using the 7/28-day EMA trend | 3% / 9% / 7 days |
| rsi_recovery | RSI recovers above 25 or falls below 75 | 1% / 2% / 24 hours |
| aligned_swing | mtf_swing entries aligned with the 7/28-day EMA trend | 3% / 9% / 7 days |
| weekly_trend | Check the 7/28-day trend at Monday 00:00 UTC | 4% / 12% / 14 days |

Two rolling strategies also compete. The original selector compares the three MACD variants over 900 prior hours and holds its choice for 300 hours. The cautious variant assesses all 12 fixed active rules over 180 prior days at doubled fees and slippage, then fixes one choice for 30 days. Both require five completed training trades and choose the highest positive return minus drawdown in percentage points, remaining in cash if no rule qualifies. Each begins a window with a fresh selection, stays flat until enough history exists, closes at each fold end, and includes any final shorter block. The JSON records each selection with start and end-exclusive hourly indices relative to January 1, 2022. No current or future fold outcomes enter the selection. Later folds can use completed earlier folds as training data.

Two separate benchmarks are cash at zero yield and a passive long perpetual position opened at the first eligible open and closed at period end, using the same 10% unleveraged initial allocation, funding and trading costs.

### Selection recorded before the final test

The screen requires at least 20 development and 10 validation trades, with positive returns in both periods under both ordinary and doubled trading costs. Among qualifying active rules, select the highest 2024 net return, defaulting to cash when none qualify. The additional hour of delay is a separate diagnostic.

**Selected rule: trend_7d_28d.** It returned +1.75% on 26 development trades and +4.78% on 13 validation trades. At doubled costs these became +1.42% and +4.60%. Validation drawdown was 1.40%. The passive long benchmark gained 10.15% during validation. The original EMA lost 28.36% during development and 10.37% during validation. Weekly re-entry and extra alignment were added after observing the first development run. The final comparison must disclose the preselected result even if another rule ranks higher.
