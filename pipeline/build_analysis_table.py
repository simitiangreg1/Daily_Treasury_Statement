"""
build_analysis_table.py — clean weekly / monthly table of analysis categories
==============================================================================
Reads the lines through store.py (raw store, exclusions applied), maps them with
category_map.json, then sums the lines listed in analysis_categories.json
into named analysis categories. Lines match by raw Treasury name OR canonical name.

Writes (all $ billions, calendar periods, one row per period):
  analysis_weekly.csv    week ending Friday
  analysis_monthly.csv   calendar month
  analysis_breaks.csv    every definition break with its reason, for chart annotations

Columns: period_end, days_in_period, partial (period not fully covered by data),
         then one column per category id, then net_impulse = outlays_total - receipts_total.

Run:  python3 build_analysis_table.py
"""
import glob
import json
import os

import pandas as pd

from category_map import load_map

HERE = os.path.dirname(os.path.abspath(__file__))
from paths import DASHBOARD, derived
import store
CFG = json.load(open(os.path.join(HERE, "analysis_categories.json"), encoding="utf-8"))

df = store.lines()   # raw store, exclusions applied, spellings and Uncollected Funds collapsed

_, cmap = load_map()
canon = df["transaction_catg"].map(lambda n: cmap.get(n, n))
df["canonical"] = canon

first_day, last_day = df["record_date"].min(), df["record_date"].max()
bdays = pd.bdate_range(first_day, last_day)
have = pd.Series(1, index=sorted(df["record_date"].unique()))

daily = {}
for c in CFG["categories"]:
    side = df["transaction_type"] == c["side"]
    if c["lines"] == ["__TOTAL__"]:
        sel = df[side]
    else:
        names = set(c["lines"])
        keep = ~df["transaction_catg"].isin(set(c.get("exclude_lines", [])))
        sel = df[side & keep & (df["transaction_catg"].isin(names) | df["canonical"].isin(names))]
        if sel.empty:
            print(f"  WARNING: {c['id']}: no rows matched {c['lines']}")
    daily[c["id"]] = sel.groupby("record_date")["transaction_today_amt"].sum()

daily = pd.DataFrame(daily).reindex(have.index).fillna(0.0) / 1000.0   # $B, zero on days with no line
daily["net_impulse"] = daily["outlays_total"] - daily["receipts_total"]


def aggregate(freq, label):
    g = daily.resample(freq)
    out = g.sum()
    out.insert(0, "days_in_period", have.resample(freq).sum().reindex(out.index).fillna(0).astype(int))
    # a period is partial when it extends beyond the data's first or last day
    # (holidays are not missing data, so day counts are not compared)
    period_start = out.index - pd.tseries.frequencies.to_offset(freq) + pd.Timedelta(days=1)
    missing_start = [len(pd.bdate_range(ps, first_day - pd.Timedelta(days=1))) > 0 for ps in period_start]
    missing_end = [len(pd.bdate_range(last_day + pd.Timedelta(days=1), pe)) > 0 for pe in out.index]
    out.insert(1, "partial", [int(a or b) for a, b in zip(missing_start, missing_end)])
    out.index.name = "period_end"
    out = out.round(3)
    path = derived(f"analysis_{label}.csv")
    out.to_csv(path)
    print(f"{label}: {len(out)} rows, {out.index[0].date()} -> {out.index[-1].date()}, partial periods: {int(out['partial'].sum())} -> {os.path.basename(path)}")
    return out


weekly = aggregate("W-FRI", "weekly")
monthly = aggregate("ME", "monthly")


breaks = [{"category": c["id"], "label": c["label"], "comparable_from": c.get("comparable_from") or "",
           "date": b["date"], "reason": b["reason"]}
          for c in CFG["categories"] for b in c.get("breaks", [])]
pd.DataFrame(breaks).to_csv(derived("analysis_breaks.csv"), index=False)
print(f"breaks: {len(breaks)} rows -> analysis_breaks.csv")

# JS bundle for fiscal_dashboard.html (browsers block fetch() of local CSVs)
def _table(t):
    return {"period_end": t.index.strftime("%Y-%m-%d").tolist(),
            **{c: [None if pd.isna(v) else float(v) for v in t[c]] for c in t.columns}}
bundle = {
    "generated": pd.Timestamp.now().strftime("%Y-%m-%d %H:%M"),
    "date_range": f"{first_day.date()} to {last_day.date()}",
    "categories": CFG["categories"],
    "derived": CFG.get("derived", []),
    "breaks": breaks,
    "weekly": _table(weekly),
    "monthly": _table(monthly),
}
with open(os.path.join(DASHBOARD, "analysis_data.js"), "w", encoding="utf-8") as f:
    f.write("const ANALYSIS = ")
    json.dump(bundle, f, separators=(",", ":"))
    f.write(";\n")
print(f"analysis_data.js: {os.path.getsize(os.path.join(DASHBOARD, 'analysis_data.js')) / 1024:.0f} KB")

print("\nLast 6 months ($B):")
cols = ["receipts_total", "outlays_total", "net_impulse", "tax_receipts", "tariffs", "health", "interest"]
print(monthly[cols].tail(6).round(1).to_string())
