"""
build_analysis_table.py — clean weekly / monthly table of analysis categories
==============================================================================
Reads category_data/*.csv, applies the exclusions and category_map.json exactly as
dts_data_prep_grouped.py does, then sums the lines listed in analysis_categories.json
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

from category_map import filter_excluded, load_map, CHANGE_IN_BALANCE_PREFIX, CHANGE_IN_BALANCE_TARGET

HERE = os.path.dirname(os.path.abspath(__file__))
from paths import RAW as DATA_DIR, DASHBOARD, derived
CFG = json.load(open(os.path.join(HERE, "analysis_categories.json"), encoding="utf-8"))

df = pd.concat([pd.read_csv(f, parse_dates=["record_date"]) for f in sorted(glob.glob(os.path.join(DATA_DIR, "*_categories.csv")))],
               ignore_index=True)
df["transaction_today_amt"] = pd.to_numeric(df["transaction_today_amt"], errors="coerce")
df = filter_excluded(df)

_, cmap = load_map()
canon = df["transaction_catg"].map(lambda n: cmap.get(n, n))
canon = canon.where(~canon.str.startswith(CHANGE_IN_BALANCE_PREFIX), CHANGE_IN_BALANCE_TARGET)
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
        sel = df[side & (df["transaction_catg"].isin(names) | df["canonical"].isin(names))]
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


# ── Derived, monthly-only: estimated T-bill discount interest ─────────────────
# avg bills outstanding (MSPD table 1) x avg bill rate (avg_interest_rates v2) / 12.
# Pulled live; cached to interest_bills_est_monthly.csv so rebuilds work offline.
CACHE = derived("interest_bills_est_monthly.csv")


def _pull(url, flt, fields):
    import requests
    rows, page = [], 1
    while True:
        r = requests.get(url, params={"fields": fields, "filter": flt, "sort": "record_date", "page[size]": 10000, "page[number]": page}, timeout=60)
        r.raise_for_status()
        d = r.json(); rows += d["data"]
        if len(rows) >= d["meta"]["total-count"] or not d["data"]:
            return pd.DataFrame(rows)
        page += 1


def bills_estimate():
    base = "https://api.fiscaldata.treasury.gov/services/api/fiscal_service/"
    try:
        out = _pull(base + "v1/debt/mspd/mspd_table_1", "security_type_desc:eq:Marketable,security_class_desc:eq:Bills", "record_date,total_mil_amt")
        rate = _pull(base + "v2/accounting/od/avg_interest_rates", "security_type_desc:eq:Marketable,security_desc:eq:Treasury Bills", "record_date,avg_interest_rate_amt")
        out["record_date"] = pd.to_datetime(out["record_date"]); rate["record_date"] = pd.to_datetime(rate["record_date"])
        m = (out.set_index("record_date")["total_mil_amt"].astype(float).resample("ME").mean().to_frame("bills_outstanding_B") / 1000.0)
        m["bill_rate_pct"] = rate.set_index("record_date")["avg_interest_rate_amt"].astype(float).resample("ME").mean()
        m["interest_bills_est"] = m["bills_outstanding_B"] * m["bill_rate_pct"] / 100.0 / 12.0
        m.index.name = "period_end"
        m.round(3).to_csv(CACHE)
        print(f"bill-discount estimate: pulled {len(m)} months ({m.index.min().date()} -> {m.index.max().date()}), cached")
    except Exception as e:  # offline: fall back to the cache
        if not os.path.exists(CACHE):
            raise
        m = pd.read_csv(CACHE, parse_dates=["period_end"]).set_index("period_end")
        print(f"bill-discount estimate: API unavailable ({e.__class__.__name__}), using cache ({len(m)} months)")
    return m["interest_bills_est"]


# ── Monthly accrual interest book from the Interest Expense dataset ────────────
# Treasury's booked interest expense on the debt (ACCRUAL basis), by security:
#   interest_public_accrual  — all public-held issues (notes, bonds, bills, TIPS,
#                              FRN, savings, SLGS; incl. amortized discount/premium)
#   interest_bills_actual    — the ACTUAL Treasury-bill amortized-discount line
#                              (the booked version of the interest_bills_est estimate)
#   interest_intragov        — Government Account Series = intragovernmental interest
#   interest_expense_total   — grand total ~= "interest expense on the debt outstanding"
# Monthly, back to 2010-05; cached to interest_expense_monthly.csv for offline rebuilds.
IE_CACHE = derived("interest_expense_monthly.csv")
IE_URL = "https://api.fiscaldata.treasury.gov/services/api/fiscal_service/v2/accounting/od/interest_expense"


def interest_expense_series():
    import requests
    try:
        rows, page = [], 1
        while True:
            r = requests.get(IE_URL, params={"fields": "record_date,expense_catg_desc,expense_type_desc,month_expense_amt",
                                             "sort": "record_date", "page[size]": 10000, "page[number]": page}, timeout=60)
            r.raise_for_status(); d = r.json(); rows += d["data"]
            if len(rows) >= d["meta"]["total-count"] or not d["data"]:
                break
            page += 1
        ie = pd.DataFrame(rows)
        ie["record_date"] = pd.to_datetime(ie["record_date"])
        ie["amt"] = pd.to_numeric(ie["month_expense_amt"], errors="coerce") / 1e9  # $B, monthly
        ie.to_csv(IE_CACHE, index=False)
        print(f"interest_expense: pulled {len(ie):,} rows ({ie['record_date'].min().date()} -> {ie['record_date'].max().date()}), cached")
    except Exception as e:  # offline: fall back to the cache
        if not os.path.exists(IE_CACHE):
            raise
        ie = pd.read_csv(IE_CACHE, parse_dates=["record_date"])
        print(f"interest_expense: API unavailable ({e.__class__.__name__}), using cache ({ie['record_date'].nunique()} months)")
    gas = ie["expense_catg_desc"].str.contains("GOVT ACCOUNT")
    pub = ie["expense_catg_desc"].str.contains("PUBLIC ISSUES")
    bills = pub & (ie["expense_type_desc"] == "Treasury Bills")
    g = lambda mask: ie[mask].groupby("record_date")["amt"].sum()
    out = pd.DataFrame({"interest_intragov": g(gas), "interest_public_accrual": g(pub), "interest_bills_actual": g(bills)})
    out["interest_expense_total"] = out["interest_intragov"] + out["interest_public_accrual"]
    return out


monthly["interest_bills_est"] = bills_estimate().reindex(monthly.index)
monthly["interest_total_est"] = (monthly["interest"] + monthly["interest_bills_est"]).round(3)
monthly["interest_bills_est"] = monthly["interest_bills_est"].round(3)

ie = interest_expense_series().reindex(monthly.index)
monthly["interest_intragov"] = ie["interest_intragov"].round(3)          # GAS = intragovernmental (actual)
monthly["interest_bills_actual"] = ie["interest_bills_actual"].round(3)  # actual bill discount (cf. interest_bills_est)
monthly["interest_expense_total"] = ie["interest_expense_total"].round(3)  # authoritative accrual gross (~$1.22T FY25)
monthly["interest_gross_est"] = (monthly["interest_total_est"] + monthly["interest_intragov"]).round(3)  # DTS-cash hybrid gross

for c in ("interest_bills_est", "interest_total_est", "interest_intragov",
          "interest_bills_actual", "interest_expense_total", "interest_gross_est"):
    weekly[c] = None
monthly.to_csv(derived("analysis_monthly.csv"))
weekly.to_csv(derived("analysis_weekly.csv"))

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
cols = ["receipts_total", "outlays_total", "net_impulse", "tax_receipts", "tariffs", "health", "interest", "interest_bills_est", "interest_total_est"]
print(monthly[cols].tail(6).round(1).to_string())

print("\nInterest stack — calendar-year totals ($B):")
icols = ["interest", "interest_bills_est", "interest_bills_actual", "interest_total_est",
         "interest_intragov", "interest_expense_total", "interest_gross_est"]
cy = monthly[icols].groupby(monthly.index.year).sum()
print(cy.loc[cy.index >= 2022].round(1).to_string())
# reconciliation: estimated vs actual bill discount, and the two gross measures
chk = monthly.dropna(subset=["interest_expense_total"])
if len(chk):
    yr = chk.index.year.max() - 1  # last full calendar year
    row = monthly[monthly.index.year == yr][icols].sum()
    print(f"\nCY{yr} check:  bill discount est ${row.interest_bills_est:,.0f}B vs actual ${row.interest_bills_actual:,.0f}B"
          f"  |  gross: accrual-total ${row.interest_expense_total:,.0f}B vs cash-hybrid ${row.interest_gross_est:,.0f}B")
