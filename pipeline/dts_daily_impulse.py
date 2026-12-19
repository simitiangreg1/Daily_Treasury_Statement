"""
dts_daily_impulse.py — Daily fiscal impulse from category_data/
================================================================
Derives the daily deposits / withdrawals / impulse series from the per-category
CSVs instead of re-pulling the API (supersedes dts_daily_pull.py).

impulse = withdrawals - deposits   (positive = net cash injected by Treasury)

Writes:
  dts_daily_2005_2026.csv               date, deposits, withdrawals, impulse
  dts_daily_2005_2026_with_rolling.csv  + impulse_30d, impulse_90d (calendar-day rolling sums)

Run:  python3 dts_daily_impulse.py
"""
import glob
import os

import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
from paths import RAW as DATA_DIR, derived

df = pd.concat(
    [pd.read_csv(f, parse_dates=["record_date"]) for f in sorted(glob.glob(os.path.join(DATA_DIR, "*_categories.csv")))],
    ignore_index=True,
)
df["transaction_today_amt"] = pd.to_numeric(df["transaction_today_amt"], errors="coerce")

daily = (
    df.pivot_table(index="record_date", columns="transaction_type", values="transaction_today_amt", aggfunc="sum", fill_value=0)
    .rename(columns={"Deposits": "deposits", "Withdrawals": "withdrawals"})
    .sort_index()
)
daily.index.name = "date"
daily["impulse"] = daily["withdrawals"] - daily["deposits"]

out = daily[["deposits", "withdrawals", "impulse"]].astype(int)
out.to_csv(derived("dts_daily_2005_2026.csv"))

roll = out.copy()
roll["impulse_30d"] = roll["impulse"].rolling("30D").sum()
roll["impulse_90d"] = roll["impulse"].rolling("90D").sum()
roll.to_csv(derived("dts_daily_2005_2026_with_rolling.csv"))

print(f"{len(out):,} days, {out.index.min().date()} -> {out.index.max().date()}")
print(f"impulse = withdrawals - deposits; annual net ($B):")
print((out["impulse"].groupby(out.index.year).sum() / 1000).round(0).astype(int).to_string())
