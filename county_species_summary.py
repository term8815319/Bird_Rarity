#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
把某个县，如：ca_rarity.csv（县 × 周 × 鸟种）汇总成「每个县一年里可能出现哪些鸟」
---仅限非商用---
================================================================
输入：sifar_ebd_pipeline.py 产出的 rarity 表，字段：
      state, county_code, week, month, common_name, scientific_name,
      frequency, n_detections, n_checklists, rarity_tier

输出三份：
  1) county_species_annual.csv  —— 一行 = 一个县的一种鸟（核心清单）
     全年峰值概率、出现在哪几周、季节属性（留鸟/夏候/冬候/过境）
  2) county_summary.csv         —— 一行 = 一个县（总览）
     鸟种总数、各稀有度多少种、留鸟/候鸟各多少、样本量、数据覆盖周数
  3) county_species_summary.xlsx —— 上面两张表 + 使用说明（可 --no-xlsx 关掉）

用法：
  python county_species_summary.py --in ca_rarity.csv --out-dir ./out
  python county_species_summary.py --in ca_rarity.csv --county US-CA-085   # 只看某个县
依赖：pandas（xlsx 输出另需 openpyxl）
"""

import os
import argparse
import numpy as np
import pandas as pd

# ---------------- 稀有度分级（与主管道保持一致） ----------------
TIERS = [(0.05, "common"), (0.01, "uncommon"), (0.001, "rare"), (0.0, "accidental")]


def tier_of(freq: float) -> str:
    if freq is None or freq <= 0:
        return "absent"
    for lo, name in TIERS:
        if freq >= lo:
            return name
    return "accidental"


# ---------------- 季节切分（48 周制：每月 4 周） ----------------
SUMMER_WEEKS = set(range(17, 33))                        # 5–8 月：繁殖季
WINTER_WEEKS = set(range(41, 49)) | set(range(1, 9))     # 11–2 月：越冬季


# 判定「这一周真的有它」的门槛：至少是自己峰值的 15%，且绝对值不低于 0.5%。
# 不加这条的话，大县里一只冬候鸟在夏天也会有 0.2% 的零星记录，
# weeks_present 直接冲到 48 周，被误判成留鸟。
MAIN_REL = 0.15
MAIN_ABS = 0.005


def season_label(weeks_main: int, share_summer: float, share_winter: float) -> str:
    """按「主要出现周数 + 概率在夏/冬的分布」给鸟贴季节标签。"""
    if weeks_main >= 36:
        return "留鸟"                      # 全年 3/4 以上的周都有 → 常住居民
    if weeks_main <= 6:
        return "过境/偶见"                 # 只在很少几周冒头 → 迁徙过路或迷鸟
    if share_summer >= 0.70:
        return "夏候鸟"
    if share_winter >= 0.70:
        return "冬候鸟"
    return "部分留居/不定"


# ---------------- 加州 58 县 FIPS → 县名（其他州留空即可） ----------------
CA_COUNTY_NAMES = {
    "001": "Alameda", "003": "Alpine", "005": "Amador", "007": "Butte",
    "009": "Calaveras", "011": "Colusa", "013": "Contra Costa", "015": "Del Norte",
    "017": "El Dorado", "019": "Fresno", "021": "Glenn", "023": "Humboldt",
    "025": "Imperial", "027": "Inyo", "029": "Kern", "031": "Kings",
    "033": "Lake", "035": "Lassen", "037": "Los Angeles", "039": "Madera",
    "041": "Marin", "043": "Mariposa", "045": "Mendocino", "047": "Merced",
    "049": "Modoc", "051": "Mono", "053": "Monterey", "055": "Napa",
    "057": "Nevada", "059": "Orange", "061": "Placer", "063": "Plumas",
    "065": "Riverside", "067": "Sacramento", "069": "San Benito",
    "071": "San Bernardino", "073": "San Diego", "075": "San Francisco",
    "077": "San Joaquin", "079": "San Luis Obispo", "081": "San Mateo",
    "083": "Santa Barbara", "085": "Santa Clara", "087": "Santa Cruz",
    "089": "Shasta", "091": "Sierra", "093": "Siskiyou", "095": "Solano",
    "097": "Sonoma", "099": "Stanislaus", "101": "Sutter", "103": "Tehama",
    "105": "Trinity", "107": "Tulare", "109": "Tuolumne", "111": "Ventura",
    "113": "Yolo", "115": "Yuba",
}


def county_name(code: str) -> str:
    """US-CA-085 -> Santa Clara；非加州或查不到就返回空串。"""
    parts = str(code).split("-")
    if len(parts) == 3 and parts[1] == "CA":
        return CA_COUNTY_NAMES.get(parts[2], "")
    return ""


# ---------------- 主流程 ----------------
def build(df: pd.DataFrame, min_week_checklists: int = 30):
    need = {"county_code", "week", "common_name", "scientific_name",
            "frequency", "n_detections", "n_checklists"}
    missing = need - set(df.columns)
    if missing:
        raise SystemExit(f"输入表缺字段: {sorted(missing)}")

    for c in ("week", "frequency", "n_detections", "n_checklists"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df = df.dropna(subset=["week", "frequency", "county_code", "common_name"])
    df["week"] = df["week"].astype(int)

    # 每个(县,周)的清单数：同一格子里各鸟种是同一个分母，取第一个即可
    cw = (df.groupby(["county_code", "week"])["n_checklists"]
            .first().rename("wk_checklists").reset_index())
    # 每个县全年的清单总数 & 有数据的周数
    county_tot = (cw.groupby("county_code")
                    .agg(total_checklists=("wk_checklists", "sum"),
                         weeks_covered=("week", "nunique")).reset_index())

    # 该周样本量是否够（够 → 这一周的判定可信）
    df = df.merge(cw, on=["county_code", "week"], how="left")
    df["week_ok"] = df["wk_checklists"] >= min_week_checklists

    df["is_summer"] = df["week"].isin(SUMMER_WEEKS)
    df["is_winter"] = df["week"].isin(WINTER_WEEKS)
    df["f_summer"] = df["frequency"].where(df["is_summer"], 0.0)
    df["f_winter"] = df["frequency"].where(df["is_winter"], 0.0)

    # ---- 表①：县 × 鸟种 ----
    g = df.groupby(["county_code", "common_name", "scientific_name"])
    ann = g.agg(
        peak_frequency=("frequency", "max"),
        mean_frequency=("frequency", "mean"),
        weeks_present=("week", "nunique"),
        total_detections=("n_detections", "sum"),
        f_sum_all=("frequency", "sum"),
        f_sum_summer=("f_summer", "sum"),
        f_sum_winter=("f_winter", "sum"),
        weeks_reliable=("week_ok", "sum"),
    ).reset_index()

    # 峰值出现在哪一周
    idx = df.groupby(["county_code", "common_name", "scientific_name"])["frequency"].idxmax()
    peak_wk = df.loc[idx, ["county_code", "common_name", "scientific_name", "week"]] \
                .rename(columns={"week": "peak_week"})
    ann = ann.merge(peak_wk, on=["county_code", "common_name", "scientific_name"], how="left")

    # 主要出现周数：只数「频率 ≥ 自身峰值的15% 且 ≥0.5%」的周，
    # 把夏天零星几笔的冬候鸟记录挡在外面，避免整年都算它在。
    key = ["county_code", "common_name", "scientific_name"]
    df2 = df.merge(ann[key + ["peak_frequency"]], on=key, how="left")
    thr = np.maximum(df2["peak_frequency"] * MAIN_REL, MAIN_ABS)
    df2["is_main"] = df2["frequency"] >= thr
    wm = (df2[df2["is_main"]].groupby(key)["week"].nunique()
          .rename("weeks_main").reset_index())
    ann = ann.merge(wm, on=key, how="left")
    ann["weeks_main"] = ann["weeks_main"].fillna(0).astype(int)

    ann = ann.merge(county_tot, on="county_code", how="left")
    # 全年概率 = 该县全年任意一份清单里见到它的比例
    ann["annual_frequency"] = (ann["total_detections"] / ann["total_checklists"]).round(5)

    share_s = (ann["f_sum_summer"] / ann["f_sum_all"].replace(0, pd.NA)).fillna(0)
    share_w = (ann["f_sum_winter"] / ann["f_sum_all"].replace(0, pd.NA)).fillna(0)
    ann["season"] = [season_label(w, s, wi)
                     for w, s, wi in zip(ann["weeks_main"], share_s, share_w)]
    ann["summer_share"] = share_s.round(3)
    ann["winter_share"] = share_w.round(3)

    ann["peak_month"] = (ann["peak_week"] - 1) // 4 + 1
    ann["tier_peak"] = ann["peak_frequency"].map(tier_of)      # 最好的时候有多常见
    ann["tier_annual"] = ann["annual_frequency"].map(tier_of)  # 全年平摊后有多常见
    ann["peak_frequency"] = ann["peak_frequency"].round(5)
    ann["mean_frequency"] = ann["mean_frequency"].round(5)
    # 峰值那一周样本量不够 → 这条判定别当真
    ann["low_confidence"] = ann["weeks_reliable"] == 0
    ann["county_name"] = ann["county_code"].map(county_name)

    ann = ann[["county_code", "county_name", "common_name", "scientific_name",
               "peak_frequency", "peak_week", "peak_month", "annual_frequency",
               "weeks_present", "weeks_main", "season", "summer_share", "winter_share",
               "tier_peak", "tier_annual", "total_detections", "low_confidence"]] \
        .sort_values(["county_code", "peak_frequency"], ascending=[True, False]) \
        .reset_index(drop=True)

    # ---- 表②：县总览 ----
    def top5(s):
        return " / ".join(s.head(5).tolist())

    summ = ann.groupby("county_code").agg(
        n_species=("common_name", "nunique"),
        n_common=("tier_peak", lambda s: (s == "common").sum()),
        n_uncommon=("tier_peak", lambda s: (s == "uncommon").sum()),
        n_rare=("tier_peak", lambda s: (s == "rare").sum()),
        n_accidental=("tier_peak", lambda s: (s == "accidental").sum()),
        n_resident=("season", lambda s: (s == "留鸟").sum()),
        n_summer=("season", lambda s: (s == "夏候鸟").sum()),
        n_winter=("season", lambda s: (s == "冬候鸟").sum()),
        n_transient=("season", lambda s: (s == "过境/偶见").sum()),
        top5_species=("common_name", top5),
    ).reset_index()

    summ = summ.merge(county_tot, on="county_code", how="left")
    # 「能指望见到」的鸟：峰值概率 ≥ 1%
    core = ann[ann["peak_frequency"] >= 0.01].groupby("county_code")["common_name"] \
              .nunique().rename("n_species_core").reset_index()
    summ = summ.merge(core, on="county_code", how="left")
    summ["n_species_core"] = summ["n_species_core"].fillna(0).astype(int)
    summ["county_name"] = summ["county_code"].map(county_name)
    summ["checklists_per_week"] = (summ["total_checklists"] /
                                   summ["weeks_covered"].replace(0, pd.NA)).round(1)

    summ = summ[["county_code", "county_name", "n_species", "n_species_core",
                 "n_common", "n_uncommon", "n_rare", "n_accidental",
                 "n_resident", "n_summer", "n_winter", "n_transient",
                 "total_checklists", "weeks_covered", "checklists_per_week",
                 "top5_species"]].sort_values("n_species", ascending=False) \
        .reset_index(drop=True)

    return ann, summ


# ---------------- xlsx 输出 ----------------
def write_xlsx(ann, summ, path, min_week_checklists):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from openpyxl.utils import get_column_letter

    thin = Side(style="thin", color="D6DEE8")
    border = Border(thin, thin, thin, thin)
    head_fill = PatternFill("solid", fgColor="2478F4")
    TIER_FILL = {"common": "C8E6C9", "uncommon": "FFF3C4",
                 "rare": "FDD9D6", "accidental": "F6C8C4"}
    SEASON_FILL = {"留鸟": "E9F6EF", "夏候鸟": "FFF6E5",
                   "冬候鸟": "E5F1FF", "过境/偶见": "EDE9FB",
                   "部分留居/不定": "F2F4F7"}

    wb = Workbook()

    def dump(ws, df, fills=None, widths=None, freeze="A2"):
        ws.append(list(df.columns))
        for c in ws[1]:
            c.font = Font(name="Arial", bold=True, color="FFFFFF", size=10)
            c.fill = head_fill
            c.border = border
            c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        for rec in df.itertuples(index=False):
            ws.append(list(rec))
            r = ws.max_row
            for c in ws[r]:
                c.font = Font(name="Arial", size=10)
                c.border = border
                c.alignment = Alignment(vertical="center")
        if fills:
            for col_name, mapping in fills.items():
                if col_name not in df.columns:
                    continue
                j = list(df.columns).index(col_name) + 1
                for i, v in enumerate(df[col_name], start=2):
                    fg = mapping.get(v)
                    if fg:
                        ws.cell(i, j).fill = PatternFill("solid", fgColor=fg)
        for j, w in enumerate(widths or [], 1):
            ws.column_dimensions[get_column_letter(j)].width = w
        ws.freeze_panes = freeze
        ws.row_dimensions[1].height = 30

    ws1 = wb.active
    ws1.title = "县总览"
    dump(ws1, summ,
         widths=[13, 15, 10, 12, 10, 11, 8, 11, 9, 9, 9, 11, 13, 11, 14, 46])

    ws2 = wb.create_sheet("县×鸟种清单")
    dump(ws2, ann,
         fills={"tier_peak": TIER_FILL, "season": SEASON_FILL},
         widths=[13, 15, 26, 28, 12, 8, 8, 13, 10, 10, 13, 10, 10, 11, 11, 11, 13])
    ws2.auto_filter.ref = ws2.dimensions

    ws3 = wb.create_sheet("使用说明")
    notes = [
        ["县 × 鸟种 年度汇总 · 使用说明", ""],
        ["", ""],
        ["数据来源", "Sifar.org & Cornell Lab of Ornithology（展示/分发请署名；非商用可用）"],
        ["上游", "sifar_ebd_pipeline.py 产出的 县×周×鸟种 频率表"],
        ["", ""],
        ["关键字段", ""],
        ["peak_frequency", "全年 48 周里最高的一周的出现概率——即『它最容易见到的时候有多常见』。"],
        ["peak_week / peak_month", "峰值出现在第几周 / 第几月，直接告诉用户『几月来看最合适』。"],
        ["annual_frequency", "全年任意一份清单见到它的比例 = 总检出数 ÷ 该县全年清单总数。"],
        ["", "候鸟会被摊薄，所以排『一年里可能见到什么』看 peak，排『日常最常见』看 annual。"],
        ["weeks_present", "48 周里有多少周出现过（哪怕只有一笔）。大县里噪声多，这个值偏高。"],
        ["weeks_main", f"真正算『在』的周数：频率 ≥ 自身峰值的{int(MAIN_REL*100)}% 且 ≥{MAIN_ABS:.1%}。季节判定用的是它。"],
        ["season", "留鸟 / 夏候鸟 / 冬候鸟 / 过境·偶见 / 部分留居·不定，按 weeks_main + 概率的夏冬分布判定。"],
        ["tier_peak", "按 peak_frequency 分级，用于『这个县一年里可能出现的鸟』这张清单。"],
        ["tier_annual", "按 annual_frequency 分级，更保守，适合做日常告警基线。"],
        ["low_confidence", "该鸟所有出现周的清单数都不足门槛 → 判定不可信，别拿来触发告警。"],
        ["", ""],
        ["分级阈值", "common ≥5% ｜ uncommon 1–5% ｜ rare 0.1–1% ｜ accidental >0–0.1%"],
        ["样本量门槛", f"每周清单数 ≥ {min_week_checklists} 才算可信（可用 --min-week-checklists 调）"],
        ["", ""],
        ["提醒逻辑建议", "查不到该县该鸟 → 最高级别稀有；tier_peak 为 rare/accidental → 告警；"],
        ["", "low_confidence=True → 只做弱提示，不推送。"],
    ]
    for r in notes:
        ws3.append(r)
    ws3.column_dimensions["A"].width = 22
    ws3.column_dimensions["B"].width = 96
    for row in ws3.iter_rows(min_row=1, max_row=ws3.max_row):
        row[0].font = Font(name="Arial", bold=True, size=10)
        row[1].font = Font(name="Arial", size=10)
        row[1].alignment = Alignment(wrap_text=True, vertical="center")
    ws3["A1"].font = Font(name="Arial", bold=True, size=14, color="2478F4")

    wb.save(path)


def main():
    ap = argparse.ArgumentParser(description="县 × 鸟种 年度汇总")
    ap.add_argument("--in", dest="inp", default="ca_rarity.csv", help="上游 rarity 表 CSV")
    ap.add_argument("--out-dir", default=".", help="输出目录")
    ap.add_argument("--min-week-checklists", type=int, default=30,
                    help="某周清单数达到多少才算可信判定（默认 30）")
    ap.add_argument("--county", default=None,
                    help="只打印某个县的清单预览，如 US-CA-085")
    ap.add_argument("--top", type=int, default=20, help="预览打印前几行")
    ap.add_argument("--no-xlsx", action="store_true", help="不生成 xlsx")
    args = ap.parse_args()

    os.makedirs(args.out_dir, exist_ok=True)
    print(f"[1/3] 读入 {args.inp} …")
    df = pd.read_csv(args.inp)
    print(f"      原始行数: {len(df):,}")

    print("[2/3] 按 县×鸟种 汇总全年 …")
    ann, summ = build(df, args.min_week_checklists)

    p_ann = os.path.join(args.out_dir, "county_species_annual.csv")
    p_sum = os.path.join(args.out_dir, "county_summary.csv")
    ann.to_csv(p_ann, index=False, encoding="utf-8-sig")
    summ.to_csv(p_sum, index=False, encoding="utf-8-sig")
    print(f"      -> {p_ann}  ({len(ann):,} 行)")
    print(f"      -> {p_sum}  ({len(summ):,} 个县)")

    if not args.no_xlsx:
        p_x = os.path.join(args.out_dir, "county_species_summary.xlsx")
        try:
            write_xlsx(ann, summ, p_x, args.min_week_checklists)
            print(f"      -> {p_x}")
        except ImportError:
            print("      (跳过 xlsx：pip install openpyxl 后可生成)")

    print("[3/3] 概况")
    print(f"      县数: {summ['county_code'].nunique()}   "
          f"去重鸟种: {ann['common_name'].nunique()}")
    print(f"      每县鸟种数 中位数: {summ['n_species'].median():.0f}   "
          f"最多: {summ['n_species'].max()} ({summ.iloc[0]['county_code']} "
          f"{summ.iloc[0]['county_name']})   最少: {summ['n_species'].min()}")
    print("      季节构成:", ann["season"].value_counts().to_dict())

    if args.county:
        sub = ann[ann["county_code"] == args.county]
        if not len(sub):
            print(f"!! 没有 {args.county} 的数据")
        else:
            nm = sub.iloc[0]["county_name"]
            print(f"\n=== {args.county} {nm} · 全年鸟种 {len(sub)} 种，"
                  f"按峰值概率前 {args.top} ===")
            with pd.option_context("display.max_columns", None, "display.width", 200):
                print(sub.head(args.top)[["common_name", "peak_frequency", "peak_month",
                                          "weeks_main", "season", "tier_peak"]]
                      .to_string(index=False))

    print("\n数据来源 Sifar & eBird.org")


if __name__ == "__main__":
    main()