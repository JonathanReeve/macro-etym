"""
The Macro-Etymological Analyzer.
Author: Jonathan Reeve, jonathan@jonreeve.com
License: GPLv3
"""

from collections import Counter
from string import punctuation
import codecs
import spacy
from spacy.cli.download import download as spacy_download
from spacy.tokens import Doc, Token
from importlib.resources import files
import click
import csv
import logging
import pandas as pd
import subprocess
import sqlite3
import json
import os
import gzip
from pathlib import Path
from rich.progress import Progress
import threading
import time

# --- Path & Cache Helpers ---

_SPACY_MODEL_CACHE = {}
_SPACY_MODEL_LOCK = threading.Lock()
_METADATA_CACHE = {}
_METADATA_LOCK = threading.Lock()


def get_data_dir() -> Path:
    """Returns the macroetym data directory, honoring MACROETYM_DATA_DIR."""
    env_dir = os.environ.get("MACROETYM_DATA_DIR")
    if env_dir:
        return Path(env_dir)
    return Path.home() / ".local" / "share" / "macroetym"


def get_db_path() -> Path:
    """Returns the etymology SQLite database path, honoring MACROETYM_DB_PATH / MACROETYM_DATA_DIR."""
    env_db = os.environ.get("MACROETYM_DB_PATH")
    if env_db:
        return Path(env_db)
    return get_data_dir() / "etymology.sqlite"

# --- SpaCy Model Management & Custom Components ---

# Define custom attributes for etymological data
if not Token.has_extension("parent_languages"):
    Token.set_extension("parent_languages", default=None)
if not Token.has_extension("etymology_text"):
    Token.set_extension("etymology_text", default=None)

@spacy.Language.component("etymology_lookup")
def etymology_lookup_component(doc):
    """
    SpaCy component to look up etymologies for tokens and store them in a custom attribute.
    """
    # This component will be refactored to use the new database.
    return doc

SPACY_MODEL_MAP = {
    "eng": "en_core_web_md", "en": "en_core_web_md",
    "deu": "de_core_news_md", "de": "de_core_news_md",
    "fra": "fr_core_news_md", "fr": "fr_core_news_md",
    "spa": "es_core_news_md", "es": "es_core_news_md",
    "por": "pt_core_news_md", "pt": "pt_core_news_md",
    "ita": "it_core_news_md", "it": "it_core_news_md",
    "nld": "nl_core_news_md", "nl": "nl_core_news_md",
    "jpn": "ja_core_news_md", "ja": "ja_core_news_md",
}

def detect_language(text: str) -> str:
    """
    Automatically detects the ISO 639-3 language code for a given text.
    Uses script-based character ranges for CJK and non-Latin scripts,
    and stopword frequency scoring for Latin scripts.
    """
    if not text or not text.strip():
        return 'eng'
    
    sample = text[:3000]

    # 1. Script-based detection
    if any('\u3040' <= char <= '\u30ff' for char in sample):
        return 'jpn'
    if any('\uac00' <= char <= '\ud7af' or '\u1100' <= char <= '\u11ff' for char in sample):
        return 'kor'
    if any('\u0400' <= char <= '\u04ff' for char in sample):
        return 'rus'
    if any('\u0370' <= char <= '\u03ff' or '\u1f00' <= char <= '\u1fff' for char in sample):
        return 'ell'
    if any('\u0600' <= char <= '\u06ff' for char in sample):
        return 'ara'
    if any('\u0590' <= char <= '\u05ff' for char in sample):
        return 'heb'
    if any('\u4e00' <= char <= '\u9fff' for char in sample):
        return 'zho'

    # 2. Latin-script stopword scoring
    words = [w.lower().strip('.,!?\"()[]') for w in sample.split() if w.isalpha()]
    if not words:
        return 'eng'

    stopwords = {
        'fra': {'de', 'le', 'la', 'et', 'des', 'en', 'du', 'un', 'une', 'est', 'que', 'pas', 'pour', 'dans'},
        'eng': {'the', 'be', 'to', 'of', 'and', 'a', 'in', 'that', 'have', 'it', 'for', 'not', 'on', 'with', 'was', 'as'},
        'deu': {'der', 'die', 'das', 'und', 'in', 'den', 'von', 'zu', 'mit', 'sich', 'des', 'auf', 'ist', 'im'},
        'spa': {'el', 'la', 'de', 'que', 'y', 'en', 'un', 'se', 'por', 'con', 'para', 'una', 'los', 'del'},
        'ita': {'il', 'di', 'che', 'e', 'la', 'un', 'in', 'per', 'una', 'sono', 'del', 'non', 'da', 'con'},
    }

    scores = {lang: sum(1 for w in words if w in words_set) for lang, words_set in stopwords.items()}
    best_lang = max(scores, key=scores.get)
    if scores[best_lang] > 2:
        return best_lang

    return 'eng'

def load_spacy_model(lang: str):
    """
    Loads and caches a SpaCy model process-wide so concurrent web sessions and
    multi-chapter analyses reuse a single in-memory pipeline per language.
    Disables heavy parser and ner components for fast tokenization and lemmatization.
    """
    cached = _SPACY_MODEL_CACHE.get(lang)
    if cached is not None:
        return cached

    with _SPACY_MODEL_LOCK:
        cached = _SPACY_MODEL_CACHE.get(lang)
        if cached is not None:
            return cached

        if lang not in SPACY_MODEL_MAP:
            logging.warning(f"No SpaCy model defined for language code: {lang}; falling back to blank pipeline.")
            nlp = spacy.blank(lang)
            nlp.max_length = 2000000
            if "etymology_lookup" not in nlp.pipe_names:
                nlp.add_pipe("etymology_lookup", last=True)
            _SPACY_MODEL_CACHE[lang] = nlp
            return nlp

        model_name = SPACY_MODEL_MAP[lang]
        allow_download = os.environ.get("MACROETYM_AUTO_DOWNLOAD_SPACY", "1").lower() not in ("0", "false", "no")

        try:
            nlp = spacy.load(model_name, disable=["parser", "ner"])
        except (OSError, ValueError):
            if allow_download:
                logging.warning(f"SpaCy model '{model_name}' not found or invalid. Downloading...")
                spacy_download(model_name)
                nlp = spacy.load(model_name, disable=["parser", "ner"])
            else:
                logging.warning(
                    f"SpaCy model '{model_name}' not installed and MACROETYM_AUTO_DOWNLOAD_SPACY is disabled; "
                    f"falling back to blank tokenizer for '{lang}'."
                )
                nlp = spacy.blank(lang[:2] if len(lang) == 3 else lang)

        nlp.max_length = 2000000

        if "etymology_lookup" not in nlp.pipe_names:
            nlp.add_pipe("etymology_lookup", last=True)

        _SPACY_MODEL_CACHE[lang] = nlp
        return nlp

# --- End SpaCy Model Management & Custom Components ---



class DefaultGroup(click.Group):
    def parse_args(self, ctx, args):
        if args and args[0] not in self.commands and args[0] not in ('--help', '-h'):
            args.insert(0, 'analyze')
        return super().parse_args(ctx, args)

@click.group(cls=DefaultGroup)
def cli():
    pass

class Analysis():
    FAMILY_COLORS = {
        # Subfamilies / Branches
        "Germanic": "#1f77b4",          # Muted blue
        "Latinate": "#ff7f0e",          # Safety orange
        "Italic": "#ff7f0e",            # Safety orange
        "Indo-Aryan": "#2ca02c",        # Cooked asparagus green
        "Iranian": "#d62728",           # Brick red
        "Hellenic": "#9467bd",          # Muted purple
        "Celtic": "#8c564b",            # Chestnut brown
        "Balto-Slavic": "#e377c2",      # Raspberry yogurt pink
        "Semitic": "#17becf",           # Cyan
        "Sinitic": "#bcbd22",           # Olive
        "Japonic": "#7f7f7f",           # Middle gray
        "Indigenous American": "#1b9e77", # Teal green
        # Top-Level Families
        "Indo-European": "#393b79",     # Deep indigo
        "Afroasiatic": "#17becf",       # Cyan
        "Sino-Tibetan": "#bcbd22",      # Olive
        "Uralic": "#637939",            # Forest olive
        "Turkic": "#8c6d31",            # Ochre
        "Austronesian": "#843c39",      # Warm rust
        "Dravidian": "#7b4173",         # Plum
        "Kartvelian": "#d95f02",        # Rust orange
        "Algic": "#1b9e77",             # Teal green
        # Individual Languages (for Grouping: Language)
        "Old English": "#1f77b4",       # Classic Germanic blue
        "Middle English": "#3b82f6",    # Royal blue
        "English": "#60a5fa",           # Sky blue
        "Old Norse": "#00b4d8",         # Distinct Norse cyan-blue
        "Proto-Germanic": "#1d4ed8",    # Deep Germanic blue
        "Proto-West Germanic": "#2563eb", # Cobalt blue
        "Middle Dutch": "#4e79a7",      # Slate blue
        "Dutch": "#4e79a7",             # Slate blue
        "Low German": "#5fa2ce",        # Steel blue
        "Middle Low German": "#5fa2ce", # Steel blue
        "German": "#2b5c8f",            # Navy blue
        "Old High German": "#2b5c8f",   # Navy blue
        "Middle High German": "#386cb0",# Medium navy
        "Scots": "#38bdf8",             # Light cyan-blue
        "Old French": "#ff7f0e",        # Classic Old French orange
        "Anglo-Norman": "#f97316",      # Vivid Anglo-Norman orange
        "Middle French": "#fb923c",     # Warm amber-orange
        "French": "#e6550d",            # Deep orange-red
        "Latin": "#d62728",             # Classical Latin crimson red
        "Late Latin": "#e11d48",        # Rose-crimson
        "Medieval Latin": "#dc2626",    # Red
        "Vulgar Latin": "#b91c1c",      # Dark crimson
        "New Latin": "#ef4444",         # Bright red
        "Italian": "#f59e0b",           # Amber gold
        "Spanish": "#eab308",           # Golden yellow
        "Portuguese": "#ca8a04",        # Dark gold
        "Ancient Greek": "#9467bd",     # Hellenic purple
        "Greek": "#8b5cf6",             # Violet
        "Proto-Indo-European": "#393b79", # Deep indigo
        "Sanskrit": "#2ca02c",          # Green
        "Arabic": "#0d9488",            # Teal
        "Hebrew": "#14b8a6",            # Light teal
        "Proto-Language": "#7f7f7f",    # Middle gray
        "Other": "#64748b",             # Slate gray for collapsed minor categories
        "Unclassified": "#9ca3af",      # Neutral gray
    }

    @classmethod
    def get_default_collapse_threshold(cls, grouping='subfamily'):
        """
        Returns the default percentage threshold below which minor categories are collapsed into 'Other'.
        - For 'language': 0.15% (collapses 0.0%-0.1% tail languages when 2+ exist).
        - For 'subfamily' / 'family' / 'top': 0.08% (only collapses categories that round to 0.0% when 2+ exist,
          preserving families like Hellenic, Semitic, Celtic, Indigenous American, etc.).
        """
        if grouping == 'language':
            return 0.15
        return 0.08

    @classmethod
    def collapse_small_categories_with_details(cls, counts_dict, min_pct=0.15):
        """
        Collapses categories with percentage < min_pct into 'Other' (when at least 2 categories fall below min_pct).
        Returns (collapsed_dict, other_details_str) where other_details_str lists the collapsed categories.
        """
        if not counts_dict or min_pct <= 0:
            return dict(counts_dict), ""
        kept = {}
        collapsed_items = []
        other_sum = 0.0
        for cat, pct in counts_dict.items():
            if pct < min_pct and cat != "Other":
                other_sum += pct
                collapsed_items.append((cat, pct))
            else:
                kept[cat] = pct
        if not kept and collapsed_items:
            # Fallback if all categories were below threshold
            return dict(counts_dict), ""
        # If only 1 category fell below threshold (and 'Other' wasn't already present), keep its real name
        # instead of replacing 1 category bar with 1 'Other' bar
        if len(collapsed_items) == 1 and "Other" not in kept:
            cat, pct = collapsed_items[0]
            kept[cat] = pct
            return kept, ""
        if collapsed_items:
            kept["Other"] = kept.get("Other", 0.0) + other_sum
            collapsed_items.sort(key=lambda x: -x[1])
            details_str = ", ".join(f"{c} ({p:.2f}%)" for c, p in collapsed_items)
            return kept, details_str
        return kept, ""

    @classmethod
    def collapse_small_categories(cls, counts_dict, min_pct=0.15):
        """
        Collapses categories with percentage < min_pct into 'Other'.
        """
        collapsed, _ = cls.collapse_small_categories_with_details(counts_dict, min_pct=min_pct)
        return collapsed

    @classmethod
    def get_category_color(cls, category_name, fallback_subfamily=None):
        if category_name in cls.FAMILY_COLORS:
            return cls.FAMILY_COLORS[category_name]
        if fallback_subfamily and fallback_subfamily in cls.FAMILY_COLORS:
            return cls.FAMILY_COLORS[fallback_subfamily]
        palette = ["#2563eb", "#ea580c", "#0d9488", "#9333ea", "#dc2626", "#ca8a04", "#0284c7", "#4f46e5", "#16a34a", "#db2777"]
        idx = sum(ord(c) for c in str(category_name)) % len(palette)
        return palette[idx]

    TREEMAP_LANGUAGE_COLORS = {
        # Germanic shades (around #1f77b4 blue)
        "Old English": "#2563eb",
        "Old Norse": "#0891b2",
        "Middle English": "#3b82f6",
        "English": "#60a5fa",
        "Middle Low German": "#4f46e5",
        "Low German": "#4f46e5",
        "Dutch": "#0284c7",
        "Middle Dutch": "#0369a1",
        "Old Dutch": "#075985",
        "Vlaams": "#0ea5e9",
        "German": "#1d4ed8",
        "Old High German": "#1e40af",
        "Middle High German": "#3730a3",
        "Old Saxon": "#0e7490",
        "Scots": "#38bdf8",
        "Yiddish": "#4338ca",
        "Frankish": "#6366f1",
        "Proto-Germanic": "#1e3a8a",
        "Proto-West Germanic": "#1d4ed8",
        # Latinate shades (around #ff7f0e orange / warm red-amber)
        "Old French": "#ea580c",
        "Latin": "#dc2626",
        "Anglo-Norman": "#f59e0b",
        "Old Norman": "#d97706",
        "Norman": "#d97706",
        "Middle French": "#f97316",
        "French": "#fb923c",
        "Italian": "#e11d48",
        "Old Italian": "#be123c",
        "Spanish": "#ca8a04",
        "Old Spanish": "#a16207",
        "Portuguese": "#b45309",
        "Old Portuguese": "#92400e",
        "Old Provençal": "#ef4444",
        "Occitan": "#f43f5e",
        # Hellenic shades (around #9467bd purple)
        "Ancient Greek": "#7c3aed",
        "Greek": "#9333ea",
        "Medieval Greek": "#6d28d9",
        # Semitic shades (around #17becf cyan/teal)
        "Hebrew": "#0d9488",
        "Ancient Hebrew": "#0f766e",
        "Biblical Hebrew": "#0f766e",
        "Arabic": "#0891b2",
        "Aramaic": "#06b6d4",
        # Indigenous American shades (around #1b9e77 teal-green)
        "Cherokee": "#059669",
        "Choctaw": "#10b981",
        "Munsee": "#047857",
        "Algic": "#0d9488",
    }

    @classmethod
    def get_treemap_language_color(cls, lang_name, subfamily=None):
        """
        Returns a distinct shade for an individual language node inside the Phylogenetic Hierarchy
        treemap so sibling languages are visually differentiated while staying within their
        parent subfamily's color family.
        """
        if lang_name in cls.TREEMAP_LANGUAGE_COLORS:
            return cls.TREEMAP_LANGUAGE_COLORS[lang_name]
        base_hex = cls.FAMILY_COLORS.get(subfamily) or cls.FAMILY_COLORS.get(lang_name) or "#64748b"
        base_hex = base_hex.lstrip("#")
        if len(base_hex) != 6:
            return "#64748b"
        import colorsys
        r, g, b = (int(base_hex[i:i+2], 16) / 255.0 for i in (0, 2, 4))
        h, l, s = colorsys.rgb_to_hls(r, g, b)
        # Deterministic slight hue and lightness shift within the parent color family
        hash_val = sum((i + 1) * ord(c) for i, c in enumerate(str(lang_name)))
        h_shift = ((hash_val % 9) - 4) * 0.012
        l_shift = ((hash_val // 9 % 7) - 3) * 0.045
        new_h = (h + h_shift) % 1.0
        new_l = min(0.68, max(0.28, l + l_shift))
        new_s = min(0.90, max(0.45, s))
        nr, ng, nb = colorsys.hls_to_rgb(new_h, new_l, new_s)
        return f"#{int(nr*255):02x}{int(ng*255):02x}{int(nb*255):02x}"
    # Historical date ranges (First_Year, Last_Year) from Glottolog-CLDF & ISO 639-3 historical linguistic periods
    HISTORICAL_PERIODS = {
        # Modern (1500 CE - present)
        'eng': (1500, 2026), 'en': (1500, 2026), 'fra': (1600, 2026), 'fr': (1600, 2026),
        'deu': (1500, 2026), 'de': (1500, 2026), 'spa': (1500, 2026), 'es': (1500, 2026),
        'ita': (1500, 2026), 'it': (1500, 2026), 'por': (1500, 2026), 'pt': (1500, 2026), 'pt-BR': (1500, 2026),
        'nld': (1500, 2026), 'nl': (1500, 2026), 'jpn': (1600, 2026), 'ja': (1600, 2026),
        # Late Medieval / Middle Stages (ca. 1100 - 1500 CE)
        'enm': (1100, 1500), 'frm': (1400, 1600), 'mhd': (1050, 1500), 'gmh': (1050, 1500),
        'dum': (1150, 1500), 'gml': (1100, 1600), 'mga': (900, 1200),
        # Early / High Medieval Stages (ca. 450 - 1350 CE)
        'ang': (450, 1100), 'ang-ws': (450, 1100), 'ang-ang': (450, 1100), 'ang-mer': (450, 1100), 'ang-nor': (450, 1100),
        'fro': (842, 1400), 'xno': (1066, 1400), 'fro-nor': (842, 1400), 'pro': (900, 1500),
        'non': (800, 1350), 'goh': (750, 1050), 'osx': (800, 1100), 'ofs': (800, 1500), 'odt': (500, 1150),
        'frk': (400, 800), 'osp': (1000, 1500), 'roa-opt': (800, 1500), 'opt': (800, 1500), 'roa-oit': (900, 1400),
        'sga': (600, 900), 'orv': (1000, 1400), 'chu': (850, 1100), 'ltc': (600, 1000), 'ojp': (700, 800),
        'ML.': (500, 1500), 'ML': (500, 1500), 'la-med': (500, 1500), 'gkm': (600, 1453),
        # Classical Antiquity & Late Antiquity (ca. 800 BCE - 600 CE)
        'lat': (-100, 600), 'la': (-100, 600), 'LL.': (200, 600), 'LL': (200, 600), 'la-lat': (200, 600),
        'VL.': (200, 800), 'VL': (200, 800), 'la-vul': (200, 800), 'itc-ola': (-700, -100),
        'grc': (-800, 600), 'san': (-1500, -500), 'sa': (-1500, -500), 'heb': (-1000, 200), 'he': (-1000, 200), 'hbo': (-1000, 200),
        'got': (300, 600), 'peo': (-600, -300), 'ave': (-1000, -400), 'ae': (-1000, -400), 'och': (-1250, 200),
        # Prehistoric / Proto-Subfamilies (ca. 1500 BCE - 450 CE)
        'gmw-pro': (-200, 450), 'gmq-pro': (1, 700), 'gem-pro': (-500, 200),
        'itc-pro': (-1500, -700), 'cel-pro': (-1200, -400), 'grk-pro': (-2000, -1400),
        'sla-pro': (-500, 600), 'bat-pro': (-1000, -500), 'ira-pro': (-1500, -800), 'inc-pro': (-1800, -1200), 'iir-pro': (-2200, -1800),
        # Deep Prehistory (ca. 4500 BCE - 2500 BCE)
        'ine-pro': (-4500, -2500), 'sem-pro': (-3800, -2500), 'urj-pro': (-4000, -2000),
    }
    # Pre-medieval ancestor stages that predated Old English (ca. 450 CE) and Old French (ca. 842 CE)
    PRE_MEDIEVAL_GERMANIC = {'gmw-pro', 'gem-pro', 'gmq-pro', 'gme-pro'}
    GALLO_ROMANCE_LANGS = {
        'fra', 'fr', 'fro', 'frm', 'xno', 'nrf', 'pcd', 'wa', 'pro', 'oc', 'fro-nor',
        'French', 'Old French', 'Middle French', 'Anglo-Norman', 'Norman', 'Picard', 'Walloon',
        'Occitan', 'Old Provençal', 'Franco-Provençal', 'Bourguignon'
    }
    LATIN_PROPER_LANGS = {
        'lat', 'la', 'itc-pro', 'itc-ola', 'la-lat', 'la-med', 'la-vul', 'la-new', 'la-ecc',
        'LL.', 'LL', 'VL.', 'VL', 'ML.', 'ML', 'NL.', 'NL',
        'Latin', 'Late Latin', 'Vulgar Latin', 'Medieval Latin', 'New Latin', 'Old Latin', 'Proto-Italic'
    }
    ANGLIC_LANGS = {'eng', 'en', 'enm', 'ang', 'ang-ws', 'ang-ang', 'ang-mer', 'ang-nor', 'sco', 'English', 'Middle English', 'Old English', 'Scots'}
    NORSE_LANGS = {'non', 'gmq-osw', 'gmq-oda', 'isl', 'is', 'fao', 'fo', 'nor', 'no', 'nno', 'nob', 'swe', 'sv', 'dan', 'da', 'Old Norse', 'Icelandic', 'Norwegian', 'Swedish', 'Danish'}
    DESIRED_SUBFAMILIES = {"Germanic", "Latinate", "Italic", "French", "Latin", "Other Romance", "Indo-Aryan", "Iranian", "Hellenic", "Celtic", "Balto-Slavic", "Semitic", "Sinitic", "Japonic", "Uralic", "Turkic", "Austronesian", "Dravidian", "Afroasiatic"}
    MANUAL_SUBFAMILY_MAP = {
        # Germanic
        'eng': 'Germanic', 'en': 'Germanic', 'enm': 'Germanic', 'ang': 'Germanic', 'ang-ang': 'Germanic', 'ang-ws': 'Germanic',
        'ang-mer': 'Germanic', 'ang-nor': 'Germanic', 'deu': 'Germanic', 'de': 'Germanic',
        'nld': 'Germanic', 'nl': 'Germanic', 'dum': 'Germanic', 'odt': 'Germanic', 'goh': 'Germanic',
        'mhd': 'Germanic', 'gmh': 'Germanic', 'nds': 'Germanic', 'osx': 'Germanic', 'non': 'Germanic', 'isl': 'Germanic',
        'is': 'Germanic', 'fao': 'Germanic', 'fo': 'Germanic', 'nor': 'Germanic', 'no': 'Germanic',
        'nno': 'Germanic', 'nob': 'Germanic', 'swe': 'Germanic', 'sv': 'Germanic', 'dan': 'Germanic',
        'da': 'Germanic', 'got': 'Germanic', 'afr': 'Germanic', 'af': 'Germanic', 'fry': 'Germanic',
        'fy': 'Germanic', 'sco': 'Germanic', 'gsw': 'Germanic', 'bar': 'Germanic', 'gem-pro': 'Germanic',
        'gmw-pro': 'Germanic', 'gmq-pro': 'Germanic', 'gme-pro': 'Germanic', 'gem': 'Germanic',
        'gmq': 'Germanic', 'gmw': 'Germanic', 'gme': 'Germanic',
        'yi': 'Germanic', 'yid': 'Germanic', 'Yiddish': 'Germanic', 'gml': 'Germanic', 'ofs': 'Germanic',
        'stq': 'Germanic', 'nds-de': 'Germanic', 'lb': 'Germanic', 'ltz': 'Germanic', 'lim': 'Germanic', 'li': 'Germanic',
        'English': 'Germanic', 'Middle English': 'Germanic', 'Old English': 'Germanic', 'German': 'Germanic',
        'Middle High German': 'Germanic', 'Old High German': 'Germanic', 'Middle Low German': 'Germanic',
        'North Germanic': 'Germanic', 'West Germanic': 'Germanic', 'East Germanic': 'Germanic',
        'Low German': 'Germanic', 'Old Saxon': 'Germanic', 'Dutch': 'Germanic', 'Middle Dutch': 'Germanic', 'Old Dutch': 'Germanic',
        'Old Norse': 'Germanic', 'Icelandic': 'Germanic', 'Faroese': 'Germanic', 'Norwegian': 'Germanic',
        'Norwegian Bokmål': 'Germanic', 'Norwegian Nynorsk': 'Germanic', 'Swedish': 'Germanic',
        'Danish': 'Germanic', 'Gothic': 'Germanic', 'Afrikaans': 'Germanic', 'Frisian': 'Germanic', 'Old Frisian': 'Germanic',
        'Scots': 'Germanic', 'Pennsylvania German': 'Germanic', 'Luxembourgish': 'Germanic', 'Limburgish': 'Germanic',

        # Latinate / Romance
        'fra': 'Latinate', 'fr': 'Latinate', 'fro': 'Latinate', 'frm': 'Latinate', 'fr-lou': 'Latinate', 'ita': 'Latinate',
        'it': 'Latinate', 'spa': 'Latinate', 'es': 'Latinate', 'por': 'Latinate', 'pt': 'Latinate',
        'pt-BR': 'Latinate', 'ron': 'Latinate', 'ro': 'Latinate', 'lat': 'Latinate', 'la': 'Latinate', 'xno': 'Latinate',
        'nrf': 'Latinate', 'pcd': 'Latinate', 'wa': 'Latinate', 'pro': 'Latinate', 'oc': 'Latinate',
        'cat': 'Latinate', 'ca': 'Latinate', 'ast': 'Latinate', 'glg': 'Latinate', 'gl': 'Latinate',
        'dlm': 'Latinate', 'osp': 'Latinate', 'opt': 'Latinate', 'itc-pro': 'Latinate', 'roa-opt': 'Latinate',
        'roa': 'Latinate', 'itc': 'Latinate',
        'fro-nor': 'Latinate', 'itc-ola': 'Latinate', 'roa-oit': 'Latinate', 'la-lat': 'Latinate', 'la-med': 'Latinate', 'la-vul': 'Latinate', 'la-new': 'Latinate', 'la-ecc': 'Latinate',
        'LL.': 'Latinate', 'LL': 'Latinate', 'VL.': 'Latinate', 'VL': 'Latinate', 'ML.': 'Latinate', 'ML': 'Latinate', 'NL.': 'Latinate', 'NL': 'Latinate',
        'Latin': 'Latinate', 'Late Latin': 'Latinate', 'Vulgar Latin': 'Latinate', 'Medieval Latin': 'Latinate', 'New Latin': 'Latinate',
        'French': 'Latinate', 'Old French': 'Latinate', 'Middle French': 'Latinate', 'Louisiana French': 'Latinate',
        'Anglo-Norman': 'Latinate', 'Norman': 'Latinate', 'Picard': 'Latinate', 'Walloon': 'Latinate',
        'Italian': 'Latinate', 'Spanish': 'Latinate', 'Old Spanish': 'Latinate', 'Portuguese': 'Latinate',
        'Old Portuguese': 'Latinate', 'Galician': 'Latinate', 'Catalan': 'Latinate', 'Occitan': 'Latinate',
        'Old Provençal': 'Latinate', 'Romanian': 'Latinate', 'Asturian': 'Latinate', 'Romansh': 'Latinate',
        'Franco-Provençal': 'Latinate', 'Bourguignon': 'Latinate',
        'frk': 'Germanic', 'Frankish': 'Germanic', 'Old Frankish': 'Germanic',
        'ett': 'Latinate', 'Etruscan': 'Latinate',

        # Hellenic
        'ell': 'Hellenic', 'el': 'Hellenic', 'grc': 'Hellenic', 'gmy': 'Hellenic', 'grk-pro': 'Hellenic',
        'gkm': 'Hellenic', 'Medieval Greek': 'Hellenic',
        'Greek': 'Hellenic', 'Ancient Greek': 'Hellenic', 'Mycenaean Greek': 'Hellenic',

        # Celtic
        'gle': 'Celtic', 'ga': 'Celtic', 'gla': 'Celtic', 'gd': 'Celtic', 'cym': 'Celtic', 'cy': 'Celtic',
        'bre': 'Celtic', 'br': 'Celtic', 'cor': 'Celtic', 'kw': 'Celtic', 'sga': 'Celtic', 'mga': 'Celtic',
        'glv': 'Celtic', 'gv': 'Celtic', 'cel-pro': 'Celtic', 'cel': 'Celtic', 'cel-gau': 'Celtic', 'xtg': 'Celtic', 'cel-bry-pro': 'Celtic',
        'Irish': 'Celtic', 'Old Irish': 'Celtic', 'Middle Irish': 'Celtic', 'Scottish Gaelic': 'Celtic',
        'Welsh': 'Celtic', 'Breton': 'Celtic', 'Cornish': 'Celtic', 'Manx': 'Celtic', 'Gaulish': 'Celtic',

        # Balto-Slavic
        'rus': 'Balto-Slavic', 'ru': 'Balto-Slavic', 'pol': 'Balto-Slavic', 'pl': 'Balto-Slavic',
        'ukr': 'Balto-Slavic', 'uk': 'Balto-Slavic', 'ces': 'Balto-Slavic', 'cs': 'Balto-Slavic',
        'slk': 'Balto-Slavic', 'sk': 'Balto-Slavic', 'bel': 'Balto-Slavic', 'be': 'Balto-Slavic',
        'chu': 'Balto-Slavic', 'orv': 'Balto-Slavic', 'bul': 'Balto-Slavic', 'bg': 'Balto-Slavic',
        'lit': 'Balto-Slavic', 'lt': 'Balto-Slavic', 'lav': 'Balto-Slavic', 'lv': 'Balto-Slavic',
        'sla-pro': 'Balto-Slavic', 'bat-pro': 'Balto-Slavic', 'bsl-pro': 'Balto-Slavic',
        'Russian': 'Balto-Slavic', 'Polish': 'Balto-Slavic', 'Ukrainian': 'Balto-Slavic',
        'Czech': 'Balto-Slavic', 'Slovak': 'Balto-Slavic', 'Belarusian': 'Balto-Slavic',
        'Old Church Slavonic': 'Balto-Slavic', 'Old East Slavic': 'Balto-Slavic', 'Bulgarian': 'Balto-Slavic',
        'Lithuanian': 'Balto-Slavic', 'Latvian': 'Balto-Slavic',

        # Indo-Aryan
        'hin': 'Indo-Aryan', 'hi': 'Indo-Aryan', 'urd': 'Indo-Aryan', 'ur': 'Indo-Aryan',
        'ben': 'Indo-Aryan', 'bn': 'Indo-Aryan', 'san': 'Indo-Aryan', 'sa': 'Indo-Aryan',
        'pal': 'Indo-Aryan', 'pra': 'Indo-Aryan', 'inc-pro': 'Indo-Aryan', 'inc': 'Indo-Aryan', 'iir-pro': 'Indo-Iranian',
        'Hindi': 'Indo-Aryan', 'Urdu': 'Indo-Aryan', 'Bengali': 'Indo-Aryan', 'Sanskrit': 'Indo-Aryan', 'Pali': 'Indo-Aryan',

        # Iranian
        'fas': 'Iranian', 'fa': 'Iranian', 'fa-cls': 'Iranian', 'tgk': 'Iranian', 'tg': 'Iranian', 'pus': 'Iranian',
        'ps': 'Iranian', 'kur': 'Iranian', 'ku': 'Iranian', 'ave': 'Iranian', 'ae': 'Iranian', 'peo': 'Iranian',
        'ira-pro': 'Iranian', 'ira': 'Iranian', 'pal': 'Iranian', 'xpr': 'Iranian', 'sog': 'Iranian',
        'Persian': 'Iranian', 'Classical Persian': 'Iranian', 'Old Persian': 'Iranian', 'Avestan': 'Iranian', 'Pashto': 'Iranian', 'Kurdish': 'Iranian',

        # Semitic / Afroasiatic
        'heb': 'Semitic', 'he': 'Semitic', 'hbo': 'Semitic', 'ara': 'Semitic', 'ar': 'Semitic',
        'syr': 'Semitic', 'arc': 'Semitic', 'gez': 'Semitic', 'amh': 'Semitic', 'am': 'Semitic',
        'akk': 'Semitic', 'phn': 'Semitic', 'uga': 'Semitic', 'sem-pro': 'Semitic',
        'Hebrew': 'Semitic', 'Biblical Hebrew': 'Semitic', 'Arabic': 'Semitic', 'Aramaic': 'Semitic', 'Syriac': 'Semitic',
        'egy': 'Afroasiatic', 'cop': 'Afroasiatic', 'Egyptian': 'Afroasiatic', 'Coptic': 'Afroasiatic',

        # Sinitic
        'zho': 'Sinitic', 'zh': 'Sinitic', 'och': 'Sinitic', 'ltc': 'Sinitic', 'yue': 'Sinitic',
        'nan': 'Sinitic', 'cmn': 'Sinitic', 'sit-pro': 'Sinitic',
        'Chinese': 'Sinitic', 'Old Chinese': 'Sinitic', 'Middle Chinese': 'Sinitic', 'Cantonese': 'Sinitic',

        # Japonic
        'jpn': 'Japonic', 'ja': 'Japonic', 'ojp': 'Japonic', 'ryu': 'Japonic', 'jpx-pro': 'Japonic',
        'Japanese': 'Japonic', 'Old Japanese': 'Japonic',

        # Indigenous American (Algic, Iroquoian, Muskogean, Uto-Aztecan, Quechuan, Tupian, Mayan, etc.)
        'alg': 'Indigenous American', 'alg-pro': 'Indigenous American', 'unm': 'Indigenous American', 'umu': 'Indigenous American',
        'chr': 'Indigenous American', 'tpw': 'Indigenous American', 'nah': 'Indigenous American', 'qu': 'Indigenous American', 'que': 'Indigenous American',
        'cho': 'Indigenous American', 'mus': 'Indigenous American', 'iro': 'Indigenous American', 'nai-mus': 'Indigenous American',
        'oj': 'Indigenous American', 'oji': 'Indigenous American', 'cre': 'Indigenous American', 'cr': 'Indigenous American',
        'iku': 'Indigenous American', 'iu': 'Indigenous American', 'kal': 'Indigenous American', 'kl': 'Indigenous American',
        'nav': 'Indigenous American', 'nv': 'Indigenous American', 'grn': 'Indigenous American', 'gn': 'Indigenous American',
        'aym': 'Indigenous American', 'ay': 'Indigenous American', 'dak': 'Indigenous American', 'lkt': 'Indigenous American',
        'moh': 'Indigenous American', 'one': 'Indigenous American', 'cic': 'Indigenous American', 'mic': 'Indigenous American',
        'abe': 'Indigenous American', 'del': 'Indigenous American', 'pow': 'Indigenous American',
        'Choctaw': 'Indigenous American', 'Cherokee': 'Indigenous American', 'Muskogean': 'Indigenous American',
        'Iroquoian': 'Indigenous American', 'Algic': 'Indigenous American', 'Algonquian': 'Indigenous American',

        # Artificial / Constructed
        'art': 'Artificial Language', 'eo': 'Artificial Language', 'ia': 'Artificial Language',
        'vo': 'Artificial Language', 'io': 'Artificial Language', 'nov': 'Artificial Language',
        'Esperanto': 'Artificial Language', 'Interlingua': 'Artificial Language', 'Volapük': 'Artificial Language',

        # Generic Proto-Indo-European
        'ine-pro': 'Indo-European',
        'Proto-Indo-European': 'Indo-European',
    }

    ROMANCE_LANGS = {
        'fra', 'fr', 'fro', 'frm', 'lat', 'la', 'xno', 'nrf', 'pcd', 'wa', 'pro', 'oc',
        'cat', 'ca', 'ast', 'glg', 'gl', 'dlm', 'osp', 'opt', 'itc-pro', 'fro-nor',
        'itc-ola', 'roa-oit', 'la-lat', 'LL.', 'LL', 'VL.', 'VL', 'ML.', 'ML',
        'Latin', 'Late Latin', 'Vulgar Latin', 'Medieval Latin', 'French', 'Old French',
        'Middle French', 'Anglo-Norman', 'Norman', 'Picard', 'Walloon', 'Italian',
        'Spanish', 'Portuguese', 'Galician', 'Catalan', 'Occitan', 'Old Provençal',
        'Romanian', 'Asturian', 'Romansh', 'Franco-Provençal', 'Bourguignon'
    }

    INTERNAL_STAGES = {
        'eng': {'eng', 'en', 'enm', 'ang', 'ang-ws', 'ang-mer', 'ang-nor', 'ang-ang'},
        'en': {'eng', 'en', 'enm', 'ang', 'ang-ws', 'ang-mer', 'ang-nor', 'ang-ang'},
        'fra': {'fra', 'fr', 'frm', 'fro', 'xno', 'fro-nor', 'nrf', 'pcd', 'wa', 'pro', 'oc'},
        'fr': {'fra', 'fr', 'frm', 'fro', 'xno', 'fro-nor', 'nrf', 'pcd', 'wa', 'pro', 'oc'},
        'deu': {'deu', 'de', 'mhd', 'goh', 'osx', 'nds'},
        'de': {'deu', 'de', 'mhd', 'goh', 'osx', 'nds'},
        'spa': {'spa', 'es', 'osp'},
        'es': {'spa', 'es', 'osp'},
        'ita': {'ita', 'it', 'roa-oit', 'itc-ola'},
        'it': {'ita', 'it', 'roa-oit', 'itc-ola'},
        'por': {'por', 'pt', 'opt', 'roa-opt'},
        'pt': {'por', 'pt', 'opt', 'roa-opt'},
        'jpn': {'jpn', 'ja', 'ojp', 'jpx-pro'},
        'ja': {'jpn', 'ja', 'ojp', 'jpx-pro'},
    }

    LANG_NAME_TO_CODE = {
        'Old English': 'ang', 'Middle English': 'enm', 'Old French': 'fro', 'Middle French': 'frm', 'French': 'fra',
        'Latin': 'la', 'Late Latin': 'la', 'Vulgar Latin': 'la', 'Medieval Latin': 'la',
        'Ancient Greek': 'grc', 'Greek': 'grc', 'Frankish': 'frk', 'Old Frankish': 'frk',
        'Proto-Germanic': 'gem-pro', 'Proto-Indo-European': 'ine-pro', 'Arabic': 'ar',
        'Hebrew': 'he', 'Sanskrit': 'sa', 'Old Norse': 'non', 'German': 'deu',
        'Italian': 'ita', 'Spanish': 'spa', 'Portuguese': 'por', 'Dutch': 'nld',
        'Old Japanese': 'ojp', 'Proto-Japonic': 'jpx-pro', 'Middle Chinese': 'ltc', 'Old Chinese': 'och', 'Japanese': 'ja'
    }

    IRREGULAR_VERBS = {
        'knew': 'know', 'known': 'know', 'thought': 'think', 'saw': 'see', 'seen': 'see',
        'went': 'go', 'gone': 'go', 'came': 'come', 'bound': 'bind', 'pacing': 'pace',
        'seated': 'seat', 'striving': 'strive', 'clinched': 'clench', 'pent': 'pen',
        'ai': 'be', 'ain': 'be', "ain't": 'be', 'am': 'be', 'are': 'be', 'was': 'be', 'were': 'be', 'been': 'be',
        "n't": 'not', "’t": 'not',
        'had': 'have', 'has': 'have', 'did': 'do', 'does': 'do', 'done': 'do', 'said': 'say',
        'made': 'make', 'took': 'take', 'taken': 'take', 'found': 'find', 'gave': 'give', 'given': 'give',
        'told': 'tell', 'felt': 'feel', 'left': 'leave', 'kept': 'keep', 'held': 'hold', 'brought': 'bring',
        'began': 'begin', 'begun': 'begin', 'wrote': 'write', 'written': 'write', 'stood': 'stand',
        'heard': 'hear', 'let': 'let', 'meant': 'mean', 'met': 'meet', 'ran': 'run', 'paid': 'pay',
        'sat': 'sit', 'spoke': 'speak', 'spoken': 'speak', 'lain': 'lie', 'lay': 'lie', 'led': 'lead',
        'read': 'read', 'grew': 'grow', 'grown': 'grow', 'lost': 'lose', 'fell': 'fall', 'fallen': 'fall',
        'sent': 'send', 'built': 'build', 'understood': 'understand', 'drew': 'draw', 'drawn': 'draw',
        'broke': 'break', 'broken': 'break', 'spent': 'spend', 'cut': 'cut', 'rose': 'rise', 'risen': 'rise',
        'drove': 'drive', 'driven': 'drive', 'bought': 'buy', 'wore': 'wear', 'worn': 'wear', 'chose': 'choose', 'chosen': 'choose'
    }

    MANUAL_PROPER_NOUNS = {
        'manhattoes': 'alg',     # Munsee Delaware / Algic
        'corlears': 'nld',       # Dutch
        'coenties': 'nld',       # Dutch
        'whitehall': 'ang',      # Old English
        'cato': 'lat',           # Latin
        'ishmael': 'heb',        # Hebrew
        'sabbath': 'heb',        # Hebrew
        'english': 'ang',        # Old English
        'turnkey': 'ang',        # Old English
        'southcott': 'ang',      # Old English
        'van': 'nld',            # Dutch (Van Rensselaer)
    }

    SPACY_TO_WIKT_POS = {
        'DET': {'article', 'det', 'pron', 'adj'},
        'PRON': {'pron', 'det'},
        'ADP': {'prep', 'adv', 'particle', 'conj'},
        'CCONJ': {'conj', 'adv', 'prep'},
        'SCONJ': {'conj', 'adv', 'prep'},
        'AUX': {'verb', 'aux'},
        'VERB': {'verb'},
        'NOUN': {'noun'},
        'PROPN': {'name', 'proper noun', 'noun'},
        'ADJ': {'adj', 'verb', 'noun'},
        'ADV': {'adv', 'adj', 'prep', 'conj'},
        'PART': {'particle', 'adv', 'prep', 'verb'},
        'INTJ': {'intj', 'adv', 'particle'},
        'NUM': {'num', 'adj', 'noun', 'det'},
    }

    def __init__(self, text, lang='auto', conn=None, current=False, depth='medieval', grouping='subfamily', exclude_stopwords=False, progress_callback=None, show_progress=True):
        import re
        # Surround em-dashes, en-dashes, horizontal bars, and double-hyphens with spaces so SpaCy tokenizes words on either side
        self.text = re.sub(r'[ \t]*([—–―]+|--+)[ \t]*', r' \1 ', text) if isinstance(text, str) else text
        if not lang or lang == 'auto':
            lang = detect_language(self.text)
        self.lang = lang
        self.conn = conn
        self.c = self.conn.cursor()
        self.current = current
        self.exclude_stopwords = exclude_stopwords
        # Normalize depth aliases
        depth_aliases = {
            'shallow': 'modern',
            'medium': 'medieval',
            'medium2': 'medieval',
        }
        depth = depth_aliases.get(depth, depth)
        if current and depth == 'medieval':
            depth = 'modern'
        self.depth = depth
        # Normalize grouping aliases ('family' -> 'subfamily')
        grouping_aliases = {
            'family': 'subfamily',
            'subfamily': 'subfamily',
            'top': 'top',
            'language': 'language',
        }
        self.grouping = grouping_aliases.get(grouping, 'subfamily')
        self.progress_callback = progress_callback
        self.show_progress = show_progress
        self.language_counts = Counter()
        self.family_paths = []
        self.glottolog_cache = {}
        self.iso_to_glottocodes_list = {}
        self.pycountry_cache = {}
        self.doc = None
        self.etymologies = {}
        self.ultimate_etymologies = {}
        self.etymology_texts = {}
        self.etym_cache = {}
        self.etym_text_map = {}
        self._load_glottolog_cache()
        self._load_pycountry_cache()
        self._analyze()

    def _get_db_cache_key(self):
        try:
            self.c.execute("PRAGMA database_list")
            for row in self.c.fetchall():
                if row[1] == "main" and row[2]:
                    db_file = row[2]
                    try:
                        st_info = os.stat(db_file)
                        return (db_file, st_info.st_mtime_ns, st_info.st_size)
                    except OSError:
                        return (db_file, None, None)
        except sqlite3.Error:
            pass
        return None

    def _load_glottolog_cache(self):
        cache_key = self._get_db_cache_key()
        if cache_key is not None:
            cached = _METADATA_CACHE.get(("glottolog", cache_key))
            if cached is not None:
                self.glottolog_cache, self.iso_to_glottocodes_list = cached
                return

        glottolog_cache = {}
        iso_to_glottocodes_list = {}
        try:
            self.c.execute("SELECT id, name, family, iso639p3code, family_path, first_year, last_year FROM glottolog")
            rows = self.c.fetchall()
            has_years = True
        except sqlite3.OperationalError:
            self.c.execute("SELECT id, name, family, iso639p3code, family_path FROM glottolog")
            rows = self.c.fetchall()
            has_years = False

        for row in rows:
            glottocode_id = row[0]
            name = row[1]
            family_id = row[2]
            iso639p3code = row[3]
            family_path = row[4]
            first_year = row[5] if has_years else None
            last_year = row[6] if has_years else None

            glottolog_cache[glottocode_id] = {
                "name": name,
                "family_id": family_id,
                "iso639p3code": iso639p3code,
                "family_path": family_path,
                "first_year": first_year,
                "last_year": last_year,
            }

            if iso639p3code:
                if iso639p3code not in iso_to_glottocodes_list:
                    iso_to_glottocodes_list[iso639p3code] = []
                iso_to_glottocodes_list[iso639p3code].append(glottocode_id)

        self.glottolog_cache = glottolog_cache
        self.iso_to_glottocodes_list = iso_to_glottocodes_list
        if cache_key is not None:
            with _METADATA_LOCK:
                _METADATA_CACHE[("glottolog", cache_key)] = (glottolog_cache, iso_to_glottocodes_list)

    def get_language_years(self, lang_code):
        """
        Returns (first_year, last_year) in CE/BCE for a language code using Glottolog-CLDF
        documentation dates and standard ISO 639-3 historical period ranges.
        """
        if not lang_code:
            return None
        if lang_code in self.HISTORICAL_PERIODS:
            return self.HISTORICAL_PERIODS[lang_code]
        # Check Glottolog cache
        if lang_code in self.glottolog_cache:
            info = self.glottolog_cache[lang_code]
            if info.get("first_year") is not None or info.get("last_year") is not None:
                return (info.get("first_year"), info.get("last_year"))
        iso3 = lang_code
        if lang_code in self.pycountry_cache and self.pycountry_cache[lang_code].get("alpha_3"):
            iso3 = self.pycountry_cache[lang_code]["alpha_3"]
        if iso3 in self.HISTORICAL_PERIODS:
            return self.HISTORICAL_PERIODS[iso3]
        if iso3 in self.iso_to_glottocodes_list:
            for gc in self.iso_to_glottocodes_list[iso3]:
                info = self.glottolog_cache.get(gc, {})
                if info.get("first_year") is not None or info.get("last_year") is not None:
                    return (info.get("first_year"), info.get("last_year"))
        return None

    def format_language_years(self, lang_code):
        yrs = self.get_language_years(lang_code)
        if not yrs:
            return ""
        y1, y2 = yrs
        def fmt_y(y):
            if y is None:
                return "?"
            if y >= 2020:
                return "present"
            return f"{abs(y)} BCE" if y < 0 else f"{y} CE"
        if y1 is not None and y2 is not None:
            return f"ca. {fmt_y(y1)}–{fmt_y(y2)}"
        elif y2 is not None:
            return f"until {fmt_y(y2)}"
        elif y1 is not None:
            return f"from {fmt_y(y1)}"
        return ""

    def _load_pycountry_cache(self):
        cache_key = self._get_db_cache_key()
        if cache_key is not None:
            cached = _METADATA_CACHE.get(("pycountry", cache_key))
            if cached is not None:
                self.pycountry_cache = cached
                return

        pycountry_cache = {}
        self.c.execute("SELECT alpha_2, alpha_3, name FROM pycountry_languages")
        for row in self.c.fetchall():
            if row[0]:
                pycountry_cache[row[0]] = {"alpha_3": row[1], "name": row[2]}
            if row[1]:
                pycountry_cache[row[1]] = {"alpha_2": row[0], "name": row[2]}

        self.pycountry_cache = pycountry_cache
        if cache_key is not None:
            with _METADATA_LOCK:
                _METADATA_CACHE[("pycountry", cache_key)] = pycountry_cache

    def _get_language_name(self, iso_code):
        if not iso_code:
            return "Unclassified"
        custom_names = {
            'eng': 'English', 'en': 'English', 'enm': 'Middle English', 'ang': 'Old English',
            'fra': 'French', 'fr': 'French', 'fro': 'Old French', 'frm': 'Middle French', 'fr-lou': 'Louisiana French',
            'lat': 'Latin', 'la': 'Latin', 'LL.': 'Latin', 'LL': 'Latin', 'VL.': 'Latin', 'VL': 'Latin', 'ML.': 'Latin', 'ML': 'Latin',
            'NL.': 'Latin', 'NL': 'Latin', 'la-lat': 'Latin', 'la-med': 'Latin', 'la-vul': 'Latin', 'la-new': 'Latin', 'la-ecc': 'Latin', 'itc-ola': 'Latin',
            'deu': 'German', 'de': 'German', 'goh': 'Old High German', 'mhd': 'Middle High German', 'gmh': 'Middle High German',
            'nds': 'Low German', 'gml': 'Middle Low German', 'osx': 'Old Saxon', 'ofs': 'Old Frisian',
            'nld': 'Dutch', 'nl': 'Dutch', 'dum': 'Middle Dutch', 'odt': 'Old Dutch',
            'non': 'Old Norse', 'isl': 'Icelandic', 'is': 'Icelandic', 'fao': 'Faroese', 'fo': 'Faroese',
            'nor': 'Norwegian', 'no': 'Norwegian', 'nno': 'Norwegian Nynorsk', 'nob': 'Norwegian Bokmål',
            'swe': 'Swedish', 'sv': 'Swedish', 'dan': 'Danish', 'da': 'Danish',
            'ita': 'Italian', 'it': 'Italian', 'spa': 'Spanish', 'es': 'Spanish', 'por': 'Portuguese', 'pt': 'Portuguese',
            'ron': 'Romanian', 'ro': 'Romanian', 'ell': 'Greek', 'el': 'Greek', 'grc': 'Ancient Greek',
            'san': 'Sanskrit', 'sa': 'Sanskrit', 'hin': 'Hindi', 'hi': 'Hindi', 'urd': 'Urdu', 'ur': 'Urdu',
            'ine-pro': 'Proto-Indo-European', 'gem-pro': 'Proto-Germanic', 'itc-pro': 'Proto-Italic',
            'grk-pro': 'Proto-Hellenic', 'cel-pro': 'Proto-Celtic', 'sla-pro': 'Proto-Slavic',
            'sem-pro': 'Proto-Semitic', 'sit-pro': 'Proto-Sino-Tibetan', 'jpx-pro': 'Proto-Japonic',
            'cel-gau': 'Gaulish', 'xtg': 'Transalpine Gaulish', 'cel-bry-pro': 'Proto-Brythonic',
            'gmw-pro': 'Proto-West Germanic', 'gmq-pro': 'Proto-Norse', 'gme-pro': 'Proto-East Germanic',
            'gmq': 'North Germanic', 'gmw': 'West Germanic', 'gme': 'East Germanic', 'gem': 'Germanic',
            'gmq-osw': 'Old Swedish', 'gmq-oda': 'Old Danish',
            'roa': 'Romance', 'itc': 'Italic', 'cel': 'Celtic', 'sla': 'Slavic', 'bat': 'Baltic', 'bsl': 'Balto-Slavic',
            'grk': 'Hellenic', 'iir': 'Indo-Iranian', 'ira': 'Iranian', 'inc': 'Indo-Aryan', 'sem': 'Semitic', 'afa': 'Afroasiatic',
            'roa-opt': 'Old Portuguese', 'roa-ole': 'Old Leonese', 'roa-oit': 'Old Italian',
            'fro-nor': 'Old Norman', 'urj-fin-pro': 'Proto-Finnic', 'urj-pro': 'Proto-Uralic',
            'trk-pro': 'Proto-Turkic', 'poz-pro': 'Proto-Malayo-Polynesian', 'poz-pol-pro': 'Proto-Polynesian',
            'dra-pro': 'Proto-Dravidian', 'syd-pro': 'Proto-Samoyedic', 'iir-pro': 'Proto-Indo-Iranian',
            'ira-pro': 'Proto-Iranian', 'inc-pro': 'Proto-Indo-Aryan', 'phi-pro': 'Proto-Philippine',
            'xno': 'Anglo-Norman', 'nrf': 'Norman', 'pcd': 'Picard', 'wa': 'Walloon', 'pro': 'Old Provençal', 'oc': 'Occitan',
            'ang-ang': 'Old English', 'ang-ws': 'Old English', 'ang-mer': 'Old English', 'ang-nor': 'Old English',
            'alg': 'Algic', 'alg-pro': 'Proto-Algic', 'fa-cls': 'Classical Persian',
            'yi': 'Yiddish', 'yid': 'Yiddish', 'chr': 'Cherokee', 'cho': 'Choctaw', 'mus': 'Creek (Muscogee)',
            'iro': 'Iroquoian', 'nai-mus': 'Muskogean', 'unm': 'Unami', 'umu': 'Munsee',
            'frk': 'Frankish', 'tpw': 'Old Tupi', 'pt-BR': 'Brazilian Portuguese',
        }
        if iso_code in custom_names:
            return custom_names[iso_code]
        if iso_code in self.pycountry_cache:
            return self.pycountry_cache[iso_code]["name"]
        if iso_code in self.glottolog_cache and self.glottolog_cache[iso_code].get("name"):
            return self.glottolog_cache[iso_code]["name"]
        if iso_code in self.iso_to_glottocodes_list:
            gc = self.iso_to_glottocodes_list[iso_code][0]
            if gc in self.glottolog_cache and self.glottolog_cache[gc].get("name"):
                return self.glottolog_cache[gc]["name"]
        return iso_code

    KYUJITAI_MAP = {
        '歲': '歳', '戀': '恋', '體': '体', '國': '国', '聲': '声', '讀': '読',
        '廣': '広', '圖': '図', '變': '変', '畫': '画', '氣': '気', '學': '学',
        '寫': '写', '觀': '観', '萬': '万', '應': '応', '澤': '沢', '櫻': '桜',
        '神': '神', '福': '福', '黑': '黒', '莊': '荘', '晝': '昼', '髮': '髪',
        '舊': '旧', '聽': '聴', '盡': '尽', '祥': '祥', '羽': '羽'
    }

    def _get_derivational_fallbacks(self, word_key: str) -> list[str]:
        """
        Layer 3: Generates orthographic variants and derivational candidates
        when SpaCy lemma and Wiktionary cross-references do not yield an etymology tree.
        """
        candidates = []

        # 0. Japanese / CJK Kyūjitai & Decomposition
        if any('\u4e00' <= c <= '\u9fff' or '\u3040' <= c <= '\u30ff' for c in word_key):
            shinjitai = "".join(self.KYUJITAI_MAP.get(c, c) for c in word_key)
            if shinjitai != word_key:
                candidates.append(shinjitai)
            
            kanji_chars = [c for c in word_key if '\u4e00' <= c <= '\u9fff']
            if len(kanji_chars) > 1:
                candidates.extend(kanji_chars)

        # 1. Orthographic / Regional variants
        if word_key.endswith('our') and len(word_key) > 4:
            candidates.append(word_key[:-3] + 'or')
        elif word_key.endswith('or') and len(word_key) > 3:
            candidates.append(word_key[:-2] + 'our')
        if word_key.endswith('ise') and len(word_key) > 4:
            candidates.append(word_key[:-3] + 'ize')
        elif word_key.endswith('ize') and len(word_key) > 4:
            candidates.append(word_key[:-3] + 'ise')

        # Dotted / Title Abbreviations
        abbrev_map = {
            'mrs.': 'mistress', 'mrs': 'mistress',
            'mr.': 'mister', 'mr': 'mister',
            'st.': 'saint', 'st': 'saint',
            'dr.': 'doctor', 'dr': 'doctor'
        }
        if word_key in abbrev_map:
            candidates.append(abbrev_map[word_key])

        # 2. English Derivational Suffixes
        if word_key.endswith('selves') and len(word_key) > 6:
            candidates.extend([word_key[:-6] + 'self', 'self'])
        if word_key.endswith('ied') and len(word_key) > 4:
            candidates.extend([word_key[:-3] + 'ey', word_key[:-3] + 'y'])
        if word_key.endswith('houses') and len(word_key) > 6:
            candidates.append(word_key[:-1])
        if word_key.endswith('men') and len(word_key) > 4:
            candidates.extend([word_key[:-3] + 'man', word_key[:-3]])
        if word_key.endswith('ward') and len(word_key) > 5:
            candidates.append(word_key[:-4])
        if word_key.endswith('less') and len(word_key) > 5:
            candidates.append(word_key[:-4])
        if word_key.endswith('ance') and len(word_key) > 5:
            candidates.append(word_key[:-4])
        if word_key.endswith('ical') and len(word_key) > 5:
            candidates.append(word_key[:-4])
        if word_key.endswith('ing') and len(word_key) > 4:
            candidates.extend([word_key[:-3] + 'e', word_key[:-3]])
        if word_key.endswith('ed') and len(word_key) > 3:
            candidates.extend([word_key[:-2] + 'e', word_key[:-2], word_key[:-1]])
            if 'clinch' in word_key:
                candidates.append('clench')
        if word_key.endswith('est') and len(word_key) > 4:
            candidates.extend([word_key[:-3] + 'e', word_key[:-3]])
        if word_key.endswith('ers') and len(word_key) > 4:
            candidates.extend([word_key[:-1], word_key[:-3] + 'e', word_key[:-3]])
        if word_key.endswith('ly') and len(word_key) > 3:
            candidates.extend([word_key[:-2], 'e' + word_key[:-2]])
            if word_key.startswith('especial'):
                candidates.append('special')
        if word_key.endswith('y') and len(word_key) > 3:
            candidates.append(word_key[:-1])

        # 3. French Derivational & Participle Suffixes
        if word_key.endswith('ion') and len(word_key) > 5:
            candidates.append(word_key[:-3] + 'er')
        if word_key.endswith('ée') and len(word_key) > 4:
            candidates.extend([word_key[:-2] + 'er', word_key[:-2] + 'endre'])
        if word_key.endswith('é') and len(word_key) > 3:
            candidates.extend([word_key[:-1] + 'er', word_key[:-1] + 'ir'])
        if word_key.endswith('ais') and len(word_key) > 4:
            candidates.extend([word_key[:-3] + 'er', word_key[:-3] + 'ir', word_key[:-3] + 'rer', word_key[:-3] + 'rir'])
        if word_key.endswith('ante') and len(word_key) > 5:
            candidates.append(word_key[:-4] + 'er')
        if word_key.endswith('ant') and len(word_key) > 4:
            candidates.extend([word_key[:-3] + 'er', word_key[:-3] + 'dre'])
        if word_key.endswith('ue') and len(word_key) > 3:
            candidates.extend([word_key[:-2] + 'oir', word_key[:-2] + 'er', 'voir'])
        if word_key.endswith('ie') and len(word_key) > 3:
            candidates.extend([word_key[:-2] + 'ir', word_key[:-2] + 'ier'])
        if word_key.endswith('ches') and len(word_key) > 5:
            candidates.append('frais')
        if word_key.endswith('es') and len(word_key) > 3:
            candidates.extend([word_key[:-2], word_key[:-2] + 'er', word_key[:-1]])
        if word_key.endswith('e') and len(word_key) > 3:
            candidates.extend([word_key[:-1] + 'er', word_key[:-1], word_key[:-1] + 'es', word_key[:-1] + 'e'])
        if word_key.endswith('s') and not word_key.endswith('ss') and len(word_key) > 3:
            candidates.extend([word_key[:-1], word_key[:-1] + 'r'])

        return candidates

    def _fetch_word_etymologies(self, word, pos=None, depth=0):
        if depth > 4 or not word:
            return []
        
        word_key = word.lower()
        cache_key = (word_key, pos) if depth == 0 else word_key
        if depth == 0 and cache_key in self.etym_cache:
            return self.etym_cache[cache_key]

        if word_key in self.MANUAL_PROPER_NOUNS:
            res = [self.MANUAL_PROPER_NOUNS[word_key]]
            if depth == 0:
                self.etym_cache[cache_key] = res
            return res

        full_lang_name = self._get_language_name(self.lang)

        # Layer 1: Headword Case & Irregular Verb Variants
        case_variants = []
        if word_key in self.IRREGULAR_VERBS:
            case_variants.append(self.IRREGULAR_VERBS[word_key])
        if word not in case_variants:
            case_variants.append(word)
        if word == 'i' and pos == 'PRON':
            case_variants.insert(0, 'I')
        if word.title() not in case_variants:
            case_variants.append(word.title())
        if word.capitalize() not in case_variants:
            case_variants.append(word.capitalize())
        if word.lower() not in case_variants:
            case_variants.append(word.lower())

        target_langs = {self.lang, full_lang_name}
        if self.lang in ('eng', 'en'):
            target_langs.update(['en', 'eng', 'English'])
        elif self.lang in ('fra', 'fr'):
            target_langs.update(['fr', 'fra', 'French'])
        elif self.lang in ('deu', 'de'):
            target_langs.update(['de', 'deu', 'German'])
        elif self.lang in ('jpn', 'ja'):
            target_langs.update(['ja', 'jpn', 'Japanese'])

        lang_codes = [self.lang, full_lang_name]
        if self.lang in ('eng', 'en'):
            lang_codes.extend(['en', 'eng'])
        elif self.lang in ('jpn', 'ja'):
            lang_codes.extend(['ja', 'jpn', 'Japanese'])
        lang_codes = list(set(lang_codes))

        lang_placeholders = ' OR '.join(['w.lang = ?'] * len(lang_codes))
        sql = f"""
            SELECT w.word, s.etymology_chain, s.etymology_templates_json, s.etymology_text, w.lang, s.pos
            FROM words w
            JOIN senses s ON w.id = s.word_id
            WHERE w.word = ? AND ({lang_placeholders})
        """

        chains = []
        base_terms = []
        text_lang_mentions = []

        expected_wikt_pos = self.SPACY_TO_WIKT_POS.get(pos) if (pos and depth == 0) else None

        # Target language entries FIRST to prevent false homographs in foreign languages
        for wvar in case_variants:
            query_params = [wvar] + lang_codes
            self.c.execute(sql, query_params)
            cand_rows = self.c.fetchall()
            valid_cand_rows = [r for r in cand_rows if r[1] or r[2] or r[3]]
            if not valid_cand_rows:
                continue

            # Filter out character/symbol senses when the token is a real word
            if pos != 'SYM' and pos != 'X':
                non_char_rows = [r for r in valid_cand_rows if r[5] not in ('character', 'symbol', 'letter')]
                if non_char_rows:
                    valid_cand_rows = non_char_rows

            # Prefer POS-matching senses if available
            if expected_wikt_pos:
                pos_matched_rows = [r for r in valid_cand_rows if r[5] in expected_wikt_pos]
                if pos_matched_rows:
                    valid_cand_rows = pos_matched_rows

            # Layer 2: Wiktionary Cross-Reference & Template Parsing
            for r in valid_cand_rows:
                chain_str = r[1]
                tmpl_json = r[2]
                etym_txt = r[3]

                if etym_txt and cache_key not in self.etym_text_map:
                    self.etym_text_map[cache_key] = etym_txt
                if etym_txt and word_key not in self.etym_text_map:
                    self.etym_text_map[word_key] = etym_txt
                
                tmpl_chain_steps = []
                if tmpl_json:
                    try:
                        tmpls = json.loads(tmpl_json)
                        for t in tmpls:
                            name = t.get('name', '').rstrip('+')
                            args = t.get('args', {})
                            if name == 'etymon':
                                for k in ('1', '2', '3', '4', '5', 'lang', 'lang1', 'lang2'):
                                    val = args.get(k, '')
                                    if isinstance(val, str) and val:
                                        lcode = val.split(':')[0] if ':' in val else val
                                        if lcode and lcode not in target_langs and not lcode.startswith(':') and len(lcode) <= 7 and lcode.replace('-', '').isalnum():
                                            if lcode not in tmpl_chain_steps:
                                                tmpl_chain_steps.append(lcode)
                            elif any(rel == name for rel in ('inh', 'inherited', 'der', 'derived', 'bor', 'borrowed', 'lbor', 'obor', 'ubor')):
                                src_lang = args.get('2')
                                term = args.get('3')
                                if src_lang and src_lang not in target_langs and not src_lang.startswith(':') and ':' not in src_lang and '<' not in src_lang:
                                    # Stop adding speculative deeper non-Germanic/non-Romance derivations after Proto-Germanic (unless depth == 'deep')
                                    if self.depth != 'deep' and any(g in tmpl_chain_steps for g in ('gem-pro', 'gmw-pro', 'gmq-pro')) and src_lang not in ('gem-pro', 'gmw-pro', 'gmq-pro', 'ine-pro') and src_lang not in self.ROMANCE_LANGS:
                                        pass
                                    elif src_lang not in tmpl_chain_steps:
                                        tmpl_chain_steps.append(src_lang)
                                if term and isinstance(term, str) and not term.startswith('-') and not term.endswith('-') and term.lower() != word_key and len(term) > 1 and not term.startswith(':'):
                                    base_terms.append(term)
                                l1 = args.get('lang1') or args.get('lang2')
                                if l1 and l1 not in target_langs and not l1.startswith(':'):
                                    if l1 not in tmpl_chain_steps:
                                        tmpl_chain_steps.append(l1)
                            elif name in ('af', 'suf', 'prefix', 'compound', 'blend', 'affix', 'univerbation', 'deverbal', 'back-form', 'confix'):
                                for k in ('1', '2', '3', '4'):
                                    term = args.get(k)
                                    if term and isinstance(term, str) and not term.startswith('-') and not term.endswith('-') and term not in target_langs and len(term) > 1 and not term.startswith(':'):
                                        base_terms.append(term)
                                l1 = args.get('lang1') or args.get('lang2')
                                if l1 and l1 not in target_langs and not l1.startswith(':'):
                                    if l1 not in tmpl_chain_steps:
                                        tmpl_chain_steps.append(l1)
                    except Exception:
                        pass

                if tmpl_chain_steps:
                    joined_tmpl = ' > '.join(tmpl_chain_steps)
                    if joined_tmpl not in chains:
                        chains.append(joined_tmpl)
                elif chain_str:
                    parts = [p for p in chain_str.split(' > ') if p and p not in target_langs and not p.startswith(':') and ':' not in p and '<' not in p]
                    if parts:
                        joined_parts = ' > '.join(parts)
                        if joined_parts not in chains:
                            chains.append(joined_parts)

                if etym_txt:
                    import re
                    found_langs = re.findall(r'\b(Old English|Middle English|Proto-Germanic|Old Norse|Latin|Late Latin|Vulgar Latin|Medieval Latin|Old French|Middle French|French|Ancient Greek|Greek|Frankish|Old Frankish|Arabic|Hebrew|Sanskrit)\b', etym_txt)
                    for fl in found_langs:
                        if fl in self.LANG_NAME_TO_CODE:
                            text_lang_mentions.append(self.LANG_NAME_TO_CODE[fl])
                    
                    m = re.search(r'(?:from|see|Deverbal from|Past participle of|Back-formation from|reduced form of|contraction of)\s+([a-zA-Zà-ÿÀ-Ÿ-]+)', etym_txt, re.IGNORECASE)
                    if m:
                        bt = m.group(1).lower()
                        if bt != word_key and len(bt) > 2:
                            base_terms.append(bt)

            if chains or base_terms or text_lang_mentions:
                break

        cleaned_chains = []
        for c in chains:
            parts = c.split(' > ')
            while parts and parts[-1] in target_langs:
                parts.pop()
            if parts:
                cleaned = ' > '.join(parts)
                if cleaned not in cleaned_chains:
                    cleaned_chains.append(cleaned)

        res = []
        if cleaned_chains:
            res = cleaned_chains
            # If the word only resolved to Middle English ('enm') at depth 0 (e.g. a derived -ly/-ness/-ing/-ed word),
            # check base_terms and derivational fallbacks to see if its root stem traces deeper
            if depth == 0 and res == ['enm'] and self.depth != 'modern':
                deeper_chains = []
                for bt in base_terms:
                    if bt.lower() != word_key:
                        bt_chains = self._fetch_word_etymologies(bt, depth=depth+1)
                        if bt_chains and bt_chains != ['enm']:
                            deeper_chains = [f"enm > {c}" if not c.startswith('enm') else c for c in bt_chains]
                            break
                if not deeper_chains:
                    for cand in self._get_derivational_fallbacks(word_key):
                        if cand and cand.lower() != word_key and len(cand) >= 2:
                            cand_chains = self._fetch_word_etymologies(cand, depth=depth+1)
                            if cand_chains and cand_chains != ['enm']:
                                deeper_chains = [f"enm > {c}" if not c.startswith('enm') else c for c in cand_chains]
                                break
                if deeper_chains:
                    res = deeper_chains
        elif text_lang_mentions:
            res = [' > '.join(dict.fromkeys(text_lang_mentions))]
        elif base_terms:
            for bt in base_terms:
                if bt.lower() != word_key:
                    bt_chains = self._fetch_word_etymologies(bt, depth=depth+1)
                    if bt_chains:
                        res = bt_chains
                        break

        # Layer 3: Orthographic & Derivational Fallback Helper
        if not res:
            candidates = self._get_derivational_fallbacks(word_key)
            for cand in candidates:
                if cand and cand.lower() != word_key and len(cand) >= 1:
                    cand_chains = self._fetch_word_etymologies(cand, depth=depth+1)
                    if cand_chains:
                        res = cand_chains
                        break

        if depth == 0:
            self.etym_cache[cache_key] = res
        return res

    def _get_ultimate_etymology(self, chains):
        """
        Given a list of etymology chains, find the best one according to self.depth:
        - 'modern' (Late Medieval / Early Modern, ca. 1100–1500+ CE): stops at the first immediate parent stage
          (e.g. Middle English `enm`, ca. 1100–1500 CE), without tracing further to Old French or Old English.
        - 'medieval' (Early/High Medieval, ca. 450–1350 CE, default): stops at the Medieval horizon:
          Old English (`ang`, ca. 450–1100 CE) / Old Norse (`non`, ca. 800–1350 CE) without continuing into
          pre-medieval Proto-West Germanic (`gmw-pro`) or Proto-Germanic (`gem-pro`), and stops at Old French
          (`fro`, ca. 842–1400 CE) if French-mediated or Latin (`la`) if borrowed directly from Latin.
        - 'classical' (Classical Antiquity, ca. 500 BCE–500 CE): traces Old English back to Proto-Germanic (`gem-pro`,
          ca. 500 BCE) and Old French back to Classical Latin (`la`, ca. 100 BCE–100 CE), stopping before Proto-Indo-European.
        - 'deep' (Deep Prehistory / Proto-World, ca. 3500 BCE+): traces all the way to the deepest reconstructed ancestor
          (e.g. Proto-Indo-European `ine-pro`, Sanskrit, etc.).
        """
        if not chains:
            return None

        latin_subcodes = {'lat', 'LL.', 'LL', 'VL.', 'VL', 'ML.', 'ML', 'NL.', 'NL', 'la-lat', 'la-med', 'la-vul', 'la-new', 'la-ecc', 'itc-ola'}
        oe_subcodes = {'ang-ws', 'ang-ang', 'ang-mer', 'ang-nor'}

        if self.depth == 'modern':
            steps = [s for s in chains[0].split(' > ') if s]
            non_pie = [s for s in steps if s not in ('ine-pro', 'Proto-Indo-European')]
            if non_pie:
                first_step = non_pie[0]
                return 'la' if first_step in latin_subcodes else first_step
            return steps[0] if steps else None

        if self.depth == 'deep':
            steps = ['la' if s in latin_subcodes else ('ang' if s in oe_subcodes else s) for s in chains[0].split(' > ') if s]
            if len(steps) > 1 and steps[0] in ('ine-pro', 'Proto-Indo-European'):
                pie_lang = steps[0]
                rest = [s for s in steps[1:] if s not in ('ine-pro', 'Proto-Indo-European')]
                steps = rest + [pie_lang]
            return ' > '.join(steps) if steps else None

        ignore_langs = self.INTERNAL_STAGES.get(self.lang, {self.lang}) if not self.current else set()

        def process_chain(chain):
            raw_steps = [s for s in chain.split(' > ') if s]
            # Normalize Latin variety subcodes to 'la' and Old English dialect subcodes to 'ang'
            steps = []
            for s in raw_steps:
                if s in latin_subcodes or (s == 'itc-pro' and self.depth != 'deep'):
                    norm_s = 'la'
                elif s in oe_subcodes:
                    norm_s = 'ang'
                else:
                    norm_s = s
                if not steps or steps[-1] != norm_s:
                    steps.append(norm_s)

            # Remove PIE root tags anywhere in the chain for non-deep horizons
            non_pie = [s for s in steps if s not in ('ine-pro', 'Proto-Indo-European')]
            if non_pie:
                steps = non_pie

            if self.depth == 'medieval':
                # Strip pre-medieval proto-languages (gmw-pro, gem-pro, gmq-pro, itc-pro, etc.)
                pre_medieval_protos = self.PRE_MEDIEVAL_GERMANIC | {'itc-pro', 'cel-pro', 'grk-pro', 'sla-pro', 'ine-pro'}
                non_proto = [s for s in steps if s not in pre_medieval_protos]
                if non_proto:
                    steps = non_proto
                elif self.lang in ('eng', 'en') and any(s in self.PRE_MEDIEVAL_GERMANIC for s in steps):
                    steps = ['ang']
                # Also strip trailing generic branch codes (gem, gmq, gmw, gme) when preceded by a concrete medieval stage
                while len(steps) > 1 and steps[-1] in ('gem', 'gmq', 'gmw', 'gme', 'gmw-msc'):
                    steps.pop()
                steps = [s for s in steps if s != 'gmw-msc'] or ['ang']

                # Strip chronologically impossible post-1100 stages (like 'frm'/'fr') if they appear after Old English ('ang')
                if 'ang' in steps:
                    ang_idx = steps.index('ang')
                    steps = steps[:ang_idx + 1] + [s for s in steps[ang_idx + 1:] if s not in ('frm', 'fr', 'fra', 'enm', 'eng', 'en')]
                    if steps[-1] == 'ang':
                        return ' > '.join(steps), True

            # For English/non-Romance text, if the chain passes through a Romance language:
            if self.lang in ('eng', 'en') or self.lang not in ('fra', 'fr', 'spa', 'es', 'ita', 'it', 'por', 'pt', 'lat', 'la', 'ron', 'ro', 'cat', 'ca'):
                romance_indices = [idx for idx, lang in enumerate(steps) if lang in self.ROMANCE_LANGS and lang not in ignore_langs]
                if romance_indices:
                    if self.depth == 'medieval':
                        # Check if chain passes through French (fro, frm, fr, fra):
                        # At the Medieval horizon (ca. 450-1350 CE), trace French -> Middle French -> Old French ('fro')
                        french_stages = {'fro', 'frm', 'fr', 'fra', 'French', 'Middle French', 'Old French'}
                        fr_indices = [idx for idx, lang in enumerate(steps) if lang in french_stages]
                        if fr_indices:
                            if 'fro' in steps:
                                fro_idx = steps.index('fro')
                                return ' > '.join(steps[:fro_idx + 1]), True
                            else:
                                last_fr_idx = fr_indices[-1]
                                prefix = steps[:last_fr_idx + 1]
                                if prefix[-1] != 'fro':
                                    prefix.append('fro')
                                return ' > '.join(prefix), True
                        # Otherwise stop at the first medieval Romance stage (e.g. Anglo-Norman 'xno' or direct 'la' Latin)
                        return ' > '.join(steps[:romance_indices[0] + 1]), True
                    else:
                        # At Classical Antiquity ('classical'), trace French/Romance back to Latin ('la')
                        sub = steps[:romance_indices[-1] + 1]
                        if sub[-1] in ('fro', 'frm', 'fr', 'fra', 'xno', 'fro-nor'):
                            sub.append('la')
                        return ' > '.join(sub), True

            # At the Medieval horizon, if an English chain still ends at Middle English ('enm') or Modern English ('eng'/'en'),
            # trace it back to Old English ('ang')
            if self.depth == 'medieval' and self.lang in ('eng', 'en') and steps and steps[-1] in ('enm', 'eng', 'en'):
                steps.append('ang')
                return ' > '.join(steps), True

            # At the Classical horizon, if a Germanic chain ends at Old/Middle English or Old Norse or Proto-West Germanic,
            # trace it to Proto-Germanic ('gem-pro')
            if self.depth == 'classical' and steps and steps[-1] in ('ang', 'enm', 'non', 'gmw-pro', 'gmq-pro'):
                steps.append('gem-pro')
                return ' > '.join(steps), True

            has_external = any(lang not in ignore_langs for lang in steps)
            return ' > '.join(steps), has_external

        # Prioritize the first (primary) chain if it has a valid resolution (or is inherited Old/Middle English)
        primary_processed, primary_has_external = process_chain(chains[0])
        if primary_has_external:
            return primary_processed

        # If the primary chain is purely internal historical stages (e.g. enm > ang or ang),
        # keep it as inherited Germanic rather than falling through to an obscure homograph loanword!
        primary_steps = [s for s in chains[0].split(' > ') if s]
        if any(s in ('ang', 'enm', 'gmw-pro', 'gem-pro', 'goh', 'mhd', 'fro', 'frm', 'ojp') for s in primary_steps):
            return primary_processed

        # Otherwise check remaining chains
        for ch in chains[1:]:
            proc, has_ext = process_chain(ch)
            if has_ext:
                return proc

        return primary_processed

    def _resolve_branch_subfamily(self, chain_str, ultimate_lang):
        """
        Determines the Indo-European branch / subfamily for phylogenetic hierarchy even if
        ultimate_lang is 'ine-pro' (e.g. in 'deep' mode), by inspecting intermediate stages in chain_str.
        """
        subfam = self._get_subfamily(ultimate_lang)
        if subfam in ('Indo-European', 'Proto-Language') and chain_str and ' > ' in chain_str:
            steps = [s for s in chain_str.split(' > ') if s and s not in ('ine-pro', 'Proto-Indo-European')]
            for step in reversed(steps):
                cand_sf = self._get_subfamily(step)
                if cand_sf not in ('Indo-European', 'Proto-Language', 'Unclassified'):
                    return cand_sf
        return subfam

    def _analyze(self):
        full_lang_name = self._get_language_name(self.lang)
        if self.progress_callback:
            self.progress_callback(0, 100, f"Loading SpaCy model for {full_lang_name}...")
        elif self.show_progress:
            print(f"Loading SpaCy model for {full_lang_name}...")

        nlp = load_spacy_model(self.lang)

        if self.progress_callback:
            self.progress_callback(10, 100, "Parsing text with SpaCy...")
        elif self.show_progress:
            print("Parsing text with SpaCy...")

        self.doc = nlp(self.text)
        
        self.etymologies = {}
        self.ultimate_etymologies = {}

        tokens_to_process = [
            token for token in self.doc 
            if self.is_word_token(token)
        ]
        
        # Extract unique (word, pos) pairs for lemmas and raw words to resolve
        unique_words_set = set()
        for token in tokens_to_process:
            clean_lemma = token.lemma_.rstrip('.').lower()
            clean_text = token.text.rstrip('.').lower()
            unique_words_set.add((clean_lemma, token.pos_))
            unique_words_set.add((clean_text, token.pos_))
        unique_words_list = list(unique_words_set)
        total_unique = len(unique_words_list)

        resolved_unique = {}
        if self.show_progress and not self.progress_callback and total_unique > 0:
            with Progress() as progress:
                task = progress.add_task("[cyan]Analyzing unique word etymologies...", total=total_unique)
                for w, pos in unique_words_list:
                    chains = self._fetch_word_etymologies(w, pos=pos)

                    if chains:
                        ultimate_chain = self._get_ultimate_etymology(chains)
                        if ultimate_chain:
                            ultimate_lang = ultimate_chain.split(' > ')[-1]
                            family_path = self._get_family(ultimate_lang)
                            subfamily = self._get_subfamily(ultimate_lang)
                            branch_subfamily = self._resolve_branch_subfamily(ultimate_chain, ultimate_lang)
                            top_fam = self._get_top_family(ultimate_lang)
                            resolved_unique[(w, pos)] = {
                                'chain': ultimate_chain,
                                'ultimate_lang': ultimate_lang,
                                'path': family_path,
                                'subfamily': subfamily,
                                'branch_subfamily': branch_subfamily,
                                'top_family': top_fam,
                                'etymology_text': self.etym_text_map.get((w, pos)) or self.etym_text_map.get(w)
                            }
                    else:
                        logging.debug(f"Word '{w}' not found in database for language '{full_lang_name}'.")
                    progress.update(task, advance=1)
        else:
            for i, (w, pos) in enumerate(unique_words_list):
                if self.progress_callback and total_unique > 0:
                    pct = int(10 + (i / total_unique) * 85)
                    if i % max(1, total_unique // 50) == 0:
                        self.progress_callback(pct, 100, f"Analyzing etymologies ({i}/{total_unique} unique words)...")

                chains = self._fetch_word_etymologies(w, pos=pos)

                if chains:
                    ultimate_chain = self._get_ultimate_etymology(chains)
                    if ultimate_chain:
                        ultimate_lang = ultimate_chain.split(' > ')[-1]
                        family_path = self._get_family(ultimate_lang)
                        subfamily = self._get_subfamily(ultimate_lang)
                        branch_subfamily = self._resolve_branch_subfamily(ultimate_chain, ultimate_lang)
                        top_fam = self._get_top_family(ultimate_lang)
                        resolved_unique[(w, pos)] = {
                            'chain': ultimate_chain,
                            'ultimate_lang': ultimate_lang,
                            'path': family_path,
                            'subfamily': subfamily,
                            'branch_subfamily': branch_subfamily,
                            'top_family': top_fam,
                            'etymology_text': self.etym_text_map.get((w, pos)) or self.etym_text_map.get(w)
                        }
                else:
                    logging.debug(f"Word '{w}' not found in database for language '{full_lang_name}'.")

        # Map unique resolution results onto document tokens
        if self.progress_callback:
            self.progress_callback(95, 100, "Mapping etymologies to document tokens...")

        for token in tokens_to_process:
            clean_lemma = token.lemma_.rstrip('.').lower()
            clean_text = token.text.rstrip('.').lower()
            pos = token.pos_
            if (clean_lemma, pos) in resolved_unique and clean_lemma == clean_text:
                key_to_use = (clean_lemma, pos)
            elif (clean_lemma, pos) in resolved_unique and (clean_text, pos) not in resolved_unique:
                key_to_use = (clean_lemma, pos)
            elif (clean_text, pos) in resolved_unique:
                # Prefer clean_lemma unless clean_lemma is a non-dictionary stem like 'monie' from 'monied'
                key_to_use = (clean_lemma, pos) if ((clean_lemma, pos) in resolved_unique and not clean_text.endswith('ied')) else (clean_text, pos)
            else:
                key_to_use = (clean_lemma, pos)
            if key_to_use in resolved_unique:
                info = resolved_unique[key_to_use]
                self.ultimate_etymologies[token.i] = info['chain']
                self.etymology_texts[token.i] = info.get('etymology_text')
                self.language_counts.update([info['ultimate_lang']])
                token_info = dict(info)
                token_info['word'] = token.text
                token_info['lemma'] = clean_lemma
                token_info['is_stop'] = token.is_stop
                token_info['pos'] = token.pos_
                self.family_paths.append(token_info)

        if self.progress_callback:
            self.progress_callback(100, 100, "Analysis complete.")

    def get_annotated_doc(self):
        """
        Returns a SpaCy Doc object with etymological information in custom attributes.
        """
        for i, token in enumerate(self.doc):
            if i in self.ultimate_etymologies:
                token._.parent_languages = self.ultimate_etymologies[i]
                token._.etymology_text = self.etymology_texts.get(i)
        return self.doc

    def _get_top_family(self, lang_code):
        if not lang_code:
            return "Unclassified"
        
        subfam = self._get_subfamily(lang_code)
        phylum_map = {
            'Germanic': 'Indo-European',
            'Latinate': 'Indo-European',
            'Italic': 'Indo-European',
            'French': 'Indo-European',
            'Latin': 'Indo-European',
            'Other Romance': 'Indo-European',
            'Hellenic': 'Indo-European',
            'Celtic': 'Indo-European',
            'Balto-Slavic': 'Indo-European',
            'Indo-Aryan': 'Indo-European',
            'Iranian': 'Indo-European',
            'Indo-European': 'Indo-European',
            'Semitic': 'Afroasiatic',
            'Afroasiatic': 'Afroasiatic',
            'Sinitic': 'Sino-Tibetan',
            'Sino-Tibetan': 'Sino-Tibetan',
            'Japonic': 'Japonic',
            'Uralic': 'Uralic',
            'Turkic': 'Turkic',
            'Austronesian': 'Austronesian',
            'Dravidian': 'Dravidian',
            'Indigenous American': 'Indigenous American',
            'Artificial Language': 'Artificial Language'
        }
        if subfam in phylum_map:
            return phylum_map[subfam]

        fam = self._get_family(lang_code)
        if fam and fam[0] != "Unclassified":
            return fam[0]

        return subfam

    def _get_family(self, lang_code):
        # Handle proto-languages
        if lang_code and lang_code.endswith('-pro'):
            prefix = lang_code.split('-')[0]
            if prefix in ('gem', 'itc', 'grk', 'cel', 'sla', 'bat', 'ira', 'inc', 'ine'):
                return ["Indo-European"]
            return ["Proto-Language"]

        # 1. Resolve lang_code to a canonical glottocode
        canonical_glottocode = None
        if lang_code in self.glottolog_cache:
            canonical_glottocode = lang_code
        else:
            resolved_iso639_3_code = None
            if lang_code in self.pycountry_cache:
                if "alpha_3" in self.pycountry_cache[lang_code]:
                    resolved_iso639_3_code = self.pycountry_cache[lang_code]["alpha_3"]
                else:
                    resolved_iso639_3_code = lang_code
            elif lang_code and len(lang_code) == 3:
                resolved_iso639_3_code = lang_code

            if resolved_iso639_3_code and resolved_iso639_3_code in self.iso_to_glottocodes_list:
                canonical_glottocode = self.iso_to_glottocodes_list[resolved_iso639_3_code][0]
        
        # 2. Get the family path from glottolog
        if canonical_glottocode and canonical_glottocode in self.glottolog_cache:
            family_path_str = self.glottolog_cache[canonical_glottocode].get("family_path")
            if family_path_str:
                path = family_path_str.split(' > ')
                from itertools import groupby
                return [k for k, g in groupby(path)]

        # 3. Fallback to manual mapping
        if lang_code in self.MANUAL_SUBFAMILY_MAP:
            return [self.MANUAL_SUBFAMILY_MAP[lang_code]]
        
        resolved_iso639_3_code = None
        if lang_code in self.pycountry_cache:
            if "alpha_3" in self.pycountry_cache[lang_code]:
                resolved_iso639_3_code = self.pycountry_cache[lang_code]["alpha_3"]
            else:
                resolved_iso639_3_code = lang_code
        elif lang_code and len(lang_code) == 3:
            resolved_iso639_3_code = lang_code
            
        if resolved_iso639_3_code in self.MANUAL_SUBFAMILY_MAP:
             return [self.MANUAL_SUBFAMILY_MAP[resolved_iso639_3_code]]

        logging.debug(f"Language code '{lang_code}' could not be resolved to a family.")
        return ["Unclassified"]

    def _get_subfamily(self, lang_code):
        if not lang_code:
            return "Unclassified"

        if lang_code in self.MANUAL_SUBFAMILY_MAP:
            return self.MANUAL_SUBFAMILY_MAP[lang_code]

        # Handle proto-languages
        if lang_code.endswith('-pro'):
            prefix = lang_code.split('-')[0]
            proto_map = {
                'gem': 'Germanic',
                'itc': 'Latinate',
                'grk': 'Hellenic',
                'cel': 'Celtic',
                'sla': 'Balto-Slavic',
                'bat': 'Balto-Slavic',
                'sem': 'Semitic',
                'sit': 'Sino-Tibetan',
                'ine': 'Indo-European',
                'ira': 'Iranian',
                'inc': 'Indo-Aryan',
                'trk': 'Turkic',
                'urj': 'Uralic',
                'ura': 'Uralic',
                'map': 'Austronesian',
                'jpx': 'Japonic',
                'dra': 'Dravidian',
            }
            return proto_map.get(prefix, "Proto-Language")

        family_path = self._get_family(lang_code)
        
        subfamily_keywords = [
            ("Italic", "Latinate"),
            ("Latin", "Latinate"),
            ("Romance", "Latinate"),
            ("Germanic", "Germanic"),
            ("Graeco-Phrygian", "Hellenic"),
            ("Greek", "Hellenic"),
            ("Hellenic", "Hellenic"),
            ("Celtic", "Celtic"),
            ("Balto-Slavic", "Balto-Slavic"),
            ("Slavic", "Balto-Slavic"),
            ("Baltic", "Balto-Slavic"),
            ("Indo-Aryan", "Indo-Aryan"),
            ("Iranian", "Iranian"),
            ("Indo-Iranian", "Indo-Iranian"),
            ("Semitic", "Semitic"),
            ("Sinitic", "Sinitic"),
            ("Japonic", "Japonic"),
            ("Uralic", "Uralic"),
            ("Turkic", "Turkic"),
            ("Austronesian", "Austronesian"),
            ("Dravidian", "Dravidian"),
            ("Afroasiatic", "Afroasiatic"),
            ("Algic", "Indigenous American"),
            ("Algonquian", "Indigenous American"),
            ("Iroquoian", "Indigenous American"),
            ("Muskogean", "Indigenous American"),
            ("Siouan", "Indigenous American"),
            ("Uto-Aztecan", "Indigenous American"),
            ("Mayan", "Indigenous American"),
            ("Quechuan", "Indigenous American"),
            ("Aymaran", "Indigenous American"),
            ("Tupian", "Indigenous American"),
            ("Eskimo-Aleut", "Indigenous American"),
            ("Athabaskan", "Indigenous American"),
            ("Na-Dene", "Indigenous American"),
            ("Salishan", "Indigenous American"),
            ("Wakashan", "Indigenous American"),
            ("Caddoan", "Indigenous American"),
            ("Kiowa-Tanoan", "Indigenous American"),
            ("Otomanguean", "Indigenous American"),
            ("Mixe-Zoque", "Indigenous American"),
            ("Totonacan", "Indigenous American"),
            ("Chibchan", "Indigenous American"),
            ("Cariban", "Indigenous American"),
            ("Arawakan", "Indigenous American"),
            ("Maipurean", "Indigenous American"),
            ("Tucanoan", "Indigenous American"),
            ("Pano-Tacanan", "Indigenous American"),
            ("Araucanian", "Indigenous American"),
        ]

        for item in family_path:
            for kw, subfam in subfamily_keywords:
                if kw.lower() in item.lower():
                    return subfam

        if family_path and family_path[0] != "Unclassified":
            return family_path[0]

        return "Unclassified"

    def get_family_stats(self):
        """
        Returns a DataFrame of language family and subfamily information for the analyzed text.
        """
        if not self.family_paths:
            return pd.DataFrame()
        
        rows = []
        max_len = max(len(fp['path']) for fp in self.family_paths) if self.family_paths else 0
        for fp in self.family_paths:
            path_list = fp['path']
            row_dict = {
                'subfamily': fp.get('branch_subfamily', fp['subfamily']),
                'top_family': fp['top_family'],
                'ultimate_lang': fp['ultimate_lang'],
                'word': fp.get('word', ''),
                'lemma': fp.get('lemma', ''),
            }
            for i in range(max_len):
                row_dict[f'level_{i}'] = path_list[i] if i < len(path_list) else None
            rows.append(row_dict)
            
        df = pd.DataFrame(rows)
        return df

    def get_language_word_clouds(self, exclude_stopwords=None, max_words=32):
        """
        Builds frequency-scaled word cloud HTML snippets and hover summaries for each
        Origin Language node in the Phylogenetic Hierarchy treemap.
        Returns a dict keyed by Origin Language name -> {'cloud_html': str, 'hover_summary': str, 'count': int, 'pct': float}.
        """
        import math
        import html as html_lib
        if not self.family_paths:
            return {}
        if exclude_stopwords is None:
            exclude_stopwords = self.exclude_stopwords

        total_tokens = len(self.family_paths)
        lang_word_counts = {}
        lang_total_counts = Counter()

        for fp in self.family_paths:
            orig_lang = self._get_language_name(fp.get('ultimate_lang'))
            lang_total_counts[orig_lang] += 1
            if exclude_stopwords and fp.get('is_stop'):
                continue
            raw_w = fp.get('word', '')
            if not raw_w:
                continue
            norm_w = raw_w if fp.get('pos') == 'PROPN' else raw_w.lower()
            if orig_lang not in lang_word_counts:
                lang_word_counts[orig_lang] = Counter()
            lang_word_counts[orig_lang][norm_w] += 1

        result = {}
        for orig_lang, total_cnt in lang_total_counts.items():
            w_counter = lang_word_counts.get(orig_lang, Counter())
            pct = (total_cnt / total_tokens) * 100.0 if total_tokens else 0.0
            all_top = w_counter.most_common(max_words)
            if not all_top:
                result[orig_lang] = {
                    'cloud_html': '',
                    'hover_summary': 'No words',
                    'count': total_cnt,
                    'pct': pct,
                }
                continue

            hover_summary = ", ".join(f"{html_lib.escape(w)} ({c})" for w, c in all_top[:15])

            # Adapt word count and line width to tile share so boxes never overflow or shrink text to illegibility
            if pct >= 30.0:
                box_max_words = min(max_words, 26)
                base_line_chars = 30
                min_font, max_font = 13, 28
            elif pct >= 8.0:
                box_max_words = min(max_words, 18)
                base_line_chars = 24
                min_font, max_font = 12, 24
            elif pct >= 2.0:
                box_max_words = min(max_words, 11)
                base_line_chars = 18
                min_font, max_font = 12, 21
            else:
                box_max_words = min(max_words, 6)
                base_line_chars = 14
                min_font, max_font = 11, 17

            top_items = all_top[:box_max_words]
            max_c = top_items[0][1]
            min_c = top_items[-1][1]

            # Build styled word spans first (sorted descending by frequency)
            styled_items = []
            for w, c in top_items:
                if max_c > min_c:
                    ratio = (math.sqrt(c) - math.sqrt(min_c)) / (math.sqrt(max_c) - math.sqrt(min_c))
                else:
                    ratio = 0.55
                font_px = int(round(min_font + ratio * (max_font - min_font)))
                esc_w = html_lib.escape(w)
                if ratio >= 0.48:
                    span = f'<span style="font-size:{font_px}px"><b>{esc_w}</b></span>'
                else:
                    span = f'<span style="font-size:{font_px}px">{esc_w}</span>'
                styled_items.append((w, span))

            # Group into lines, placing highest-frequency words on the widest middle lines
            # and arranging within each line so the most prominent word sits in the horizontal center
            raw_lines = []
            cur_line = []
            cur_chars = 0
            for idx, (w, span) in enumerate(styled_items):
                # Middle lines (containing the largest words) get full width; outer lines are slightly narrower for oval shape
                line_limit = base_line_chars if len(raw_lines) < 2 else int(base_line_chars * 0.85)
                if len(cur_line) % 2 == 0:
                    cur_line.append(span)
                else:
                    cur_line.insert(0, span)
                cur_chars += len(w) + 2
                if cur_chars >= line_limit:
                    raw_lines.append(" &nbsp; ".join(cur_line))
                    cur_line = []
                    cur_chars = 0
            if cur_line:
                raw_lines.append(" &nbsp; ".join(cur_line))

            # Interleave lines so the first (largest-word) lines sit vertically in the middle of the cloud
            centered_lines = []
            for idx, ln in enumerate(raw_lines):
                if idx % 2 == 0:
                    centered_lines.append(ln)
                else:
                    centered_lines.insert(0, ln)

            result[orig_lang] = {
                'cloud_html': "<br>".join(centered_lines),
                'hover_summary': hover_summary,
                'count': total_cnt,
                'pct': pct,
            }
        return result

    def get_subfamily_counts(self):
        """
        Returns a dictionary of subfamilies (Germanic, Latinate, etc.) and their percentage of the text.
        """
        if not self.family_paths:
            return {}
        subfams = [fp['subfamily'] for fp in self.family_paths]
        return pd.Series(subfams).value_counts(normalize=True).mul(100).to_dict()

    def get_top_family_counts(self):
        """
        Returns a dictionary of top-level language families (Indo-European, Afroasiatic, etc.) and their percentage.
        """
        if not self.family_paths:
            return {}
        top_fams = [fp['top_family'] for fp in self.family_paths]
        return pd.Series(top_fams).value_counts(normalize=True).mul(100).to_dict()

    def get_language_counts_pct(self):
        """
        Returns a dictionary of specific origin language names and their percentage.
        """
        if not self.family_paths:
            return {}
        langs = [self._get_language_name(fp['ultimate_lang']) for fp in self.family_paths]
        return pd.Series(langs).value_counts(normalize=True).mul(100).to_dict()

    def get_counts_by_grouping(self, grouping=None, collapse_threshold=0.0):
        """
        Returns percentage counts according to the requested taxonomic grouping level:
        - 'language': individual origin languages (e.g. Old English, Old Norse, Old French, Latin)
        - 'top': higher-level language families (e.g. Indo-European, Afroasiatic, Sino-Tibetan)
        - 'subfamily' / 'family' (default): language branches/families (e.g. Germanic, Latinate, Hellenic)
        If collapse_threshold > 0, categories with percentage < collapse_threshold are grouped into 'Other'.
        """
        grp = grouping or self.grouping
        if grp == 'language':
            counts = self.get_language_counts_pct()
        elif grp == 'top':
            counts = self.get_top_family_counts()
        else:
            counts = self.get_subfamily_counts()
        if collapse_threshold and collapse_threshold > 0:
            return self.collapse_small_categories(counts, min_pct=collapse_threshold)
        return counts

    def get_granular_stats_df(self):
        """
        Returns a DataFrame summarizing (Top Family, Macro Subfamily, Origin Language) with Count and Percentage.
        """
        if not self.family_paths:
            return pd.DataFrame(columns=['Top Family', 'Macro Subfamily', 'Origin Language', 'Count', 'Percentage'])
        total = len(self.family_paths)
        rows = []
        for fp in self.family_paths:
            rows.append({
                'Top Family': fp.get('top_family', 'Unclassified'),
                'Macro Subfamily': fp.get('subfamily', 'Unclassified'),
                'Origin Language': self._get_language_name(fp.get('ultimate_lang')),
            })
        df = pd.DataFrame(rows)
        grouped = df.groupby(['Top Family', 'Macro Subfamily', 'Origin Language']).size().reset_index(name='Count')
        grouped['Percentage'] = (grouped['Count'] / total) * 100.0
        grouped = grouped.sort_values(by='Count', ascending=False).reset_index(drop=True)
        return grouped

    def is_word_token(self, token):
        if self.exclude_stopwords and token.is_stop:
            return False
        return not token.is_punct and not token.is_space and (
            token.is_alpha or (len(token.text) > 1 and token.text.rstrip('.').isalpha()) or any('\u4e00' <= c <= '\u9fff' or '\u3040' <= c <= '\u30ff' for c in token.text)
        )

    def render_token_card_html(self, token, extra_label=None, catalog=None):
        """
        Renders a single SpaCy token (or word entry) as an interactive HTML <details> card.
        When `catalog` (dict mapping entry_key -> (eid, entry_dict)) is supplied, the
        heavy <div class="etym-body"> is deduplicated into a single JSON table and
        lazily hydrated in JS on click, cutting HTML size by ~10-15x.
        """
        import html as html_lib
        text = token.text
        chain_raw = self.ultimate_etymologies.get(token.i)
        etym_text = self.etymology_texts.get(token.i)

        if chain_raw:
            ultimate_lang = chain_raw.split(' > ')[-1]
            origin_lang_name = self._get_language_name(ultimate_lang)
            subfamily = self._get_subfamily(ultimate_lang)
            top_fam = self._get_top_family(ultimate_lang)

            if self.grouping == 'language':
                primary_label = origin_lang_name
            elif self.grouping == 'top':
                primary_label = top_fam
            else:
                primary_label = subfamily

            bg_color = self.get_category_color(primary_label, fallback_subfamily=subfamily)
            raw_names = [self._get_language_name(code) for code in chain_raw.split(' > ') if code]
            dedup_names = []
            for name in raw_names:
                if not dedup_names or dedup_names[-1] != name:
                    if dedup_names and name in dedup_names[-1]:
                        dedup_names[-1] = name
                    else:
                        dedup_names.append(name)
            readable_chain = " → ".join(dedup_names)

            badge_text = f"{primary_label}" if not extra_label else f"{primary_label} ({extra_label})"
            yrs_str = self.format_language_years(ultimate_lang)
            origin_with_years = f"{origin_lang_name} ({yrs_str})" if yrs_str else origin_lang_name
            tooltip = f"{primary_label} — {origin_with_years} [{readable_chain}]"

            if catalog is not None:
                cat_key = (
                    token.lemma_,
                    token.pos_,
                    subfamily,
                    top_fam,
                    origin_with_years,
                    ultimate_lang,
                    readable_chain,
                    etym_text or "",
                    bg_color,
                )
                entry = catalog.get(cat_key)
                if entry is None:
                    eid = len(catalog)
                    catalog[cat_key] = (
                        eid,
                        {
                            "l": token.lemma_,
                            "p": token.pos_,
                            "sf": subfamily,
                            "tf": top_fam,
                            "oy": origin_with_years,
                            "ul": ultimate_lang,
                            "ch": readable_chain,
                            "et": etym_text or f"Origin: {origin_lang_name} ({subfamily})",
                            "c": bg_color,
                        },
                    )
                else:
                    eid = entry[0]
                return (
                    f'<details class="etym-details" style="--etym-color:{bg_color};border-color:{bg_color};" '
                    f'data-eid="{eid}" data-w="{html_lib.escape(text, quote=True)}" '
                    f'data-subfamily="{html_lib.escape(subfamily)}" data-top-family="{html_lib.escape(top_fam)}" '
                    f'data-origin-lang="{html_lib.escape(origin_lang_name)}" data-chain="{html_lib.escape(chain_raw)}">'
                    f'<summary class="etym-summary" title="{html_lib.escape(tooltip)}">'
                    f'<span class="etym-word"><strong>{html_lib.escape(text)}</strong></span>'
                    f'<span class="etym-badge" style="background-color:{bg_color};">{html_lib.escape(badge_text)}</span>'
                    f'</summary></details>'
                )

            if etym_text:
                clean_etym = html_lib.escape(etym_text).replace('\n', '<br>')
                etym_explanation_html = f"<div><em>{clean_etym}</em></div>"
            else:
                etym_explanation_html = f"<div><em>Origin: {origin_lang_name} ({subfamily})</em></div>"

            return (
                f'<details class="etym-details" style="--etym-color: {bg_color}; border-color: {bg_color};" '
                f'data-subfamily="{html_lib.escape(subfamily)}" data-top-family="{html_lib.escape(top_fam)}" '
                f'data-origin-lang="{html_lib.escape(origin_lang_name)}" '
                f'data-chain="{html_lib.escape(chain_raw)}">'
                f'<summary class="etym-summary" title="{html_lib.escape(tooltip)}"><span class="etym-word"><strong>{html_lib.escape(text)}</strong></span>'
                f'<span class="etym-badge" style="background-color: {bg_color};">{html_lib.escape(badge_text)}</span></summary>'
                f'<div class="etym-body" style="border-left: 4px solid {bg_color};">'
                f'<div><strong>Word:</strong> {html_lib.escape(text)} (Lemma: <code>{html_lib.escape(token.lemma_)}</code>, POS: <code>{html_lib.escape(token.pos_)}</code>)</div>'
                f'<div><strong>Macro Subfamily:</strong> {html_lib.escape(subfamily)} &nbsp;|&nbsp; <strong>Top Family:</strong> {html_lib.escape(top_fam)}</div>'
                f'<div><strong>Origin Language:</strong> {html_lib.escape(origin_with_years)} (<code>{html_lib.escape(ultimate_lang)}</code>)</div>'
                f'<div><strong>Derivation Chain:</strong> {html_lib.escape(readable_chain)}</div>'
                f'<div style="margin-top: 6px; border-top: 1px solid #dee2e6; padding-top: 6px;">'
                f'<strong>Full Lineage &amp; Explanation:</strong><br>{etym_explanation_html}</div></div></details>'
            )
        elif self.is_word_token(token):
            bg_color = self.FAMILY_COLORS.get("Unclassified", "#9ca3af")
            badge_text = "Unclassified" if not extra_label else f"Unclassified ({extra_label})"
            tooltip = "Unclassified (no etymological chain found in database)"
            if catalog is not None:
                cat_key = ("__unclassified__", token.lemma_, token.pos_, bg_color)
                entry = catalog.get(cat_key)
                if entry is None:
                    eid = len(catalog)
                    catalog[cat_key] = (eid, {"u": 1, "l": token.lemma_, "p": token.pos_, "c": bg_color})
                else:
                    eid = entry[0]
                return (
                    f'<details class="etym-details" style="--etym-color:{bg_color};border-color:{bg_color};" '
                    f'data-eid="{eid}" data-w="{html_lib.escape(text, quote=True)}" '
                    f'data-subfamily="Unclassified" data-top-family="Unclassified" data-origin-lang="Unclassified">'
                    f'<summary class="etym-summary" title="{html_lib.escape(tooltip)}">'
                    f'<span class="etym-word"><strong>{html_lib.escape(text)}</strong></span>'
                    f'<span class="etym-badge" style="background-color:{bg_color};">{html_lib.escape(badge_text)}</span>'
                    f'</summary></details>'
                )
            return (
                f'<details class="etym-details" style="--etym-color: {bg_color}; border-color: {bg_color};" '
                f'data-subfamily="Unclassified" data-top-family="Unclassified" data-origin-lang="Unclassified">'
                f'<summary class="etym-summary" title="{html_lib.escape(tooltip)}"><span class="etym-word"><strong>{html_lib.escape(text)}</strong></span>'
                f'<span class="etym-badge" style="background-color: {bg_color};">{html_lib.escape(badge_text)}</span></summary>'
                f'<div class="etym-body" style="border-left: 4px solid {bg_color};">'
                f'<div><strong>Word:</strong> {html_lib.escape(text)} (Lemma: <code>{html_lib.escape(token.lemma_)}</code>, POS: <code>{html_lib.escape(token.pos_)}</code>)</div>'
                f'<div><strong>Status:</strong> Unclassified (no etymological chain found in database)</div>'
                f'</div></details>'
            )
        else:
            return f'<span>{html_lib.escape(text)}</span>'

    @classmethod
    def set_html_view_mode(cls, html_doc, verbose=False, show_toolbar=False):
        """
        Fast zero-recompute view-mode switch on a single cached annotated HTML document.
        """
        if not html_doc:
            return html_doc
        out = html_doc
        if verbose:
            out = out.replace('<body class="clean-reading-view">', '<body class="">', 1)
            out = out.replace('id="verboseViewToggle" ', 'id="verboseViewToggle" checked ', 1)
        else:
            out = out.replace('<body class="">', '<body class="clean-reading-view">', 1)
        if not show_toolbar:
            out = out.replace('class="etym-switch-label"', 'class="etym-switch-label" style="display:none;"', 1)
        return out

    @classmethod
    def wrap_annotated_html_document(cls, body_html, title="Annotated Text", default_clean_view=True, show_toolbar=True, show_legend=None, legend_items_list=None, catalog_list=None):
        import html as html_lib
        if show_legend is None:
            show_legend = True
        body_class = "clean-reading-view" if default_clean_view else ""
        verbose_checked = "" if default_clean_view else "checked"
        toolbar_html = ""
        if show_toolbar or show_legend:
            if legend_items_list is None:
                legend_items_list = [
                    ("Germanic", cls.FAMILY_COLORS["Germanic"]),
                    ("Latinate / Romance", cls.FAMILY_COLORS["Latinate"]),
                    ("Hellenic", cls.FAMILY_COLORS["Hellenic"]),
                    ("Celtic", cls.FAMILY_COLORS["Celtic"]),
                    ("Semitic", cls.FAMILY_COLORS["Semitic"]),
                    ("Unclassified", cls.FAMILY_COLORS["Unclassified"]),
                ]
            legend_spans = [
                f'<span class="legend-item"><span class="legend-dot" style="background:{col};"></span>{html_lib.escape(label)}</span>'
                for label, col in legend_items_list
            ]
            legend_html = f'<div class="etym-legend"><strong>Color Key:</strong> {"".join(legend_spans)}</div>' if show_legend else ""
            toggle_html = ""
            if show_toolbar:
                toggle_html = f"""
  <label class="etym-switch-label" title="When off (default), shows the Clean Reading View with color-coded words and hover tooltips. Turn on to show explicit language/family badges next to every word.">
    <input type="checkbox" id="verboseViewToggle" {verbose_checked} onchange="document.body.classList.toggle('clean-reading-view', !this.checked)">
    <span class="etym-switch-slider"></span>
    <span><strong>Annotation Display: Verbose</strong></span>
  </label>"""
            toolbar_html = f"""
<div class="etym-toolbar">{toggle_html}
  {legend_html}
</div>"""

        hydration_script = ""
        if catalog_list is not None:
            catalog_json = json.dumps(catalog_list, separators=(",", ":")).replace("</", "<\\/")
            hydration_script = f"""
<script id="etym-catalog" type="application/json">{catalog_json}</script>
<script>
(function(){{
  var cat = JSON.parse(document.getElementById('etym-catalog').textContent);
  function esc(s){{ return String(s||'').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;'); }}
  document.addEventListener('toggle', function(e){{
    var el = e.target;
    if (!el || !el.open || !el.classList || !el.classList.contains('etym-details')) return;
    if (el.dataset.hydrated) return;
    var eid = el.dataset.eid;
    if (eid === undefined) return;
    var d = cat[Number(eid)];
    if (!d) return;
    var w = el.dataset.w || '';
    var div = document.createElement('div');
    div.className = 'etym-body';
    div.style.borderLeft = '4px solid ' + (d.c || '#9ca3af');
    if (d.u) {{
      div.innerHTML = '<div><strong>Word:</strong> ' + esc(w) + ' (Lemma: <code>' + esc(d.l) + '</code>, POS: <code>' + esc(d.p) + '</code>)</div>'
        + '<div><strong>Status:</strong> Unclassified (no etymological chain found in database)</div>';
    }} else {{
      div.innerHTML = '<div><strong>Word:</strong> ' + esc(w) + ' (Lemma: <code>' + esc(d.l) + '</code>, POS: <code>' + esc(d.p) + '</code>)</div>'
        + '<div><strong>Macro Subfamily:</strong> ' + esc(d.sf) + ' &nbsp;|&nbsp; <strong>Top Family:</strong> ' + esc(d.tf) + '</div>'
        + '<div><strong>Origin Language:</strong> ' + esc(d.oy) + ' (<code>' + esc(d.ul) + '</code>)</div>'
        + '<div><strong>Derivation Chain:</strong> ' + esc(d.ch) + '</div>'
        + '<div style="margin-top:6px;border-top:1px solid #dee2e6;padding-top:6px;"><strong>Full Lineage &amp; Explanation:</strong><br><div><em>'
        + esc(d.et).replace(/\\n/g, '<br>') + '</em></div></div>';
    }}
    el.appendChild(div);
    el.dataset.hydrated = '1';
  }}, true);
}})();
</script>"""

        return f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<title>{html_lib.escape(title)}</title>
<style>
body {{ font-family: system-ui, -apple-system, sans-serif; line-height: 2.3; font-size: 1.04em; color: #212529; background: transparent; margin: 0; padding: 10px; }}
.etym-toolbar {{ position: sticky; top: 0; z-index: 20; background: rgba(255, 255, 255, 0.96); backdrop-filter: blur(4px); border-bottom: 1px solid #e5e7eb; padding: 8px 12px; margin: -10px -10px 12px -10px; display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 10px; font-size: 0.88em; }}
.etym-switch-label {{ cursor: pointer; display: inline-flex; align-items: center; gap: 8px; user-select: none; color: #1f2937; }}
.etym-switch-label input {{ display: none; }}
.etym-switch-slider {{ width: 34px; height: 19px; background-color: #cbd5e1; border-radius: 999px; position: relative; transition: background-color 0.2s; display: inline-block; }}
.etym-switch-slider::after {{ content: ""; position: absolute; top: 2px; left: 2px; width: 15px; height: 15px; background: white; border-radius: 50%; transition: transform 0.2s; box-shadow: 0 1px 2px rgba(0,0,0,0.2); }}
.etym-switch-label input:checked + .etym-switch-slider {{ background-color: #1f77b4; }}
.etym-switch-label input:checked + .etym-switch-slider::after {{ transform: translateX(15px); }}
.etym-legend {{ display: inline-flex; flex-wrap: wrap; align-items: center; gap: 10px; font-size: 0.9em; color: #374151; }}
.legend-item {{ display: inline-flex; align-items: center; gap: 5px; font-weight: 500; }}
.legend-dot {{ width: 11px; height: 11px; border-radius: 50%; display: inline-block; flex-shrink: 0; }}
.etym-details {{ display: inline-block; border-radius: 5px; padding: 2px 6px; margin: 2px 1px; border: 1px solid rgba(0,0,0,0.15); background: #ffffff; transition: all 0.15s ease; vertical-align: baseline; }}
.etym-details[open] {{ display: block !important; margin: 10px 0 !important; padding: 6px 10px !important; background: #ffffff !important; border: 1px solid var(--etym-color, #ccc) !important; box-shadow: 0 4px 12px rgba(0,0,0,0.08); }}
.etym-summary {{ cursor: pointer; font-weight: 500; display: inline-flex; align-items: center; gap: 6px; user-select: none; list-style: none; }}
.etym-summary::-webkit-details-marker {{ display: none; }}
.etym-badge {{ font-size: 0.72em; font-weight: 700; padding: 2px 6px; border-radius: 4px; color: #ffffff; text-transform: uppercase; letter-spacing: 0.4px; }}
.etym-body {{ margin-top: 8px; padding: 10px 14px; background: #f8f9fa; border-radius: 4px; font-size: 0.92em; line-height: 1.5; color: #212529; }}
/* Clean Reading View styles */
body.clean-reading-view {{ line-height: 1.85; font-size: 1.08em; }}
body.clean-reading-view .etym-details:not([open]) {{ border: none; background: transparent; padding: 0; margin: 0; border-radius: 0; }}
body.clean-reading-view .etym-details:not([open]) .etym-badge {{ display: none; }}
body.clean-reading-view .etym-details:not([open]) .etym-word strong {{ color: var(--etym-color, #212529); font-weight: 600; border-bottom: 1.5px dotted transparent; transition: border-color 0.15s ease, background-color 0.15s ease; }}
body.clean-reading-view .etym-details:not([open]):hover .etym-word strong {{ border-bottom-color: var(--etym-color, #212529); background-color: rgba(0,0,0,0.04); border-radius: 3px; }}
</style>
</head>
<body class="{body_class}">
{toolbar_html}
<div>{body_html}</div>
{hydration_script}
</body>
</html>"""

    def render_annotated_html(self, tokens=None, title="Annotated Text", default_clean_view=True, show_toolbar=True, show_legend=True):
        """
        Renders the full document (or a slice of tokens) as a compact standalone HTML string
        with deduplicated etymology metadata and lazy click-to-expand cards.
        """
        target_tokens = tokens if tokens is not None else self.doc
        html_parts = []
        cat_counts = Counter()
        color_for_cat = {}
        has_unclassified = False
        catalog = {}

        for token in target_tokens:
            if token.is_space:
                if '\n' in token.text:
                    html_parts.append('<br><br>')
                else:
                    html_parts.append(' ')
                continue
            chain_raw = self.ultimate_etymologies.get(token.i)
            if chain_raw:
                ult = chain_raw.split(' > ')[-1]
                sf = self._get_subfamily(ult)
                if self.grouping == 'language':
                    lbl = self._get_language_name(ult)
                elif self.grouping == 'top':
                    lbl = self._get_top_family(ult)
                else:
                    lbl = sf
                cat_counts[lbl] += 1
                color_for_cat[lbl] = self.get_category_color(lbl, fallback_subfamily=sf)
            elif self.is_word_token(token):
                has_unclassified = True

            html_parts.append(self.render_token_card_html(token, catalog=catalog))
            if token.whitespace_:
                if '\n' in token.whitespace_:
                    html_parts.append('<br><br>')
                else:
                    html_parts.append(token.whitespace_)

        legend_items_list = [(lbl, color_for_cat[lbl]) for lbl, _ in cat_counts.most_common(10)]
        if has_unclassified:
            legend_items_list.append(("Unclassified", self.FAMILY_COLORS.get("Unclassified", "#9ca3af")))

        catalog_list = [None] * len(catalog)
        for eid, entry_dict in catalog.values():
            catalog_list[eid] = entry_dict

        return self.wrap_annotated_html_document(
            "".join(html_parts),
            title=title,
            default_clean_view=default_clean_view,
            show_toolbar=show_toolbar,
            show_legend=show_legend,
            legend_items_list=legend_items_list if legend_items_list else None,
            catalog_list=catalog_list,
        )

    def get_latinate_passage_extremes(self, min_words=25):
        """
        Identifies the passage (1-2 paragraphs, at least 2 sentences and min_words words)
        with the highest and lowest percentage of Latinate words.
        Returns a dict with 'most_latinate' and 'least_latinate' passage dicts, or None if insufficient text.
        """
        import re
        if not self.doc or len(self.doc) == 0:
            return None

        # Group tokens by paragraphs (separated by double newlines in text) or sentence windows
        paragraphs = []
        current_para = []
        for token in self.doc:
            current_para.append(token)
            if '\n\n' in token.whitespace_ or '\n' in token.text:
                if any(self.is_word_token(t) for t in current_para):
                    paragraphs.append(current_para)
                current_para = []
        if current_para and any(self.is_word_token(t) for t in current_para):
            paragraphs.append(current_para)

        def count_sentences(toks):
            text_str = "".join(t.text_with_ws for t in toks).strip()
            sents = [s.strip() for s in re.split(r'[.!?]+(?:\s+|$)', text_str) if len(s.strip().split()) >= 2]
            return max(len(sents), 1 if len(toks) > 30 else 0)

        eff_min_words = max(10, min_words // 2) if self.exclude_stopwords else min_words
        eff_min_classified = 6 if self.exclude_stopwords else 15

        candidate_passages = []
        # If paragraph breaks exist and give multiple paragraphs, build 1-2 paragraph passages
        if len(paragraphs) >= 2:
            i = 0
            while i < len(paragraphs):
                p_toks = list(paragraphs[i])
                j = i + 1
                while (count_sentences(p_toks) < 2 or sum(1 for t in p_toks if self.is_word_token(t)) < eff_min_words) and j < len(paragraphs):
                    p_toks = p_toks + list(paragraphs[j])
                    j += 1
                candidate_passages.append(p_toks)
                i += 1
        else:
            # Fallback: split single block of text into ~4-sentence / ~60-word passages
            all_toks = list(self.doc)
            chunk = []
            sent_enders = 0
            for t in all_toks:
                chunk.append(t)
                if any(p in t.text for p in ('.', '!', '?')):
                    sent_enders += 1
                word_cnt = sum(1 for tok in chunk if self.is_word_token(tok))
                if sent_enders >= 3 and word_cnt >= eff_min_words:
                    candidate_passages.append(chunk)
                    chunk = []
                    sent_enders = 0
            if chunk and sum(1 for tok in chunk if self.is_word_token(tok)) >= max(6, eff_min_words // 2):
                candidate_passages.append(chunk)

        scored_passages = []
        for idx, p_toks in enumerate(candidate_passages):
            word_toks = [t for t in p_toks if self.is_word_token(t)]
            classified_toks = [t for t in word_toks if t.i in self.ultimate_etymologies]
            if len(word_toks) < eff_min_words or len(classified_toks) < eff_min_classified or count_sentences(p_toks) < 2:
                continue
            latinate_cnt = 0
            germanic_cnt = 0
            for t in classified_toks:
                ult = self.ultimate_etymologies[t.i].split(' > ')[-1]
                sf = self._get_subfamily(ult)
                if sf in ('Latinate', 'Italic', 'French', 'Latin', 'Other Romance'):
                    latinate_cnt += 1
                elif sf == 'Germanic':
                    germanic_cnt += 1
            lat_pct = (latinate_cnt / len(classified_toks)) * 100.0
            germ_pct = (germanic_cnt / len(classified_toks)) * 100.0
            scored_passages.append({
                'index': idx + 1,
                'tokens': p_toks,
                'text': "".join(t.text_with_ws for t in p_toks).strip(),
                'html': self.render_annotated_html(tokens=p_toks, title=f"Passage {idx+1}", default_clean_view=True, show_toolbar=True),
                'word_count': len(word_toks),
                'classified_count': len(classified_toks),
                'latinate_count': latinate_cnt,
                'latinate_pct': lat_pct,
                'germanic_pct': germ_pct,
            })

        if not scored_passages:
            return None

        most_lat = max(scored_passages, key=lambda x: (x['latinate_pct'], x['latinate_count']))
        least_lat = min(scored_passages, key=lambda x: (x['latinate_pct'], -x['word_count']))
        return {
            'most_latinate': most_lat,
            'least_latinate': least_lat,
            'total_passages': len(scored_passages)
        }

    def get_uncommon_and_unclassified_words(self, common_families=None):
        """
        Returns a dictionary mapping each uncommon language subfamily (plus 'Unclassified')
        to a list of unique word entries and their HTML cards.
        """
        if common_families is None:
            if self.lang in ('eng', 'en', 'deu', 'de', 'nld', 'nl', 'fra', 'fr', 'spa', 'es', 'ita', 'it', 'por', 'pt'):
                common_families = {'Germanic', 'Latinate', 'Italic', 'French', 'Latin', 'Other Romance', 'Indo-European'}
            elif self.lang in ('jpn', 'ja', 'zho', 'zh'):
                common_families = {'Japonic', 'Sinitic'}
            else:
                # Top 2 most frequent subfamilies
                counts = self.get_subfamily_counts()
                top_two = sorted(counts.keys(), key=lambda k: counts[k], reverse=True)[:2]
                common_families = set(top_two)

        grouped = {}
        seen_per_family = {}
        token_counts = Counter()

        for token in self.doc:
            if not self.is_word_token(token):
                continue
            w_lower = token.text.rstrip('.').lower()
            if token.i in self.ultimate_etymologies:
                chain = self.ultimate_etymologies[token.i]
                ult = chain.split(' > ')[-1]
                sf = self._get_subfamily(ult)
            else:
                sf = 'Unclassified'

            if sf not in common_families:
                token_counts[(sf, w_lower)] += 1
                if sf not in seen_per_family:
                    seen_per_family[sf] = {}
                if w_lower not in seen_per_family[sf]:
                    seen_per_family[sf][w_lower] = token

        for sf, word_map in seen_per_family.items():
            items = []
            # Sort by frequency descending, then alphabetically
            sorted_words = sorted(word_map.keys(), key=lambda w: (-token_counts[(sf, w)], w))
            for w in sorted_words:
                tok = word_map[w]
                cnt = token_counts[(sf, w)]
                label = f"×{cnt}" if cnt > 1 else None
                card_html = self.render_token_card_html(tok, extra_label=label)
                chain = self.ultimate_etymologies.get(tok.i, "")
                ult = chain.split(' > ')[-1] if chain else ""
                items.append({
                    'word': tok.text,
                    'lemma': tok.lemma_,
                    'pos': tok.pos_,
                    'count': cnt,
                    'subfamily': sf,
                    'origin_lang': self._get_language_name(ult) if ult else 'Unclassified',
                    'chain': chain,
                    'card_html': card_html
                })
            grouped[sf] = items

        return grouped

@cli.command()
@click.argument('filenames', nargs=-1, required=True)
@click.option('--allstats', is_flag=True,
        help="Get all granular etymological statistics (Top Family, Macro Subfamily, Origin Language).")
@click.option('--granularity', '--grouping', type=click.Choice(['subfamily', 'family', 'top', 'language', 'all']), default='subfamily',
        help="Taxonomic grouping level for etymological statistics and annotations: 'subfamily'/'family' (Germanic, Latinate, Hellenic, default), 'top' (higher-level family like Indo-European), 'language' (specific language like Old English, Old Norse, Old French, Latin), or 'all'.")
@click.option('--lang', default='auto',
        help="Specify the language of the texts. Use ISO639-3 "
             "three-letter language code or 'auto' for automatic detection. Default is 'auto'.")
@click.option('--showfamilies', help="A comma-separated list of language "
              "families to show, e.g. Latinate,Germanic")
@click.option('--truncate', type=click.Choice(['2000', 'chapter', 'none']), default='2000',
        help="Truncate input text before analysis: '2000' (first 2000 words, default), 'chapter' (first chapter), or 'none' (full text).")
@click.option('--divide', type=click.Choice(['none', 'chapter', 'window']), default='none',
        help="Divide text into segments: 'none', 'chapter', or 'window' (500-word windows).")
@click.option('--html', 'html_out', default=None,
        help="Save an interactive annotated HTML edition of the analyzed text to the given file path.")
@click.option('--passages', is_flag=True,
        help="Show the passages with the most and least Latinate words.")
@click.option('--uncommon', is_flag=True,
        help="Show words classified into uncommon language families or left unclassified.")
@click.option('--affixes', is_flag=True, help="Don't ignore affixes. "
              "Default is to ignore them.")
@click.option('--no-stopwords', '--exclude-stopwords', 'exclude_stopwords', is_flag=True,
        help="Exclude common stopwords (function words like 'the', 'of', 'and') from all etymological statistics, charts, passages, and annotations.")
@click.option('--depth', type=click.Choice(['modern', 'medieval', 'classical', 'deep']), default='medieval',
        help="Etymological depth (historical horizon): 'modern' (Late Medieval/Early Modern ~1100-1500+ CE, stops at Middle English), "
             "'medieval' (Early/High Medieval ~450-1350 CE, default, stops at Old English, Old Norse, Old French, or direct Latin), "
             "'classical' (Classical Antiquity ~500 BCE-500 CE, traces to Proto-Germanic & Classical Latin), "
             "or 'deep' (Deep Prehistory ~3500 BCE+, traces to Proto-Indo-European/Sanskrit).")
@click.option('--current', is_flag=True, help="Don't ignore current language "
              "and its middle variants (alias for --depth=modern).")
@click.option('-c', '--csv', is_flag=True, help="Print a machine-readable "
              "CSV instead of a pretty table.")
@click.option('--chart', is_flag=True, help="Make a pretty graph of the "
              "results. For one text, a pie; for multiple, a bar.")
@click.option('--debug', default='warning',
              type=click.Choice(['debug', 'info', 'warning', 'error', 'critical']),
              help="Set the logging level.")
@click.option('--verbose', is_flag=True, help="Enable verbose output (alias for --debug=debug).", hidden=True)
def analyze(filenames, allstats, granularity, lang, showfamilies, truncate, divide,
        html_out, passages, uncommon, affixes, exclude_stopwords, depth, current, csv, chart, debug, verbose):
    """
    Analyzes a text(s) for the etymologies of its words, and tallies the words
    by origin language, macro subfamily, and top-level language family.
    """
    from .text_loader import TextLoader

    if verbose:
        loglevel = "debug"
    else:
        loglevel = debug
    
    logging.basicConfig(level=getattr(logging, loglevel.upper()))

    if allstats:
        granularity = 'all'

    truncate_map = {
        '2000': 'Truncate to first 2000 words',
        'chapter': 'Truncate to first chapter',
        'none': "Don't truncate"
    }
    divide_map = {
        'none': "Don't divide",
        'chapter': 'Divide by chapter',
        'window': 'Divide by 500-word window'
    }
    t_mode = truncate_map.get(truncate, "Don't truncate")
    d_mode = divide_map.get(divide, "Don't divide")

    db_path = get_db_path()
    if not db_path.exists():
        print(f"Database not found at {db_path}.")
        print("Please run `macroetym init` to create the database.")
        return

    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)

    cumulative_stats = {}
    granular_dfs = {}
    analyzed_objects = []

    for filename in filenames:
        book_meta = TextLoader.get_book_by_id_or_title(filename)
        chapters = None
        text = None
        display_name = filename

        if book_meta and os.path.exists(book_meta['repo_dir']):
            chapters = TextLoader.load_chapters_from_repo(book_meta['repo_dir'])
            display_name = book_meta['title']
        elif os.path.isdir(filename):
            chapters = TextLoader.load_chapters_from_repo(filename)
            display_name = os.path.basename(filename.rstrip('/'))
        else:
            target_path = filename
            if not os.path.exists(target_path) and os.path.exists(os.path.join('texts', filename)):
                target_path = os.path.join('texts', filename)
            try:
                with open(target_path, encoding='utf-8') as fdata:
                    text = fdata.read()
            except UnicodeDecodeError:
                logging.warning(f"Can't open file {target_path} as UTF-8. Trying other encodings...")
                try:
                    with open(target_path, encoding='utf-16') as fdata:
                        text = fdata.read()
                except UnicodeDecodeError:
                    logging.warning(f"Can't open file {target_path} as UTF-16. Trying latin1...")
                    try:
                        with open(target_path, encoding='latin1') as fdata:
                            text = fdata.read()
                    except UnicodeDecodeError:
                        logging.error(f"Can't open file {target_path} with any of the attempted encodings. Skipping.")
                        continue
            except FileNotFoundError:
                logging.error(f"File or book '{filename}' not found. Skipping.")
                continue

        item = TextLoader.prepare_text_item(
            title=display_name,
            chapters=chapters,
            raw_text=text,
            truncate_mode=t_mode,
            division_mode=d_mode
        )

        sample_text = item['text']
        target_lang = lang
        if target_lang == 'auto' or not target_lang:
            target_lang = detect_language(sample_text)
            logging.info(f"Auto-detected language for {display_name}: {target_lang}")

        if item.get('divided'):
            for seg in item['segments']:
                seg_label = f"{display_name} - {seg['title']}" if len(filenames) > 1 else seg['title']
                analysis = Analysis(seg['text'], target_lang, conn, current=current, depth=depth, grouping=granularity, exclude_stopwords=exclude_stopwords, show_progress=not csv)
                analyzed_objects.append((seg_label, analysis))
                if granularity == 'all':
                    granular_dfs[seg_label] = analysis.get_granular_stats_df()
                    cumulative_stats[seg_label] = analysis.get_subfamily_counts()
                else:
                    cumulative_stats[seg_label] = analysis.get_counts_by_grouping(granularity)
        else:
            analysis = Analysis(item['text'], target_lang, conn, current=current, depth=depth, grouping=granularity, exclude_stopwords=exclude_stopwords, show_progress=not csv)
            analyzed_objects.append((display_name, analysis))
            if granularity == 'all':
                granular_dfs[display_name] = analysis.get_granular_stats_df()
                cumulative_stats[display_name] = analysis.get_subfamily_counts()
            else:
                cumulative_stats[display_name] = analysis.get_counts_by_grouping(granularity)

    conn.close()

    if granularity == 'all' and granular_dfs:
        for name, gdf in granular_dfs.items():
            if len(granular_dfs) > 1 and not csv:
                print(f"\n=== Granular Etymological Statistics: {name} ===")
            if csv:
                print(gdf.to_csv(index=False))
            else:
                print(gdf.to_string(index=False))
    else:
        df = pd.DataFrame(cumulative_stats)
        df = df.fillna(0)

        if showfamilies:
            famlist = [f.strip() for f in showfamilies.split(',') if f.strip() in df.index]
            df = df.loc[famlist]

        if csv:
            print(df.to_csv())
        else:
            print(df)

    # Extra CLI outputs: Passages, Uncommon/Unclassified, HTML annotation
    for label, a_obj in analyzed_objects:
        if passages:
            extremes = a_obj.get_latinate_passage_extremes()
            print(f"\n=== Passage Extremes ({label}) ===")
            if extremes:
                most = extremes['most_latinate']
                least = extremes['least_latinate']
                print(f"\n[Most Latinate Passage — {most['latinate_pct']:.1f}% Latinate, {most['germanic_pct']:.1f}% Germanic ({most['word_count']} words)]:")
                print(most['text'])
                print(f"\n[Least Latinate Passage — {least['latinate_pct']:.1f}% Latinate, {least['germanic_pct']:.1f}% Germanic ({least['word_count']} words)]:")
                print(least['text'])
            else:
                print("Text is too short to extract multiple multi-sentence passages.")

        if uncommon:
            uncommon_map = a_obj.get_uncommon_and_unclassified_words()
            print(f"\n=== Uncommon Language Families & Unclassified Words ({label}) ===")
            for sf, items in uncommon_map.items():
                words_str = ", ".join(
                    f"{it['word']} ({it['origin_lang']}{': ' + it['chain'] if it['chain'] else ''}{', ×' + str(it['count']) if it['count'] > 1 else ''})"
                    for it in items
                )
                print(f"  {sf} ({len(items)} unique): {words_str}")

    if html_out and analyzed_objects:
        if len(analyzed_objects) == 1:
            label, a_obj = analyzed_objects[0]
            html_str = a_obj.render_annotated_html(title=f"Macro-Etymological Annotation: {label}")
            with open(html_out, 'w', encoding='utf-8') as f:
                f.write(html_str)
            print(f"Annotated HTML saved to {html_out}")
        else:
            sections = []
            for label, a_obj in analyzed_objects:
                body_parts = []
                for token in a_obj.doc:
                    if token.is_space:
                        body_parts.append('<br><br>' if '\n' in token.text else ' ')
                        continue
                    body_parts.append(a_obj.render_token_card_html(token))
                    if token.whitespace_:
                        body_parts.append('<br><br>' if '\n' in token.whitespace_ else token.whitespace_)
                sections.append(f"<h2>{label}</h2><div>{''.join(body_parts)}</div><hr>")
            full_doc = Analysis.wrap_annotated_html_document("\n".join(sections), title="Macro-Etymological Annotated Texts")
            with open(html_out, 'w', encoding='utf-8') as f:
                f.write(full_doc)
            print(f"Annotated HTML saved to {html_out}")

    if chart and cumulative_stats:
        df = pd.DataFrame(cumulative_stats).fillna(0)
        if len(cumulative_stats) == 1:
            col_name = list(cumulative_stats.keys())[0]
            ax = df.plot(kind='pie', y=col_name, figsize=(6,6))
            ax.set_ylabel('')
        else:
            ax = df.plot(kind='bar', figsize=(6,6))
        
        fig = ax.get_figure()
        fig.tight_layout()
        fig.savefig('chart.png')
        print('Chart saved as chart.png.')

import subprocess


@cli.command()
@click.option('--limit', default=None, type=int, help='Number of lines to process for testing.')
def init(limit):
    """
    Initialize the etymological database from Kaikki data.
    This will download a large file (several GB).
    """
    from . import data_download
    data_download.init_db(limit=limit)

@cli.command()
@click.option('--output-dir', default=None, type=click.Path(), help='Directory to write precomputed .json.gz cache files (default: $MACROETYM_PRECOMPUTED_CACHE_DIR or ~/.local/share/macroetym/cache).')
@click.option('--full', is_flag=True, help='Precompute all depths × groupings × stopword combinations for the first 2000 words, plus first-chapter and windowed views.')
def precompute(output_dir, full):
    """
    Precompute web UI analysis caches for all example texts so they load instantaneously.
    """
    from .web_cache import precompute_example_caches
    summary = precompute_example_caches(output_dir=output_dir, full=full)
    print(
        f"Precomputation complete: {summary['computed']} built, {summary['hits']} already cached "
        f"({summary['total']} total) in {summary['output_dir']}."
    )


@cli.command('corpus-batch')
@click.option('--snapshot-dir', required=True, type=click.Path(exists=True), help='Path to Corpus-DB v2 snapshot directory (containing meta.sqlite).')
@click.option('--annotations-dir', required=True, type=click.Path(exists=True), help='Path to SpaCy Parquet annotations directory (containing annotations.sqlite and blobs/).')
@click.option('--output-dir', required=True, type=click.Path(), help='Directory to write Parquet outputs (works_etymology_summary, work_derivation_chains, work_language_counts, corpus_etymology_lexicon).')
@click.option('--run-id', default=None, help='Specific SpaCy annotation run_id from annotations.sqlite (default: latest).')
@click.option('--include-paratext', is_flag=True, help='Include frontmatter/backmatter tokens in addition to bodymatter.')
@click.option('--limit', default=None, type=int, help='Limit number of manifestations to analyze.')
@click.option('--lang', default='eng', help='Target language ISO 639-3 code (default: eng).')
@click.option('--workers', default=None, type=int, help='Parallel Parquet-reading worker processes (default: min(6, cpus/2)).')
def corpus_batch(snapshot_dir, annotations_dir, output_dir, run_id, include_paratext, limit, lang, workers):
    """
    Run full-granularity etymological analysis over pre-annotated Corpus-DB SpaCy Parquet tokens.
    """
    from .corpus_batch import run_corpus_batch
    manifest = run_corpus_batch(
        snapshot_dir=Path(snapshot_dir),
        annotations_dir=Path(annotations_dir),
        output_dir=Path(output_dir),
        run_id=run_id,
        bodymatter_only=not include_paratext,
        limit=limit,
        lang=lang,
        workers=workers,
    )
    print(
        f"Corpus batch complete: {manifest['works_analyzed']} works, "
        f"{manifest['total_word_tokens']:,} word tokens, "
        f"{manifest['chain_rows']:,} work-chain rows, "
        f"{manifest['unique_word_pos_types']:,} unique (word, pos) types -> {output_dir}"
    )


@cli.command('htrc-batch')
@click.option('--noveltm-dir', required=True, type=click.Path(exists=True), help='Path to cloned tedunderwood/noveltmmeta repository.')
@click.option('--output-dir', required=True, type=click.Path(), help='Directory to write checkpointed SQLite and Parquet outputs.')
@click.option('--subset', default='all', type=click.Choice(['curated', 'gap', 'balanced', 'all']), help='Worklist subset: curated (~5k gold), gap (1700-1860), balanced (Tier 1+2 + capped 1861-2009), or all (~110k).')
@click.option('--min-year', default=1700, type=int, help='Minimum publication year (default: 1700).')
@click.option('--max-year', default=2010, type=int, help='Maximum publication year (default: 2010).')
@click.option('--max-nonficprob', default=0.5, type=float, help='Maximum NovelTM nonficprob threshold for titlemeta works (default: 0.5).')
@click.option('--max-per-decade', default=None, type=int, help='Optional cap on works per decade (for balanced/all).')
@click.option('--batch-size', default=400, type=int, help='Number of volumes per rsync/processing batch (default: 400).')
@click.option('--limit', default=None, type=int, help='Optional limit on total volumes to process.')
@click.option('--workers', default=None, type=int, help='Parallel .json.bz2 parsing workers (default: min(8, cpus)).')
@click.option('--keep-ef', is_flag=True, help='Keep downloaded .json.bz2 files on disk instead of deleting each processed batch.')
@click.option('--all-depths-langs', is_flag=True, help='Store per-work language counts for all 4 depths instead of medieval only.')
def htrc_batch(noveltm_dir, output_dir, subset, min_year, max_year, max_nonficprob, max_per_decade, batch_size, limit, workers, keep_ef, all_depths_langs):
    """
    Stream HTRC Extracted Features 2.0 English fiction (1700-2009) via NovelTM metadata
    and compute macro-etymological statistics across history.
    """
    from .htrc_batch import run_htrc_batch
    manifest = run_htrc_batch(
        noveltm_dir=Path(noveltm_dir),
        output_dir=Path(output_dir),
        subset=subset,
        min_year=min_year,
        max_year=max_year,
        max_nonficprob=max_nonficprob,
        max_per_decade=max_per_decade,
        batch_size=batch_size,
        limit=limit,
        workers=workers,
        keep_ef=keep_ef,
        store_all_depths_langs=all_depths_langs,
    )
    print(
        f"HTRC batch complete: {manifest['works_analyzed']:,} works analyzed "
        f"({manifest['skipped_volumes']:,} skipped), "
        f"{manifest['total_word_tokens']:,} word tokens -> {output_dir}"
    )


@cli.command()
@click.argument('filename', required=False)
def web(filename):
    """
    Launch the web interface.
    """
    print("Launching web interface...")
    web_ui_path = str(Path(__file__).resolve().parent / "web_ui.py")
    try:
        command = ["streamlit", "run", web_ui_path]
        if filename:
            command.extend(["--", filename])
        subprocess.run(command)
    except KeyboardInterrupt:
        pass
    except FileNotFoundError:
        print("Error: `streamlit` command not found.")
        print("Please make sure Streamlit is installed and in your PATH.")


if __name__ == '__main__':
    cli()
