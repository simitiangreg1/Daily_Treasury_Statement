"""
dts_data_prep.py — Generate dts_data.js for the HTML explorer
==============================================================
Run:  python dts_data_prep.py
"""
import glob, json, os, sys
from datetime import datetime
import pandas as pd

from paths import RAW as DATA_DIR, derived
OUT_FILE = derived("dts_data.js")

print("Loading category CSVs...")
files = sorted(glob.glob(os.path.join(DATA_DIR, "*_categories.csv")))
if not files:
    print("ERROR: No CSV files found in", DATA_DIR)
    sys.exit(1)

df = pd.concat(
    [pd.read_csv(f, parse_dates=["record_date"]) for f in files],
    ignore_index=True,
)
df["transaction_today_amt"] = pd.to_numeric(df["transaction_today_amt"], errors="coerce")

from category_map import filter_excluded
before = len(df)
df = filter_excluded(df)   # exclusions live in category_map.py
print(f"Filtered: {before:,} -> {len(df):,} records")

# Build per-series data
data = {"withdrawals": {}, "deposits": {}}

for tx_type in ["Withdrawals", "Deposits"]:
    key = "withdrawals" if tx_type == "Withdrawals" else "deposits"
    type_df = df[df["transaction_type"] == tx_type]

    # Daily total (for computing shares later)
    total = type_df.groupby("record_date")["transaction_today_amt"].sum().sort_index()
    data[key]["__TOTAL__"] = {
        "dates": total.index.strftime("%Y-%m-%d").tolist(),
        "values": [round(float(v), 1) for v in total.values],
    }

    # Per category (aggregate per day in case of dupes)
    for cat, grp in type_df.groupby("transaction_catg"):
        daily = grp.groupby("record_date")["transaction_today_amt"].sum().sort_index()
        data[key][cat] = {
            "dates": daily.index.strftime("%Y-%m-%d").tolist(),
            "values": [round(float(v), 1) for v in daily.values],
        }

# Metadata
meta = {
    "n_withdrawal_cats": len(data["withdrawals"]) - 1,
    "n_deposit_cats": len(data["deposits"]) - 1,
    "date_range": (
        f"{df['record_date'].min().strftime('%Y-%m-%d')} to "
        f"{df['record_date'].max().strftime('%Y-%m-%d')}"
    ),
    "total_records": len(df),
    "generated": datetime.now().strftime("%Y-%m-%d %H:%M"),
}

output = {"metadata": meta, **data}

print("Writing dts_data.js...")
with open(OUT_FILE, "w", encoding="utf-8") as f:
    f.write("const DTS_DATA = ")
    json.dump(output, f, separators=(",", ":"))
    f.write(";\n")

size_mb = os.path.getsize(OUT_FILE) / (1024 * 1024)
print(f"Done! {size_mb:.1f} MB")
print(f"  {meta['n_withdrawal_cats']} withdrawal categories")
print(f"  {meta['n_deposit_cats']} deposit categories")
print(f"  {meta['date_range']}")
