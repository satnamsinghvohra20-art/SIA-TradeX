# Which rule earned more with smaller losses?

**The trend-filtered 20-day breakout led the 2025–2026 BTC and ETH simulation.** It earned 68.19 USDT on 1,000 simulated USDT with a 1.73% maximum drawdown measured at hourly closes. It lost money in nine months out of 24. The worst month lost 0.83%. Actual intrahour losses could have been larger.

The research branch keeps this rule offline. Scores are historical, and choosing among many variants can overstate repeatability. The BTC and ETH periods have been studied before. There is no untouched future time sample for the latest fit.

## How the rule works

A close outside the preceding 480 hourly highs or lows creates a candidate on a new transition. Candidates must be at least 24 hours apart. A long requires the seven-day exponential moving average above the 28-day average. A short requires the reverse. The simulation enters at the next hourly open, uses a 4% stop and 12% target on the position, and exits after at most 14 days. Stop gaps and simultaneous stop and target touches are modeled adversely.

The simulated portfolio puts 500 USDT in each market without rebalancing. At most one position per market uses 10% of its own account without leverage, allowing for the entry fee. The smaller-size run uses 5%. Each side costs 0.05% fees plus 0.02% slippage. Signed historical funding uses the hourly open as a mark proxy. No order-book depth, taxes or exchange outages are modeled.

## Choosing between return and risk

| BTC + ETH, 24 months | Net return | Max drawdown | Doubled fees and slippage | Trades |
|---|---:|---:|---:|---:|
| Trend-filtered 20-day breakout | +6.82% | 1.73% | +5.42% | 86 |
| Same rule at 5% allocation | +3.38% | 0.87% | +2.70% | 86 |
| Quarterly model | +5.72% | 1.34% | +5.18% | 82 |
| Original 20-day breakout | +5.23% | 2.15% | +3.76% | 101 |
| Short-only 40-day breakout | +4.99% | 1.14% | +4.06% | 48 |
| Frozen January 2025 model | +1.90% | 2.01% | +1.17% | 91 |

The highest return per unit of drawdown among qualifying full-period rules came from shorting 40-day breakdowns with a seven-day maximum hold. That strategy lost 0.15% in 2025 and gained 5.14% in 2026. Its dependence on one direction and one year makes it a weaker candidate for continued testing. Cash had zero return and drawdown in this simulation.

The risk comparison required at least 30 closed trades, a positive result on each market and a positive combined result in each of three checks. Those checks double trading costs, delay entry an hour or remove the two largest trade gains. Three rules qualified in 2025 and 24 over both years. Ranking the qualifiers by return divided by maximum drawdown on **2025 alone** selected the trend-filtered 20-day breakout. It gained 2.23% that year and 4.52% in a separate 2026 run, with a 1.52% drawdown in 2026. The 2025 raw-return winner, the long-only 20-day breakout, gained just 0.90% the next year. Annual runs start flat. The 24-month run holds positions across New Year.

## New data and training

The comparison includes 56 active variants and two references. The new channel rules use 5, 10, 20 or 40 days and either seven- or 14-day exits. The volume filter requires volume above the previous 168-hour mean. Some filters result in identical trades. All models train only on BTC and ETH. Eight expanding quarterly fits used between 245 and 387 examples, excluding labels until the full 14-day outcome window had closed before each cutoff. Exit plans stay locked at entry. A further refit using data through December has 411 examples. Its coefficients are stored separately in the results and have no subsequent performance record.

The separate SOL test used new public market history and no SOL training or selection. The trend-filtered breakout gained 9.52% with a 2.94% drawdown and 55 trades. The same dates and correlated markets limit independence. A second implementation with decimal arithmetic reconciled each entry, exit, funding payment, fee total and net result for this rule across 35 BTC, 51 ETH and 55 SOL trades.

## Reproduction

Run from the repository root. Omit the download option for cached inputs. The [full report](strategy_lab.json) includes 192 input hashes, both annual runs, stress tests, smaller sizing, SOL results and the research refit. [Data and label details](MODEL.md) apply to the common replay model. The December extension uses public USD-M futures candles and scheduled funding. SOL history starts in October 2024 for warm-up. BTC and ETH history starts in January 2022.

```sh
python -m scripts.strategy_lab --download --data-dir .research-data
```

## All results at the standard allocation

Figures are cumulative percentages. The annual columns use separate accounts starting flat. Each channel name gives the lookback, filter and maximum hold.

| Strategy | BTC + ETH | Drawdown | 2025 | 2026 | SOL | Trades |
|---|---:|---:|---:|---:|---:|---:|
| `channel_20d_trend_14d` | +6.82% | 1.73% | +2.23% | +4.52% | +9.52% | 86 |
| `channel_40d_both_7d` | +5.80% | 1.36% | +0.86% | +4.89% | +5.95% | 85 |
| `channel_40d_volume_7d` | +5.80% | 1.36% | +0.86% | +4.89% | +5.95% | 85 |
| `quarterly_model` | +5.72% | 1.34% | +1.41% | +4.26% | +5.80% | 82 |
| `aligned_swing` | +5.54% | 2.65% | +2.19% | +3.41% | -1.64% | 255 |
| `channel_40d_trend_7d` | +5.44% | 1.62% | +0.52% | +4.88% | +5.08% | 85 |
| `channel_40d_trend_14d` | +5.36% | 1.78% | +1.19% | +4.12% | +8.43% | 69 |
| `breakout_20d` | +5.23% | 2.15% | +1.40% | +3.82% | +7.76% | 101 |
| `channel_20d_volume_14d` | +5.23% | 2.15% | +1.40% | +3.82% | +7.76% | 101 |
| `channel_40d_both_14d` | +5.05% | 1.78% | +1.19% | +3.81% | +7.88% | 71 |
| `channel_40d_volume_14d` | +5.05% | 1.78% | +1.19% | +3.81% | +7.88% | 71 |
| `channel_40d_short_7d` | +4.99% | 1.14% | -0.15% | +5.14% | +5.48% | 48 |
| `channel_20d_trend_7d` | +3.78% | 2.81% | +0.24% | +3.52% | +5.17% | 111 |
| `channel_40d_short_14d` | +3.73% | 1.70% | -0.39% | +4.13% | +7.44% | 39 |
| `ema_10_40d` | +3.51% | 2.17% | +0.78% | +2.73% | +4.56% | 32 |
| `channel_10d_short_7d` | +3.25% | 1.90% | -0.37% | +3.61% | +8.12% | 98 |
| `channel_10d_trend_7d` | +3.22% | 3.43% | -0.03% | +3.24% | +5.29% | 135 |
| `channel_20d_short_7d` | +3.21% | 2.08% | -0.48% | +3.70% | +2.99% | 68 |
| `channel_20d_long_14d` | +3.16% | 2.22% | +2.25% | +0.90% | +2.50% | 44 |
| `channel_20d_both_7d` | +2.57% | 2.25% | +0.57% | +1.99% | +4.98% | 129 |
| `channel_20d_volume_7d` | +2.57% | 2.25% | +0.57% | +1.99% | +4.98% | 129 |
| `channel_5d_short_7d` | +2.56% | 2.49% | +0.03% | +2.54% | +2.74% | 134 |
| `channel_10d_trend_14d` | +2.48% | 3.49% | -0.52% | +3.03% | +7.65% | 111 |
| `channel_10d_volume_7d` | +2.46% | 2.24% | +0.36% | +2.08% | +11.59% | 183 |
| `trend_7d_28d` | +2.25% | 1.91% | -0.67% | +2.93% | -0.47% | 44 |
| `channel_10d_both_7d` | +2.15% | 2.24% | +0.05% | +2.08% | +11.24% | 185 |
| `channel_20d_short_14d` | +2.01% | 3.02% | -0.84% | +2.89% | +5.13% | 57 |
| `channel_10d_volume_14d` | +1.91% | 3.12% | -0.51% | +2.44% | +13.95% | 145 |
| `frozen_model` | +1.90% | 2.01% | +1.21% | +0.70% | +2.36% | 91 |
| `channel_5d_trend_7d` | +1.73% | 2.98% | -0.55% | +2.26% | +4.98% | 160 |
| `channel_10d_both_14d` | +1.33% | 3.14% | -1.08% | +2.44% | +13.48% | 147 |
| `channel_40d_long_14d` | +1.30% | 2.13% | +1.59% | -0.29% | +0.41% | 32 |
| `channel_5d_trend_14d` | +1.18% | 3.75% | -0.22% | +1.42% | +4.85% | 123 |
| `channel_10d_short_14d` | +0.96% | 2.57% | -0.87% | +1.84% | +13.55% | 83 |
| `channel_40d_long_7d` | +0.77% | 1.69% | +1.01% | -0.24% | +0.44% | 37 |
| `channel_5d_short_14d` | +0.30% | 3.64% | -0.02% | +0.33% | +8.05% | 104 |
| `ema_2_10d` | +0.10% | 2.58% | -1.61% | +0.63% | +0.29% | 105 |
| `weekly_trend` | +0.06% | 4.28% | +0.74% | -0.27% | -7.42% | 157 |
| `cash` | +0.00% | 0.00% | +0.00% | +0.00% | +0.00% | 0 |
| `channel_10d_long_14d` | -0.57% | 3.74% | -0.61% | +0.04% | +0.19% | 71 |
| `channel_20d_long_7d` | -0.62% | 3.43% | +1.04% | -1.65% | +1.93% | 61 |
| `channel_10d_long_7d` | -0.84% | 3.25% | +0.65% | -1.48% | +2.88% | 87 |
| `channel_5d_volume_7d` | -0.88% | 5.09% | -0.44% | -0.48% | +5.97% | 250 |
| `ema_5_20d` | -1.34% | 2.38% | -1.77% | +0.44% | +0.97% | 59 |
| `trend_pullback` | -1.44% | 6.74% | -1.89% | +0.51% | -3.41% | 241 |
| `channel_5d_both_7d` | -1.50% | 5.09% | -1.06% | -0.48% | +5.58% | 254 |
| `rsi_recovery` | -2.45% | 2.95% | -2.09% | -0.38% | -1.34% | 324 |
| `channel_5d_long_7d` | -2.54% | 4.15% | -0.80% | -1.75% | +1.49% | 121 |
| `mtf_swing` | -3.03% | 5.63% | -3.32% | +0.15% | +5.55% | 364 |
| `channel_5d_volume_14d` | -3.23% | 5.38% | -4.03% | +1.64% | +2.04% | 179 |
| `channel_5d_long_14d` | -3.34% | 4.90% | -2.82% | -0.08% | -2.79% | 98 |
| `channel_5d_both_14d` | -3.49% | 5.63% | -4.29% | +1.64% | +2.35% | 181 |
| `passive_long` | -5.71% | 9.68% | -1.40% | -4.73% | -6.90% | 2 |
| `mtf_first` | -6.99% | 7.34% | -3.48% | -3.64% | -4.12% | 795 |
| `ema_macd_slow_mtf4` | -13.79% | 14.02% | -9.08% | -5.24% | -22.06% | 2301 |
| `ema_macd_mtf4` | -17.98% | 18.34% | -10.49% | -8.40% | -22.16% | 2630 |
| `ema_macd` | -23.61% | 24.37% | -14.97% | -10.22% | -32.83% | 3922 |
| `ema_baseline` | -32.24% | 33.14% | -20.92% | -14.59% | -47.30% | 5302 |
