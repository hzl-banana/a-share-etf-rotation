from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from regime_expert.etf_rotation import DEFAULT_UNIVERSE
from regime_expert.etf_rotation.stable_v3 import (
    DEFAULT_CONFIG_PATH,
    actual_month_end_base_targets,
    backtest_stable_v3,
    bounded_inverse_volatility_weights,
    generate_stable_v3_targets,
    latest_stable_v3_target,
    load_stable_v3_config,
    stable_v2_volatility_bands,
)

ROOT = Path(__file__).resolve().parents[1]


def _prices(periods: int = 600) -> pd.DataFrame:
    dates = pd.bdate_range("2019-01-01", periods=periods)
    x = np.arange(periods, dtype=float)
    return pd.DataFrame(
        {
            code: 100.0
            * np.exp((0.0001 + j * 0.00001) * x + 0.02 * np.sin(x / (17.0 + j) + j))
            for j, code in enumerate(DEFAULT_UNIVERSE)
        },
        index=dates,
    )


def test_v3_config_preserves_every_stable_v2_parameter() -> None:
    v2 = json.loads((ROOT / "configs/etf-rotation/stable-v2.json").read_text())
    v3 = json.loads(DEFAULT_CONFIG_PATH.read_text())
    config = load_stable_v3_config()
    assert v3["base_parameters"] == v2["parameters"]
    assert config.inverse_volatility_lookback == 63
    assert config.inverse_volatility_min_observations == 40
    assert config.minimum_relative_weight == 0.35
    assert config.maximum_relative_weight == 0.65
    assert config.cost_per_turnover == 0.001
    assert v3["status"] == "research_candidate_frozen_not_promoted"
    assert v3["next_time_external_forward"]["production_promotion_allowed"] is False


def test_inverse_volatility_weights_obey_bounds_and_fallback() -> None:
    high_first = bounded_inverse_volatility_weights(pd.Series([0.10, 0.20], index=["A", "B"]))
    assert high_first.to_dict() == pytest.approx({"A": 0.65, "B": 0.35})
    low_first = bounded_inverse_volatility_weights(pd.Series([0.20, 0.10], index=["A", "B"]))
    assert low_first.to_dict() == pytest.approx({"A": 0.35, "B": 0.65})
    for values in ([np.nan, 0.15], [0.0, 0.15], [np.inf, 0.15]):
        weights = bounded_inverse_volatility_weights(pd.Series(values, index=["A", "B"]))
        assert weights.tolist() == pytest.approx([0.5, 0.5])


def test_targets_preserve_stable_risk_exposure_and_weight_bounds() -> None:
    config = load_stable_v3_config()
    panel = _prices()
    targets = generate_stable_v3_targets(panel, config, "2020-02-01", "2020-10-15")
    base = actual_month_end_base_targets(panel, config.rotation, "2020-02-01")
    base = base.loc[base.index <= pd.Timestamp("2020-10-15")]
    bands = stable_v2_volatility_bands(panel, config.rotation)
    risked = base.mul(bands.loc[base.index, "scale"], axis=0)
    np.testing.assert_allclose(targets.sum(axis=1), risked.sum(axis=1), rtol=0, atol=1e-12)
    two_holding_rows = 0
    for _, row in targets.iterrows():
        held = row[row > 0]
        if len(held) == 2:
            two_holding_rows += 1
            relative = held / held.sum()
            assert relative.min() >= 0.35 - 1e-12
            assert relative.max() <= 0.65 + 1e-12
    assert two_holding_rows > 0


def test_future_price_changes_cannot_change_historical_targets() -> None:
    config = load_stable_v3_config()
    panel = _prices()
    cutoff = panel.index[450]
    start = "2020-02-01"
    end = str(cutoff.date())
    original = generate_stable_v3_targets(panel, config, start, end)
    changed = panel.copy()
    multiplier = 2.0 + np.arange(len(panel.columns), dtype=float) / 10.0
    changed.loc[changed.index > cutoff] = (
        changed.loc[changed.index > cutoff].to_numpy() * multiplier
    )
    perturbed = generate_stable_v3_targets(changed, config, start, end)
    pd.testing.assert_frame_equal(original, perturbed, check_exact=True)


def test_signal_executes_at_next_actual_close_not_signal_close() -> None:
    sessions = pd.DatetimeIndex(
        ["2024-01-30", "2024-01-31", "2024-02-01", "2024-02-02", "2024-02-05"]
    )
    panel = pd.DataFrame(100.0, index=sessions, columns=list(DEFAULT_UNIVERSE))
    panel["510300"] = [100.0, 100.0, 110.0, 121.0, 121.0]
    targets = pd.DataFrame(
        0.0, index=pd.DatetimeIndex(["2024-01-31"]), columns=list(DEFAULT_UNIVERSE)
    )
    targets.loc[:, "510300"] = 1.0
    result = backtest_stable_v3(panel, targets, 0.001)
    assert result.index[0] == pd.Timestamp("2024-02-01")
    assert result.iloc[0]["gross_return"] == pytest.approx(0.0)
    assert result.iloc[0]["net_return"] == pytest.approx(-0.001)
    assert result.iloc[0]["turnover"] == pytest.approx(1.0)
    assert result.iloc[0]["cost"] == pytest.approx(0.001)
    # The 100 -> 110 signal-day move is not earned; 110 -> 121 is.
    assert result.iloc[1]["gross_return"] == pytest.approx(0.10)


def test_latest_target_respects_as_of() -> None:
    config = load_stable_v3_config()
    panel = _prices()
    as_of = "2020-08-15"
    signal_date, target = latest_stable_v3_target(panel, config, "2020-02-01", as_of)
    assert signal_date <= pd.Timestamp(as_of)
    assert set(target.columns) == {"code", "name", "weight"}
    assert (target["weight"] > 0).all()
    assert target["weight"].sum() <= 1.0 + 1e-12
