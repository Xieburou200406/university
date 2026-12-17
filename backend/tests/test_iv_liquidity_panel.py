# -*- coding: utf-8 -*-
"""M10/T4：IV 监控页盘口评分纯函数与离线 AppTest。"""
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "backend"))

from vol.pricing.liquidity import score_liquidity_quotes


def test_scores_use_valid_quote_cross_section_and_keep_missing():
    quotes = {
        "A": {"bid": 0.1000, "ask": 0.1004, "volume": 100, "oi": 200},
        "B": {"bid": 0.1000, "ask": 0.2000, "volume": 50, "oi": 100},
        "C": None,
    }
    scores = score_liquidity_quotes(quotes)
    assert scores["A"] == 100       # 窄价差 + 量/持仓最高分位
    assert scores["B"] == 20        # 价差项 0；量/持仓各 0.5 分位 → 20
    assert scores["C"] is None      # 缺盘口不是 0 分，由面板显示“—”


def test_scores_empty_or_none_quotes_fail_soft():
    assert score_liquidity_quotes(None) == {}
    assert score_liquidity_quotes({}) == {}
    assert score_liquidity_quotes({"A": None}) == {"A": None}


def test_scores_ignore_missing_rows_when_ranking_valid_quotes():
    quotes = {
        "A": {"bid": 0.1, "ask": 0.1, "volume": 10, "oi": 10},
        "MISSING": None,
    }
    # 有效集合只有 A，量/持仓分位均为 1，而不是把缺失合约算进排名。
    assert score_liquidity_quotes(quotes) == {"A": 100, "MISSING": None}


def test_iv_monitor_app_smoke_has_liquidity_column_offline(monkeypatch):
    from streamlit.testing.v1 import AppTest
    import api.services as services

    # 显式点击也模拟断网，确保测试本身绝不访问外网。
    monkeypatch.setattr(services, "fetch_live_quotes", lambda codes: {})
    at = AppTest.from_file(ROOT / "app.py", default_timeout=120).run(timeout=120)
    assert not at.exception, [str(item.value) for item in at.exception]

    def _liquidity_frame(app_test):
        for element in app_test.dataframe:
            value = element.value
            frame = value.data if isinstance(value, pd.io.formats.style.Styler) else value
            if isinstance(frame, pd.DataFrame) and "流动性" in frame.columns:
                return frame
        return None

    target = _liquidity_frame(at)
    assert target is not None, "IV 监控表未找到流动性列"
    # 默认不联网：所有评分均为空，Styler 负责显示“—”。
    assert target["流动性"].isna().all()
    assert list(target.columns).index("IV%") + 1 == list(target.columns).index("流动性")

    at.button(key="tb1_load_liquidity").click().run(timeout=120)
    assert not at.exception, [str(item.value) for item in at.exception]
    target = _liquidity_frame(at)
    assert target is not None and target["流动性"].isna().all(), "断网后应以空值显示“—”，不能伪造 0 分"
