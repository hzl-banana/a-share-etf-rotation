"""Stable-v3: stable-v2 signals with bounded inverse-volatility sizing.

The Top-2 ETF selection, 10-month MA filter and stable-v2 volatility-band rules
are unchanged. The band is evaluated at each actual month-end session; the two
selected ETFs then receive 63-session inverse-volatility weights bounded to
35%--65%, while gross exposure from that aligned base is preserved. Signals
execute at the next actual session close with turnover cost 0.001.

This module is self-contained under ``regime_expert.etf_rotation`` and does not
require research artifacts. Stable-v3 remains a frozen research candidate until
its preregistered forward evaluation completes; it does not replace stable-v2.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from regime_expert.etf_rotation import (
    DEFAULT_UNIVERSE,
    RotationConfig,
    generate_rotation_signals,
)

DEFAULT_CONFIG_PATH = (
    Path(__file__).resolve().parents[3] / "configs/etf-rotation/stable-v3.json"
)
A_SHARE_COLUMNS = tuple(DEFAULT_UNIVERSE)


@dataclass(frozen=True)
class StableV3Config:
    """Frozen stable-v3 parameters, separate from the immutable v2 config."""

    rotation: RotationConfig
    inverse_volatility_lookback: int = 63
    inverse_volatility_min_observations: int = 40
    minimum_relative_weight: float = 0.35
    maximum_relative_weight: float = 0.65
    cost_per_turnover: float = 0.001

    def __post_init__(self) -> None:
        if self.rotation.top_k != 2:
            raise ValueError("stable-v3 requires exactly two momentum holdings")
        if self.inverse_volatility_lookback < 2:
            raise ValueError("inverse-volatility lookback must be at least two")
        if not 1 <= self.inverse_volatility_min_observations <= self.inverse_volatility_lookback:
            raise ValueError("invalid inverse-volatility minimum observations")
        if not 0.0 < self.minimum_relative_weight <= 0.5:
            raise ValueError("minimum relative weight must be in (0, 0.5]")
        if not 0.5 <= self.maximum_relative_weight < 1.0:
            raise ValueError("maximum relative weight must be in [0.5, 1)")
        if self.minimum_relative_weight > self.maximum_relative_weight:
            raise ValueError("inverse-volatility weight bounds are inverted")
        if self.cost_per_turnover != self.rotation.cost_per_rebalance:
            raise ValueError("stable-v3 execution and rotation costs differ")
        if self.cost_per_turnover < 0:
            raise ValueError("turnover cost cannot be negative")


def load_stable_v3_config(path: str | Path = DEFAULT_CONFIG_PATH) -> StableV3Config:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    if payload.get("schema_version") != "etf-rotation-stable-v3":
        raise ValueError("unsupported stable-v3 configuration schema")
    rotation = RotationConfig(**payload["base_parameters"])
    sizing = payload["inverse_volatility"]
    return StableV3Config(
        rotation=rotation,
        inverse_volatility_lookback=int(sizing["lookback_sessions"]),
        inverse_volatility_min_observations=int(sizing["min_observations"]),
        minimum_relative_weight=float(sizing["minimum_relative_weight"]),
        maximum_relative_weight=float(sizing["maximum_relative_weight"]),
        cost_per_turnover=float(payload["execution"]["cost_per_turnover"]),
    )


def _validate_panel(panel: pd.DataFrame) -> pd.DataFrame:
    numeric = panel.copy().sort_index().astype(float)
    numeric.index = pd.to_datetime(numeric.index)
    if numeric.empty or numeric.index.has_duplicates or not numeric.index.is_monotonic_increasing:
        raise ValueError("panel sessions must be non-empty, unique and ordered")
    if numeric.columns.has_duplicates:
        raise ValueError("panel ETF columns must be unique")
    missing = sorted(set(A_SHARE_COLUMNS) - set(numeric.columns))
    if missing:
        raise ValueError(f"stable-v3 panel is missing A-share ETFs: {missing}")
    if np.isinf(numeric.to_numpy()).any() or (numeric.dropna() <= 0).any().any():
        raise ValueError("panel prices must be positive and finite")
    return numeric


def stable_v2_volatility_bands(
    panel: pd.DataFrame, rotation: RotationConfig
) -> pd.DataFrame:
    """Compute unchanged stable-v2 bands on observed A-share sessions."""
    a_share = panel.loc[:, list(A_SHARE_COLUMNS)]
    returns = a_share.pct_change(fill_method=None)
    equal_weight_return = returns.mean(axis=1)
    short_vol = equal_weight_return.rolling(rotation.vol_window).std()
    long_vol = equal_weight_return.rolling(rotation.vol_long_window).std()
    ratio = short_vol / long_vol
    scale = pd.Series(1.0, index=panel.index, dtype=float)
    scale[ratio > rotation.vol_thr_zero] = rotation.vol_scale_zero
    scale[(ratio > rotation.vol_thr_half) & (ratio <= rotation.vol_thr_zero)] = (
        rotation.vol_scale_half
    )
    scale[(ratio > rotation.vol_thr_full) & (ratio <= rotation.vol_thr_half)] = (
        rotation.vol_scale_full
    )
    return pd.DataFrame({"ratio": ratio, "scale": scale})


def actual_month_end_base_targets(
    panel: pd.DataFrame, rotation: RotationConfig, start: str
) -> pd.DataFrame:
    """Map unscaled stable-v2 signals to actual month-end trading sessions."""
    raw_rotation = replace(
        rotation,
        min_date=start,
        top_k=2,
        vol_regime=False,
    )
    a_share = panel.loc[:, list(A_SHARE_COLUMNS)]
    signals = generate_rotation_signals(a_share, raw_rotation)
    rows: list[dict[str, Any]] = []
    for calendar_end, weights in signals.iterrows():
        sessions = panel.index[panel.index.to_period("M") == calendar_end.to_period("M")]
        if len(sessions):
            aligned = weights.reindex(panel.columns).fillna(0.0)
            rows.append({"date": sessions.max(), **aligned.to_dict()})
    if not rows:
        return pd.DataFrame(columns=panel.columns, dtype=float)
    targets = pd.DataFrame(rows).set_index("date").sort_index()
    if targets.index.has_duplicates:
        raise ValueError("multiple monthly signals mapped to one trading session")
    return targets


def bounded_inverse_volatility_weights(
    volatility: pd.Series,
    minimum: float = 0.35,
    maximum: float = 0.65,
) -> pd.Series:
    """Two-asset inverse-volatility weights with symmetric hard bounds."""
    if len(volatility) != 2:
        raise ValueError("bounded Top-2 weighting requires exactly two assets")
    values = volatility.astype(float)
    if not np.isfinite(values.to_numpy()).all() or (values <= 0).any():
        return pd.Series(0.5, index=values.index)
    raw = (1.0 / values).div((1.0 / values).sum())
    first = float(np.clip(raw.iloc[0], minimum, maximum))
    return pd.Series([first, 1.0 - first], index=values.index)


def generate_stable_v3_targets(
    panel: pd.DataFrame,
    config: StableV3Config,
    start: str = "2017-01-01",
    end: str | None = None,
) -> pd.DataFrame:
    """Generate frozen v3 target weights using only information at each close."""
    panel = _validate_panel(panel)
    base = actual_month_end_base_targets(panel, config.rotation, start)
    if end is not None:
        base = base.loc[base.index <= pd.Timestamp(end)]
    if base.empty:
        return pd.DataFrame(columns=panel.columns, dtype=float)
    bands = stable_v2_volatility_bands(panel, config.rotation)
    risked = base.mul(bands.loc[base.index, "scale"], axis=0)
    returns = panel.pct_change(fill_method=None)
    rolling_volatility = returns.rolling(
        config.inverse_volatility_lookback,
        min_periods=config.inverse_volatility_min_observations,
    ).std()

    rows: list[dict[str, Any]] = []
    for dt, original in risked.iterrows():
        target = original.copy()
        picks = original[original > 0].index.tolist()
        if len(picks) == 2:
            volatility = rolling_volatility.loc[dt, picks]
            weights = bounded_inverse_volatility_weights(
                volatility,
                config.minimum_relative_weight,
                config.maximum_relative_weight,
            )
            target = pd.Series(0.0, index=original.index)
            target.loc[weights.index] = weights * float(original.sum())
        rows.append({"date": dt, **target.to_dict()})
    targets = pd.DataFrame(rows).set_index("date").sort_index()
    if targets.isna().any().any() or (targets < -1e-12).any().any():
        raise ValueError("stable-v3 generated invalid target weights")
    if (targets.sum(axis=1) > 1.0 + 1e-9).any():
        raise ValueError("stable-v3 target exposure exceeds one")
    return targets


def latest_stable_v3_target(
    panel: pd.DataFrame,
    config: StableV3Config,
    start: str = "2017-01-01",
    as_of: str | None = None,
) -> tuple[pd.Timestamp, pd.DataFrame]:
    """Return the latest signal date and non-zero target weights."""
    targets = generate_stable_v3_targets(panel, config, start=start, end=as_of)
    if targets.empty:
        return pd.NaT, pd.DataFrame(columns=["code", "name", "weight"])
    signal_date = targets.index[-1]
    weights = targets.iloc[-1]
    weights = weights[weights > 0]
    output = pd.DataFrame(
        {
            "code": weights.index,
            "name": [config.rotation.universe.get(code, code) for code in weights.index],
            "weight": weights.values,
        }
    )
    return signal_date, output


def backtest_stable_v3(
    panel: pd.DataFrame,
    targets: pd.DataFrame,
    cost_per_turnover: float = 0.001,
    end: str | None = None,
) -> pd.DataFrame:
    """Execute targets at the next actual close with drifting weights and costs."""
    columns = [
        "gross_return",
        "net_return",
        "cost",
        "turnover",
        "blocked_turnover",
        "pending_execution",
        "exposure",
        "n_positions",
        "equity",
    ]
    if targets.empty:
        return pd.DataFrame(columns=columns)
    panel = _validate_panel(panel)
    sessions = panel.index
    execution: dict[pd.Timestamp, pd.Series] = {}
    for dt, target in targets.iterrows():
        position = int(sessions.searchsorted(dt, side="right"))
        if position < len(sessions):
            execution[sessions[position]] = target
    if not execution:
        return pd.DataFrame(columns=columns)
    start_position = sessions.get_loc(min(execution))
    end_ts = pd.Timestamp(end) if end is not None else sessions[-1]
    valuation = panel.ffill()
    returns = valuation.pct_change(fill_method=None)
    previous = pd.Series(0.0, index=panel.columns)
    pending: pd.Series | None = None
    cash = 1.0
    equity = 1.0
    records: list[dict[str, Any]] = []
    for dt in sessions[start_position:]:
        if dt > end_ts:
            break
        asset_returns = returns.loc[dt]
        held = previous > 0
        if asset_returns.loc[held].isna().any():
            missing = asset_returns.loc[held][asset_returns.loc[held].isna()].index.tolist()
            raise ValueError(f"held asset has no valuation history on {dt.date()}: {missing}")
        asset_returns = asset_returns.fillna(0.0)
        gross_return = float(previous @ asset_returns)
        if 1.0 + gross_return <= 0:
            raise ValueError("portfolio lost more than 100%")
        gross_equity = equity * (1.0 + gross_return)
        drifted = previous * (1.0 + asset_returns) / (1.0 + gross_return)
        drifted_cash = cash / (1.0 + gross_return)
        turnover = 0.0
        blocked_turnover = 0.0
        cost = 0.0
        has_instruction = dt in execution or pending is not None
        if has_instruction:
            target = execution[dt] if dt in execution else pending
            target = target.reindex(panel.columns).fillna(0.0)
            if (target < -1e-12).any() or target.sum() > 1.0 + 1e-9:
                raise ValueError(f"invalid long-only target on {dt.date()}")
            tradable = panel.loc[dt].notna()
            executed = drifted.copy()
            executed.loc[tradable] = target.loc[tradable]
            turnover = float((executed - drifted).abs().sum())
            blocked_turnover = float(
                (target.loc[~tradable] - drifted.loc[~tradable]).abs().sum()
            )
            cost = turnover * cost_per_turnover
            equity = gross_equity * (1.0 - cost)
            previous = executed
            cash = drifted_cash - float((executed - drifted).sum())
            pending = target.copy() if blocked_turnover > 1e-12 else None
        else:
            equity = gross_equity
            previous = drifted
            cash = drifted_cash
        records.append(
            {
                "date": dt,
                "gross_return": gross_return,
                "net_return": equity / records[-1]["equity"] - 1 if records else equity - 1.0,
                "cost": cost,
                "turnover": turnover,
                "blocked_turnover": blocked_turnover,
                "pending_execution": pending is not None,
                "exposure": float(previous.sum()),
                "n_positions": int((previous > 1e-12).sum()),
                "equity": equity,
            }
        )
    return pd.DataFrame(records, columns=["date", *columns]).set_index("date")


def evaluate_stable_v3(results: pd.DataFrame) -> dict[str, Any]:
    """Daily after-cost metrics using the frozen research definitions."""
    if results.empty:
        return {"days": 0}
    net = results["net_return"].astype(float)
    cumulative = float((1.0 + net).prod() - 1.0)
    annualized = (
        float((1.0 + cumulative) ** (252.0 / len(net)) - 1.0)
        if cumulative > -1
        else -1.0
    )
    volatility = float(net.std(ddof=1) * np.sqrt(252))
    sharpe = (
        float(net.mean() / net.std(ddof=1) * np.sqrt(252))
        if net.std(ddof=1) > 0
        else 0.0
    )
    equity = (1.0 + net).cumprod()
    equity_with_initial = pd.concat(
        [pd.Series([1.0]), equity.reset_index(drop=True)], ignore_index=True
    )
    drawdown = equity_with_initial / equity_with_initial.cummax() - 1.0
    yearly = {}
    for year, group in net.groupby(net.index.year):
        yearly[str(year)] = float((1.0 + group).prod() - 1.0)
    return {
        "days": int(len(net)),
        "net_cum": cumulative,
        "annualized": annualized,
        "annualized_volatility": volatility,
        "sharpe": sharpe,
        "max_drawdown": float(drawdown.min()),
        "calmar": float(annualized / abs(drawdown.min())) if drawdown.min() < 0 else 0.0,
        "annualized_turnover": float(results["turnover"].sum() * 252 / len(net)),
        "total_cost_fraction": float(results["cost"].sum()),
        "average_exposure": float(results["exposure"].mean()),
        "average_positions": float(results["n_positions"].mean()),
        "yearly": yearly,
    }
