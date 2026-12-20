#!/usr/bin/env python3
"""
refresh.py — run the whole DTS pipeline in order, stopping at the first failure.

    python3 pipeline/refresh.py            pull new days, rebuild, validate
    python3 pipeline/refresh.py --offline  skip the three pull steps (rebuild + validate only)

Steps, in order:
  0 raw_pull.py               Tables II, I, VI exactly as the API returns them -> data/raw/dts/
                              (new raw layer; nothing reads it yet)
  1 category_pull.py          new days from the Treasury API -> data/raw/category_data/
  2 dts_add_ftd_data.py       the pre-2023 lump tax line
  3 dts_data_prep.py          -> data/derived/dts_data.js
  4 dts_data_prep_grouped.py  -> data/derived/dts_data_grouped.js
  5 validate_dts.py           our totals vs Treasury's published total; exits 1 on drift
  6 validate_seams.py         every stitch in the map -> checks/; exits 1 on an unreviewed flag
  7 build_analysis_table.py   -> data/derived/analysis_*.csv + dashboard/analysis_data.js
  8 dts_daily_impulse.py      -> data/derived/dts_daily_2005_2026*.csv

The validators run before the analysis table, so a failed check leaves the dashboard
showing the last good build. Each step's output is streamed and also saved to
checks/last_refresh.log. Exit code: 0 if every step passed, else the failing step's code.
"""
import datetime as dt
import os
import subprocess
import sys
import time

from paths import CHECKS, PIPELINE, RAW

STEPS = [
    ("raw_pull.py", "pull raw DTS tables", True),
    ("category_pull.py", "pull new days", True),
    ("dts_add_ftd_data.py", "add lump tax line", True),
    ("dts_data_prep.py", "build raw JS", False),
    ("dts_data_prep_grouped.py", "build grouped JS", False),
    ("validate_dts.py", "check totals vs Treasury", False),
    ("validate_seams.py", "check renamed-line stitches", False),
    ("build_analysis_table.py", "build analysis table + dashboard data", False),
    ("dts_daily_impulse.py", "build daily impulse CSVs", False),
]

HINTS = {
    "validate_dts.py": "A day doesn't reconcile to Treasury's total. Look at the FAIL rows above: "
                       "usually a new line Treasury added that the exclusions catch by mistake, or a partial pull.",
    "validate_seams.py": "A renamed-line stitch moved outside the pass band. Open its chart in checks/, "
                         "decide, and record the verdict in checks/seam_verdicts.csv, then re-run.",
}


def last_date():
    files = sorted(f for f in os.listdir(RAW) if f.endswith("_categories.csv")) if os.path.isdir(RAW) else []
    if not files:
        return "none (first build)"
    with open(os.path.join(RAW, files[-1]), "rb") as f:
        f.seek(-200, os.SEEK_END)
        return f.read().decode().strip().splitlines()[-1].split(",")[0]


def main():
    offline = "--offline" in sys.argv[1:]
    os.makedirs(CHECKS, exist_ok=True)
    log = open(os.path.join(CHECKS, "last_refresh.log"), "w", encoding="utf-8")

    def out(line=""):
        print(line, flush=True)
        log.write(line + "\n")

    start_date = last_date()
    out(f"refresh {dt.datetime.now():%Y-%m-%d %H:%M}  |  data currently ends {start_date}"
        + ("  |  offline: no pull" if offline else ""))

    results, new_names = [], []
    for script, label, needs_net in STEPS:
        if offline and needs_net:
            results.append((script, label, "skipped", 0.0))
            continue
        out(f"\n{'=' * 78}\n{script} — {label}\n{'=' * 78}")
        t0 = time.time()
        p = subprocess.Popen([sys.executable, "-u", os.path.join(PIPELINE, script)], cwd=PIPELINE,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                             env={**os.environ, "MPLBACKEND": "Agg"})
        in_new = False
        for line in p.stdout:
            out(line.rstrip("\n"))
            # remember any genuinely new Treasury line names for the summary
            if script == "category_pull.py":
                if "NEW CATEGORIES" in line:
                    in_new = True
                elif in_new and line.startswith("    ") and line.strip():
                    new_names.append(line.strip())
                elif in_new:
                    in_new = False
        code = p.wait()
        results.append((script, label, "ok" if code == 0 else f"FAILED ({code})", time.time() - t0))
        if code != 0:
            break

    out(f"\n{'=' * 78}\nsummary\n{'=' * 78}")
    for script, label, status, secs in results:
        out(f"  {status:<12} {secs:6.1f}s  {script:<26} {label}")
    for script, label, _ in STEPS[len(results):]:
        out(f"  {'not run':<12} {'':>7}  {script:<26} {label}")

    end_date = last_date()
    out(f"\ndata: {start_date} -> {end_date}")
    if new_names:
        out("\nTreasury published line names not seen before (check the announcements file,")
        out("then map them in pipeline/category_map.json if they are renames):")
        for n in new_names:
            out(f"  {n}")

    failed = next(((s, st) for s, _, st, _ in results if st.startswith("FAILED")), None)
    if failed:
        out(f"\nSTOPPED at {failed[0]}. {HINTS.get(failed[0], 'See its output above.')}")
        log.close()
        sys.exit(int(failed[1].split("(")[1].rstrip(")")) or 1)
    out("\nAll steps passed. Dashboard: python3 -m http.server 8765, then http://localhost:8765/")
    log.close()


if __name__ == "__main__":
    main()
