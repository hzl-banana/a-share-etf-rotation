"""Initialize (or re-initialize) the paper-trading ledger from the latest signal.

Creates a fresh ledger that buys the latest completed-month target holdings at
the signal month-end close, then marks-to-market daily from the signal date
through today so the equity curve has a complete observable history.

Usage:
    python -m regime_expert.etf_rotation.init_sim
"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from . import RotationConfig, generate_rotation_signals, load_panel
from .trading import SimLedger

LEDGER_DEFAULT = "data/derived/etf-rotation/sim-ledger.jsonl"


def init_sim(
    panel_path: str,
    cfg: RotationConfig,
    ledger_path: str,
    initial_cash: float = 100_000.0,
) -> dict:
    panel = load_panel(panel_path)
    signals = generate_rotation_signals(panel, cfg)
    if signals.empty:
        raise ValueError("no signals available")
    signal_date = signals.index[-1]
    targets = {c: float(w) for c, w in signals.iloc[-1].items() if w > 0}

    # Buy at the signal month-end close (point-in-time).
    buy_prices = {}
    for c in targets:
        s = panel[c].dropna()
        s = s[s.index <= signal_date]
        if not s.empty:
            buy_prices[c] = float(s.iloc[-1])

    # Fresh ledger
    Path(ledger_path).parent.mkdir(parents=True, exist_ok=True)
    with open(ledger_path, "w") as f:
        f.write(
            json.dumps(
                {
                    "type": "init",
                    "initial_cash": initial_cash,
                    "cash": initial_cash,
                    "positions": {},
                    "base_cost": {},
                    "base_qty": {},
                },
                ensure_ascii=False,
            )
            + "\n"
        )
    ledger = SimLedger(initial_cash=initial_cash, path=ledger_path)
    # Rebuild in-memory history to include init event (so from_file works).
    ledger.history = [
        {
            "type": "init",
            "initial_cash": initial_cash,
            "cash": initial_cash,
            "positions": {},
            "base_cost": {},
            "base_qty": {},
        }
    ]

    # Allocate: equal weight targets
    for code, w in targets.items():
        amount = initial_cash * w
        price = buy_prices.get(code)
        if price:
            ledger.buy(code, amount, price)

    # Mark-to-market daily from signal_date forward (through latest data).
    ff = panel.ffill()
    daily_dates = [d for d in ff.index if d >= signal_date]
    for d in daily_dates:
        prices = {c: float(px) for c, px in ff.loc[d].items() if pd.notna(px)}
        ledger.mark_to_market(str(d.date()), prices)

    return {
        "signal_date": str(signal_date.date()),
        "targets": targets,
        "buy_prices": buy_prices,
        "ledger_path": ledger_path,
        "equity": ledger.equity({c: float(ff.loc[ff.index[-1], c]) for c in targets}),
    }


def main() -> None:
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument("--panel", default="data/derived/etf-rotation/all_etf_panel.parquet")
    ap.add_argument("--months", type=int, default=3)
    ap.add_argument("--top-k", type=int, default=2)
    ap.add_argument("--ma-filter", type=int, default=10)
    ap.add_argument("--vol-regime", action="store_true", help="enable volatility-regime risk overlay")
    ap.add_argument("--ledger", default=LEDGER_DEFAULT)
    args = ap.parse_args()

    cfg = RotationConfig(
        momentum_months=args.months,
        top_k=args.top_k,
        min_date="2023-01-01",
        ma_filter_months=args.ma_filter,
        vol_regime=args.vol_regime,
        vol_thr_half=1.15, vol_thr_zero=1.3,
        vol_scale_full=0.5, vol_scale_half=0.25, vol_scale_zero=0.0,
    )
    info = init_sim(args.panel, cfg, args.ledger)
    print("Paper ledger initialized:")
    print(f"  signal_date: {info['signal_date']}")
    print(f"  targets: {info['targets']}")
    print(f"  buy_prices: {info['buy_prices']}")
    print(f"  ledger: {info['ledger_path']}")
    print(f"  current equity: {info['equity']:,.2f}")


if __name__ == "__main__":
    main()
