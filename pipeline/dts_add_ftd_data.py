"""
dts_add_ftd_data.py — Download the Table IV FTD lump-sum line from FiscalData
=================================================================================
The daily aggregate of ALL federal tax deposits (withheld individual income, FICA,
corporate income, FUTA, excise, railroad retirement) was reported as one line
before the individual breakdown was added on 2023-02-14. Treasury spelled it two
ways over the years:

    "FTD's Received (Table IV)"        2005-10-03 -> 2012-09-28
    "Cash FTD's Received (Table IV)"   2012-10-01 -> 2023-02-13

The current CSVs are missing this data because it was excluded at download time.
This script fetches both spellings from the FiscalData API and appends them to
the appropriate per-year CSV files in category_data/.

Run:  python dts_add_ftd_data.py
"""
import os, time, glob
import requests
import pandas as pd
from datetime import datetime

from paths import RAW as DATA_DIR
BASE_URL  = ("https://api.fiscaldata.treasury.gov/services/api/fiscal_service/"
             "v1/accounting/dts/deposits_withdrawals_operating_cash")

TARGET_CATS = [
    "FTD's Received (Table IV)",        # 2005-10-03 -> 2012-09-28
    "Cash FTD's Received (Table IV)",   # 2012-10-01 -> 2023-02-13
]
PAGE_SIZE  = 10000        # max allowed by the API

# ── Fetch ALL FTD rows from API ───────────────────────────────────────────────
rows = []
for target_cat in TARGET_CATS:
    print(f"Fetching '{target_cat}' from FiscalData API…")
    fetched = 0
    page = 1
    while True:
        params = {
            "fields":       "record_date,transaction_catg,transaction_type,transaction_today_amt",
            "filter":       f"transaction_catg:eq:{target_cat}",
            "sort":         "record_date",
            "page[size]":   PAGE_SIZE,
            "page[number]": page,
        }
        r = requests.get(BASE_URL, params=params, timeout=30)
        r.raise_for_status()
        data = r.json()
        batch = data["data"]
        rows.extend(batch)
        fetched += len(batch)
        total = data["meta"]["total-count"]
        print(f"  page {page}: {len(batch)} rows  ({fetched}/{total})")
        if fetched >= total or not batch:
            break
        page += 1
        time.sleep(0.2)

df_new = pd.DataFrame(rows)
df_new["transaction_today_amt"] = pd.to_numeric(df_new["transaction_today_amt"], errors="coerce")
df_new["record_date"] = pd.to_datetime(df_new["record_date"])

print(f"\nDownloaded {len(df_new):,} rows  "
      f"({df_new['record_date'].min().date()} to {df_new['record_date'].max().date()})")
print(f"  transaction_type values: {df_new['transaction_type'].unique().tolist()}")
print(f"  avg daily amount: ${df_new['transaction_today_amt'].mean():.0f}M")

# ── Append to per-year CSVs ───────────────────────────────────────────────────
# Group new data by fiscal year (Oct–Sep) to match existing CSV naming convention
# The CSVs are named YYYY_categories.csv where YYYY is the calendar year of the
# record_date (we match how the existing CSVs were structured)

df_new["year"] = df_new["record_date"].dt.year   # calendar year
df_new["record_date"] = df_new["record_date"].dt.strftime("%Y-%m-%d")

added_total = 0
for year, grp in df_new.groupby("year"):
    csv_path = os.path.join(DATA_DIR, f"{year}_categories.csv")
    if not os.path.exists(csv_path):
        print(f"  WARNING: {csv_path} not found — skipping {len(grp)} rows for {year}")
        continue

    existing = pd.read_csv(csv_path)

    # Remove any pre-existing FTD rows (safety: avoid duplicates on re-run)
    before = len(existing)
    existing = existing[~existing["transaction_catg"].isin(TARGET_CATS)]
    if before != len(existing):
        print(f"  {year}: removed {before - len(existing)} existing FTD rows")

    # Append new rows
    new_rows = grp[["record_date", "transaction_catg", "transaction_type",
                     "transaction_today_amt"]].copy()
    combined = pd.concat([existing, new_rows], ignore_index=True)
    combined = combined.sort_values(["record_date", "transaction_type", "transaction_catg"], kind="stable").reset_index(drop=True)

    combined.to_csv(csv_path, index=False)
    added_total += len(new_rows)
    print(f"  {year}: appended {len(new_rows):,} FTD rows -> {csv_path}")

print(f"\nDone. Added {added_total:,} rows total across {df_new['year'].nunique()} CSV files.")
print("Next step: re-run pipeline/dts_data_prep.py and pipeline/dts_data_prep_grouped.py")
