#!/usr/bin/env python3
"""
Generate an interactive, publication-ready HTML dashboard AND standalone blog-embeddable
Plotly charts from Macro-Etymological Analyzer's Corpus-DB v2 batch Parquet outputs.

Designed for direct inspection and embedding on jonreeve.com:
  - <out>/english-novels-macroetymology.html   (full interactive multi-section report)
  - <out>/charts/01_latinate_over_time.html    (10,000+ dated novels, 1700–1926, trend + IQR + metric selector)
  - <out>/charts/02_genres_etymology.html      (22 genres: Latinate, Old French, Direct Latin, Old English, Old Norse, Hellenic)
  - <out>/charts/03_genres_stacked_profile.html(22 genres stacked/grouped etymological composition)
  - <out>/charts/04_dickens_over_time.html     (Charles Dickens career trajectory + OLS + language breakdown)
  - <out>/charts/05_author_trajectories.html   (Interactive multi-author career explorer: Dickens, Trollope, James, Wells, Hardy, Conrad, Scott, Melville, Twain, Eliot, Austen, Wharton, Doyle, London)
  - <out>/charts/06_joyce_portrait_sections.html (Recreated 2015 Portrait of the Artist analysis at 19-section + 5-chapter resolution)
  - <out>/charts/07_gender_over_time.html      (Expanding 2014 The Waves gender question across thousands of dated novels)
  - <out>/charts/08_translation_traditions.html(British vs. American vs. French/Russian/German translations)
  - <out>/charts/09_corpus_extremes.html       (Interactive scatter + searchable extremes: Most/Least Latinate, Most Hellenic, Most Old Norse)
"""

from __future__ import annotations

import argparse
import html as html_lib
import json
import math
import sqlite3
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import plotly.io as pio
import pyarrow.parquet as pq

from macroetym.corpus_batch import _LexiconResolver, _choose_resolution
from macroetym.main import Analysis, get_db_path

PLOTLY_CDN = "https://cdn.plot.ly/plotly-2.35.2.min.js"

# Coordinate colors with Macro-Etymological Analyzer's canonical palette
COLORS = {
    "Germanic": "#1f77b4",
    "Latinate": "#ff7f0e",
    "Old English": "#2563eb",
    "Old Norse": "#0891b2",
    "Old French": "#ea580c",
    "Latin": "#dc2626",
    "Ancient Greek": "#9467bd",
    "Hellenic": "#9467bd",
    "Celtic": "#8c564b",
    "Semitic": "#17becf",
    "Other": "#6b7280",
}

# 22 distinct, well-populated literary genres combining Wikidata genre + LCSH + PG bookshelf
GENRE_RULES: list[tuple[str, str]] = [
    (
        "Political & Philosophical",
        "(ws.scheme='genre' AND ws.value IN ('political fiction','philosophical fiction','dystopian fiction','utopian fiction')) "
        "OR (ws.scheme='lcsh' AND (LOWER(ws.value) LIKE '%political fiction%' OR LOWER(ws.value) LIKE '%philosophical fiction%' OR LOWER(ws.value) LIKE '%utopias%'))",
    ),
    (
        "Epistolary Novel",
        "(ws.scheme='genre' AND ws.value='epistolary novel') OR (ws.scheme='lcsh' AND LOWER(ws.value) LIKE '%epistolary%')",
    ),
    (
        "Psychological Fiction",
        "(ws.scheme='genre' AND ws.value='psychological fiction') OR (ws.scheme='lcsh' AND LOWER(ws.value) LIKE '%psychological fiction%')",
    ),
    (
        "Gothic & Horror",
        "(ws.scheme='genre' AND ws.value IN ('Gothic fiction','horror fiction')) OR (ws.scheme='lcsh' AND (LOWER(ws.value) LIKE '%gothic%' OR LOWER(ws.value) LIKE '%horror%' OR LOWER(ws.value) LIKE '%ghost stories%'))",
    ),
    (
        "Historical Fiction",
        "(ws.scheme='genre' AND ws.value='historical fiction') OR (ws.scheme='bookshelf' AND ws.value IN ('Category: Historical Novels','Historical Fiction')) OR (ws.scheme='lcsh' AND LOWER(ws.value) LIKE '%historical fiction%')",
    ),
    (
        "Science Fiction",
        "(ws.scheme='genre' AND ws.value='science fiction') OR (ws.scheme='bookshelf' AND ws.value='Science Fiction') OR (ws.scheme='lcsh' AND LOWER(ws.value) LIKE '%science fiction%')",
    ),
    (
        "Fantasy & Mythology",
        "(ws.scheme='genre' AND ws.value='fantasy') OR (ws.scheme='lcsh' AND LOWER(ws.value) LIKE '%fantasy fiction%') OR (ws.scheme='bookshelf' AND ws.value='Category: Mythology, Legends & Folklore')",
    ),
    (
        "Bildungsroman",
        "(ws.scheme='genre' AND ws.value='Bildungsroman') OR (ws.scheme='lcsh' AND LOWER(ws.value) LIKE '%bildungsroman%')",
    ),
    (
        "Realist & Social Novel",
        "(ws.scheme='genre' AND ws.value IN ('realist novel','social fiction')) OR (ws.scheme='lcsh' AND LOWER(ws.value) LIKE '%social life and customs%')",
    ),
    (
        "Satire & Humour",
        "(ws.scheme='genre' AND ws.value IN ('satirical fiction','comedy','comic novel')) OR (ws.scheme='bookshelf' AND ws.value='Category: Humour') OR (ws.scheme='lcsh' AND (LOWER(ws.value) LIKE '%humorous stories%' OR LOWER(ws.value) LIKE '%satire%'))",
    ),
    (
        "Detective & Mystery",
        "(ws.scheme='genre' AND ws.value IN ('detective fiction','mystery fiction','crime fiction')) OR (ws.scheme='bookshelf' AND ws.value='Category: Crime, Thrillers and Mystery') OR (ws.scheme='lcsh' AND (LOWER(ws.value) LIKE '%detective and mystery%' OR LOWER(ws.value) LIKE '%mystery fiction%'))",
    ),
    (
        "Domestic Fiction",
        "(ws.scheme='lcsh' AND (LOWER(ws.value) LIKE '%domestic fiction%' OR LOWER(ws.value) LIKE '%families -- fiction%'))",
    ),
    (
        "Romance & Love Stories",
        "(ws.scheme='genre' AND ws.value='romantic fiction') OR (ws.scheme='bookshelf' AND ws.value='Category: Romance') OR (ws.scheme='lcsh' AND LOWER(ws.value) LIKE '%love stories%')",
    ),
    (
        "War & Military Fiction",
        "(ws.scheme='genre' AND ws.value='military fiction') OR (ws.scheme='lcsh' AND (LOWER(ws.value) LIKE '%war stories%' OR LOWER(ws.value) LIKE '%world war, 1914-1918 -- fiction%')) OR (ws.scheme='bookshelf' AND ws.value='Category: History - Warfare')",
    ),
    (
        "Nautical & Sea Stories",
        "(ws.scheme='genre' AND ws.value='nautical fiction') OR (ws.scheme='lcsh' AND LOWER(ws.value) LIKE '%sea stories%')",
    ),
    (
        "Adventure Fiction",
        "(ws.scheme='genre' AND ws.value='adventure fiction') OR (ws.scheme='bookshelf' AND ws.value='Category: Adventure') OR (ws.scheme='lcsh' AND LOWER(ws.value) LIKE '%adventure stories%')",
    ),
    (
        "Western & Frontier",
        "(ws.scheme='lcsh' AND (LOWER(ws.value) LIKE '%western stories%' OR LOWER(ws.value) LIKE '%frontier and pioneer life%'))",
    ),
    (
        "Children's & Young Adult",
        "(ws.scheme='genre' AND ws.value IN ('children''s fiction','young adult fiction')) OR (ws.scheme='bookshelf' AND ws.value IN ('Category: Children & Young Adult Reading','Children''s Fiction','Children''s Literature','Children''s Book Series')) OR (ws.scheme='lcsh' AND LOWER(ws.value) LIKE '%juvenile fiction%')",
    ),
    (
        "Religious & Christian Fiction",
        "(ws.scheme='lcsh' AND (LOWER(ws.value) LIKE '%christian fiction%' OR LOWER(ws.value) LIKE '%christian life%')) OR (ws.scheme='bookshelf' AND ws.value='Category: Religion/Spirituality')",
    ),
    (
        "Travel & Lost World",
        "(ws.scheme='genre' AND ws.value IN ('travel literature','lost world fiction')) OR (ws.scheme='lcsh' AND LOWER(ws.value) LIKE '%voyages and travels%')",
    ),
    (
        "Short Stories",
        "(ws.scheme='bookshelf' AND ws.value='Category: Short Stories') OR (ws.scheme='lcsh' AND LOWER(ws.value) LIKE '%short stories%')",
    ),
    (
        "Classics & Nobel Prize",
        "(ws.scheme='bookshelf' AND ws.value IN ('Category: Classics of Literature','Nobel Prizes in Literature'))",
    ),
]

TRADITION_RULES: list[tuple[str, str]] = [
    ("French Literature (trans.)", "ws.scheme='bookshelf' AND ws.value IN ('Category: French Literature','FR Littérature')"),
    ("British Literature", "ws.scheme='bookshelf' AND ws.value='Category: British Literature'"),
    ("German Literature (trans.)", "ws.scheme='bookshelf' AND ws.value='Category: German Literature'"),
    ("Russian Literature (trans.)", "ws.scheme='bookshelf' AND ws.value='Category: Russian Literature'"),
    ("American Literature", "ws.scheme='bookshelf' AND ws.value='Category: American Literature'"),
]

# Author canonical prefixes and sensible career date ranges (filters out posthumous reissues/typos)
FEATURED_AUTHORS: list[tuple[str, str, int, int]] = [
    ("Charles Dickens", "Dickens, Charles", 1835, 1875),
    ("Anthony Trollope", "Trollope, Anthony", 1845, 1885),
    ("Henry James", "James, Henry", 1870, 1920),
    ("H. G. Wells", "Wells, H. G.", 1894, 1945),
    ("Thomas Hardy", "Hardy, Thomas", 1870, 1900),
    ("Joseph Conrad", "Conrad, Joseph", 1894, 1925),
    ("Walter Scott", "Scott, Walter", 1805, 1835),
    ("Herman Melville", "Melville, Herman", 1845, 1895),
    ("Mark Twain", "Twain, Mark", 1865, 1910),
    ("George Eliot", "Eliot, George", 1855, 1882),
    ("Jane Austen", "Austen, Jane", 1800, 1820),
    ("Edith Wharton", "Wharton, Edith", 1895, 1938),
    ("Arthur Conan Doyle", "Doyle, Arthur Conan", 1886, 1930),
    ("Jack London", "London, Jack", 1899, 1920),
]

LANDMARK_TITLES = [
    ("Robinson Crusoe", "Defoe"),
    ("Gulliver's Travels", "Swift"),
    ("Pride and Prejudice", "Austen"),
    ("Frankenstein", "Shelley"),
    ("Jane Eyre", "Brontë"),
    ("Wuthering Heights", "Brontë"),
    ("Moby-Dick", "Melville"),
    ("Moby Dick", "Melville"),
    ("Bleak House", "Dickens"),
    ("Great Expectations", "Dickens"),
    ("Middlemarch", "Eliot"),
    ("Adventures of Huckleberry Finn", "Twain"),
    ("The Picture of Dorian Gray", "Wilde"),
    ("Dracula", "Stoker"),
    ("Heart of Darkness", "Conrad"),
    ("The Golden Bowl", "James"),
    ("A Portrait of the Artist as a Young Man", "Joyce"),
    ("Ulysses", "Joyce"),
    ("Mrs. Dalloway", "Woolf"),
    ("Mrs Dalloway", "Woolf"),
]


def _ols_line(xs: np.ndarray, ys: np.ndarray) -> tuple[float, float, float]:
    """Returns (slope, intercept, pearson_r)."""
    if len(xs) < 2:
        return 0.0, float(np.mean(ys)) if len(ys) else 0.0, 0.0
    slope, intercept = np.polyfit(xs, ys, 1)
    r = float(np.corrcoef(xs, ys)[0, 1]) if np.std(xs) > 0 and np.std(ys) > 0 else 0.0
    return float(slope), float(intercept), r


def _write_standalone_chart(fig: go.Figure, dest: Path, title: str, subtitle: str = "") -> str:
    """Writes a self-contained, blog-embeddable HTML file for a single Plotly figure and returns its inner div HTML."""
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


def compute_portrait_sections(
    annotations_dir: Path,
    etym_db_path: Path,
    manifestation_id: str = "oe:portrait@f00f5ed",
) -> pd.DataFrame | None:
    """
    Re-creates Jon Reeve's 2015 'A Portrait of the Artist as a Young Man' analysis
    directly from the pre-annotated TEI SpaCy Parquet tokens at 19-section resolution
    (and rolled up into the 5 canonical chapters).
    """
    ann_db = annotations_dir / "annotations.sqlite"
    con = sqlite3.connect(f"file:{ann_db}?mode=ro", uri=True)
    row = con.execute(
        "SELECT tokens_blob_sha256 FROM manifestation_annotations WHERE manifestation_id = ? LIMIT 1",
        (manifestation_id,),
    ).fetchone()
    con.close()
    if row is None:
        return None
    sha = row[0]
    pq_path = annotations_dir / "blobs" / sha[:2] / f"{sha}.parquet"
    if not pq_path.exists():
        return None

    tbl = pq.read_table(pq_path, columns=["segment_idx", "text", "lemma", "pos", "is_stop", "is_alpha"])
    seg_idxs = tbl["segment_idx"].to_pylist()
    texts = tbl["text"].to_pylist()
    lemmas = tbl["lemma"].to_pylist()
    poss = tbl["pos"].to_pylist()
    stops = tbl["is_stop"].to_pylist()
    alphas = tbl["is_alpha"].to_pylist()

    skip_pos = {"PROPN", "PUNCT", "SPACE", "NUM", "SYM", "X"}
    per_seg: dict[int, Counter] = {}
    seg_snippets: dict[int, list[str]] = {}
    for sidx, txt, lem, pos, is_stop, is_alpha in zip(seg_idxs, texts, lemmas, poss, stops, alphas):
        if sidx not in seg_snippets:
            seg_snippets[sidx] = []
        if len(seg_snippets[sidx]) < 14 and txt.strip():
            seg_snippets[sidx].append(txt.strip())
        if not is_alpha or pos in skip_pos or not txt:
            continue
        ct = txt.rstrip(".").lower()
        cl = (lem or txt).rstrip(".").lower()
        if not ct:
            continue
        if sidx not in per_seg:
            per_seg[sidx] = Counter()
        per_seg[sidx][(cl, ct, pos, bool(is_stop))] += 1

    # Canonical chapter mapping for the 19 sections of Portrait (Ch1: 0-3, Ch2: 4-8, Ch3: 9-11, Ch4: 12-14, Ch5: 15-18)
    def sec_to_chapter(s: int) -> int:
        if s <= 3:
            return 1
        if s <= 8:
            return 2
        if s <= 11:
            return 3
        if s <= 14:
            return 4
        return 5

    etym_con = sqlite3.connect(f"file:{etym_db_path}?mode=ro", uri=True)
    try:
        resolver = _LexiconResolver(etym_con, lang="eng")
        rows = []
        for sidx in sorted(per_seg.keys()):
            subfam_all = Counter()
            subfam_con = Counter()
            lang_all = Counter()
            lang_con = Counter()
            cls_all = 0
            cls_con = 0
            tot = 0
            for (cl, ct, pos, is_stop), cnt in per_seg[sidx].items():
                tot += cnt
                _, res = _choose_resolution(resolver, cl, ct, pos)
                if res is None:
                    continue
                med = res["depths"].get("medieval")
                if not med:
                    continue
                cls_all += cnt
                subfam_all[med["subfamily"]] += cnt
                lang_all[med["language_name"]] += cnt
                if not is_stop:
                    cls_con += cnt
                    subfam_con[med["subfamily"]] += cnt
                    lang_con[med["language_name"]] += cnt
            ch = sec_to_chapter(sidx)
            snippet = " ".join(seg_snippets.get(sidx, []))[:85]
            rows.append(
                {
                    "section_idx": sidx + 1,
                    "chapter": f"Chapter {ch}",
                    "chapter_num": ch,
                    "label": f"Ch.{ch} §{sidx + 1}",
                    "snippet": snippet,
                    "word_tokens": tot,
                    "latinate_pct": 100.0 * subfam_all["Latinate"] / max(1, cls_all),
                    "germanic_pct": 100.0 * subfam_all["Germanic"] / max(1, cls_all),
                    "hellenic_pct": 100.0 * subfam_all["Hellenic"] / max(1, cls_all),
                    "old_french_pct": 100.0 * lang_all["Old French"] / max(1, cls_all),
                    "latin_pct": 100.0 * lang_all["Latin"] / max(1, cls_all),
                    "old_english_pct": 100.0 * lang_all["Old English"] / max(1, cls_all),
                    "latinate_content_pct": 100.0 * subfam_con["Latinate"] / max(1, cls_con),
                    "old_french_content_pct": 100.0 * lang_con["Old French"] / max(1, cls_con),
                    "latin_content_pct": 100.0 * lang_con["Latin"] / max(1, cls_con),
                    "hellenic_content_pct": 100.0 * subfam_con["Hellenic"] / max(1, cls_con),
                    "cls_all": cls_all,
                    "cls_con": cls_con,
                    "lat_all_cnt": subfam_all["Latinate"],
                    "lat_con_cnt": subfam_con["Latinate"],
                    "fro_all_cnt": lang_all["Old French"],
                    "la_all_cnt": lang_all["Latin"],
                    "hel_all_cnt": subfam_all["Hellenic"],
                }
            )
    finally:
        etym_con.close()
    return pd.DataFrame(rows)


def build_chart_01_over_time(df: pd.DataFrame) -> go.Figure:
    """Chart 1: Etymological proportions over time (1700-1926) with metric dropdown + rolling trend + IQR."""
    dated = df[df["pub_year"].notna()].copy()
    dated["pub_year"] = dated["pub_year"].astype(int)
    # Focus on core historical span of the novel (1700-1930)
    dated = dated[(dated["pub_year"] >= 1700) & (dated["pub_year"] <= 1930)].copy()

    # Sample up to 3,500 individual works for crisp interactive scatter hover while computing exact trends on ALL dated works
    rng = np.random.default_rng(42)
    # Always include famous landmarks in scatter points
    is_landmark = pd.Series(False, index=dated.index)
    for t_sub, a_sub in LANDMARK_TITLES:
        m = dated["title"].str.contains(t_sub, case=False, na=False) & dated["author"].str.contains(a_sub, case=False, na=False)
        is_landmark |= m

    lm_df = dated[is_landmark].drop_duplicates(subset=["title"]).copy()
    rest_df = dated[~is_landmark]
    if len(rest_df) > 1000:
        rest_sample = rest_df.sample(n=1000, random_state=42)
    else:
        rest_sample = rest_df
    scatter_df = pd.concat([rest_sample, lm_df], ignore_index=True)

    # Bin by 5-year windows (1750-1925) for smooth rolling statistics on ALL dated novels
    dated_trend = dated[(dated["pub_year"] >= 1740) & (dated["pub_year"] <= 1929)].copy()
    dated_trend["bin_year"] = (dated_trend["pub_year"] // 5) * 5 + 2

    metrics = [
        ("Latinate % (All Words)", "latinate_pct", COLORS["Latinate"]),
        ("Latinate % (Content Words Only)", "latinate_content_pct", "#d97706"),
        ("Old French % (All Words)", "old_french_pct", COLORS["Old French"]),
        ("Direct Latin % (All Words)", "latin_pct", COLORS["Latin"]),
        ("Germanic % (All Words)", "germanic_pct", COLORS["Germanic"]),
        ("Old English % (All Words)", "old_english_pct", COLORS["Old English"]),
        ("Old Norse % (All Words)", "old_norse_pct", COLORS["Old Norse"]),
        ("Ancient Greek / Hellenic % (All Words)", "hellenic_pct", COLORS["Hellenic"]),
    ]

    fig = go.Figure()
    traces_per_metric = 4  # scatter, IQR band, 5-yr mean, landmark markers

    for idx, (label, col, color) in enumerate(metrics):
        vis = idx == 0
        agg = (
            dated_trend.groupby("bin_year")[col]
            .agg(
                mean="mean",
                median="median",
                q25=lambda s: np.percentile(s, 25),
                q75=lambda s: np.percentile(s, 75),
                n="count",
            )
            .reset_index()
        )
        agg = agg[agg["n"] >= 8]

        # 1. Background scatter
        hover_txt = [
            f"<b>{r.title}</b><br>{r.author} ({r.pub_year})<br>{label}: <b>{getattr(r, col):.2f}%</b>"
            f"<br>Old French: {r.old_french_pct:.1f}% | Latin: {r.latin_pct:.1f}% | Old English: {r.old_english_pct:.1f}%"
            for r in scatter_df.itertuples()
        ]
        fig.add_trace(
            go.Scattergl(
                x=scatter_df["pub_year"],
                y=scatter_df[col],
                mode="markers",
                name="Individual Novels (sample)",
                visible=vis,
                marker=dict(size=4.5, color=color, opacity=0.22),
                text=hover_txt,
                hovertemplate="%{text}<extra></extra>",
            )
        )

        # 2. IQR shaded ribbon (25th–75th percentile across ALL dated novels)
        fig.add_trace(
            go.Scatter(
                x=list(agg["bin_year"]) + list(agg["bin_year"])[::-1],
                y=list(agg["q75"]) + list(agg["q25"])[::-1],
                fill="toself",
                fillcolor="rgba(100,116,139,0.16)",
                line=dict(color="rgba(0,0,0,0)"),
                name="Interquartile Range (25th–75th %ile)",
                visible=vis,
                hoverinfo="skip",
            )
        )

        # 3. 5-year mean line across ALL dated novels
        fig.add_trace(
            go.Scatter(
                x=agg["bin_year"],
                y=agg["mean"],
                mode="lines+markers",
                name=f"5-Year Mean (all {len(dated_trend):,} dated novels)",
                visible=vis,
                line=dict(color="#111827", width=3),
                marker=dict(size=5, color=color, line=dict(width=1.2, color="#111827")),
                customdata=np.stack([agg["median"], agg["n"]], axis=-1),
                hovertemplate="<b>%{x}s</b> (n=%{customdata[1]:.0f})<br>Mean: <b>%{y:.2f}%</b><br>Median: %{customdata[0]:.2f}%<extra></extra>",
            )
        )

        # 4. Highlighted canonical landmarks
        lm_hover = [
            f"<b>★ {r.title}</b><br>{r.author} ({r.pub_year})<br>{label}: <b>{getattr(r, col):.2f}%</b>"
            for r in lm_df.itertuples()
        ]
        fig.add_trace(
            go.Scatter(
                x=lm_df["pub_year"],
                y=lm_df[col],
                mode="markers",
                name="Canonical Landmarks",
                visible=vis,
                marker=dict(size=9, symbol="diamond", color="#111827", line=dict(width=1.5, color="#ffffff")),
                text=lm_hover,
                hovertemplate="%{text}<extra></extra>",
            )
        )

    buttons = []
    total_traces = len(metrics) * traces_per_metric
    for idx, (label, _col, _color) in enumerate(metrics):
        vis_arr = [False] * total_traces
        for j in range(traces_per_metric):
            vis_arr[idx * traces_per_metric + j] = True
        buttons.append(
            dict(
                label=label,
                method="update",
                args=[
                    {"visible": vis_arr},
                    {"yaxis.title": label, "title": f"Etymological Evolution of the English Novel (1700–1930): {label}"},
                ],
            )
        )

    fig.update_layout(
        title="Etymological Evolution of the English Novel (1700–1930): Latinate % (All Words)",
        xaxis_title="Original Publication Year",
        yaxis_title="Latinate % (All Words)",
        height=560,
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


def compute_genre_stats(df: pd.DataFrame, meta_db: Path) -> pd.DataFrame:
    con = sqlite3.connect(f"file:{meta_db}?mode=ro", uri=True)
    work_set = set(df["work_id"])
    df_idx = df.set_index("work_id")
    rows = []
    for genre_name, where_clause in GENRE_RULES:
        wids = [
            r[0]
            for r in con.execute(f"SELECT DISTINCT ws.work_id FROM work_subjects ws WHERE {where_clause}").fetchall()
            if r[0] in work_set
        ]
        if len(wids) < 10:
            continue
        sub = df_idx.loc[wids]
        rows.append(
            {
                "genre": genre_name,
                "n": len(sub),
                "latinate_mean": float(sub["latinate_pct"].mean()),
                "latinate_ci": float(1.96 * sub["latinate_pct"].std() / math.sqrt(len(sub))),
                "latinate_content_mean": float(sub["latinate_content_pct"].mean()),
                "germanic_mean": float(sub["germanic_pct"].mean()),
                "old_english_mean": float(sub["old_english_pct"].mean()),
                "old_norse_mean": float(sub["old_norse_pct"].mean()),
                "old_french_mean": float(sub["old_french_pct"].mean()),
                "latin_mean": float(sub["latin_pct"].mean()),
                "hellenic_mean": float(sub["hellenic_pct"].mean()),
                "hellenic_ci": float(1.96 * sub["hellenic_pct"].std() / math.sqrt(len(sub))),
                "celtic_mean": float(sub["celtic_pct"].mean()),
                "semitic_mean": float(sub["semitic_pct"].mean()),
            }
        )
    con.close()
    return pd.DataFrame(rows).sort_values("latinate_mean", ascending=True)


def build_chart_02_genres_sortable(gdf: pd.DataFrame) -> go.Figure:
    """Chart 2: 22 Literary Genres — interactively switch between Latinate, Old French, Direct Latin, Old English, Old Norse, Hellenic!"""
    metrics = [
        ("Latinate % (All Words)", "latinate_mean", COLORS["Latinate"]),
        ("Latinate % (Content Words Only)", "latinate_content_mean", "#d97706"),
        ("Old French % (Medieval Horizon)", "old_french_mean", COLORS["Old French"]),
        ("Direct Latin % (Medieval Horizon)", "latin_mean", COLORS["Latin"]),
        ("Old English % (Medieval Horizon)", "old_english_mean", COLORS["Old English"]),
        ("Old Norse % (Medieval Horizon)", "old_norse_mean", COLORS["Old Norse"]),
        ("Ancient Greek / Hellenic % (cf. Brown Corpus 2013)", "hellenic_mean", COLORS["Hellenic"]),
    ]

    fig = go.Figure()
    for idx, (label, col, color) in enumerate(metrics):
        ordered = gdf.sort_values(col, ascending=True)
        y_labels = [f"{r.genre} (n={r.n:,})" for r in ordered.itertuples()]
        hover = [
            f"<b>{r.genre}</b> (n={r.n:,} novels)<br>"
            f"<b>{label}: {getattr(r, col):.2f}%</b><br>"
            f"Latinate: {r.latinate_mean:.2f}% (Content: {r.latinate_content_mean:.2f}%)<br>"
            f"Old French: {r.old_french_mean:.2f}% | Direct Latin: {r.latin_mean:.2f}%<br>"
            f"Old English: {r.old_english_mean:.2f}% | Old Norse: {r.old_norse_mean:.2f}% | Hellenic: {r.hellenic_mean:.2f}%"
            for r in ordered.itertuples()
        ]
        fig.add_trace(
            go.Bar(
                y=y_labels,
                x=ordered[col],
                orientation="h",
                visible=(idx == 0),
                marker=dict(color=color),
                text=[f"{v:.2f}%" for v in ordered[col]],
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
                        "title": f"Macro-Etymology Across {len(gdf)} Literary Genres: {label}",
                        "xaxis.title": label,
                        "yaxis.categoryorder": "array",
                        "yaxis.categoryarray": y_labels,
                    },
                ],
            )
        )

    fig.update_layout(
        title=f"Macro-Etymology Across {len(gdf)} Literary Genres: Latinate % (All Words)",
        xaxis_title="Latinate % (All Words)",
        height=720,
        template="plotly_white",
        showlegend=False,
        margin=dict(t=95, l=230, r=60, b=50),
        updatemenus=[
            dict(
                buttons=buttons,
                direction="down",
                showactive=True,
                x=0.0,
                xanchor="left",
                y=1.11,
                yanchor="top",
                bgcolor="#f8fafc",
                bordercolor="#cbd5e1",
            )
        ],
    )
    return fig


def build_chart_03_genres_breakdown(gdf: pd.DataFrame) -> go.Figure:
    """Chart 3: Multi-language grouped bar chart comparing Old French, Direct Latin, Old Norse, and Ancient Greek across genres."""
    ordered = gdf.sort_values("latinate_mean", ascending=False)
    fig = go.Figure()
    for name, col, color in [
        ("Old French", "old_french_mean", COLORS["Old French"]),
        ("Direct Latin", "latin_mean", COLORS["Latin"]),
        ("Old Norse", "old_norse_mean", COLORS["Old Norse"]),
        ("Ancient Greek (Hellenic)", "hellenic_mean", COLORS["Hellenic"]),
    ]:
        fig.add_trace(
            go.Bar(
                name=name,
                x=ordered["genre"],
                y=ordered[col],
                marker_color=color,
                hovertemplate=f"<b>%{{x}}</b><br>{name}: <b>%{{y:.2f}}%</b><extra></extra>",
            )
        )
    fig.update_layout(
        title="Non-Old-English Stratum by Genre: Old French vs. Direct Latin vs. Old Norse vs. Ancient Greek",
        barmode="stack",
        xaxis_title="Literary Genre (sorted by total Latinate %)",
        yaxis_title="Mean Share of Classified Words (%)",
        xaxis_tickangle=-35,
        height=540,
        template="plotly_white",
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="center", x=0.5),
        margin=dict(t=90, l=60, r=25, b=145),
    )
    return fig


# Audited non-novels, miscellanies, memoirs, treatises, and duplicate omnibus entries
# excluded from single-author career trajectories (Chart 4 & Chart 5)
AUTHOR_CAREER_EXCLUDED_SUBSTRINGS: tuple[str, ...] = (
    "the whole family",            # 12 co-authors (incl. Henry James)
    "no thoroughfare",             # Dickens + Wilkie Collins
    "lazy tour of two idle",       # Dickens + Wilkie Collins
    "the gilded age",              # Twain + Charles Dudley Warner
    "kempton-wace letters",        # Jack London + Anna Strunsky
    "master humphrey's clock",     # Dickens frame miscellany
    "pearl-fishing",               # Dickens Household Words anthology
    "reprinted pieces",            # Dickens essays/sketches
    "mugby junction",              # Dickens Christmas story collection
    "a modern utopia",             # Wells philosophical treatise
    "boon",                        # Wells parody miscellany
    "roughing it",                 # Twain travelogue
    "a tramp abroad",              # Twain travelogue
    "life on the mississippi",     # Twain memoir/travelogue
    "the road",                    # Jack London autobiographical memoir
    "palliser novels",             # Duplicate of Can You Forgive Her?
    "mary gresley",                # Trollope short stories (An Editor's Tales)
    "the finer grain",             # Henry James short story collection
    "the two magics",              # Henry James two-novella collection (dups Turn of the Screw)
    "the greater inclination",     # Edith Wharton short stories
    "the turtles of tasman",       # Jack London short stories
    "a son of the sun",            # Jack London short stories
    "lady of the lake",            # Walter Scott narrative poem
    "scenes of clerical life",     # George Eliot novella collection
)


def _extract_author_df(df: pd.DataFrame, prefix: str, yr_min: int, yr_max: int) -> pd.DataFrame:
    sub = df[
        df["author"].str.startswith(prefix, na=False)
        & (~df["author"].str.contains(";", na=False))
        & df["pub_year"].notna()
        & (df["total_word_tokens"] >= 35_000)
    ].copy()
    if "is_single_author_novel" in sub.columns:
        sub = sub[sub["is_single_author_novel"]]
    sub["pub_year"] = sub["pub_year"].astype(int)
    sub = sub[(sub["pub_year"] >= yr_min) & (sub["pub_year"] <= yr_max)]

    # Exclude audited co-authored works, non-novels, miscellanies, and omnibus duplicates
    t_low = sub["title"].str.lower().fillna("")
    excl_mask = pd.Series(False, index=sub.index)
    for pat in AUTHOR_CAREER_EXCLUDED_SUBSTRINGS:
        if pat in ("boon", "the road"):
            excl_mask |= t_low.str.strip() == pat
        else:
            excl_mask |= t_low.str.contains(pat, regex=False)
    sub = sub[~excl_mask].copy()

    # Deduplicate same core title (strip subtitles after ':', ';', '—', ', complete')
    core = (
        sub["title"]
        .str.lower()
        .str.split(r"[:;—–]|,\s*complete", n=1, regex=True)
        .str[0]
        .str.replace(r"[^a-z0-9]+", " ", regex=True)
        .str.strip()
    )
    sub["title_norm"] = core
    sub = sub.sort_values("total_word_tokens", ascending=False).drop_duplicates(subset=["title_norm"])
    return sub.sort_values(["pub_year", "title"])


def build_chart_04_dickens(df: pd.DataFrame) -> tuple[go.Figure, pd.DataFrame]:
    """Chart 4: Charles Dickens deep-dive — does Dickens's etymological profile shift across his career (1836-1870)?"""
    dickens = _extract_author_df(df, "Dickens, Charles", 1835, 1875)
    xs = dickens["pub_year"].to_numpy(dtype=float)

    fig = go.Figure()
    series = [
        ("Latinate % (All Words)", "latinate_pct", COLORS["Latinate"], True),
        ("Latinate % (Content Words Only)", "latinate_content_pct", "#d97706", False),
        ("Old French %", "old_french_pct", COLORS["Old French"], True),
        ("Direct Latin %", "latin_pct", COLORS["Latin"], True),
        ("Old Norse %", "old_norse_pct", COLORS["Old Norse"], False),
    ]
    for name, col, color, show_init in series:
        ys = dickens[col].to_numpy(dtype=float)
        slope, intercept, r = _ols_line(xs, ys)
        hover = [
            f"<b>{row.title}</b> ({row.pub_year})<br>"
            f"{name}: <b>{getattr(row, col):.2f}%</b><br>"
            f"Latinate: {row.latinate_pct:.2f}% (Content: {row.latinate_content_pct:.2f}%)<br>"
            f"Old French: {row.old_french_pct:.2f}% | Latin: {row.latin_pct:.2f}% | Old English: {row.old_english_pct:.2f}%<br>"
            f"Tokens: {row.total_word_tokens:,}"
            for row in dickens.itertuples()
        ]
        fig.add_trace(
            go.Scatter(
                x=dickens["pub_year"],
                y=dickens[col],
                mode="markers+text" if col == "latinate_pct" else "markers+lines",
                name=f"{name} (r={r:+.2f}, {slope*10:+.2f}%/decade)",
                visible=True if show_init else "legendonly",
                marker=dict(size=10 if col == "latinate_pct" else 7, color=color, line=dict(width=1, color="#ffffff")),
                line=dict(color=color, width=1.5, dash="dot") if col != "latinate_pct" else None,
                text=[t[:22] + ("…" if len(t) > 22 else "") for t in dickens["title"]] if col == "latinate_pct" else None,
                textposition="top center",
                textfont=dict(size=9, color="#374151"),
                hovertext=hover,
                hovertemplate="%{hovertext}<extra></extra>",
            )
        )
        if col == "latinate_pct" and len(xs) >= 3:
            x_line = np.linspace(xs.min(), xs.max(), 50)
            fig.add_trace(
                go.Scatter(
                    x=x_line,
                    y=slope * x_line + intercept,
                    mode="lines",
                    name=f"Latinate Linear Trend (r={r:+.2f})",
                    line=dict(color="#111827", width=2.2, dash="dash"),
                    hoverinfo="skip",
                )
            )

    fig.update_layout(
        title=f"Charles Dickens Over Time ({len(dickens)} Novels, {dickens['pub_year'].min()}–{dickens['pub_year'].max()}): Etymological Profile Across His Career",
        xaxis_title="Original Publication Year",
        yaxis_title="Share of Classified Words (%)",
        height=560,
        template="plotly_white",
        legend=dict(orientation="h", yanchor="bottom", y=-0.26, xanchor="center", x=0.5),
        margin=dict(t=70, l=60, r=30, b=105),
    )
    return fig, dickens


def build_chart_05_authors_explorer(df: pd.DataFrame) -> tuple[go.Figure, pd.DataFrame]:
    """Chart 5: Interactive author career trajectory selector across 14 canonical novelists."""
    fig = go.Figure()
    author_summaries = []
    traces_per_author = 3  # Latinate all + trend, Latinate content

    valid_authors = []
    for display_name, prefix, y0, y1 in FEATURED_AUTHORS:
        sub = _extract_author_df(df, prefix, y0, y1)
        if len(sub) >= 5:
            valid_authors.append((display_name, sub))

    for idx, (display_name, sub) in enumerate(valid_authors):
        vis = idx == 0
        xs = sub["pub_year"].to_numpy(dtype=float)
        ys_all = sub["latinate_pct"].to_numpy(dtype=float)
        ys_con = sub["latinate_content_pct"].to_numpy(dtype=float)
        slope_all, int_all, r_all = _ols_line(xs, ys_all)
        slope_con, _int_con, r_con = _ols_line(xs, ys_con)
        author_summaries.append(
            {
                "author": display_name,
                "n_novels": len(sub),
                "span": f"{sub['pub_year'].min()}–{sub['pub_year'].max()}",
                "mean_latinate": float(ys_all.mean()),
                "slope_per_decade": slope_all * 10.0,
                "r": r_all,
                "mean_latinate_content": float(ys_con.mean()),
                "slope_content_per_decade": slope_con * 10.0,
                "r_content": r_con,
            }
        )

        hover = [
            f"<b>{row.title}</b> ({row.pub_year})<br>"
            f"Latinate (all): <b>{row.latinate_pct:.2f}%</b> | Content-only: <b>{row.latinate_content_pct:.2f}%</b><br>"
            f"Old French: {row.old_french_pct:.2f}% | Direct Latin: {row.latin_pct:.2f}% | Old English: {row.old_english_pct:.2f}% | Hellenic: {row.hellenic_pct:.2f}%"
            for row in sub.itertuples()
        ]
        fig.add_trace(
            go.Scatter(
                x=sub["pub_year"],
                y=sub["latinate_pct"],
                mode="markers+text",
                name="Latinate % (All Words)",
                visible=vis,
                marker=dict(size=10, color=COLORS["Latinate"], line=dict(width=1, color="#ffffff")),
                text=[t[:20] + ("…" if len(t) > 20 else "") for t in sub["title"]],
                textposition="top center",
                textfont=dict(size=9, color="#374151"),
                hovertext=hover,
                hovertemplate="%{hovertext}<extra></extra>",
            )
        )
        x_line = np.linspace(xs.min(), xs.max(), 40)
        fig.add_trace(
            go.Scatter(
                x=x_line,
                y=slope_all * x_line + int_all,
                mode="lines",
                name=f"Trend (r={r_all:+.2f}, {slope_all*10:+.2f}%/decade)",
                visible=vis,
                line=dict(color="#111827", width=2.2, dash="dash"),
                hoverinfo="skip",
            )
        )
        fig.add_trace(
            go.Scatter(
                x=sub["pub_year"],
                y=sub["latinate_content_pct"],
                mode="markers+lines",
                name="Latinate % (Content Words Only)",
                visible=vis,
                yaxis="y2",
                marker=dict(size=7, color="#2563eb", opacity=0.75),
                line=dict(color="#2563eb", width=1.4, dash="dot"),
                hovertext=hover,
                hovertemplate="%{hovertext}<extra></extra>",
            )
        )

    buttons = []
    total_traces = len(valid_authors) * traces_per_author
    for idx, (display_name, sub) in enumerate(valid_authors):
        vis_arr = [False] * total_traces
        for j in range(traces_per_author):
            vis_arr[idx * traces_per_author + j] = True
        st = author_summaries[idx]
        buttons.append(
            dict(
                label=f"{display_name} ({st['n_novels']} novels, r={st['r']:+.2f})",
                method="update",
                args=[
                    {"visible": vis_arr},
                    {
                        "title": f"{display_name} ({st['span']}, {st['n_novels']} novels) — "
                        f"Mean Latinate: {st['mean_latinate']:.1f}% | Trend: {st['slope_per_decade']:+.2f}%/decade (r={st['r']:+.2f})"
                    },
                ],
            )
        )

    st0 = author_summaries[0]
    fig.update_layout(
        title=f"{st0['author']} ({st0['span']}, {st0['n_novels']} novels) — "
        f"Mean Latinate: {st0['mean_latinate']:.1f}% | Trend: {st0['slope_per_decade']:+.2f}%/decade (r={st0['r']:+.2f})",
        xaxis_title="Original Publication Year",
        yaxis=dict(title="Latinate % (All Words)", side="left"),
        yaxis2=dict(title="Latinate % (Content Words Only)", overlaying="y", side="right", showgrid=False),
        height=540,
        template="plotly_white",
        legend=dict(orientation="h", yanchor="bottom", y=-0.22, xanchor="center", x=0.5),
        margin=dict(t=95, l=60, r=65, b=85),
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
    return fig, pd.DataFrame(author_summaries)


def build_chart_06_portrait(pdf: pd.DataFrame) -> go.Figure:
    """Chart 6: Recreating Jon Reeve's 2015 'A Portrait of the Artist as a Young Man' paper (19 sections + 5 chapters)."""
    chap_agg = (
        pdf.groupby(["chapter_num", "chapter"])
        .agg(
            cls_all=("cls_all", "sum"),
            cls_con=("cls_con", "sum"),
            lat_all=("lat_all_cnt", "sum"),
            lat_con=("lat_con_cnt", "sum"),
            fro_all=("fro_all_cnt", "sum"),
            la_all=("la_all_cnt", "sum"),
            hel_all=("hel_all_cnt", "sum"),
        )
        .reset_index()
    )
    chap_agg["latinate_pct"] = 100.0 * chap_agg["lat_all"] / chap_agg["cls_all"]
    chap_agg["latinate_content_pct"] = 100.0 * chap_agg["lat_con"] / chap_agg["cls_con"]
    chap_agg["old_french_pct"] = 100.0 * chap_agg["fro_all"] / chap_agg["cls_all"]
    chap_agg["latin_pct"] = 100.0 * chap_agg["la_all"] / chap_agg["cls_all"]
    chap_agg["hellenic_pct"] = 100.0 * chap_agg["hel_all"] / chap_agg["cls_all"]

    fig = go.Figure()
    # View 0 (default): 19 fine-grained sections
    hover_sec = [
        f"<b>{r.label}</b> ({r.word_tokens:,} words)<br>"
        f"<i>\"{html_lib.escape(r.snippet)}…\"</i><br>"
        f"Latinate (all): <b>{r.latinate_pct:.2f}%</b> | Content-only: <b>{r.latinate_content_pct:.2f}%</b><br>"
        f"Old French: {r.old_french_pct:.2f}% | Direct Latin: {r.latin_pct:.2f}% | Hellenic: {r.hellenic_pct:.2f}%"
        for r in pdf.itertuples()
    ]
    fig.add_trace(
        go.Scatter(
            x=pdf["label"],
            y=pdf["latinate_pct"],
            mode="lines+markers",
            name="Latinate % (All Words)",
            line=dict(color=COLORS["Latinate"], width=3),
            marker=dict(size=9),
            hovertext=hover_sec,
            hovertemplate="%{hovertext}<extra></extra>",
        )
    )
    fig.add_trace(
        go.Scatter(
            x=pdf["label"],
            y=pdf["old_french_pct"],
            mode="lines+markers",
            name="Old French %",
            line=dict(color="#fb923c", width=2, dash="dot"),
            marker=dict(size=6),
            hovertext=hover_sec,
            hovertemplate="%{hovertext}<extra></extra>",
        )
    )
    fig.add_trace(
        go.Scatter(
            x=pdf["label"],
            y=pdf["latin_pct"],
            mode="lines+markers",
            name="Direct Latin %",
            line=dict(color=COLORS["Latin"], width=2, dash="dash"),
            marker=dict(size=6),
            hovertext=hover_sec,
            hovertemplate="%{hovertext}<extra></extra>",
        )
    )
    fig.add_trace(
        go.Scatter(
            x=pdf["label"],
            y=pdf["hellenic_pct"],
            mode="lines+markers",
            name="Ancient Greek / Hellenic %",
            line=dict(color=COLORS["Hellenic"], width=2),
            marker=dict(size=6),
            hovertext=hover_sec,
            hovertemplate="%{hovertext}<extra></extra>",
        )
    )

    # View 1: 5 canonical chapters (recreating Figure 2 of the 2013/2015 Portrait paper!)
    fig.add_trace(
        go.Bar(
            x=chap_agg["chapter"],
            y=chap_agg["latinate_pct"],
            name="Latinate % (All Words)",
            visible=False,
            marker_color=COLORS["Latinate"],
            text=[f"{v:.2f}%" for v in chap_agg["latinate_pct"]],
            textposition="outside",
        )
    )
    fig.add_trace(
        go.Bar(
            x=chap_agg["chapter"],
            y=chap_agg["old_french_pct"],
            name="Old French %",
            visible=False,
            marker_color="#fb923c",
            text=[f"{v:.2f}%" for v in chap_agg["old_french_pct"]],
            textposition="outside",
        )
    )
    fig.add_trace(
        go.Bar(
            x=chap_agg["chapter"],
            y=chap_agg["latin_pct"],
            name="Direct Latin %",
            visible=False,
            marker_color=COLORS["Latin"],
            text=[f"{v:.2f}%" for v in chap_agg["latin_pct"]],
            textposition="outside",
        )
    )

    fig.update_layout(
        title="James Joyce, A Portrait of the Artist as a Young Man — Etymological Progression (19 TEI Sections & 5 Chapters)",
        xaxis_title="Section / Chapter (Infancy → Clongowes → Hellfire Sermon → Aesthetic Philosophy → Diary)",
        yaxis_title="Share of Classified Words (%)",
        height=520,
        template="plotly_white",
        barmode="group",
        legend=dict(orientation="h", yanchor="bottom", y=-0.28, xanchor="center", x=0.5),
        margin=dict(t=95, l=60, r=25, b=110),
        updatemenus=[
            dict(
                type="buttons",
                direction="right",
                x=0.0,
                xanchor="left",
                y=1.14,
                yanchor="top",
                buttons=[
                    dict(
                        label="19 TEI Sections (High Resolution)",
                        method="update",
                        args=[{"visible": [True, True, True, True, False, False, False]}],
                    ),
                    dict(
                        label="5 Chapters (2015 Paper View)",
                        method="update",
                        args=[{"visible": [False, False, False, False, True, True, True]}],
                    ),
                ],
            )
        ],
    )
    return fig


def build_chart_07_gender(df: pd.DataFrame) -> go.Figure:
    """Chart 7: Expanding the 2014 'The Waves' gender question across thousands of dated male & female novelists."""
    g = df[df["author_gender"].isin(["male", "female"]) & df["pub_year"].notna()].copy()
    g["pub_year"] = g["pub_year"].astype(int)
    g = g[(g["pub_year"] >= 1800) & (g["pub_year"] <= 1929)]
    g["decade"] = (g["pub_year"] // 10) * 10

    metrics = [
        ("Latinate % (All Words)", "latinate_pct"),
        ("Latinate % (Content Words Only)", "latinate_content_pct"),
        ("Direct Latin %", "latin_pct"),
        ("Old French %", "old_french_pct"),
        ("Ancient Greek / Hellenic %", "hellenic_pct"),
    ]
    fig = go.Figure()
    for m_idx, (label, col) in enumerate(metrics):
        vis = m_idx == 0
        for gender, g_label, g_color in [("male", "Male Authors", "#2563eb"), ("female", "Female Authors", "#e11d48")]:
            sub = g[g["author_gender"] == gender]
            agg = sub.groupby("decade")[col].agg(mean="mean", std="std", n="count").reset_index()
            agg = agg[agg["n"] >= 10]
            agg["ci"] = 1.96 * agg["std"] / np.sqrt(agg["n"])
            fig.add_trace(
                go.Scatter(
                    x=agg["decade"],
                    y=agg["mean"],
                    error_y=dict(type="data", array=agg["ci"], visible=True),
                    mode="lines+markers",
                    name=f"{g_label} (n={len(sub):,})",
                    visible=vis,
                    line=dict(color=g_color, width=3),
                    marker=dict(size=8),
                    customdata=agg["n"],
                    hovertemplate=f"<b>{g_label} — %{{x}}s</b> (n=%{{customdata}})<br>{label}: <b>%{{y:.2f}}%</b><extra></extra>",
                )
            )

    buttons = []
    for m_idx, (label, _col) in enumerate(metrics):
        vis_arr = [False] * (len(metrics) * 2)
        vis_arr[m_idx * 2] = True
        vis_arr[m_idx * 2 + 1] = True
        buttons.append(
            dict(
                label=label,
                method="update",
                args=[
                    {"visible": vis_arr},
                    {"yaxis.title": label, "title": f"Author Gender & Etymology Across 19th–20th Century Novels: {label}"},
                ],
            )
        )

    fig.update_layout(
        title="Author Gender & Etymology Across 19th–20th Century Novels: Latinate % (All Words)",
        xaxis_title="Decade of Publication",
        yaxis_title="Latinate % (All Words)",
        height=490,
        template="plotly_white",
        legend=dict(orientation="h", yanchor="bottom", y=-0.22, xanchor="center", x=0.5),
        margin=dict(t=95, l=60, r=25, b=80),
        updatemenus=[
            dict(
                buttons=buttons,
                direction="down",
                showactive=True,
                x=0.0,
                xanchor="left",
                y=1.15,
                yanchor="top",
                bgcolor="#f8fafc",
                bordercolor="#cbd5e1",
            )
        ],
    )
    return fig


def build_chart_08_traditions(df: pd.DataFrame, meta_db: Path) -> tuple[go.Figure, pd.DataFrame]:
    """Chart 8: Translation & Contact Effects — French/Russian/German translations vs. British & American novels."""
    con = sqlite3.connect(f"file:{meta_db}?mode=ro", uri=True)
    work_set = set(df["work_id"])
    df_idx = df.set_index("work_id")
    rows = []
    for t_name, clause in TRADITION_RULES:
        wids = [
            r[0]
            for r in con.execute(f"SELECT DISTINCT ws.work_id FROM work_subjects ws WHERE {clause}").fetchall()
            if r[0] in work_set
        ]
        sub = df_idx.loc[wids]
        rows.append(
            {
                "tradition": f"{t_name} (n={len(sub):,})",
                "raw_name": t_name,
                "n": len(sub),
                "latinate": float(sub["latinate_pct"].mean()),
                "latinate_content": float(sub["latinate_content_pct"].mean()),
                "old_french": float(sub["old_french_pct"].mean()),
                "latin": float(sub["latin_pct"].mean()),
                "old_english": float(sub["old_english_pct"].mean()),
                "old_norse": float(sub["old_norse_pct"].mean()),
                "hellenic": float(sub["hellenic_pct"].mean()),
            }
        )
    con.close()
    tdf = pd.DataFrame(rows).sort_values("latinate", ascending=False)

    fig = go.Figure()
    for name, col, color in [
        ("Total Latinate %", "latinate", COLORS["Latinate"]),
        ("Old French %", "old_french", "#ea580c"),
        ("Direct Latin %", "latin", COLORS["Latin"]),
        ("Old Norse %", "old_norse", COLORS["Old Norse"]),
        ("Ancient Greek %", "hellenic", COLORS["Hellenic"]),
    ]:
        fig.add_trace(
            go.Bar(
                name=name,
                x=tdf["tradition"],
                y=tdf[col],
                marker_color=color,
                text=[f"{v:.2f}%" for v in tdf[col]],
                textposition="outside",
            )
        )
    fig.update_layout(
        title="Translation & Literary Tradition: Does Translating French Leave a Latinate Signature in English?",
        barmode="group",
        xaxis_title="Literary Tradition / Translation Group",
        yaxis_title="Mean Share of Classified Words (%)",
        height=480,
        template="plotly_white",
        legend=dict(orientation="h", yanchor="bottom", y=-0.22, xanchor="center", x=0.5),
        margin=dict(t=70, l=60, r=25, b=85),
    )
    return fig, tdf


def build_chart_09_extremes_scatter(df: pd.DataFrame) -> go.Figure:
    """Chart 9: Direct Latin vs. Old French scatter highlighting the linguistic extremes of the 14,553-novel corpus."""
    sub = df[df["total_word_tokens"] >= 30000].copy()
    # Select extremes + random background sample
    top_lat = sub.nlargest(25, "latinate_pct")
    bot_lat = sub.nsmallest(25, "latinate_pct")
    top_hel = sub.nlargest(20, "hellenic_pct")
    top_non = sub.nlargest(20, "old_norse_pct")
    bg = sub.sample(n=min(2500, len(sub)), random_state=7)

    fig = go.Figure()
    fig.add_trace(
        go.Scattergl(
            x=bg["old_french_pct"],
            y=bg["latin_pct"],
            mode="markers",
            name="Corpus Sample (2,500 novels)",
            marker=dict(size=4.5, color="#94a3b8", opacity=0.35),
            text=[
                f"<b>{r.title}</b><br>{r.author} ({int(r.pub_year) if pd.notna(r.pub_year) else 'n.d.'})<br>"
                f"Latinate: {r.latinate_pct:.2f}% | Old French: {r.old_french_pct:.2f}% | Direct Latin: {r.latin_pct:.2f}% | Hellenic: {r.hellenic_pct:.2f}%"
                for r in bg.itertuples()
            ],
            hovertemplate="%{text}<extra></extra>",
        )
    )
    for label, grp, color, sym in [
        ("Most Latinate (Top 25)", top_lat, "#dc2626", "diamond"),
        ("Most Germanic / Least Latinate (Bottom 25)", bot_lat, "#2563eb", "circle"),
        ("Most Hellenic / Greek-Rich (Top 20)", top_hel, "#9333ea", "star"),
        ("Most Old-Norse-Rich (Top 20)", top_non, "#0891b2", "triangle-up"),
    ]:
        fig.add_trace(
            go.Scatter(
                x=grp["old_french_pct"],
                y=grp["latin_pct"],
                mode="markers",
                name=label,
                marker=dict(size=9, color=color, symbol=sym, line=dict(width=1, color="#ffffff")),
                text=[
                    f"<b>{r.title}</b><br>{r.author} ({int(r.pub_year) if pd.notna(r.pub_year) else 'n.d.'})<br>"
                    f"Latinate: <b>{r.latinate_pct:.2f}%</b> | Germanic: {r.germanic_pct:.2f}%<br>"
                    f"Old French: {r.old_french_pct:.2f}% | Direct Latin: {r.latin_pct:.2f}% | Old Norse: {r.old_norse_pct:.2f}% | Hellenic: {r.hellenic_pct:.2f}%"
                    for r in grp.itertuples()
                ],
                hovertemplate="%{text}<extra></extra>",
            )
        )

    fig.update_layout(
        title="The Etymological Map of 14,553 English Novels: Old French vs. Direct Latin (Highlighting Extremes)",
        xaxis_title="Old French Share of Classified Words (%)",
        yaxis_title="Direct Latin Share of Classified Words (%)",
        height=540,
        template="plotly_white",
        legend=dict(orientation="h", yanchor="bottom", y=-0.22, xanchor="center", x=0.5),
        margin=dict(t=70, l=60, r=25, b=85),
    )
    return fig


def _render_extremes_table_html(df: pd.DataFrame, col: str, ascending: bool, n: int = 12) -> str:
    sub = df[df["total_word_tokens"] >= 30000].sort_values(col, ascending=ascending).head(n)
    rows_html = []
    for rank, r in enumerate(sub.itertuples(), start=1):
        yr = str(int(r.pub_year)) if pd.notna(r.pub_year) else "—"
        rows_html.append(
            f"<tr><td>{rank}</td><td><strong>{html_lib.escape(str(r.title)[:70])}</strong></td>"
            f"<td>{html_lib.escape(str(r.author)[:40])}</td><td>{yr}</td>"
            f"<td><strong>{getattr(r, col):.2f}%</strong></td>"
            f"<td>{r.old_french_pct:.1f}%</td><td>{r.latin_pct:.1f}%</td>"
            f"<td>{r.old_english_pct:.1f}%</td><td>{r.hellenic_pct:.2f}%</td></tr>"
        )
    return (
        '<table class="data-table"><thead><tr>'
        '<th>#</th><th>Title</th><th>Author</th><th>Year</th>'
        f'<th>{html_lib.escape(col)}</th><th>Old French</th><th>Latin</th><th>Old English</th><th>Hellenic</th>'
        '</tr></thead><tbody>'
        + "".join(rows_html)
        + "</tbody></table>"
    )


def _filter_and_refresh_from_meta(df: pd.DataFrame, meta_db: Path) -> pd.DataFrame:
    """
    Filters `works_etymology_summary` against `meta.sqlite`'s tightened `require_fiction`
    + `ml_form != 'nonfiction'` rules (matching `crates/corpus-core/src/subcorpora.rs`)
    and refreshes `pub_year` from `works.original_pub_year`.
    """
    con = sqlite3.connect(f"file:{meta_db}?mode=ro", uri=True)
    try:
        valid_rows = con.execute(
            """
            SELECT w.work_id, w.original_pub_year
            FROM works w
            WHERE EXISTS (SELECT 1 FROM work_subjects ws WHERE ws.work_id = w.work_id AND (
                (ws.scheme = 'form' AND LOWER(ws.value) IN ('novel', 'fiction', 'novella'))
                OR (ws.scheme = 'lcsh'
                    AND (LOWER(ws.value) LIKE '%fiction%' OR LOWER(ws.value) LIKE '%novel%')
                    AND LOWER(ws.value) NOT LIKE '%non-fiction%'
                    AND LOWER(ws.value) NOT LIKE '%nonfiction%'
                    AND LOWER(ws.value) NOT LIKE '%non fiction%'
                    AND LOWER(ws.value) NOT LIKE '%history and criticism%'
                    AND LOWER(ws.value) NOT LIKE '%-- technique%'
                    AND LOWER(ws.value) NOT LIKE '%fiction -- authorship%'
                    AND LOWER(ws.value) NOT LIKE '%-- bibliography%'
                    AND LOWER(ws.value) NOT LIKE '%-- bibliographies%'
                    AND LOWER(ws.value) NOT LIKE '%-- dictionaries%'
                    AND LOWER(ws.value) NOT LIKE '%-- indexes%'
                    AND LOWER(ws.value) NOT LIKE '%-- study and teaching%'
                    AND LOWER(ws.value) NOT LIKE '%-- periodicals%'
                    AND LOWER(ws.value) NOT LIKE '%novelists%'
                    AND LOWER(ws.value) NOT LIKE '%novelty%')
                OR (ws.scheme = 'genre'
                    AND (LOWER(ws.value) LIKE '%novel%' OR LOWER(ws.value) LIKE '%fiction%')
                    AND LOWER(ws.value) NOT LIKE '%non-fiction%'
                    AND LOWER(ws.value) NOT LIKE '%nonfiction%'
                    AND LOWER(ws.value) NOT LIKE '%non fiction%')
                OR (ws.scheme = 'bookshelf'
                    AND (LOWER(ws.value) LIKE '%fiction%' OR LOWER(ws.value) LIKE '%novel%')
                    AND LOWER(ws.value) NOT LIKE '%non-fiction%'
                    AND LOWER(ws.value) NOT LIKE '%nonfiction%'
                    AND LOWER(ws.value) NOT LIKE '%non fiction%')
            ))
            AND NOT EXISTS (SELECT 1 FROM work_subjects ws WHERE ws.work_id = w.work_id AND (
                (ws.scheme IN ('genre', 'bookshelf')
                    AND (LOWER(ws.value) LIKE '%non-fiction%'
                         OR LOWER(ws.value) LIKE '%nonfiction%'
                         OR LOWER(ws.value) LIKE '%non fiction%'
                         OR LOWER(ws.value) IN (
                             'category: encyclopedias/dictionaries/reference',
                             'category: how to ...',
                             'category: cooking & drinking',
                             'category: law & criminology',
                             'category: teaching & education'
                         )))
                OR (ws.scheme = 'lcsh'
                    AND (LOWER(ws.value) LIKE '%history and criticism%'
                         OR LOWER(ws.value) LIKE '%fiction -- technique%'
                         OR LOWER(ws.value) LIKE '%fiction -- authorship%'
                         OR LOWER(ws.value) LIKE '%fiction -- dictionaries%'
                         OR LOWER(ws.value) LIKE '%fiction -- bibliography%'))
                OR (ws.scheme = 'ml_form' AND LOWER(ws.value) = 'nonfiction')
            ))
            """
        ).fetchall()
        multi_author_ids = {
            r[0]
            for r in con.execute(
                """
                SELECT work_id FROM work_agents
                WHERE role = 'creator'
                GROUP BY work_id
                HAVING COUNT(DISTINCT agent_id) > 1
                """
            ).fetchall()
        }
        non_novel_form_ids = {
            r[0]
            for r in con.execute(
                """
                SELECT DISTINCT ws.work_id FROM work_subjects ws
                WHERE (ws.scheme = 'form' AND LOWER(ws.value) IN ('short story', 'short story collection', 'poem', 'play'))
                   OR (ws.scheme = 'bookshelf' AND LOWER(ws.value) IN (
                       'category: short stories',
                       'category: travel writing',
                       'category: essays, letters & speeches',
                       'category: poetry',
                       'category: plays/films/dramas'
                   ))
                   OR (ws.scheme = 'genre' AND LOWER(ws.value) IN ('short story', 'short story collection'))
                   OR (ws.scheme = 'form' AND LOWER(ws.value) = 'novella'
                       AND NOT EXISTS (SELECT 1 FROM work_subjects w2 WHERE w2.work_id = ws.work_id AND w2.scheme = 'form' AND LOWER(w2.value) = 'novel'))
                """
            ).fetchall()
        }
    finally:
        con.close()
    valid_years = {wid: yr for wid, yr in valid_rows}
    out = df[
        df["work_id"].isin(valid_years)
        & (df["total_word_tokens"] >= 15_000)
        & (df["medieval_classified"] >= 10_000)
    ].copy()
    out["pub_year"] = out["work_id"].map(valid_years).where(out["work_id"].map(valid_years).notna(), out["pub_year"])
    out["is_single_author_novel"] = (
        (~out["work_id"].isin(multi_author_ids))
        & (~out["work_id"].isin(non_novel_form_ids))
        & (~out["author"].str.contains(";", na=False))
    )
    return out


def generate_report(
    etym_dir: Path,
    snapshot_dir: Path,
    annotations_dir: Path,
    output_dir: Path,
) -> dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    charts_dir = output_dir / "charts"
    charts_dir.mkdir(parents=True, exist_ok=True)

    raw_df = pq.read_table(etym_dir / "works_etymology_summary.parquet").to_pandas()
    manifest = json.loads((etym_dir / "etymology_manifest.json").read_text(encoding="utf-8"))
    meta_db = snapshot_dir / "meta.sqlite"
    df = _filter_and_refresh_from_meta(raw_df, meta_db)

    # Build all charts & save standalone embeddable HTML files
    fig1 = build_chart_01_over_time(df)
    h1 = _write_standalone_chart(fig1, charts_dir / "01_latinate_over_time.html", "Etymological Evolution of the English Novel (1700–1930)")

    gdf = compute_genre_stats(df, meta_db)
    fig2 = build_chart_02_genres_sortable(gdf)
    h2 = _write_standalone_chart(fig2, charts_dir / "02_genres_etymology.html", "Macro-Etymology Across 22 Literary Genres")

    fig3 = build_chart_03_genres_breakdown(gdf)
    h3 = _write_standalone_chart(fig3, charts_dir / "03_genres_stacked_profile.html", "Non-Old-English Stratum by Genre")

    fig4, dickens_df = build_chart_04_dickens(df)
    h4 = _write_standalone_chart(fig4, charts_dir / "04_dickens_over_time.html", "Charles Dickens Over Time")

    fig5, author_summary_df = build_chart_05_authors_explorer(df)
    h5 = _write_standalone_chart(fig5, charts_dir / "05_author_trajectories.html", "Author Career Trajectories")

    pdf = compute_portrait_sections(annotations_dir, get_db_path())
    h6 = ""
    if pdf is not None and not pdf.empty:
        fig6 = build_chart_06_portrait(pdf)
        h6 = _write_standalone_chart(fig6, charts_dir / "06_joyce_portrait_progression.html", "Joyce: A Portrait of the Artist as a Young Man")

    fig7 = build_chart_07_gender(df)
    h7 = _write_standalone_chart(fig7, charts_dir / "07_gender_over_time.html", "Author Gender & Etymology Over Time")

    fig8, trad_df = build_chart_08_traditions(df, meta_db)
    h8 = _write_standalone_chart(fig8, charts_dir / "08_translation_traditions.html", "Translation & Literary Tradition")

    fig9 = build_chart_09_extremes_scatter(df)
    h9 = _write_standalone_chart(fig9, charts_dir / "09_corpus_extremes.html", f"Etymological Extremes of {len(df):,} English Novels")

    # Author career summary table HTML
    auth_rows = []
    for r in author_summary_df.sort_values("slope_per_decade", ascending=False).itertuples():
        auth_rows.append(
            f"<tr><td><strong>{html_lib.escape(r.author)}</strong></td><td>{r.n_novels}</td><td>{r.span}</td>"
            f"<td>{r.mean_latinate:.2f}%</td><td>{r.slope_per_decade:+.2f}%</td><td>{r.r:+.2f}</td>"
            f"<td>{r.mean_latinate_content:.2f}%</td><td>{r.r_content:+.2f}</td></tr>"
        )
    auth_table_html = (
        '<table class="data-table"><thead><tr>'
        '<th>Author</th><th>Novels</th><th>Span</th><th>Mean Latinate (All)</th>'
        '<th>Slope / Decade</th><th>Pearson r</th><th>Mean Latinate (Content)</th><th>r (Content)</th>'
        '</tr></thead><tbody>' + "".join(auth_rows) + "</tbody></table>"
    )

    n_dated = int(df["pub_year"].notna().sum())
    mean_lat = float(df["latinate_pct"].mean())
    mean_ger = float(df["germanic_pct"].mean())
    mean_lat_con = float(df["latinate_content_pct"].mean())

    master_html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Macro-Etymological Analysis of {len(df):,} English Novels — Interactive Report</title>
<script src="{PLOTLY_CDN}"></script>
<style>
  :root {{
    --bg: #ffffff;
    --surface: #f8fafc;
    --border: #e2e8f0;
    --text: #0f172a;
    --muted: #475569;
    --accent: #ea580c;
    --accent2: #2563eb;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    padding: 0;
    background: var(--bg);
    color: var(--text);
    font-family: Georgia, "Iowan Old Style", "Palatino Linotype", serif;
    line-height: 1.65;
  }}
  header {{
    background: linear-gradient(135deg, #0f172a 0%, #1e293b 100%);
    color: #f8fafc;
    padding: 48px 24px 40px;
    border-bottom: 4px solid var(--accent);
  }}
  .wrap {{ max-width: 1120px; margin: 0 auto; padding: 0 22px; }}
  header h1 {{ margin: 0 0 12px; font-size: 2.3rem; line-height: 1.2; font-weight: 700; }}
  header p {{ margin: 0; max-width: 820px; color: #cbd5e1; font-size: 1.08rem; }}
  .kpi-grid {{
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
    gap: 14px;
    margin: 28px 0 10px;
  }}
  .kpi {{
    background: rgba(255,255,255,0.07);
    border: 1px solid rgba(255,255,255,0.14);
    border-radius: 10px;
    padding: 14px 16px;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
  }}
  .kpi .val {{ font-size: 1.55rem; font-weight: 700; color: #ffffff; }}
  .kpi .lbl {{ font-size: 0.78rem; text-transform: uppercase; letter-spacing: 0.06em; color: #94a3b8; margin-top: 2px; }}
  nav.toc {{
    position: sticky;
    top: 0;
    z-index: 50;
    background: rgba(255,255,255,0.96);
    backdrop-filter: blur(6px);
    border-bottom: 1px solid var(--border);
    padding: 10px 0;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
    font-size: 0.88rem;
  }}
  nav.toc .wrap {{ display: flex; flex-wrap: wrap; gap: 16px; align-items: center; }}
  nav.toc a {{ color: #334155; text-decoration: none; font-weight: 600; }}
  nav.toc a:hover {{ color: var(--accent); }}
  section {{ padding: 38px 0 26px; border-bottom: 1px solid var(--border); }}
  h2 {{ font-size: 1.65rem; margin: 0 0 8px; color: #0f172a; }}
  h3 {{ font-size: 1.18rem; margin: 26px 0 8px; color: #1e293b; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; }}
  p.lead {{ color: var(--muted); margin: 0 0 18px; max-width: 880px; }}
  .chart-card {{
    background: #ffffff;
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 16px 14px 10px;
    box-shadow: 0 2px 10px rgba(15,23,42,0.04);
    margin: 16px 0;
  }}
  .embed-note {{
    font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
    font-size: 0.78rem;
    color: #64748b;
    margin-top: 6px;
    padding: 6px 10px;
    background: var(--surface);
    border-radius: 6px;
    overflow-x: auto;
  }}
  .data-table {{
    width: 100%;
    border-collapse: collapse;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
    font-size: 0.86rem;
    margin: 14px 0 22px;
  }}
  .data-table th, .data-table td {{
    padding: 8px 10px;
    border-bottom: 1px solid var(--border);
    text-align: left;
  }}
  .data-table th {{ background: var(--surface); font-weight: 700; color: #334155; }}
  .data-table tr:hover td {{ background: #f8fafc; }}
  .commentary-box {{
    background: var(--surface);
    border: 1px solid var(--border);
    border-left: 4px solid var(--accent);
    border-radius: 0 10px 10px 0;
    padding: 16px 20px;
    margin: 14px 0 24px;
    font-size: 0.96rem;
    color: #1e293b;
  }}
  .commentary-box.germanic {{ border-left-color: var(--accent2); }}
  .commentary-box.hellenic {{ border-left-color: #9467bd; }}
  .commentary-box p {{ margin: 0 0 12px; }}
  .commentary-box p:last-child {{ margin-bottom: 0; }}
  .excerpt-grid {{
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(320px, 1fr));
    gap: 14px;
    margin: 14px 0 6px;
  }}
  .excerpt-card {{
    background: #ffffff;
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 13px 15px;
  }}
  .excerpt-meta {{
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
    font-size: 0.8rem;
    font-weight: 700;
    color: #334155;
    margin-bottom: 6px;
  }}
  .excerpt-meta span {{
    font-weight: 500;
    color: #64748b;
  }}
  blockquote.excerpt {{
    margin: 0;
    padding: 0;
    font-style: italic;
    font-size: 0.9rem;
    line-height: 1.55;
    color: #334155;
  }}
  footer {{
    padding: 32px 0 48px;
    color: var(--muted);
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
    font-size: 0.85rem;
  }}
</style>
</head>
<body>
<header>
  <div class="wrap">
    <h1>Macro-Etymological Analysis of {len(df):,} English Novels</h1>
    <p>
      Interactive visual exploration of word-origin strata (Germanic, Old English, Old Norse, Latinate, Old French,
      Direct Latin, and Ancient Greek) across <strong>{manifest['total_word_tokens'] / 1e9:.2f} billion</strong>
      bodymatter word tokens from Corpus-DB v2, built with SpaCy <code>{html_lib.escape(manifest['spacy_model'])}</code>,
      Kaikki/Wiktionary, and Glottolog-CLDF (Medieval historical horizon, ca. 450–1350 CE).
    </p>
    <div class="kpi-grid">
      <div class="kpi"><div class="val">{len(df):,}</div><div class="lbl">English Novels Analyzed</div></div>
      <div class="kpi"><div class="val">{n_dated:,}</div><div class="lbl">With Original Pub Year</div></div>
      <div class="kpi"><div class="val">{manifest['total_word_tokens'] / 1e9:.2f}B</div><div class="lbl">Bodymatter Word Tokens</div></div>
      <div class="kpi"><div class="val">{mean_lat:.1f}% / {mean_lat_con:.1f}%</div><div class="lbl">Mean Latinate (All / Content)</div></div>
      <div class="kpi"><div class="val">{mean_ger:.1f}%</div><div class="lbl">Mean Germanic (All Words)</div></div>
      <div class="kpi"><div class="val">{manifest['unique_word_pos_types']:,}</div><div class="lbl">Unique (Word, POS) Types</div></div>
    </div>
  </div>
</header>

<nav class="toc">
  <div class="wrap">
    <a href="#over-time">1. Over Time</a>
    <a href="#genres">2. By Genre (22)</a>
    <a href="#dickens">3. Dickens &amp; Authors</a>
    <a href="#portrait">4. Joyce’s Portrait</a>
    <a href="#gender">5. Author Gender</a>
    <a href="#translations">6. Translations</a>
    <a href="#extremes">7. Corpus Extremes</a>
  </div>
</nav>

<main class="wrap">
  <section id="over-time">
    <h2>1. Etymology Over Time (1700–1930)</h2>
    <p class="lead">
      Use the dropdown menu to switch between Latinate (all words or content words only), Old French, Direct Latin,
      Germanic, Old English, Old Norse, and Ancient Greek across all {n_dated:,} dated English novels. The solid line
      tracks the exact 5-year corpus mean with the 25th–75th percentile interquartile ribbon; black diamonds highlight
      canonical landmarks.
    </p>
    <div class="chart-card">{h1}</div>
    <div class="embed-note">Blog embed: &lt;iframe src="charts/01_latinate_over_time.html" width="100%" height="600" style="border:0"&gt;&lt;/iframe&gt;</div>
  </section>

  <section id="genres">
    <h2>2. Etymology Across {len(gdf)} Literary Genres</h2>
    <p class="lead">
      Extending the 2013 Brown Corpus genre study (<em>jonreeve.com</em>) from 500 short samples to {len(df):,} full-length
      novels. Use the dropdown to re-sort all {len(gdf)} genres by Latinate, Old French, Direct Latin, Old English, Old Norse,
      or Ancient Greek (Hellenic) — notice how sorting by Hellenic re-ranks genres dramatically compared to Latinate.
    </p>
    <div class="chart-card">{h2}</div>
    <div class="embed-note">Blog embed: &lt;iframe src="charts/02_genres_etymology.html" width="100%" height="760" style="border:0"&gt;&lt;/iframe&gt;</div>

    <h3>Non-Old-English Etymological Layers by Genre</h3>
    <div class="chart-card">{h3}</div>
    <div class="embed-note">Blog embed: &lt;iframe src="charts/03_genres_stacked_profile.html" width="100%" height="580" style="border:0"&gt;&lt;/iframe&gt;</div>
  </section>

  <section id="dickens">
    <h2>3. Do Authors Change Over Their Careers? Charles Dickens &amp; 13 Contemporaries</h2>
    <p class="lead">
      Tracking {len(dickens_df)} dated novels by Charles Dickens ({dickens_df['pub_year'].min()}–{dickens_df['pub_year'].max()})
      alongside complete/near-complete corpora of Anthony Trollope, Henry James, H. G. Wells, Thomas Hardy, Joseph Conrad,
      Walter Scott, Herman Melville, Mark Twain, George Eliot, Jane Austen, Edith Wharton, Arthur Conan Doyle, and Jack London.
      Click legend entries to toggle Old French, Direct Latin, or Content-Words-Only trajectories.
    </p>
    <div class="chart-card">{h4}</div>
    <div class="embed-note">Blog embed: &lt;iframe src="charts/04_dickens_over_time.html" width="100%" height="600" style="border:0"&gt;&lt;/iframe&gt;</div>

    <h3>Interactive Multi-Author Career Explorer</h3>
    <div class="chart-card">{h5}</div>
    <div class="embed-note">Blog embed: &lt;iframe src="charts/05_author_trajectories.html" width="100%" height="580" style="border:0"&gt;&lt;/iframe&gt;</div>

    <h3>Career Trend Summary (Sorted by Decade Slope)</h3>
    {auth_table_html}
  </section>

  <section id="portrait">
    <h2>4. Revisiting 2015: James Joyce’s <em>A Portrait of the Artist as a Young Man</em></h2>
    <p class="lead">
      Recreating the 2015 Palgrave paper (<em>jonreeve.com/2015/05/macroetymology-of-portrait-paper</em>) with the new
      Kaikki/Wiktionary + Glottolog + SpaCy stack directly over the Open Editions TEI text. Toggle between the classic
      <strong>5-Chapter view</strong> and the new <strong>19-Section view</strong> showing Stephen’s opening infancy
      ("moocow"), Father Arnall’s Hellfire Sermon, and the Aquinas aesthetic theory dialogue in Chapter 5.
    </p>
    <div class="chart-card">{h6}</div>
    <div class="embed-note">Blog embed: &lt;iframe src="charts/06_joyce_portrait_progression.html" width="100%" height="560" style="border:0"&gt;&lt;/iframe&gt;</div>
  </section>

  <section id="gender">
    <h2>5. Expanding the 2014 <em>The Waves</em> Question: Author Gender &amp; Etymology</h2>
    <p class="lead">
      In 2014, macro-etymological analysis of Virginia Woolf’s <em>The Waves</em> suggested male narrators used higher
      proportions of Latinate words, raising questions about classical university education (Latin &amp; Greek) vs.
      domestic registers. Here we test that hypothesis across thousands of dated 19th- and early 20th-century novels
      with 95% confidence intervals—switch the metric to compare Old French vs. Direct Latin vs. Ancient Greek.
    </p>
    <div class="chart-card">{h7}</div>
    <div class="embed-note">Blog embed: &lt;iframe src="charts/07_gender_over_time.html" width="100%" height="530" style="border:0"&gt;&lt;/iframe&gt;</div>
  </section>

  <section id="translations">
    <h2>6. Translation &amp; Literary Tradition</h2>
    <p class="lead">
      Do English translations of French novels retain a measurable Old French / Latinate lexical signature compared
      to British, American, German-translated, and Russian-translated fiction?
    </p>
    <div class="chart-card">{h8}</div>
    <div class="embed-note">Blog embed: &lt;iframe src="charts/08_translation_traditions.html" width="100%" height="520" style="border:0"&gt;&lt;/iframe&gt;</div>
  </section>

  <section id="extremes">
    <h2>7. Etymological Extremes Across {len(df):,} English Novels</h2>
    <p class="lead">
      Plotting Old French vs. Direct Latin across the entire corpus reveals the stylistic poles of English fiction—from
      heavily Anglo-Saxon/colloquial dialect novels to hyper-Latinate philosophical satires, classical romances, and
      Old-Norse-inflected northern tales.
    </p>
    <div class="chart-card">{h9}</div>
    <div class="embed-note">Blog embed: &lt;iframe src="charts/09_corpus_extremes.html" width="100%" height="580" style="border:0"&gt;&lt;/iframe&gt;</div>

    <h3>Most Latinate Novels (≥ 30,000 word tokens)</h3>
    {_render_extremes_table_html(df, "latinate_pct", ascending=False, n=12)}
    <div class="commentary-box">
      <p>
        <strong>Spotlight on #1 — <em>The Manatitlans; or, A Record of Recent Scientific Explorations in the Andean La Plata, S.A.</em> (1877, 30.36% Latinate):</strong>
        At first glance, the subtitle looks like a misclassified expedition report—but it really is a novel, right in the 19th-century mock-scientific hoax tradition of Poe and Swift.
        Written by American physician <strong>Elton Romeo Smilie</strong> under the pseudonym <em>R. Elton Smile</em>, this bizarre 143,000-word lost-race utopian satire follows a Berlin scientific expedition up the Paraguay River to classify tropical “parasitical animalculæ.” There they discover <em>Heraclea</em>—a walled lost city founded millennia earlier by ancient Romans—alongside the <em>Manatitlans</em>, tiny utopian humanoids who supposedly evolved from the intestinal parasites of Hercules and communicate via “thought dictation.” Parodying pompous Victorian ethnographic and medical treatises, Smilie saturates nearly every clause with polysyllabic Romance and Direct Latin jargon (5.9% Direct Latin alone).
      </p>
      <p>
        The rest of the Latinate ceiling clusters around three distinct stylistic traditions:
        <strong>philosophical &amp; astronomical science fiction</strong> (Olaf Stapledon’s two-billion-year future history <em>Last and First Men</em> [1930, 28.94%, 6.2% Direct Latin], Milan C. Edson’s cooperative utopia <em>Solaris Farm</em> [28.65%], and Camille Flammarion’s astronomical apocalypse <em>Omega</em> [1894, 26.98%]);
        <strong>French Decadent &amp; translated prose</strong> (J.-K. Huysmans’s <em>À rebours</em> / <em>Against Nature</em> [1884, 28.85%] and X.-B. Saintine’s <em>Picciola</em> [1836, 26.68%]); and
        <strong>ornate comic parody</strong>—most famously Ernest Bramah’s <em>The Wallet of Kai Lung</em> (1900, 27.93%) and <em>The Mirror of Kong Ho</em> (1905, 27.29%), which achieve comedic grandeur through hyper-ceremonious, Latinate circumlocution.
      </p>
      <div class="excerpt-grid">
        <div class="excerpt-card">
          <div class="excerpt-meta">R. Elton Smile, <em>The Manatitlans</em> (1877, Ch. XVII) <span>· 30.36% Latinate</span></div>
          <blockquote class="excerpt">“These are inevitable facts that admit of no palliative variation in deterioration in the process of hereditary transmission; this an observer of a single generation cannot fail to discover if possessed with ordinary powers for comparative discernment. With this deviation from our historical path, designed for Mr. Welson’s analytical aid in the classification of evidences pertaining to the gradation developments of instinct, we will now continue our relation by quoting from the chronicler Titview’s record of the 2d Falcon Era.”</blockquote>
        </div>
        <div class="excerpt-card">
          <div class="excerpt-meta">Olaf Stapledon, <em>Last and First Men</em> (1930) <span>· 28.94% Latinate, 6.2% Direct Latin</span></div>
          <blockquote class="excerpt">“The Patagonians passed through all the spiritual phases that earlier races had experienced, but in a distinctive manner. They had their primitive tribal religion, derived from the dark past, and based on the fear of natural forces. They had their monotheistic impersonation of Power as a vindictive Creator. Their most adored racial hero was a god-man who abolished the old religion of fear. They had their phases, also, of devout ritual and their phases of rationalism, and again their phases of empirical curiosity.”</blockquote>
        </div>
        <div class="excerpt-card">
          <div class="excerpt-meta">J.-K. Huysmans, <em>À rebours</em> (1884, trans.) <span>· 28.85% Latinate</span></div>
          <blockquote class="excerpt">“The painter, moreover, seems to have wished to affirm his desire of remaining outside the centuries, scorning to designate the origin, nation and epoch, by placing his Salomé in this extraordinary palace with its confused and imposing style, in clothing her with sumptuous and chimerical robes, in crowning her with a fantastic mitre shaped like a Phœnician tower, such as Salammbô bore, and placing in her hand the sceptre of Isis, the tall lotus, sacred flower of Egypt and India.”</blockquote>
        </div>
        <div class="excerpt-card">
          <div class="excerpt-meta">Ernest Bramah, <em>The Wallet of Kai Lung</em> (1900) <span>· 27.93% Latinate</span></div>
          <blockquote class="excerpt">“‘The facts of the case appear to have been somewhat inadequately represented,’ said the stranger, bowing obsequiously, ‘for this unornamental person was assured by the benignant Chang-ch’un that the one whose shadow he was to become was of a mild and forbearing nature.’”</blockquote>
        </div>
      </div>
    </div>

    <h3>Most Germanic / Least Latinate Novels (≥ 30,000 word tokens)</h3>
    {_render_extremes_table_html(df, "latinate_pct", ascending=True, n=12)}
    <div class="commentary-box germanic">
      <p>
        The Germanic floor (~92–95% Germanic, 5–7.5% Latinate) reveals <strong>two completely opposite stylistic strategies</strong> for stripping Latinate diction out of English fiction.
        First is <strong>deliberate medievalist &amp; Old Norse purism</strong>: astonishingly, <strong>five of the top ten</strong> least-Latinate novels in the entire corpus are late fantasy romances by <strong>William Morris</strong> (<em>The Story of the Glittering Plain</em>, <em>Child Christopher</em>, <em>The Sundering Flood</em>, <em>The Water of the Wondrous Isles</em>, and <em>The Well at the World’s End</em>), who consciously purged Romance loanwords in favor of Old English and Old Norse archaisms (directly shaping Tolkien’s style). They sit beside Morris &amp; Magnússon’s translation of <em>The Story of Grettir the Strong</em> (6.13%), <em>Gudrun</em> (5.24%), Dasent’s <em>Njáls saga</em> (6.89%, 5.5% Old Norse), and H. Rider Haggard’s Viking pastiche <em>Eric Brighteyes</em> (6.92%).
      </p>
      <p>
        Second is <strong>phonetic vernacular dialect</strong>: Henry A. Shute’s comic classic <em>Brite and Fair</em> (1920, 6.73% Latinate) hits the same statistical floor from the opposite direction—the misspelled diary of a mischievous 1860s New Hampshire schoolboy. (As a methodological caveat, heavy eye-dialect spellings like <em>pernounced</em>, <em>dainger</em>, and <em>cardinel</em> also cause rarer Latinate words to go unclassified while short Anglo-Saxon core words remain recognizable, amplifying its already colloquial Germanic score.)
      </p>
      <div class="excerpt-grid">
        <div class="excerpt-card">
          <div class="excerpt-meta">William Morris, <em>The Story of the Glittering Plain</em> (1890) <span>· 6.95% Latinate, 92.9% Germanic</span></div>
          <blockquote class="excerpt">“‘Grandfather,’ said Hallblithe, ‘I can scarce tell thee: I move as one who hath no will to wend one way or other. Meseems I am drawn to go thither whereas we are going; therefore I deem that I shall find my beloved on the Glittering Plain: and whatever befalleth afterward, let it be as it will!’”</blockquote>
        </div>
        <div class="excerpt-card">
          <div class="excerpt-meta">Henry A. Shute, <em>Brite and Fair</em> (1920) <span>· 6.73% Latinate, 91.3% Germanic</span></div>
          <blockquote class="excerpt">“and his hels flew up and he set down in the slipery mud and slid rite into the water, that is his hine legs went in to his gnees but he grabed the boat and that stoped him. his white britches were wet and covered with green slime to his gnees and the seat of his britches was black with mud. the wimmen nearly dide laffing and Charlie sed mersy sakes what a mess.”</blockquote>
        </div>
      </div>
    </div>

    <h3>Most Ancient-Greek / Hellenic-Rich Novels (≥ 30,000 word tokens)</h3>
    {_render_extremes_table_html(df, "hellenic_pct", ascending=False, n=12)}
    <div class="commentary-box hellenic">
      <p>
        Sorting by Ancient Greek (Hellenic) roots overturns the assumption that Hellenic vocabulary belongs mainly to historical novels about classical antiquity. While classical philosophical fiction does appear—most notably <strong>Edwin A. Abbott</strong>’s <em>Silanus the Christian</em> (1906, 0.49%, engaging Socrates, Epictetus, and Stoic philosophy)—the top of the Hellenic table is dominated by <strong>early 20th-century science, technology, aviation, photography, and psychical research</strong>.
        At #1 sits <strong>Hamlin Garland’s <em>The Shadow World</em> (1908, 0.77%)</strong>, a fictionalized psychical-research narrative dense with Greek-derived scientific and paranormal vocabulary (<em>psychic</em>, <em>phenomenon</em>, <em>astronomer</em>, <em>telepathy</em>, <em>hypothesis</em>—even name-checking #9 Most Latinate novelist Camille Flammarion). Right behind it are space-age sci-fi (<em>Rip Foster Rides the Gray Planet</em>, 0.69%: <em>planet, asteroid, orbit</em>) and turn-of-the-century boys’ technical adventure series (<em>The Motor Boys Overland</em>, 0.62%; <em>The Boy Aviators</em>, 0.56%), where repeated Greek-rooted mechanical nouns like <em>auto</em> (from Greek <em>autós</em>), <em>aeroplane</em>, <em>mechanic</em>, and <em>telegraph</em> drive the Hellenic count.
      </p>
      <div class="excerpt-grid">
        <div class="excerpt-card">
          <div class="excerpt-meta">Hamlin Garland, <em>The Shadow World</em> (1908) <span>· 0.77% Hellenic (#1)</span></div>
          <blockquote class="excerpt">“They suggested Sir William Crookes, who was at this time in the early prime of his life and a renowned chemist—just the man for the work. This suggestion was acted upon by Crookes a little later, and his report on this ‘psychic force’ had a good deal to do with the formation of the now famous Society for Psychical Research. Some ten years later Flammarion, the renowned French astronomer, began his studies of these unknown forces…”</blockquote>
        </div>
        <div class="excerpt-card">
          <div class="excerpt-meta">John Henry Goldfrap, <em>The Boy Aviators in Record Flight</em> <span>· 0.56% Hellenic (#4)</span></div>
          <blockquote class="excerpt">“Dumb with alarm the boys sat helplessly in the onrushing auto. Frank gripped the wheel and desperately cast about for some way to get out of the difficulty. Suddenly he almost gave a shout.… As the auto reached the point at which the road widened, the boy swung the speeding machine over and whizzed by the wagon so closely that wisps of hay clung to the auto’s side.”</blockquote>
        </div>
      </div>
    </div>
  </section>
</main>

<footer>
  <div class="wrap">
    Generated by <strong>The Macro-Etymological Analyzer</strong> (<code>macro-etym.org</code>) over
    <strong>Corpus-DB v2</strong> (<code>corpus-db.org</code>) · SpaCy <code>{html_lib.escape(manifest['spacy_run_id'])}</code> ·
    Kaikki/Wiktionary + Glottolog-CLDF · Etymology DB fingerprint <code>{html_lib.escape(manifest['etymology_db_fingerprint'])}</code>.
  </div>
</footer>
</body>
</html>
"""

    master_path = output_dir / "english-novels-macroetymology.html"
    master_path.write_text(master_html, encoding="utf-8")

    return {
        "master_html": str(master_path),
        "charts_dir": str(charts_dir),
        "works": len(df),
        "dated_works": n_dated,
        "genres": len(gdf),
        "top_genres": gdf.sort_values("latinate_mean", ascending=False)[["genre", "n", "latinate_mean", "old_french_mean", "latin_mean", "hellenic_mean"]].head(5).to_dict(orient="records"),
        "bottom_genres": gdf.sort_values("latinate_mean", ascending=True)[["genre", "n", "latinate_mean", "old_french_mean", "latin_mean", "hellenic_mean"]].head(5).to_dict(orient="records"),
        "author_trends": author_summary_df.to_dict(orient="records"),
        "traditions": trad_df.to_dict(orient="records"),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate interactive HTML macro-etymology charts for jonreeve.com")
    parser.add_argument("--etym-dir", type=Path, required=True, help="Directory containing corpus-batch Parquet outputs")
    parser.add_argument("--snapshot-dir", type=Path, required=True, help="Corpus-DB v2 snapshot directory (meta.sqlite)")
    parser.add_argument("--annotations-dir", type=Path, required=True, help="SpaCy Parquet annotations directory")
    parser.add_argument("--output-dir", type=Path, required=True, help="Directory to write HTML report and standalone charts/")
    args = parser.parse_args()

    res = generate_report(
        etym_dir=args.etym_dir,
        snapshot_dir=args.snapshot_dir,
        annotations_dir=args.annotations_dir,
        output_dir=args.output_dir,
    )
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
