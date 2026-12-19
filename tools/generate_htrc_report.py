#!/usr/bin/env python3
"""
Generate an interactive HTML macro-etymological report + standalone blog-embeddable
Plotly charts spanning three centuries of English fiction (1700–2009) from HTRC
Extracted Features 2.0 + NovelTM metadata (`macroetym htrc-batch`).

Outputs:
  - <out>/htrc-noveltm-macroetymology-1700-2009.html
  - <out>/charts/htrc_01_over_time_1700_2009.html
  - <out>/charts/htrc_02_uk_vs_us_1750_2009.html
  - <out>/charts/htrc_03_gender_1800_2009.html
  - <out>/charts/htrc_04_canon_vs_archive_1800_2009.html
  - <out>/charts/htrc_05_etymological_layers_1750_2009.html
  - <out>/charts/htrc_06_htrc_vs_gutenberg_validation.html (if --pg-summary provided)
"""

from __future__ import annotations

import argparse
import html as html_lib
import json
import math
import sqlite3
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import plotly.io as pio

PLOTLY_CDN = "https://cdn.plot.ly/plotly-2.35.2.min.js"

COLORS = {
    "Germanic": "#1f77b4",
    "Latinate": "#ff7f0e",
    "Old English": "#2563eb",
    "Old Norse": "#0891b2",
    "Old French": "#ea580c",
    "Latin": "#dc2626",
    "Ancient Greek": "#9467bd",
    "Hellenic": "#9467bd",
    "UK": "#1d4ed8",
    "US": "#dc2626",
    "Commonwealth": "#059669",
    "Men": "#2563eb",
    "Women": "#e11d48",
    "Reprinted": "#7c3aed",
    "Archive": "#64748b",
}

METRICS = [
    ("Latinate % (All Words)", "latinate_pct", COLORS["Latinate"]),
    ("Latinate % (Content Words Only)", "latinate_content_pct", "#d97706"),
    ("Old French % (All Words)", "old_french_pct", COLORS["Old French"]),
    ("Direct Latin % (All Words)", "latin_pct", COLORS["Latin"]),
    ("Germanic % (All Words)", "germanic_pct", COLORS["Germanic"]),
    ("Old English % (All Words)", "old_english_pct", COLORS["Old English"]),
    ("Old Norse % (All Words)", "old_norse_pct", COLORS["Old Norse"]),
    ("Ancient Greek / Hellenic % (All Words)", "hellenic_pct", COLORS["Hellenic"]),
]

GENRE_RULES: list[tuple[str, str]] = [
    ("Political & Dystopian", r"political fiction|dystopias|utopias|totalitarianism"),
    ("Gothic & Horror", r"gothic fiction|horror tales|horror fiction|ghost stories|supernatural|vampires|occult fiction"),
    ("Biographical Fiction", r"biographical fiction"),
    ("Science Fiction", r"science fiction|space flight|time travel|interplanetary"),
    ("Psychological Fiction", r"psychological fiction"),
    ("Historical Fiction", r"historical fiction"),
    ("War & Military", r"war stories|world war|civil war, 1861|vietnam war|soldiers"),
    ("Spy & Espionage", r"spy stories|espionage"),
    ("Humorous & Satire", r"humorous stories|humorous fiction|satire"),
    ("Bildungsroman / Coming of Age", r"bildungsroman|coming of age|young women|adolescence"),
    ("Romance & Love Stories", r"love stories|romance fiction|romantic fiction|man-woman relationships"),
    ("Suspense & Thrillers", r"suspense fiction|thrillers|adventure stories"),
    ("Detective & Mystery", r"detective and mystery|mystery fiction|crime fiction|private investigators|police"),
    ("Nautical & Sea", r"sea stories|shipwrecks|sailors|pirates"),
    ("Christian & Religious", r"christian fiction|clergy.*fiction"),
    ("Domestic & Family", r"domestic fiction|families|mothers and daughters|married people"),
    ("Western & Frontier", r"western stories|western fiction|frontier and pioneer life|cowboys"),
    ("Fantasy", r"fantasy fiction|fantastic fiction|fairy tales|magic"),
    ("Short Stories", r"short stories"),
]


def _write_standalone_chart(fig: go.Figure, dest: Path, title: str, subtitle: str = "") -> str:
    dest.parent.mkdir(parents=True, exist_ok=True)
    fig_html = pio.to_html(
        fig,
        full_html=False,
        include_plotlyjs=False,
        config={
            "responsive": True,
            "displaylogo": False,
            "toImageButtonOptions": {"format": "svg", "filename": dest.stem, "scale": 2},
        },
    )
    standalone = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html_lib.escape(title)}</title>
<script src="{PLOTLY_CDN}"></script>
<style>
  body {{ margin: 0; padding: 14px 18px; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; color: #1f2937; background: #ffffff; }}
  .chart-sub {{ font-size: 0.92rem; color: #4b5563; margin: 0 0 10px 0; line-height: 1.45; }}
</style>
</head>
<body>
{f'<p class="chart-sub">{subtitle}</p>' if subtitle else ''}
{fig_html}
</body>
</html>
"""
    dest.write_text(standalone, encoding="utf-8")
    return fig_html


def _load_htrc_df(htrc_dir: Path, min_classified_pct: float, min_tokens: int) -> pd.DataFrame:
    pq_path = htrc_dir / "htrc_works_etymology_summary.parquet"
    db_path = htrc_dir / "htrc_etymology.sqlite"
    if pq_path.exists():
        df = pd.read_parquet(pq_path)
    elif db_path.exists():
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        df = pd.read_sql_query("SELECT * FROM works_etymology", con)
        con.close()
    else:
        raise FileNotFoundError(f"Neither {pq_path} nor {db_path} found.")

    df = df[
        df["pub_year"].notna()
        & (df["pub_year"] >= 1700)
        & (df["pub_year"] <= 2009)
        & (df["classified_pct"] >= min_classified_pct)
        & (df["total_word_tokens"] >= min_tokens)
    ].copy()
    df["pub_year"] = df["pub_year"].astype(int)
    return df


def _bin_stats(sub: pd.DataFrame, col: str, bin_size: int = 5, min_n: int = 8) -> pd.DataFrame:
    if sub.empty:
        return pd.DataFrame(columns=["bin_year", "mean", "median", "q25", "q75", "ci95", "n"])
    tmp = sub.copy()
    tmp["bin_year"] = (tmp["pub_year"] // bin_size) * bin_size + (bin_size // 2)
    agg = (
        tmp.groupby("bin_year")[col]
        .agg(
            mean="mean",
            median="median",
            std="std",
            q25=lambda s: float(np.percentile(s, 25)),
            q75=lambda s: float(np.percentile(s, 75)),
            n="count",
        )
        .reset_index()
    )
    agg = agg[agg["n"] >= min_n].copy()
    agg["ci95"] = 1.96 * agg["std"].fillna(0.0) / np.sqrt(agg["n"])
    return agg


def build_chart_01_over_time(df: pd.DataFrame) -> go.Figure:
    fig = go.Figure()
    traces_per_metric = 4  # scatter sample, IQR band, all-novels mean, human-verified manual mean
    sample_df = df.sample(n=min(2500, len(df)), random_state=42)
    manual_df = df[df["in_manual"] == 1]

    for idx, (label, col, color) in enumerate(METRICS):
        vis = idx == 0
        agg_all = _bin_stats(df, col, bin_size=5, min_n=10)
        agg_man = _bin_stats(manual_df, col, bin_size=10, min_n=10)

        hover = [
            f"<b>{r.title[:70]}</b><br>{r.author[:50]} ({r.pub_year}, {r.pub_region})<br>"
            f"{label}: <b>{getattr(r, col):.2f}%</b><br>"
            f"Old French: {r.old_french_pct:.1f}% | Direct Latin: {r.latin_pct:.1f}% | Old English: {r.old_english_pct:.1f}%<br>"
            f"Tokens: {r.total_word_tokens:,} ({r.classified_pct:.1f}% classified)"
            for r in sample_df.itertuples()
        ]
        fig.add_trace(
            go.Scattergl(
                x=sample_df["pub_year"],
                y=sample_df[col],
                mode="markers",
                name="Individual Novels (sample)",
                visible=vis,
                marker=dict(size=4, color=color, opacity=0.18),
                text=hover,
                hovertemplate="%{text}<extra></extra>",
            )
        )
        fig.add_trace(
            go.Scatter(
                x=list(agg_all["bin_year"]) + list(agg_all["bin_year"])[::-1],
                y=list(agg_all["q75"]) + list(agg_all["q25"])[::-1],
                fill="toself",
                fillcolor="rgba(100,116,139,0.16)",
                line=dict(color="rgba(0,0,0,0)"),
                name="Interquartile Range (25th–75th %ile)",
                visible=vis,
                hoverinfo="skip",
            )
        )
        fig.add_trace(
            go.Scatter(
                x=agg_all["bin_year"],
                y=agg_all["mean"],
                mode="lines+markers",
                name=f"5-Year Mean (all {len(df):,} novels)",
                visible=vis,
                line=dict(color="#111827", width=3),
                marker=dict(size=5, color=color, line=dict(width=1.2, color="#111827")),
                customdata=np.stack([agg_all["median"], agg_all["n"]], axis=-1) if len(agg_all) else None,
                hovertemplate="<b>%{x}</b> (n=%{customdata[1]:.0f})<br>Mean: <b>%{y:.2f}%</b><br>Median: %{customdata[0]:.2f}%<extra></extra>",
            )
        )
        fig.add_trace(
            go.Scatter(
                x=agg_man["bin_year"],
                y=agg_man["mean"],
                mode="lines+markers",
                name=f"Human-Verified Subset (n={len(manual_df):,}, 10-yr)",
                visible=vis,
                line=dict(color="#7c3aed", width=2.2, dash="dash"),
                marker=dict(size=5, color="#7c3aed"),
                customdata=np.stack([agg_man["n"]], axis=-1) if len(agg_man) else None,
                hovertemplate="<b>Human-Verified %{x}s</b> (n=%{customdata[0]:.0f})<br>Mean: <b>%{y:.2f}%</b><extra></extra>",
            )
        )

    buttons = []
    total_traces = len(METRICS) * traces_per_metric
    for idx, (label, _col, _color) in enumerate(METRICS):
        vis_arr = [False] * total_traces
        for j in range(traces_per_metric):
            vis_arr[idx * traces_per_metric + j] = True
        buttons.append(
            dict(
                label=label,
                method="update",
                args=[
                    {"visible": vis_arr},
                    {"yaxis.title": label, "title": f"Three Centuries of English Fiction (1700–2009): {label}"},
                ],
            )
        )

    fig.add_vline(x=1929, line_dash="dot", line_color="#94a3b8", annotation_text="1929 US Public Domain Boundary", annotation_position="top right")
    fig.update_layout(
        title="Three Centuries of English Fiction (1700–2009): Latinate % (All Words)",
        xaxis_title="Publication Year",
        yaxis_title="Latinate % (All Words)",
        height=580,
        template="plotly_white",
        legend=dict(orientation="h", yanchor="bottom", y=-0.22, xanchor="center", x=0.5),
        margin=dict(t=95, l=60, r=25, b=85),
        updatemenus=[
            dict(
                buttons=buttons,
                direction="down",
                showactive=True,
                x=0.0,
                xanchor="left",
                y=1.14,
                yanchor="top",
                bgcolor="#f8fafc",
                bordercolor="#cbd5e1",
            )
        ],
    )
    return fig


def build_chart_02_uk_vs_us(df: pd.DataFrame) -> go.Figure:
    sub = df[df["pub_year"] >= 1750].copy()
    groups = [
        ("British & Irish (UK/IE)", sub[sub["pub_region"].isin(["UK", "Ireland"])], COLORS["UK"], "rgba(29,78,216,0.14)"),
        ("American (US)", sub[sub["pub_region"] == "US"], COLORS["US"], "rgba(220,38,38,0.14)"),
        ("Commonwealth (CA/AU/NZ/IN)", sub[sub["pub_region"].isin(["Canada", "Australia", "New Zealand", "India"])], COLORS["Commonwealth"], "rgba(5,150,105,0.14)"),
    ]
    fig = go.Figure()
    traces_per_metric = len(groups) * 2
    for idx, (label, col, _color) in enumerate(METRICS):
        vis = idx == 0
        for gname, gdf, gcol, fillcol in groups:
            agg = _bin_stats(gdf, col, bin_size=10, min_n=12)
            fig.add_trace(
                go.Scatter(
                    x=list(agg["bin_year"]) + list(agg["bin_year"])[::-1],
                    y=list(agg["mean"] + agg["ci95"]) + list(agg["mean"] - agg["ci95"])[::-1],
                    fill="toself",
                    fillcolor=fillcol,
                    line=dict(color="rgba(0,0,0,0)"),
                    showlegend=False,
                    visible=vis,
                    hoverinfo="skip",
                )
            )
            fig.add_trace(
                go.Scatter(
                    x=agg["bin_year"],
                    y=agg["mean"],
                    mode="lines+markers",
                    name=f"{gname} (n={len(gdf):,})",
                    visible=vis,
                    line=dict(color=gcol, width=2.8),
                    marker=dict(size=6),
                    customdata=np.stack([agg["n"], agg["ci95"]], axis=-1) if len(agg) else None,
                    hovertemplate=f"<b>{gname}</b> %{{x}}s (n=%{{customdata[0]:.0f}})<br>Mean: <b>%{{y:.2f}}%</b> (±%{{customdata[1]:.2f}}%)<extra></extra>",
                )
            )

    buttons = []
    total_traces = len(METRICS) * traces_per_metric
    for idx, (label, _col, _color) in enumerate(METRICS):
        vis_arr = [False] * total_traces
        for j in range(traces_per_metric):
            vis_arr[idx * traces_per_metric + j] = True
        buttons.append(
            dict(
                label=label,
                method="update",
                args=[{"visible": vis_arr}, {"yaxis.title": label, "title": f"British vs. American vs. Commonwealth Fiction (1750–2009): {label}"}],
            )
        )

    fig.update_layout(
        title="British vs. American vs. Commonwealth Fiction (1750–2009): Latinate % (All Words)",
        xaxis_title="Decade",
        yaxis_title="Latinate % (All Words)",
        height=540,
        template="plotly_white",
        legend=dict(orientation="h", yanchor="bottom", y=-0.22, xanchor="center", x=0.5),
        margin=dict(t=95, l=60, r=25, b=85),
        updatemenus=[dict(buttons=buttons, direction="down", showactive=True, x=0.0, xanchor="left", y=1.14, yanchor="top", bgcolor="#f8fafc", bordercolor="#cbd5e1")],
    )
    return fig


def build_chart_03_gender(df: pd.DataFrame) -> go.Figure:
    sub = df[df["gender"].isin(["m", "f"]) & (df["pub_year"] >= 1800)].copy()
    groups = [
        ("Men", sub[sub["gender"] == "m"], COLORS["Men"], "rgba(37,99,235,0.14)"),
        ("Women", sub[sub["gender"] == "f"], COLORS["Women"], "rgba(225,29,72,0.14)"),
    ]
    fig = go.Figure()
    traces_per_metric = len(groups) * 2
    for idx, (label, col, _color) in enumerate(METRICS):
        vis = idx == 0
        for gname, gdf, gcol, fillcol in groups:
            agg = _bin_stats(gdf, col, bin_size=10, min_n=10)
            fig.add_trace(
                go.Scatter(
                    x=list(agg["bin_year"]) + list(agg["bin_year"])[::-1],
                    y=list(agg["mean"] + agg["ci95"]) + list(agg["mean"] - agg["ci95"])[::-1],
                    fill="toself",
                    fillcolor=fillcol,
                    line=dict(color="rgba(0,0,0,0)"),
                    showlegend=False,
                    visible=vis,
                    hoverinfo="skip",
                )
            )
            fig.add_trace(
                go.Scatter(
                    x=agg["bin_year"],
                    y=agg["mean"],
                    mode="lines+markers",
                    name=f"{gname} (n={len(gdf):,})",
                    visible=vis,
                    line=dict(color=gcol, width=2.8),
                    marker=dict(size=6),
                    customdata=np.stack([agg["n"], agg["ci95"]], axis=-1) if len(agg) else None,
                    hovertemplate=f"<b>{gname}</b> %{{x}}s (n=%{{customdata[0]:.0f}})<br>Mean: <b>%{{y:.2f}}%</b> (±%{{customdata[1]:.2f}}%)<extra></extra>",
                )
            )

    buttons = []
    total_traces = len(METRICS) * traces_per_metric
    for idx, (label, _col, _color) in enumerate(METRICS):
        vis_arr = [False] * total_traces
        for j in range(traces_per_metric):
            vis_arr[idx * traces_per_metric + j] = True
        buttons.append(
            dict(
                label=label,
                method="update",
                args=[{"visible": vis_arr}, {"yaxis.title": label, "title": f"Author Gender & Macro-Etymology Across Two Centuries (1800–2009): {label}"}],
            )
        )

    fig.update_layout(
        title="Author Gender & Macro-Etymology Across Two Centuries (1800–2009): Latinate % (All Words)",
        xaxis_title="Decade",
        yaxis_title="Latinate % (All Words)",
        height=520,
        template="plotly_white",
        legend=dict(orientation="h", yanchor="bottom", y=-0.22, xanchor="center", x=0.5),
        margin=dict(t=95, l=60, r=25, b=85),
        updatemenus=[dict(buttons=buttons, direction="down", showactive=True, x=0.0, xanchor="left", y=1.14, yanchor="top", bgcolor="#f8fafc", bordercolor="#cbd5e1")],
    )
    return fig


def build_chart_04_canon_vs_archive(df: pd.DataFrame) -> go.Figure:
    sub = df[df["pub_year"] >= 1800].copy()
    groups = [
        ("Frequently Reprinted / Popular", sub[sub["in_freq_reprinted"] == 1], COLORS["Reprinted"], "rgba(124,58,237,0.14)"),
        ("General Library Archive", sub[sub["in_freq_reprinted"] == 0], COLORS["Archive"], "rgba(100,116,139,0.14)"),
    ]
    fig = go.Figure()
    traces_per_metric = len(groups) * 2
    for idx, (label, col, _color) in enumerate(METRICS):
        vis = idx == 0
        for gname, gdf, gcol, fillcol in groups:
            agg = _bin_stats(gdf, col, bin_size=10, min_n=12)
            fig.add_trace(
                go.Scatter(
                    x=list(agg["bin_year"]) + list(agg["bin_year"])[::-1],
                    y=list(agg["mean"] + agg["ci95"]) + list(agg["mean"] - agg["ci95"])[::-1],
                    fill="toself",
                    fillcolor=fillcol,
                    line=dict(color="rgba(0,0,0,0)"),
                    showlegend=False,
                    visible=vis,
                    hoverinfo="skip",
                )
            )
            fig.add_trace(
                go.Scatter(
                    x=agg["bin_year"],
                    y=agg["mean"],
                    mode="lines+markers",
                    name=f"{gname} (n={len(gdf):,})",
                    visible=vis,
                    line=dict(color=gcol, width=2.8),
                    marker=dict(size=6),
                    customdata=np.stack([agg["n"], agg["ci95"]], axis=-1) if len(agg) else None,
                    hovertemplate=f"<b>{gname}</b> %{{x}}s (n=%{{customdata[0]:.0f}})<br>Mean: <b>%{{y:.2f}}%</b> (±%{{customdata[1]:.2f}}%)<extra></extra>",
                )
            )

    buttons = []
    total_traces = len(METRICS) * traces_per_metric
    for idx, (label, _col, _color) in enumerate(METRICS):
        vis_arr = [False] * total_traces
        for j in range(traces_per_metric):
            vis_arr[idx * traces_per_metric + j] = True
        buttons.append(
            dict(
                label=label,
                method="update",
                args=[{"visible": vis_arr}, {"yaxis.title": label, "title": f"Popular / Reprinted Fiction vs. Library Archive (1800–2009): {label}"}],
            )
        )

    fig.update_layout(
        title="Popular / Reprinted Fiction vs. Library Archive (1800–2009): Latinate % (All Words)",
        xaxis_title="Decade",
        yaxis_title="Latinate % (All Words)",
        height=520,
        template="plotly_white",
        legend=dict(orientation="h", yanchor="bottom", y=-0.22, xanchor="center", x=0.5),
        margin=dict(t=95, l=60, r=25, b=85),
        updatemenus=[dict(buttons=buttons, direction="down", showactive=True, x=0.0, xanchor="left", y=1.14, yanchor="top", bgcolor="#f8fafc", bordercolor="#cbd5e1")],
    )
    return fig


def build_chart_05_layers(df: pd.DataFrame) -> go.Figure:
    sub = df[df["pub_year"] >= 1750].copy()
    sub["bin_year"] = (sub["pub_year"] // 5) * 5 + 2
    agg = (
        sub.groupby("bin_year")[["old_french_pct", "latin_pct", "old_norse_pct", "hellenic_pct"]]
        .agg(["mean", "count"])
    )
    agg = agg[agg[("old_french_pct", "count")] >= 10]
    xs = agg.index.tolist()

    fig = go.Figure()
    for name, col, color in [
        ("Old French (Norman / Anglo-Norman)", "old_french_pct", COLORS["Old French"]),
        ("Direct Latin (Renaissance / Classical)", "latin_pct", COLORS["Latin"]),
        ("Old Norse (Danelaw / Northern)", "old_norse_pct", COLORS["Old Norse"]),
        ("Ancient Greek / Hellenic", "hellenic_pct", COLORS["Hellenic"]),
    ]:
        ys = agg[(col, "mean")].tolist()
        fig.add_trace(
            go.Scatter(
                x=xs,
                y=ys,
                mode="lines+markers",
                name=name,
                line=dict(color=color, width=2.8),
                marker=dict(size=5),
                hovertemplate=f"<b>{name}</b><br>%{{x}}: <b>%{{y:.2f}}%</b><extra></extra>",
            )
        )

    fig.update_layout(
        title="Non-Old-English Etymological Strata Across English Fiction (1750–2009)",
        xaxis_title="Publication Year (5-year bins)",
        yaxis_title="% of Classified Words (Medieval Horizon)",
        height=500,
        template="plotly_white",
        legend=dict(orientation="h", yanchor="bottom", y=-0.22, xanchor="center", x=0.5),
        margin=dict(t=70, l=60, r=25, b=85),
    )
    return fig


def build_chart_06_pg_validation(df: pd.DataFrame, pg_df: pd.DataFrame) -> go.Figure:
    fig = go.Figure()
    htrc_sub = df[(df["pub_year"] >= 1750) & (df["pub_year"] <= 2009)]
    pg_sub = pg_df[pg_df["pub_year"].notna()].copy()
    pg_sub["pub_year"] = pg_sub["pub_year"].astype(int)
    pg_sub = pg_sub[(pg_sub["pub_year"] >= 1750) & (pg_sub["pub_year"] <= 1930)]

    metrics = [
        ("Latinate % (All Words)", "latinate_pct"),
        ("Latinate % (Content Words Only)", "latinate_content_pct"),
        ("Old French % (All Words)", "old_french_pct"),
        ("Direct Latin % (All Words)", "latin_pct"),
        ("Old English % (All Words)", "old_english_pct"),
    ]
    for idx, (label, col) in enumerate(metrics):
        vis = idx == 0
        a_h = _bin_stats(htrc_sub, col, bin_size=5, min_n=10)
        a_p = _bin_stats(pg_sub, col, bin_size=5, min_n=8)
        fig.add_trace(
            go.Scatter(
                x=a_h["bin_year"],
                y=a_h["mean"],
                mode="lines+markers",
                name=f"HTRC NovelTM (EF 2.0, n={len(htrc_sub):,}, 1750–2009)",
                visible=vis,
                line=dict(color="#ea580c", width=3),
                marker=dict(size=5),
            )
        )
        fig.add_trace(
            go.Scatter(
                x=a_p["bin_year"],
                y=a_p["mean"],
                mode="lines+markers",
                name=f"Corpus-DB Project Gutenberg (SpaCy, n={len(pg_sub):,}, 1750–1930)",
                visible=vis,
                line=dict(color="#1d4ed8", width=2.6, dash="dash"),
                marker=dict(size=5),
            )
        )

    buttons = []
    for idx, (label, _col) in enumerate(metrics):
        vis_arr = [False] * (len(metrics) * 2)
        vis_arr[idx * 2] = True
        vis_arr[idx * 2 + 1] = True
        buttons.append(
            dict(
                label=label,
                method="update",
                args=[{"visible": vis_arr}, {"yaxis.title": label, "title": f"Cross-Corpus Validation: HTRC NovelTM vs. Project Gutenberg ({label})"}],
            )
        )

    fig.update_layout(
        title="Cross-Corpus Validation: HTRC NovelTM vs. Project Gutenberg (Latinate % (All Words))",
        xaxis_title="Publication Year (5-year bins)",
        yaxis_title="Latinate % (All Words)",
        height=520,
        template="plotly_white",
        legend=dict(orientation="h", yanchor="bottom", y=-0.22, xanchor="center", x=0.5),
        margin=dict(t=95, l=60, r=25, b=85),
        updatemenus=[dict(buttons=buttons, direction="down", showactive=True, x=0.0, xanchor="left", y=1.14, yanchor="top", bgcolor="#f8fafc", bordercolor="#cbd5e1")],
    )
    return fig


def compute_genre_stats(df: pd.DataFrame, noveltm_dir: Path | None) -> tuple[pd.DataFrame, pd.DataFrame]:
    if noveltm_dir is None or not (noveltm_dir / "metadata" / "titlemeta.tsv").exists():
        return pd.DataFrame(), pd.DataFrame()
    tm = pd.read_csv(
        noveltm_dir / "metadata" / "titlemeta.tsv",
        sep="\t",
        usecols=["docid", "genres", "subjects"],
        low_memory=False,
    )
    merged = df.merge(tm, on="docid", how="left")
    comb = (merged["genres"].fillna("") + " | " + merged["subjects"].fillna("")).str.lower()

    rows = []
    time_rows = []
    for gname, pat in GENRE_RULES:
        sub = merged[comb.str.contains(pat, regex=True)]
        if len(sub) < 15:
            continue
        rows.append(
            {
                "genre": gname,
                "n": len(sub),
                "median_year": int(sub["pub_year"].median()),
                "latinate_mean": float(sub["latinate_pct"].mean()),
                "latinate_content_mean": float(sub["latinate_content_pct"].mean()),
                "old_french_mean": float(sub["old_french_pct"].mean()),
                "latin_mean": float(sub["latin_pct"].mean()),
                "germanic_mean": float(sub["germanic_pct"].mean()),
                "old_english_mean": float(sub["old_english_pct"].mean()),
                "old_norse_mean": float(sub["old_norse_pct"].mean()),
                "hellenic_mean": float(sub["hellenic_pct"].mean()),
            }
        )
        if gname in {
            "Science Fiction",
            "Fantasy",
            "Detective & Mystery",
            "Romance & Love Stories",
            "Western & Frontier",
            "Gothic & Horror",
            "Historical Fiction",
            "Psychological Fiction",
        }:
            sub_t = sub[sub["pub_year"] >= 1860].copy()
            sub_t["bin_year"] = (sub_t["pub_year"] // 20) * 20 + 10
            for by, grp in sub_t.groupby("bin_year"):
                if len(grp) >= 8:
                    time_rows.append(
                        {
                            "genre": gname,
                            "bin_year": int(by),
                            "n": len(grp),
                            "latinate_pct": float(grp["latinate_pct"].mean()),
                            "latin_pct": float(grp["latin_pct"].mean()),
                            "old_norse_pct": float(grp["old_norse_pct"].mean()),
                            "hellenic_pct": float(grp["hellenic_pct"].mean()),
                        }
                    )
    gdf = pd.DataFrame(rows).sort_values("latinate_mean", ascending=True) if rows else pd.DataFrame()
    tdf = pd.DataFrame(time_rows) if time_rows else pd.DataFrame()
    return gdf, tdf


def build_chart_07_genres(gdf: pd.DataFrame) -> go.Figure:
    metrics = [
        ("Latinate % (All Words)", "latinate_mean", COLORS["Latinate"]),
        ("Latinate % (Content Words Only)", "latinate_content_mean", "#d97706"),
        ("Old French % (All Words)", "old_french_mean", COLORS["Old French"]),
        ("Direct Latin % (All Words)", "latin_mean", COLORS["Latin"]),
        ("Old English % (All Words)", "old_english_mean", COLORS["Old English"]),
        ("Old Norse % (All Words)", "old_norse_mean", COLORS["Old Norse"]),
        ("Ancient Greek / Hellenic %", "hellenic_mean", COLORS["Hellenic"]),
    ]
    fig = go.Figure()
    for idx, (label, col, color) in enumerate(metrics):
        ordered = gdf.sort_values(col, ascending=True)
        y_labels = [f"{r.genre} (n={r.n:,})" for r in ordered.itertuples()]
        hover = [
            f"<b>{r.genre}</b> (n={r.n:,}, median yr {r.median_year})<br>"
            f"<b>{label}: {getattr(r, col):.3f}%</b><br>"
            f"Latinate: {r.latinate_mean:.2f}% | Old French: {r.old_french_mean:.2f}% | Direct Latin: {r.latin_mean:.2f}%<br>"
            f"Old English: {r.old_english_mean:.2f}% | Old Norse: {r.old_norse_mean:.2f}% | Hellenic: {r.hellenic_mean:.3f}%"
            for r in ordered.itertuples()
        ]
        fig.add_trace(
            go.Bar(
                y=y_labels,
                x=ordered[col],
                orientation="h",
                visible=(idx == 0),
                marker=dict(color=color),
                text=[f"{v:.3f}%" if col == "hellenic_mean" else f"{v:.2f}%" for v in ordered[col]],
                textposition="outside",
                hovertext=hover,
                hovertemplate="%{hovertext}<extra></extra>",
                name=label,
            )
        )
    buttons = []
    for idx, (label, col, _color) in enumerate(metrics):
        vis = [i == idx for i in range(len(metrics))]
        ordered = gdf.sort_values(col, ascending=True)
        y_labels = [f"{r.genre} (n={r.n:,})" for r in ordered.itertuples()]
        buttons.append(
            dict(
                label=label,
                method="update",
                args=[
                    {"visible": vis},
                    {
                        "title": f"Macro-Etymology Across {len(gdf)} Fiction Genres (1700–2009): {label}",
                        "xaxis.title": label,
                        "yaxis.categoryorder": "array",
                        "yaxis.categoryarray": y_labels,
                    },
                ],
            )
        )
    fig.update_layout(
        title=f"Macro-Etymology Across {len(gdf)} Fiction Genres (1700–2009): Latinate % (All Words)",
        xaxis_title="Latinate % (All Words)",
        height=680,
        template="plotly_white",
        showlegend=False,
        margin=dict(t=95, l=240, r=65, b=50),
        updatemenus=[dict(buttons=buttons, direction="down", showactive=True, x=0.0, xanchor="left", y=1.11, yanchor="top", bgcolor="#f8fafc", bordercolor="#cbd5e1")],
    )
    return fig


def build_chart_08_genre_evolution(tdf: pd.DataFrame) -> go.Figure:
    fig = go.Figure()
    genres = sorted(tdf["genre"].unique())
    metrics = [
        ("Latinate % (All Words)", "latinate_pct"),
        ("Direct Latin %", "latin_pct"),
        ("Old Norse %", "old_norse_pct"),
        ("Ancient Greek / Hellenic %", "hellenic_pct"),
    ]
    palette = ["#ea580c", "#2563eb", "#7c3aed", "#dc2626", "#059669", "#d97706", "#0891b2", "#db2777"]
    for m_idx, (label, col) in enumerate(metrics):
        vis = m_idx == 0
        for g_idx, gname in enumerate(genres):
            sub = tdf[tdf["genre"] == gname].sort_values("bin_year")
            fig.add_trace(
                go.Scatter(
                    x=sub["bin_year"],
                    y=sub[col],
                    mode="lines+markers",
                    name=gname,
                    visible=vis,
                    line=dict(color=palette[g_idx % len(palette)], width=2.5),
                    marker=dict(size=6),
                    customdata=sub["n"],
                    hovertemplate=f"<b>{gname}</b> (~%{{x}}s, n=%{{customdata}})<br>{label}: <b>%{{y:.3f}}%</b><extra></extra>",
                )
            )
    buttons = []
    n_g = len(genres)
    for m_idx, (label, _col) in enumerate(metrics):
        vis_arr = [False] * (len(metrics) * n_g)
        for j in range(n_g):
            vis_arr[m_idx * n_g + j] = True
        buttons.append(
            dict(
                label=label,
                method="update",
                args=[{"visible": vis_arr}, {"yaxis.title": label, "title": f"Genre Evolution Over Time (1860–2009): {label}"}],
            )
        )
    fig.update_layout(
        title="Genre Evolution Over Time (1860–2009): Latinate % (All Words)",
        xaxis_title="20-Year Period Midpoint",
        yaxis_title="Latinate % (All Words)",
        height=520,
        template="plotly_white",
        legend=dict(orientation="h", yanchor="bottom", y=-0.24, xanchor="center", x=0.5),
        margin=dict(t=95, l=60, r=25, b=95),
        updatemenus=[dict(buttons=buttons, direction="down", showactive=True, x=0.0, xanchor="left", y=1.14, yanchor="top", bgcolor="#f8fafc", bordercolor="#cbd5e1")],
    )
    return fig


def generate_htrc_report(
    htrc_dir: Path,
    output_dir: Path,
    pg_summary: Path | None = None,
    noveltm_dir: Path | None = None,
    min_classified_pct: float = 85.0,
    min_tokens: int = 10000,
) -> dict:
    df = _load_htrc_df(htrc_dir, min_classified_pct=min_classified_pct, min_tokens=min_tokens)
    output_dir.mkdir(parents=True, exist_ok=True)
    charts_dir = output_dir / "charts"
    charts_dir.mkdir(parents=True, exist_ok=True)

    f1 = build_chart_01_over_time(df)
    f2 = build_chart_02_uk_vs_us(df)
    f3 = build_chart_03_gender(df)
    f4 = build_chart_04_canon_vs_archive(df)
    f5 = build_chart_05_layers(df)

    h1 = _write_standalone_chart(f1, charts_dir / "htrc_01_over_time_1700_2009.html", "Three Centuries of English Fiction (1700–2009)")
    h2 = _write_standalone_chart(f2, charts_dir / "htrc_02_uk_vs_us_1750_2009.html", "British vs. American vs. Commonwealth Fiction (1750–2009)")
    h3 = _write_standalone_chart(f3, charts_dir / "htrc_03_gender_1800_2009.html", "Author Gender & Macro-Etymology (1800–2009)")
    h4 = _write_standalone_chart(f4, charts_dir / "htrc_04_canon_vs_archive_1800_2009.html", "Popular/Reprinted vs. Library Archive (1800–2009)")
    h5 = _write_standalone_chart(f5, charts_dir / "htrc_05_etymological_layers_1750_2009.html", "Non-Old-English Etymological Strata (1750–2009)")

    pg_section = ""
    if pg_summary and pg_summary.exists():
        pg_df = pd.read_parquet(pg_summary)
        f6 = build_chart_06_pg_validation(df, pg_df)
        h6 = _write_standalone_chart(f6, charts_dir / "htrc_06_htrc_vs_gutenberg_validation.html", "Cross-Corpus Validation: HTRC vs. Project Gutenberg")
        pg_section = f"""
  <section id="validation">
    <h2>6. Cross-Corpus Validation: HTRC Extracted Features vs. Corpus-DB Project Gutenberg</h2>
    <p class="lead">Comparing two completely independent pipelines—HTRC Extracted Features 2.0 (OCR + NovelTM metadata, 1750–2009) against Corpus-DB's clean Project Gutenberg / TEI SpaCy parses (1750–1929).</p>
    <div class="chart-card">{h6}</div>
  </section>
"""

    genre_section = ""
    gdf, gtdf = compute_genre_stats(df, noveltm_dir)
    if not gdf.empty:
        f7 = build_chart_07_genres(gdf)
        h7 = _write_standalone_chart(f7, charts_dir / "htrc_07_genres_etymology.html", "Macro-Etymology Across Fiction Genres (1700–2009)")
        evo_html = ""
        if not gtdf.empty:
            f8 = build_chart_08_genre_evolution(gtdf)
            h8 = _write_standalone_chart(f8, charts_dir / "htrc_08_genre_evolution.html", "Genre Evolution Over Time (1860–2009)")
            evo_html = f"""
    <h3>Genre Trajectories Over Time (1860–2009)</h3>
    <div class="chart-card">{h8}</div>
"""
        genre_section = f"""
  <section id="genres">
    <h2>7. Macro-Etymology Across {len(gdf)} Literary Genres (1700–2009)</h2>
    <p class="lead">Use the dropdown to re-sort genres by Latinate, Old French, Direct Latin, Old English, Old Norse, or Ancient Greek (Hellenic)—notice how Science Fiction leads Ancient Greek &amp; Direct Latin while Fantasy and Westerns lead Old English &amp; Old Norse.</p>
    <div class="chart-card">{h7}</div>
    {evo_html}
  </section>
"""

    n_1800_50 = int(((df["pub_year"] >= 1800) & (df["pub_year"] <= 1850)).sum())
    n_post_1929 = int((df["pub_year"] > 1929).sum())
    tot_tokens = int(df["total_word_tokens"].sum())

    master_html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Three Centuries of English Fiction (1700–2009): Macro-Etymological Analysis</title>
<script src="{PLOTLY_CDN}"></script>
<style>
  body {{ margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; color: #1f2937; background: #f8fafc; line-height: 1.6; }}
  header {{ background: linear-gradient(135deg, #0f172a, #1e293b); color: #f8fafc; padding: 38px 24px 32px; }}
  .wrap {{ max-width: 1120px; margin: 0 auto; padding: 0 20px; }}
  h1 {{ margin: 0 0 10px; font-size: 2rem; }}
  .sub {{ color: #cbd5e1; max-width: 820px; margin: 0 0 20px; }}
  .kpis {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 12px; }}
  .kpi {{ background: rgba(255,255,255,0.08); border: 1px solid rgba(255,255,255,0.14); border-radius: 10px; padding: 12px 14px; }}
  .kpi .v {{ font-size: 1.45rem; font-weight: 700; color: #ffffff; }}
  .kpi .k {{ font-size: 0.8rem; color: #cbd5e1; }}
  main {{ padding: 28px 0 60px; }}
  section {{ margin-bottom: 42px; }}
  h2 {{ font-size: 1.45rem; margin-bottom: 8px; color: #0f172a; }}
  .lead {{ color: #475569; margin: 0 0 16px; }}
  .chart-card {{ background: #ffffff; border: 1px solid #e2e8f0; border-radius: 12px; padding: 14px; box-shadow: 0 1px 3px rgba(15,23,42,0.05); }}
  footer {{ background: #0f172a; color: #94a3b8; padding: 20px; font-size: 0.85rem; }}
</style>
</head>
<body>
<header>
  <div class="wrap">
    <h1>Three Centuries of English Fiction (1700–2009): Macro-Etymology via HTRC Extracted Features</h1>
    <p class="sub">Analyzing {len(df):,} deduplicated English-language novels ({tot_tokens/1e9:.2f} billion word tokens) from HathiTrust Research Center Extracted Features 2.0 and Ted Underwood's NovelTM metadata with the Macro-Etymological Analyzer (Kaikki/Wiktionary + Glottolog, Medieval Horizon).</p>
    <div class="kpis">
      <div class="kpi"><div class="v">{len(df):,}</div><div class="k">Quality-Filtered Novels</div></div>
      <div class="kpi"><div class="v">{tot_tokens/1e9:.2f}B</div><div class="k">Word Tokens Analyzed</div></div>
      <div class="kpi"><div class="v">{n_1800_50:,}</div><div class="k">Novels in 1800–1850</div></div>
      <div class="kpi"><div class="v">{n_post_1929:,}</div><div class="k">Post-1929 Novels (1930–2009)</div></div>
      <div class="kpi"><div class="v">{df['classified_pct'].median():.1f}%</div><div class="k">Median Classified Rate</div></div>
    </div>
  </div>
</header>
<main class="wrap">
  <section id="over-time">
    <h2>1. Etymological Evolution Across Three Centuries (1700–2009)</h2>
    <p class="lead">5-year rolling mean and interquartile range across all {len(df):,} deduplicated novels, overlaid with Underwood's human-verified subset (dashed purple). Use the dropdown to switch between Latinate, Old French, Direct Latin, Germanic, Old English, Old Norse, and Ancient Greek.</p>
    <div class="chart-card">{h1}</div>
  </section>

  <section id="regions">
    <h2>2. British vs. American vs. Commonwealth Fiction (1750–2009)</h2>
    <p class="lead">Comparing UK/Irish, US, and Commonwealth publishing traditions with 95% confidence ribbons across 260 years.</p>
    <div class="chart-card">{h2}</div>
  </section>

  <section id="gender">
    <h2>3. Author Gender &amp; Etymology (1800–2009)</h2>
    <p class="lead">Testing etymological register differences by author gender across two full centuries on the human-verified NovelTM subsets (95% confidence ribbons).</p>
    <div class="chart-card">{h3}</div>
  </section>

  <section id="canon">
    <h2>4. Frequently Reprinted / Popular Fiction vs. the General Library Archive (1800–2009)</h2>
    <p class="lead">Comparing novels reprinted repeatedly within 25 years of publication against the broader HathiTrust fiction archive.</p>
    <div class="chart-card">{h4}</div>
  </section>

  <section id="layers">
    <h2>5. Non-Old-English Etymological Strata (1750–2009)</h2>
    <p class="lead">Tracking Old French, Direct Latin, Old Norse, and Ancient Greek trajectories independently from the mid-18th century to 2009.</p>
    <div class="chart-card">{h5}</div>
  </section>
  {pg_section}
  {genre_section}
</main>
<footer>
  <div class="wrap">Generated by The Macro-Etymological Analyzer (<code>macro-etym.org</code>) · HTRC Extracted Features 2.0 (CC-BY 4.0) · NovelTM Metadata (Underwood, Kimutis, Witte).</div>
</footer>
</body>
</html>
"""
    master_path = output_dir / "htrc-noveltm-macroetymology-1700-2009.html"
    master_path.write_text(master_html, encoding="utf-8")

    # Compute decade summary stats for quick CLI printout
    df["decade"] = (df["pub_year"] // 10) * 10
    dec_tbl = (
        df.groupby("decade")[["latinate_pct", "old_french_pct", "latin_pct", "germanic_pct", "old_english_pct", "old_norse_pct", "hellenic_pct"]]
        .agg(["count", "mean"])
    )
    summary = {
        "master_html": str(master_path),
        "novels": len(df),
        "novels_1800_1850": n_1800_50,
        "novels_1930_2009": n_post_1929,
        "total_word_tokens": tot_tokens,
        "median_classified_pct": round(float(df["classified_pct"].median()), 2),
        "genres": gdf.sort_values("latinate_mean", ascending=False).to_dict(orient="records") if not gdf.empty else [],
        "decades": {
            f"{int(d)}s": {
                "n": int(dec_tbl.loc[d, ("latinate_pct", "count")]),
                "latinate_pct": round(float(dec_tbl.loc[d, ("latinate_pct", "mean")]), 2),
                "old_french_pct": round(float(dec_tbl.loc[d, ("old_french_pct", "mean")]), 2),
                "latin_pct": round(float(dec_tbl.loc[d, ("latin_pct", "mean")]), 2),
                "old_english_pct": round(float(dec_tbl.loc[d, ("old_english_pct", "mean")]), 2),
                "old_norse_pct": round(float(dec_tbl.loc[d, ("old_norse_pct", "mean")]), 2),
                "hellenic_pct": round(float(dec_tbl.loc[d, ("hellenic_pct", "mean")]), 3),
            }
            for d in dec_tbl.index
        },
    }
    return summary


def main() -> int:
    ap = argparse.ArgumentParser(description="Generate interactive 1700–2009 HTRC macro-etymology HTML report")
    ap.add_argument("--htrc-dir", type=Path, required=True, help="Directory with htrc_etymology.sqlite / Parquet outputs")
    ap.add_argument("--output-dir", type=Path, required=True, help="Output directory for HTML report & charts/")
    ap.add_argument("--pg-summary", type=Path, default=None, help="Optional Corpus-DB works_etymology_summary.parquet for cross-validation chart")
    ap.add_argument("--noveltm-dir", type=Path, default=None, help="Optional noveltmmeta directory for genre analysis")
    ap.add_argument("--min-classified-pct", type=float, default=85.0)
    ap.add_argument("--min-tokens", type=int, default=10000)
    args = ap.parse_args()

    res = generate_htrc_report(
        htrc_dir=args.htrc_dir,
        output_dir=args.output_dir,
        pg_summary=args.pg_summary,
        noveltm_dir=args.noveltm_dir,
        min_classified_pct=args.min_classified_pct,
        min_tokens=args.min_tokens,
    )
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
