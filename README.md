# The Macro-Etymological Analyzer

**Live demonstration:** [https://macro-etym.org](https://macro-etym.org)

Have you ever wanted to know what proportion of a text consists of words of Germanic versus Latinate, French, Latin, Greek, or Old Norse origin—and how that balance shifts across chapters, passages, or an author's career?

**The Macro-Etymological Analyzer** (`macroetym`) is a computational literary analysis CLI, Python library, and Streamlit web application that looks up every word in a text against a locally indexed SQLite database compiled from [Kaikki.org](https://kaikki.org/) (Wiktionary) and [Glottolog-CLDF](https://glottolog.org/), resolving etymologies across configurable **historical horizons** (`modern`, `medieval`, `classical`, `deep`) and **taxonomic grouping levels** (`language`, `family`, `top`).

> **Web Demo vs. Programmatic Use:** The hosted web interface at [macro-etym.org](https://macro-etym.org) is intended for interactive exploration and demonstration on individual texts. To analyze large collections of texts, single-author corpora, or thousands of novels programmatically, install `macroetym` locally and use the CLI, Python API, or batch Parquet runners below.

## Project History & Repository Branches

- **[`main`](https://github.com/JonathanReeve/macro-etym/tree/main) (v3, 2025–2026):** Modern Python CLI + Streamlit web UI (`macro-etym.org`), backed by Kaikki.org Wiktionary SQLite, Glottolog-CLDF phylogenies and date spans, SpaCy (8 bundled models), and Corpus-DB / HTRC Parquet batch runners.
- **[`v2`](https://github.com/JonathanReeve/macro-etym/tree/v2) (2015–2022):** Python CLI package backed by Gerard de Melo's Etymological Wordnet (`etym.org`). Used for the 2016 *Reading Modernism with Machines* chapter on James Joyce's *A Portrait of the Artist as a Young Man*.
- **[`v1`](https://github.com/JonathanReeve/macro-etym/tree/v1) (2013–2014):** Original LAMP-stack PHP/MySQL web application presented at *Digital Humanities 2014* (Lausanne) and awarded the 2014 NYU Hirschhorn Thesis Award.

See [CHANGELOG.md](CHANGELOG.md) for a detailed history of changes.

## Installation & Setup

### For Users (`pip` or `uv`)

```bash
git clone https://github.com/JonathanReeve/macro-etym.git
cd macro-etym
uv pip install .   # or: pip install .
```

Next, initialize the local etymological database (`~/.local/share/macroetym/etymology.sqlite`, ~2.1 GB):

```bash
macroetym init
```

### For Developers (Nix Flakes)

This project uses [Nix Flakes](https://nixos.org/) and `uv` to provide a reproducible development environment:

```bash
git clone https://github.com/JonathanReeve/macro-etym.git
cd macro-etym
nix develop   # or: direnv allow
```

## Usage

### Command-Line Interface (`macroetym analyze`)

Analyze a single text (defaults to the first 2,000 words at `medieval` depth grouped by `family`):

```bash
macroetym analyze moby-dick.txt
```

Analyze full texts across multiple files, excluding stopwords, and export to CSV:

```bash
macroetym analyze --truncate none --no-stopwords --csv moby-dick.txt pride-and-prejudice.txt > comparison.csv
```

Inspect individual donor languages (*Old English*, *Old Norse*, *Old French*, *Latin*, *Ancient Greek*), slice by chapter, print the most/least Latinate passages, and write a standalone interactive annotated HTML edition:

```bash
macroetym analyze portrait-of-the-artist.txt \
  --truncate none \
  --depth medieval \
  --grouping language \
  --divide chapter \
  --passages \
  --uncommon \
  --html portrait_annotated.html
```

Run `macroetym analyze --help` (or `macroetym --help`) to see all available commands and options, including `macroetym corpus-batch` (for pre-parsed [Corpus-DB](https://corpus-db.org) SpaCy Parquet corpora) and `macroetym htrc-batch` (for HTRC Extracted Features 2.0).

### Python API

```python
import sqlite3
from pathlib import Path
from macroetym.main import Analysis, get_db_path

text = Path("moby-dick.txt").read_text(encoding="utf-8")
with sqlite3.connect(f"file:{get_db_path()}?mode=ro", uri=True) as conn:
    analysis = Analysis(
        text,
        lang="eng",
        conn=conn,
        depth="medieval",
        grouping="subfamily",
        exclude_stopwords=True,
    )
    print(analysis.get_subfamily_counts())
    print(analysis.get_granular_stats_df().head(10))
```

More literate examples (single-author corpora over time, chapter/window narrative arcs, depth comparisons, and Corpus-DB integration) are available on the **Examples** page at [https://macro-etym.org/examples](https://macro-etym.org/examples).

### Web Interface (`macroetym web`)

Launch the local Streamlit web application:

```bash
macroetym web
```

## Citation

If you use the Macro-Etymological Analyzer in your research or teaching, please see [`CITATION.cff`](CITATION.cff) or cite:

- Jonathan Reeve, *"A Macro-Etymological Analysis of James Joyce's A Portrait of the Artist as a Young Man,"* in *Reading Modernism with Machines: Digital Humanities and Modernist Literature*, ed. Shawna Ross and James O'Sullivan (London: Palgrave Macmillan, 2016), pp. 203–222. DOI: [10.1057/978-1-137-59569-0_9](https://doi.org/10.1057/978-1-137-59569-0_9).
- Jonathan Reeve, *The Macro-Etymological Analyzer*, [https://macro-etym.org](https://macro-etym.org), [https://github.com/JonathanReeve/macro-etym](https://github.com/JonathanReeve/macro-etym).

## License

Released under the [GNU General Public License v3.0](LICENSE.txt).
