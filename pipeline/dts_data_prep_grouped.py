"""
dts_data_prep_grouped.py — Generate dts_data_grouped.js with merged categories
================================================================================
Identical to dts_data_prep.py except old/renamed category names are mapped to
their newest canonical name BEFORE the groupby step, producing continuous
time-series across historical renaming boundaries.

Run:  python dts_data_prep_grouped.py
"""
import glob, json, os, sys
from datetime import datetime
import pandas as pd

from paths import RAW as DATA_DIR, derived
OUT_FILE = derived("dts_data_grouped.js")

# ═══════════════════════════════════════════════════════════════════════════════
#   CATEGORY MAPPING — old/discontinued name  →  current canonical name
#   Applied to BOTH withdrawals and deposits (only matches are remapped).
#   The groupby().sum() that follows will merge the renamed rows automatically.
# ═══════════════════════════════════════════════════════════════════════════════

# The mapping lives in category_map.json (hand-maintained, single source of
# truth). category_map.py loads it and resolves chains. Edit the JSON, not this file.
from category_map import load_map, CHANGE_IN_BALANCE_TARGET, EXCLUDE_CATS, EXCLUDE_RE
MAP_ENTRIES, CATEGORY_MAP = load_map()


# ═══════════════════════════════════════════════════════════════════════════════
#   MAIN PIPELINE
# ═══════════════════════════════════════════════════════════════════════════════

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

# ─── Apply category grouping ──────────────────────────────────────────────
print("\nApplying category groupings...")

# 1) Consolidate "Change in Balance of Uncollected Funds" variants
mask_change = df["transaction_catg"].str.startswith(
    "Change in Balance of Uncollected Funds", na=False
)
n_change = mask_change.sum()
if n_change > 0:
    df.loc[mask_change, "transaction_catg"] = CHANGE_IN_BALANCE_TARGET
    print(f"  Consolidated {n_change:,} 'Change in Balance' rows -> 1 category")

# 2) Chains are already resolved to terminal names by category_map.load_map()

# 3) Apply the main mapping
n_mapped = 0
for old_name, new_name in CATEGORY_MAP.items():
    if old_name == new_name:
        continue
    mask = df["transaction_catg"] == old_name
    count = mask.sum()
    if count > 0:
        df.loc[mask, "transaction_catg"] = new_name
        n_mapped += count
        print(f"  {old_name}  ->  {new_name}  ({count:,} rows)")

print(f"\nTotal rows remapped: {n_mapped:,}")

# ─── Build per-series data (identical to original) ────────────────────────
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

    # Per category (aggregate per day in case of dupes from merged categories)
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
    "exclude_cats": sorted(EXCLUDE_CATS),
    "exclude_re": EXCLUDE_RE,
    "category_map": [{"old": e["old"], "canonical": CATEGORY_MAP[e["old"]], "group": e.get("group", ""), "note": e.get("note", "")} for e in MAP_ENTRIES],
}

output = {"metadata": meta, **data}

print(f"\nWriting {OUT_FILE}...")
with open(OUT_FILE, "w", encoding="utf-8") as f:
    f.write("const DTS_DATA = ")
    json.dump(output, f, separators=(",", ":"))
    f.write(";\n")

size_mb = os.path.getsize(OUT_FILE) / (1024 * 1024)
print(f"Done! {size_mb:.1f} MB")
print(f"  {meta['n_withdrawal_cats']} withdrawal categories")
print(f"  {meta['n_deposit_cats']} deposit categories")
print(f"  {meta['date_range']}")

# category_map.json is the source of truth and is never written by this script.
