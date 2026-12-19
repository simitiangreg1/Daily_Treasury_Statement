"""
chartstyle.py — make every time-series chart run edge to edge.

matplotlib pads the x-axis by 5% on each side by default, so a series starts a little
after the left edge and stops before the right one. Importing this module changes
Figure.savefig so that, just before saving, every axis whose x-axis is dates is fitted
exactly to its data (no padding). Axes where a script set its own x-limits are left alone,
and so are non-date axes (horizontal bar charts, category charts).

Use: `import chartstyle` once, anywhere before the first savefig.
"""
import matplotlib.dates as mdates
from matplotlib.figure import Figure

_DATE_CONVERTERS = tuple(c for c in (getattr(mdates, n, None) for n in
                         ("DateConverter", "ConciseDateConverter", "_SwitchableDateConverter")) if c)


def _is_date_axis(ax):
    conv = getattr(ax.xaxis, "converter", None)
    return isinstance(conv, _DATE_CONVERTERS) or isinstance(ax.xaxis.get_major_locator(), mdates.DateLocator)


def fit_time_axes(fig):
    for ax in fig.axes:
        if ax.get_autoscalex_on() and _is_date_axis(ax):
            ax.margins(x=0)
            ax.autoscale_view(scalex=True, scaley=False)


if not getattr(Figure.savefig, "_fits_time_axes", False):
    _orig_savefig = Figure.savefig

    def savefig(self, *args, **kwargs):
        fit_time_axes(self)
        return _orig_savefig(self, *args, **kwargs)

    savefig._fits_time_axes = True
    Figure.savefig = savefig

