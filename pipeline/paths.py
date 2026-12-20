"""
paths.py — every folder the project reads or writes, in one place.

Scripts in pipeline/ import this directly; scripts elsewhere add
pipeline/ to sys.path first. Change a location here, not in the scripts.
"""
import os

PIPELINE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(PIPELINE)

RAW_DTS = os.path.join(ROOT, "data", "raw", "dts")          # raw_pull.py: Tables II, I, VI exactly as the API returns them
DERIVED = os.path.join(ROOT, "data", "derived")            # every table built from the raw store
DASHBOARD = os.path.join(ROOT, "dashboard")                # fiscal_dashboard.html + analysis_data.js
CHECKS = os.path.join(ROOT, "checks")                      # seam charts, seam_summary.csv, seam_verdicts.csv
REFERENCE = os.path.join(ROOT, "reference")                # Treasury PDFs, announcements, glossary
CHART_OUT = os.path.join(ROOT, "charts", "output")         # PNGs from charts/*.py

ANNOUNCEMENTS = os.path.join(REFERENCE, "DTS", "DailyTreasuryStatement_Announcements.xlsx")

# Output folders are not in the repo; create them so a fresh clone can build.
for _d in (RAW_DTS, DERIVED, DASHBOARD, CHECKS):
    os.makedirs(_d, exist_ok=True)


def derived(name):
    return os.path.join(DERIVED, name)


def config(name):
    return os.path.join(PIPELINE, name)
