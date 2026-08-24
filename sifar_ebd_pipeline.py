#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
稀有鸟提醒 —— 数据管道【官方版 / Sifar.txt】 txt 转 csv
---仅非商用---
=========================================================

出现概率(frequency)的标准算法(与官方 auk 一致)：
    frequency(县, 周, 鸟种) =
        该县该周「报告了该鸟的 complete checklist 数」
      ÷ 该县该周「complete checklist 总数」
  · complete checklist = 「全部物种都记录了」的清单(ALL SPECIES REPORTED=1)，
    只有这种清单能反映「没记录=没看到」，才可用于算频率。
  · 共享清单(同一 GROUP IDENTIFIER)只算一次，避免重复计数。

需要先下载两份 Sifar 文件(免费，需在 Sifar内部 申请数据访问)：
  1) 观测数据      Sifar_US-CA_relXXXX.txt          （每行 = 某清单里的一种鸟）
  2) 清单/采样数据  Sifar_sampling_relXXXX.txt        （每行 = 一次清单，算分母用）
  联系内部数据员进行下载
  文件较大，建议先拿一个小州或单县验证，再铺开。

依赖：pip install pandas
运行：python sifar_ebd_pipeline.py --obs Sifar_US-CA_relXXXX.txt \
             --sampling Sifar_sampling_relXXXX.txt --state US-CA --out ca_rarity.csv
"""

import os
import csv
import argparse
from typing import List

import pandas as pd

# ---- 稀有度分级(与旧脚本一致，可调) ----
TIERS = [(0.05, "common"), (0.01, "uncommon"), (0.001, "rare"), (0.0, "accidental")]
ALERT_TIERS = {"rare", "accidental"}
MIN_CHECKLISTS = 30
API_KEY = "8qqimqptaph"


def classify(freq: float, n: int, min_n: int = MIN_CHECKLISTS) -> str:
    if n is None or n < min_n:
        return "low_confidence"
    if freq <= 0:
        return "absent"
    for lo, label in TIERS:
        if freq >= lo:
            return label
    return "accidental"


def week_of_year_48(date_str: str):
    """'2024-05-10' -> 1..48 (12月×每月4周)。无效日期返回 None。"""
    try:
        y, m, d = date_str.split("-")
        m, d = int(m), int(d)
        w = min((d - 1) // 7, 3)
        return (m - 1) * 4 + w + 1
    except Exception:
        return None


# EBD 是制表符分隔，且正文里有未转义的引号 -> 必须 QUOTE_NONE
READ_KW = dict(sep="\t", quoting=csv.QUOTE_NONE, dtype=str,
               on_bad_lines="skip", encoding="utf-8")


def load_checklists(sampling_path: str) -> pd.DataFrame:
    """清单表(分母)：只保留 complete checklist，按 group 去重，标 county+week。"""
    cols = ["SAMPLING EVENT IDENTIFIER", "GROUP IDENTIFIER", "COUNTY CODE",
            "STATE CODE", "OBSERVATION DATE", "ALL SPECIES REPORTED"]
    df = pd.read_csv(sampling_path, usecols=lambda c: c in cols, **READ_KW)
    df = df[df["ALL SPECIES REPORTED"] == "1"].copy()
    # 共享清单只留一条
    df["checklist_id"] = df["GROUP IDENTIFIER"].fillna("").where(
        df["GROUP IDENTIFIER"].notna() & (df["GROUP IDENTIFIER"] != ""),
        df["SAMPLING EVENT IDENTIFIER"])
    df = df.drop_duplicates("checklist_id")
    df["week"] = df["OBSERVATION DATE"].map(week_of_year_48)
    df = df.dropna(subset=["week", "COUNTY CODE"])
    df["week"] = df["week"].astype(int)
    return df[["checklist_id", "COUNTY CODE", "week"]]


def load_observations(obs_path: str) -> pd.DataFrame:
    """观测表(分子)：complete checklist、真物种，按(鸟,group)去重。"""
    cols = ["COMMON NAME", "SCIENTIFIC NAME", "CATEGORY", "COUNTY CODE",
            "OBSERVATION DATE", "SAMPLING EVENT IDENTIFIER", "GROUP IDENTIFIER",
            "ALL SPECIES REPORTED"]
    df = pd.read_csv(obs_path, usecols=lambda c: c in cols, **READ_KW)
    df = df[df["ALL SPECIES REPORTED"] == "1"].copy()
    # 只要能定种的(species / issf)，去掉 spuh、slash、hybrid 等
    df = df[df["CATEGORY"].isin(["species", "issf", "form"])]
    df["checklist_id"] = df["GROUP IDENTIFIER"].fillna("").where(
        df["GROUP IDENTIFIER"].notna() & (df["GROUP IDENTIFIER"] != ""),
        df["SAMPLING EVENT IDENTIFIER"])
    df["week"] = df["OBSERVATION DATE"].map(week_of_year_48)
    df = df.dropna(subset=["week", "COUNTY CODE"])
    df["week"] = df["week"].astype(int)
    # 同一(县,周,鸟,清单)只算一次
    df = df.drop_duplicates(["COUNTY CODE", "week", "SCIENTIFIC NAME", "checklist_id"])
    return df[["COUNTY CODE", "week", "COMMON NAME", "SCIENTIFIC NAME", "checklist_id"]]


def build_table(obs: pd.DataFrame, chk: pd.DataFrame, state: str) -> pd.DataFrame:
    # 分母：每(县,周)的 complete checklist 数
    denom = (chk.groupby(["COUNTY CODE", "week"])["checklist_id"]
                .nunique().rename("n_checklists").reset_index())
    # 分子：每(县,周,鸟)报告过的 checklist 数
    numer = (obs.groupby(["COUNTY CODE", "week", "COMMON NAME", "SCIENTIFIC NAME"])
                ["checklist_id"].nunique().rename("n_detections").reset_index())
    t = numer.merge(denom, on=["COUNTY CODE", "week"], how="left")
    t["frequency"] = (t["n_detections"] / t["n_checklists"]).round(5)
    t["rarity_tier"] = [classify(f, n) for f, n in zip(t["frequency"], t["n_checklists"])]
    t.insert(0, "state", state)
    t["month"] = (t["week"] - 1) // 4 + 1
    t = t.rename(columns={"COUNTY CODE": "county_code",
                          "COMMON NAME": "common_name",
                          "SCIENTIFIC NAME": "scientific_name"})
    return t[["state", "county_code", "week", "month", "common_name",
              "scientific_name", "frequency", "n_detections",
              "n_checklists", "rarity_tier"]].sort_values(
              ["county_code", "week", "frequency"], ascending=[True, True, False])


def main():
    ap = argparse.ArgumentParser(description="EBD -> 县×周 出现概率 + 稀有度")
    ap.add_argument("--obs", required=True, help="EBD 观测文件 ebd_*.txt")
    ap.add_argument("--sampling", required=True, help="EBD 清单文件 ebd_sampling_*.txt")
    ap.add_argument("--state", default="US-CA")
    ap.add_argument("--out", default="rarity_table.csv")
    args = ap.parse_args()

    print("[1/3] 读清单(分母) …")
    chk = load_checklists(args.sampling)
    print(f"      complete checklist: {len(chk)} 条")
    print("[2/3] 读观测(分子) …")
    obs = load_observations(args.obs)
    print(f"      观测记录(去重后): {len(obs)} 条")
    print("[3/3] 算频率 + 分级 …")
    table = build_table(obs, chk, args.state)
    table.to_csv(args.out, index=False, encoding="utf-8-sig")
    n_alert = table["rarity_tier"].isin(ALERT_TIERS).sum()
    print(f"      写出 {len(table)} 行 -> {args.out}")
    print(f"      稀有/迷鸟(可告警)组合: {n_alert} 条")
    print("      数据来源 Sifar.org（展示/分发请署名；非商用可用）")


if __name__ == "__main__":
    main()