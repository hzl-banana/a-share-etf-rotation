"""Overseas / cross-asset momentum rotation strategy.

Rotates across overseas and defensive ETFs (Nasdaq, S&P500, Nikkei, Hang Seng,
Gold, Treasury bonds) using long-horizon momentum. This is an independent
second leg that is lowly correlated with the A-share sector rotation.

Key config (validated 2026-08-05):
  - momentum_months: 12 (long-horizon momentum is most stable overseas)
  - top_k: 3 (more diversified than 2, slightly lower vol)
  - monthly rebalance

Data panel: data/derived/etf-rotation/overseas/cross_asset_panel.parquet
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd

OVERSEAS_UNIVERSE = {
    "513100": "纳指ETF",
    "513500": "标普500",
    "513300": "日经ETF",
    "159920": "恒生ETF",
    "518880": "黄金ETF",
    "511010": "国债ETF",
    "511260": "十年国债",
    "511380": "可转债ETF",
}

PANEL_DEFAULT = "data/derived/etf-rotation/overseas/cross_asset_panel.parquet"


@dataclass
class OverseasConfig:
    momentum_months: int = 12
    top_k: int = 3
    min_date: str = "2017-01-01"
    cost_per_rebalance: float = 0.001
    universe: dict[str, str] = field(default_factory=lambda: dict(OVERSEAS_UNIVERSE))
    # Only these assets participate (exclude A-share style ETFs).
    assets: list[str] = field(
        default_factory=lambda: ["513100", "513500", "513300", "159920", "518880", "511010", "511260"]
    )


def load_panel(path: str | Path = PANEL_DEFAULT) -> pd.DataFrame:
    df = pd.read_parquet(path)
    df.index = pd.to_datetime(df.index)
    return df.sort_index()


def compute_momentum(panel: pd.DataFrame, cfg: OverseasConfig) -> pd.DataFrame:
    month_end = panel.resample("ME").last()
    return month_end.pct_change(cfg.momentum_months)


def forward_monthly_returns(panel: pd.DataFrame) -> pd.DataFrame:
    month_end = panel.resample("ME").last()
    return month_end.pct_change(1).shift(-1)


def generate_signals(
    panel: pd.DataFrame,
    cfg: OverseasConfig,
) -> pd.DataFrame:
    """Return target weights per month (columns=asset codes)."""
    me = panel.resample("ME").last()
    mom = me.pct_change(cfg.momentum_months)
    last_completed = panel.index[-1].to_period("M").start_time
    rows: list[dict] = []
    for i in range(len(mom)):
        dt = mom.index[i]
        if str(dt) < cfg.min_date:
            continue
        if dt >= last_completed:
            continue
        m = mom.iloc[i].dropna()
        m = m[m.index.isin(cfg.assets)]
        if len(m) < cfg.top_k + 1:
            continue
        picks = m.nlargest(cfg.top_k).index
        row = {c: 0.0 for c in panel.columns}
        for c in picks:
            row[c] = 1.0 / cfg.top_k
        row["date"] = dt
        rows.append(row)
    return pd.DataFrame(rows).set_index("date")


def backtest(
    panel: pd.DataFrame,
    signals: pd.DataFrame,
    cost_per_rebalance: float = 0.001,
) -> pd.DataFrame:
    fwd = forward_monthly_returns(panel)
    prev_weights = None
    records = []
    for dt in signals.index:
        if dt not in fwd.index:
            continue
        w = signals.loc[dt]
        r = fwd.loc[dt]
        if prev_weights is not None:
            turnover = (w - prev_weights).abs().sum()
        else:
            turnover = w.abs().sum()
        cost = turnover * cost_per_rebalance
        port_ret = float((w * r).sum())
        records.append(
            {
                "date": dt,
                "gross_return": port_ret,
                "cost": cost,
                "net_return": port_ret - cost,
                "turnover": turnover,
                "n_positions": int((w > 0).sum()),
            }
        )
        prev_weights = w
    out = pd.DataFrame(records).set_index("date")
    out["equity"] = (1 + out["net_return"]).cumprod()
    return out


def evaluate(results: pd.DataFrame) -> dict:
    net = results["net_return"]
    if len(net) == 0:
        return {}
    cum = (1 + net).prod() - 1
    n = len(net)
    ann = (1 + cum) ** (12 / n) - 1
    vol = net.std() * np.sqrt(12)
    sharpe = ann / vol if vol > 0 else 0.0
    eq = results["equity"]
    mdd = float((eq / eq.cummax() - 1).min())
    yearly = {}
    for yr, g in net.groupby(net.index.year):
        yearly[str(yr)] = float((1 + g).prod() - 1)
    return {
        "months": int(n),
        "net_cum": float(cum),
        "annualized": float(ann),
        "sharpe": float(sharpe),
        "max_drawdown": mdd,
        "avg_positions": float(results["n_positions"].mean()),
        "win_rate": float((net > 0).mean()),
        "yearly": yearly,
    }


def latest_target(panel: pd.DataFrame, cfg: OverseasConfig) -> pd.DataFrame:
    signals = generate_signals(panel, cfg)
    if signals.empty:
        return pd.DataFrame()
    latest = signals.iloc[-1]
    weights = latest[latest > 0]
    return pd.DataFrame(
        {
            "code": weights.index,
            "name": [cfg.universe.get(c, c) for c in weights.index],
            "weight": weights.values,
        }
    )
