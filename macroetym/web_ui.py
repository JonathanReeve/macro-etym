import streamlit as st
from macroetym.main import Analysis
import os
import pandas as pd
import plotly.express as px
import sqlite3
from pathlib import Path
import spacy_streamlit
from spacy import displacy
import sys

# Define a consistent color palette for language subfamilies
FAMILY_COLORS = {
    "Germanic": "#1f77b4",     # Muted blue
    "Latinate": "#ff7f0e",     # Safety orange
    "Italic": "#ff7f0e",       # Safety orange
    "Indo-Aryan": "#2ca02c",   # Cooked asparagus green
    "Iranian": "#d62728",      # Brick red
    "Hellenic": "#9467bd",     # Muted purple
    "Celtic": "#8c564b",       # Chestnut brown
    "Balto-Slavic": "#e377c2", # Raspberry yogurt pink
    "Semitic": "#17becf",      # Cyan
    "Sinitic": "#bcbd22",      # Olive
    "Japonic": "#7f7f7f",      # Middle gray
    "Proto-Language": "#7f7f7f", # Middle gray
    "Unclassified": "#bcbd22", # Curry yellow-green
}

def run():
    st.set_page_config(
        page_title="Macro-Etymological Analyzer",
        page_icon="📜",
        layout="wide"
    )
    st.title("Macro-Etymological Analyzer")

    # Check for filename from command line
    text_to_analyze = ""
    default_selection = "Upload a file"
    
    if len(sys.argv) > 1:
        filepath = sys.argv[1]
        try:
            with open(filepath, 'r', encoding='utf-8') as f:
                text_to_analyze = f.read()
            default_selection = os.path.basename(filepath)
        except FileNotFoundError:
            st.error(f"File not found: {filepath}")
        except Exception as e:
            st.error(f"Error reading file: {e}")

    # Text selection
    st.subheader("Text Selection")
    preloaded_texts_dir = "texts/"
    try:
        preloaded_files = [f for f in os.listdir(preloaded_texts_dir) if os.path.isfile(os.path.join(preloaded_texts_dir, f))]
        if default_selection not in preloaded_files and default_selection != "Upload a file":
            preloaded_files.insert(0, default_selection)
    except FileNotFoundError:
        preloaded_files = []
        st.warning(f"Directory '{preloaded_texts_dir}' not found. No preloaded texts available.")

    # If a file was passed on CLI, its name is the default
    if default_selection in preloaded_files:
        text_selection = st.radio("Choose a text to analyze:", preloaded_files, index=preloaded_files.index(default_selection))
    else:
        text_selection = st.radio("Choose a text to analyze:", ["Upload a file"] + preloaded_files)


    uploaded_file = None
    if text_selection == "Upload a file":
        if not text_to_analyze: # Only show uploader if no CLI file
            uploaded_file = st.file_uploader("Drag and drop a file or click to upload", type=['txt'])
    
    if uploaded_file is not None:
        try:
            text_to_analyze = uploaded_file.read().decode('utf-8')
        except UnicodeDecodeError:
            st.error("Could not decode the file as UTF-8. Please try a different file.")
            return
            
    elif text_selection != "Upload a file" and not text_to_analyze:
        try:
            with open(os.path.join(preloaded_texts_dir, text_selection), 'r', encoding='utf-8') as f:
                text_to_analyze = f.read()
        except FileNotFoundError:
            st.error(f"File '{text_selection}' not found.")
            return
        except Exception as e:
            st.error(f"An error occurred while reading the file: {e}")
            return


    st.subheader("Analysis Options")
    col1, col2 = st.columns(2)
    with col1:
        ignore_current = st.checkbox("Ignore current language and its middle variants", value=True)
    with col2:
        selected_lang = st.selectbox(
            "Language",
            options=["auto", "eng", "jpn", "fra", "deu", "spa", "ita", "rus", "zho", "kor"],
            format_func=lambda x: {
                "auto": "Automatic Detection",
                "eng": "English",
                "jpn": "Japanese",
                "fra": "French",
                "deu": "German",
                "spa": "Spanish",
                "ita": "Italian",
                "rus": "Russian",
                "zho": "Chinese",
                "kor": "Korean",
            }.get(x, x),
            index=0
        )

    if text_to_analyze:
        st.header("Analysis Results")
        
        try:
            # --- Database Connection ---
            db_path = Path.home() / ".local" / "share" / "macroetym" / "etymology.sqlite"
            if not db_path.exists():
                st.error("Etymological database not found.")
                st.info(f"Please run `macroetym init` from your terminal to create the database at {db_path}")
                return

            conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)

            progress_bar = st.progress(0, text="Starting analysis...")
            def update_progress(current, total, text):
                progress_bar.progress(min(100, max(0, current)) / 100.0, text=text)

            # --- Analysis ---
            analysis_obj = Analysis(text_to_analyze, lang=selected_lang, conn=conn, current=not ignore_current, progress_callback=update_progress)
            family_stats = analysis_obj.get_family_stats()
            progress_bar.empty()
            
            conn.close()

            st.subheader("Language Family Distribution")
            if family_stats.empty:
                st.write("Could not generate etymological statistics for this text.")
            else:
                # 1. Macro Subfamily Distribution (Bar Chart)
                subfam_counts = analysis_obj.get_subfamily_counts()
                subfam_df = pd.DataFrame([
                    {'Subfamily': k, 'Percentage': v} for k, v in subfam_counts.items()
                ])

                fig_bar = px.bar(
                    subfam_df,
                    x='Subfamily',
                    y='Percentage',
                    color='Subfamily',
                    color_discrete_map=FAMILY_COLORS,
                    title="Macro-Etymological Subfamily Percentages (%)",
                    text_auto='.1f'
                )
                fig_bar.update_layout(yaxis_title="Percentage (%)", showlegend=False, margin=dict(t=50, l=25, r=25, b=25))
                st.plotly_chart(fig_bar, use_container_width=True)

                # 2. Full Family Tree Hierarchy (Plotly Treemap)
                st.subheader("Full Language Family Hierarchy Tree")
                tree_df = family_stats.copy()
                tree_df['Top Family'] = tree_df['top_family'].fillna('Unclassified').apply(lambda x: f"Family: {x}")
                tree_df['Macro Subfamily'] = tree_df['subfamily'].fillna('Unclassified').apply(lambda x: f"Subfamily: {x}")
                tree_df['Origin Language'] = tree_df['ultimate_lang'].fillna('Unclassified').apply(analysis_obj._get_language_name)
                tree_df['Count'] = 1

                fig_tree = px.treemap(
                    tree_df,
                    path=['Top Family', 'Macro Subfamily', 'Origin Language'],
                    values='Count',
                    color='subfamily',
                    color_discrete_map=FAMILY_COLORS,
                    title="Phylogenetic Hierarchy (Top Family → Subfamily → Specific Origin Language)"
                )
                fig_tree.update_traces(root_color="lightgrey")
                fig_tree.update_layout(margin=dict(t=50, l=25, r=25, b=25))
                st.plotly_chart(fig_tree, use_container_width=True)


            # Display annotated text
            st.subheader("Interactive Annotated Text (Click any word to expand lineage)")
            annotated_doc = analysis_obj.get_annotated_doc()

            import html as html_lib
            import streamlit.components.v1 as components

            html_parts = []
            html_parts.append("""<!DOCTYPE html><html><head><meta charset="utf-8">
            <style>
            body { font-family: sans-serif; line-height: 2.3; font-size: 1.05em; color: #212529; background: transparent; margin: 0; padding: 10px; }
            .etym-details {
                display: inline-block;
                border-radius: 5px;
                padding: 2px 6px;
                margin: 2px 1px;
                border: 1px solid rgba(0,0,0,0.15);
                background: #ffffff;
                transition: all 0.2s ease;
            }
            .etym-details[open] {
                display: block;
                margin: 10px 0;
                background: #ffffff;
                box-shadow: 0 4px 12px rgba(0,0,0,0.08);
            }
            .etym-summary {
                cursor: pointer;
                font-weight: 500;
                display: inline-flex;
                align-items: center;
                gap: 6px;
                user-select: none;
            }
            .etym-summary::-webkit-details-marker {
                display: none;
            }
            .etym-badge {
                font-size: 0.72em;
                font-weight: 700;
                padding: 2px 6px;
                border-radius: 4px;
                color: #ffffff;
                text-transform: uppercase;
                letter-spacing: 0.4px;
            }
            .etym-body {
                margin-top: 8px;
                padding: 10px 14px;
                background: #f8f9fa;
                border-radius: 4px;
                font-size: 0.92em;
                line-height: 1.5;
                color: #212529;
            }
            </style></head><body><div>
            """)

            for token in annotated_doc:
                text = token.text
                chain_raw = token._.parent_languages
                etym_text = token._.etymology_text

                if chain_raw:
                    ultimate_lang = chain_raw.split(' > ')[-1]
                    subfamily = analysis_obj._get_subfamily(ultimate_lang)
                    bg_color = FAMILY_COLORS.get(subfamily, "#7f7f7f")
                    
                    # Convert chain to human-readable names and deduplicate consecutive identical/redundant names
                    raw_names = [analysis_obj._get_language_name(code) for code in chain_raw.split(' > ') if code]
                    dedup_names = []
                    for name in raw_names:
                        if not dedup_names or dedup_names[-1] != name:
                            if dedup_names and name in dedup_names[-1]:
                                dedup_names[-1] = name
                            else:
                                dedup_names.append(name)
                    readable_chain = " → ".join(dedup_names)
                    top_fam = analysis_obj._get_top_family(ultimate_lang)

                    if etym_text:
                        clean_etym = html_lib.escape(etym_text).replace('\n', '<br>')
                        etym_explanation_html = f"<div><em>{clean_etym}</em></div>"
                    else:
                        etym_explanation_html = f"<div><em>Origin: {analysis_obj._get_language_name(ultimate_lang)} ({subfamily})</em></div>"

                    card_html = f"""<details class="etym-details" style="border-color: {bg_color};"><summary class="etym-summary"><span><strong>{html_lib.escape(text)}</strong></span><span class="etym-badge" style="background-color: {bg_color};">{html_lib.escape(subfamily)}</span></summary><div class="etym-body" style="border-left: 4px solid {bg_color};"><div><strong>Word:</strong> {html_lib.escape(text)}</div><div><strong>Macro Subfamily:</strong> {html_lib.escape(subfamily)} &nbsp;|&nbsp; <strong>Top Family:</strong> {html_lib.escape(top_fam)}</div><div><strong>Derivation Chain:</strong> {html_lib.escape(readable_chain)}</div><div style="margin-top: 6px; border-top: 1px solid #dee2e6; padding-top: 6px;"><strong>Full Lineage & Explanation:</strong><br>{etym_explanation_html}</div></div></details>"""
                    html_parts.append(card_html)
                else:
                    html_parts.append(f"<span>{html_lib.escape(text)}</span>")
                
                if token.whitespace_:
                    html_parts.append(token.whitespace_)

            html_parts.append("</div></body></html>")
            full_html = "".join(html_parts)
            components.html(full_html, height=600, scrolling=True)
                
        except Exception as e:
            st.error(f"An error occurred during analysis: {e}")
            st.exception(e)

if __name__ == "__main__":
    run()