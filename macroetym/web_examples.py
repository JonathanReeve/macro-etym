"""Literate code examples page for programmatic macro-etymological text analysis."""

import streamlit as st


SINGLE_AUTHOR_SCRIPT = '''#!/usr/bin/env python3
"""
Macro-etymological trajectory across a single-author corpus (Henry James, 1875-1904).

Prerequisites:
    pip install macroetym requests pandas plotly scipy
    macroetym init   # downloads/builds ~/.local/share/macroetym/etymology.sqlite
"""

import sqlite3
from pathlib import Path

import pandas as pd
import plotly.express as px
from scipy.stats import spearmanr

from macroetym.main import Analysis, get_db_path


def analyze_author_directory(corpus_dir: Path, metadata_csv: Path | None = None) -> pd.DataFrame:
    """Run macro-etymological analysis on every .txt file in a folder."""
    db_path = get_db_path()
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)

    meta_lookup = {}
    if metadata_csv and metadata_csv.exists():
        meta_df = pd.read_csv(metadata_csv)
        meta_lookup = meta_df.set_index("filename").to_dict(orient="index")

    rows = []
    try:
        for txt_path in sorted(corpus_dir.glob("*.txt")):
            text = txt_path.read_text(encoding="utf-8", errors="ignore")
            analysis = Analysis(
                text,
                lang="eng",
                conn=conn,
                depth="medieval",          # Old English / Old Norse / Old French / Latin
                grouping="subfamily",      # Germanic, Latinate, Hellenic, ...
                exclude_stopwords=True,    # focus on content vocabulary
                show_progress=False,
            )
            fam_pcts = analysis.get_subfamily_counts()
            lang_pcts = analysis.get_language_counts_pct()

            info = meta_lookup.get(txt_path.name, {})
            rows.append({
                "filename": txt_path.name,
                "title": info.get("title", txt_path.stem.replace("_", " ").title()),
                "year": info.get("year"),
                "word_count": len(analysis.family_paths),
                "latinate_pct": fam_pcts.get("Latinate", 0.0),
                "germanic_pct": fam_pcts.get("Germanic", 0.0),
                "hellenic_pct": fam_pcts.get("Hellenic", 0.0),
                "old_french_pct": lang_pcts.get("Old French", 0.0),
                "latin_pct": lang_pcts.get("Latin", 0.0),
                "old_english_pct": lang_pcts.get("Old English", 0.0),
            })
    finally:
        conn.close()

    return pd.DataFrame(rows).sort_values("year", na_position="last")


if __name__ == "__main__":
    df = analyze_author_directory(Path("corpora/henry-james"), Path("corpora/henry-james/metadata.csv"))
    print(df[["year", "title", "latinate_pct", "germanic_pct", "old_french_pct", "latin_pct"]].to_string(index=False))

    dated = df.dropna(subset=["year"])
    if len(dated) >= 3:
        rho, pval = spearmanr(dated["year"], dated["latinate_pct"])
        print(f"\\nSpearman correlation (year vs. Latinate %): rho={rho:.3f}, p={pval:.4f}")

    fig = px.scatter(
        dated,
        x="year",
        y="latinate_pct",
        hover_name="title",
        text="title",
        trendline="ols",
        title="Latinate Vocabulary Over Henry James's Career (Content Words, Medieval Depth)",
        labels={"year": "Publication Year", "latinate_pct": "Latinate Content Words (%)"},
    )
    fig.update_traces(textposition="top center")
    fig.write_html("henry_james_latinate_trajectory.html")
'''


def render_examples_page():
    """Renders the Examples page with literate CLI and Python corpus analysis tutorials."""
    st.title("📚 Programmatic Analysis Examples")
    st.markdown(
        "The web analyzer on the home page is intended for quick exploration and close reading of individual texts. "
        "When you want to study **single-author corpora**, **genre collections**, or **thousands of historical novels**, "
        "run `macroetym` locally via the command line or Python API. Below are literate, copy-and-run workflows modeled "
        "on our [Corpus-DB Examples](https://corpus-db.org/examples)."
    )

    st.info(
        "**One-time local setup:** Install the package from [GitHub](https://github.com/JonathanReeve/macro-etym) "
        "and build (or download) the local `etymology.sqlite` database (~2.1 GB) before running the examples below."
    )

    st.code(
        """# Install macroetym from GitHub (using uv or pip)
git clone https://github.com/JonathanReeve/macro-etym.git
cd macro-etym
uv pip install .   # or: pip install .

# Initialize the local Kaikki + Glottolog SQLite database (~/.local/share/macroetym/etymology.sqlite)
macroetym init""",
        language="bash",
    )

    st.markdown("---")

    # Quick table of contents / overview cards
    c1, c2, c3, c4, c5 = st.columns(5)
    with c1:
        st.markdown("**1. CLI Batching**\n\nCompare folders of `.txt` files to CSV & HTML.")
    with c2:
        st.markdown("**2. Single-Author Corpus**\n\nTrack Henry James across 1875–1904.")
    with c3:
        st.markdown("**3. Narrative Arcs**\n\nChapters, 500-word windows & passage extremes.")
    with c4:
        st.markdown("**4. Depth & Languages**\n\nSeparate Old French vs. Latin & Old Norse.")
    with c5:
        st.markdown("**5. Corpus-DB & HTRC**\n\nAnalyze 10,000+ novels via Parquet.")

    st.markdown("---")

    # =========================================================================
    # EXAMPLE 1: CLI QUICKSTART & BATCH COMPARISON
    # =========================================================================
    st.header("1. CLI Quickstart: Comparing Multiple Texts & Exporting Editions")
    st.markdown(
        """
For many comparative literary questions, you don't even need to write Python. The `macroetym analyze` CLI accepts any
number of `.txt` files (or directories), automatically detects the language, and can emit clean CSV tables ready for
pandas, R, or a spreadsheet.

Note that by default the CLI truncates to the first 2,000 words for quick previews—pass **`--truncate none`** when
measuring full works, and **`--no-stopwords`** when you want to exclude high-frequency Germanic function words
(*the, of, and, to, in*) to measure content vocabulary directly.
        """
    )
    st.code(
        """# Compare all novels in a directory as a single CSV table (full texts, content words only)
macroetym analyze --truncate none --no-stopwords --csv corpora/victorian/*.txt > victorian_etymology.csv

# Compare specific donor languages (Old English, Old Norse, Old French, Latin) at Medieval depth
macroetym analyze --truncate none --depth medieval --grouping language --csv \\
    moby-dick.txt pride-and-prejudice.txt jane-eyre.txt > donor_languages.csv

# Inspect chapter-by-chapter register shifts, print the most/least Latinate passages,
# and write a standalone interactive annotated HTML reading edition
macroetym analyze portrait-of-the-artist.txt \\
    --truncate none \\
    --divide chapter \\
    --passages \\
    --uncommon \\
    --html portrait_annotated.html""",
        language="bash",
    )

    with st.expander("What does the CSV output look like?"):
        st.code(
            """,moby-dick.txt,pride-and-prejudice.txt,jane-eyre.txt
Germanic,63.42,57.18,62.05
Latinate,33.89,40.91,35.62
Hellenic,1.14,0.82,0.95
Celtic,0.29,0.14,0.31
Semitic,0.41,0.08,0.24
Unclassified,0.85,0.87,0.83""",
            language="csv",
        )

    st.markdown("---")

    # =========================================================================
    # EXAMPLE 2: SINGLE-AUTHOR CORPUS OVER TIME (HENRY JAMES + CORPUS-DB)
    # =========================================================================
    st.header("2. Single-Author Corpus Over Time: Henry James's \"Major Phase\"")
    st.markdown(
        """
A classic question in stylistics and literary history—debated by F. O. Matthiessen, Ian Watt, and David L. Hoover—is
how **Henry James's prose evolved** from his early realist novels (*Roderick Hudson*, *Daisy Miller*, *The Portrait of
a Lady*) to his late "Major Phase" (*The Wings of the Dove*, *The Ambassadors*, *The Golden Bowl*). Does James's late
style become measurably more Latinate, or does it shift in subtler ways (e.g., direct Latin abstractions vs.
French-mediated vocabulary)?

Below is a complete, literate Python workflow that:
1. Pulls a clean, boilerplate-stripped Henry James bibliography and texts from **[Corpus-DB](https://corpus-db.org)**
   (or reads your own local folder of `.txt` files),
2. Reuses a single read-only SQLite connection across all novels so lookups run in seconds,
3. Records both **macro-branch** percentages (*Latinate*, *Germanic*, *Hellenic*) and **donor-language** percentages
   (*Old French*, *Latin*, *Old English*, *Old Norse*), and
4. Tests the chronological trend with Spearman's rank correlation and renders an interactive scatter + trendline chart.
        """
    )

    st.subheader("Step A: Fetch a clean single-author corpus from Corpus-DB (optional)")
    st.markdown(
        "If you already have a folder of `.txt` files on disk, skip straight to Step B. Otherwise, you can query "
        "[corpus-db.org](https://corpus-db.org) to gather canonical, deduplicated editions with verified publication years:"
    )
    st.code(
        """import os
import time
from pathlib import Path
import pandas as pd
import requests

OUT_DIR = Path("corpora/henry-james")
OUT_DIR.mkdir(parents=True, exist_ok=True)

# Optional: set CORPUS_DB_API_KEY (free ORCID/GitHub researcher key from corpus-db.org) for full texts
headers = {}
if api_key := os.environ.get("CORPUS_DB_API_KEY"):
    headers["Authorization"] = f"Bearer {api_key}"

# 1. Search Corpus-DB for English works by Henry James
resp = requests.get(
    "https://corpus-db.org/api/v1/works",
    params={"author": "James, Henry", "lang": "en", "limit": 50},
    headers=headers,
    timeout=30,
)
resp.raise_for_status()
works = resp.json()["items"]

records = []
for w in works:
    work_id = w["work_id"]
    year = w.get("original_pub_year")
    title = w["title"]
    slug = "".join(c.lower() if c.isalnum() else "_" for c in title).strip("_")[:60]
    out_file = OUT_DIR / f"{year or 'nd'}_{slug}.txt"

    if not out_file.exists():
        txt_resp = requests.get(
            f"https://corpus-db.org/api/v1/works/{work_id}/text",
            headers=headers,
            timeout=60,
        )
        if txt_resp.ok and len(txt_resp.text) > 10_000:
            out_file.write_text(txt_resp.text, encoding="utf-8")
            time.sleep(0.25)  # be polite to the public API

    if out_file.exists():
        records.append({"filename": out_file.name, "title": title, "year": year, "work_id": work_id})

pd.DataFrame(records).to_csv(OUT_DIR / "metadata.csv", index=False)
print(f"Saved {len(records)} works to {OUT_DIR}")""",
        language="python",
    )

    st.subheader("Step B: Analyze the entire single-author corpus with `macroetym`")
    st.markdown(
        "Notice two important patterns for fast, accurate batch scripts: open `etymology.sqlite` once in read-only mode "
        "(`?mode=ro`) and reuse that connection across every `Analysis(...)` call, and toggle `exclude_stopwords=True` "
        "when comparing lexical register across authors so invariant function words don't dampen the stylistic signal."
    )
    st.code(SINGLE_AUTHOR_SCRIPT, language="python")

    st.download_button(
        label="⬇️ Download Single-Author Analysis Script (.py)",
        data=SINGLE_AUTHOR_SCRIPT,
        file_name="analyze_single_author_corpus.py",
        mime="text/x-python",
        help="Download the complete runnable Python script above to adapt to any author or folder of texts.",
    )

    st.markdown("---")

    # =========================================================================
    # EXAMPLE 3: NARRATIVE PROGRESSION & PASSAGE EXTREMES
    # =========================================================================
    st.header("3. Inside a Single Novel: Narrative Register Progression & Passage Extremes")
    st.markdown(
        """
In [*A Macro-Etymological Analysis of James Joyce's A Portrait of the Artist as a Young Man*](https://doi.org/10.1057/978-1-137-59569-0_9),
the central finding is not just the novel's overall average, but how its etymological register **transforms across
narrative time**—rising from the Germanic, nursery-rhyme simplicity of Stephen Dedalus's childhood (*"Once upon a time
and a very good time it was there was a moocow coming down along the road"*) to the heavily Latinate, Scholastic
aesthetic philosophy of Chapter 5.

You can replicate this kind of intra-textual study on any novel by combining `TextLoader.prepare_text_item()` (which
slices a text into 500-word windows or chapters) with `Analysis.get_latinate_passage_extremes()` and
`Analysis.render_annotated_html()` to bridge **distant reading** (narrative timelines) and **close reading**
(annotated extreme passages):
        """
    )
    st.code(
        """import sqlite3
from pathlib import Path
import pandas as pd
import plotly.express as px

from macroetym.main import Analysis, get_db_path
from macroetym.text_loader import TextLoader

raw_text = Path("portrait_of_the_artist.txt").read_text(encoding="utf-8")

# 1. Slice the full text into consecutive 500-word windows
item = TextLoader.prepare_text_item(
    title="A Portrait of the Artist as a Young Man",
    raw_text=raw_text,
    truncate_mode="Don't truncate",
    division_mode="Divide by 500-word window",
)

conn = sqlite3.connect(f"file:{get_db_path()}?mode=ro", uri=True)
window_rows = []
try:
    for idx, seg in enumerate(item["segments"], start=1):
        a = Analysis(
            seg["text"],
            lang="eng",
            conn=conn,
            depth="medieval",
            grouping="subfamily",
            exclude_stopwords=True,
            show_progress=False,
        )
        counts = a.get_subfamily_counts()
        window_rows.append({
            "window": idx,
            "label": seg["title"],
            "latinate_pct": counts.get("Latinate", 0.0),
            "germanic_pct": counts.get("Germanic", 0.0),
            "hellenic_pct": counts.get("Hellenic", 0.0),
        })

    # 2. Extract the single most and least Latinate passages for close reading
    full_analysis = Analysis(
        raw_text,
        lang="eng",
        conn=conn,
        depth="medieval",
        grouping="subfamily",
        exclude_stopwords=False,
        show_progress=False,
    )
    extremes = full_analysis.get_latinate_passage_extremes()
finally:
    conn.close()

# 3. Smooth the narrative trajectory with a 5-window rolling mean
wdf = pd.DataFrame(window_rows)
wdf["latinate_smooth"] = wdf["latinate_pct"].rolling(window=5, center=True, min_periods=1).mean()

fig = px.line(
    wdf,
    x="window",
    y=["latinate_pct", "latinate_smooth"],
    title="Latinate Register Progression Across Narrative Time (500-Word Windows)",
    labels={"window": "500-Word Window", "value": "Latinate Content Words (%)", "variable": "Series"},
)
fig.write_html("portrait_narrative_arc.html")

# 4. Save standalone interactive HTML cards for the two extreme passages
if extremes:
    Path("most_latinate_passage.html").write_text(extremes["most_latinate"]["html"], encoding="utf-8")
    Path("least_latinate_passage.html").write_text(extremes["least_latinate"]["html"], encoding="utf-8")
    print(f"Most Latinate passage:  {extremes['most_latinate']['latinate_pct']:.1f}% Latinate")
    print(f"Least Latinate passage: {extremes['least_latinate']['latinate_pct']:.1f}% Latinate")""",
        language="python",
    )

    st.markdown("---")

    # =========================================================================
    # EXAMPLE 4: ETYMOLOGICAL DEPTH & DONOR-LANGUAGE GRANULARITY
    # =========================================================================
    st.header("4. Comparing Historical Horizons & Individual Donor Languages")
    st.markdown(
        """
Sometimes *"Latinate vs. Germanic"* is too coarse. In English literary history, **Old French / Anglo-Norman**
borrowings (courtly, culinary, legal, everyday Romance loans absorbed after 1066) carry a very different stylistic
texture from direct **Classical/Medieval Latin** or **Ancient Greek** coinages (academic, theological, scientific).
Likewise, **Old Norse** loans (*sky, window, skirt, anger, take, they*) cluster differently from **Old English** roots.

This short script runs the same collection of texts across all four historical horizons (`modern`, `medieval`,
`classical`, `deep`) and pulls the full hierarchical table via `get_granular_stats_df()` so you can inspect the exact
effect of stopping depth and separate French-mediated from directly Latinate vocabulary:
        """
    )
    st.code(
        """import sqlite3
from pathlib import Path
import pandas as pd
from macroetym.main import Analysis, get_db_path

sample_texts = {
    "Moby-Dick (Ch. 1)": Path("texts/moby-dick.txt").read_text(encoding="utf-8")[:15_000],
    "Pride and Prejudice (Ch. 1)": Path("texts/pride-and-prejudice.txt").read_text(encoding="utf-8")[:15_000],
}

conn = sqlite3.connect(f"file:{get_db_path()}?mode=ro", uri=True)
tables = []
try:
    for title, text in sample_texts.items():
        for depth in ("modern", "medieval", "classical", "deep"):
            a = Analysis(
                text,
                lang="eng",
                conn=conn,
                depth=depth,
                grouping="language",
                exclude_stopwords=True,
                show_progress=False,
            )
            gdf = a.get_granular_stats_df().head(10).copy()
            gdf.insert(0, "Depth", depth)
            gdf.insert(0, "Text", title)
            tables.append(gdf)
finally:
    conn.close()

comparison = pd.concat(tables, ignore_index=True)

# Inspect top donor languages at Medieval depth (Old English vs. Old Norse vs. Old French vs. Latin)
medieval_top = comparison[comparison["Depth"] == "medieval"]
print(medieval_top.to_string(index=False))""",
        language="python",
    )

    st.markdown("---")

    # =========================================================================
    # EXAMPLE 5: CORPUS-SCALE PARQUET ANALYSIS (10,000+ NOVELS)
    # =========================================================================
    st.header("5. Corpus-Scale Analysis (10,000+ Works): Corpus-DB & HTRC Batch Runners")
    st.markdown(
        """
Running SpaCy tokenization from scratch on 15,000 full-length novels takes hours—even though **Corpus-DB v2**
already ships pre-parsed SpaCy linguistic annotations (`lemma`, `upos`, `is_stop`, `segment_type`) in Apache Parquet,
and **HathiTrust Research Center (HTRC) Extracted Features 2.0** provides page-level POS-tagged token counts across
hundreds of thousands of volumes.

`macro-etym` includes two dedicated batch commands that skip SpaCy re-parsing altogether, resolve every unique
`(token, lemma, POS)` type once against `etymology.sqlite`, and write rich multi-depth Parquet tables:
        """
    )
    st.code(
        """# 1. Run across a local Corpus-DB v2 snapshot + SpaCy Parquet annotation directory
macroetym corpus-batch \\
    --snapshot-dir /path/to/corpus-db/releases/current \\
    --annotations-dir /path/to/corpus-db/spacy-annotations \\
    --output-dir exports/macroetym-corpus \\
    --workers 6

# Outputs written to exports/macroetym-corpus/:
#   - works_etymology_summary.parquet   (all 4 depths, with & without stopwords, per work)
#   - work_language_counts.parquet      (donor language counts per work)
#   - work_derivation_chains.parquet    (full raw Wiktionary derivation chains per work)
#   - corpus_etymology_lexicon.parquet  (deduplicated lexicon lookup audit table)""",
        language="bash",
    )

    st.markdown(
        "Once generated, the resulting Parquet tables load in milliseconds in Pandas or DuckDB for historical, genre, "
        "and author-level queries:"
    )
    st.code(
        """import pandas as pd
import plotly.express as px

summary = pd.read_parquet("exports/macroetym-corpus/works_etymology_summary.parquet")

# Filter to English novels with verified publication years (1750–1925)
novels = summary[
    (summary["pub_year"].between(1750, 1925))
    & (summary["content_word_tokens"] >= 10_000)
].copy()
novels["decade"] = (novels["pub_year"] // 10) * 10

# Track mean Latinate & Germanic content-word share by decade across 175 years of fiction
by_decade = (
    novels.groupby("decade", as_index=False)[["latinate_content_pct", "germanic_content_pct"]]
    .mean()
)

fig = px.line(
    by_decade,
    x="decade",
    y=["latinate_content_pct", "germanic_content_pct"],
    title="Etymological Register of the English Novel by Decade (1750–1920s)",
    labels={"decade": "Decade", "value": "Mean Share of Content Words (%)", "variable": "Family"},
)
fig.show()

# Rank authors with at least 5 novels by mean Latinate density
author_ranks = (
    novels.groupby("author")
    .filter(lambda g: len(g) >= 5)
    .groupby("author", as_index=False)
    .agg(
        works=("work_id", "count"),
        mean_latinate=("latinate_content_pct", "mean"),
        mean_germanic=("germanic_content_pct", "mean"),
    )
    .sort_values("mean_latinate", ascending=False)
)
print("Most Latinate authors (5+ novels):\\n", author_ranks.head(10).to_string(index=False))
print("\\nMost Germanic authors (5+ novels):\\n", author_ranks.tail(10).to_string(index=False))""",
        language="python",
    )

    st.markdown("---")
    st.markdown(
        "**Want more examples?** Explore the full source code, CLI reference, and corpus report scripts on "
        "[GitHub (`JonathanReeve/macro-etym`)](https://github.com/JonathanReeve/macro-etym), or browse interactive "
        "literary analysis notebooks on [corpus-db.org/examples](https://corpus-db.org/examples)."
    )
