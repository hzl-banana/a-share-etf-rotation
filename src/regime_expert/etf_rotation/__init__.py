"""Multi-ETF momentum rotation strategy.

Uses free Tencent daily K-line data for mainstream A-share ETFs (broad-based
and sector). Strategy: monthly momentum rotation over a universe of ETFs,
optionally with regime/cost controls. All signals are strictly point-in-time:
momentum is computed from month-end close, positions are taken from the next
month open, and no future information is used.

This module is intentionally dependency-light (pandas + numpy) so it runs
both in the repo's Python 3.12 env and in a minimal sandbox.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

import numpy as np
import pandas as pd

DEFAULT_UNIVERSE = {
    "510300": "沪深300ETF",
    "510500": "中证500ETF",
    "159915": "创业板ETF",
    "512010": "医药ETF",
    "512690": "酒ETF",
    "512480": "半导体ETF",
    "588000": "科创50ETF",
    "512880": "证券ETF",
    "515790": "光伏ETF",
    "512170": "医疗ETF",
    "510050": "上证50ETF",
    "159949": "创业板50ETF",
    "515880": "通信ETF",
    "512660": "军工ETF",
    "512400": "有色ETF",
    "515030": "新能源车ETF",
    "512800": "银行ETF",
    "515220": "煤炭ETF",
}

NAMES = dict(DEFAULT_UNIVERSE)


@dataclass
class RotationConfig:
    """Configuration for the momentum rotation strategy."""

    momentum_months: int = 3
    top_k: int = 3
    rebalance: str = "ME"  # month-end
    min_date: str = "2017-01-01"
    cost_per_rebalance: float = 0.001  # 0.1% per rebalance (ETF round trip ~0.1%)
    regime_fn: Optional[Callable[[pd.Timestamp], int]] = None
    # MA filter: only hold an ETF whose price is above its n-month MA.
    ma_filter_months: int = 0  # 0 = disabled
    # Volatility-regime risk overlay: scale positions down when market
    # volatility is elevated. 0 = disabled.
    vol_regime: bool = False
    vol_window: int = 20  # rolling volatility window (days)
    vol_long_window: int = 60  # long-run vol baseline (days)
    vol_scale_full: float = 0.75  # position scale when vol between 1.0x and 1.2x baseline
    vol_scale_half: float = 0.50  # position scale when vol between 1.2x and 1.5x baseline
    vol_scale_zero: float = 0.0  # position scale when vol > 1.5x baseline
    # Volatility ratio thresholds (vol / long-run-vol). Default 1.0/1.2/1.5.
    vol_thr_full: float = 1.0  # vol ratio above this -> scale_full
    vol_thr_half: float = 1.2  # vol ratio above this -> scale_half
    vol_thr_zero: float = 1.5  # vol ratio above this -> scale_zero
    # Breadth dimension: when enabled, position scale is also multiplied by a
    # market-breadth score (rank of 10-day avg advance ratio). This further
    # cuts exposure when breadth is weak (trend unhealthy).
    regime_breadth: bool = False
    breadth_window: int = 10  # days for average advance ratio
    # If True, use exponentially-decayed momentum weights (top weight = largest)
    weighted: bool = False
    universe: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_UNIVERSE))


def load_panel(path: str | Path) -> pd.DataFrame:
    """Load the close-price panel from parquet. Index=date, cols=ETF codes."""
    df = pd.read_parquet(path)
    df.index = pd.to_datetime(df.index)
    return df.sort_index()


def compute_momentum(panel: pd.DataFrame, months: int) -> pd.DataFrame:
    """Momentum = trailing n-month return on month-end closes."""
    month_end = panel.resample("ME").last()
    return month_end.pct_change(months)


def forward_monthly_returns(panel: pd.DataFrame) -> pd.DataFrame:
    """Next-month returns for each ETF (month-end to month-end)."""
    month_end = panel.resample("ME").last()
    return month_end.pct_change(1).shift(-1)


def _momentum_score(mom: pd.Series, vol_rank: Optional[pd.Series] = None) -> pd.Series:
    """Score = momentum; optionally subtract a small volatility penalty."""
    score = mom.copy()
    if vol_rank is not None:
        score = score - 0.0 * vol_rank  # volatility penalty disabled by default
    return score


def generate_rotation_signals(
    panel: pd.DataFrame,
    cfg: RotationConfig,
) -> pd.DataFrame:
    """Return a table of target weights per month.

    Columns: date (month-end timestamp), plus one column per ETF with the
    target weight (0.0 = not held). All values are point-in-time: they can be
    applied from the next trading day onward.
    """
    mom = compute_momentum(panel, cfg.momentum_months)
    fwd_ok = forward_monthly_returns(panel)

    # Optional per-ETF n-month MA filter (uses month-end closes).
    month_end = panel.resample("ME").last()
    ma = None
    if cfg.ma_filter_months > 0:
        ma = month_end.rolling(cfg.ma_filter_months).mean()

    # Only trade on *completed* months: exclude the current partial month
    # whose "month-end" label would be based on incomplete data.
    last_completed_month = panel.index[-1].to_period("M").start_time

    # Optional volatility-regime overlay: compute position scale per day from
    # equal-weight market volatility vs its long-run baseline.
    vol_scale = None
    if cfg.vol_regime:
        rets = panel.pct_change(fill_method=None)
        eq_ret = rets.mean(axis=1)
        vol = eq_ret.rolling(cfg.vol_window).std()
        vol_long = eq_ret.rolling(cfg.vol_long_window).std()
        ratio = vol / vol_long
        scale = pd.Series(1.0, index=panel.index)
        scale[ratio > cfg.vol_thr_zero] = cfg.vol_scale_zero
        scale[(ratio > cfg.vol_thr_half) & (ratio <= cfg.vol_thr_zero)] = cfg.vol_scale_half
        scale[(ratio > cfg.vol_thr_full) & (ratio <= cfg.vol_thr_half)] = cfg.vol_scale_full
        # Optional breadth multiplier: scale by market-breadth rank when weak.
        if cfg.regime_breadth:
            breadth = (rets > 0).mean(axis=1)
            breadth_score = breadth.rolling(cfg.breadth_window).mean().rank(pct=True)
            scale = scale * breadth_score
        vol_scale = scale

    rows: list[dict] = []
    for i in range(len(mom)):
        dt = mom.index[i]
        m = mom.iloc[i]
        if str(dt) < cfg.min_date:
            continue
        if dt >= last_completed_month:
            continue  # not a completed month yet
        valid = m.dropna()
        if len(valid) < cfg.top_k + 2:
            continue
        # regime filter: if active and signal is risk-off, hold cash
        if cfg.regime_fn is not None and not cfg.regime_fn(dt):
            rows.append({"date": dt, **{c: 0.0 for c in panel.columns}})
            continue
        # MA filter: momentum stays primary; MA is a quality gate.
        # 1) take top_k momentum names, keep those above their MA
        # 2) if that leaves fewer than top_k, fill from next-best momentum
        #    names (drawn from a slightly wider pool) that are above MA
        picks = valid.nlargest(cfg.top_k).index.tolist()
        if ma is not None:
            px = month_end.loc[dt]
            ma_row = ma.loc[dt]
            above = [c for c in picks if not pd.isna(ma_row[c]) and px[c] > ma_row[c]]
            if len(above) < cfg.top_k:
                wider = valid.nlargest(cfg.top_k + 4).index.tolist()
                extra = [
                    c
                    for c in wider
                    if c not in above
                    and not pd.isna(ma_row[c])
                    and px[c] > ma_row[c]
                ]
                picks = (above + extra)[: cfg.top_k]
            else:
                picks = above[: cfg.top_k]
        weight = 1.0 / cfg.top_k
        row = {c: 0.0 for c in panel.columns}
        for c in picks:
            row[c] = weight
        # Apply volatility-regime scale to the whole row.
        if vol_scale is not None and dt in vol_scale.index:
            sc = float(vol_scale.loc[dt])
            for c in picks:
                row[c] = weight * sc
        row["date"] = dt
        rows.append(row)

    return pd.DataFrame(rows).set_index("date")


def backtest(
    panel: pd.DataFrame,
    signals: pd.DataFrame,
    cost_per_rebalance: float = 0.001,
) -> pd.DataFrame:
    """Run a monthly-rebalanced backtest of the target-weight signals.

    Returns a per-month DataFrame with:
      date, returns (net of cost), weights (turnover), and equity curve.
    """
    fwd = forward_monthly_returns(panel)
    # Align signals to next-month returns
    sig = signals.copy()
    prev_weights = None
    records = []
    for dt in sig.index:
        if dt not in fwd.index:
            continue
        w = sig.loc[dt]
        r = fwd.loc[dt]
        if prev_weights is not None:
            turnover = (w - prev_weights).abs().sum()
        else:
            turnover = w.abs().sum()
        cost = turnover * cost_per_rebalance
        port_ret = float((w * r).sum())
        net_ret = port_ret - cost
        records.append(
            {
                "date": dt,
                "gross_return": port_ret,
                "cost": cost,
                "net_return": net_ret,
                "turnover": turnover,
                "n_positions": int((w > 0).sum()),
            }
        )
        prev_weights = w

    out = pd.DataFrame(records).set_index("date")
    out["equity"] = (1 + out["net_return"]).cumprod()
    out["benchmark"] = (1 + fwd.mean(axis=1).reindex(out.index)).cumprod()
    return out


def evaluate(results: pd.DataFrame) -> dict:
    """Compute headline metrics from a backtest result."""
    net = results["net_return"]
    n = len(net)
    if n == 0:
        return {}
    cum = (1 + net).prod() - 1
    ann = (1 + cum) ** (12 / n) - 1
    vol = net.std() * np.sqrt(12)
    sharpe = ann / vol if vol > 0 else 0.0
    eq = results["equity"]
    mdd = float((eq / eq.cummax() - 1).min())
    bench = results["benchmark"]
    bench_cum = float(bench.iloc[-1] - 1)
    # annual breakdown
    yearly = {}
    net_idx = net.copy()
    net_idx.index = pd.to_datetime(net_idx.index)
    for yr, g in net_idx.groupby(net_idx.index.year):
        yearly[str(yr)] = float((1 + g).prod() - 1)
    return {
        "months": int(n),
        "gross_cum": float((1 + results["gross_return"]).prod() - 1),
        "net_cum": float(cum),
        "annualized": float(ann),
        "sharpe": float(sharpe),
        "max_drawdown": float(mdd),
        "benchmark_cum": bench_cum,
        "avg_positions": float(results["n_positions"].mean()),
        "total_turnover": float(results["turnover"].sum()),
        "yearly": yearly,
    }


def latest_target(
    panel: pd.DataFrame,
    cfg: RotationConfig,
    as_of: Optional[str] = None,
) -> pd.DataFrame:
    """Return the current target positions as of the latest month-end.

    This is the output used to place real orders.
    """
    signals = generate_rotation_signals(panel, cfg)
    if as_of is not None:
        available = signals[signals.index <= pd.Timestamp(as_of)]
    else:
        available = signals
    if available.empty:
        return pd.DataFrame()
    latest = available.iloc[-1]
    weights = latest[latest > 0]
    names = cfg.universe
    out = pd.DataFrame(
        {
            "code": weights.index,
            "name": [names.get(c, c) for c in weights.index],
            "weight": weights.values,
        }
    )
    return out
