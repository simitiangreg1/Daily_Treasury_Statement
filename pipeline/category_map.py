"""
category_map.py — single loader for category_map.json
======================================================
category_map.json is the ONLY place the old-name -> canonical-name mapping is
maintained. Edit it by hand. Everything else (dts_data_prep_grouped.py,
validate_seams.py, the grouped explorer via DTS_DATA.metadata) reads from it.

File shape: a JSON list of entries
    {"old": "...", "canonical": "...", "group": "...", "note": "..."}
"group" and "note" are documentation only. Chains ("A" -> "B" -> "C") are
allowed and resolved here, so an entry may point at an intermediate name.
"""
import json
import re
import os

MAP_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "category_map.json")  # lives beside this file
CHANGE_IN_BALANCE_PREFIX = "Change in Balance of Uncollected Funds"
CHANGE_IN_BALANCE_TARGET = "Change in Balance of Uncollected Funds"


def load_entries():
    with open(MAP_FILE, encoding="utf-8") as f:
        entries = json.load(f)
    seen = set()
    for e in entries:
        if e["old"] in seen:
            raise ValueError(f"category_map.json: duplicate 'old' key {e['old']!r}")
        seen.add(e["old"])
    return entries


def resolve(raw):
    """Follow chains to the terminal name; refuse cycles."""
    resolved = {}
    for old in raw:
        name, seen = old, set()
        while name in raw and name not in seen:
            seen.add(name)
            name = raw[name]
        if name in seen:
            raise ValueError(f"category_map.json: cycle through {old!r}")
        resolved[old] = name
    return resolved


def load_map():
    """Returns (entries, resolved) — entries as written, resolved old->terminal dict."""
    entries = load_entries()
    raw = {e["old"]: e["canonical"] for e in entries}
    return entries, resolve(raw)


# ── Exclusions (single source for category_pull.py, both prep scripts, the explorer) ──
# Not fiscal flows: Treasury's own grand-total line, subtotals, debt rollover
# (Table III-B), and cash moving between Treasury's own accounts (TT&L sweeps and
# investments, both the Table V side and the Fed-account side, 2005-2012).
EXCLUDE_CATS = frozenset({
    "null",
    "Sub-Total Deposits",
    "Sub-Total Withdrawals",
    "Public Debt Cash Issues (Table III-B)",
    "Public Debt Cash Redemp. (Table III-B)",
    "Public Debt Cash Issues (Table IIIB)",
    "Public Debt Cash Redemp. (Table IIIB)",
    "Transfers from Federal Reserve Account (Table V)",
    "Transfers to Federal Reserve Account (Table V)",
    "Transfers from Depositaries",
    "Transfers to Depositaries",
})
EXCLUDE_RE = r"Table III|Table V\b"


def is_excluded(name):
    return name in EXCLUDE_CATS or re.search(EXCLUDE_RE, name or "") is not None


def filter_excluded(df):
    keep = ~df["transaction_catg"].map(is_excluded)
    return df[keep].dropna(subset=["transaction_today_amt"])


# ── Name normalisation (B9) ───────────────────────────────────────────────────
# Treasury has re-spelled lines by case alone ("- Misc" -> "- misc", "programs" ->
# "Programs") and uses en-dashes inconsistently. Exact-string mapping turns each of
# those into a seam. Two names that agree on this key are the same line.
_DASHES = str.maketrans({"–": "-", "—": "-", "‒": "-", " ": " "})


def normalize_key(name):
    return re.sub(r"\s+", " ", str(name).translate(_DASHES)).strip().casefold()


def preferred_spellings(df):
    """For each (transaction_type, key) the spelling seen on the latest record_date."""
    last = (df.assign(_k=df["transaction_catg"].map(normalize_key))
              .sort_values("record_date")
              .groupby(["transaction_type", "_k"])["transaction_catg"].last())
    return last.to_dict()


def normalize_names(df, prefer=None):
    """Rewrite transaction_catg so every name sharing a key uses one spelling.

    prefer: optional {(transaction_type, key): spelling} to keep existing spellings
    stable (ingestion); otherwise the latest spelling in df wins (migration).
    Returns (df, changes) where changes is {old_spelling: new_spelling}.
    """
    pref = dict(preferred_spellings(df))
    if prefer:
        pref.update(prefer)
    keys = df["transaction_catg"].map(normalize_key)
    target = [pref.get((t, k), n) for t, k, n in zip(df["transaction_type"], keys, df["transaction_catg"])]
    changes = {o: n for o, n in zip(df["transaction_catg"], target) if o != n}
    out = df.copy()
    out["transaction_catg"] = target
    return out, changes
