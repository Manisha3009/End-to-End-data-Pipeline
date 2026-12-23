"""Plotly charts with one shared look.

House rules: one y-axis per chart, thin marks, quiet grid, a hover text on every
mark, and a legend only when there are two or more series.
"""

import math
import re

import pandas as pd
import plotly.graph_objects as go

from analytics.insights import format_money
from app.components.theme import AXIS, GREEN, GRID, INK, INK_SOFT, MUTED, OCHRE, PLUM, SERIES, SURFACE

CONFIG = {"displayModeBar": False, "responsive": True}
FONT = "IBM Plex Sans, sans-serif"


def _nice_ticks(low: float, high: float, count: int = 5) -> list[float]:
    """Round tick values (0, 5 L, 10 L ...). Plotly's own ticks cannot be written in lakh and crore."""
    span = (high - low) or 1
    raw = span / count
    power = 10 ** math.floor(math.log10(raw))
    step = next(m * power for m in (1, 2, 2.5, 5, 10) if m * power >= raw)
    start = math.floor(low / step) * step
    return [start + i * step for i in range(int(math.ceil((high - start) / step)) + 1)]


def _base(height: int, legend: bool = False) -> go.Figure:
    figure = go.Figure()
    figure.update_layout(
        height=height,
        margin={"l": 0, "r": 8, "t": 36 if legend else 14, "b": 0},
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font={"family": FONT, "size": 13, "color": INK_SOFT},
        hoverlabel={"bgcolor": SURFACE, "bordercolor": AXIS, "font": {"family": FONT, "size": 13, "color": INK}},
        showlegend=legend,
        legend={"orientation": "h", "x": 0, "y": 1.02, "yanchor": "bottom", "font": {"color": INK_SOFT}, "title": None},
        bargap=0.42,
        barcornerradius=4,
    )
    figure.update_xaxes(showgrid=False, zeroline=False, linecolor=AXIS, ticks="", automargin=True)
    figure.update_yaxes(gridcolor=GRID, zeroline=False, linecolor=AXIS, ticks="", automargin=True)
    return figure


def _money_ticks(figure: go.Figure, values, axis: str = "y") -> None:
    values = [float(v) for v in values if v is not None and not pd.isna(v)] or [0.0]
    ticks = _nice_ticks(min(0.0, *values), max(values))
    update = figure.update_yaxes if axis == "y" else figure.update_xaxes
    update(
        tickvals=ticks,
        ticktext=[re.sub(r"\.0+(?=\D|$)", "", format_money(t)) for t in ticks],
        range=[ticks[0], ticks[-1]],
    )


def month_labels(months: pd.Series) -> list[str]:
    return [pd.Period(m).strftime("%b %Y") for m in months]


def _month_axis(figure: go.Figure, months: list[str]) -> None:
    """Short month names with the year where it changes. Some are skipped so they still fit on a phone."""
    step = 1 if len(months) <= 8 else 2 if len(months) <= 16 else 3
    ticks, texts, year = [], [], None
    for month in [pd.Period(m) for m in months][::step]:
        ticks.append(month.strftime("%b %Y"))
        texts.append(month.strftime("%b<br>%Y") if month.year != year else month.strftime("%b"))
        year = month.year
    figure.update_xaxes(tickvals=ticks, ticktext=texts, tickangle=0)


def monthly_bars(frame: pd.DataFrame, forecast: pd.DataFrame | None = None, height: int = 320) -> go.Figure:
    """Revenue per month. Incomplete months are pale; a forecast is outlined with its likely range."""
    has_forecast = forecast is not None and not forecast.empty
    figure = _base(height, legend=has_forecast)
    complete = frame["is_complete"].astype(bool)
    hover = [
        f"<b>{label}</b><br>{format_money(r.revenue)} from {r.orders:,} orders"
        + (f"<br>{r.growth_pct:+.1f}% on the month before" if pd.notna(r.growth_pct) else "")
        + ("" if r.is_complete else "<br>Month not complete")
        for label, r in zip(month_labels(frame["month"]), frame.itertuples(), strict=True)
    ]
    labels = month_labels(frame["month"])
    for wanted, name, color in ((True, "Revenue", GREEN), (False, "Month not complete", MUTED)):
        shown = (complete == wanted).to_numpy()
        if shown.any():
            figure.add_bar(
                x=[x for x, s in zip(labels, shown, strict=True) if s], y=frame["revenue"][shown], name=name, marker_color=color,
                hovertext=[h for h, s in zip(hover, shown, strict=True) if s], hoverinfo="text",
            )  # fmt: skip
    # Bars come from separate traces, so the calendar order has to be stated.
    order = labels + (month_labels(forecast["month"]) if has_forecast else [])
    figure.update_xaxes(categoryorder="array", categoryarray=list(dict.fromkeys(order)))
    figure.update_layout(barmode="overlay")
    values = frame["revenue"].tolist()
    if has_forecast:
        labels = month_labels(forecast["month"])
        figure.add_bar(
            x=labels, y=forecast["forecast"], name="Forecast (line: 80% range)",
            marker={"color": "rgba(224,164,51,0.35)", "line": {"color": OCHRE, "width": 1.5}},
            error_y={"type": "data", "symmetric": False, "array": forecast["high"] - forecast["forecast"],
                     "arrayminus": forecast["forecast"] - forecast["low"], "color": INK_SOFT, "thickness": 1.2, "width": 4},
            hovertext=[f"<b>{label} (forecast)</b><br>{format_money(r.forecast)}<br>80% range {format_money(r.low)} to {format_money(r.high)}"
                       for label, r in zip(labels, forecast.itertuples(), strict=True)],
            hoverinfo="text",
        )  # fmt: skip
        values += forecast["high"].tolist()
    _money_ticks(figure, values)
    _month_axis(figure, sorted({*frame["month"], *(forecast["month"] if has_forecast else [])}))
    return figure


def growth_bars(frame: pd.DataFrame, height: int = 220) -> go.Figure:
    """Month-on-month growth, coloured by direction. The sign and the baseline carry the same message."""
    figure = _base(height)
    data = frame.dropna(subset=["growth_pct"])
    labels = month_labels(data["month"])
    figure.add_bar(
        x=labels, y=data["growth_pct"],
        marker_color=[GREEN if g >= 0 else PLUM for g in data["growth_pct"]],
        hovertext=[f"<b>{label}</b><br>{g:+.1f}% on the month before" for label, g in zip(labels, data["growth_pct"], strict=True)],
        hoverinfo="text",
    )  # fmt: skip
    figure.update_yaxes(ticksuffix="%", nticks=5)
    figure.add_hline(y=0, line_color=AXIS, line_width=1)
    _month_axis(figure, data["month"].tolist())
    return figure


def daily_trend(frame: pd.DataFrame, unusual: pd.DataFrame, height: int = 340) -> go.Figure:
    """Daily revenue as a pale backdrop, the 28-day average as the message, unusual days as dots."""
    figure = _base(height, legend=True)
    figure.add_scatter(
        x=frame["order_date"], y=frame["revenue"], name="Daily revenue", mode="lines",
        line={"color": MUTED, "width": 1}, hoverinfo="skip",
    )  # fmt: skip
    figure.add_scatter(
        x=frame["order_date"], y=frame["average_28d"], name="28-day average", mode="lines", line={"color": GREEN, "width": 2.5},
        customdata=[f"{format_money(r)} that day" for r in frame["revenue"]],
        hovertext=[format_money(v) if pd.notna(v) else "n/a" for v in frame["average_28d"]],
        hovertemplate="<b>%{x|%d %b %Y}</b><br>%{customdata}<br>28-day average %{hovertext}<extra></extra>",
    )  # fmt: skip
    if not unusual.empty:
        figure.add_scatter(
            x=unusual["order_date"], y=unusual["revenue"], name="Unusual day", mode="markers",
            marker={"color": OCHRE, "size": 10, "line": {"color": SURFACE, "width": 2}},
            hovertext=[f"<b>{r.order_date:%d %b %Y}: {r.direction}</b><br>{format_money(r.revenue)}, usually about {format_money(r.expected)}"
                       for r in unusual.itertuples()],
            hoverinfo="text",
        )  # fmt: skip
    _money_ticks(figure, frame["revenue"])
    return figure


def ranked_bars(
    labels: pd.Series, values: pd.Series, notes: list[str] | None = None, money: bool = True,
    color: str | list[str] = GREEN, height: int | None = None,
) -> go.Figure:  # fmt: skip
    """Horizontal bars, largest on top, value printed at the tip. The best form for comparing named things."""
    figure = _base(height or max(150, 34 * len(labels) + 20))
    texts = [format_money(v) if money else f"{v:,.0f}" for v in values]
    notes = notes or [""] * len(labels)
    figure.add_bar(
        x=values, y=labels.astype(str), orientation="h", marker_color=color, text=texts, textposition="outside",
        textfont={"color": INK, "size": 13}, cliponaxis=False,
        hovertext=[f"<b>{n}</b><br>{t}" + (f"<br>{note}" if note else "") for n, t, note in zip(labels, texts, notes, strict=True)],
        hoverinfo="text",
    )  # fmt: skip
    top = float(max(values, default=1)) or 1
    figure.update_xaxes(visible=False, range=[0, top * 1.36])
    figure.update_yaxes(autorange="reversed", showgrid=False, showline=False, tickfont={"color": INK})
    return figure


def columns(
    labels, values, hover: list[str], money: bool = True, height: int = 240, highlight: set[int] | None = None
) -> go.Figure:
    figure = _base(height)
    colors = GREEN if highlight is None else [GREEN if i in highlight else MUTED for i in range(len(labels))]
    figure.add_bar(x=labels, y=values, marker_color=colors, hovertext=hover, hoverinfo="text")
    if money:
        _money_ticks(figure, values)
    return figure


def stacked_months(frame: pd.DataFrame, series: dict[str, tuple[str, str]], height: int = 280) -> go.Figure:
    """`series` maps a column to (label, color)."""
    figure = _base(height, legend=True)
    labels = month_labels(frame["month"])
    for column, (label, color) in series.items():
        figure.add_bar(
            x=labels, y=frame[column], name=label, marker={"color": color, "line": {"color": SURFACE, "width": 1}},
            hovertemplate=f"<b>%{{x}}</b><br>{label}: %{{y:,}}<extra></extra>",
        )  # fmt: skip
    figure.update_layout(barmode="stack")
    _month_axis(figure, frame["month"].tolist())
    return figure


def lines(frame: pd.DataFrame, x: str, y: str, series: str, colors: dict[str, str], height: int = 300) -> go.Figure:
    figure = _base(height, legend=True)
    fallback = iter(SERIES[::-1])
    for name, group in frame.groupby(series, sort=False):
        labels = month_labels(group[x])
        figure.add_scatter(
            x=labels, y=group[y], name=str(name).title(), mode="lines", line={"color": colors.get(name) or next(fallback), "width": 2.2},
            hovertext=[f"{str(name).title()}: {format_money(v)}" for v in group[y]], hoverinfo="text+x",
        )  # fmt: skip
    figure.update_layout(hovermode="x unified")
    _month_axis(figure, sorted(frame[x].unique()))
    _money_ticks(figure, frame[y])
    return figure
