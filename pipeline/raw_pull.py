"""
raw_pull.py — Layer 1: exact copy of the DTS tables we use, as Treasury's API returns them
==========================================================================================
Nothing here is cleaned, renamed, filtered or summed. Every row the API returns is kept,
including totals, transfers, public-debt lines and the account split (Fed / Tax & Loan /
Supplementary Financing / TGA). Values stay as the API's strings ("null" stays "null").

Tables (all from api.fiscaldata.treasury.gov, v1/accounting/dts/):
  table2  deposits_withdrawals_operating_cash   Table II   deposits and withdrawals by line
  table1  operating_cash_balance                Table I    opening/closing balance by account
  table6  income_tax_refunds_issued             Table VI   refunds by type

Dropped columns, and only these: record_fiscal_* and record_calendar_* (pure functions of
record_date) and table_nm (the table's name). Checked constant per table before dropping.

Output: data/raw/dts/<table>/<calendar year>.csv, rows sorted for stable git diffs.

Run:
  python3 raw_pull.py           # refresh: re-pull the current and previous calendar year,
                                #   plus any year with no file yet (so a fresh clone gets all)
  python3 raw_pull.py --full    # re-pull every year from 2005
"""
import argparse
import datetime as dt
import os
import sys
import time

import pandas as pd
import requests

from paths import ROOT

BASE = "https://api.fiscaldata.treasury.gov/services/api/fiscal_service/v1/accounting/dts/"
TABLES = {
    "table2": ("deposits_withdrawals_operating_cash",
               ["account_type", "transaction_type", "transaction_catg", "transaction_catg_desc"]),
    "table1": ("operating_cash_balance", ["account_type", "sub_table_name"]),
    "table6": ("income_tax_refunds_issued", ["tax_refund_type", "tax_refund_type_desc"]),
}
FIRST_YEAR = 2005
OUT = os.path.join(ROOT, "data", "raw", "dts")


def get(endpoint, params, tries=6):
    for i in range(tries):
        try:
            r = requests.get(BASE + endpoint, params=params, timeout=90,
                             headers={"User-Agent": "dts-raw-pull"})
            r.raise_for_status()
            return r.json()
        except (requests.RequestException, ValueError) as e:
            if i == tries - 1:
                raise
            wait = 2 ** i
            print(f"    retry in {wait}s ({e.__class__.__name__})", flush=True)
            time.sleep(wait)


def pull_year(endpoint, year):
    rows, page = [], 1
    while True:
        d = get(endpoint, {"filter": f"record_date:gte:{year}-01-01,record_date:lte:{year}-12-31",
                           "sort": "record_date", "page[size]": 10000, "page[number]": page})
        rows.extend(d["data"])
        if len(rows) >= d["meta"]["total-count"]:
            return pd.DataFrame(rows, dtype=str), d["meta"]["total-count"]
        page += 1
        time.sleep(0.2)


def tidy(df, sort_keys):
    drop = [c for c in df.columns if c.startswith(("record_fiscal_", "record_calendar_"))] + ["table_nm"]
    if "table_nm" in df and df["table_nm"].nunique() > 1:
        sys.exit(f"table_nm not constant: {df['table_nm'].unique()}")
    df = df.drop(columns=[c for c in drop if c in df])
    df["_line"] = pd.to_numeric(df["src_line_nbr"], errors="coerce")
    df = df.sort_values(["record_date", "_line"] + sort_keys, kind="stable").drop(columns="_line")
    return df


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--full", action="store_true", help="re-pull every year")
    args = ap.parse_args()
    this_year = dt.date.today().year
    all_years = range(FIRST_YEAR, this_year + 1)

    for name, (endpoint, keys) in TABLES.items():
        os.makedirs(os.path.join(OUT, name), exist_ok=True)
        have = {int(f[:4]) for f in os.listdir(os.path.join(OUT, name)) if f.endswith(".csv")}
        years = [y for y in all_years if args.full or y >= this_year - 1 or y not in have]
        print(f"{name}  ({endpoint})", flush=True)
        for y in years:
            df, total = pull_year(endpoint, y)
            if len(df) != total:
                sys.exit(f"  {y}: got {len(df)} rows, API says {total}")
            if df.empty:
                continue
            df = tidy(df, keys)
            path = os.path.join(OUT, name, f"{y}.csv")
            df.to_csv(path, index=False)
            print(f"  {y}: {len(df):>7,} rows  {df.record_date.min()} .. {df.record_date.max()}", flush=True)


if __name__ == "__main__":
    main()
