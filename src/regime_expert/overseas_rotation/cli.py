"""CLI for the overseas/cross-asset momentum rotation strategy.

Usage:
    python -m regime_expert.overseas_rotation.cli backtest [--months 12] [--top-k 3]
    python -m regime_expert.overseas_rotation.cli signals
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).parent.parent))

from regime_expert.overseas_rotation import (
    OverseasConfig,
    backtest,
    evaluate,
    generate_signals,
    latest_target,
    load_panel,
)

PANEL = "data/derived/etf-rotation/overseas/cross_asset_panel.parquet"


def _cfg(a: argparse.Namespace) -> OverseasConfig:
    return OverseasConfig(
        momentum_months=a.months,
        top_k=a.top_k,
        min_date=a.min_date,
    )


def cmd_backtest(a: argparse.Namespace) -> None:
    panel = load_panel(a.panel)
    cfg = _cfg(a)
    sig = generate_signals(panel, cfg)
    res = backtest(panel, sig, cost_per_rebalance=cfg.cost_per_rebalance)
    m = evaluate(res)
    print("=" * 60)
    print("Overseas / Cross-Asset Momentum Rotation")
    print("=" * 60)
    print(f"universe: {cfg.assets}")
    print(f"config: momentum={cfg.momentum_months}M top_k={cfg.top_k} min_date={cfg.min_date}")
    print(f"months: {m.get('months')}")
    print(f"annualized: {m.get('annualized', 0):+.1%}")
    print(f"sharpe: {m.get('sharpe', 0):.2f}")
    print(f"max drawdown: {m.get('max_drawdown', 0):.1%}")
    print(f"net cumulative: {m.get('net_cum', 0):+.1%}")
    print(f"win rate: {m.get('win_rate', 0):.0%}")
    print("-" * 60)
    print("yearly:")
    for yr, r in m.get("yearly", {}).items():
        print(f"  {yr}: {r:+.1%}")
    print("=" * 60)
    print("latest target:")
    print(latest_target(panel, cfg).to_string(index=False))


def cmd_signals(a: argparse.Namespace) -> None:
    panel = load_panel(a.panel)
    cfg = _cfg(a)
    print("Latest overseas rotation targets:")
    print(latest_target(panel, cfg).to_string(index=False))


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("backtest")
    p.add_argument("--panel", default=PANEL)
    p.add_argument("--months", type=int, default=12)
    p.add_argument("--top-k", type=int, default=3)
    p.add_argument("--min-date", default="2017-01-01")
    p.set_defaults(func=cmd_backtest)

    p = sub.add_parser("signals")
    p.add_argument("--panel", default=PANEL)
    p.add_argument("--months", type=int, default=12)
    p.add_argument("--top-k", type=int, default=3)
    p.add_argument("--min-date", default="2017-01-01")
    p.set_defaults(func=cmd_signals)

    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
