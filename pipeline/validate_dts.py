"""
validate_dts.py — Reconcile category_data/ against Treasury's official totals
==============================================================================
Treasury publishes an official daily total on the DTS (the 'null' category
line, available from 2022-04-18 when the format changed). Identity, verified
empirically on sample dates across eras:

    official_total = sum(category rows) + Public Debt Cash Issues/Redemp.

Our CSVs contain the category rows (incl. the injected FTD series, which IS
part of Table II's official total during Apr 2022 - Feb 2023) but not the
public debt rows, so those are fetched from the API here.

Each DTS line is rounded to $1M, so with ~100 lines a few $M of rounding
drift per day is expected. Tolerance is set accordingly.

Checks:
  1. Per-day, per-side: |official - (csv_sum + debt)| <= tolerance
  2. Completeness: no business days present in official data but missing from CSVs
  3. Invariant: raw and grouped JS files have identical daily totals
     (the category mapping must never change amounts, only labels)

Run:  python3 validate_dts.py
"""
import glob
import json
import os
import time

import pandas as pd
import requests

BASE = os.path.dirname(os.path.abspath(__file__))
from paths import RAW as DATA_DIR, derived
URL = ("https://api.fiscaldata.treasury.gov/services/api/fiscal_service/"
       "v1/accounting/dts/deposits_withdrawals_operating_cash")

TOLERANCE = 15  # $M — line-level rounding accumulation; observed drift is 1-4

DEBT_NAMES = [
    "Public Debt Cash Issues (Table III-B)",
    "Public Debt Cash Redemp. (Table III-B)",
    "Public Debt Cash Issues (Table IIIB)",
    "Public Debt Cash Redemp. (Table IIIB)",
]


def fetch_series(filter_expr, label):
    rows, page = [], 1
    while True:
        r = requests.get(URL, params={
            "fields": "record_date,transaction_catg,transaction_type,transaction_today_amt",
            "filter": filter_expr,
            "sort": "record_date", "page[size]": 10000, "page[number]": page,
        }, timeout=60)
        r.raise_for_status()
        d = r.json()
        rows.extend(d["data"])
        if len(rows) >= d["meta"]["total-count"]:
            break
        page += 1
        time.sleep(0.2)
    df = pd.DataFrame(rows)
    if not df.empty:
        df["transaction_today_amt"] = pd.to_numeric(df["transaction_today_amt"], errors="coerce")
    print(f"  {label}: {len(df):,} rows")
    return df


# ── 1. Load local category data ───────────────────────────────────────────────
print("Loading category_data/ ...")
files = sorted(glob.glob(os.path.join(DATA_DIR, "*_categories.csv")))
df = pd.concat([pd.read_csv(f) for f in files], ignore_index=True)
df["transaction_today_amt"] = pd.to_numeric(df["transaction_today_amt"], errors="coerce")
local = (df.groupby(["record_date", "transaction_type"])["transaction_today_amt"]
           .sum().unstack())
print(f"  {len(local):,} days, {local.index.min()} to {local.index.max()}")

# ── 2. Fetch official totals and debt rows ────────────────────────────────────
print("Fetching official totals (null lines) ...")
official_df = fetch_series("transaction_catg:eq:null", "official totals")
official = (official_df.groupby(["record_date", "transaction_type"])["transaction_today_amt"]
                       .sum().unstack())

print("Fetching public debt cash rows ...")
debt_frames = [fetch_series(f"transaction_catg:eq:{n}", n) for n in DEBT_NAMES]
debt_df = pd.concat([f for f in debt_frames if not f.empty], ignore_index=True)
debt = (debt_df.groupby(["record_date", "transaction_type"])["transaction_today_amt"]
               .sum().unstack())

# ── 3. Reconcile per day, per side ────────────────────────────────────────────
print("\n" + "=" * 70)
print("CHECK 1 — official total vs csv_sum + debt   (from 2022-04-18)")
print("=" * 70)

check_days = official.index  # null era only
missing_days = sorted(set(check_days) - set(local.index))
common = sorted(set(check_days) & set(local.index))

failures = []
diffs_all = []
for day in common:
    for side in ["Deposits", "Withdrawals"]:
        off = official.loc[day, side]
        loc = local.loc[day, side] if not pd.isna(local.loc[day, side]) else 0
        dbt = debt.loc[day, side] if day in debt.index and not pd.isna(debt.loc[day, side]) else 0
        diff = off - (loc + dbt)
        diffs_all.append(abs(diff))
        if abs(diff) > TOLERANCE:
            failures.append((day, side, off, loc, dbt, diff))

print(f"Days checked: {len(common):,}  ({common[0]} to {common[-1]})")
print(f"Max |diff|: {max(diffs_all):.0f}M   mean: {sum(diffs_all)/len(diffs_all):.1f}M   tolerance: {TOLERANCE}M")

if failures:
    print(f"\nFAIL — {len(failures)} day-sides exceed tolerance:")
    print(f"{'date':<12} {'side':<12} {'official':>10} {'csv_sum':>10} {'debt':>10} {'diff':>8}")
    for day, side, off, loc, dbt, diff in failures[:25]:
        print(f"{day:<12} {side:<12} {off:>10.0f} {loc:>10.0f} {dbt:>10.0f} {diff:>8.0f}")
    if len(failures) > 25:
        print(f"  ... and {len(failures) - 25} more")
else:
    print("PASS — every day reconciles to the official Treasury total.")

if missing_days:
    print(f"\nWARNING — {len(missing_days)} days in official data but missing from CSVs:")
    for d in missing_days[:10]:
        print(f"  {d}")
else:
    print("Completeness: no missing days.")

# ── 4. Invariant: raw vs grouped totals identical ─────────────────────────────
print("\n" + "=" * 70)
print("CHECK 2 — raw vs grouped JS daily totals (mapping must preserve sums)")
print("=" * 70)


def load_js_totals(path):
    with open(path) as f:
        d = json.loads(f.read().split("= ", 1)[1].rstrip().rstrip(";"))
    return {side: d[side]["__TOTAL__"] for side in ("withdrawals", "deposits")}


raw_t = load_js_totals(derived("dts_data.js"))
grp_t = load_js_totals(derived("dts_data_grouped.js"))

ok = True
for side in ("withdrawals", "deposits"):
    if raw_t[side] == grp_t[side]:
        print(f"  {side}: identical ({len(raw_t[side]['dates']):,} days)")
    else:
        ok = False
        ra, ga = raw_t[side], grp_t[side]
        if ra["dates"] != ga["dates"]:
            print(f"  {side}: FAIL — date axes differ")
        else:
            bad = [(d, a, b) for d, a, b in zip(ra["dates"], ra["values"], ga["values"]) if a != b]
            print(f"  {side}: FAIL — {len(bad)} days differ, first: {bad[0]}")
print("PASS — grouping preserves totals." if ok else "FAIL — see above.")

# Non-zero exit on any failure, so refresh.py stops here.
if failures or not ok:
    raise SystemExit(1)
