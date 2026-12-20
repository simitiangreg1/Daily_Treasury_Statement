# Method: cleaning the Daily Treasury Statement

How the pipeline works, every problem solved so far, and what is still open.

---

## 1. What this project is

A clean, comparable picture of U.S. federal cash flows from the **Daily Treasury Statement
(DTS)**: what came in (taxes, tariffs), what went out (Social Security, health, defense,
interest...), and the difference (the *fiscal impulse*), daily since 2005-10-03.

Three questions motivated it:

1. **COVID**: outlays in real time, weekly rather than quarterly.
2. **Tariffs**: what happened to customs receipts after the April 2025 announcements.
3. **Interest**: how much the government really pays, including the part hidden in
   T-bill rollover.

The hard part was never fetching the data. It was that Treasury renames, splits, merges
and re-scopes its line items constantly (~150 live lines, 400+ names over 20 years),
so no series is continuous unless someone stitches it and proves the stitch.

---

## 2. Anatomy

All folder locations live in one file, `pipeline/paths.py`; scripts run from any working directory.

```
README.md
docs/METHOD.md          this file
pipeline/               the pipeline: scripts, their two config files, paths.py
checks/seam_verdicts.csv  hand-recorded verdicts for every reviewed seam
reference/DTS/DailyTreasuryStatement_Announcements.xlsx   Treasury's line-change notices
dashboard/fiscal_dashboard.html   the viewer (its data file is built by the pipeline)

Built locally by pipeline/refresh.py (not in the repo):
data/raw/dts/           THE STORE: Tables II, I, VI exactly as the API returns them, one CSV per year
data/derived/           weekly/monthly analysis tables, breaks, interest caches
dashboard/analysis_data.js
checks/                 seam charts, seam_summary.csv, index.html
```

### 2.1 The core pipeline (DTS → dashboard)

```
 Treasury FiscalData API  (v1/accounting/dts: Table II deposits & withdrawals, I balances, VI refunds)
          │
   [1 PULL]     pipeline/raw_pull.py ........... every row and field, unchanged; re-pulls the
          │                                      current and previous year, all years on a fresh clone
          ▼
   data/raw/dts/table2/<year>.csv                ← THE STORE (an exact copy, never edited)
          │
   [2 LOAD]     pipeline/store.py .............. the one way in: sets aside Treasury's own daily
          │                                      totals; sums accounts and sub-lines; one spelling
          │                                      per line; one "Uncollected Funds" line; exclusions
          │                                      (category_map.py)
   [3 MAP]      pipeline/category_map.json ..... hand-edited: old name → current name (+ note)
          │     pipeline/category_map.py ....... the only loader; also owns the exclusions
          │
   [4 VALIDATE] pipeline/validate_dts.py ....... lines + debt = Treasury's published daily total;
          │                                      mapping never changes a total; lists new line names
          │     pipeline/validate_seams.py ..... proves every stitch in the map → checks/
          │                                      (browse: http://localhost:8765/checks/)
          │
   [5 BUILD]    pipeline/build_analysis_table.py  24 categories defined in analysis_categories.json;
          │       also pulls interest_expense, MSPD, avg_interest_rates (cached in data/derived/)
          ├─► data/derived/analysis_weekly.csv, analysis_monthly.csv, analysis_breaks.csv
          └─► dashboard/analysis_data.js ──► dashboard/fiscal_dashboard.html
```

**Refresh** (from the `Fiscal` folder):

```bash
python3 pipeline/refresh.py              # pull new days, rebuild, validate
python3 pipeline/refresh.py --offline    # rebuild + validate only, no pull
python3 -m http.server 8765              # then open http://localhost:8765/dashboard/fiscal_dashboard.html
```

`refresh.py` runs four steps in order: `raw_pull.py`, `validate_dts.py`, `validate_seams.py`,
`build_analysis_table.py`. Every step after the pull reads the data through `store.py`.
It stops at the first failure and says what to do. The validators run *before* the analysis
table, so a failed check leaves the dashboard on the last good build. Output is also saved to
`checks/last_refresh.log`. It stops when:

- `validate_dts.py` finds a day that doesn't match Treasury's published total, a day with a
  published total but no lines, or the mapping changed a total;
- `validate_seams.py` finds a flagged seam with no verdict in `checks/seam_verdicts.csv`.

Line names Treasury started using in the last 120 days that no config file mentions are
listed at the end of the summary, so you can map them.

**Conventions to remember**

- Everything is the *fiscal* view: a tax counts when paid, spending when it leaves Treasury.
- `impulse = withdrawals − deposits` (positive = Treasury putting cash into the economy).
- Table III-B (debt issues/redemptions) is excluded: it's financing, not spending. T-bill
  interest hides inside it, so that interest is added back separately (see §3.4).
- A series that changes meaning carries a dated **break** in `analysis_categories.json`,
  and the dashboard draws it.

## 3. Every problem solved

Grouped by theme, each with the date and how it was settled.

### 3.1 Getting the data in and keeping it in

| Problem | Fix | Date |
|---|---|---|
| Explorer showed `DTS_DATA is not defined` | Browsers block local JS on `file://`; serve with `python3 -m http.server` | Jul 24 |
| No incremental updater | `category_pull.py`: fetches only days after the last stored date; safe to re-run | Jul 24 |
| **$2T/yr of 2005–2012 tax receipts missing**: the lump tax line was spelled `FTD's Received (Table IV)` before Oct 2012 and the script only asked for the later spelling | One-time backfill of both spellings (the regular pull fetches both; the line ended Feb 2023) | Oct 5 |
| Treasury re-spells lines (`Misc`/`misc`, en-dashes); each spelling became a fake break | Names normalised at ingestion (case, spaces, dashes); four variants rewritten in the CSVs; 3 false flags disappeared | Oct 12 |
| A new Treasury line containing "Table III/V" would be dropped silently | Warn about new names *before* filtering | Oct 12 |
| `dts_daily_pull.py` didn't work (asked for "Deposit", API says "Deposits") and took 20 min | Replaced by `dts_daily_impulse.py`, built from `category_data/` in seconds; later retired (Dec 19), nothing read its output | Oct 12 |
| Data stale | Refreshed Oct 12 (to Oct 8), Nov 30 (to Nov 25), Dec 17 (to Dec 16) | Oct 12 – Dec 17 |
| Refresh was eight manual commands; validators printed FAIL but exited 0 | `pipeline/refresh.py` runs the chain and stops on failure; validators now exit 1 on failure | Dec 17 |
| The store kept only 4 of the API's fields: no account split, no sub-lines, Treasury's own totals and debt lines filtered out (prior-art review) | `raw_pull.py` keeps every row and field of Tables II, I, VI in `data/raw/dts/`. Proven: summed over accounts and sub-lines it reproduces all 429,990 stored line-days exactly (names compared case-insensitively: Treasury has re-cased some old names, e.g. `HHS - misc` → `HHS - Misc`) | Dec 17 |
| Every refresh reshuffled rows within each day in all 19 year files (unstable sort), so git showed ~200k changed lines with no real change | Sort by date, side, name with a stable sort; two runs now write identical files | Dec 17 |
| The pull warned about `null` and the Table IIIB lines as "new" on every run | Names on the exclusion list count as known; unknown Table III/V variants still warn | Dec 17 |
| Time-series charts had matplotlib's 5% empty padding on both sides | `pipeline/chartstyle.py`: imported by every chart script, fits date axes to the data on save | Dec 17 |
| Two raw stores: the pipeline read an old 4-column store while `raw_pull.py` kept the full copy unused | Every step now reads through `pipeline/store.py` from the full raw copy; the old store and `category_pull.py` are gone. Proven: all 430,166 line-days identical, and every weekly/monthly figure and all seam verdicts unchanged | Dec 19 |
| Dead steps: a one-off backfill (`dts_add_ftd_data.py`) re-ran every time; two scripts built 20 MB JS files only to compare two totals; `dts_daily_impulse.py` wrote files nothing read | All four removed; the totals comparison runs in memory in `validate_dts.py`, which also reads Treasury's published totals from the raw store instead of calling the API again. `refresh.py` went from nine steps to four; a fresh clone builds in about 2 minutes | Dec 19 |
| **304 "Uncollected Funds" line names**: Treasury wrote each day's closing balance into the line's name (`… (closing balance $ 37)`), so one line looked like 304 | Collapsed to one line, `Change in Balance of Uncollected Funds`, in `store.py`, the single load point. The raw files stay an exact copy of the API | Dec 19 |

### 3.2 Proving the numbers are right

| Problem | Fix | Date |
|---|---|---|
| No check against ground truth | `validate_dts.py`: our category sums + debt lines = Treasury's published daily total. 1,068 days pass, max drift $9M (rounding) | Jul 24 |
| Might the grouping change totals? | Same script: raw vs grouped totals identical on every day | Jul 24 |
| Is the summed "null" total line double counted? | Checked: excluded | Jul 24 |
| Chained renames (A→B→C) didn't cascade | Map resolved to its end point before use (now in `category_map.py`) | Jul 24 |
| Every stitch in the map was an unproven claim | `validate_seams.py`: for each rename date, is the combined series continuous? One chart per group in `checks/`, labelled one-to-one / many-to-one etc., with Treasury's notice text | Jul 26 |
| Harness raised false alarms: its year-earlier seasonal control could flag on its own, or used a window containing another break | Flag only if raw **and** adjusted ratios fail; skip contaminated controls | Oct 12 |
| Verdicts would be re-argued every run | `checks/seam_verdicts.csv`: hand verdicts persist. Result: **60 seams → 49 PASS, 4 documented scope breaks, 7 too sparse to test, 0 open flags** | Oct 12 |
| The 18 flagged seams | Each diagnosed: 2 map errors, 2 scope breaks, the rest economics (COVID unemployment, CFAP farm payments, air-travel collapse) or harness artefacts | Oct 4 |

### 3.3 Making series mean one thing over time

| Problem | Fix | Date |
|---|---|---|
| **Double counting before 2012 (TT&L)**: tax paid at a commercial bank was counted once as received, then again when swept to the Fed; Treasury's own cash round-trips looked like receipts. Old data showed a fake $1.4T *surplus* in 2006–07 | Drop all four depositary transfer lines (fiscal view). Receipts/outlays now deficit-shaped and match the budget record (2009 −$1.6T, 2020 −$3.1T) | Oct 12 |
| Medicare series died in March 2020 when Treasury split it into trust-fund lines | One continuous Medicare series; sub-lines still visible raw | Oct 12 |
| Agriculture loan repayments stitched to the wrong successor | → `USDA - Rural Services`; seam went from SUSPECT ×0.33 to PASS ×1.10 | Oct 12 |
| Tax line missing a successor at the Feb 2023 tax-table overhaul | `Taxes - Total Receipts` supergroup, the only definition stable across 2012 and 2023 | Oct 12 |
| Residual bucket renamed itself (`Other Withdrawals` → `Unclassified`) | Mapped into one series with the 2023-10-02 step documented as a scope break | Oct 12 |
| **Defense looked like +$198B growth 2023→24; ~$175B was Treasury moving military pay and retirement out of the residual** | Analysis table splits `defense_vendor` (continuous), `defense_pay_retirement` (from 2023-10), and `defense_total` with breaks marked | Oct 12 |
| HHS grants lump split into 7 lines (2020), HUD/FHA carve-out (2022) | Recorded as documented scope breaks | Oct 12 |
| Two daily CSVs had opposite signs for "impulse" | One convention, regenerated from `category_data/` | Oct 12 |
| Health stitch existed only in an ad-hoc script | Lives in `analysis_categories.json` | Oct 12 |
| **October 2022 merges unmapped**: Treasury rolled nine lines into others on 2022-10-03 (CFTC and FCSIC into Independent Agencies; TARP, airline support, ECIP, transportation services into Treasury misc; FEMA lost wages into Labor misc; stimulus payments and advance child tax credit into individual refunds) | All nine mapped as Treasury's notice says. Measured: the merged lines carried $0–7.7M/day in the 90 days before, so the merge moved almost no money; the 10 new seams have recorded verdicts (70 seams: 59 pass, 7 sparse, 4 scope breaks, 0 open). The analysis `tax_refunds` stays refunds-only through a new `exclude_lines` rule, and the stimulus lines get their own category | Dec 19 |
| First-round stimulus hidden in refunds | Found while mapping the above: $150B of "individual refunds" on 2020-04-15 (April 2020 refunds $209B vs $59B in April 2019) is the first round of Economic Impact Payments, paid before they had their own line. Recorded as a dated break on `tax_refunds` | Dec 19 |

### 3.4 Interest: why the DTS shows ~$640B when headlines say ~$1.2T

| Problem | Fix | Date |
|---|---|---|
| DTS cash interest far below FRED/BEA | Traced: DTS only shows *coupons*. T-bill interest is buried in redemptions (Table III-B); interest credited to trust funds never leaves Treasury; TIPS inflation accrual isn't cash | Mar 22 – Oct 12 |
| Bill interest invisible | First estimated (bills outstanding × bill rate, from MSPD + avg rates; same method reproduces coupons within 2%) | Oct 12 |
| Estimate had no ground truth | Wired Treasury's `interest_expense` dataset: actual bill discount validates the estimate to ~1% (CY2025 $263B vs $266B) | Dec 8 |
| Gross vs net interest gap | Reconciled: cash coupons ~$637B + bill discount + intragovernmental ~$0.27T ≈ $1.27T gross (CY2025) | Dec 8 |
| Mis-statements corrected along the way | Trust-fund interest is *not* in net interest or NIPA; TIPS accrual (~$65B/yr) is real and measurable | Oct 12 |
| Net impulse omits bill interest | Documented: understated ~$250–300B/yr since rates rose; `interest_total_est` column available | Oct 26 |

### 3.5 Front end and code structure

| Problem | Fix | Date |
|---|---|---|
| Explorer rolling *sum* ramped up from zero at the start of the series | Return blank until the window is full | Mar 22 |
| Four drifting copies of the category map (Python, JSON export, two in HTML), JS re-created the chain bug | `category_map.json` is the single hand-edited source; `category_map.py` the only loader; exclusions moved there too | Oct 12 |
| Explorer grew by accretion (6 tabs, 112 noisy series), year bounds hard-coded to 2026 | Replaced by `fiscal_dashboard.html` on ~25 analysis categories, 3 views; old explorers + Bokeh app retired to `old_versions/` | Oct 12 |
| No clean table to chart from | `build_analysis_table.py` → weekly/monthly CSVs with a `partial` flag and a breaks file | Oct 12 |
| Root folder had ~45 loose items mixing pipeline, outputs, references and leftovers; paths hard-coded in ~20 scripts | Reorganised into pipeline / data / dashboard / checks / charts / reference / archive; one `paths.py`; rebuild verified byte-identical, both validators pass, dashboard loads | Dec 16 |

---

## 4. Still open

| Item | State |
|---|---|
| MTS ↔ DTS reconciliation (beyond interest) | Not started |
| Automation | `pipeline/refresh.py` exists; nothing runs it on a schedule yet |
| Ground truth before 2022 | `validate_dts.py` still only checks 2022-04-18 onward; Table I balance check not built |
| 2020-08-14 glitch day | Five map entries still attach one day of history; not marked |
| USDA Rural Services 2025-10 | Can now be re-tested (a clean year-earlier control exists) |
| Analysis caveats | "Individual" tax includes FICA; tariff-refund link is circumstantial; mandatory/discretionary split is a toy |
| Partial years | Only the last period is flagged; 2005 is Oct–Dec only |
| Sub-line detail unused | `store.py` sums sub-lines into their parent (e.g. military and civil-service retirement inside `Other Withdrawals` before 2023), matching the old store. The detail is in the raw files and could make some series continuous further back |
