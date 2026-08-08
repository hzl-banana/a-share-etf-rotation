"""Simulated execution runner for the ETF rotation strategy.

Automates the monthly cycle:
  1. Refresh/load ETF panel
  2. Generate target weights (point-in-time)
  3. Rebalance the paper ledger at the latest available close
  4. Persist ledger events + write a readable state file

This is a paper-trading harness: no real orders are placed. A real broker
backend can be attached later via the `BrokerBackend` protocol.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional, Protocol

import pandas as pd

from . import RotationConfig, backtest, evaluate, generate_rotation_signals, load_panel
from .trading import SimLedger


class BrokerBackend(Protocol):
    """Interface a real broker adapter must implement."""

    def connect(self) -> None: ...

    def buy(self, code: str, amount: float) -> dict: ...

    def sell(self, code: str, units: float) -> dict: ...

    def position(self) -> dict: ...

    def close(self) -> None: ...


def run_simulation(
    panel_path: str,
    cfg: RotationConfig,
    ledger_path: str,
    state_path: str,
    as_of: Optional[str] = None,
) -> dict:
    """Run one monthly simulation cycle and return a summary."""
    panel = load_panel(panel_path)
    signals = generate_rotation_signals(panel, cfg)

    # Determine the signal date to execute: latest month-end <= as_of (or latest)
    if as_of is not None:
        available = signals[signals.index <= pd.Timestamp(as_of)]
    else:
        available = signals
    if available.empty:
        raise ValueError("no signals available for as_of")
    latest = available.index[-1]
    weights = available.loc[latest]
    targets = {c: float(w) for c, w in weights.items() if w > 0}

    # Execution price: use the latest close as a proxy for the next-day open.
    prices = panel.loc[panel.index >= latest].iloc[0] if panel.index[-1] >= latest else panel.iloc[-1]
    price_dict = {c: float(px) for c, px in prices.items() if pd.notna(px)}

    # Load or create ledger
    ledger_path = str(ledger_path)
    if Path(ledger_path).exists():
        ledger = SimLedger.from_file(ledger_path)
    else:
        ledger = SimLedger(initial_cash=100_000.0, path=ledger_path)
        # persist the initial snapshot so from_file can reconstruct
        Path(ledger_path).parent.mkdir(parents=True, exist_ok=True)
        with open(ledger_path, "w") as f:
            f.write(
                json.dumps(
                    {
                        "type": "init",
                        "initial_cash": ledger.initial_cash,
                        "cash": ledger.cash,
                        "positions": ledger.positions,
                        "base_cost": ledger.base_cost,
                        "base_qty": ledger.base_qty,
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )

    events = ledger.rebalance_to_targets(targets, price_dict)

    report = ledger.report(price_dict)
    summary = {
        "as_of": str(latest.date()),
        "signal_date": str(latest.date()),
        "targets": targets,
        "execution_prices": price_dict,
        "trade_events": len(events),
        "account": report,
    }
    Path(state_path).parent.mkdir(parents=True, exist_ok=True)
    with open(state_path, "w") as f:
        json.dump(summary, f, indent=2, ensure_ascii=False)
    return summary


def simulate_history(
    panel_path: str,
    cfg: RotationConfig,
    start: str,
    end: str,
    initial_cash: float = 100_000.0,
) -> dict:
    """Run the full monthly history through the ledger to validate realism.

    Returns the same metrics as `backtest` but through the actual paper
    ledger (with fees), so it serves as a consistency check.
    """
    panel = load_panel(panel_path)
    signals = generate_rotation_signals(panel, cfg)
    sig = signals[(signals.index >= pd.Timestamp(start)) & (signals.index <= pd.Timestamp(end))]
    ledger = SimLedger(initial_cash=initial_cash)
    monthly = []
    month_ends = panel.resample("ME").last()
    dates = list(sig.index)

    for idx, dt in enumerate(dates):
        # Execute at month T close; the position's return is realized over
        # month T+1. Only months with a following signal produce a return.
        prices = month_ends.loc[dt]
        price_dict = {c: float(px) for c, px in prices.items() if pd.notna(px)}
        targets = {c: float(w) for c, w in sig.loc[dt].items() if w > 0}
        ledger.rebalance_to_targets(targets, price_dict)

        if idx + 1 >= len(dates):
            break  # no forward month to measure

        next_dt = dates[idx + 1]
        next_prices = month_ends.loc[next_dt]
        value_prices = {c: float(px) for c, px in next_prices.items() if pd.notna(px)}
        eq = ledger.equity(value_prices)
        prev_eq = monthly[-1]["equity"] if monthly else float(initial_cash)
        ret = eq / prev_eq - 1 if prev_eq > 0 else 0.0
        monthly.append(
            {
                "date": dt,
                "equity": eq,
                "net_return": ret,
                "gross_return": ret,
                "cost": 0.0,
                "turnover": 0.0,
                "n_positions": len(targets),
            }
        )

    df = pd.DataFrame(monthly).set_index("date")
    df["benchmark"] = df["net_return"].cumsum()  # placeholder, unused
    metrics = evaluate(df)
    metrics["final_equity"] = float(df["equity"].iloc[-1]) if len(df) else float(initial_cash)
    return metrics
