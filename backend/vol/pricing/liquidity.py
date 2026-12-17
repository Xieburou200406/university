# -*- coding: utf-8 -*-
"""档位分类与流动性评分（从 pricing.py 原样迁移）。"""


def tier_of(K, F, cp):
    """档位分类：|K/F-1|<2% ATM；否则虚值/实值。"""
    m = K / F - 1.0
    if abs(m) < 0.02:
        return "ATM"
    if cp == "C":
        return "OTM" if m > 0 else "ITM"
    return "OTM" if m < 0 else "ITM"


def liquidity_score(bid, ask, volume_rank, oi_rank):
    """流动性分 0-100：价差率 60% + 成交量分位 25% + 持仓量分位 15%。
    bid/ask 缺失或倒挂按最差档处理。"""
    if not bid or not ask or bid <= 0 or ask <= 0 or ask < bid:
        spread_part = 0.0
    else:
        mid = (bid + ask) / 2
        ratio = (ask - bid) / mid
        spread_part = 1.0 if ratio <= 0.005 else max(0.0, 1.0 - (ratio - 0.005) / 0.095)
    return round(100 * (0.60 * spread_part + 0.25 * volume_rank + 0.15 * oi_rank))


def score_liquidity_quotes(quotes):
    """按同月有效盘口批量评分；volume/oi 无量纲，分位仅在有效盘口集合内计算。

    返回 ``{合约代码: 0-100 分或 None}``。缺盘口保留键但值为 None，由展示层显示“—”；
    与建议卡 LiquidityGate 共用同一排名口径，避免面板和风控分数漂移。
    """
    valid = {code: q for code, q in (quotes or {}).items() if q}
    volumes = [float(q.get("volume") or 0) for q in valid.values()]
    open_interests = [float(q.get("oi") or 0) for q in valid.values()]

    def _pct_rank(value, values):
        return sum(1 for item in values if item <= value) / len(values) if values else 1.0

    scores = {code: None for code in (quotes or {})}
    for code, quote in valid.items():
        volume = float(quote.get("volume") or 0)
        open_interest = float(quote.get("oi") or 0)
        scores[code] = liquidity_score(
            float(quote.get("bid") or 0), float(quote.get("ask") or 0),
            _pct_rank(volume, volumes), _pct_rank(open_interest, open_interests))
    return scores
