# Project Overview

This project, "The Macro-Etymological Analyzer," is a Python command-line tool for conducting macro-etymological analysis of text. It determines the proportion of words in a given text that originate from different language families, such as Latinate or Germanic. The tool leverages the SpaCy library for natural language processing tasks and Pandas for data manipulation and presentation. The command-line interface is built using Click. 

The core functionality involves reading a text, tokenizing it into words, lemmatizing them, and then looking up their etymologies. The results are then aggregated to provide statistics on the etymological origins of the words in the text.

# Development 

This project uses Nix Flakes to manage the development environment, and `uv` in the background. To install new dependencies, edit pyproject.toml and run `direnv reload`, which should reload the flake.nix and run `uv sync`. 

# Roadmap

The following is the plan for the next major version of the Macro-Etymological Analyzer, which will focus on using a more modern data source and handling linguistic ambiguity.

### 1. Web interface. (`macroetym web`)

The web interface should be built with [Streamlit](https://streamlit.io/), and use [spacy-streamlit](https://github.com/explosion/spacy-streamlit) along with [displaCy](https://spacy.io/usage/visualizers), SpaCy's visualizer. 

It should have these components: 

1. A file input box. It should allow for drag-and-drop, and it can warn users of the maximum file size it can handle (I have no idea what this limitation would be). While uploading, it should display some useful progress bar. It should also give the user the option of choosing between a number of pre-computed texts, like Moby Dick, A Portrait of the Artist as a Young Man, and so on. 

2. Once the user has uploaded a file or files, it should then display: (a) high-level statistics about the language families represented in the text, maybe in a pie chart. (b) the etymological stats of the different segments of the text (let's say 10 segments to begin with) and (c) an annotated edition of the same text, using DisplaCy to show the annotations. So for each word, it should be annotated with little language codes like ENM < FRA < LAT for a language history like Middle English, French, and Latin. 

NB: The colors used in the pie chart and the colors of the annotated words should all coordinate, such that if Latinate is represented as red in the pie chart, it should also be red in the annotations via DisplaCy. 

### 2. New Data Source: Kaikki.org

Instead of Etymological Wordnet data, `etymwn-smaller.tsv`, included in the repository, this is replaced with the comprehensive etymological data from [Kaikki.org](https://kaikki.org/). This provides richer, more detailed, and more accurate information, but requires a new data processing pipeline.

Etymological data is now downloaded from <https://kaikki.org/dictionary/raw-wiktextract-data.jsonl.gz> but this is a 20G file when uncompressed. That file is then processed to produce ~/.local/share/macroetym/kaikki.sqlite. 

Users shouldn't have to generate the database themselves from source every time, since the source data is 20G. The database should be provided somehow. So what we need here is the ability to have GitHub Actions generate the database, and then for `macroetym init` to download from GitHub releases.  

### 2.5. New Data Source: Glottolog-CLDF 

`macroetym init` should also download Glottolog language data, preferably from Glottolog-CLDF. This can be done by finding the latest GitHub release of the data and downloading it from, e.g., <https://github.com/glottolog/glottolog-cldf/archive/refs/tags/v5.2.1.tar.gz>

We'll need to then parse this language data into some tables in our sqlite file which can allow us to look up language names, language families, and (in the future) geographic locations associated with these language families. 

### 3. Database Generation (`macroetym init`)

A new command, `macroetym init`, will be created to process the large Kaikki data file (`raw-wiktextract-data.jsonl.gz`).

- **SQLite Database:** This command will parse the JSONL file and load the data into a local SQLite database (`~/.local/share/macroetym/etymology.sqlite`). This avoids loading the entire multi-gigabyte file into memory.
- **Schema for Ambiguity:** The database will use a two-table schema (`words` and `senses`) to correctly model words that have multiple senses with different etymologies and definitions (glosses).
- **Indexing:** A database index will be created on the `word` and `lang` columns to ensure near-instant lookups.

1. First, check to see whether the database already exists at the location above. If it exists, no need to do anything. 
2. If it does exist, first confirm with the user (Y/N) whether to download the dictionary file, as it is quite large (2G+ transfer, and 20G temporary file, resulting in a 2G database). The user should have about 30G free space with which to do this.  

### 4. Word Sense Disambiguation (WSD)

To handle ambiguous etymologies, the core analysis logic will be upgraded to perform Word Sense Disambiguation.
- **Batch SQL Queries:** To analyze a text, the tool will first fetch all possible senses for all unique words in the text with a single, efficient SQL query.
- **Sentence Embeddings:** The analysis will use a `sentence-transformers` model to create vector embeddings.
- **Context-Gloss Similarity:** For each word, it will create an embedding of its context (the sentence it appears in) and compare it to the embeddings of the glosses (definitions) of its possible senses.
- **Disambiguation:** The sense whose gloss is most semantically similar to the word's context will be chosen as the correct one, and its etymology will be used for the analysis.

This upgrade will make the tool dramatically more accurate and capable of handling the complexities of natural language.

### 5. Todo List (Current Sprint)

- [x] **CLI Feature Parity with Web Interface**:
  - [x] Support more granular language etymology outputs in the CLI (e.g., top families, macro subfamilies, and specific origin languages / full chains, `--allstats` or `--granularity`).
  - [x] Support text division modes in the CLI (`--divide` by chapter or 500-word window) and truncation options (`--truncate` to `2000` (default), `chapter`, or `none`).
  - [x] Support preloaded Standard Ebooks / `texts/` directory in the CLI.
  - [x] Add HTML output option (`--html`) to generate an interactive, machine-readable and browser-readable annotated text edition from the CLI (sharing the web UI's HTML annotation generator).
- [x] **Text Truncation Option (Web & CLI)**:
  - [x] Add a Truncation option with choices: `Truncate to first 2000 words` (default), `Truncate to first chapter`, and `Don't truncate`.
- [x] **Passage Extremes (Web Interface & CLI)**:
  - [x] Identify and display the passages (1–2 paragraphs, at least 2 sentences) with the **most Latinate** and **least Latinate** words, rendered with interactive etymological annotations.
- [x] **Interactive Bar Chart Selection (Web Interface)**:
  - [x] When divided by chapter or 500-word window, allow clicking a bar in the Plotly bar chart to view that specific chapter or passage annotated below.
- [x] **Unclassified & Uncommon Language Families Inspector (Web Interface & CLI)**:
  - [x] Display a section listing all unclassified words and words from uncommon language families (e.g., Kartvelian, Celtic, Semitic, Hellenic, Indigenous American, etc.) using the expandable interactive annotation cards for inspection and debugging.
- [x] **Etymology Resolution Bug Fixes**:
  - [x] Fix `"an"` (and similar core English function words/homographs like `"a"`, `"I"`, `"as"`, `"me"`, `"or"`, `"do"`, `"see"`, `"so"`, `"must"`) being misclassified (e.g., `"an"` classified as Kartvelian/Georgian because `enm`/`ang` were stripped as internal stages and a rare Georgian loan homograph sense was chosen instead, or Romance homographs overriding core Germanic inherited chains).
- [x] **UI Section Reordering & Helpful Tooltips**:
  - [x] Reorder Analysis Results so **Interactive Annotated Text** appears first (with a prominent section heading matching the other sections), followed by **Most & Least Latinate Passages**, and then **Uncommon Language Families & Unclassified Words**.
  - [x] Add descriptive help tooltips across UI options.
- [x] **Separate Etymological Depth & Language Grouping Sections (Web & CLI)**:
  - [x] Store `first_year` and `last_year` (`First_Year_Of_Documentation`, `Last_Year_Of_Documentation`) from Glottolog-CLDF in the `glottolog` SQLite table and display historical date spans in word cards and tooltips.
  - [x] **Etymological Depth (Historical Horizon — *When* to stop tracing)**:
    - **Modern (~1100–1500+ CE, `--depth modern`)**: Stops at the immediate parent stage (e.g., Middle English `enm`, 1100–1500 CE).
    - **Medieval (~450–1350 CE, `--depth medieval`) [Default]**: Stops at Old English (`ang`, ca. 450–1100 CE) / Old Norse (`non`, ca. 800–1350 CE) without continuing into prehistoric Proto-West Germanic (`gmw-pro`) or Proto-Germanic (`gem-pro`), and stops at Old French (`fro`, 842–1400 CE) if French-mediated or Latin (`la`) if borrowed directly.
    - **Classical Antiquity (~500 BCE – 500 CE, `--depth classical`)**: Traces Old English back to Proto-Germanic (`gem-pro`, ~500 BCE) and Old French back to Classical/Vulgar Latin (`la`), stopping before Proto-Indo-European.
    - **Deep Prehistory (~3500 BCE+, `--depth deep`)**: Traces derivations all the way back to the deepest ancestor (e.g., Proto-Indo-European `ine-pro`, Sanskrit, etc.).
  - [x] **Language Grouping (Taxonomic Level — *How* to group & color-code)**:
    - **Language (`--grouping language` / `--granularity language`)**: Each distinct language at the chosen horizon (e.g., *Old English*, *Old Norse*, *Old French*, *Latin*) is its own bar in the chart and its own color/badge in the annotated text.
    - **Family / Branch (`--grouping family` / `--granularity subfamily`) [Default]**: Groups languages into families/branches (*Germanic*, *Latinate*, *Hellenic*, *Celtic*, etc.).
    - **Higher-Level Family (`--grouping top` / `--granularity top`)**: Groups branches into top-level macro-families (*Indo-European*, *Afroasiatic*, *Uralic*, *Sino-Tibetan*, etc.).
- [x] **Cleaner Reading View & `Annotation Display: Verbose` Switch**:
  - [x] Replace duplicate view toggles with a single **`Annotation Display: Verbose`** toggle switch (off by default) on Interactive Annotated Text and Most/Least Latinate Passages.
  - [x] When off (default Clean Reading View), color-code each word directly in the text (e.g., blue for Germanic, orange for Latinate) with hover tooltip (`title`) showing its language family/lineage and historical dates, while clicking any word still opens its full etymology details card cleanly. When on (`Verbose`), display boxed word tokens with inline language family badges.
- [x] **Tokenization, Categorization, UI Legend/Switch & Phylogenetic Hierarchy Bug Fixes**:
  - [x] **Em-dash / En-dash Preprocessing**: Surround em-dashes (`—`) and en-dashes (`–`) with spaces prior to SpaCy tokenization so words on either side are tokenized and recognized properly.
  - [x] **Indigenous American Categorization**: Unify Indigenous American language families (e.g., Iroquoian `chr` for *"Tennessee"*, Muskogean `cho` for *"bayous"*, Algic/Algonquian, Uto-Aztecan, Quechuan, Tupian, Mayan, etc.) under **Indigenous American** so they are not split inconsistently.
  - [x] **Toggle Switch & Color Legend Restoration**: Use a toggle switch (`st.toggle` / CSS switch) for **`Annotation Display: Verbose`** and restore the color-key legend above the annotated texts showing what colors correspond to what languages or language families.
  - [x] **ISO 639-5 Subfamily Code Resolution (`gmq`, `gmw`, `gem`, etc.)**: Resolve `gmq` (*North Germanic*), `gmw` (*West Germanic*), `gem` (*Germanic*), `fr-lou` (*Louisiana French*), etc., and prefer concrete medieval language stages (e.g., `gml` *Middle Low German*) over trailing generic branch codes.
  - [x] **Remove `dercat` / Mid-Chain `ine-pro` Leakage & Fix Phylogenetic Hierarchy**:
    - Exclude silent `dercat`/`inhcat`/`borcat` category templates from overriding chronological `inh`/`der`/`bor` steps (fixing *field*, *he*, *each*, *right*, *family* showing up as `Proto-West Germanic` or `Proto-Italic` at Medieval depth).
    - Strip `ine-pro` (`Proto-Indo-European`) and `gmw-pro`/`gem-pro` across the full chain at Medieval depth (fixing *be*, *is*, *was*, *were*, *cooled* showing up as `Proto-Indo-European` at Medieval depth).
    - Ensure `Proto-Indo-European` is never placed in a redundant `Subfamily: Indo-European` sibling of `Germanic` and `Latinate` in the Phylogenetic Hierarchy treemap.
- [x] **Word Clouds Inside Phylogenetic Hierarchy**:
  - [x] Explore and add frequency-sized word clouds inside each language / family in the Phylogenetic Hierarchy visualization (e.g., showing the most frequent words traced to *Old English*, *Old French*, *Latin*, etc., sized by their frequency in the text, with an optional toggle to exclude common stopwords).
- [x] **Data Visualization, Global Stopwords & Input UI Refinements**:
  - [x] Make **Language / Family Percentages** and **Phylogenetic Hierarchy & Word Clouds** their own full-width sections on separate rows so they are easier to read.
  - [x] Collapse low-percentage languages/families (e.g., `<= 0.5%` / `0.0%–0.2%`) in the Language/Family Percentages bar chart into **"Other"**.
  - [x] Provide a Y-axis scale option (e.g., **Logarithmic Y-Axis Scale** / scale interruption) on the Language/Family Percentages chart so smaller languages are clearly visible alongside dominant ones.
  - [x] Make **Stopword Exclusion** (`exclude_stopwords` / `--no-stopwords`) a global analysis option (in Web UI setup and CLI) affecting all statistics, charts, passage extremes, word clouds, and annotations.
  - [x] Place **Most Latinate Passage** and **Least Latinate Passage** on their own full-width rows instead of side-by-side columns.
  - [x] Improve word cloud layout and legibility inside the Phylogenetic Hierarchy (horizontally and vertically centered in boxes, generous tile padding, balanced font sizing).
  - [x] Remove "Preloaded Plain Text Files" from Step 1 of the Web UI and add a prominent `--- AND / OR ---` divider between the **Standard Ebooks Library** and **Custom File Upload**.
- [x] **Medieval Horizon Language Normalization & Chart Refinements**:
  - [x] Unify Latin period/register codes (`LL.`, `ML.`, `VL.`, `NL.`, `la-lat`, `la-med`, `la-vul`, `la-new`, `itc-ola`, etc.) under **Latin** (`la`).
  - [x] At `Medieval` depth, trace `French` (`fr`/`fra`) and `Middle French` (`frm`) back to **Old French** (`fro`), and trace `Middle English` (`enm`) back to **Old English** (`ang`) (checking derivational stems first for `-ly`/`-ness`/`-ed`/`-ing` words).
  - [x] Make the `"Other"` threshold in the Language/Family Percentages chart more permissive (especially when grouping by Language Family, so families like Hellenic, Celtic, Semitic, and Indigenous American are not collapsed into `"Other"`).
  - [x] Change `"--- AND / OR ---"` to `"and / or"` without hyphens.
  - [x] Color individual languages in the Phylogenetic Hierarchy treemap with distinct shades within their parent language family's color palette while preserving the canonical family colors for the major categories.
- [x] **Production Web Deployment (`https://macro-etym.org`), Precomputed Caching & Web Performance Optimization**:
  - [x] Add NixOS deployment stack (`nix/module.nix`, `nix/host.nix`, `nix/disko.nix`, `nix/vm-test.nix`) and Nix package bundling all 8 SpaCy `_md` models (`en`, `de`, `fr`, `es`, `pt`, `it`, `nl`, `ja`) with zero secrets or keys in git.
  - [x] Co-host `macro-etym.org` alongside `corpus-db.org` on the Vultr NixOS VPS (`155.138.224.250`) via Caddy auto-TLS (HTTP/3, `X-Frame-Options: SAMEORIGIN`), CrowdSec IPS, and `deploy-rs`.
  - [x] Harden multi-user runtime performance: thread-safe process-wide SpaCy and Glottolog/pycountry caches, configurable `MACROETYM_*` paths, `.streamlit/config.toml` upload limits (`10 MB`), and removing SpaCy `Doc`/SQLite handles from `session_state`.
  - [x] Add 2-layer persistent & precomputable `.json.gz` web analysis cache (`macroetym/web_cache.py`, `macroetym precompute`) keyed by content hash + content-based DB fingerprint.
  - [x] Optimize web payload sizes for fast page loads: resize book covers to ~30 KB JPEG thumbnails (`5.2 MB → 158 KB` per rerun), deduplicate repeated token `<div class="etym-body">` blocks into a single JSON catalog with lazy JS `<details>` hydration, store a single canonical `html_doc` in cache v2 (`63 MB → 10.6 MB` for 50 presets), and cache chapter loading with `@st.cache_data`.
- [x] **Corpus-DB Integration (`macroetym corpus-batch`)**:
  - [x] Add `macroetym/corpus_batch.py` and `macroetym corpus-batch` CLI command to analyze pre-annotated Corpus-DB v2 SpaCy Parquet tokens (skipping SpaCy re-parsing) across all 4 depths and preserving full raw derivation chains per work (`works_etymology_summary.parquet`, `work_derivation_chains.parquet`, `work_language_counts.parquet`, `corpus_etymology_lexicon.parquet`). See `plans/corpus-db-integration-and-deployment.md`.


# Building and Running

## Installation

This project uses `nix` with flakes and `uv` to manage the development environment.

1.  **Clone the repository:**
    ```bash
    git clone https://github.com/JonathanReeve/macro-etym
    cd macro-etym
    ```

2.  **Activate the development environment:**
    If you have `nix` and `direnv` installed and configured, the environment will activate automatically when you enter the directory. Otherwise, you can activate it manually:
    ```bash
    nix develop
    ```
    This command sets up a virtual environment in `.venv` using `uv` and installs all dependencies from `pyproject.toml`. The first time you enter the environment, it will also download any necessary SpaCy models.

## Running the Analysis

Once installed, you can use the `macroetym` command to analyze text files.

*   **Analyze a single file:**
    ```bash
    macroetym your_text_file.txt
    ```

*   **Compare multiple files:**
    ```bash
    macroetym file1.txt file2.txt
    ```

*   **Output as CSV:**
   ```bash
    macroetym --csv your_text_file.txt
    ```

*   **Generate a chart (for a single file):**
    ```bash
    macroetym --chart your_text_file.txt
    ```

For a full list of options, you can run:
```bash
macroetym --help
```

# Development Conventions

The project follows modern Python development practices.

*   **Environment:** The development environment is managed declaratively using `nix` with flakes (see `flake.nix`).
*   **Dependencies:** Python dependencies are managed with `uv` and are defined in `pyproject.toml`. The `flake.nix` file orchestrates the setup.
*   **Code Style:** The code is well-documented with comments and docstrings, explaining the purpose of different parts of the code.
*   **Modularity:** The code is organized into classes like `Word` and `Text`, which encapsulate the logic for handling individual words and entire texts, respectively.
*   **Command-Line Interface:** The `click` library is used to create a user-friendly and well-documented command-line interface.
