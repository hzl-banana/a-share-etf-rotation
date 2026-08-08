"""Combined 70/30 dual-strategy paper account.

Leg A (70%): Overseas cross-asset momentum (12M, top-3)
Leg B (30%): A-share sector momentum (3M, top-2, MA10, vol-regime)

Builds a single combined ledger with weights:
  - Overseas assets: 70% * (1/top_k) each
  - A-share assets: 30% * (1/top_k) each
  - A-share vol-regime scaling applied to the 30% leg.

Usage:
    python -m regime_expert.overseas_rotation.combined_sim init
    python -m regime_expert.overseas_rotation.combined_sim status
"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from ..etf_rotation import RotationConfig as AShareConfig
from ..etf_rotation import generate_rotation_signals as gen_a_share
from ..etf_rotation import load_panel as load_a_share
from ..etf_rotation.trading import SimLedger
from . import OverseasConfig, generate_signals as gen_overseas

A_SHARE_PANEL = "data/derived/etf-rotation/all_etf_panel.parquet"
OVERSEAS_PANEL = "data/derived/etf-rotation/overseas/cross_asset_panel.parquet"
LEDGER = "data/derived/etf-rotation/sim-ledger-combined.jsonl"

# 70/30 split
OVERSEAS_W = 0.70
ASHARE_W = 0.30


def _ashare_cfg() -> AShareConfig:
    return AShareConfig(
        momentum_months=3,
        top_k=2,
        min_date="2023-01-01",
        ma_filter_months=10,
        vol_regime=True,
        vol_thr_half=1.15,
        vol_thr_zero=1.3,
        vol_scale_full=0.5,
        vol_scale_half=0.25,
        vol_scale_zero=0.0,
    )


def _overseas_cfg() -> OverseasConfig:
    return OverseasConfig(momentum_months=12, top_k=3, min_date="2017-01-01")


def combined_targets() -> dict:
    """Return {code: weight} combining both strategies at the latest signal date."""
    # A-share signal (has vol-regime scaling already applied to weights)
    apanel = load_a_share(A_SHARE_PANEL)
    asig = gen_a_share(apanel, _ashare_cfg())
    alast = asig.iloc[-1]
    atargets = {c: float(w) for c, w in alast.items() if w > 0}

    # Overseas signal
    opanel = pd.read_parquet(OVERSEAS_PANEL, engine="pyarrow")
    osig = gen_overseas(opanel, _overseas_cfg())
    olast = osig.iloc[-1]
    otargets = {c: float(w) for c, w in olast.items() if w > 0}

    # Combined: overseas weights scaled by 0.70, a-share by 0.30
    combined = {}
    for c, w in otargets.items():
        combined[c] = w * OVERSEAS_W
    for c, w in atargets.items():
        combined[c] = combined.get(c, 0.0) + w * ASHARE_W
    return combined


def combined_prices() -> dict:
    """Latest close prices across both panels (ffill)."""
    apanel = load_a_share(A_SHARE_PANEL)
    opanel = pd.read_parquet(OVERSEAS_PANEL, engine="pyarrow")
    full = pd.concat([apanel, opanel], axis=1).ffill()
    last = full.iloc[-1]
    return {c: float(px) for c, px in last.items() if pd.notna(px)}


def init() -> dict:
    """Initialize (or reset) the combined paper ledger."""
    targets = combined_targets()
    prices = combined_prices()

    Path(LEDGER).parent.mkdir(parents=True, exist_ok=True)
    with open(LEDGER, "w") as f:
        f.write(
            json.dumps(
                {
                    "type": "init",
                    "initial_cash": 100_000.0,
                    "cash": 100_000.0,
                    "positions": {},
                    "base_cost": {},
                    "base_qty": {},
                },
                ensure_ascii=False,
            )
            + "\n"
        )
    ledger = SimLedger(initial_cash=100_000.0, path=LEDGER)
    ledger.history = [
        {
            "type": "init",
            "initial_cash": 100_000.0,
            "cash": 100_000.0,
            "positions": {},
            "base_cost": {},
            "base_qty": {},
        }
    ]
    for code, w in targets.items():
        price = prices.get(code)
        if price:
            ledger.buy(code, 100_000.0 * w, price)

    eq = ledger.equity(prices)
    return {
        "targets": targets,
        "prices": prices,
        "equity": eq,
        "ledger": LEDGER,
        "return": eq / 100_000.0 - 1,
    }


def status() -> None:
    ledger = SimLedger.from_file(LEDGER)
    prices = combined_prices()
    eq = ledger.equity(prices)
    print("=" * 60)
    print("Combined 70% Overseas / 30% A-Share Paper Account")
    print("=" * 60)
    print(f"Initial cash: {ledger.initial_cash:,.0f}")
    print(f"Equity: {eq:,.2f}")
    print(f"Total return: {eq/ledger.initial_cash - 1:+.2%}")
    print(f"Cash: {ledger.cash:,.2f}")
    print("-" * 60)
    print("Positions:")
    for code, units in ledger.base_qty.items():
        px = prices.get(code, 0.0)
        value = units * px
        print(f"  {code}: {units:,.0f} x {px:.4f} = {value:,.2f} ({value/eq:.1%})")
    print("=" * 60)


if __name__ == "__main__":
    import sys

    cmd = sys.argv[1] if len(sys.argv) > 1 else "init"
    if cmd == "init":
        info = init()
        print("Combined ledger initialized:")
        for k, v in info.items():
            if k == "targets":
                print(f"  targets: {v}")
            elif k == "prices":
                continue
            else:
                print(f"  {k}: {v}")
    elif cmd == "status":
        status()
    else:
        print(f"unknown command: {cmd}")
