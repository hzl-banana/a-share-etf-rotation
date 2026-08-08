#!/usr/bin/env python3
"""Daily update cycle for the ETF rotation paper account.

Steps:
  1. Refresh ETF close prices from Tencent (incremental).
  2. Mark the paper ledger to market at the latest close.
  3. Regenerate the dashboard JSON (artifacts/etf-rotation-dashboard-data.json).

Run manually, or on a schedule:
    python -m regime_expert.etf_rotation.daily_update
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd

from . import (
    NAMES,
    RotationConfig,
    generate_rotation_signals,
    load_panel,
)
from .trading import SimLedger
from .update_data import build_panel

PANEL = "data/derived/etf-rotation/all_etf_panel.parquet"
LEDGER = "data/derived/etf-rotation/sim-ledger-v4.jsonl"
DASH_JSON = "artifacts/etf-rotation-dashboard-data.json"
NAMES.update(
    {
        "510300": "沪深300ETF", "510500": "中证500ETF", "159915": "创业板ETF",
        "512010": "医药ETF", "512690": "酒ETF", "512480": "半导体ETF",
        "588000": "科创50ETF", "512880": "证券ETF", "515790": "光伏ETF",
        "512170": "医疗ETF", "510050": "上证50ETF", "159949": "创业板50ETF",
        "515880": "通信ETF", "512660": "军工ETF", "512400": "有色ETF",
        "515030": "新能源车ETF", "512800": "银行ETF", "515220": "煤炭ETF",
    }
)


def run_update(start: str = "2015-01-01", end: str | None = None) -> dict:
    if end is None:
        end = pd.Timestamp.now(tz="Asia/Shanghai").strftime("%Y-%m-%d")

    print(f"[1/4] refreshing ETF data ({start}..{end}) ...")
    panel = build_panel(start, end)
    Path(PANEL).parent.mkdir(parents=True, exist_ok=True)
    panel.to_parquet(PANEL)
    print(f"      panel: {len(panel)} rows x {len(panel.columns)}")

    print("[2/4] marking ledger to market ...")
    ledger = SimLedger.from_file(LEDGER)
    ff = panel.ffill()
    latest = ff.index[-1]
    prices = {c: float(px) for c, px in ff.loc[latest].items() if pd.notna(px)}
    ledger.mark_to_market(str(latest.date()), prices)
    equity = ledger.equity(prices)
    print(f"      {latest.date()}: equity={equity:,.2f} ret={equity/ledger.initial_cash-1:+.2%}")

    print("[3/4] regenerating dashboard data ...")
    cfg = RotationConfig(
        momentum_months=3, top_k=2, min_date="2023-01-01", ma_filter_months=10,
        vol_regime=True, vol_thr_half=1.15, vol_thr_zero=1.3,
        vol_scale_full=0.5, vol_scale_half=0.25, vol_scale_zero=0.0,
    )
    signals = generate_rotation_signals(panel, cfg)
    signal_date = signals.index[-1]
    targets = {c: float(w) for c, w in signals.iloc[-1].items() if w > 0}
    curve = ledger.equity_curve()
    curve_points = [
        {"date": str(d.date()), "equity": float(row["equity"])}
        for d, row in curve.iterrows()
    ]
    data = {
        "signal_date": str(signal_date.date()),
        "targets": {k: {"name": NAMES.get(k, k), "weight": v} for k, v in targets.items()},
        "prices": {k: {"name": NAMES.get(k, k), "price": prices.get(k)} for k in targets},
        "equity": round(equity, 2),
        "initial_cash": ledger.initial_cash,
        "total_return": round(equity / ledger.initial_cash - 1, 4),
        "cash": round(ledger.cash, 2),
        "positions": {
            k: {
                "name": NAMES.get(k, k),
                "units": round(v, 0),
                "value": round(v * prices.get(k, 0), 2),
            }
            for k, v in ledger.base_qty.items()
        },
        "curve": curve_points,
    }
    Path(DASH_JSON).parent.mkdir(parents=True, exist_ok=True)
    with open(DASH_JSON, "w") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)

    # Render the self-contained dashboard HTML.
    from .render_dashboard import render_dashboard

    render_dashboard(DASH_JSON, "artifacts/etf-rotation-dashboard.html")

    print("[4/4] done.")
    return {"date": str(latest.date()), "equity": equity, "total_return": data["total_return"]}


def main() -> None:
    result = run_update()
    print(f"Update complete: {result['date']} equity={result['equity']:,.2f}")


if __name__ == "__main__":
    main()
