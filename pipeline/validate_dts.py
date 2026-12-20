"""
validate_dts.py — reconcile our lines against Treasury's own daily totals
=========================================================================
Treasury publishes an official daily total per side (from 2022-04-18, when the
format changed). raw_pull.py stores it with every other row, so this check needs
no extra download. Identity, verified across eras:

    official_total = sum(our lines, after exclusions) + Public Debt Cash Issues/Redemp.

Each DTS line is rounded to $1M, so with ~100 lines a few $M of rounding drift per
day is expected; tolerance is set accordingly.

Checks (any failure exits 1, so refresh.py stops before the analysis table):
  1. Per day, per side: |official - (lines + debt)| <= tolerance
  2. Completeness: no day with an official total is missing from our lines
  3. The rename map only relabels: daily totals identical before and after mapping
Report only (never fails): line names Treasury started using in the last 120 days
that no config file mentions yet, so they can be mapped.

Run:  python3 validate_dts.py
"""
import re

import pandas as pd

import store
from category_map import EXCLUDE_CATS, EXCLUDE_RE, load_map, load_entries, normalize_key

TOLERANCE = 15  # $M; observed max drift 9 (rounding of ~100 lines at $1M each)
DEBT_RE = r"^Public Debt Cash (Issues|Redemp\.) \(Table III-?B\)$"

print("Loading lines from the raw store ...")
everything = store.lines(include_excluded=True)
ours = store.lines()
local = ours.groupby(["record_date", "transaction_type"])["transaction_today_amt"].sum().unstack()
debt = (everything[everything["transaction_catg"].str.match(DEBT_RE)]
        .groupby(["record_date", "transaction_type"])["transaction_today_amt"].sum().unstack())
official = store.official_totals()
print(f"  {len(local):,} days, {local.index.min().date()} to {local.index.max().date()}; "
      f"official totals on {len(official):,} days")

# ── 1-2. Reconcile per day, per side ──────────────────────────────────────────
print("\n" + "=" * 70)
print("CHECK 1 — official total vs our lines + debt   (from 2022-04-18)")
print("=" * 70)
missing_days = sorted(set(official.index) - set(local.index))
common = sorted(set(official.index) & set(local.index))
failures, diffs_all = [], []
for day in common:
    for side in ("Deposits", "Withdrawals"):
        off = official.loc[day, side]
        loc = local.loc[day, side] if pd.notna(local.loc[day, side]) else 0
        dbt = debt.loc[day, side] if day in debt.index and pd.notna(debt.loc[day, side]) else 0
        diff = off - (loc + dbt)
        diffs_all.append(abs(diff))
        if abs(diff) > TOLERANCE:
            failures.append((day.date(), side, off, loc, dbt, diff))

print(f"Days checked: {len(common):,}  ({common[0].date()} to {common[-1].date()})")
print(f"Max |diff|: {max(diffs_all):.0f}M   mean: {sum(diffs_all)/len(diffs_all):.1f}M   tolerance: {TOLERANCE}M")
if failures:
    print(f"\nFAIL — {len(failures)} day-sides exceed tolerance:")
    print(f"{'date':<12} {'side':<12} {'official':>10} {'lines':>10} {'debt':>10} {'diff':>8}")
    for day, side, off, loc, dbt, diff in failures[:25]:
        print(f"{str(day):<12} {side:<12} {off:>10.0f} {loc:>10.0f} {dbt:>10.0f} {diff:>8.0f}")
else:
    print("PASS — every day reconciles to the official Treasury total.")
if missing_days:
    print(f"\nFAIL — {len(missing_days)} days have an official total but no lines:", [d.date() for d in missing_days[:10]])
else:
    print("Completeness: no missing days.")

# ── 3. The map only relabels ──────────────────────────────────────────────────
print("\n" + "=" * 70)
print("CHECK 2 — daily totals before vs after applying category_map.json")
print("=" * 70)
_, cmap = load_map()
mapped = ours.assign(transaction_catg=ours["transaction_catg"].map(lambda n: cmap.get(n, n)))
before = ours.groupby(["record_date", "transaction_type"])["transaction_today_amt"].sum()
after = mapped.groupby(["record_date", "transaction_type"])["transaction_today_amt"].sum()
ok = before.index.equals(after.index) and (before - after).abs().max() == 0
print("PASS — mapping preserves every daily total." if ok else "FAIL — mapping changed a daily total.")

# ── Report: new line names ────────────────────────────────────────────────────
known = {normalize_key(n) for e in load_entries() for n in (e["old"], e["canonical"])}
first_seen = everything.groupby("transaction_catg")["record_date"].min()
recent = first_seen[first_seen > everything["record_date"].max() - pd.Timedelta(days=120)]
new = [n for n in recent.index if normalize_key(n) not in known and n not in EXCLUDE_CATS]
print("\n" + "=" * 70)
print("NEW LINE NAMES (first used in the last 120 days, not in category_map.json)")
print("=" * 70)
if new:
    for n in sorted(new):
        flag = "   [matches the exclusion pattern: check it is really debt/transfer]" if re.search(EXCLUDE_RE, n) else ""
        print(f"  {recent[n].date()}  {n}{flag}")
    print("  -> If any is a rename of an existing line, add it to category_map.json.")
else:
    print("  none")

# Non-zero exit on any failure, so refresh.py stops here.
if failures or missing_days or not ok:
    raise SystemExit(1)
