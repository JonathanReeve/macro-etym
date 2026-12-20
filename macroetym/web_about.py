"""About & Architecture page for the Macro-Etymological Analyzer web interface."""

import streamlit as st
import streamlit.components.v1 as components


ARCHITECTURE_SVG_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body {
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
    background: transparent;
    color: #1e293b;
    padding: 4px;
  }
  .arch-wrap {
    background: #ffffff;
    border: 1px solid #e2e8f0;
    border-radius: 12px;
    padding: 16px 14px 12px 14px;
    box-shadow: 0 2px 10px rgba(15, 23, 42, 0.04);
  }
  svg {
    width: 100%;
    height: auto;
    display: block;
    margin: 0 auto;
    max-width: 1040px;
  }
</style>
</head>
<body>
<div class="arch-wrap">
  <svg viewBox="0 0 1000 540" role="img" aria-label="Macro-Etymological Analyzer System and Data Pipeline Architecture">
    <defs>
      <marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
        <path d="M 0 1.5 L 10 5 L 0 8.5 z" fill="#1f77b4"/>
      </marker>
      <marker id="arrow-orange" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
        <path d="M 0 1.5 L 10 5 L 0 8.5 z" fill="#ea580c"/>
      </marker>
    </defs>

    <!-- ROW 1: OFFLINE LEXICAL & PHYLOGENETIC SOURCES -->
    <rect x="14" y="12" width="972" height="90" rx="9" fill="#f8fafc" stroke="#cbd5e1" stroke-width="1.3"/>
    <text x="30" y="33" font-size="11.5" font-weight="800" fill="#1f77b4" letter-spacing="0.05em">1. ETYMOLOGICAL &amp; PHYLOGENETIC DATA SOURCES (OFFLINE BUILD: macroetym init)</text>

    <rect x="30" y="44" width="305" height="46" rx="6" fill="#ffffff" stroke="#cbd5e1"/>
    <text x="182" y="63" text-anchor="middle" font-size="12" font-weight="700" fill="#0f172a">Kaikki.org / Wiktionary</text>
    <text x="182" y="79" text-anchor="middle" font-size="10.2" fill="#475569">raw-wiktextract-data.jsonl.gz (~20 GB raw)</text>

    <rect x="352" y="44" width="308" height="46" rx="6" fill="#ffffff" stroke="#cbd5e1"/>
    <text x="506" y="63" text-anchor="middle" font-size="12" font-weight="700" fill="#0f172a">Glottolog-CLDF Taxonomy</text>
    <text x="506" y="79" text-anchor="middle" font-size="10.2" fill="#475569">Phylogenetic trees, glottocodes &amp; date spans</text>

    <rect x="676" y="44" width="294" height="46" rx="6" fill="#ffffff" stroke="#cbd5e1"/>
    <text x="823" y="63" text-anchor="middle" font-size="12" font-weight="700" fill="#0f172a">ISO 639-3 / 639-5 &amp; Period Maps</text>
    <text x="823" y="79" text-anchor="middle" font-size="10.2" fill="#475569">pycountry codes + historical era boundaries</text>

    <!-- Arrows Row 1 -> Row 2 -->
    <line x1="250" y1="102" x2="250" y2="128" stroke="#1f77b4" stroke-width="1.8" marker-end="url(#arrow)"/>
    <line x1="506" y1="102" x2="506" y2="128" stroke="#1f77b4" stroke-width="1.8" marker-end="url(#arrow)"/>
    <line x1="760" y1="102" x2="760" y2="128" stroke="#1f77b4" stroke-width="1.8" marker-end="url(#arrow)"/>

    <!-- ROW 2: INDEXED SQLITE DB + TEXT INPUTS -->
    <rect x="14" y="130" width="474" height="106" rx="9" fill="#eff6ff" stroke="#93c5fd" stroke-width="1.4"/>
    <text x="30" y="151" font-size="11.5" font-weight="800" fill="#1d4ed8" letter-spacing="0.05em">2A. LOCAL INDEXED SQLITE DATABASE (~2.1 GB)</text>
    <rect x="30" y="162" width="214" height="60" rx="6" fill="#ffffff" stroke="#bfdbfe"/>
    <text x="137" y="180" text-anchor="middle" font-size="11.5" font-weight="700" fill="#0f172a">words &amp; senses</text>
    <text x="137" y="196" text-anchor="middle" font-size="10" fill="#475569">POS, etymology_text, templates</text>
    <text x="137" y="210" text-anchor="middle" font-size="10" fill="#475569">Indexed on (word, lang)</text>

    <rect x="256" y="162" width="216" height="60" rx="6" fill="#ffffff" stroke="#bfdbfe"/>
    <text x="364" y="180" text-anchor="middle" font-size="11.5" font-weight="700" fill="#0f172a">glottolog &amp; pycountry</text>
    <text x="364" y="196" text-anchor="middle" font-size="10" fill="#475569">family_path, first_year, last_year</text>
    <text x="364" y="210" text-anchor="middle" font-size="10" fill="#475569">Cached in memory per process</text>

    <rect x="506" y="130" width="480" height="106" rx="9" fill="#fff7ed" stroke="#fdba74" stroke-width="1.4"/>
    <text x="522" y="151" font-size="11.5" font-weight="800" fill="#c2410c" letter-spacing="0.05em">2B. TEXT INGESTION &amp; LINGUISTIC PIPELINE</text>
    <text x="522" y="172" font-size="11" fill="#1e293b">• Inputs: Plain text (.txt), Standard Ebooks, Corpus-DB Parquet, HTRC EF</text>
    <text x="522" y="190" font-size="11" fill="#1e293b">• Auto language detection + dash/punctuation normalization</text>
    <text x="522" y="208" font-size="11" fill="#1e293b">• SpaCy pipelines (8 bundled _md models + SudachiPy for Japanese)</text>
    <text x="522" y="225" font-size="10" fill="#64748b">Produces tokens, lemmas, UPOS tags, stopword flags &amp; chapter/window slices</text>

    <!-- Arrows Row 2 -> Row 3 -->
    <line x1="250" y1="236" x2="250" y2="262" stroke="#1f77b4" stroke-width="1.8" marker-end="url(#arrow)"/>
    <line x1="746" y1="236" x2="746" y2="262" stroke="#ea580c" stroke-width="1.8" marker-end="url(#arrow-orange)"/>

    <!-- ROW 3: CORE ETYMOLOGY RESOLUTION ENGINE -->
    <rect x="14" y="264" width="972" height="118" rx="9" fill="#f8fafc" stroke="#1f77b4" stroke-width="1.6"/>
    <text x="30" y="285" font-size="11.5" font-weight="800" fill="#1f77b4" letter-spacing="0.05em">3. ETYMOLOGY RESOLUTION, HISTORICAL HORIZON &amp; TAXONOMIC GROUPING (macroetym.main.Analysis)</text>

    <rect x="30" y="297" width="298" height="72" rx="6" fill="#ffffff" stroke="#cbd5e1"/>
    <text x="179" y="315" text-anchor="middle" font-size="11.5" font-weight="700" fill="#0f172a">A. Sense &amp; Chain Lookup</text>
    <text x="179" y="331" text-anchor="middle" font-size="10" fill="#475569">Target-language priority + POS matching</text>
    <text x="179" y="345" text-anchor="middle" font-size="10" fill="#475569">Irregular verbs, derivational stems, CJK split</text>
    <text x="179" y="359" text-anchor="middle" font-size="10" fill="#475569">Filters false cognates &amp; silent category tags</text>

    <line x1="328" y1="333" x2="348" y2="333" stroke="#1f77b4" stroke-width="1.6" marker-end="url(#arrow)"/>

    <rect x="350" y="297" width="302" height="72" rx="6" fill="#ffffff" stroke="#cbd5e1"/>
    <text x="501" y="315" text-anchor="middle" font-size="11.5" font-weight="700" fill="#0f172a">B. Historical Horizon Cutoff</text>
    <text x="501" y="331" text-anchor="middle" font-size="10" fill="#475569">Modern (~1100–1500+ CE): Middle English</text>
    <text x="501" y="345" text-anchor="middle" font-size="10" fill="#1d4ed8" font-weight="600">Medieval (~450–1350 CE): OE / ON / OF / Lat</text>
    <text x="501" y="359" text-anchor="middle" font-size="10" fill="#475569">Classical (~500 BCE–500 CE) · Deep (~3500 BCE+)</text>

    <line x1="652" y1="333" x2="672" y2="333" stroke="#1f77b4" stroke-width="1.6" marker-end="url(#arrow)"/>

    <rect x="674" y="297" width="296" height="72" rx="6" fill="#ffffff" stroke="#cbd5e1"/>
    <text x="822" y="315" text-anchor="middle" font-size="11.5" font-weight="700" fill="#0f172a">C. Taxonomic Grouping</text>
    <text x="822" y="331" text-anchor="middle" font-size="10" fill="#475569">Individual Language (Old English, Old French...)</text>
    <text x="822" y="345" text-anchor="middle" font-size="10" fill="#c2410c" font-weight="600">Family / Branch (Germanic, Latinate, Hellenic...)</text>
    <text x="822" y="359" text-anchor="middle" font-size="10" fill="#475569">Higher-Level Phylum (Indo-European, Semitic...)</text>

    <!-- Arrows Row 3 -> Row 4 -->
    <line x1="180" y1="382" x2="180" y2="408" stroke="#1f77b4" stroke-width="1.8" marker-end="url(#arrow)"/>
    <line x1="500" y1="382" x2="500" y2="408" stroke="#1f77b4" stroke-width="1.8" marker-end="url(#arrow)"/>
    <line x1="820" y1="382" x2="820" y2="408" stroke="#1f77b4" stroke-width="1.8" marker-end="url(#arrow)"/>

    <!-- ROW 4: INTERFACES & OUTPUTS -->
    <rect x="14" y="410" width="312" height="114" rx="9" fill="#f8fafc" stroke="#cbd5e1" stroke-width="1.3"/>
    <text x="30" y="431" font-size="11.2" font-weight="800" fill="#0f766e" letter-spacing="0.04em">4A. WEB DEMO (macro-etym.org)</text>
    <text x="30" y="451" font-size="10.8" fill="#1e293b">• Streamlit UI behind Caddy (auto-TLS)</text>
    <text x="30" y="469" font-size="10.8" fill="#1e293b">• 2-layer .json.gz cache (precomputed + live)</text>
    <text x="30" y="487" font-size="10.8" fill="#1e293b">• Plotly charts, word clouds &amp; treemaps</text>
    <text x="30" y="505" font-size="10.8" fill="#1e293b">• Lazy-hydrated interactive HTML editions</text>

    <rect x="344" y="410" width="312" height="114" rx="9" fill="#f8fafc" stroke="#cbd5e1" stroke-width="1.3"/>
    <text x="360" y="431" font-size="11.2" font-weight="800" fill="#6d28d9" letter-spacing="0.04em">4B. PYTHON CLI &amp; LIBRARY</text>
    <text x="360" y="451" font-size="10.8" fill="#1e293b">• macroetym analyze (tables, CSV, charts)</text>
    <text x="360" y="469" font-size="10.8" fill="#1e293b">• Chapter &amp; 500-word sliding windows</text>
    <text x="360" y="487" font-size="10.8" fill="#1e293b">• Passage extremes &amp; standalone --html</text>
    <text x="360" y="505" font-size="10.8" fill="#1e293b">• Scriptable Python Analysis API</text>

    <rect x="674" y="410" width="312" height="114" rx="9" fill="#f8fafc" stroke="#cbd5e1" stroke-width="1.3"/>
    <text x="690" y="431" font-size="11.2" font-weight="800" fill="#b45309" letter-spacing="0.04em">4C. CORPUS-SCALE BATCH RUNNERS</text>
    <text x="690" y="451" font-size="10.8" fill="#1e293b">• macroetym corpus-batch (Corpus-DB v2)</text>
    <text x="690" y="469" font-size="10.8" fill="#1e293b">• macroetym htrc-batch (HTRC EF 2.0)</text>
    <text x="690" y="487" font-size="10.8" fill="#1e293b">• Reuses pre-parsed SpaCy tokens (no re-NLP)</text>
    <text x="690" y="505" font-size="10.8" fill="#1e293b">• Writes Apache Parquet across all 4 depths</text>
  </svg>
</div>
</body>
</html>
"""


def render_about_page():
    """Renders the About & Architecture page."""
    st.title("🏛️ About the Macro-Etymological Analyzer")
    st.markdown(
        "A computational literary analysis tool that quantifies the etymological makeup of texts—tracing words back "
        "through language history to measure linguistic register, stylistic shifts, and cultural-historical strata."
    )

    st.markdown("---")

    # --- SECTION 1: PROJECT DESCRIPTION & HISTORY ---
    st.header("The Idea & Project History")
    st.markdown(
        """
The **Macro-Etymological Analyzer** started with a simple idea: look up all the words in a text using an etymological
dictionary, and tally them up according to language family, in order to detect the linguistic register or level of
discourse of a text. In English, for instance, everyday concrete vocabulary tends to be overwhelmingly **Germanic**
(inherited from Old English and Old Norse), whereas abstract, institutional, learned, and philosophical vocabulary
leans heavily **Latinate** (borrowed via Old French, Anglo-Norman, or directly from Latin) and **Hellenic** (Ancient Greek).

The first version was made relatively straightforward thanks to **Gerard de Melo's** wonderful
[Etymological Wordnet](http://etym.org/), which parsed Wiktionary's etymology entries into a clean, machine-readable TSV.
Along the way, however, it turned out there were many subtle linguistic and computational details to handle:

- **Ambiguous etymologies and homographs:** Surface spelling and morphology alone are not always enough to determine a
  word's origin. Even a common word like *"bear"* splits into distinct etymologies—*"bear"* the animal (from Old English
  *bera*) versus *"bear"* the verb meaning *"to carry"* (from Old English *beran*)—and cross-family homographs (such as
  *"scale"*, *"race"*, *"mean"*, or short function words like *"an"*) can easily pull words into the wrong language family
  without part-of-speech and sense disambiguation.
- **Choosing the etymological-historical depth at which to stop:** Etymology is a continuous chain back through time. If
  we always trace every word as far back as dictionaries allow, most English words—Germanic, Romance, Greek, and
  Indo-Iranian alike—collapse into **Proto-Indo-European** (or deep cognates in Sanskrit and other ancient branches),
  erasing the very register contrasts we set out to measure. Picking a principled historical horizon (such as the Medieval
  period, ca. 450–1350 CE, where Old English, Old Norse, Old French, and direct Latin remain distinct) is essential.
- **Choosing how to group languages:** Taxonomic granularity depends on the research question. Grouping **Old French** and
  **Anglo-Norman** together—or combining French-mediated and direct Latin borrowings into a single **Latinate**
  category—often captures English literary register cleanly, while other studies need to distinguish individual donor
  languages (e.g., *Old French* vs. direct *Latin*, or *Old English* vs. *Old Norse*) or zoom out to higher-level phyla
  (*Indo-European*, *Afroasiatic*, *Sino-Tibetan*, *Indigenous American*).

The project began in **2013–2014** as a classic **LAMP-stack PHP web application** (archived on the
[`v1` branch](https://github.com/JonathanReeve/macro-etym/tree/v1)). I first presented it while a graduate student at
**New York University** under the direction of **David L. Hoover**, at the **Digital Humanities 2014** conference in
Lausanne, Switzerland. That work grew into my second master's thesis at NYU, which won the **2014 Hirschhorn Thesis
Award**. The following year (**2015**), I rewrote it as a **Python command-line program** (archived on the
[`v2` branch](https://github.com/JonathanReeve/macro-etym/tree/v2)), and in **2016** published
*"A Macro-Etymological Analysis of James Joyce's A Portrait of the Artist as a Young Man"* as a chapter in
[*Reading Modernism with Machines*](https://doi.org/10.1057/978-1-137-59569-0_9) (Palgrave Macmillan, edited by Shawna
Ross and James O'Sullivan).

This latest generation (**v3**, on the [`main` branch](https://github.com/JonathanReeve/macro-etym/tree/main) and hosted
at [macro-etym.org](https://macro-etym.org)) rebuilds both the CLI and web interface around a much richer linguistic
architecture: a locally indexed **SQLite** database compiled from **Kaikki.org's** full Wiktionary extractions,
**Glottolog-CLDF** phylogenetic language trees and historical documentation spans, **SpaCy** linguistic pipelines across
multiple languages, interactive **Streamlit** + **Plotly** visualizations, and high-throughput **Apache Parquet** batch
runners for analyzing tens of thousands of novels alongside [Corpus-DB](https://corpus-db.org).

— *Jonathan Reeve* ([jonreeve.com](https://jonreeve.com) · [CV](https://jonreeve.com/cv/))
        """
    )

    st.markdown("---")

    # --- SECTION 2: ARCHITECTURE DIAGRAM ---
    st.header("System & Data Pipeline Architecture")
    st.markdown(
        "How raw Wiktionary and Glottolog records become interactive etymological statistics, phylogenetic word clouds, "
        "annotated reading editions, and corpus-scale Parquet datasets:"
    )
    components.html(ARCHITECTURE_SVG_HTML, height=585, scrolling=False)

    st.markdown("---")

    # --- SECTION 3: METHODOLOGICAL DETAILS (2 COLUMNS) ---
    st.header("Key Linguistic & Technical Design Choices")
    col1, col2 = st.columns(2)

    with col1:
        st.subheader("1. Historical Horizons (Etymological Depth)")
        st.markdown(
            """
Rather than hard-coding a single depth, `macro-etym` stores Glottolog-CLDF's `first_year` and `last_year`
documentation spans alongside ISO 639-3 historical period boundaries to offer four explicit stopping horizons:

- **Modern (~1100–1500+ CE):** Stops at the immediate parent stage (e.g., *Middle English* `enm`), isolating only
  post-1500 borrowings.
- **Medieval (~450–1350 CE, Default):** Stops at *Old English* (`ang`), *Old Norse* (`non`), *Old French* (`fro`) /
  *Anglo-Norman*, or direct *Latin* (`la`) without collapsing Old French back into Latin or climbing into prehistoric
  *Proto-Germanic*.
- **Classical Antiquity (~500 BCE–500 CE):** Traces *Old English* and *Old Norse* back to *Proto-Germanic* (`gem-pro`)
  and *Old French* back to *Classical / Vulgar Latin* (`la`), stopping before Proto-Indo-European.
- **Deep Prehistory (~3500 BCE+):** Follows every chain to its deepest reconstructed root (*Proto-Indo-European*
  `ine-pro`, *Proto-Semitic*, *Sanskrit*, *Ancient Greek*, etc.).
            """
        )

        st.subheader("3. Disambiguation & Morphological Fallbacks")
        st.markdown(
            """
Every token is lemmatized and part-of-speech tagged with SpaCy before querying `etymology.sqlite`. Lookups prioritize
entries in the document's target language, align SpaCy UPOS tags to Wiktionary POS categories (`SPACY_TO_WIKT_POS`),
filter out false cognate links (`{{cog}}`, `{{false cognate}}`) and silent category templates (`dercat`), and fall back
through irregular verbs, derivational stems (`-ly`, `-ness`, `-ed`, `-ing`, French participles), and CJK compound
splitting for Japanese kanji. Context-embedding Word Sense Disambiguation (WSD) over Wiktionary glosses is planned as a
next step for same-POS homographs.
            """
        )

    with col2:
        st.subheader("2. Taxonomic Language Grouping")
        st.markdown(
            """
Once each word is resolved to its ancestor language at the chosen horizon, Glottolog's phylogenetic `family_path` lets
you aggregate the same text at three levels:

- **Individual Language (`--grouping language`):** Keeps every donor language distinct (*Old English*, *Old Norse*,
  *Old French*, *Anglo-Norman*, *Latin*, *Ancient Greek*, *Middle Dutch*, etc.).
- **Language Family / Branch (`--grouping family`, Default):** Groups related languages into macro branches such as
  **Germanic**, **Latinate**, **Hellenic**, **Celtic**, **Semitic**, **Sinitic**, **Japonic**, and **Indigenous
  American**.
- **Higher-Level Family (`--grouping top`):** Aggregates branches into top-level phyla such as **Indo-European**,
  **Afroasiatic**, **Sino-Tibetan**, **Uralic**, and **Austronesian**.
            """
        )

        st.subheader("4. Web Demo vs. Corpus-Scale Processing")
        st.markdown(
            """
The website at [macro-etym.org](https://macro-etym.org) is designed as an interactive demonstration and close-reading
workbench (with 2-layer `.json.gz` precomputed caches for instant example books and a 10 MB upload cap).

For large literary corpora, the same core engine runs offline via the command line (`macroetym analyze`) or directly
over pre-parsed **Corpus-DB v2** SpaCy Parquet files (`macroetym corpus-batch`) and **HTRC Extracted Features 2.0**
(`macroetym htrc-batch`)—analyzing tens of thousands of books without re-running SpaCy tokenization. See the
**Examples** page for copy-and-run code!
            """
        )

    st.markdown("---")

    # --- SECTION 4: TIMELINE OF VERSIONS & PUBLICATIONS ---
    st.header("Timeline, Releases & Publications")
    st.markdown(
        """
- **2025–2026 — Macro-Etymological Analyzer v3 ([`main` branch](https://github.com/JonathanReeve/macro-etym/tree/main) · [macro-etym.org](https://macro-etym.org))**
  Rebuilt on Kaikki.org Wiktionary SQLite, Glottolog-CLDF phylogenies and date spans, SpaCy (8 bundled models),
  Streamlit + Plotly interactive web UI, and Corpus-DB / HTRC batch Parquet runners.
- **2016 — Book Chapter (Palgrave Macmillan)**
  Jonathan Reeve, *"A Macro-Etymological Analysis of James Joyce's A Portrait of the Artist as a Young Man,"* in
  *Reading Modernism with Machines: Digital Humanities and Modernist Literature*, ed. Shawna Ross and James O'Sullivan
  (London: Palgrave Macmillan, 2016), pp. 203–222.
  DOI: [10.1057/978-1-137-59569-0_9](https://doi.org/10.1057/978-1-137-59569-0_9).
- **2015 — Macro-Etymological Analyzer v2 ([`v2` branch](https://github.com/JonathanReeve/macro-etym/tree/v2))**
  Rewritten as a Python command-line package (`macroetym` on PyPI) backed by Etymological Wordnet. Featured in TAPOR,
  Alan Liu's DH Tools directory, and DiRT.
- **2014 — DH2014 & NYU Hirschhorn Thesis Award**
  Presented *"Macro-Etymological Textual Analysis: a Computational Application of Language History to Literary
  Criticism"* at *Digital Humanities 2014* (Lausanne, Switzerland; ADHO student bursary recipient). Completed as an
  M.A. thesis at New York University under David L. Hoover; winner of the **2014 NYU Hirschhorn Thesis Award**.
- **2013–2014 — Macro-Etymological Analyzer v1 ([`v1` branch](https://github.com/JonathanReeve/macro-etym/tree/v1))**
  Original LAMP-stack (Linux, Apache, MySQL, PHP) web application built on Gerard de Melo's Etymological Wordnet.
        """
    )

    st.markdown("---")

    # --- SECTION 5: CITATION & ACKNOWLEDGEMENTS ---
    st.header("How to Cite")
    st.markdown(
        "If you use the Macro-Etymological Analyzer in research or teaching, please cite the software "
        "(see [`CITATION.cff`](https://github.com/JonathanReeve/macro-etym/blob/main/CITATION.cff) on GitHub) "
        "and/or the 2016 book chapter:"
    )

    col_cit1, col_cit2 = st.columns(2)
    with col_cit1:
        st.markdown("**Software (BibTeX)**")
        st.code(
            """@software{reeve_macroetym,
  author       = {Reeve, Jonathan},
  title        = {The Macro-Etymological Analyzer},
  url          = {https://macro-etym.org},
  repository   = {https://github.com/JonathanReeve/macro-etym},
  license      = {GPL-3.0}
}""",
            language="bibtex",
        )
    with col_cit2:
        st.markdown("**Book Chapter (BibTeX)**")
        st.code(
            """@incollection{reeve2016macro,
  author    = {Reeve, Jonathan},
  title     = {A Macro-Etymological Analysis of James Joyce's
               {A Portrait of the Artist as a Young Man}},
  booktitle = {Reading Modernism with Machines: Digital Humanities
               and Modernist Literature},
  editor    = {Ross, Shawna and O'Sullivan, James},
  publisher = {Palgrave Macmillan},
  address   = {London},
  year      = {2016},
  pages     = {203--222},
  doi       = {10.1057/978-1-137-59569-0_9}
}""",
            language="bibtex",
        )

    st.markdown(
        "**Acknowledgements & Upstream Data:** Built with [Kaikki.org](https://kaikki.org/) (Tatu Ylonen's Wiktionary "
        "extractions), [Wiktionary](https://en.wiktionary.org/) contributors, [Glottolog-CLDF](https://glottolog.org/), "
        "[SpaCy](https://spacy.io/), [Standard Ebooks](https://standardebooks.org/) (for preloaded demo editions), and "
        "originally inspired by Gerard de Melo's [Etymological Wordnet](http://etym.org/). Released under the **GNU "
        "General Public License v3.0 (GPL-3.0)**."
    )
