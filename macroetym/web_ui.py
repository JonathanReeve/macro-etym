import streamlit as st
from macroetym.main import Analysis, get_db_path
from macroetym.text_loader import TextLoader
from macroetym.web_about import render_about_page
from macroetym.web_cache import get_db_fingerprint, load_or_compute_item, make_item_cache_key
from macroetym.web_examples import render_examples_page
import os
import pandas as pd
import plotly.express as px
import sqlite3
from pathlib import Path
import html as html_lib
import streamlit.components.v1 as components
import sys

# Define a consistent color palette for language subfamilies and languages
FAMILY_COLORS = Analysis.FAMILY_COLORS

DEPTH_DESCRIPTIONS = {
    "modern": (
        "**Modern — Late Medieval / Early Modern (ca. 1100–1500+ CE):** Stops at the immediate parent language stage "
        "(e.g., *Middle English*, attested 1100–1500 CE in Glottolog). Because almost all pre-1500 English words passed through Middle English "
        "whether they came from Old English or Old French, this horizon only separates modern (post-1500) borrowings."
    ),
    "medieval": (
        "**Medieval — Early/High Medieval Horizon (ca. 450–1350 CE) [Default]:** Uses Glottolog and ISO 639-3 historical period boundaries "
        "to stop at **Old English** (*ca. 450–1100 CE*), **Old Norse** (*ca. 800–1350 CE*), **Old French** (*842–1400 CE*), or direct **Latin** "
        "— without continuing back into prehistoric *Proto-West Germanic* or *Proto-Germanic*, and without collapsing Old French borrowings back into Latin."
    ),
    "classical": (
        "**Classical Antiquity (ca. 500 BCE – 500 CE):** Traces medieval stages back to their Classical / Iron Age ancestors: "
        "*Old English* & *Old Norse* trace back to **Proto-Germanic** (*ca. 500 BCE*), and *Old French* traces back to **Classical / Vulgar Latin** (*ca. 100 BCE – 600 CE*), "
        "stopping just before Proto-Indo-European."
    ),
    "deep": (
        "**Deep Prehistory (ca. 3500 BCE+):** Traces every word all the way back to its deepest reconstructed ancestor in Wiktionary "
        "(such as *Proto-Indo-European*, *Proto-Semitic*, *Ancient Greek*, or *Sanskrit*), without stopping at Medieval or Classical stages."
    ),
}

GROUPING_DESCRIPTIONS = {
    "subfamily": (
        "**Language Family / Branch (e.g., Germanic, Latinate, Hellenic, Celtic) [Default]:** Groups individual languages at the chosen historical horizon "
        "into their major language branch — for example, grouping *Old English* and *Old Norse* into **Germanic**, and *Old French* and *Latin* into **Latinate**."
    ),
    "top": (
        "**Higher-Level Family (e.g., Indo-European, Afroasiatic, Sino-Tibetan, Uralic):** Groups language branches into their top-level macro-family (phylum) — "
        "for example, combining *Germanic*, *Latinate*, *Hellenic*, *Celtic*, and *Indo-Aryan* into **Indo-European**."
    ),
    "language": (
        "**Individual Language (e.g., Old English, Old Norse, Old French, Latin):** Displays each individual language at the chosen historical horizon as its own separate bar "
        "in the charts and its own color/badge in the annotated text — for example, separating **Old English** vs. **Old Norse**, and **Old French** vs. **Latin**."
    ),
}

GROUPING_AXIS_LABELS = {
    "subfamily": "Language Family (Branch)",
    "top": "Higher-Level Family",
    "language": "Language",
}

def inject_custom_css():
    st.markdown("""
        <style>
        .step-container {
            display: flex;
            align-items: center;
            gap: 12px;
            margin-top: 24px;
            margin-bottom: 16px;
        }
        .step-badge {
            background-color: #1f77b4;
            color: white;
            font-size: 1.4rem;
            font-weight: 800;
            width: 42px;
            height: 42px;
            border-radius: 50%;
            display: flex;
            align-items: center;
            justify-content: center;
            box-shadow: 0 4px 10px rgba(31, 119, 180, 0.3);
        }
        .step-title {
            font-size: 1.4rem;
            font-weight: 700;
            margin: 0;
            color: #1f2937;
        }
        .book-card {
            border: 1px solid #e5e7eb;
            border-radius: 12px;
            padding: 12px;
            background: #ffffff;
            transition: all 0.2s ease;
            box-shadow: 0 2px 8px rgba(0,0,0,0.05);
            text-align: center;
        }
        .book-card:hover {
            border-color: #1f77b4;
            box-shadow: 0 6px 16px rgba(31, 119, 180, 0.15);
        }
        .cover-img {
            width: 100%;
            height: 250px;
            object-fit: cover;
            border-radius: 8px;
            margin-bottom: 10px;
            box-shadow: 0 4px 10px rgba(0,0,0,0.12);
        }
        .book-title {
            font-weight: 700;
            font-size: 0.98rem;
            color: #111827;
            margin-bottom: 4px;
            white-space: nowrap;
            overflow: hidden;
            text-overflow: ellipsis;
        }
        .book-author {
            font-size: 0.85rem;
            color: #6b7280;
            font-style: italic;
            margin-bottom: 8px;
        }
        .and-or-divider {
            display: flex;
            align-items: center;
            text-align: center;
            margin: 24px 0 20px 0;
            color: #374151;
            font-weight: 800;
            font-size: 1.05rem;
            letter-spacing: 0.14em;
        }
        .and-or-divider::before,
        .and-or-divider::after {
            content: '';
            flex: 1;
            border-bottom: 2px dashed #cbd5e1;
        }
        .and-or-divider span {
            padding: 6px 20px;
            background: #f1f5f9;
            border: 1px solid #cbd5e1;
            border-radius: 999px;
            margin: 0 14px;
            color: #1e293b;
            box-shadow: 0 1px 3px rgba(0,0,0,0.05);
        }
        .demo-notice {
            background: #f8fafc;
            border-left: 4px solid #1f77b4;
            border-radius: 0 8px 8px 0;
            padding: 12px 16px;
            margin: 8px 0 18px 0;
            font-size: 0.94rem;
            color: #334155;
        }
        .demo-notice a {
            color: #1d4ed8;
            font-weight: 600;
            text-decoration: none;
        }
        .demo-notice a:hover {
            text-decoration: underline;
        }
        .site-footer {
            margin-top: 48px;
            padding-top: 16px;
            border-top: 1px solid #e2e8f0;
            font-size: 0.85rem;
            color: #64748b;
            display: flex;
            flex-wrap: wrap;
            justify-content: space-between;
            gap: 10px 18px;
            line-height: 1.6;
        }
        .site-footer a {
            color: #475569;
            text-decoration: none;
        }
        .site-footer a:hover {
            color: #1f77b4;
            text-decoration: underline;
        }
        @media (max-width: 768px) {
            .block-container {
                padding-top: 2.4rem !important;
                padding-left: 1rem !important;
                padding-right: 1rem !important;
                padding-bottom: 2.5rem !important;
            }
            .step-container {
                gap: 10px;
                margin-top: 18px;
                margin-bottom: 12px;
            }
            .step-badge {
                width: 34px;
                height: 34px;
                font-size: 1.1rem;
                flex-shrink: 0;
            }
            .step-title {
                font-size: 1.12rem;
                line-height: 1.25;
            }
            .cover-img {
                height: 190px;
            }
            .book-title {
                white-space: normal;
                line-height: 1.28;
            }
            .demo-notice {
                padding: 10px 12px;
                font-size: 0.88rem;
            }
            .site-footer {
                margin-top: 32px;
                flex-direction: column;
                gap: 10px;
                font-size: 0.82rem;
            }
        }
        </style>
    """, unsafe_allow_html=True)

def render_footer():
    st.markdown(
        """
        <div class="site-footer">
            <div>
                <strong>The Macro-Etymological Analyzer</strong> (<a href="https://macro-etym.org">macro-etym.org</a>)
                · Built by <a href="https://jonreeve.com" target="_blank" rel="noopener">Jonathan Reeve</a>
                · Licensed under <a href="https://github.com/JonathanReeve/macro-etym/blob/main/LICENSE.txt" target="_blank" rel="noopener">GPL-3.0</a>
                <br/>
                See an error? <a href="https://github.com/JonathanReeve/macro-etym/issues/new?labels=bug&amp;title=Error+report%3A+" target="_blank" rel="noopener">Open a bug issue</a> ·
                Feature idea? <a href="https://github.com/JonathanReeve/macro-etym/issues/new?labels=enhancement&amp;title=Feature+idea%3A+" target="_blank" rel="noopener">Request a feature</a> ·
                Or <a href="https://jonreeve.com" target="_blank" rel="noopener">get in touch</a>
            </div>
            <div>
                <a href="https://github.com/JonathanReeve/macro-etym" target="_blank" rel="noopener">GitHub Repo</a> ·
                <a href="https://github.com/JonathanReeve/macro-etym/blob/main/CITATION.cff" target="_blank" rel="noopener">Cite</a> ·
                <a href="https://corpus-db.org" target="_blank" rel="noopener">Corpus-DB</a> ·
                <a href="https://open-bookshelves.org" target="_blank" rel="noopener">Open Bookshelves</a> ·
                <a href="/robots.txt" target="_blank" rel="noopener">robots.txt</a>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

def render_step_header(number, title):
    st.markdown(f"""
        <div class="step-container">
            <div class="step-badge">{number}</div>
            <div class="step-title">{title}</div>
        </div>
    """, unsafe_allow_html=True)

def render_annotated_text_section(t_title, html_doc, key_suffix=""):
    st.markdown(f"#### 📖 Interactive Annotated Text ({t_title})")
    col_toggle, col_dl = st.columns([3, 1])
    with col_toggle:
        verbose_view = st.toggle(
            "Annotation Display: Verbose",
            value=False,
            key=f"verbose_toggle_main_{t_title}_{key_suffix}",
            help="Off by default (Clean Reading View: words are color-coded inline by language/family; hover to see family/dates, click to expand full etymology). Turn on to show explicit language/family boxes and badges next to every word."
        )
    chosen_html = Analysis.set_html_view_mode(html_doc, verbose=verbose_view, show_toolbar=False)
    with col_dl:
        st.download_button(
            label="⬇️ Download Annotated HTML",
            data=html_doc,
            file_name=f"{t_title.lower().replace(' ', '_')}_annotated.html",
            mime="text/html",
            key=f"dl_html_{t_title}_{key_suffix}",
            help="Download a standalone, browser- and machine-readable HTML file of this annotated text (includes an interactive 'Annotation Display: Verbose' switch and color legend inside the page)."
        )
    components.html(chosen_html, height=480, scrolling=True)

def render_passage_extremes_section(t_title, extremes, key_suffix=""):
    if not extremes:
        return
    st.markdown(f"#### 🎯 Most & Least Latinate Passages ({t_title})")
    verbose_passages = st.toggle(
        "Annotation Display: Verbose",
        value=False,
        key=f"verbose_toggle_passages_{t_title}_{key_suffix}",
        help="Off by default (Clean Reading View: color-coded text with hover tooltips). Turn on to display boxed language/family badges on every word in the passages below."
    )
    most = extremes['most_latinate']
    least = extremes['least_latinate']

    most_html = Analysis.set_html_view_mode(most['html'], verbose=verbose_passages, show_toolbar=False)
    least_html = Analysis.set_html_view_mode(least['html'], verbose=verbose_passages, show_toolbar=False)

    st.markdown(
        f"**🔥 Most Latinate Passage** — **{most['latinate_pct']:.1f}% Latinate** "
        f"({most['germanic_pct']:.1f}% Germanic, {most['word_count']} words)"
    )
    components.html(most_html, height=300, scrolling=True)

    st.markdown(
        f"**❄️ Least Latinate Passage** — **{least['latinate_pct']:.1f}% Latinate** "
        f"({least['germanic_pct']:.1f}% Germanic, {least['word_count']} words)"
    )
    components.html(least_html, height=300, scrolling=True)

def render_uncommon_families_section(t_title, uncommon_map):
    st.markdown(f"#### 🔍 Uncommon Language Families & Unclassified Words ({t_title})")
    if not uncommon_map:
        st.info("No words in uncommon language families or unclassified words found in this text.")
        return

    st.caption(
        "Click on any word below to expand its full etymological derivation and inspect why it was classified under that language family."
    )
    sorted_fams = sorted(
        uncommon_map.keys(),
        key=lambda k: (1 if k == 'Unclassified' else 0, -sum(it['count'] for it in uncommon_map[k]), k)
    )

    for sf in sorted_fams:
        items = uncommon_map[sf]
        total_occ = sum(it['count'] for it in items)
        with st.expander(f"{sf} — {len(items)} unique word(s), {total_occ} occurrence(s)", expanded=(sf != 'Unclassified')):
            cards_html = " ".join(it['card_html'] for it in items)
            doc_html = Analysis.wrap_annotated_html_document(
                cards_html,
                title=f"{sf} Words",
                default_clean_view=False,
                show_toolbar=False,
                show_legend=False
            )
            est_height = min(400, max(130, 85 + (len(items) // 5) * 45))
            components.html(doc_html, height=est_height, scrolling=True)

@st.cache_data(max_entries=128, show_spinner=False)
def _cached_web_analysis(
    cache_key: str,
    _item: dict,
    lang: str,
    depth: str,
    grouping: str,
    exclude_stopwords: bool,
    truncate_mode: str,
    division_mode: str,
    db_path_str: str,
):
    payload, _ = load_or_compute_item(
        item=_item,
        lang=lang,
        depth=depth,
        grouping=grouping,
        exclude_stopwords=exclude_stopwords,
        truncate_mode=truncate_mode,
        division_mode=division_mode,
        db_path=Path(db_path_str),
    )
    return payload


def render_detailed_breakdown(item_detail):
    t_title = item_detail['title']
    grouping = item_detail.get('grouping', 'subfamily')
    html_doc = item_detail.get('html_doc') or item_detail.get('html_export') or item_detail.get('html_clean', '')
    extremes = item_detail['extremes']
    uncommon_map = item_detail['uncommon']

    st.subheader(f"Detailed Analysis: {t_title}")
    fs_records = item_detail.get('family_stats_records', [])
    family_stats = pd.DataFrame(fs_records) if fs_records else pd.DataFrame()

    if not family_stats.empty:
        axis_label = GROUPING_AXIS_LABELS.get(grouping, "Category")

        # --- Full-Width Section 1: Language / Family Percentages ---
        st.markdown(f"#### 📊 {axis_label} Percentages ({t_title})")
        log_y_scale = st.toggle(
            "Logarithmic Y-Axis Scale",
            value=False,
            key=f"log_y_bar_{t_title}",
            help="Switch the Y-axis to a logarithmic scale so lower-percentage languages/families are clearly visible alongside dominant ones."
        )
        raw_counts = item_detail.get('raw_counts', {})
        collapse_min_pct = Analysis.get_default_collapse_threshold(grouping)
        grp_counts, other_details = Analysis.collapse_small_categories_with_details(raw_counts, min_pct=collapse_min_pct)
        grp_df = pd.DataFrame([
            {
                axis_label: k,
                'Percentage': v,
                'Details': f"Includes: {other_details}" if (k == "Other" and other_details) else k
            }
            for k, v in grp_counts.items()
        ])
        dynamic_colors = {k: Analysis.get_category_color(k) for k in grp_counts.keys()}
        bar_title = (
            f"{axis_label} Percentages (%) — Minor Categories (< {collapse_min_pct:.2g}%) Collapsed into 'Other'"
            if other_details else f"{axis_label} Percentages (%)"
        )
        fig_bar = px.bar(
            grp_df,
            x=axis_label,
            y='Percentage',
            color=axis_label,
            color_discrete_map=dynamic_colors,
            title=bar_title,
            text_auto='.1f',
            hover_data={'Details': True},
            log_y=log_y_scale
        )
        fig_bar.update_layout(
            yaxis_title="Percentage (%) [Log Scale]" if log_y_scale else "Percentage (%)",
            showlegend=False,
            height=440,
            margin=dict(t=50, l=25, r=25, b=25)
        )
        st.plotly_chart(fig_bar, width="stretch", key=f"subfam_bar_{t_title}")
        if other_details:
            st.caption(f"**Collapsed into 'Other' (< {collapse_min_pct:.2g}% each):** {other_details}")

        st.markdown("---")

        # --- Full-Width Section 2: Phylogenetic Hierarchy & Word Clouds ---
        st.markdown(f"#### 🌳 Phylogenetic Hierarchy & Word Clouds ({t_title})")
        st.caption(
            "Each box displays the most frequent words traced to that language, scaled by frequency and centered inside the tile. "
            "Click any language or branch to zoom in, or click the top bar to zoom back out."
        )
        word_clouds = item_detail.get('word_clouds', {})
        origin_lang_names = item_detail.get('origin_lang_names', {})
        tree_df = family_stats.copy()
        tree_df['Top Family'] = tree_df['top_family'].fillna('Unclassified').apply(lambda x: f"Family: {x}")
        tree_df['Macro Subfamily'] = tree_df['subfamily'].fillna('Unclassified').apply(lambda x: f"Subfamily: {x}")
        tree_df['Origin Language'] = tree_df['ultimate_lang'].fillna('Unclassified').apply(lambda x: origin_lang_names.get(x, x))
        if 'Count' not in tree_df.columns:
            tree_df['Count'] = 1

        fig_tree = px.treemap(
            tree_df,
            path=['Top Family', 'Macro Subfamily', 'Origin Language'],
            values='Count',
            color='subfamily',
            color_discrete_map=FAMILY_COLORS,
            title="Phylogenetic Hierarchy & Word Clouds (Click any language to zoom in)"
        )
        tr = fig_tree.data[0]
        parent_ids = set(tr.parents)
        custom_texts = []
        custom_hovers = []
        custom_colors = []
        for node_id, label, parent_id in zip(tr.ids, tr.labels, tr.parents):
            if node_id in parent_ids:
                custom_texts.append(f"<b>{label}</b>")
                custom_hovers.append(f"<b>{label}</b>")
                if label.startswith("Subfamily: "):
                    sub_name = label.replace("Subfamily: ", "")
                    custom_colors.append(Analysis.get_category_color(sub_name))
                elif label.startswith("Family: "):
                    top_name = label.replace("Family: ", "")
                    custom_colors.append(Analysis.get_category_color(top_name))
                else:
                    custom_colors.append("#9ca3af")
            else:
                parent_sub = None
                if parent_id and "Subfamily: " in parent_id:
                    parent_sub = parent_id.split("Subfamily: ")[-1].split("/")[0]
                custom_colors.append(Analysis.get_treemap_language_color(label, subfamily=parent_sub))
                wc_info = word_clouds.get(label, {})
                cloud_html = wc_info.get('cloud_html', '')
                pct = wc_info.get('pct', 0.0)
                cnt = wc_info.get('count', 0)
                hover_sum = wc_info.get('hover_summary', '')
                if cloud_html:
                    custom_texts.append(
                        f'<span style="font-size:15px"><b>{label} ({pct:.1f}%)</b></span><br><br>{cloud_html}'
                    )
                else:
                    custom_texts.append(f'<span style="font-size:15px"><b>{label} ({pct:.1f}%)</b></span>')
                custom_hovers.append(
                    f"<b>{label}</b> ({cnt} words, {pct:.1f}%)<br><b>Top words:</b> {hover_sum}"
                )

        fig_tree.update_traces(
            root_color="lightgrey",
            text=custom_texts,
            textinfo="text",
            textposition="middle center",
            tiling=dict(pad=8),
            marker=dict(colors=custom_colors, pad=dict(t=28, l=16, r=16, b=16), cornerradius=6),
            hovertext=custom_hovers,
            hovertemplate="%{hovertext}<extra></extra>"
        )
        fig_tree.update_layout(height=620, margin=dict(t=50, l=20, r=20, b=20))
        st.plotly_chart(fig_tree, width="stretch", key=f"treemap_{t_title}")

    st.markdown("---")
    # 1. Interactive Annotated Text FIRST
    render_annotated_text_section(t_title, html_doc, key_suffix="undiv")

    st.markdown("---")
    # 2. Most & Least Latinate Passages SECOND
    render_passage_extremes_section(t_title, extremes, key_suffix="undiv")

    st.markdown("---")
    # 3. Uncommon Language Families & Unclassified Words THIRD
    render_uncommon_families_section(t_title, uncommon_map)

@st.cache_data(ttl=3600, show_spinner=False)
def load_books_metadata():
    return TextLoader.get_books_metadata()


@st.cache_data(ttl=3600, show_spinner=False)
def load_book_chapters_cached(repo_dir: str):
    return TextLoader.load_chapters_from_repo(repo_dir)


def render_analyzer_page():
    st.title("📜 The Macro-Etymological Analyzer")
    st.markdown(
        "Look up every word in a text against Wiktionary and Glottolog to quantify its etymological origins "
        "(Germanic, Latinate, Hellenic, Old Norse, Old French, Latin, Sinitic, and more) and reveal shifts in "
        "linguistic register across chapters, passages, and works. See the **About** page for the project's history "
        "and architecture, or **Examples** for programmatic workflows."
    )
    st.markdown(
        """
        <div class="demo-notice">
            <strong>Demonstration interface:</strong> This web app is intended for interactive exploration and
            demonstration on individual texts. To run macro-etymological analysis programmatically across large
            collections of texts or full corpora, see the
            <a href="https://github.com/JonathanReeve/macro-etym" target="_blank" rel="noopener">GitHub repository</a>
            for the <code>macroetym</code> CLI and installation instructions, or browse our
            <a href="/examples" target="_self">Programmatic Examples</a>.
        </div>
        """,
        unsafe_allow_html=True,
    )

    # --- STEP 1: SELECT TEXT(S) ---
    render_step_header(1, "Select Text(s)")
    
    books_meta = load_books_metadata()
    selected_book_ids = []

    st.markdown(
        "##### Standard Ebooks Library (Select one or more):",
        help="Pre-loaded Standard Ebooks editions with full chapter structure."
    )
    cols = st.columns(len(books_meta))
    
    for idx, book in enumerate(books_meta):
        with cols[idx]:
            if book['cover_data_uri']:
                st.markdown(f'<img src="{book["cover_data_uri"]}" class="cover-img">', unsafe_allow_html=True)
            else:
                st.markdown('<div class="cover-img" style="background:#e5e7eb;display:flex;align-items:center;justify-content:center;">📜</div>', unsafe_allow_html=True)
            
            st.markdown(f'<div class="book-title">{html_lib.escape(book["title"])}</div>', unsafe_allow_html=True)
            st.markdown(f'<div class="book-author">{html_lib.escape(book["author"])}</div>', unsafe_allow_html=True)
            
            is_checked = st.checkbox(
                "Select",
                key=f"chk_{book['id']}",
                help=f"Include '{book['title']}' by {book['author']} in the analysis."
            )
            if is_checked:
                selected_book_ids.append(book['id'])

    st.markdown(
        '<div class="and-or-divider"><span>and / or</span></div>',
        unsafe_allow_html=True
    )

    st.markdown("##### Custom File Upload")
    uploaded_files = st.file_uploader(
        "Drag and drop custom file(s) (.txt)",
        type=['txt'],
        accept_multiple_files=True,
        help="Upload one or more UTF-8 plain text (.txt) files from your computer to analyze or compare (alone or alongside books from the Standard Ebooks Library above)."
    )

    # Check command line argument fallback if nothing selected
    cli_text = None
    if len(sys.argv) > 1 and not selected_book_ids and not uploaded_files:
        filepath = sys.argv[1]
        if os.path.exists(filepath):
            try:
                with open(filepath, 'r', encoding='utf-8') as f:
                    cli_text = ({'title': os.path.basename(filepath), 'text': f.read(), 'type': 'cli'})
            except Exception:
                pass

    # --- STEP 2: TRUNCATION, DIVISION, LANGUAGE & STOPWORD OPTIONS ---
    render_step_header(2, "Truncation, Division, Language & Stopword Options")
    
    col_trunc, col_div, col_lang = st.columns(3)

    with col_trunc:
        truncate_mode = st.radio(
            "Text Truncation Mode",
            options=["Truncate to first 2000 words", "Truncate to first chapter", "Don't truncate"],
            index=0,
            help=(
                "Controls how much of each selected text is analyzed:\n\n"
                "• **Truncate to first 2000 words (Default):** Fast and ideal for inspecting a representative sample.\n"
                "• **Truncate to first chapter:** Analyzes only Chapter 1 of the book.\n"
                "• **Don't truncate:** Analyzes the entire book or file (may take longer for full novels)."
            )
        )
    
    with col_div:
        division_mode = st.radio(
            "Text Division Mode",
            options=["Don't divide", "Divide by chapter", "Divide by 500-word window"],
            index=0,
            help=(
                "Controls whether the text is analyzed as a single unit or split into sequential segments:\n\n"
                "• **Don't divide:** Computes overall statistics, treemap, and full annotated text.\n"
                "• **Divide by chapter:** Splits the book into chapters and plots a stacked bar chart across chapters.\n"
                "• **Divide by 500-word window:** Splits the text into consecutive 500-word windows to visualize etymological progression."
            )
        )

    with col_lang:
        selected_lang = st.selectbox(
            "Text Language",
            options=["auto", "eng", "jpn", "fra", "deu", "spa", "ita", "rus", "zho", "kor"],
            format_func=lambda x: {
                "auto": "Automatic Detection",
                "eng": "English (eng)",
                "jpn": "Japanese (jpn)",
                "fra": "French (fra)",
                "deu": "German (deu)",
                "spa": "Spanish (spa)",
                "ita": "Italian (ita)",
                "rus": "Russian (rus)",
                "zho": "Chinese (zho)",
                "kor": "Korean (kor)",
            }.get(x, x),
            index=0,
            help="Select the language of the input text, or leave on 'Automatic Detection' to infer the language from script and stopword frequencies."
        )
        exclude_stopwords = st.toggle(
            "Exclude Common Stopwords (Global)",
            value=False,
            help=(
                "When enabled, common function words (such as 'the', 'of', 'and', 'to', 'in', 'a', 'is') are excluded "
                "from all statistics, bar charts, phylogenetic hierarchies, word clouds, passage extremes, and annotations."
            )
        )

    # --- STEP 3: ETYMOLOGICAL DEPTH ---
    render_step_header(3, "Etymological Depth (Historical Horizon)")
    st.markdown(
        "Choose **when in history** the analyzer should stop tracing each word's etymological lineage. "
        "Each horizon is defined using **Glottolog-CLDF documentation spans** (`first_year`, `last_year`) and standard **ISO 639-3 historical period boundaries**."
    )

    col_depth_sel, col_depth_info = st.columns([1, 2])
    with col_depth_sel:
        selected_depth = st.radio(
            "Select Etymological Depth",
            options=["modern", "medieval", "classical", "deep"],
            index=1,
            format_func=lambda x: {
                "modern": "Modern (ca. 1100–1500+ CE)",
                "medieval": "Medieval (ca. 450–1350 CE) — Default",
                "classical": "Classical Antiquity (ca. 500 BCE–500 CE)",
                "deep": "Deep Prehistory (ca. 3500 BCE+)",
            }[x],
            help=(
                "• **Modern (ca. 1100–1500+ CE):** Stops at immediate parent stage (e.g., Middle English `enm`).\n"
                "• **Medieval (ca. 450–1350 CE):** Stops at Old English (`ang`), Old Norse (`non`), Old French (`fro`), or direct Latin (`la`) (Default).\n"
                "• **Classical Antiquity (ca. 500 BCE–500 CE):** Traces Old English/Norse to Proto-Germanic (`gem-pro`) and Old French to Latin (`la`), stopping before PIE.\n"
                "• **Deep Prehistory (ca. 3500 BCE+):** Traces all the way back to Proto-Indo-European (`ine-pro`), Sanskrit, etc."
            )
        )

    with col_depth_info:
        st.info(DEPTH_DESCRIPTIONS[selected_depth])
        with st.expander("📚 Compare all 4 Historical Horizons & Glottolog Date Spans"):
            for d_key, d_desc in DEPTH_DESCRIPTIONS.items():
                st.markdown(f"- {d_desc}")

    # --- STEP 4: LANGUAGE GROUPING ---
    render_step_header(4, "Language Grouping (Taxonomic Level)")
    st.markdown(
        "Choose **how to group and color-code** the ancestor languages at the chosen historical horizon in the charts and annotated text."
    )

    col_grp_sel, col_grp_info = st.columns([1, 2])
    with col_grp_sel:
        selected_grouping = st.radio(
            "Select Language Grouping",
            options=["subfamily", "top", "language"],
            index=0,
            format_func=lambda x: {
                "subfamily": "Language Family / Branch (Germanic, Latinate, Hellenic) — Default",
                "top": "Higher-Level Family (Indo-European, Afroasiatic, ...)",
                "language": "Individual Language (Old English, Old Norse, Old French, Latin, ...)",
            }[x],
            help=(
                "• **Language Family / Branch (Default):** Groups languages into branches like **Germanic**, **Latinate**, **Hellenic**, **Celtic**.\n"
                "• **Higher-Level Family:** Groups branches into macro-families like **Indo-European**, **Afroasiatic**, **Sino-Tibetan**.\n"
                "• **Individual Language:** Keeps each language separate (e.g., **Old English** and **Old Norse** are separate bars; **Old French** and **Latin** are separate bars)."
            )
        )

    with col_grp_info:
        st.info(GROUPING_DESCRIPTIONS[selected_grouping])
        with st.expander("🗂️ Compare all 3 Language Grouping levels"):
            for g_key, g_desc in GROUPING_DESCRIPTIONS.items():
                st.markdown(f"- {g_desc}")

    # --- STEP 5: ANALYZE BUTTON & EXECUTION ---
    st.markdown("---")
    analyze_button = st.button("🚀 Analyze Text(s)", type="primary", width="stretch")

    if analyze_button:
        target_items = []

        # 1. Standard Ebooks selected
        for b_meta in books_meta:
            if b_meta['id'] in selected_book_ids:
                chapters = load_book_chapters_cached(b_meta['repo_dir'])
                if not chapters:
                    st.warning(f"Preloaded text files for '{b_meta['title']}' were not found on the server ({b_meta['repo_dir']}).")
                    continue
                item = TextLoader.prepare_text_item(
                    title=b_meta['title'],
                    chapters=chapters,
                    truncate_mode=truncate_mode,
                    division_mode=division_mode
                )
                target_items.append(item)

        # 2. Uploaded files
        if uploaded_files:
            for up_file in uploaded_files:
                try:
                    content = up_file.read().decode('utf-8')
                    item = TextLoader.prepare_text_item(
                        title=up_file.name,
                        raw_text=content,
                        truncate_mode=truncate_mode,
                        division_mode=division_mode
                    )
                    target_items.append(item)
                except Exception as e:
                    st.error(f"Error reading uploaded file {up_file.name}: {e}")

        # 3. CLI file fallback
        if not target_items and cli_text:
            item = TextLoader.prepare_text_item(
                title=cli_text['title'],
                raw_text=cli_text['text'],
                truncate_mode=truncate_mode,
                division_mode=division_mode
            )
            target_items.append(item)

        if not target_items:
            st.warning("Please select at least one text from the Standard Ebooks Library or upload a custom .txt file.")
            return

        db_path = get_db_path()
        if not db_path.exists():
            st.error("Etymological database not found.")
            st.info(f"Please run `macroetym init` (or configure `MACROETYM_DB_PATH`) so the database is available at {db_path}")
            return

        db_fp = get_db_fingerprint(db_path)
        db_path_str = str(db_path)
        progress_bar = st.progress(0, text="Initializing etymological analysis...")

        def update_progress(current, total, text):
            progress_bar.progress(min(100, max(0, current)) / 100.0, text=text)

        try:
            has_divided = any(item.get('divided') for item in target_items)

            if has_divided:
                all_segment_rows = []
                segment_details = {}
                overall_text_details = {}
                divided_items = [item for item in target_items if item.get('divided')]

                for idx, item in enumerate(divided_items, start=1):
                    title = item['title']
                    update_progress(
                        int(idx * 100 / max(1, len(divided_items))),
                        100,
                        f"Loading / analyzing {title} ({idx}/{len(divided_items)})..."
                    )
                    cache_key = make_item_cache_key(
                        item=item,
                        lang=selected_lang,
                        depth=selected_depth,
                        grouping=selected_grouping,
                        exclude_stopwords=exclude_stopwords,
                        truncate_mode=truncate_mode,
                        division_mode=division_mode,
                        db_fingerprint=db_fp,
                    )
                    payload = _cached_web_analysis(
                        cache_key=cache_key,
                        _item=item,
                        lang=selected_lang,
                        depth=selected_depth,
                        grouping=selected_grouping,
                        exclude_stopwords=exclude_stopwords,
                        truncate_mode=truncate_mode,
                        division_mode=division_mode,
                        db_path_str=db_path_str,
                    )
                    all_segment_rows.extend(payload['segment_rows'])
                    segment_details[title] = payload['segment_details']
                    overall_text_details[title] = payload['overall_details']

                st.session_state['macroetym_results'] = {
                    'mode': 'divided',
                    'grouping': selected_grouping,
                    'exclude_stopwords': exclude_stopwords,
                    'all_segment_rows': all_segment_rows,
                    'segment_details': segment_details,
                    'overall_text_details': overall_text_details,
                }
            else:
                overall_counts_list = []
                undivided_details = []

                for idx, item in enumerate(target_items):
                    t_title = item['title']
                    update_progress(
                        int((idx + 1) * 100 / len(target_items)),
                        100,
                        f"Loading / analyzing {t_title} ({idx+1}/{len(target_items)})..."
                    )
                    cache_key = make_item_cache_key(
                        item=item,
                        lang=selected_lang,
                        depth=selected_depth,
                        grouping=selected_grouping,
                        exclude_stopwords=exclude_stopwords,
                        truncate_mode=truncate_mode,
                        division_mode=division_mode,
                        db_fingerprint=db_fp,
                    )
                    payload = _cached_web_analysis(
                        cache_key=cache_key,
                        _item=item,
                        lang=selected_lang,
                        depth=selected_depth,
                        grouping=selected_grouping,
                        exclude_stopwords=exclude_stopwords,
                        truncate_mode=truncate_mode,
                        division_mode=division_mode,
                        db_path_str=db_path_str,
                    )
                    undivided_details.append(payload)

                    for grp_cat, pct in payload['counts'].items():
                        overall_counts_list.append({
                            'Text': t_title,
                            'Category': grp_cat,
                            'Percentage': pct
                        })

                st.session_state['macroetym_results'] = {
                    'mode': 'undivided',
                    'grouping': selected_grouping,
                    'exclude_stopwords': exclude_stopwords,
                    'overall_counts_list': overall_counts_list,
                    'undivided_details': undivided_details,
                }
        except ValueError as e:
            st.error(f"Text could not be analyzed (it may exceed the maximum supported length): {e}")
        finally:
            progress_bar.empty()

    # --- RENDER SAVED RESULTS FROM SESSION STATE ---
    results = st.session_state.get('macroetym_results')
    if not results:
        return

    st.header("Analysis Results")
    saved_grouping = results.get('grouping', 'subfamily')
    axis_label = GROUPING_AXIS_LABELS.get(saved_grouping, "Category")

    if results['mode'] == 'divided':
        all_segment_rows = results['all_segment_rows']
        segment_details = results['segment_details']
        overall_text_details = results.get('overall_text_details', {})

        if all_segment_rows:
            st.subheader("Etymological Progression Across Chapters / Segments")
            st.caption("💡 **Tip:** Click on any bar in the chart below (or use the dropdown) to inspect that chapter or 500-word window with interactive word annotations!")
            seg_df = pd.DataFrame(all_segment_rows)
            dynamic_colors = {k: Analysis.get_category_color(k) for k in seg_df['Category'].unique()}

            for t_name, t_group in seg_df.groupby('Text', sort=False):
                st.markdown(f"#### {t_name} — {axis_label} Progression")
                fig_stacked = px.bar(
                    t_group,
                    x='Segment',
                    y='Percentage',
                    color='Category',
                    color_discrete_map=dynamic_colors,
                    title=f"Etymological {axis_label} Progression: {t_name} (Click a bar to view annotated segment)",
                    labels={'Percentage': 'Percentage (%)', 'Segment': 'Chapter / Segment', 'Category': axis_label},
                    hover_data=['Word Count']
                )
                fig_stacked.update_layout(
                    barmode='stack',
                    yaxis=dict(title="Percentage (%)", range=[0, 100]),
                    xaxis=dict(title="Chapter / Segment"),
                    legend_title_text=axis_label,
                    margin=dict(t=50, l=25, r=25, b=25),
                    clickmode='event+select'
                )

                event = st.plotly_chart(
                    fig_stacked,
                    width="stretch",
                    on_select="rerun",
                    selection_mode=("points",),
                    key=f"plotly_div_{t_name}"
                )

                seg_map = segment_details.get(t_name, {})
                seg_names = list(seg_map.keys())

                clicked_seg = None
                if event and hasattr(event, "selection") and event.selection and event.selection.get("points"):
                    pt = event.selection["points"][0]
                    clicked_x = pt.get("x")
                    if clicked_x in seg_map:
                        clicked_seg = clicked_x

                default_idx = seg_names.index(clicked_seg) if clicked_seg in seg_names else 0
                selected_seg_name = st.selectbox(
                    f"Select Chapter / Segment of {t_name} to view annotated text:",
                    options=seg_names,
                    index=default_idx,
                    key=f"seg_select_{t_name}",
                    help="Select a chapter or 500-word segment (or click its bar in the chart above) to inspect its annotated text below."
                )

                # 1. Interactive Annotated Text FIRST (for selected segment)
                if selected_seg_name and selected_seg_name in seg_map:
                    s_info = seg_map[selected_seg_name]
                    seg_html = s_info.get('html_doc') or s_info.get('html_export') or s_info.get('html_clean', '')
                    render_annotated_text_section(
                        f"{t_name} — {selected_seg_name} ({s_info['word_count']} words)",
                        seg_html,
                        key_suffix=f"seg_{t_name}"
                    )

                # 2. Most & Least Latinate Passages SECOND, then 3. Uncommon Families THIRD
                if t_name in overall_text_details:
                    ov = overall_text_details[t_name]
                    st.markdown("---")
                    render_passage_extremes_section(t_name, ov['extremes'], key_suffix=f"div_{t_name}")
                    st.markdown("---")
                    render_uncommon_families_section(t_name, ov['uncommon'])

    else:
        overall_counts_list = results['overall_counts_list']
        undivided_details = results['undivided_details']

        if len(undivided_details) > 1:
            st.subheader("Etymological Comparison Across Texts (Shared Axis)")
            log_y_comp = st.toggle(
                "Logarithmic Y-Axis Scale (Comparison Chart)",
                value=False,
                key="log_y_shared_comp",
                help="Switch the Y-axis to a logarithmic scale so lower-percentage languages/families are clearly visible alongside dominant ones."
            )
            comp_df = pd.DataFrame(overall_counts_list)
            fig_comp = px.bar(
                comp_df,
                x='Category',
                y='Percentage',
                color='Text',
                barmode='group',
                title=f"Macro-Etymological {axis_label} Comparison Across Selected Texts (Categories < 0.5% Collapsed into 'Other')",
                labels={'Percentage': 'Percentage (%)', 'Category': axis_label},
                log_y=log_y_comp
            )
            fig_comp.update_layout(
                yaxis=dict(title="Percentage (%) [Log Scale]" if log_y_comp else "Percentage (%)"),
                xaxis=dict(title=axis_label),
                margin=dict(t=50, l=25, r=25, b=25)
            )
            st.plotly_chart(fig_comp, width="stretch", key="shared_comp_chart")

        for item_detail in undivided_details:
            render_detailed_breakdown(item_detail)


def run():
    st.set_page_config(
        page_title="Macro-Etymological Analyzer",
        page_icon="📜",
        layout="wide",
        menu_items={
            "Get Help": "https://github.com/JonathanReeve/macro-etym",
            "Report a bug": "https://github.com/JonathanReeve/macro-etym/issues",
            "About": (
                "**The Macro-Etymological Analyzer** (`macro-etym.org`) quantifies the etymological "
                "makeup of texts using Kaikki.org Wiktionary data, Glottolog-CLDF phylogenies, and SpaCy. "
                "Created by Jonathan Reeve · GPL-3.0."
            ),
        },
    )
    inject_custom_css()

    pages = [
        st.Page(render_analyzer_page, title="Analyzer", icon="📜", default=True),
        st.Page(render_examples_page, title="Examples", icon="📚", url_path="examples"),
        st.Page(render_about_page, title="About", icon="🏛️", url_path="about"),
    ]
    try:
        current_page = st.navigation(pages, position="top")
    except TypeError:
        current_page = st.navigation(pages)

    current_page.run()
    render_footer()


if __name__ == "__main__":
    run()
