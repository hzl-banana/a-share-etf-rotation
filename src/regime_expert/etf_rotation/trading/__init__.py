"""Local simulated trading ledger for the ETF rotation strategy.

Tracks a paper portfolio: cash, positions, trades, equity curve, and
drawdown. This lets the user validate the strategy in zero-risk simulation
before connecting a real broker backend.

The ledger is append-only JSONL so it can be replayed and audited.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Optional

import pandas as pd

LEDGER_SCHEMA = "etf-rotation-sim-ledger-v1"


@dataclass
class SimLedger:
    """A simple paper-trading account.

    Parameters
    ----------
    initial_cash: starting cash.
    path: optional JSONL path to persist events.
    """

    initial_cash: float = 100_000.0
    path: Optional[str] = None

    cash: float = 100_000.0
    positions: dict[str, float] = field(default_factory=dict)  # code -> market value
    base_cost: dict[str, float] = field(default_factory=dict)  # code -> total buy cost
    base_qty: dict[str, float] = field(default_factory=dict)  # code -> total units held
    history: list[dict] = field(default_factory=list)  # events

    def __post_init__(self) -> None:
        if self.initial_cash:
            self.cash = float(self.initial_cash)

    # -- persistence ----------------------------------------------------
    def _append_event(self, ev: dict) -> None:
        ev["ts"] = datetime.now().isoformat(timespec="seconds")
        self.history.append(ev)
        if self.path:
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
            with open(self.path, "a") as f:
                f.write(json.dumps(ev, ensure_ascii=False) + "\n")

    @classmethod
    def from_file(cls, path: str) -> "SimLedger":
        """Reconstruct a ledger from a JSONL event file."""
        path = str(path)
        events = []
        with open(path) as f:
            for line in f:
                line = line.strip()
                if line:
                    events.append(json.loads(line))
        if not events:
            return cls(path=path)
        # Reconstruct from the init event, then replay all trade events.
        init_ev = events[0]
        acc = cls(
            initial_cash=init_ev.get("initial_cash", 100_000.0),
            cash=init_ev.get("cash", init_ev.get("initial_cash", 100_000.0)),
            positions=dict(init_ev.get("positions", {})),
            base_cost=dict(init_ev.get("base_cost", {})),
            base_qty=dict(init_ev.get("base_qty", {})),
            path=path,
        )
        acc.history = events
        for ev in events[1:]:
            t = ev.get("type")
            if t == "buy":
                acc.cash = ev.get("cash", acc.cash)
                code = ev.get("code")
                units = ev.get("units", 0.0)
                amount = ev.get("amount", 0.0)
                if code:
                    acc.base_qty[code] = acc.base_qty.get(code, 0.0) + units
                    acc.base_cost[code] = acc.base_cost.get(code, 0.0) + amount
            elif t == "sell":
                acc.cash = ev.get("cash", acc.cash)
                code = ev.get("code")
                units = ev.get("units", 0.0)
                if code:
                    held = acc.base_qty.get(code, 0.0)
                    acc.base_qty[code] = max(held - units, 0.0)
                    if acc.base_qty[code] == 0:
                        acc.base_qty.pop(code, None)
                        acc.base_cost.pop(code, None)
        return acc

    # -- snapshot -------------------------------------------------------
    def snapshot(self) -> dict:
        return {
            "schema_version": LEDGER_SCHEMA,
            "initial_cash": self.initial_cash,
            "cash": self.cash,
            "positions": self.positions,
            "base_cost": self.base_cost,
            "base_qty": self.base_qty,
        }

    # -- equity ---------------------------------------------------------
    def equity(self, prices: Optional[dict[str, float]] = None) -> float:
        pos_value = 0.0
        if prices:
            for code, units in self.base_qty.items():
                px = prices.get(code)
                if px:
                    pos_value += units * px
        else:
            pos_value = sum(self.positions.values())
        return self.cash + pos_value

    # -- daily mark-to-market -------------------------------------------
    def mark_to_market(
        self, as_of: str, prices: dict[str, float]
    ) -> dict:
        """Record a daily equity snapshot (append-only), keyed by date.

        Returns the snapshot dict. Re-running for the same date overwrites
        the stored value (we keep the latest valuation for that day).
        """
        eq = self.equity(prices)
        ret = eq / self.initial_cash - 1
        ev = {
            "type": "mark",
            "date": as_of,
            "equity": round(eq, 2),
            "total_return": round(ret, 4),
            "cash": round(self.cash, 2),
            "positions": {k: round(v, 4) for k, v in self.base_qty.items()},
            "prices": {k: round(v, 4) for k, v in prices.items() if v},
        }
        self._append_event(ev)
        return ev

    def equity_curve(self) -> pd.DataFrame:
        """Return a DataFrame of mark-to-market snapshots (date, equity)."""
        rows = [
            {"date": pd.Timestamp(e["date"]), "equity": float(e["equity"])}
            for e in self.history
            if e.get("type") == "mark"
        ]
        if not rows:
            return pd.DataFrame(columns=["date", "equity"])
        df = pd.DataFrame(rows)
        df = df.drop_duplicates(subset=["date"], keep="last").sort_values("date")
        return df.set_index("date")

    # -- trades ---------------------------------------------------------
    def buy(self, code: str, amount: float, price: float) -> Optional[dict]:
        """Buy `amount` (yuan) worth of `code` at `price` (per unit)."""
        if amount <= 0 or price <= 0:
            return None
        fee = amount * 0.0005  # 0.05% commission
        units = (amount - fee) / price
        if units <= 0:
            return None
        total_cost = amount  # yuan spent including fee
        # Track cost basis
        old_units = self.base_qty.get(code, 0.0)
        old_cost = self.base_cost.get(code, 0.0)
        new_units = old_units + units
        new_cost = old_cost + total_cost
        self.base_qty[code] = new_units
        self.base_cost[code] = new_cost
        self.cash -= total_cost
        ev = {
            "type": "buy",
            "code": code,
            "amount": round(amount, 2),
            "price": round(price, 4),
            "units": round(units, 4),
            "fee": round(fee, 2),
            "cash": round(self.cash, 2),
        }
        self._append_event(ev)
        return ev

    def sell(self, code: str, units: float, price: float) -> Optional[dict]:
        """Sell `units` of `code` at `price`. Returns proceeds event."""
        held = self.base_qty.get(code, 0.0)
        if held <= 0 or units <= 0:
            return None
        units = min(units, held)
        proceeds = units * price
        fee = proceeds * 0.0005
        net = proceeds - fee
        # Reduce cost basis proportionally
        old_cost = self.base_cost.get(code, 0.0)
        reduce_cost = old_cost * (units / held)
        self.base_cost[code] = old_cost - reduce_cost
        self.base_qty[code] = held - units
        self.cash += net
        ev = {
            "type": "sell",
            "code": code,
            "units": round(units, 4),
            "price": round(price, 4),
            "proceeds": round(proceeds, 2),
            "fee": round(fee, 2),
            "cash": round(self.cash, 2),
        }
        self._append_event(ev)
        return ev

    def rebalance_to_targets(
        self,
        targets: dict[str, float],
        prices: dict[str, float],
        cash_weight: float = 0.0,
    ) -> list[dict]:
        """Rebalance the portfolio to target weights (sum <= 1 - cash_weight).

        Buys and sells based on current market values. Uses a simple two-pass
        approach: sell everything not in targets, then buy target gaps.
        """
        events: list[dict] = []
        total_equity = self.equity(prices)

        # Desired value per target
        desired: dict[str, float] = {}
        for code, w in targets.items():
            desired[code] = w * total_equity * (1 - cash_weight)

        # Pass 1: sell positions not in desired (or oversized)
        for code in list(self.base_qty.keys()):
            units = self.base_qty.get(code, 0.0)
            if units <= 0:
                continue
            px = prices.get(code)
            if px is None:
                continue
            cur_value = units * px
            want = desired.get(code, 0.0)
            if want <= 0:
                ev = self.sell(code, units, px)
                if ev:
                    events.append(ev)
            elif cur_value > want * 1.02:
                excess_units = (cur_value - want) / px
                ev = self.sell(code, excess_units, px)
                if ev:
                    events.append(ev)

        # Pass 2: buy gaps
        for code, want in desired.items():
            if want <= 0:
                continue
            px = prices.get(code)
            if px is None:
                continue
            held_units = self.base_qty.get(code, 0.0)
            held_value = held_units * px
            gap = want - held_value
            if gap > 10:  # at least 10 yuan to bother
                ev = self.buy(code, gap, px)
                if ev:
                    events.append(ev)
        return events

    # -- report ---------------------------------------------------------
    def report(self, prices: Optional[dict[str, float]] = None) -> dict:
        eq = self.equity(prices)
        ret = eq / self.initial_cash - 1
        return {
            "cash": round(self.cash, 2),
            "equity": round(eq, 2),
            "total_return": round(ret, 4),
            "positions": {k: round(v, 2) for k, v in self.base_qty.items()},
            "event_count": len(self.history),
        }
