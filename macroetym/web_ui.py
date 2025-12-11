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

# Define a consistent color palette for language families
FAMILY_COLORS = {
    "Germanic": "#1f77b4",  # Muted blue
    "Italic": "#ff7f0e",  # Safety orange
    "Indo-Aryan": "#2ca02c",  # Cooked asparagus green
    "Iranian": "#d62728",  # Brick red
    "Hellenic": "#9467bd",  # Muted purple
    "Celtic": "#8c564b",  # Chestnut brown
    "Balto-Slavic": "#e377c2",  # Raspberry yogurt pink
    "Proto-Language": "#7f7f7f",  # Middle gray
    "Unclassified": "#bcbd22",  # Curry yellow-green
    # Add more families and colors as needed
}

def run():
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
    ignore_current = st.checkbox("Ignore current language and its middle variants", value=True)


    if text_to_analyze:
        st.header("Analysis Results")
        
        # Perform analysis
        with st.spinner("Analyzing text... This may take a moment."):
            try:
                # --- Database Connection ---
                db_path = Path.home() / ".local" / "share" / "macroetym" / "etymology.sqlite"
                if not db_path.exists():
                    st.error("Etymological database not found.")
                    st.info(f"Please run `macroetym init` from your terminal to create the database at {db_path}")
                    return

                # Load the on-disk database into an in-memory database for speed.
                disk_conn = sqlite3.connect(db_path)
                mem_conn = sqlite3.connect(':memory:')
                disk_conn.backup(mem_conn)
                disk_conn.close()

                # --- Analysis ---
                # Hardcoding 'eng' for now as in the original CLI default
                analysis_obj = Analysis(text_to_analyze, lang='eng', conn=mem_conn, current=not ignore_current)
                family_stats = analysis_obj.get_family_stats()
                
                mem_conn.close()


                st.subheader("Language Family Distribution")
                if family_stats.empty:
                    st.write("Could not generate etymological statistics for this text.")
                else:
                    path_cols = [col for col in family_stats.columns if col.startswith('level_')]
                    
                    # Fill NaN values with a placeholder that won't be rendered
                    family_stats[path_cols] = family_stats[path_cols].fillna('')
                    
                    # Add a 'value' column for the treemap
                    family_stats['value'] = 1

                    fig = px.treemap(
                        family_stats,
                        path=path_cols,
                        values='value',
                        color=path_cols[0], # Color by the top-level family
                        color_discrete_map=FAMILY_COLORS,
                        title="Hierarchical Distribution of Language Families"
                    )
                    fig.update_traces(root_color="lightgrey")
                    fig.update_layout(margin = dict(t=50, l=25, r=25, b=25))
                    st.plotly_chart(fig)


                # Display annotated text
                st.subheader("Annotated Text")
                annotated_doc = analysis_obj.get_annotated_doc()
                
                # Generate a list of dictionaries for displaCy
                ents = []
                unique_families_for_ents = set()
                for token in annotated_doc:
                    if token._.parent_languages:
                        family_path = analysis_obj._get_family(token._.parent_languages.split(' > ')[-1])
                        if family_path:
                            # For the label and color, use the top-level family.
                            top_level_family = family_path[0]
                            ents.append({
                                "start": token.idx,
                                "end": token.idx + len(token.text),
                                "label": top_level_family
                            })
                            unique_families_for_ents.add(top_level_family)

                # Manually create a displaCy-like structure
                displacy_data = {
                    "text": annotated_doc.text,
                    "ents": sorted(ents, key=lambda x: x['start']),
                    "title": None
                }
                
                options = {
                    "ents": list(unique_families_for_ents),
                    "colors": FAMILY_COLORS
                }
                
                html = displacy.render(displacy_data, style="ent", manual=True, options=options, jupyter=False)
                st.write(html, unsafe_allow_html=True)
                    
            except Exception as e:
                st.error(f"An error occurred during analysis: {e}")
                st.exception(e) # Uncomment for detailed traceback

if __name__ == "__main__":
    run()