# BTC Ledger — Strategy

## The game in one paragraph

Start with 1 BTC of paper money. Every 15 minutes, for each of ETH, SOL and
RAY (priced in BTC), answer one line: hold, or buy/sell N% of total holdings
(N = 20–100). Trades fill at the next candle's open and pay 0.3% each way.
Score = final BTC × (1 − worst drawdown). An entry needs at least one filled
trade to take a prize. The final runs on unseen 2026-12-11–14 candles, so the
strategy is built for generalisation, not for the practice window.

## What the practice data says

On the practice window (2026-12-01–04, 288 steps) all three alts rose 7–10%
against BTC, but the kit's momentum baseline still finished at 0.788 BTC
(score 0.621): it traded 440 times, paid 0.232 BTC in fees, and its
one-candle momentum signal is anti-predictive (lag-1 autocorrelation of
15-minute returns is about −0.15). Three lessons:

1. **Fees dominate.** Every round trip costs ~0.6% of the amount traded.
   Hundreds of trades cannot win; a handful can.
2. **Fast signals are noise.** 15-minute returns mean-revert; only multi-hour
   trends persist.
3. **Drawdown is half the score.** A strategy that rides a 10% drawdown needs
   a much bigger final BTC to match one that stays flat.

## The bot

Per asset, independently, on closes only:

- **Warm up** 96 closes (24 h). No trades before the slow average exists.
- **Enter** with 33% of total holdings when the 8-close average clears the
  96-close average by more than **1.5%**. The gap is the key filter: a plain
  moving-average cross fires on every counter-trend wiggle; the 1.5% gap only
  fires once the trend is already established. 33% per asset means the bot
  can hold all three at once (≈99% invested) without ever asking for more BTC
  than it has.
- **Exit** the whole position when the 8-close average falls back below the
  96-close average, **or** when the close drops 2% under the price the
  position filled at. The stop caps what any single bad entry can lose.
- **Safety net.** An entry with no filled trade cannot win a prize, however
  good its score. From step 240 on, if nothing has filled yet, the bot buys
  20% of the asset with the strongest fast/slow ratio when that ratio is
  above 1; from step 276 on it buys 20% of the strongest asset regardless.
  In every window tested this never fires — it only guards a market flat
  enough that the trend rule stays silent.

The bot also keeps an exact integer mirror of its own ledger (BTC balance,
quantities, pending orders, latest closes) so it never sends a buy the replay
would reject for insufficient BTC, and never sends a sell with nothing to
sell. All arithmetic is exact integer arithmetic — averages are compared by
cross-multiplication, never by floats — there is no randomness and no
clock/environment dependence, so two runs on the same candles produce
byte-identical decisions.

## Backtests (exact replica of the house engine, verified to reproduce the
kit momentum baseline's grade-local result to the pBTC)

| Strategy | Practice score | Final BTC | Worst DD | Trades |
|---|---:|---:|---:|---:|
| Kit momentum baseline | 0.621 | 0.788 | 21.2% | 440 |
| Buy & hold 33% each (reference) | 1.054 | 1.081 | 2.5% | 3 |
| Dual MA 8/96, gap 1.5%, 33% (this bot without stop) | 1.030 | 1.050 | 2.0% | 5 |
| **This bot (gap 1.5% + 2% stop + safety net)** | **1.027** | **1.047** | **2.0%** | **5** |

Buy & hold scores a little higher on the practice window, but it is a bet
that the final window also trends up. Robustness checks on the same bot:

| Window | Score | Worst DD | Trades |
|---|---:|---:|---:|
| Practice, first half (144 steps) | 0.990 | 0.7% | 1 |
| Practice, second half (144 steps) | 1.028 | 2.0% | 3 |
| Inverted prices (alts fall ~9% vs BTC) | 0.981 | 0.9% | 2 |
| Returns shuffled (trendless, 4 seeds) | 0.984–1.010 | ≤2.7% | 7–11 |

Buy & hold scores 0.823 on the inverted window; this bot scores 0.981 there
because the gap filter and the stop keep it mostly in BTC when alts fall.
The 2% stop costs ~0.25% on the practice window and saves ~1.6% on the
inverted one — a deliberate trade of a little upside for a much better worst
case. The chosen parameters sit on a plateau, not a spike: gaps of 1.0–2.0%
and sizes of 25–33% all score within ~0.02 of each other on every window, so
the result does not hinge on one tuned number.
