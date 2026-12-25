# SPDX-License-Identifier: MIT
"""Hourly SOL/USDC paper bot: ride only a confirmed, still-lifting trend.

The replay runs 72 hourly bars and ranks by net PnL against a
buy-and-hold bar, so sitting in cash through a flat or falling tape
is a feature, not a miss. This bot tracks two exponential averages
per symbol and only commits when the shorter one leads the longer
one by a clear margin, the latest close holds above the shorter
average, and that close is higher than the close three bars back —
three separate witnesses that the move is real and still alive.

Risk is capped mechanically. One open clip per symbol, sized as a
fixed share of equity, never short. Every bar checks exits before
entries: a rolled-over trend, a hard stop under the entry close, a
trailing give-back from the best close since entry, or a take-profit
that banks a strong run instead of donating it back. After any exit
the symbol rests for a couple of bars so chop cannot bait an instant
re-entry. Stdlib only, no network, no randomness — the same replay
always produces the same orders.
"""
import json
import sys

SHORT_SPAN = 7
LONG_SPAN = 21
LEAD_REQUIRED = 1.0035   # short EMA must lead long EMA by 0.35%
LEAD_LOST = 0.9985       # exit once the lead has clearly rolled over
HARD_STOP = 0.945        # -5.5% from the entry close
TRAIL_GIVEBACK = 0.95    # -5% from the highest close since entry
BANK_AT = 1.15           # take profit at +15%
CLIP_BPS = 8000          # at most 80% of equity in one clip
SLIPPAGE_BPS = 100
REST_BARS = 2            # hourly bars to sit out after any exit
LOOKBACK = 3             # close must beat the close this many bars ago


def to_int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


class HourlySolBot:
    def __init__(self, hello):
        caps = hello.get("caps") or {}
        self.max_open = to_int(caps.get("max_open_positions"), 1) or 1
        self.max_orders = to_int(caps.get("max_orders_per_bar"), 2) or 2
        self.weight_cap = to_int(caps.get("max_weight_bps"), CLIP_BPS) or CLIP_BPS
        capital = hello.get("capital") or {}
        self.cash = to_int(capital.get("quote_units"))
        self.equity = self.cash
        self.min_notional = to_int((hello.get("fees") or {}).get("min_notional_quote_units"))
        self.short_ema = {}
        self.long_ema = {}
        self.last_close = {}
        self.close_history = {}   # symbol -> recent closes, oldest first
        self.held = {}            # symbol -> dict(qty, entry, best)
        self.in_flight = set()
        self.in_flight_since = {}  # symbol -> bar index the order was sent
        self.rest_until = {}      # symbol -> bar index when it may re-enter
        self.order_seq = 0
        self.bar_index = 0

    def _fold_account(self, batch):
        account = batch.get("account") or {}
        if "cash_quote_units" in account:
            self.cash = to_int(account.get("cash_quote_units"), self.cash)
        if "equity_quote_units" in account:
            self.equity = to_int(account.get("equity_quote_units"), self.equity)
        reported = {}
        for pos in account.get("positions") or []:
            if isinstance(pos, dict) and pos.get("symbol"):
                reported[pos["symbol"]] = to_int(pos.get("qty"))
        for symbol, qty in reported.items():
            if qty > 0:
                slot = self.held.setdefault(symbol, {"qty": qty, "entry": None})
                slot["qty"] = qty
        for symbol in list(self.held):
            if symbol not in reported and symbol not in self.in_flight:
                del self.held[symbol]
        for fill in batch.get("fills") or []:
            if isinstance(fill, dict) and fill.get("symbol"):
                self.in_flight.discard(fill["symbol"])
                self.in_flight_since.pop(fill["symbol"], None)
        # An order that never fills (rejected, expired) must not lock
        # the symbol forever: after three bars with no reported qty,
        # forget the phantom clip and let the trend speak again.
        for symbol in list(self.in_flight):
            sent = self.in_flight_since.get(symbol)
            slot = self.held.get(symbol)
            if (sent is not None and self.bar_index - sent >= 3
                    and symbol not in reported
                    and not (slot and slot.get("qty"))):
                self.in_flight.discard(symbol)
                self.in_flight_since.pop(symbol, None)
                self.held.pop(symbol, None)

    def _ingest_bars(self, batch):
        for bar in batch.get("bars") or []:
            if not isinstance(bar, dict):
                continue
            symbol = bar.get("symbol")
            close = to_int(bar.get("c"))
            if not symbol or close <= 0:
                continue
            self.last_close[symbol] = close
            history = self.close_history.setdefault(symbol, [])
            history.append(close)
            del history[:-8]
            for store, span in ((self.short_ema, SHORT_SPAN),
                                (self.long_ema, LONG_SPAN)):
                previous = store.get(symbol)
                alpha = 2.0 / (span + 1)
                store[symbol] = close if previous is None else previous + alpha * (close - previous)

    def on_batch(self, batch):
        self.bar_index += 1
        self._ingest_bars(batch)
        self._fold_account(batch)

        orders = []
        # Exits first: bank it, stop it, or leave a dead trend.
        for symbol, slot in list(self.held.items()):
            close = self.last_close.get(symbol)
            short = self.short_ema.get(symbol)
            long = self.long_ema.get(symbol)
            if not close or not short or not long or not slot.get("qty"):
                continue
            entry = slot.get("entry") or close
            slot["best"] = max(slot.get("best") or close, close)
            if (short < long * LEAD_LOST
                    or close < entry * HARD_STOP
                    or close < slot["best"] * TRAIL_GIVEBACK
                    or close > entry * BANK_AT):
                self.order_seq += 1
                orders.append({
                    "side": "sell",
                    "client_id": f"x{self.order_seq}",
                    "symbol": symbol,
                    "qty": str(slot["qty"]),
                    "max_slippage_bps": SLIPPAGE_BPS,
                })
                self.in_flight.add(symbol)
                self.in_flight_since[symbol] = self.bar_index
                self.rest_until[symbol] = self.bar_index + REST_BARS
                del self.held[symbol]

        # Entries: strongest confirmed, still-lifting trend only.
        if self.bar_index < LONG_SPAN:
            return orders[: self.max_orders]  # averages not warm yet
        ranked = []
        for symbol, close in self.last_close.items():
            if symbol in self.held or symbol in self.in_flight:
                continue
            if self.bar_index < self.rest_until.get(symbol, 0):
                continue
            short = self.short_ema.get(symbol)
            long = self.long_ema.get(symbol)
            history = self.close_history.get(symbol) or []
            if len(history) <= LOOKBACK:
                continue
            # The close itself must also clear the long average: an EMA
            # lead built on stale strength while price already sags
            # under the long average is a fade, not an entry.
            if (short and long and short > long * LEAD_REQUIRED
                    and close > short
                    and close > long
                    and close > history[-1 - LOOKBACK]):
                ranked.append((short / long, symbol))
        ranked.sort(reverse=True)
        for _lead, symbol in ranked:
            if len(orders) >= self.max_orders:
                break
            if len(self.held) + len(self.in_flight) >= self.max_open:
                break
            weight = min(CLIP_BPS, self.weight_cap)
            notional = min(self.cash, self.equity * weight // 10000)
            if notional <= 0 or notional < self.min_notional:
                continue
            self.order_seq += 1
            orders.append({
                "side": "buy",
                "client_id": f"e{self.order_seq}",
                "symbol": symbol,
                "notional_quote_units": str(notional),
                "max_slippage_bps": SLIPPAGE_BPS,
            })
            self.in_flight.add(symbol)
            self.in_flight_since[symbol] = self.bar_index
            self.held[symbol] = {"qty": 0, "entry": self.last_close[symbol],
                                 "best": self.last_close[symbol]}
            self.cash -= notional
        return orders[: self.max_orders]


def main():
    bot = None
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        kind = msg.get("type")
        if kind == "hello":
            bot = HourlySolBot(msg)
        elif kind == "batch":
            if bot is None:
                bot = HourlySolBot({})
            try:
                orders = bot.on_batch(msg)
            except Exception:
                orders = []
            out.write(json.dumps(
                {"type": "reply", "seq": msg.get("seq", 0), "orders": orders}
            ) + "\n")
            out.flush()
        elif kind == "done":
            break


if __name__ == "__main__":
    main()
