"""Plotly helpers: one y-axis, 2px lines, recessive grid, direct end labels plus legend, hover on by default."""

import pandas as pd
import plotly.graph_objects as go

from .db import DC_COLORS

GRID = "rgba(128,128,128,0.18)"
NEUTRAL = "#8a8984"          # reference lines (ROP / safety stock): ink, not a series hue
BAND = "rgba(42,120,214,0.18)"  # forecast interval: light step of the blue series


def base_layout(fig, title, y_title, y_format=None, height=340):
    fig.update_layout(
        title=dict(text=title, x=0, font=dict(size=15)), height=height, hovermode="x unified",
        margin=dict(l=8, r=90, t=48, b=8), paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        legend=dict(orientation="h", yanchor="bottom", y=1.0, xanchor="right", x=1, title=None),
    )
    fig.update_xaxes(showgrid=False, showline=True, linecolor=GRID, title=None)
    fig.update_yaxes(gridcolor=GRID, zeroline=False, title=y_title, tickformat=y_format, rangemode="tozero")
    return fig


def lines_by_dc(df: pd.DataFrame, x: str, y: str, title: str, y_title: str, y_format=None, hover_format=",.0f"):
    """One line per DC in its fixed colour, direct-labelled at the line end (<= 4 series)."""
    fig = go.Figure()
    for dc, color in DC_COLORS.items():
        d = df[df.dc == dc].sort_values(x)
        if d.empty:
            continue
        fig.add_trace(go.Scatter(x=d[x], y=d[y], name=dc, mode="lines", line=dict(color=color, width=2),
                                 hovertemplate=f"{dc}: %{{y:{hover_format}}}<extra></extra>"))
        fig.add_annotation(x=d[x].iloc[-1], y=d[y].iloc[-1], text=dc, showarrow=False, xanchor="left",
                           xshift=6, font=dict(size=12))
    return base_layout(fig, title, y_title, y_format)


def forecast_chart(hist: pd.DataFrame, fc: pd.DataFrame, title: str):
    """Weekly history + forecast with P90 band. Reorder point / safety stock live in their own stock chart."""
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=fc.week, y=fc.p90, mode="lines", line=dict(width=0), showlegend=False,
                             hoverinfo="skip"))
    fig.add_trace(go.Scatter(x=fc.week, y=fc.forecast, name="Forecast range (to P90)", mode="lines",
                             line=dict(width=0), fill="tonexty", fillcolor=BAND, hoverinfo="skip"))
    fig.add_trace(go.Scatter(x=hist.week, y=hist.units, name="Actual units ordered", mode="lines",
                             line=dict(color="#2a78d6", width=2),
                             hovertemplate="Actual: %{y:,.0f}<extra></extra>"))
    fig.add_trace(go.Scatter(x=fc.week, y=fc.forecast, name="Forecast", mode="lines",
                             line=dict(color="#2a78d6", width=2, dash="dot"),
                             hovertemplate="Forecast: %{y:,.0f}<extra></extra>"))
    fig.add_trace(go.Scatter(x=fc.week, y=fc.p90, name="P90", mode="lines", line=dict(width=0),
                             showlegend=False, hovertemplate="P90: %{y:,.0f}<extra></extra>"))
    if len(fc):
        fig.add_vline(x=fc.week.min(), line=dict(color=NEUTRAL, width=1, dash="dash"))
        fig.add_annotation(x=fc.week.min(), y=1, yref="paper", text="Forecast starts", showarrow=False,
                           xanchor="left", xshift=4, font=dict(size=11))
    return base_layout(fig, title, "Units / week", height=360)


def stock_chart(inv: pd.DataFrame, rec: dict | None, title: str):
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=inv.snapshot_date, y=inv.qty_on_hand, name="On hand", mode="lines",
                             line=dict(color="#2a78d6", width=2), hovertemplate="On hand: %{y:,.0f}<extra></extra>"))
    fig.add_trace(go.Scatter(x=inv.snapshot_date, y=inv.qty_on_hand + inv.qty_on_order, name="On hand + on order",
                             mode="lines", line=dict(color="#eb6834", width=2),
                             hovertemplate="Position: %{y:,.0f}<extra></extra>"))
    if rec:
        for label, val in (("Reorder point", rec["reorder_point"]), ("Safety stock", rec["safety_stock"])):
            fig.add_hline(y=val, line=dict(color=NEUTRAL, width=1, dash="dash"))
            fig.add_annotation(x=1, xref="paper", y=val, text=f"{label} {val:,.0f}", showarrow=False,
                               xanchor="left", xshift=4, font=dict(size=11))
    return base_layout(fig, title, "Units", height=320)
