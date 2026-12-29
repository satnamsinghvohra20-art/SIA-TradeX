# BTCUSDT hourly strategy study

## Pre-test protocol

The research question is whether reducing turnover improves the existing EMA and MACD replay strategies after fees, slippage and funding. All comparisons are simulations for the BTCUSDT USDT-margined perpetual. These rules run only in the research CLI. The modular paper engine, its live signal sources and its trading configuration are unchanged.

### Data and reproduction

The study uses the [public BTCUSDT mirror](https://github.com/wrightpt/proxmox-k8s-public/tree/5cce3a404471d10a405354239ccff6c6869ee5f6/services/xmr-market-data/seed-data/binance_perp) of [Binance historical data](https://github.com/binance/binance-public-data). The two fixed CSV filenames, source revision, and SHA-256 checksums are in [core/perp_history.py](../core/perp_history.py). Checksums identify the exact mirror files used. There was no independent reconciliation with the original exchange archives. Run from the repository root with Python 3.10+ and no credentials.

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
