# -*- coding: utf-8 -*-
"""M10/T5 弱势时段归因：只新增分析层，不改信号引擎或旧缓存。

研究问题：2019 全年与 2024-11 为什么弱？固定检验三个假设：
1. IV 中位区（25%<iv_pct<75%）信号无区分度；
2. 过去 20 日 IV regime 急变/翻转时类比窗口滞后；
3. 月样本 <15 导致命中率不稳。

候选实验只使用事先给定的 iv_pct<=25% 或 >=75% 过滤，不调参、不改引擎。
结果同时报告原规则、过滤规则、覆盖率和各自朴素基准，避免只报改善数字。
"""
import argparse
import os
import sys

import numpy as np
import pandas as pd

ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from m3_run import HORIZON, WINDOW, analog_states

FEATURES = ["iv_pct", "vrp", "mom20", "ts_slope", "skew25"]
PANEL_CSV = os.path.join(ROOT, "data", "attr_panel_v1.csv")
MONTHLY_CSV = os.path.join(ROOT, "data", "attr_monthly_v1.csv")
SAMPLES_CSV = os.path.join(ROOT, "data", "attr_samples_v1.csv")
YEARLY_CSV = os.path.join(ROOT, "data", "attr_filter_yearly_v1.csv")
PERIOD_CSV = os.path.join(ROOT, "data", "attr_period_summary_v1.csv")
FEATURE_CSV = os.path.join(ROOT, "data", "attr_feature_distribution_v1.csv")
DIRECTION_CSV = os.path.join(ROOT, "data", "attr_direction_v1.csv")
REPORT_MD = os.path.join(ROOT, "docs", "报告-弱势时段归因.md")
REPORT_HTML = os.path.join(ROOT, "docs", "report-weak-regime.html")


def walk_forward_samples(df, ana=None):
    """生成类比信号逐日研究样本；iv 为小数，actual_iv_change 为 HORIZON 日 IV 差。

    严格沿用 M8：i 从 WINDOW 起、预测 HORIZON 日、非零类比信号、|ΔIV|>0.001。
    regime_flip 是描述性 ex-ante 标签：最近 5 日方向与此前的 15 日方向相反，
    且 |20 日 IV 变化| 达全样本 80 分位；该全样本阈值只用于事后诊断，绝不用于交易。
    """
    frame = df.reset_index(drop=True).copy()
    iv = frame["iv_near"].astype(float).tolist()
    states = analog_states(frame) if ana is None else list(ana)
    if len(states) != len(frame):
        raise ValueError("ana 长度必须与 df 相同")
    changes20 = np.asarray([
        abs(iv[i] - iv[i - 20]) if i >= 20 else np.nan for i in range(len(iv))], dtype=float)
    flip_threshold = float(np.nanquantile(changes20, 0.80))
    rows = []
    for i in range(WINDOW, len(frame) - HORIZON):
        actual = iv[i + HORIZON] - iv[i]
        if states[i] == 0 or abs(actual) <= 0.001:
            continue
        lo = max(0, i - WINDOW)
        hist = frame["iv_near"].iloc[lo:i + 1]
        iv_now = float(frame["iv_near"].iloc[i])
        rv = frame["rvol20"].iloc[i]
        rv = iv_now if pd.isna(rv) else float(rv)
        next_iv = frame["iv_next"].iloc[i]
        skew = frame["skew25"].iloc[i]
        recent5 = iv[i] - iv[i - 5]
        previous15 = iv[i - 5] - iv[i - 20]
        iv_pct = float((hist <= iv_now).mean())
        rows.append({
            "date": str(frame["date"].iloc[i]), "year": str(frame["date"].iloc[i])[:4],
            "month": str(frame["date"].iloc[i])[:7], "signal": int(states[i]),
            "actual_iv_change": actual, "up": int(actual > 0),
            "hit": int((states[i] > 0) == (actual > 0)),
            "iv_pct": iv_pct, "vrp": iv_now - rv,
            "mom20": float(frame["spot"].iloc[i] / frame["spot"].iloc[i - 20] - 1.0),
            "ts_slope": iv_now - (float(next_iv) if pd.notna(next_iv) and next_iv else iv_now),
            "skew25": float(skew) if pd.notna(skew) else 0.0,
            "iv_chg20": iv[i] - iv[i - 20],
            "iv_mid": int(0.25 < iv_pct < 0.75),
            "regime_flip": int(recent5 * previous15 < 0 and abs(iv[i] - iv[i - 20]) >= flip_threshold),
        })
    out = pd.DataFrame(rows)
    out.attrs["regime_flip_abs_iv_chg20_threshold"] = flip_threshold
    return out


def _rate(frame, column="hit"):
    return float(frame[column].mean()) if len(frame) else float("nan")


def _naive(frame):
    if not len(frame):
        return float("nan")
    up = float(frame["up"].mean())
    return max(up, 1.0 - up)


def monthly_attribution(df, ana=None):
    """逐月命中率、朴素基准、五特征均值及三类假设切片；新文件即 v1 缓存。"""
    return monthly_from_samples(walk_forward_samples(df, ana=ana))


def monthly_from_samples(samples):
    rows = []
    for month, group in samples.groupby("month", sort=True):
        mid = group[group["iv_mid"] == 1]
        tail = group[group["iv_mid"] == 0]
        flip = group[group["regime_flip"] == 1]
        row = {"month": month, "year": month[:4], "samples": len(group),
               "hit_rate": _rate(group), "naive": _naive(group),
               "mid_samples": len(mid), "mid_hit_rate": _rate(mid),
               "tail_samples": len(tail), "tail_hit_rate": _rate(tail),
               "flip_samples": len(flip), "flip_hit_rate": _rate(flip),
               "small_sample": int(len(group) < 15)}
        row.update({name: float(group[name].mean()) for name in FEATURES})
        row["abs_iv_chg20_mean"] = float(group["iv_chg20"].abs().mean())
        rows.append(row)
    return pd.DataFrame(rows).sort_values("month").reset_index(drop=True)


def compare_tail_filter(samples, original_yearly=None, low=0.25, high=0.75):
    """原类比规则 vs 固定尾部 IV 过滤；命中率仅统计实际发方向的样本。"""
    baseline = {}
    if original_yearly is not None:
        baseline = {str(r.year): float(r.naive) for r in original_yearly.itertuples()}
    rows = []
    for year, group in samples.groupby("year", sort=True):
        filtered = group[(group["iv_pct"] <= low) | (group["iv_pct"] >= high)]
        original_hit, filtered_hit = _rate(group), _rate(filtered)
        rows.append({"year": year, "original_n": len(group), "original_hit": original_hit,
                     "original_naive": baseline.get(year, _naive(group)),
                     "filtered_n": len(filtered), "filtered_hit": filtered_hit,
                     "filtered_naive": _naive(filtered),
                     "coverage": len(filtered) / len(group) if len(group) else np.nan,
                     "delta_pp": (filtered_hit - original_hit) * 100})
    return pd.DataFrame(rows)


def _period_slice(samples, label):
    if label == "ALL":
        return samples
    if len(label) == 4:
        return samples[samples["year"] == label]
    return samples[samples["month"] == label]


def period_summary(samples, labels=("2019", "2024-11", "2020", "ALL")):
    rows = []
    for label in labels:
        group = _period_slice(samples, label)
        mid = group[group["iv_mid"] == 1]
        tail = group[group["iv_mid"] == 0]
        flip = group[group["regime_flip"] == 1]
        nonflip = group[group["regime_flip"] == 0]
        rows.append({"period": label, "samples": len(group), "hit_rate": _rate(group),
                     "naive": _naive(group), "mid_n": len(mid), "mid_share": len(mid) / len(group) if len(group) else np.nan,
                     "mid_hit": _rate(mid), "tail_n": len(tail), "tail_hit": _rate(tail),
                     "flip_n": len(flip), "flip_share": len(flip) / len(group) if len(group) else np.nan,
                     "flip_hit": _rate(flip), "nonflip_hit": _rate(nonflip)})
    return pd.DataFrame(rows)


def feature_distribution(samples, labels=("2019", "2024-11", "2020")):
    rows = []
    for label in labels:
        group = _period_slice(samples, label)
        for feature in FEATURES + ["iv_chg20"]:
            values = group[feature].dropna()
            rows.append({"period": label, "feature": feature, "n": len(values),
                         "mean": values.mean(), "p25": values.quantile(0.25),
                         "median": values.median(), "p75": values.quantile(0.75)})
    return pd.DataFrame(rows)


def compare_focus_filter(samples, low=0.25, high=0.75):
    rows = []
    for label in ("2019", "2024-11", "2020", "ALL"):
        group = _period_slice(samples, label)
        filtered = group[(group["iv_pct"] <= low) | (group["iv_pct"] >= high)]
        rows.append({"period": label, "original_n": len(group), "original_hit": _rate(group),
                     "original_naive": _naive(group), "filtered_n": len(filtered),
                     "filtered_hit": _rate(filtered), "filtered_naive": _naive(filtered),
                     "coverage": len(filtered) / len(group) if len(group) else np.nan,
                     "delta_pp": (_rate(filtered) - _rate(group)) * 100})
    return pd.DataFrame(rows)


def direction_summary(samples, labels=("2019", "2024-11", "2020", "ALL")):
    """描述性多空拆解：只解释错误结构，不据此追加方向过滤规则。"""
    rows = []
    for label in labels:
        group = _period_slice(samples, label)
        for signal, name in [(1, "LONG_VOL"), (-1, "SHORT_VOL")]:
            part = group[group["signal"] == signal]
            rows.append({"period": label, "signal": name, "n": len(part),
                         "share": len(part) / len(group) if len(group) else np.nan,
                         "hit_rate": _rate(part), "actual_up_rate": float(part.up.mean()) if len(part) else np.nan,
                         "errors": int((part.hit == 0).sum())})
    return pd.DataFrame(rows)


def _pct(value):
    return "—" if pd.isna(value) else f"{value * 100:.1f}%"


def _num(value, digits=4):
    return "—" if pd.isna(value) else f"{value:.{digits}f}"


def _md_table(headers, rows):
    return ["| " + " | ".join(headers) + " |", "|" + "|".join(["---"] * len(headers)) + "|"] + [
        "| " + " | ".join(str(x) for x in row) + " |" for row in rows]


def build_chart(monthly, yearly, periods, output=REPORT_HTML):
    import plotly.graph_objects as go
    from plotly.subplots import make_subplots

    fig = make_subplots(rows=2, cols=2, vertical_spacing=0.16, horizontal_spacing=0.12,
                        subplot_titles=("逐月类比命中率 vs 当月朴素基准", "固定尾部过滤：逐年改前/改后",
                                        "IV 中位区 vs 尾部命中率", "regime 翻转样本占比"))
    fig.add_trace(go.Scatter(x=monthly.month, y=monthly.hit_rate * 100, mode="lines",
                             name="月命中率", line=dict(color="#185FA5", width=1.5)), row=1, col=1)
    fig.add_trace(go.Scatter(x=monthly.month, y=monthly.naive * 100, mode="lines",
                             name="月朴素基准", line=dict(color="#888888", width=1, dash="dash")), row=1, col=1)
    fig.add_trace(go.Bar(x=yearly.year, y=yearly.original_hit * 100, name="原规则",
                         marker_color="#185FA5"), row=1, col=2)
    fig.add_trace(go.Bar(x=yearly.year, y=yearly.filtered_hit * 100, name="尾部过滤",
                         marker_color="#D85A30"), row=1, col=2)
    focus = periods[periods.period.isin(["2019", "2024-11", "2020", "ALL"])]
    fig.add_trace(go.Bar(x=focus.period, y=focus.mid_hit * 100, name="IV 中位区",
                         marker_color="#E1A73A"), row=2, col=1)
    fig.add_trace(go.Bar(x=focus.period, y=focus.tail_hit * 100, name="IV 尾部",
                         marker_color="#3B6D11"), row=2, col=1)
    fig.add_trace(go.Bar(x=focus.period, y=focus.flip_share * 100, name="翻转样本占比",
                         marker_color="#7A5AF8", showlegend=False), row=2, col=2)
    for date, label in [("2019-01", "2019 起"), ("2024-11", "2024-11")]:
        fig.add_vline(x=date, line_dash="dot", line_color="#A32D2D", row=1, col=1)
    fig.update_yaxes(title_text="%", row=1, col=1)
    fig.update_yaxes(title_text="%", row=1, col=2)
    fig.update_yaxes(title_text="%", row=2, col=1)
    fig.update_yaxes(title_text="%", row=2, col=2)
    fig.update_layout(title="M10/T5 弱势时段归因：IV 中位、regime 翻转与固定过滤实验",
                      template="plotly_white", height=850, barmode="group",
                      legend=dict(orientation="h", y=1.08))
    fig.write_html(output)
    return fig


def write_report(df, samples, monthly, yearly, periods, distributions, focus_filter, directions,
                 output=REPORT_MD):
    all_period = periods.set_index("period").loc["ALL"]
    weak = monthly[monthly.hit_rate < monthly.naive]
    strong = monthly[monthly.hit_rate >= monthly.naive]
    weak_small = int(weak.small_sample.sum())
    strong_small = int(strong.small_sample.sum())
    flip_threshold = samples.attrs.get("regime_flip_abs_iv_chg20_threshold", float("nan"))
    lines = ["# M10/T5 弱势时段归因报告", "",
             f"> 面板：{df.date.iloc[0]}～{df.date.iloc[-1]}，{len(df)} 日；类比有效样本 {len(samples)}。",
             "> 口径：WINDOW=120、HORIZON=10、非零类比信号、|ΔIV|>0.001；分析层新增，不改既有引擎。",
             "> 探索性研究：25%/75% 是事先指定阈值，未做参数寻优，也未设独立留出集；不据此直接上线。", "",
             "## 一、结论先行", "",
             f"- **假设 1（IV 中位无区分度）：总体数据未支持。** "
             f"全样本中位区 {_pct(all_period.mid_hit)}（n={int(all_period.mid_n)}），尾部 {_pct(all_period.tail_hit)}"
             f"（n={int(all_period.tail_n)}）。2019 中位区也高于尾部；2024-11 则弱在尾部，不能用同一机制概括。",
             f"- **假设 2（regime 翻转）：未达到总体支持条件，但弱期存在局部证据。** "
             f"全样本翻转命中 {_pct(all_period.flip_hit)}（n={int(all_period.flip_n)}），非翻转 {_pct(all_period.nonflip_hit)}；"
             f"翻转定义为近 5 日方向与此前 15 日相反且 |20 日 IV 变化|≥全样本 80 分位（{flip_threshold * 100:.1f} 个 IV 点）。"
             "2019 与 2024-11 翻转切片较弱，但 2020 同切片很强，且 2024-11 仅 4 个翻转样本，不能升格为普适规则。",
             f"- **假设 3（小样本）：未获支持。** 弱月 {len(weak)} 个，其中 {weak_small} 个 <15 样本；非弱月 {len(strong)} 个，其中 {strong_small} 个 <15 样本。"
             "2019 各月与 2024-11 都不属于小样本，估计不稳定不能解释这两段弱势。", "",
             "### 补充描述性发现：弱势期共同的 LONG_VOL 偏向", "",
             "2019 与 2024-11 的错误主要集中在 IV 实际下行时的 LONG_VOL 信号；这是比“中位区无效”更直接的共同特征。"
             "本轮只记录错误结构，不继续试方向阈值，避免事后切片过拟合。", "",
             "## 二、弱势期与 2020 强势期对照", ""]
    lines += _md_table(["期间", "n", "命中", "基准", "中位占比", "中位命中", "尾部命中", "翻转占比", "翻转命中", "非翻转命中"], [
        [r.period, r.samples, _pct(r.hit_rate), _pct(r.naive), _pct(r.mid_share), _pct(r.mid_hit),
         _pct(r.tail_hit), _pct(r.flip_share), _pct(r.flip_hit), _pct(r.nonflip_hit)] for r in periods.itertuples()])
    lines += ["", "### 多空方向错误结构", ""]
    lines += _md_table(["期间", "方向", "n", "方向占比", "命中率", "实际上涨占比", "错误数"], [
        [r.period, r.signal, r.n, _pct(r.share), _pct(r.hit_rate), _pct(r.actual_up_rate), r.errors]
        for r in directions.itertuples()])
    lines += ["", "### 特征分布（均值 / 中位数 / P25～P75）", ""]
    lines += _md_table(["期间", "特征", "n", "均值", "中位数", "P25", "P75"], [
        [r.period, r.feature, r.n, _num(r.mean), _num(r.median), _num(r.p25), _num(r.p75)]
        for r in distributions.itertuples()])
    lines += ["", "## 三、2019 与 2024-11 月度明细", ""]
    focus_months = monthly[(monthly.year == "2019") | (monthly.month == "2024-11")]
    lines += _md_table(["月份", "n", "命中", "基准", "中位命中", "翻转样本", "20日IV绝对变动均值", "小样本"], [
        [r.month, r.samples, _pct(r.hit_rate), _pct(r.naive), _pct(r.mid_hit_rate), r.flip_samples,
         _num(r.abs_iv_chg20_mean), "是" if r.small_sample else "否"] for r in focus_months.itertuples()])
    lines += ["", "## 四、固定 IV 尾部过滤：改前/改后逐年对照", "",
              "过滤规则：iv_pct≤25% 或 ≥75% 才保留类比方向，其余观望；覆盖率=过滤后方向样本/原方向样本。"
              "过滤组基准在相同样本子集重算，避免用原全样本基准制造虚假提升。", ""]
    lines += _md_table(["年份", "原n", "原命中", "原基准", "新n", "新命中", "新基准", "覆盖率", "Δ百分点"], [
        [r.year, r.original_n, _pct(r.original_hit), _pct(r.original_naive), r.filtered_n,
         _pct(r.filtered_hit), _pct(r.filtered_naive), _pct(r.coverage), _num(r.delta_pp, 1)]
        for r in yearly.itertuples()])
    lines += ["", "### 重点期间汇总", ""]
    lines += _md_table(["期间", "原n", "原命中", "原基准", "新n", "新命中", "新基准", "覆盖率", "Δ百分点"], [
        [r.period, r.original_n, _pct(r.original_hit), _pct(r.original_naive), r.filtered_n,
         _pct(r.filtered_hit), _pct(r.filtered_naive), _pct(r.coverage), _num(r.delta_pp, 1)]
        for r in focus_filter.itertuples()])
    overall_filter = focus_filter.set_index("period").loc["ALL"]
    lines += ["", f"**实验结论：不采用该过滤。** 仅 {int((yearly.delta_pp > 0).sum())}/{len(yearly)} 年命中率提高；"
              f"全样本下降 {abs(overall_filter.delta_pp):.1f} 个百分点且覆盖率降至 {_pct(overall_filter.coverage)}。"
              "2019 与 2024-11 也未改善，故既有引擎保持原样。", "",
              "## 五、解释边界与后续", "",
              "- 命中率不是 PnL；本实验没有引入手续费、价差或隔夜滑点，不能将命中率改善解释为收益改善。",
              "- 多重切片会放大偶然发现；2019、2024-11、2020 是事后选定期间，结论用于机制解释而非样本外证明。",
              "- regime 翻转阈值用了全样本分位，仅是描述性诊断；若未来转为交易规则，必须改成滚动历史阈值并重测。",
              "- 固定尾部过滤即使个别年份改善，也伴随覆盖率下降；应继续报告参数敏感性和独立留出期，不在本轮修改引擎。",
              "- 月基准按当月有效类比信号子集的上涨占比计算；年度原基准沿用 M8 全体有效方向样本口径，两者用途不同。",
              "", "## 六、可复现产物", "",
              "- `data/attr_monthly_v1.csv`：逐月五特征、三类假设切片与命中率。",
              "- `data/attr_samples_v1.csv`：逐日研究样本（仅类比有效方向）。",
              "- `data/attr_filter_yearly_v1.csv`：固定过滤逐年对照。",
              "- `data/attr_period_summary_v1.csv`、`data/attr_feature_distribution_v1.csv`：期间与特征对照。",
              "- `data/attr_direction_v1.csv`：多空方向占比、命中与实际方向拆解。",
              "- `docs/report-weak-regime.html`：交互图。", "",
              "生成时间：" + pd.Timestamp.now().strftime("%Y-%m-%d %H:%M")]
    with open(output, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines))


def run_analysis(df):
    import m8_run
    samples = walk_forward_samples(df)
    # DataFrame attrs 经 CSV 不保留，报告阈值直接重算后写回 attrs。
    samples.attrs["regime_flip_abs_iv_chg20_threshold"] = float(
        df.iv_near.diff(20).abs().quantile(0.80))
    monthly = monthly_from_samples(samples)
    original_yearly = m8_run.walk_forward_yearly(df)
    yearly = compare_tail_filter(samples, original_yearly=original_yearly)
    periods = period_summary(samples)
    distributions = feature_distribution(samples)
    focus_filter = compare_focus_filter(samples)
    directions = direction_summary(samples)
    os.makedirs(os.path.dirname(MONTHLY_CSV), exist_ok=True)
    for path, frame in [(PANEL_CSV, df), (SAMPLES_CSV, samples), (MONTHLY_CSV, monthly),
                        (YEARLY_CSV, yearly), (PERIOD_CSV, periods), (FEATURE_CSV, distributions),
                        (DIRECTION_CSV, directions)]:
        frame.to_csv(path, index=False, encoding="utf-8-sig")
    write_report(df, samples, monthly, yearly, periods, distributions, focus_filter, directions)
    build_chart(monthly, yearly, periods)
    return samples, monthly, yearly, periods, distributions, focus_filter


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--rebuild", action="store_true", help="重建全量面板；默认复用 attr_panel_v1.csv")
    args = parser.parse_args()
    if args.rebuild or not os.path.exists(PANEL_CSV):
        import m8_run
        _, _, df = m8_run.run()
    else:
        df = pd.read_csv(PANEL_CSV, dtype={"date": str})
    result = run_analysis(df)
    print(f"T5 完成：panel={len(df)}, samples={len(result[0])}, months={len(result[1])}")
    print(result[2].to_string(index=False))
    print(result[3].to_string(index=False))


if __name__ == "__main__":
    main()
