"""CLI entry points for the ETF rotation strategy system.

Subcommands:
  backtest   — run a monthly momentum-rotation backtest and print metrics
  signals    — print the latest target holdings (the order sheet)
  backtest-v3— backtest the frozen stable-v3 research candidate
  signals-v3 — print the latest stable-v3 target without changing ledgers
  simulate   — advance the paper-trading ledger by one month
  sim-history— replay the full history through the paper ledger
  broker     — (placeholder) connect a real broker backend
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).parent.parent))

from regime_expert.etf_rotation import (
    RotationConfig,
    backtest,
    evaluate,
    generate_rotation_signals,
    latest_target,
    load_panel,
)
from regime_expert.etf_rotation.simulator import run_simulation, simulate_history
from regime_expert.etf_rotation.stable_v3 import (
    DEFAULT_CONFIG_PATH as STABLE_V3_CONFIG,
    backtest_stable_v3,
    evaluate_stable_v3,
    generate_stable_v3_targets,
    latest_stable_v3_target,
    load_stable_v3_config,
)
from regime_expert.etf_rotation.trading import SimLedger

PANEL_DEFAULT = "data/derived/etf-rotation/all_etf_panel.parquet"
LEDGER_DEFAULT = "data/derived/etf-rotation/sim-ledger-v4.jsonl"
STATE_DEFAULT = "artifacts/etf-rotation-sim-state.json"


def _cfg_from_args(a: argparse.Namespace) -> RotationConfig:
    return RotationConfig(
        momentum_months=a.months,
        top_k=a.top_k,
        min_date=a.min_date,
        ma_filter_months=a.ma_filter,
        vol_regime=getattr(a, "vol_regime", False),
        regime_breadth=getattr(a, "regime_breadth", False),
        vol_thr_full=getattr(a, "vol_thr_full", 1.0),
        vol_thr_half=getattr(a, "vol_thr_half", 1.2),
        vol_thr_zero=getattr(a, "vol_thr_zero", 1.5),
        vol_scale_full=getattr(a, "vol_scale_full", 0.75),
        vol_scale_half=getattr(a, "vol_scale_half", 0.50),
        vol_scale_zero=getattr(a, "vol_scale_zero", 0.0),
    )


def cmd_backtest(a: argparse.Namespace) -> None:
    panel = load_panel(a.panel)
    cfg = _cfg_from_args(a)
    sig = generate_rotation_signals(panel, cfg)
    res = backtest(panel, sig, cost_per_rebalance=cfg.cost_per_rebalance)
    m = evaluate(res)
    print("=" * 64)
    print("ETF Momentum Rotation Backtest")
    print("=" * 64)
    print(f"universe: {len(panel.columns)} ETFs | {panel.index.min().date()} -> {panel.index.max().date()}")
    print(f"config: mom={a.months}M top_k={a.top_k} ma_filter={a.ma_filter}M min_date={a.min_date}")
    for k, v in m.items():
        if k == "yearly":
            continue
        print(f"{k}: {v}")
    print("yearly:")
    for yr, r in m.get("yearly", {}).items():
        print(f"  {yr}: {r:+.1%}")
    if a.json:
        Path(a.json).parent.mkdir(parents=True, exist_ok=True)
        with open(a.json, "w") as f:
            json.dump({"metrics": m, "latest_target": latest_target(panel, cfg).to_dict("records")}, f, indent=2, ensure_ascii=False)


def cmd_signals(a: argparse.Namespace) -> None:
    panel = load_panel(a.panel)
    cfg = _cfg_from_args(a)
    t = latest_target(panel, cfg)
    print("Latest target holdings (next month):")
    print(t.to_string(index=False) if not t.empty else "  (no signals)")


def cmd_backtest_v3(a: argparse.Namespace) -> None:
    """Backtest the frozen v3 research candidate without changing stable-v2."""
    panel = load_panel(a.panel)
    cfg = load_stable_v3_config(a.config)
    targets = generate_stable_v3_targets(panel, cfg, start=a.min_date, end=a.end)
    result = backtest_stable_v3(
        panel,
        targets,
        cost_per_turnover=cfg.cost_per_turnover,
        end=a.end,
    )
    metrics = evaluate_stable_v3(result)
    print("=" * 64)
    print("ETF stable-v3 Backtest (frozen research candidate; not promoted)")
    print("=" * 64)
    print(
        f"universe: {len(panel.columns)} ETFs | "
        f"{panel.index.min().date()} -> {panel.index.max().date()}"
    )
    print(
        f"config: stable-v2 signals + 63-session inverse volatility, "
        f"35%-65% bounds | signal_start={a.min_date} | end={a.end or 'latest'}"
    )
    print("execution: next actual session close | cost_per_turnover=0.001")
    print("data: public-panel results are separate from frozen-panel validation metrics")
    for key, value in metrics.items():
        if key != "yearly":
            print(f"{key}: {value}")
    print("yearly:")
    for year, value in metrics.get("yearly", {}).items():
        print(f"  {year}: {value:+.1%}")
    if a.json:
        signal_date, latest = latest_stable_v3_target(
            panel, cfg, start=a.min_date, as_of=a.end
        )
        Path(a.json).parent.mkdir(parents=True, exist_ok=True)
        with open(a.json, "w") as f:
            json.dump(
                {
                    "status": "research_candidate_frozen_not_promoted",
                    "metrics": metrics,
                    "latest_signal_date": (
                        str(signal_date.date()) if pd.notna(signal_date) else None
                    ),
                    "latest_target": latest.to_dict("records"),
                },
                f,
                indent=2,
                ensure_ascii=False,
            )


def cmd_signals_v3(a: argparse.Namespace) -> None:
    """Print the latest frozen v3 target without touching any paper ledger."""
    panel = load_panel(a.panel)
    cfg = load_stable_v3_config(a.config)
    signal_date, target = latest_stable_v3_target(
        panel, cfg, start=a.min_date, as_of=a.as_of
    )
    print("stable-v3 target (frozen research candidate; not promoted):")
    if target.empty:
        print("  (no target holdings; 100% cash)")
    else:
        print(f"  signal date: {signal_date.date()} (execute next actual session close)")
        print(target.to_string(index=False))
        print(f"  total exposure: {target['weight'].sum():.1%}")


def cmd_simulate(a: argparse.Namespace) -> None:
    cfg = _cfg_from_args(a)
    summary = run_simulation(a.panel, cfg, a.ledger, a.state, as_of=a.as_of)
    print(json.dumps(summary, indent=2, ensure_ascii=False))


def cmd_sim_history(a: argparse.Namespace) -> None:
    cfg = _cfg_from_args(a)
    m = simulate_history(a.panel, cfg, a.start, a.end)
    print("Paper-ledger history replay:")
    for k, v in m.items():
        if k != "yearly":
            print(f"{k}: {v}")
    print("yearly:")
    for yr, r in m.get("yearly", {}).items():
        print(f"  {yr}: {r:+.1%}")


def cmd_broker(a: argparse.Namespace) -> None:
    from regime_expert.etf_rotation.broker import print_broker_guide

    print_broker_guide()


def cmd_mark(a: argparse.Namespace) -> None:
    """Mark the paper account to market at the latest available close."""
    panel = load_panel(a.panel)
    # Use the most recent price per ETF (forward-filled so stale-issue ETFs
    # still get their last close on the common last trading day).
    ffilled = panel.ffill()
    if a.as_of is not None:
        avail = ffilled[ffilled.index <= pd.Timestamp(a.as_of)]
        if avail.empty:
            print(f"no data at/before {a.as_of}")
            return
        latest = avail.index[-1]
    else:
        latest = ffilled.index[-1]
    prices = {c: float(px) for c, px in ffilled.loc[latest].items() if pd.notna(px)}
    ledger = SimLedger.from_file(a.ledger)
    snap = ledger.mark_to_market(str(latest.date()), prices)
    print(f"Marked to market at {latest.date()}:")
    print(f"  equity={snap['equity']:.2f}  total_return={snap['total_return']:+.2%}")
    print(f"  cash={snap['cash']:.2f}  positions={snap['positions']}")


def cmd_status(a: argparse.Namespace) -> None:
    """Show the paper account snapshot and equity curve."""
    panel = load_panel(a.panel)
    ffilled = panel.ffill()
    latest = ffilled.index[-1]
    prices = {c: float(px) for c, px in ffilled.loc[latest].items() if pd.notna(px)}
    ledger = SimLedger.from_file(a.ledger)
    curve = ledger.equity_curve()
    print("=" * 60)
    print("Paper Account Status")
    print("=" * 60)
    print(f"Ledger: {a.ledger}")
    print(f"Initial cash: {ledger.initial_cash:,.0f}")
    print(f"Latest market date: {latest.date()}")
    print(f"Cash: {ledger.cash:,.2f}")
    print(f"Equity: {ledger.equity(prices):,.2f}")
    print(f"Total return: {ledger.equity(prices)/ledger.initial_cash - 1:+.2%}")
    print("-" * 60)
    print("Positions:")
    for code, units in ledger.base_qty.items():
        px = prices.get(code, 0.0)
        value = units * px
        pct = value / ledger.equity(prices) if ledger.equity(prices) else 0
        print(f"  {code}: {units:,.0f} units x {px:.4f} = {value:,.2f} ({pct:.1%})")
    if not ledger.base_qty:
        print("  (no positions)")
    print("-" * 60)
    if not curve.empty:
        print("Equity curve (recent):")
        print(curve.tail(10).to_string())
    else:
        print("No mark-to-market snapshots yet. Run `mark` to start the curve.")


def main() -> None:
    ap = argparse.ArgumentParser(description="ETF rotation strategy toolkit")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("backtest")
    p.add_argument("--panel", default=PANEL_DEFAULT)
    p.add_argument("--months", type=int, default=3)
    p.add_argument("--top-k", type=int, default=2)
    p.add_argument("--ma-filter", type=int, default=10)
    p.add_argument("--vol-regime", action="store_true", help="enable volatility-regime risk overlay")
    p.add_argument("--regime-breadth", action="store_true", help="also scale by market breadth (trend health)")
    p.add_argument("--vol-thr-full", type=float, default=1.0)
    p.add_argument("--vol-thr-half", type=float, default=1.2)
    p.add_argument("--vol-thr-zero", type=float, default=1.5)
    p.add_argument("--vol-scale-full", type=float, default=0.75)
    p.add_argument("--vol-scale-half", type=float, default=0.50)
    p.add_argument("--vol-scale-zero", type=float, default=0.0)
    p.add_argument("--min-date", default="2023-01-01")
    p.add_argument("--json", default="")
    p.set_defaults(func=cmd_backtest)

    p = sub.add_parser("signals")
    p.add_argument("--panel", default=PANEL_DEFAULT)
    p.add_argument("--months", type=int, default=3)
    p.add_argument("--top-k", type=int, default=2)
    p.add_argument("--ma-filter", type=int, default=10)
    p.add_argument("--vol-regime", action="store_true", help="enable volatility-regime risk overlay")
    p.add_argument("--regime-breadth", action="store_true", help="also scale by market breadth (trend health)")
    p.add_argument("--vol-thr-full", type=float, default=1.0)
    p.add_argument("--vol-thr-half", type=float, default=1.2)
    p.add_argument("--vol-thr-zero", type=float, default=1.5)
    p.add_argument("--vol-scale-full", type=float, default=0.75)
    p.add_argument("--vol-scale-half", type=float, default=0.50)
    p.add_argument("--vol-scale-zero", type=float, default=0.0)
    p.add_argument("--min-date", default="2023-01-01")
    p.set_defaults(func=cmd_signals)

    p = sub.add_parser(
        "backtest-v3", help="backtest the frozen stable-v3 research candidate"
    )
    p.add_argument("--panel", default=PANEL_DEFAULT)
    p.add_argument("--config", default=str(STABLE_V3_CONFIG))
    p.add_argument(
        "--min-date", default="2017-01-01", help="signal warm-up/start date"
    )
    p.add_argument("--end", default=None, help="last execution/valuation date")
    p.add_argument("--json", default="")
    p.set_defaults(func=cmd_backtest_v3)

    p = sub.add_parser(
        "signals-v3", help="show the latest stable-v3 target without changing ledgers"
    )
    p.add_argument("--panel", default=PANEL_DEFAULT)
    p.add_argument("--config", default=str(STABLE_V3_CONFIG))
    p.add_argument(
        "--min-date", default="2017-01-01", help="signal warm-up/start date"
    )
    p.add_argument("--as-of", default=None, help="last usable signal date")
    p.set_defaults(func=cmd_signals_v3)

    p = sub.add_parser("simulate")
    p.add_argument("--panel", default=PANEL_DEFAULT)
    p.add_argument("--months", type=int, default=3)
    p.add_argument("--top-k", type=int, default=2)
    p.add_argument("--ma-filter", type=int, default=10)
    p.add_argument("--vol-regime", action="store_true", help="enable volatility-regime risk overlay")
    p.add_argument("--regime-breadth", action="store_true", help="also scale by market breadth (trend health)")
    p.add_argument("--vol-thr-full", type=float, default=1.0)
    p.add_argument("--vol-thr-half", type=float, default=1.2)
    p.add_argument("--vol-thr-zero", type=float, default=1.5)
    p.add_argument("--vol-scale-full", type=float, default=0.75)
    p.add_argument("--vol-scale-half", type=float, default=0.50)
    p.add_argument("--vol-scale-zero", type=float, default=0.0)
    p.add_argument("--min-date", default="2023-01-01")
    p.add_argument("--ledger", default=LEDGER_DEFAULT)
    p.add_argument("--state", default=STATE_DEFAULT)
    p.add_argument("--as-of", default=None)
    p.set_defaults(func=cmd_simulate)

    p = sub.add_parser("sim-history")
    p.add_argument("--panel", default=PANEL_DEFAULT)
    p.add_argument("--months", type=int, default=3)
    p.add_argument("--top-k", type=int, default=2)
    p.add_argument("--ma-filter", type=int, default=10)
    p.add_argument("--vol-regime", action="store_true", help="enable volatility-regime risk overlay")
    p.add_argument("--regime-breadth", action="store_true", help="also scale by market breadth (trend health)")
    p.add_argument("--vol-thr-full", type=float, default=1.0)
    p.add_argument("--vol-thr-half", type=float, default=1.2)
    p.add_argument("--vol-thr-zero", type=float, default=1.5)
    p.add_argument("--vol-scale-full", type=float, default=0.75)
    p.add_argument("--vol-scale-half", type=float, default=0.50)
    p.add_argument("--vol-scale-zero", type=float, default=0.0)
    p.add_argument("--min-date", default="2023-01-01")
    p.add_argument("--start", default="2023-01-01")
    p.add_argument("--end", default="2026-07-30")
    p.set_defaults(func=cmd_sim_history)

    p = sub.add_parser("mark")
    p.add_argument("--panel", default=PANEL_DEFAULT)
    p.add_argument("--ledger", default=LEDGER_DEFAULT)
    p.add_argument("--as-of", default=None)
    p.set_defaults(func=cmd_mark)

    p = sub.add_parser("status")
    p.add_argument("--panel", default=PANEL_DEFAULT)
    p.add_argument("--ledger", default=LEDGER_DEFAULT)
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("broker")
    p.set_defaults(func=cmd_broker)

    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
