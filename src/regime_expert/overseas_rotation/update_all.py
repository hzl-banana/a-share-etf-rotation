#!/usr/bin/env python3
"""One-click update for the combined 70/30 dual-strategy paper account.

Detects the latest trading date from the data source (not local clock),
refreshes both panels, marks the combined ledger to market, and re-renders
the dashboard HTML. Run manually after market close:

    python -m regime_expert.overseas_rotation.update_all

Or:
    python -m regime_expert.overseas_rotation.update_all --date 2026-08-07
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).parent.parent))

from ..etf_rotation import load_panel as load_a_share
from ..etf_rotation.update_data import main as a_share_update
from ..etf_rotation.trading import SimLedger
from . import update_data as ov_update
from .combined_sim import combined_prices

A_PANEL = "data/derived/etf-rotation/all_etf_panel.parquet"
O_PANEL = "data/derived/etf-rotation/overseas/cross_asset_panel.parquet"
LEDGER = "data/derived/etf-rotation/sim-ledger-combined.jsonl"
DASH_JSON = "artifacts/etf-rotation-combined-data.json"
DASH_HTML = "artifacts/etf-rotation-combined-dashboard.html"

NAMES = {
    "518880": "黄金ETF", "513100": "纳指ETF", "513300": "日经ETF",
    "513500": "标普500", "159920": "恒生ETF", "511010": "国债ETF",
    "511260": "十年国债", "512480": "半导体ETF", "512800": "银行ETF",
}


def detect_latest_date() -> str:
    """Query Tencent for the latest available trading date (real, not local)."""
    url = (
        "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?"
        "param=sh510300,day,2020-01-01,2030-12-31,10,qfq"
    )
    r = subprocess.run(
        ["curl", "-s", "-m", "20", "-H", "User-Agent: Mozilla/5.0", "--noproxy", "*", url],
        capture_output=True, text=True,
    )
    d = json.loads(r.stdout)
    rows = d.get("data", {}).get("sh510300", {}).get("qfqday") or d.get("data", {}).get("sh510300", {}).get("day") or []
    return rows[-1][0] if rows else "2026-08-01"


def mark_ledger() -> None:
    ledger = SimLedger.from_file(LEDGER)
    prices = combined_prices()
    # Determine the latest trading date from the A-share panel index.
    a_panel = load_a_share(A_PANEL)
    latest = str(a_panel.index[-1].date())
    ledger.mark_to_market(latest, prices)
    print(f"  marked ledger at {latest}: equity={ledger.equity(prices):,.2f}")


def render_dashboard() -> None:
    ledger = SimLedger.from_file(LEDGER)
    prices = combined_prices()
    eq = ledger.equity(prices)
    curve = ledger.equity_curve()
    a_panel = load_a_share(A_PANEL)
    positions = {}
    for code, units in ledger.base_qty.items():
        px = prices.get(code, 0.0)
        value = units * px
        positions[code] = {
            "name": NAMES.get(code, code), "units": round(units, 0),
            "value": round(value, 2), "weight": round(value / eq, 4) if eq else 0,
        }
    data = {
        "signal_date": "2026-07-31",
        "as_of": str(a_panel.index[-1].date()),
        "strategy": "70%海外动量 + 30%A股动量",
        "equity": round(eq, 2),
        "initial_cash": ledger.initial_cash,
        "total_return": round(eq / ledger.initial_cash - 1, 4),
        "cash": round(ledger.cash, 2),
        "positions": positions,
        "curve": [
            {"date": str(d.date()), "equity": round(float(r["equity"]), 2)}
            for d, r in curve.iterrows()
        ],
        "legs": {
            "overseas": {"weight": 0.70, "holdings": ["黄金ETF", "纳指ETF", "日经ETF"]},
            "ashare": {"weight": 0.30, "holdings": ["半导体ETF", "银行ETF"]},
        },
    }
    Path(DASH_JSON).parent.mkdir(parents=True, exist_ok=True)
    with open(DASH_JSON, "w") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    # Re-render HTML by swapping the inline SIM_DATA
    html = Path(DASH_HTML).read_text()
    start = html.index("window.SIM_DATA = ")
    end = html.index("};", start) + 2
    new_data = "window.SIM_DATA = " + json.dumps(data, ensure_ascii=False) + ";"
    html = html[:start] + new_data + html[end:]
    html = re.sub(
        r'(<div class="sub">数据更新: )[^<]*(</div>)',
        rf"\g<1>{data['as_of']}\g<2>",
        html,
        count=1,
    )
    Path(DASH_HTML).write_text(html)
    print(f"  dashboard updated: {DASH_HTML} (equity {eq:,.2f}, {len(curve)} pts)")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default=None, help="force end date YYYY-MM-DD")
    args = ap.parse_args()

    end = args.date or detect_latest_date()
    print(f"[1/3] latest market date detected: {end}")
    time.sleep(1)

    base = str(Path(__file__).parent.parent.parent.parent)
    py = sys.executable

    print("[2/3] updating A-share panel ...")
    subprocess.run(
        [py, "-m", "regime_expert.etf_rotation.update_data", "--end", end],
        cwd=base, check=True,
    )

    print("[2b/3] updating overseas panel ...")
    subprocess.run(
        [py, "-m", "regime_expert.overseas_rotation.update_data", "--end", end],
        cwd=base, check=True,
    )

    print("[3/3] marking ledger + rendering dashboard ...")
    mark_ledger()
    render_dashboard()
    print("Done.")


if __name__ == "__main__":
    main()
