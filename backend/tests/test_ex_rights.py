# -*- coding: utf-8 -*-
"""M9-② 除权行权价修正表（vol.ex_rights + services 接入，§20 P3-7）。
金样本：2024-12-02 分红 0.055 元/份；510050C2412M02700（到期 2024-12-25 第4个周三，
代码行权价 2.700）除权后真实行权价 2.645。"""
import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # backend/

from vol.ex_rights import (DivEvent, divs_between, load_events,
                           strike_correction, true_strike)

# ---------- 表加载 ----------

def test_load_default_table():
    ev = load_events()
    assert len(ev) >= 11                                # 期权时代 ≥11 次分红
    assert all(e.div_per_unit > 0 for e in ev)
    assert ev == sorted(ev, key=lambda e: e.ex_date)    # 升序
    assert ev[0].ex_date == date(2016, 11, 29)          # 期权上市后首次分红
    by_d = {e.ex_date: e.div_per_unit for e in ev}
    assert by_d[date(2024, 12, 2)] == pytest.approx(0.055)
    assert by_d[date(2026, 12, 2)] == pytest.approx(0.052)


def test_load_missing_file_fail_soft(tmp_path):
    assert load_events(tmp_path / "no_such.csv") == []


def test_load_skips_comments_blank_and_bad_rows(tmp_path):
    p = tmp_path / "t.csv"
    p.write_text("# 注释\n\nex_date,div_per_unit\n2024-12-02,0.055\n坏行,xyz\n2024-13-99,0.1\n",
                 encoding="utf-8")
    assert load_events(p) == [DivEvent(date(2024, 12, 2), 0.055)]


# ---------- 区间口径 ----------

def test_divs_between_open_closed_interval():
    ev = [DivEvent(date(2024, 12, 2), 0.055), DivEvent(date(2025, 12, 17), 0.080)]
    # 开仓日恰在除权日当天 → 不含（新码已正确）
    assert divs_between(date(2024, 12, 2), date(2025, 6, 1), ev) == 0.0
    # 快照日恰在除权日当天 → 含（当日行权价已调整）
    assert divs_between(date(2024, 1, 1), date(2024, 12, 2), ev) == pytest.approx(0.055)
    # 跨两次
    assert divs_between(date(2024, 1, 1), date(2026, 1, 1), ev) == pytest.approx(0.135)


# ---------- 真实行权价 ----------

def test_true_strike_golden_2024():
    # 金样本：2024-11-15 开仓，2024-12-05 快照，12月合约到期 2024-12-25（跨过除权日）
    ev = load_events()
    ts, corr = true_strike(2.700, date(2024, 12, 25), date(2024, 11, 15),
                           date(2024, 12, 5), ev)
    assert corr == pytest.approx(0.055)
    assert ts == pytest.approx(2.645)


def test_true_strike_opened_after_exdate_is_zero():
    # 除权后才开仓 → 代码数字已正确，不得重复修正
    ev = load_events()
    assert strike_correction(2.645, date(2024, 12, 25), date(2024, 12, 3),
                             date(2024, 12, 5), ev) == 0.0


def test_true_strike_expiry_before_exdate_is_zero():
    # 到期日早于除权日（合约已死）→ 0
    ev = [DivEvent(date(2024, 12, 2), 0.055)]
    assert strike_correction(2.700, date(2024, 11, 27), date(2024, 10, 1),
                             date(2024, 12, 5), ev) == 0.0


def test_true_strike_expiry_unknown_is_zero():
    # demo 账本码无到期日 → 无法确认跨除权日，宁可不错杀 → 0
    ev = load_events()
    assert strike_correction(3.0, None, date(2024, 11, 1), date(2024, 12, 5), ev) == 0.0


def test_true_strike_cumulative_multi_div():
    # 2016-11-28 开仓 → 2018-01-10 快照：跨 2016-11-29(0.053) 与 2017-11-28(0.054)
    ev = load_events()
    ts, corr = true_strike(2.400, date(2018, 6, 27), date(2016, 11, 28),
                           date(2018, 1, 10), ev)
    assert corr == pytest.approx(0.107)
    assert ts == pytest.approx(2.293)


# ---------- services 聚合接入 ----------

@pytest.fixture()
def session(monkeypatch):
    from db.session import make_engine, make_session
    engine = make_engine("sqlite:///:memory:")
    from db.models import Base
    Base.metadata.create_all(engine)
    Session, _ = make_session(engine)
    monkeypatch.setattr("api.deps.init_engine", lambda: Session)
    Session_ = Session()
    yield Session_
    Session_.close()


def _seed(s, code, open_date, snap_date):
    from db.models import Position, PositionSnapshot
    p = Position(code=code, qty=1, open_date=open_date, open_px=0.10, status="open")
    s.add(p)
    s.flush()
    s.add(PositionSnapshot(date=snap_date, position_id=p.id, mv=1200.0,
                           delta=0.5, vega=1.0, theta=-0.3, iv=0.18, spot=2.70))
    s.commit()
    return p


def test_review_strike_correction_real_code(session):
    # 真实码跨除权日 → 行内给出修正额与真实行权价；摘要列出该仓
    _seed(session, "510050C2412M02700", date(2024, 11, 15), date(2024, 12, 5))
    from api.services import position_risk_review
    rv = position_risk_review(session)
    row = rv["rows"][0]
    assert row["strike_correction"] == pytest.approx(0.055)
    assert row["true_strike"] == pytest.approx(2.645)
    assert rv["strike_corrections"] == ["510050C2412M02700(-0.055)"]


def test_review_demo_code_and_no_div_fail_soft(session):
    # demo 账本码（不可解析）→ None；真实码但不跨除权日 → 0；摘要为空
    _seed(session, "STRADDLE K=3.0 2026-10-28", date(2026, 10, 1), date(2026, 10, 9))
    from api.services import position_risk_review
    rv = position_risk_review(session)
    row = rv["rows"][0]
    assert row["strike_correction"] is None and row["true_strike"] is None
    assert rv["strike_corrections"] == []


def test_review_empty_ledger_contract(session):
    from api.services import position_risk_review
    rv = position_risk_review(session)
    assert rv["strike_corrections"] == []
