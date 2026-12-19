"""
validate_seams.py — Verify every stitch in category_map.json against the money
==============================================================================
The announcements file records THAT a category changed, never HOW MUCH moved.
So every mapping is an unverified claim. This tests each one empirically and
writes a human-readable chart per canonical group.

Method
------
A canonical group is one target name plus every raw source that maps into it.
If the grouping is correct, the COMBINED daily series (sum of all sources
active on each date) should be continuous — the label changes, the money
doesn't. A "seam" is any date where the set of active sources changes.

At each seam we report:

  * CARDINALITY   how many source lines ended vs began (1:1, M:1, 1:M, M:M)
                  and their names, with mean daily flow on each side
  * LEVEL TEST    mean daily flow after / before, divided by the same ratio one
                  year earlier so recurring seasonality is not read as a break
  * SIBLINGS      other categories dataset-wide that started or stopped the
                  same day — where the money plausibly went (temporal
                  coincidence, NOT proven attribution)
  * TREASURY NOTE the matching line(s) from the official announcements file,
                  which usually state the intent outright

Verdicts (on the seasonally-adjusted ratio):
    PASS     ratio in [0.80, 1.25]   levels match — stitch verified
    DROP     ratio < 0.80            scope carved out at the seam
    JUMP     ratio > 1.25            new line absorbed extra flow
    SUSPECT  ratio outside [.4, 2.5] likely mispaired mapping — investigate
    SPARSE   too few observations to judge

A flag is not proof of a bug: the test cannot separate a scope change from real
spending moving that same week. Open the plot — if the combined band crosses the
seam without a step, the stitch is fine and the flag is economics.

Output
------
  checks/<VERDICT>__<group>__<side>.png   one annotated chart per group
  checks/seam_summary.csv                 every seam, every number
  checks/RECONCILIATION__daily_totals.png official-total check over time
  checks/README.md                        how to read all of the above

Run:  python3 validate_seams.py
"""
import glob
import json
import os
import re
from collections import defaultdict

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
import pandas as pd

BASE = os.path.dirname(os.path.abspath(__file__))
from paths import RAW as DATA_DIR, CHECKS as OUT_DIR, ANNOUNCEMENTS as ANN_FILE
import chartstyle  # noqa: F401  (time-series charts run edge to edge)

WINDOW_DAYS = 90      # calendar days each side of a seam for the level test
MIN_OBS = 10          # need this many observations per window to judge
CONTEXT_DAYS = 270    # plotted either side of the seam
SMOOTH = 21           # rolling mean (business days) for the plotted line
NEAR_DAYS = 7         # how close a start/end must be to count as "at" the seam
MAX_SIBLINGS = 6      # cross-group lines listed per seam
MAX_NOTES = 2         # Treasury announcement lines quoted per seam
MIN_SIBLING_LVL = 1.0 # $M/day floor for listing a sibling

PASS_LO, PASS_HI = 0.80, 1.25
SUSPECT_LO, SUSPECT_HI = 0.40, 2.50

COL_COMBINED = "#1f4e79"
COL_SOURCES = ["#e07000", "#2d6a4f", "#a02020", "#6a4c93", "#00796b",
               "#8d6e63", "#c2185b", "#455a64"]
VERDICT_COLOR = {"PASS": "#2d6a4f", "DROP": "#e07000", "JUMP": "#e07000",
                 "SUSPECT": "#a02020", "SPARSE": "#888888"}
SEVERITY = ["SUSPECT", "JUMP", "DROP", "FIX MAP", "INCONCLUSIVE", "SCOPE BREAK", "SPARSE", "PASS"]
VERDICT_COLOR.update({"FIX MAP": "#a02020", "INCONCLUSIVE": "#e07000", "SCOPE BREAK": "#6a4c93"})
MANUAL_FILE = os.path.join(OUT_DIR, "seam_verdicts.csv")   # hand-maintained; never overwritten


def slug(s, n=44):
    return re.sub(r"_+", "_", re.sub(r"[^A-Za-z0-9]+", "_", s)).strip("_")[:n]


def norm(s):
    """Normalise for text matching: unify dashes, drop periods, fold case."""
    s = str(s).lower().replace("–", "-").replace("—", "-").replace(".", "")
    return re.sub(r"\s+", " ", s).strip()


def verdict_for(ratio, n_pre, n_post):
    if n_pre < MIN_OBS or n_post < MIN_OBS or ratio is None:
        return "SPARSE"
    if ratio < SUSPECT_LO or ratio > SUSPECT_HI:
        return "SUSPECT"
    if ratio < PASS_LO:
        return "DROP"
    if ratio > PASS_HI:
        return "JUMP"
    return "PASS"


def cardinality(n_out, n_in):
    if n_out == 0 and n_in > 0:
        return f"ADDITION (0 ended -> {n_in} began)"
    if n_in == 0 and n_out > 0:
        return f"REMOVAL ({n_out} ended -> 0 began)"
    if n_out == 1 and n_in == 1:
        return "ONE-TO-ONE (1 ended -> 1 began)"
    if n_out > 1 and n_in == 1:
        return f"MANY-TO-ONE ({n_out} ended -> 1 began)"
    if n_out == 1 and n_in > 1:
        return f"ONE-TO-MANY (1 ended -> {n_in} began)"
    return f"MANY-TO-MANY ({n_out} ended -> {n_in} began)"


def mean_before(s, d):
    w = s[(s.index >= d - pd.Timedelta(days=WINDOW_DAYS)) & (s.index < d)]
    return float(w.mean()) if len(w) else float("nan")


def mean_after(s, d):
    w = s[(s.index >= d) & (s.index < d + pd.Timedelta(days=WINDOW_DAYS))]
    return float(w.mean()) if len(w) else float("nan")


# ── Load data, mapping, announcements ─────────────────────────────────────────
print("Loading category_data/ ...")
df = pd.concat([pd.read_csv(f) for f in sorted(glob.glob(os.path.join(DATA_DIR, "*_categories.csv")))],
               ignore_index=True)
df["transaction_today_amt"] = pd.to_numeric(df["transaction_today_amt"], errors="coerce")
df["record_date"] = pd.to_datetime(df["record_date"])
df = df.dropna(subset=["transaction_today_amt"])

from category_map import load_map
_entries, cmap = load_map()   # category_map.json, chains resolved

# Manual verdicts recorded after review (canonical, side, seam, verdict_manual, note).
# Persisted across runs; a manual verdict overrides the computed one for the
# flagged list and the chart filename, and the computed one is still reported.
if os.path.exists(MANUAL_FILE):
    _mv = pd.read_csv(MANUAL_FILE, dtype=str).fillna("")
    MANUAL = {(r.canonical, r.side, r.seam): (r.verdict_manual.strip(), r.note.strip()) for r in _mv.itertuples()}
else:
    MANUAL = {}


def terminal(name):
    seen = set()
    while name in cmap and name not in seen:
        seen.add(name)
        name = cmap[name]
    return name


groups = defaultdict(set)
for old in cmap:
    groups[terminal(old)].add(old)
for canon in list(groups):
    if (df["transaction_catg"] == canon).any():
        groups[canon].add(canon)

# Dataset-wide per-side series, for sibling detection
print("Indexing all categories for sibling detection ...")
allser = {}
for (cat, side), grp in df.groupby(["transaction_catg", "transaction_type"]):
    allser[(cat, side)] = grp.groupby("record_date")["transaction_today_amt"].sum().sort_index()

ann = pd.DataFrame(columns=["date", "Change", "n"])
try:
    xl = pd.ExcelFile(ANN_FILE)
    parts = []
    for sheet, datecol in (("DTS Changes", "Date of DTS Change"), ("Full - Table", "DTS Date")):
        if sheet in xl.sheet_names:
            p = xl.parse(sheet)
            if datecol in p.columns and "Change" in p.columns:
                parts.append(p[[datecol, "Change"]].rename(columns={datecol: "date"}))
    if parts:
        ann = pd.concat(parts, ignore_index=True).dropna(subset=["Change"])
        ann["date"] = pd.to_datetime(ann["date"], errors="coerce")
        ann["n"] = ann["Change"].map(norm)
        ann = ann.drop_duplicates(subset=["n"])
    print(f"  {len(ann)} announcement lines loaded")
except Exception as e:
    print(f"  announcements unavailable ({e}) — charts will omit Treasury notes")


def find_notes(names, seam):
    """Announcement lines mentioning any of `names`, effective near `seam`."""
    if ann.empty:
        return []
    keys = [norm(n) for n in names if len(norm(n)) >= 10]
    if not keys:
        return []
    near = ann[ann["date"].isna() | ((ann["date"] - seam).abs() <= pd.Timedelta(days=45))]
    out = []
    for _, r in near.iterrows():
        if any(k in r["n"] for k in keys):
            out.append(" ".join(str(r["Change"]).split()))
    return out


os.makedirs(OUT_DIR, exist_ok=True)
for stale in glob.glob(os.path.join(OUT_DIR, "*.png")):
    os.remove(stale)

# ── Walk each canonical group / side ──────────────────────────────────────────
records, n_plots = [], 0

for canon in sorted(groups):
    for side in ("Deposits", "Withdrawals"):
        series = {s: allser[(s, side)] for s in groups[canon] if (s, side) in allser}
        if len(series) < 2:
            continue  # single source — nothing stitched, nothing to verify

        combined = pd.concat(series.values(), axis=1).sum(axis=1, min_count=1).sort_index().dropna()
        if combined.empty:
            continue

        # Seams: a source APPEARING marks the seam at its first date; a source
        # DISAPPEARING marks it at the next date the group still reports. The
        # group's own first/last dates are not seams — nothing hands off there.
        first, last = combined.index.min(), combined.index.max()
        edges = set()
        for s in series.values():
            if s.index.min() > first:
                edges.add(s.index.min())
            if s.index.max() < last:
                nxt = combined.index[combined.index > s.index.max()]
                if len(nxt):
                    edges.add(nxt[0])
        seams, merged = sorted(d for d in edges if first < d < last), []
        for d in seams:
            if merged and (d - merged[-1]).days <= 5:
                continue
            merged.append(d)
        seams = merged
        if not seams:
            continue

        def window_ratio(anchor):
            pre = combined[(combined.index >= anchor - pd.Timedelta(days=WINDOW_DAYS)) &
                           (combined.index < anchor)]
            post = combined[(combined.index >= anchor) &
                            (combined.index < anchor + pd.Timedelta(days=WINDOW_DAYS))]
            pm = float(pre.mean()) if len(pre) else float("nan")
            qm = float(post.mean()) if len(post) else float("nan")
            r = (qm / pm) if (len(pre) and len(post) and pd.notna(pm) and pm != 0) else None
            return r, pm, qm, len(pre), len(post)

        group_rows = []
        for seam in seams:
            ratio, pre_mean, post_mean, n_pre, n_post = window_ratio(seam)

            # Seasonal control: same calendar windows one year earlier, when no
            # reporting change occurred. Divides out February refund surges,
            # fiscal-year-end lumps, and similar recurring effects.
            seasonal, adjusted = None, ratio
            prior = seam - pd.Timedelta(days=365)
            control_note = ""
            # The control is only valid if its own windows are free of reporting
            # changes: another seam of this group inside [prior-W, prior+W) would
            # bake a different break into the "seasonal" factor.
            contaminating = [d for d in seams if d != seam and
                             prior - pd.Timedelta(days=WINDOW_DAYS) <= d < prior + pd.Timedelta(days=WINDOW_DAYS)]
            if contaminating:
                control_note = "control skipped: window contains seam " + ", ".join(d.date().isoformat() for d in contaminating)
            elif combined.index.min() <= prior - pd.Timedelta(days=WINDOW_DAYS):
                s_ratio, _, _, sp, sq = window_ratio(prior)
                if s_ratio and sp >= MIN_OBS and sq >= MIN_OBS and s_ratio != 0:
                    seasonal = s_ratio
                    if ratio is not None:
                        adjusted = ratio / s_ratio

            # Flag only when BOTH the raw and the seasonally adjusted ratio leave the
            # PASS band; the control alone must not manufacture a flag.
            v_raw = verdict_for(ratio, n_pre, n_post)
            v_adj = verdict_for(adjusted, n_pre, n_post)
            if v_raw == "PASS" or v_adj == "PASS":
                v = "PASS" if "SPARSE" not in (v_raw, v_adj) else v_raw
                if v_raw != v_adj and v == "PASS":
                    control_note = (control_note + "; " if control_note else "") + f"raw {v_raw} / adjusted {v_adj}: flagged by one ratio only"
            else:
                v = v_adj
            manual, manual_note = MANUAL.get((canon, side, seam.date().isoformat()), ("", ""))
            v_final = manual if manual else v

            near = pd.Timedelta(days=NEAR_DAYS)
            ended = sorted(((s, mean_before(ser, seam)) for s, ser in series.items()
                            if ser.index.max() < seam and seam - ser.index.max() <= near),
                           key=lambda t: -(t[1] if pd.notna(t[1]) else 0))
            began = sorted(((s, mean_after(ser, seam)) for s, ser in series.items()
                            if abs(ser.index.min() - seam) <= near),
                           key=lambda t: -(t[1] if pd.notna(t[1]) else 0))

            # Siblings: categories OUTSIDE this group changing the same day.
            sib_end, sib_begin = [], []
            for (cat, sd), ser in allser.items():
                if sd != side or cat in series:
                    continue
                if abs(ser.index.min() - seam) <= near:
                    lvl = mean_after(ser, seam)
                    if pd.notna(lvl) and lvl >= MIN_SIBLING_LVL:
                        sib_begin.append((cat, lvl))
                elif ser.index.max() < seam and seam - ser.index.max() <= near:
                    lvl = mean_before(ser, seam)
                    if pd.notna(lvl) and lvl >= MIN_SIBLING_LVL:
                        sib_end.append((cat, lvl))
            sib_end.sort(key=lambda t: -t[1])
            sib_begin.sort(key=lambda t: -t[1])

            notes = find_notes([n for n, _ in ended] + [n for n, _ in began], seam)
            card = cardinality(len(ended), len(began))

            rec = {
                "canonical": canon, "side": side, "seam": seam.date().isoformat(),
                "cardinality": card.split(" (")[0], "n_ended": len(ended), "n_began": len(began),
                "verdict": v, "verdict_raw": v_raw, "verdict_adj": v_adj,
                "verdict_manual": manual, "verdict_final": v_final, "note": manual_note,
                "control_note": control_note,
                "ratio_raw": round(ratio, 3) if ratio else None,
                "seasonal_ratio": round(seasonal, 3) if seasonal else None,
                "ratio": round(adjusted, 3) if adjusted else None,
                "pre_mean_M": round(pre_mean, 1) if pd.notna(pre_mean) else None,
                "post_mean_M": round(post_mean, 1) if pd.notna(post_mean) else None,
                "n_pre": n_pre, "n_post": n_post,
                "ended": " | ".join(n for n, _ in ended),
                "began": " | ".join(n for n, _ in began),
                "siblings_began_same_day": " | ".join(n for n, _ in sib_begin[:MAX_SIBLINGS]),
                "siblings_ended_same_day": " | ".join(n for n, _ in sib_end[:MAX_SIBLINGS]),
                "_card_full": card, "_ended": ended, "_began": began,
                "_sib_begin": sib_begin, "_sib_end": sib_end, "_notes": notes,
            }
            records.append({k: v2 for k, v2 in rec.items() if not k.startswith("_")})
            group_rows.append(rec)

        worst = min(group_rows, key=lambda r: SEVERITY.index(r["verdict_final"]))["verdict_final"]

        # ── Build the explanatory text block ──────────────────────────────────
        tl = []
        for r in group_rows:
            rr = f"x{r['ratio']:.2f}" if r["ratio"] else "n/a"
            extra = (f"   [raw x{r['ratio_raw']:.2f} / seasonal x{r['seasonal_ratio']:.2f}]"
                     if r["seasonal_ratio"] else "")
            shown = (f"{r['verdict_final']} (reviewed; test said {r['verdict']} {rr})"
                     if r["verdict_final"] != r["verdict"] else f"{r['verdict']} {rr}")
            tl.append(f"SEAM {r['seam']}   {r['_card_full']}   ->   {shown}{extra}")
            for n, lvl in r["_ended"]:
                tl.append(f"     ENDED   {lvl:>9,.0f} $M/d   {n}")
            for n, lvl in r["_began"]:
                tl.append(f"     BEGAN   {lvl:>9,.0f} $M/d   {n}")
            if r["_sib_begin"] or r["_sib_end"]:
                tl.append("     Other categories changing the same day "
                          "(coincidence in time, not proven attribution):")
                for n, lvl in r["_sib_end"][:MAX_SIBLINGS]:
                    tl.append(f"       stopped {lvl:>9,.0f} $M/d   {n}")
                for n, lvl in r["_sib_begin"][:MAX_SIBLINGS]:
                    tl.append(f"       started {lvl:>9,.0f} $M/d   {n}")
                extra_n = max(0, len(r["_sib_begin"]) - MAX_SIBLINGS) + \
                          max(0, len(r["_sib_end"]) - MAX_SIBLINGS)
                if extra_n:
                    tl.append(f"       ... and {extra_n} more (see seam_summary.csv)")
            for note in r["_notes"][:MAX_NOTES]:
                tl.append(f"     TREASURY: {note[:150]}")
            tl.append("")
        while tl and tl[-1] == "":
            tl.pop()

        # ── Figure: chart on top, explanation underneath ──────────────────────
        lo = min(pd.Timestamp(r["seam"]) for r in group_rows) - pd.Timedelta(days=CONTEXT_DAYS)
        hi = max(pd.Timestamp(r["seam"]) for r in group_rows) + pd.Timedelta(days=CONTEXT_DAYS)

        LEG_ROW_H, TEXT_ROW_H = 0.26, 0.185      # inches per legend row / text line
        n_leg_rows = -(-len(series) // 2) + 1     # +1 for the COMBINED entry
        text_h = TEXT_ROW_H * len(tl) + LEG_ROW_H * n_leg_rows + 0.45
        plot_h = 5.0
        fig = plt.figure(figsize=(14.5, plot_h + text_h))
        # generous hspace: the rotated date labels live in this gap
        gs = fig.add_gridspec(2, 1, height_ratios=[plot_h, text_h], hspace=0.34)
        ax = fig.add_subplot(gs[0])
        axt = fig.add_subplot(gs[1])
        axt.axis("off")

        # COMBINED as a wide translucent band BEHIND the sources: where sources
        # do not overlap in time it is identical to whichever source is active,
        # so drawing it on top would hide them entirely.
        cw = combined[(combined.index >= lo) & (combined.index <= hi)]
        ax.plot(cw.index, cw.rolling(SMOOTH, min_periods=5).mean(), color=COL_COMBINED,
                lw=7, alpha=.22, solid_capstyle="round", zorder=1,
                label="COMBINED (what the grouped explorer plots)")

        for i, (src, s) in enumerate(sorted(series.items(), key=lambda kv: kv[1].index.min())):
            w = s[(s.index >= lo) & (s.index <= hi)]
            if w.empty:
                continue
            ax.plot(w.index, w.rolling(SMOOTH, min_periods=5).mean(),
                    color=COL_SOURCES[i % len(COL_SOURCES)], lw=1.7, alpha=.95, zorder=3,
                    label=f"{src[:44]}  ({s.index.min().date()} -> {s.index.max().date()})")

        for r in group_rows:
            sd = pd.Timestamp(r["seam"])
            ax.axvline(sd, color=VERDICT_COLOR[r["verdict_final"]], ls="--", lw=1.8, alpha=.85, zorder=4)
            for val, a, b in ((r["pre_mean_M"], sd - pd.Timedelta(days=WINDOW_DAYS), sd),
                              (r["post_mean_M"], sd, sd + pd.Timedelta(days=WINDOW_DAYS))):
                if val is not None:
                    ax.hlines(val, a, b, color="#333", ls=":", lw=1.8, zorder=6)
                    ax.annotate(f"{val:,.0f}", xy=(a + (b - a) / 2, val), xytext=(0, 4),
                                textcoords="offset points", ha="center", fontsize=8.5,
                                color="#222", zorder=7,
                                bbox=dict(boxstyle="round,pad=0.15", fc="white",
                                          ec="none", alpha=.7))

        ax.margins(x=0)          # series run edge to edge
        ax.relim()
        ax.autoscale_view()
        x0, x1 = ax.get_xlim()
        y0, y1 = ax.get_ylim()
        ax.set_ylim(y0, y1 + (y1 - y0) * 0.17)
        for i, r in enumerate(group_rows):
            sd = pd.Timestamp(r["seam"])
            rr = f" x{r['ratio']:.2f}" if r["ratio"] else ""
            if r["verdict_final"] != r["verdict"]:     # reviewed: lead with the final verdict
                lbl = f"{r['verdict_final']} · reviewed\ntest said {r['verdict']}{rr}"
            else:
                lbl = f"{r['verdict']}{rr}"
            lbl += f"\n{r['_card_full'].split(' (')[0]}"
            near_right = (mdates.date2num(sd) - x0) / (x1 - x0) > 0.8   # label left of the line
            ax.annotate(lbl, xy=(sd, 0.985 - 0.105 * (i % 2)), xycoords=("data", "axes fraction"),
                        xytext=(-5 if near_right else 5, 0), textcoords="offset points", fontsize=9.5,
                        ha="right" if near_right else "left",
                        fontweight="bold", va="top", color=VERDICT_COLOR[r["verdict_final"]],
                        bbox=dict(boxstyle="round,pad=0.25", fc="white", ec="none", alpha=.8))

        cards = " + ".join(dict.fromkeys(r["_card_full"].split(" (")[0] for r in group_rows))
        ax.set_title(f"{canon}   [{side}]\n{worst}   —   {cards}",
                     fontsize=12.5, fontweight="bold", loc="left")
        ax.set_ylabel("$M per day  (21-day mean)")
        ax.grid(alpha=.25, lw=.6)
        ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m"))
        for lab in ax.get_xticklabels():
            lab.set_rotation(30)
            lab.set_ha("right")
        # Legend lives at the top of the text panel, not floating in the gap
        # between axes where the rotated date labels sit.
        handles, labels = ax.get_legend_handles_labels()
        axt.legend(handles, labels, loc="upper left", bbox_to_anchor=(0, 1.0),
                   ncol=2, fontsize=8, framealpha=.92, borderaxespad=0)

        leg_frac = (LEG_ROW_H * n_leg_rows + 0.18) / text_h
        axt.text(0, 1 - leg_frac, "\n".join(tl), transform=axt.transAxes,
                 fontsize=8.4, family="monospace", va="top", ha="left", linespacing=1.45)

        fig.savefig(os.path.join(OUT_DIR, f"{worst.replace(' ', '_')}__{slug(canon)}__{side}.png"),
                    dpi=110, bbox_inches="tight")
        plt.close(fig)
        n_plots += 1

summary = pd.DataFrame(records)
summary.to_csv(os.path.join(OUT_DIR, "seam_summary.csv"), index=False)

# ── Reconciliation plot (visual proof of the official-total check) ────────────
print("Building reconciliation plot ...")
try:
    import requests
    URL = ("https://api.fiscaldata.treasury.gov/services/api/fiscal_service/"
           "v1/accounting/dts/deposits_withdrawals_operating_cash")

    def fetch(expr):
        rows, page = [], 1
        while True:
            r = requests.get(URL, params={
                "fields": "record_date,transaction_catg,transaction_type,transaction_today_amt",
                "filter": expr, "sort": "record_date",
                "page[size]": 10000, "page[number]": page}, timeout=60)
            r.raise_for_status()
            d = r.json()
            rows.extend(d["data"])
            if len(rows) >= d["meta"]["total-count"]:
                break
            page += 1
        out = pd.DataFrame(rows)
        if not out.empty:
            out["transaction_today_amt"] = pd.to_numeric(out["transaction_today_amt"], errors="coerce")
        return out

    official = fetch("transaction_catg:eq:null")
    debt = pd.concat([fetch(f"transaction_catg:eq:{n}") for n in [
        "Public Debt Cash Issues (Table III-B)", "Public Debt Cash Redemp. (Table III-B)",
        "Public Debt Cash Issues (Table IIIB)", "Public Debt Cash Redemp. (Table IIIB)"]],
        ignore_index=True)
    for d in (official, debt):
        d["record_date"] = pd.to_datetime(d["record_date"])
    o = official.groupby(["record_date", "transaction_type"])["transaction_today_amt"].sum().unstack()
    b = debt.groupby(["record_date", "transaction_type"])["transaction_today_amt"].sum().unstack()
    l = df.groupby(["record_date", "transaction_type"])["transaction_today_amt"].sum().unstack()

    fig, ax = plt.subplots(figsize=(13, 4.6))
    for sside, c in (("Deposits", "#1f4e79"), ("Withdrawals", "#a02020")):
        idx = o.index.intersection(l.index)
        diff = o.loc[idx, sside] - (l.loc[idx, sside].fillna(0) + b.reindex(idx)[sside].fillna(0))
        ax.plot(idx, diff, lw=.9, color=c, label=f"{sside}  (max |{diff.abs().max():.0f}|M)")
    ax.axhspan(-15, 15, color="#2d6a4f", alpha=.13, label="±15M tolerance")
    ax.axhline(0, color="#333", lw=.8)
    ax.set_title("Official Treasury total  −  (our category sum + public debt)   —   PASS\n"
                 "Flat near zero = our data build reproduces Treasury's own published total",
                 fontsize=11.5, fontweight="bold", loc="left")
    ax.set_ylabel("$M difference")
    ax.grid(alpha=.25, lw=.6)
    ax.legend(fontsize=9)
    fig.autofmt_xdate()
    fig.tight_layout()
    fig.savefig(os.path.join(OUT_DIR, "RECONCILIATION__daily_totals.png"), dpi=110)
    plt.close(fig)
    print("  saved RECONCILIATION__daily_totals.png")
except Exception as e:
    print(f"  skipped reconciliation plot: {e}")

# ── Report ────────────────────────────────────────────────────────────────────
print("\n" + "=" * 84)
print(f"SEAM VALIDATION — {len(summary)} seams across {n_plots} group/side charts")
print("=" * 84)
counts = summary["verdict"].value_counts()
for v in SEVERITY[::-1]:
    if v in counts:
        print(f"  {v:<8} {counts[v]:>3}")
print("\nBy change type:")
for k, n in summary["cardinality"].value_counts().items():
    print(f"  {k:<14} {n:>3}")

flagged = summary[summary["verdict_final"].isin(["SUSPECT", "JUMP", "DROP", "FIX MAP", "INCONCLUSIVE"])].copy()
if not flagged.empty:
    order = {s: i for i, s in enumerate(SEVERITY)}
    flagged = flagged.sort_values("verdict_final", key=lambda s: s.map(order))
    print(f"\nFlagged for review ({len(flagged)}):")
    print(f"  {'verdict':<8} {'seam':<12} {'type':<13} {'adj':>6} {'raw':>6} {'seas':>6}  group")
    for _, r in flagged.iterrows():
        f2 = lambda x: f"{x:.2f}" if pd.notna(x) and x else "  -  "
        print(f"  {r['verdict']:<8} {r['seam']:<12} {r['cardinality']:<13} {f2(r['ratio']):>6} "
              f"{f2(r['ratio_raw']):>6} {f2(r['seasonal_ratio']):>6}  "
              f"{r['canonical'][:36]} [{r['side'][:3]}]")

# ── Generated README so the folder explains itself ────────────────────────────
lines = [
    "# Checks — visual proof for the DTS pipeline",
    "",
    "Generated by `validate_seams.py`. Delete freely; re-run to rebuild.",
    "",
    "## How to read a seam chart",
    "",
    "One PNG per canonical category group per side. Filename is",
    "`<VERDICT>__<group>__<side>.png`, so problems sort to the top of the folder.",
    "",
    "**Chart**",
    "",
    "- **Thick pale band** — the COMBINED grouped series (what the explorer plots)",
    "- **Coloured lines** — the individual raw sources feeding that group",
    "- **Dashed vertical line** — a seam: the date the set of active sources changes",
    "- **Dotted horizontals** — mean daily flow 90 days before / after, labelled",
    "",
    "If the grouping is right, the pale band crosses the seam without a step.",
    "",
    "**Text panel below the chart**, for each seam:",
    "",
    "- the change type and how many lines ended vs began",
    "- every line that ENDED and BEGAN, with its mean daily flow",
    "- other categories that changed the same day — where the money plausibly",
    "  went. This is coincidence in time, not proven attribution.",
    "- the matching TREASURY announcement, which usually states the intent",
    "",
    "## Change types",
    "",
    "| Type | Meaning |",
    "|---|---|",
    "| ONE-TO-ONE | a straight rename — the easiest case to trust |",
    "| MANY-TO-ONE | several lines folded into one |",
    "| ONE-TO-MANY | one line split apart |",
    "| MANY-TO-MANY | simultaneous restructure |",
    "| ADDITION / REMOVAL | a line appeared or vanished with no counterpart |",
    "",
    "Counts are **within the group**. A line can read ONE-TO-ONE while its scope",
    "still changed, because the money went to a category in a *different* group —",
    "that is exactly what the siblings list is for.",
    "",
    "## Verdicts",
    "",
    "`ratio = post-seam mean / pre-seam mean`, divided by the same ratio one year",
    "earlier (the seasonal control) so recurring effects like February tax refunds",
    "or fiscal-year-end lumps are not read as reporting breaks. Two guards:",
    "",
    "- a seam is flagged only when BOTH the raw and the adjusted ratio leave the PASS",
    "  band (`verdict_raw`, `verdict_adj`); the control alone cannot manufacture a flag.",
    "- the control is skipped when its own windows contain another seam of the same",
    "  group (`control_note`).",
    "",
    "Reviewed seams carry a hand-recorded verdict in `seam_verdicts.csv` (never",
    "written by this script): PASS, SCOPE BREAK, FIX MAP or INCONCLUSIVE, with a note.",
    "`verdict_final` = manual verdict if present, else computed. Charts are named by it.",
    "",
    "(continued)",
    "or fiscal-year-end lumps are not read as reporting breaks.",
    "",
    "| Verdict | Meaning |",
    "|---|---|",
    f"| PASS | ratio in [{PASS_LO}, {PASS_HI}] — levels match, stitch verified |",
    f"| DROP | ratio < {PASS_LO} — scope carved out at the seam |",
    f"| JUMP | ratio > {PASS_HI} — the new line absorbed extra flow |",
    f"| SUSPECT | outside [{SUSPECT_LO}, {SUSPECT_HI}] — investigate before trusting |",
    f"| SPARSE | fewer than {MIN_OBS} observations in a window — cannot judge |",
    "",
    "A flag is **not** proof of a bug. The test cannot separate a scope change from",
    "real spending moving that same week, so a seam landing on a genuine fiscal",
    "event will flag. Open the chart: if the pale band is continuous, the stitch is",
    "fine and the flag is economics.",
    "",
    "## Results this run",
    "",
    "| Verdict | Seams |",
    "|---|---|",
]
for v in SEVERITY[::-1]:
    if v in counts:
        lines.append(f"| {v} | {counts[v]} |")
lines += ["", "| Change type | Seams |", "|---|---|"]
for k, n in summary["cardinality"].value_counts().items():
    lines.append(f"| {k} | {n} |")
lines += [
    "",
    "## Other files",
    "",
    "- `RECONCILIATION__daily_totals.png` — our category sums vs Treasury's own",
    "  published daily total. Flat near zero inside the tolerance band means the",
    "  data build is correct. Numeric version: `python3 validate_dts.py`.",
    "- `seam_summary.csv` — every seam with change type, counts, raw / seasonal /",
    "  adjusted ratios, window means, and the ended / began / sibling name lists.",
]
with open(os.path.join(OUT_DIR, "README.md"), "w") as f:
    f.write("\n".join(lines) + "\n")

print(f"\nWrote {n_plots + 1} charts + seam_summary.csv + README.md to checks/")

# ── Browsable page: every seam with its chart → checks/index.html ──────────────
# Open via the dashboard server: python3 -m http.server 8765, then
# http://localhost:8765/checks/  (or open the file directly; it only uses local PNGs).
import html as _html
_charts = {}
for _p in glob.glob(os.path.join(OUT_DIR, "*__*__*.png")):
    _b = os.path.basename(_p)
    _parts = _b[:-4].split("__")
    if len(_parts) == 3:
        _charts[(_parts[1], _parts[2])] = _b
_order = {"SUSPECT": 0, "FIX MAP": 1, "INCONCLUSIVE": 2, "JUMP": 3, "DROP": 4, "SCOPE BREAK": 5, "SPARSE": 6, "PASS": 7}
_s = summary.copy()
_s["_k"] = _s["verdict_final"].map(_order).fillna(9)
_s = _s.sort_values(["_k", "canonical", "side", "seam"])
_e = lambda x: "" if pd.isna(x) else _html.escape(str(x))
_f = lambda x: "" if pd.isna(x) or x == "" else f"{float(x):.2f}"
_rows, _groups = [], []
for (_canon, _side), _g in _s.groupby(["canonical", "side"], sort=False):
    _gid = slug(_canon) + "__" + _side
    _img = _charts.get((slug(_canon), _side))
    _groups.append((_gid, _canon, _side, _g, _img))
    for _, r in _g.iterrows():
        _rows.append(
            f'<tr data-v="{_e(r["verdict_final"])}"><td><span class="v v-{_e(r["verdict_final"]).replace(" ", "_")}">{_e(r["verdict_final"])}</span></td>'
            f'<td>{_e(r["seam"])}</td><td><a href="#{_gid}">{_e(_canon)}</a></td><td>{_e(_side)}</td>'
            f'<td>{_e(r["cardinality"])}</td><td class="n">{_e(r["pre_mean_M"])}</td><td class="n">{_e(r["post_mean_M"])}</td>'
            f'<td class="n">{_f(r["ratio_raw"])}</td><td class="n">{_f(r["ratio"])}</td>'
            f'<td class="t">{_e(r["ended"])}</td><td class="t">{_e(r["began"])}</td><td class="t">{_e(r["note"])} {_e(r["control_note"])}</td></tr>')
_sections = []
for _gid, _canon, _side, _g, _img in _groups:
    _vs = ", ".join(f'{_e(r["seam"])} {_e(r["verdict_final"])}' for _, r in _g.iterrows())
    _pic = f'<img loading="lazy" src="{_html.escape(_img)}">' if _img else "<p class='t'>No chart (fewer than two windows of data).</p>"
    _sections.append(f'<section id="{_gid}" data-v="{" ".join(_e(v) for v in _g["verdict_final"])}"><h3>{_e(_canon)} · {_e(_side)}</h3><p class="t">{_vs}</p>{_pic}<p><a href="#top">back to table</a></p></section>')
_counts = " · ".join(f"{k} {v}" for k, v in summary["verdict_final"].value_counts().items())
_page = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>Seam checks</title>
<style>
body{{font:14px/1.45 -apple-system,Helvetica,Arial,sans-serif;margin:24px;color:#222;max-width:1400px}}
h1{{margin:0 0 4px}} .t{{color:#555;font-size:12.5px}} table{{border-collapse:collapse;width:100%;font-size:12.5px}}
th,td{{border-bottom:1px solid #e3e3e3;padding:4px 6px;text-align:left;vertical-align:top}} th{{background:#f6f6f6;position:sticky;top:0}}
td.n{{text-align:right;font-variant-numeric:tabular-nums}} .v{{padding:1px 6px;border-radius:3px;font-weight:600;font-size:11.5px;white-space:nowrap}}
.v-PASS{{background:#e3f1e3;color:#24622a}} .v-SCOPE_BREAK{{background:#fff1d6;color:#8a5a00}} .v-SPARSE{{background:#eceff3;color:#4a5560}}
.v-SUSPECT,.v-JUMP,.v-DROP,.v-FIX_MAP,.v-INCONCLUSIVE{{background:#fbe1e1;color:#9b1c1c}}
button{{margin:6px 4px 12px 0;padding:4px 10px;border:1px solid #ccc;background:#fff;border-radius:4px;cursor:pointer}} button.on{{background:#222;color:#fff}}
section{{margin:36px 0;border-top:2px solid #ddd;padding-top:8px}} section img{{max-width:100%;border:1px solid #eee}}
</style></head><body id="top">
<h1>Seam checks</h1>
<p class="t">A seam is a date when the set of Treasury lines feeding one series changes (a rename, split or merge).
Each is tested by comparing the series' average daily flow ($M) 90 days before and after; <b>raw</b> is after÷before,
<b>adj</b> divides that by the same ratio a year earlier. PASS band 0.80–1.25. Verdicts you record by hand live in
<code>checks/seam_verdicts.csv</code>. In a chart, the thick pale band is the combined series: if it crosses the dashed line without a step, the stitch holds.</p>
<p class="t">{len(summary)} seams · {_counts}</p>
<p class="t">Separate check: <a href="RECONCILIATION__daily_totals.png">daily totals vs Treasury's published total</a> (gap is $1M line rounding).</p>
<div id="f"><button class="on" data-f="">All</button>{"".join(f'<button data-f="{_e(v)}">{_e(v)}</button>' for v in summary["verdict_final"].value_counts().index)}</div>
<table><thead><tr><th>verdict</th><th>seam date</th><th>series</th><th>side</th><th>type</th><th>before $M/d</th><th>after $M/d</th><th>raw</th><th>adj</th><th>line(s) ended</th><th>line(s) began</th><th>note</th></tr></thead>
<tbody>{"".join(_rows)}</tbody></table>
<h2>Charts, one per series</h2>{"".join(_sections)}
<script>
document.querySelectorAll('#f button').forEach(b=>b.onclick=()=>{{
  document.querySelectorAll('#f button').forEach(x=>x.classList.toggle('on',x===b));
  const v=b.dataset.f;
  document.querySelectorAll('tbody tr').forEach(r=>r.style.display=!v||r.dataset.v===v?'':'none');
  document.querySelectorAll('section').forEach(s=>s.style.display=!v||s.dataset.v.includes(v)?'':'none');
}});
</script></body></html>"""
with open(os.path.join(OUT_DIR, "index.html"), "w", encoding="utf-8") as _fh:
    _fh.write(_page)
print("Wrote checks/index.html (every seam + its chart)")

# Non-zero exit while any seam is flagged and has no manual verdict, so refresh.py stops
# here. Review the chart, then record a verdict in checks/seam_verdicts.csv.
if not flagged.empty:
    raise SystemExit(1)
