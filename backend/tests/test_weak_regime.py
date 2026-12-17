# -*- coding: utf-8 -*-
"""M10/T5 弱势归因纯函数：只用合成数据与注入状态，不联网。"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from analysis_weak_regime import (compare_tail_filter, direction_summary, monthly_attribution,
                                  period_summary, walk_forward_samples)
from m3_run import HORIZON, WINDOW
from m8_run import monthly_attribution as m8_monthly_attribution


def _panel(n=170):
    iv = np.array([0.10 + 0.002 * i for i in range(n)])
    return pd.DataFrame({
        "date": pd.bdate_range("2020-01-01", periods=n).strftime("%Y-%m-%d"),
        "spot": 3.0 + np.arange(n) * 0.001,
        "iv_near": iv, "iv_next": iv + 0.01,
        "skew25": np.linspace(-0.01, 0.01, n), "rvol20": 0.15,
    })


def test_walk_forward_samples_match_horizon_and_actual_direction():
    df = _panel()
    states = [0] * len(df)
    for i in range(WINDOW, len(df) - HORIZON):
        states[i] = 1
    samples = walk_forward_samples(df, ana=states)
    assert len(samples) == len(df) - HORIZON - WINDOW == 40
    first = samples.iloc[0]
    assert first.date == df.date.iloc[WINDOW]
    assert first.actual_iv_change == pytest.approx(
        df.iv_near.iloc[WINDOW + HORIZON] - df.iv_near.iloc[WINDOW])
    assert samples.hit.eq(1).all()             # IV 单调上升，+1 信号全部命中
    assert samples.iv_pct.between(0, 1).all()


def test_monthly_attribution_aggregates_samples_and_features():
    df = _panel()
    states = [0] * WINDOW + [1] * (len(df) - HORIZON - WINDOW) + [0] * HORIZON
    samples = walk_forward_samples(df, ana=states)
    monthly = monthly_attribution(df, ana=states)
    assert monthly.samples.sum() == len(samples)
    assert {"iv_pct", "vrp", "mom20", "ts_slope", "skew25", "mid_hit_rate",
            "flip_hit_rate", "small_sample"}.issubset(monthly.columns)
    assert monthly.hit_rate.eq(1.0).all()


def test_m8_read_only_wrapper_filters_year_without_changing_totals():
    df = _panel()
    states = [0] * WINDOW + [1] * (len(df) - HORIZON - WINDOW) + [0] * HORIZON
    full = m8_monthly_attribution(df, ana=states)
    selected = m8_monthly_attribution(df, year="2020", ana=states)
    assert full.samples.sum() == 40
    assert selected.samples.sum() == full[full.year == "2020"].samples.sum()
    assert selected.year.eq("2020").all()


def test_fixed_tail_filter_reports_coverage_and_rebased_naive():
    samples = pd.DataFrame({
        "year": ["2020"] * 4, "month": ["2020-01"] * 4,
        "iv_pct": [0.40, 0.60, 0.20, 0.80],
        "hit": [0, 0, 1, 1], "up": [1, 1, 1, 0],
    })
    out = compare_tail_filter(samples).iloc[0]
    assert out.original_n == 4 and out.filtered_n == 2
    assert out.original_hit == 0.5 and out.filtered_hit == 1.0
    assert out.coverage == 0.5 and out.delta_pp == 50.0
    assert out.original_naive == 0.75 and out.filtered_naive == 0.5


def test_direction_summary_exposes_long_bias_without_new_rule():
    samples = pd.DataFrame({
        "year": ["2019"] * 4, "month": ["2019-01"] * 4,
        "signal": [1, 1, 1, -1], "hit": [0, 0, 1, 1], "up": [0, 0, 1, 0],
    })
    out = direction_summary(samples, labels=("2019",)).set_index("signal")
    assert out.loc["LONG_VOL", "n"] == 3
    assert out.loc["LONG_VOL", "share"] == 0.75
    assert out.loc["LONG_VOL", "hit_rate"] == pytest.approx(1 / 3)
    assert out.loc["LONG_VOL", "errors"] == 2
    assert out.loc["SHORT_VOL", "hit_rate"] == 1.0


def test_period_summary_distinguishes_missing_slice_from_zero_score():
    samples = pd.DataFrame({
        "year": ["2019"] * 2, "month": ["2019-01"] * 2,
        "hit": [1, 0], "up": [1, 0], "iv_mid": [1, 0], "regime_flip": [0, 1],
    })
    out = period_summary(samples, labels=("2019", "2024-11")).set_index("period")
    assert out.loc["2019", "samples"] == 2
    assert out.loc["2019", "mid_hit"] == 1.0 and out.loc["2019", "tail_hit"] == 0.0
    assert out.loc["2024-11", "samples"] == 0
    assert np.isnan(out.loc["2024-11", "hit_rate"])
