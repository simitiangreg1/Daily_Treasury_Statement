"""
store.py — the one way into the data
=====================================
Every build and check step reads DTS lines through this module. It reads the raw
layer written by raw_pull.py (data/raw/dts/table2/<year>.csv: Table II exactly as
Treasury's API returns it) and applies, in one place, the only clean-up that
happens before mapping:

  1. Treasury's own daily totals (account_type "... Total Deposits/Withdrawals",
     from 2022-04-18) are set aside: they are the ground truth, not a line.
  2. Sub-lines (transaction_catg_desc, e.g. the parts of "Other Withdrawals"
     before 2023) and accounts (Federal Reserve / Tax and Loan / TGA ...) are
     summed into one value per date, side and line.
  3. Spelling: names that differ only by case, spacing or dash type are one
     line. The spelling used in the hand-edited config files wins; otherwise the
     latest spelling Treasury used.
  4. "Change in Balance of Uncollected Funds (closing balance $ N)": Treasury put
     the day's closing balance into the line's NAME, which made 304 "lines" out of
     one. They are one line, "Change in Balance of Uncollected Funds".

The raw files themselves are never modified: they stay an exact copy of the API.

Functions
  lines(include_excluded=False) -> DataFrame record_date, transaction_type,
        transaction_catg, transaction_today_amt ($M). By default without the lines
        on the exclusion list (category_map.py); with include_excluded=True, with
        them (validate_dts needs the debt lines).
  official_totals() -> DataFrame indexed by record_date, columns Deposits,
        Withdrawals: Treasury's published daily totals.
  last_date() -> latest record_date in the raw layer, or None.
"""
import glob
import json
import os
from functools import lru_cache

import pandas as pd

from category_map import (CHANGE_IN_BALANCE_PREFIX, CHANGE_IN_BALANCE_TARGET,
                          filter_excluded, load_entries, normalize_key)
from paths import CHECKS, RAW_DTS, config

TABLE2 = os.path.join(RAW_DTS, "table2")
TOTAL_ACCOUNTS = ("Treasury General Account Total Deposits", "Treasury General Account Total Withdrawals")


@lru_cache(maxsize=1)
def _raw():
    files = sorted(glob.glob(os.path.join(TABLE2, "*.csv")))
    if not files:
        raise SystemExit(f"No raw data in {TABLE2}. Run pipeline/raw_pull.py first.")
    t = pd.concat([pd.read_csv(f, dtype=str, keep_default_na=False) for f in files], ignore_index=True)
    t["transaction_today_amt"] = pd.to_numeric(t["transaction_today_amt"].replace("null", None), errors="coerce")
    t["record_date"] = pd.to_datetime(t["record_date"])
    return t


def _config_spellings():
    """Every line name written in a hand-edited file, keyed by normalize_key."""
    names = set()
    for e in load_entries():
        names.update((e["old"], e["canonical"]))
    cfg = json.load(open(config("analysis_categories.json"), encoding="utf-8"))
    for c in cfg["categories"]:
        names.update(n for n in c["lines"] if n != "__TOTAL__")
    vfile = os.path.join(CHECKS, "seam_verdicts.csv")
    if os.path.exists(vfile):
        names.update(pd.read_csv(vfile, dtype=str)["canonical"].dropna())
    return {normalize_key(n): n for n in names}


@lru_cache(maxsize=2)
def _lines_all():
    t = _raw()
    t = t[~t["account_type"].isin(TOTAL_ACCOUNTS)].dropna(subset=["transaction_today_amt"])
    t = t[["record_date", "transaction_type", "transaction_catg", "transaction_today_amt"]].copy()

    uncollected = t["transaction_catg"].str.startswith(CHANGE_IN_BALANCE_PREFIX)
    t.loc[uncollected, "transaction_catg"] = CHANGE_IN_BALANCE_TARGET

    key = t["transaction_catg"].map(normalize_key)
    pref = _config_spellings()
    latest = (t.assign(_k=key).sort_values("record_date")
                .groupby("_k")["transaction_catg"].last().to_dict())
    t["transaction_catg"] = [pref.get(k) or latest[k] for k in key]

    return (t.groupby(["record_date", "transaction_type", "transaction_catg"], as_index=False)
              ["transaction_today_amt"].sum())


def lines(include_excluded=False):
    df = _lines_all()
    return df.copy() if include_excluded else filter_excluded(df).reset_index(drop=True)


def official_totals():
    t = _raw()
    t = t[t["account_type"].isin(TOTAL_ACCOUNTS)]
    return t.groupby(["record_date", "transaction_type"])["transaction_today_amt"].sum().unstack()


def last_date():
    files = sorted(glob.glob(os.path.join(TABLE2, "*.csv")))
    if not files:
        return None
    return pd.read_csv(files[-1], usecols=["record_date"])["record_date"].max()
