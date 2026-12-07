#!/usr/bin/env python3
"""BTC Ledger bot: slow dual-moving-average trend following with a stop-loss.

One decision per 15-minute candle, per asset (ETH / SOL / RAY, quoted in BTC).
The bot keeps an exact integer mirror of its own ledger (BTC balance, quantities,
pending orders) so it never asks for a trade the replay would reject, and it
tracks each asset's closes to run the strategy below.

Strategy (see STRATEGY.md for the reasoning and the backtests):
  * Warm up 96 closes (24 h) per asset, then compare a fast 8-close average
    with a slow 96-close average.
  * Buy 33% of total holdings when the fast average clears the slow average
    by more than 1.5%. The gap is the whole point: a plain cross fires on
    every counter-trend wiggle, and each false entry costs 0.3% in and 0.3%
    out. The 1.5% gap only fires when the trend is already established.
  * Sell everything when the fast average falls back below the slow average,
    or when the close drops 2% under the price the position was filled at.
    The stop caps what any single bad entry can lose.
  * Safety net for the prize bar (an entry needs at least one filled trade):
    from step 240 on, if nothing has filled yet, buy 20% of the asset with
    the strongest fast/slow ratio when that ratio is above 1; from step 276
    on, buy 20% of the strongest asset unconditionally. In every window we
    tested this never fires; it only guards a flat market.

All arithmetic is exact integer arithmetic (cross-multiplied comparisons, no
floats anywhere), there is no randomness and no wall-clock or environment
dependence, so two runs on the same candles give byte-identical decisions.
Only the Python standard library is used.
"""

import json
import sys

STEP_MS = 15 * 60 * 1000

# Strategy constants.
FAST = 8            # fast average length, in closes (2 hours)
SLOW = 96           # slow average length, in closes (24 hours)
GAP_NUM = 1015      # enter when fast > slow * GAP_NUM / GAP_DEN ...
GAP_DEN = 1000      # ... i.e. fast clears slow by more than 1.5%
BUY_PCT = 33        # percent of total holdings per entry
STOP_NUM = 98       # exit when close < entry price * STOP_NUM / STOP_DEN ...
STOP_DEN = 100      # ... i.e. 2% under the fill price
SAFETY_START = 240  # step from which the no-trade safety net arms
SAFETY_FORCE = 276  # step from which it buys the strongest asset regardless
SAFETY_PCT = 20     # safety-net size, percent of total holdings

# Ledger constants (the competition's exact integer rules).
PBTC = 10 ** 12
QTY_PER_UNIT = 10 ** 12
FEE_NUM = 9970      # after a 0.3% fee, 9970 of every 10000 remains
FEE_DEN = 10000

HOLD = '{"action":"hold"}'

ASSETS = ("ETH", "SOL", "RAY")


def after_fee(amount):
    return amount * FEE_NUM // FEE_DEN


def value_of(qty, price):
    return qty * price // QTY_PER_UNIT


class AssetBook:
    """One asset's closes, position, pending order and fill price."""

    __slots__ = ("closes", "held", "pending", "entry", "last_t")

    def __init__(self):
        self.closes = []     # closes, oldest first
        self.held = False    # a filled buy is open
        self.pending = None  # (side, spend-or-qty, decided t) waiting to fill
        self.entry = 0       # open the open buy filled at (0 when not held)
        self.last_t = 0      # close time of the latest line seen for this asset


class Ledger:
    """Exact mirror of the replay's balances, updated from our own decisions
    and the candles we have seen. A pending order is resolved on the asset's
    next line: filled at that candle's open when the line closes exactly one
    step after the decision, otherwise rejected (the asset had no candle)."""

    def __init__(self):
        self.btc = PBTC
        self.qty = {a: 0 for a in ASSETS}
        self.latest = {a: 0 for a in ASSETS}
        self.books = {a: AssetBook() for a in ASSETS}
        self.filled_trades = 0
        self.first_t = None

    def equity(self):
        total = self.btc
        for a in ASSETS:
            q = self.qty[a]
            if q:
                total += value_of(q, self.latest[a])
        return total

    def waiting_buy_spend(self):
        spend = 0
        for a in ASSETS:
            p = self.books[a].pending
            if p is not None and p[0] == "buy":
                spend += p[1]
        return spend

    def resolve_pending(self, asset, candle):
        """Apply (or drop) the asset's pending order against this candle."""
        book = self.books[asset]
        p = book.pending
        book.pending = None
        if p is None:
            return
        side, amount, decided_t = p
        if candle["t"] != decided_t + STEP_MS:
            return  # no candle at the next step: rejected, nothing changes
        if side == "buy":
            qty = after_fee(amount) * QTY_PER_UNIT // candle["o"]
            if qty:
                self.btc -= amount
                self.qty[asset] += qty
                book.held = True
                book.entry = candle["o"]
                self.filled_trades += 1
        else:
            gross = value_of(amount, candle["o"])
            self.btc += after_fee(gross)
            self.qty[asset] -= amount
            book.held = False
            book.entry = 0
            self.filled_trades += 1

    def try_buy(self, asset, pct):
        """Send a buy of pct% of holdings when the replay would accept it."""
        book = self.books[asset]
        want = self.equity() * pct // 100
        if want > self.btc - self.waiting_buy_spend():
            return None  # the replay would reject it: stay out instead
        book.pending = ("buy", want, book.last_t)
        return '{"action":"buy","pct":%d}' % pct

    def try_sell(self, asset):
        """Sell the whole position when there is one to sell."""
        book = self.books[asset]
        left = self.qty[asset]
        p = book.pending
        if p is not None and p[0] == "sell":
            left -= p[1]
        if left <= 0:
            return None
        want = self.equity()  # 100% of holdings, capped at the whole position
        qty = want * QTY_PER_UNIT // self.latest[asset]
        if qty <= 0:
            return None
        if qty > left:
            qty = left
        book.pending = ("sell", qty, book.last_t)
        return '{"action":"sell","pct":100}'


def moving_sums(closes):
    """(fast sum, slow sum) of the last FAST / SLOW closes."""
    fast = 0
    for c in closes[-FAST:]:
        fast += c
    slow = 0
    for c in closes[-SLOW:]:
        slow += c
    return fast, slow


def decide(ledger, asset, candle):
    book = ledger.books[asset]
    book.last_t = candle["t"]
    if ledger.first_t is None:
        ledger.first_t = candle["t"]
    step = (candle["t"] - ledger.first_t) // STEP_MS

    ledger.resolve_pending(asset, candle)
    ledger.latest[asset] = candle["c"]
    book.closes.append(candle["c"])
    closes = book.closes

    if len(closes) < SLOW:
        return HOLD

    fast, slow = moving_sums(closes)
    close = candle["c"]

    if book.held:
        # Exit on trend breakdown or on the stop-loss under the fill price.
        if fast * SLOW < slow * FAST or close * STOP_DEN < book.entry * STOP_NUM:
            line = ledger.try_sell(asset)
            return line if line is not None else HOLD
        return HOLD

    # Enter only on a confirmed trend: fast clears slow by over 1.5%.
    if fast * SLOW * GAP_DEN > slow * FAST * GAP_NUM:
        line = ledger.try_buy(asset, BUY_PCT)
        return line if line is not None else HOLD

    # Safety net: guarantee at least one filled trade so the entry can win a
    # prize even in a market flat enough that the trend rule never fires.
    if ledger.filled_trades == 0 and step >= SAFETY_START:
        best = None
        best_num = 0
        best_den = 1
        for other in ASSETS:
            other_closes = ledger.books[other].closes
            if len(other_closes) < SLOW:
                continue
            f, s = moving_sums(other_closes)
            # Compare f/s against best_num/best_den by cross-multiplication.
            if best is None or f * best_den > best_num * s:
                best = other
                best_num = f
                best_den = s
        if best == asset and (step >= SAFETY_FORCE or best_num > best_den):
            line = ledger.try_buy(asset, SAFETY_PCT)
            return line if line is not None else HOLD

    return HOLD


def main():
    ledger = Ledger()
    out = sys.stdout
    src = sys.stdin.buffer
    while True:
        raw = src.readline()
        if not raw:
            return
        line = raw.decode("utf-8", "replace").rstrip("\r\n")
        decision = HOLD
        try:
            candle = json.loads(line)
            asset = candle["asset"]
            if asset in ledger.books and type(candle["t"]) is int:
                for key in ("open", "close"):
                    price = candle[key]
                    if not (isinstance(price, str) and price.isascii()
                            and price.isdigit() and len(price) <= 20):
                        raise ValueError("bad price")
                candle = {"t": candle["t"], "o": int(candle["open"]),
                          "c": int(candle["close"])}
                decision = decide(ledger, asset, candle)
        except (ValueError, TypeError, KeyError, AttributeError):
            decision = HOLD
        out.write(decision + "\n")
        out.flush()


main()
