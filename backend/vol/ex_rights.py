# -*- coding: utf-8 -*-
"""除权行权价修正表 —— §20 P3-7 的落地（M9 backlog #2）。

背景：上交所 ETF 期权分红除权日，原合约代码不变但真实行权价已按
"新行权价 = 原行权价 − 每份现金红利" 调整；合约代码里的行权价数字停留在
挂盘时刻，除权后失真（调整新挂合约简称尾缀 A，由 contracts.filter_exrights 剔除，
本模块负责把留下的原合约行权价修正回来）。

口径（本模块唯一权威定义）：
  对一笔 open_date 开仓、快照日 snapshot 仍持有的持仓：
    修正额 = Σ div_per_unit（ex_date ∈ (open_date, snapshot] 且 expiry > ex_date）
    真实行权价 = 代码数字行权价 − 修正额。
  ① open_date ≥ ex_date（除权后才开仓 → 新码数字已正确）→ 修正额 0；
  ② expiry ≤ ex_date（合约在除权日前已到期）→ 修正额 0（也不可能仍持有）。

局限（诚实记录）：合约单位调整（新单位 = 原单位 × 前结算 ÷ (前结算 − 红利)）
未建模——除权后持仓的名义/保证金量纲有 ~div/spot 量级的低估（保守方向）。

数据：data/ex_rights_510050.csv（新浪 fund_etf_dividend_sina 累计分红差分，
仅保留期权上市 2015-02-09 以后的除权日；手工维护，缺文件/坏行 fail-soft 跳过）。
"""
import csv
import sys
from dataclasses import dataclass
from datetime import date
from pathlib import Path

if getattr(sys, "frozen", False):                     # M8-③ 打包：数据落 exe 旁
    ROOT = Path(sys.executable).resolve().parent
else:
    ROOT = Path(__file__).resolve().parents[2]        # backend/vol/ex_rights.py → 仓库根

DEFAULT_CSV = ROOT / "data" / "ex_rights_510050.csv"


@dataclass(frozen=True)
class DivEvent:
    ex_date: date
    div_per_unit: float


def load_events(path: Path | str | None = None) -> list[DivEvent]:
    """读修正表：跳过 # 注释 / 空行 / 坏行（fail-soft，不抛出——缺表只影响修正精度，
    不阻断评审）。按 ex_date 升序去重返回。"""
    p = Path(path) if path else DEFAULT_CSV
    out: dict[date, float] = {}
    try:
        with open(p, newline="", encoding="utf-8-sig") as f:
            for row in csv.reader(f):
                if not row or row[0].lstrip().startswith("#") or row[0].strip() == "ex_date":
                    continue
                if len(row) < 2:
                    continue
                try:
                    d = date.fromisoformat(row[0].strip())
                    v = float(row[1])
                except (ValueError, IndexError):
                    continue
                if d in out and out[d] != v:
                    continue                            # 冲突行以首条为准（表内人工错误不放大）
                out[d] = v
    except OSError:
        return []
    return [DivEvent(d, v) for d, v in sorted(out.items()) if v > 0]


def divs_between(open_date: date, snapshot: date, events: list[DivEvent]) -> float:
    """(open_date, snapshot] 开区间闭区间内的每份累计分红。"""
    return sum(e.div_per_unit for e in events if open_date < e.ex_date <= snapshot)


def strike_correction(strike_code: float, expiry: date | None,
                      open_date: date, snapshot: date,
                      events: list[DivEvent]) -> float:
    """该持仓的行权价修正额（元）。expiry 未知（demo 账本码）→ 保守放行修正？
    不：未知到期日无法确认合约跨越除权日，宁可不错杀 → 返回 0。"""
    if expiry is None or expiry <= open_date:
        return 0.0
    return sum(e.div_per_unit for e in events
               if open_date < e.ex_date <= snapshot and expiry > e.ex_date)


def true_strike(strike_code: float, expiry: date | None,
                open_date: date, snapshot: date,
                events: list[DivEvent]) -> tuple[float, float]:
    """返回 (真实行权价, 修正额)。真实 = 代码数字 − 修正额（§20 P3-7）。"""
    corr = strike_correction(strike_code, expiry, open_date, snapshot, events)
    return strike_code - corr, corr
