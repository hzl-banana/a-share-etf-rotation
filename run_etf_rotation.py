"""Run the multi-ETF momentum rotation backtest and print a report.

Usage:
    python run_etf_rotation.py [--months 3] [--top-k 2] [--min-date 2023-01-01]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "src"))

import pandas as pd

from regime_expert.etf_rotation import (
    RotationConfig,
    backtest,
    evaluate,
    generate_rotation_signals,
    latest_target,
    load_panel,
)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--panel", default="data/derived/etf-rotation/all_etf_panel.parquet")
    ap.add_argument("--months", type=int, default=3)
    ap.add_argument("--top-k", type=int, default=2)
    ap.add_argument("--ma-filter", type=int, default=0,
                    help="hold only ETFs above their n-month MA (0=disabled)")
    ap.add_argument("--vol-regime", action="store_true")
    ap.add_argument("--min-date", default="2017-01-01")
    ap.add_argument("--json", default="artifacts/etf-rotation-backtest.json")
    args = ap.parse_args()

    panel = load_panel(args.panel)
    cfg = RotationConfig(
        momentum_months=args.months,
        top_k=args.top_k,
        min_date=args.min_date,
        ma_filter_months=args.ma_filter,
        vol_regime=args.vol_regime,
        vol_thr_half=1.15,
        vol_thr_zero=1.3,
        vol_scale_full=0.5,
        vol_scale_half=0.25,
        vol_scale_zero=0.0,
    )
    signals = generate_rotation_signals(panel, cfg)
    results = backtest(panel, signals, cost_per_rebalance=cfg.cost_per_rebalance)
    metrics = evaluate(results)

    print("=" * 70)
    print("Multi-ETF Momentum Rotation Backtest")
    print("=" * 70)
    print(f"Universe: {len(panel.columns)} ETFs | {panel.index.min().date()} -> {panel.index.max().date()}")
    print(f"Config: momentum={args.months}M, top_k={args.top_k}, min_date={args.min_date}")
    print(f"Rebalance: monthly | cost: {cfg.cost_per_rebalance:.1%}/rebalance")
    print("-" * 70)
    print(f"Months:           {metrics['months']}")
    print(f"Gross cumulative: {metrics['gross_cum']:+.1%}")
    print(f"Net cumulative:   {metrics['net_cum']:+.1%}")
    print(f"Annualized (net): {metrics['annualized']:+.1%}")
    print(f"Sharpe:           {metrics['sharpe']:.2f}")
    print(f"Max drawdown:     {metrics['max_drawdown']:.1%}")
    print(f"Benchmark cum:    {metrics['benchmark_cum']:+.1%} (equal-weight ETF)")
    print(f"Avg positions:    {metrics['avg_positions']:.1f}")
    print(f"Total turnover:   {metrics['total_turnover']:.2f} (x capital/yr)")
    print("-" * 70)
    print("Yearly net returns:")
    for yr, r in metrics["yearly"].items():
        print(f"  {yr}: {r:+.1%}")
    print("=" * 70)
    print("Latest target weights (as of last month-end):")
    target = latest_target(panel, cfg)
    if target.empty:
        print("  (none)")
    else:
        print(target.to_string(index=False))

    Path(args.json).parent.mkdir(parents=True, exist_ok=True)
    with open(args.json, "w") as f:
        json.dump(
            {
                "config": {
                    "momentum_months": args.months,
                    "top_k": args.top_k,
                    "min_date": args.min_date,
                    "ma_filter_months": args.ma_filter,
                    "cost_per_rebalance": cfg.cost_per_rebalance,
                },
                "metrics": metrics,
                "latest_target": target.to_dict("records"),
            },
            f,
            indent=2,
            ensure_ascii=False,
        )
    print(f"\nReport saved to {args.json}")


if __name__ == "__main__":
    main()
