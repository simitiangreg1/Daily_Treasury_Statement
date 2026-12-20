"""
category_pull.py — Incremental update to category_data/
=========================================================
Fetches per-category DTS rows from the Treasury FiscalData API and appends
them to the appropriate per-year CSVs in category_data/.

Automatically detects the last date already in the data and only fetches
new records from that point forward. With no data yet (a fresh clone) it
pulls everything from the first DTS in the API, 2005-10-03.

Run:  python3 pipeline/category_pull.py

After this, run:
  python3 pipeline/dts_add_ftd_data.py
  python3 pipeline/dts_data_prep.py
  python3 pipeline/dts_data_prep_grouped.py
"""

import glob
import os
import time

import pandas as pd
import requests

from paths import RAW as DATA_DIR
URL = (
    "https://api.fiscaldata.treasury.gov/services/api/fiscal_service/"
    "v1/accounting/dts/deposits_withdrawals_operating_cash"
)

from category_map import filter_excluded, normalize_names, normalize_key, is_excluded, EXCLUDE_CATS


# ── Find last date already in category_data/ ─────────────────────────────────

FIRST_DATE = "2005-10-01"   # the API's DTS series starts 2005-10-03
os.makedirs(DATA_DIR, exist_ok=True)
files = sorted(glob.glob(os.path.join(DATA_DIR, "*_categories.csv")))

last_dates = []
for f in files:
    df_tmp = pd.read_csv(f, usecols=["record_date"])
    if not df_tmp.empty:
        last_dates.append(df_tmp["record_date"].max())

first_build = not last_dates
if first_build:
    start_date = FIRST_DATE
    print(f"No data in {DATA_DIR} yet: first build, pulling everything.")
else:
    last_date = max(last_dates)
    start_date = (pd.to_datetime(last_date) + pd.Timedelta(days=1)).strftime("%Y-%m-%d")
    print(f"Last date in category_data/: {last_date}")
end_date = pd.Timestamp.now().strftime("%Y-%m-%d")

print(f"Fetching: {start_date} → {end_date}")

if start_date > end_date:
    print("Already up to date. Nothing to fetch.")
    raise SystemExit(0)


# ── Bulk fetch from API ───────────────────────────────────────────────────────

rows = []
page = 1
while True:
    params = {
        "fields": "record_date,transaction_catg,transaction_type,transaction_today_amt",
        "filter": f"record_date:gte:{start_date},record_date:lte:{end_date}",
        "sort": "record_date",
        "page[size]": 10000,
        "page[number]": page,
    }
    r = requests.get(URL, params=params, timeout=30)
    r.raise_for_status()
    data = r.json()
    batch = data["data"]
    rows.extend(batch)
    total = data["meta"]["total-count"]
    print(f"  page {page}: {len(batch)} rows  ({len(rows)}/{total})")
    if len(rows) >= total:
        break
    page += 1
    time.sleep(0.2)

if not rows:
    print("API returned no rows for this date range.")
    raise SystemExit(0)

df = pd.DataFrame(rows)
df["transaction_today_amt"] = pd.to_numeric(df["transaction_today_amt"], errors="coerce")


# ── Normalise spellings against existing data, then warn, then filter ─────────
# Existing spelling wins for any name that matches an existing one on the
# case/whitespace/dash-insensitive key (B9). Warn about genuinely new names BEFORE
# the exclusion filter so a new Table III/V variant is not dropped silently (E8).

cols = ["record_date", "transaction_catg", "transaction_type"]
existing = (pd.concat([pd.read_csv(f, usecols=cols) for f in files], ignore_index=True)
            if files else pd.DataFrame(columns=cols))
prefer = {(t, normalize_key(n)): n for t, n in existing[["transaction_type", "transaction_catg"]].drop_duplicates().itertuples(index=False)}
df, changes = normalize_names(df, prefer=prefer)
for old, new in sorted(changes.items()):
    print(f"  spelling normalised: {old!r} -> {new!r}")

# Lines already on the exclusion list are known, not new (they are never stored, so
# they would otherwise be reported on every run). Regex-only matches still warn (E8).
existing_cats = set(existing["transaction_catg"].unique()) | EXCLUDE_CATS
new_cats = set(df["transaction_catg"].unique()) - existing_cats
if first_build:
    print(f"\nFirst build: {len(new_cats)} line names taken as Treasury currently spells them.")
elif new_cats:
    print(f"\n⚠  NEW CATEGORIES not seen in existing data ({len(new_cats)}):")
    for c in sorted(new_cats):
        print(f"    {c}" + ("   [will be EXCLUDED]" if is_excluded(c) else ""))
    print("  → Check reference/DTS/DailyTreasuryStatement_Announcements.xlsx and update")
    print("    category_map.json if these are renames of existing categories.\n")
else:
    print("\n✓  No new category names — all match existing data.")

before = len(df)
df = filter_excluded(df)
print(f"Filtered {before:,} → {len(df):,} rows")


# ── Append to per-year CSVs ───────────────────────────────────────────────────

df["year"] = df["record_date"].str[:4]
added_total = 0

for year, grp in df.groupby("year"):
    csv_path = os.path.join(DATA_DIR, f"{year}_categories.csv")
    new_rows = grp[["record_date", "transaction_catg", "transaction_type", "transaction_today_amt"]]

    if os.path.exists(csv_path):
        existing = pd.read_csv(csv_path)
        # Drop any rows whose dates overlap (safe to re-run)
        existing = existing[~existing["record_date"].isin(new_rows["record_date"].unique())]
        combined = pd.concat([existing, new_rows], ignore_index=True)
    else:
        print(f"  Creating new file for {year}")
        combined = new_rows.copy()

    combined = combined.sort_values(["record_date", "transaction_type", "transaction_catg"], kind="stable").reset_index(drop=True)
    combined.to_csv(csv_path, index=False)
    added_total += len(new_rows)
    print(f"  {year}: appended {len(new_rows):,} rows → {os.path.basename(csv_path)}")

print(f"\nDone. Added {added_total:,} rows across {df['year'].nunique()} year file(s).")
print("\nNext steps:")
print("  python3 pipeline/dts_add_ftd_data.py")
print("  python3 pipeline/dts_data_prep.py")
print("  python3 pipeline/dts_data_prep_grouped.py")
