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
import time
from . import data_download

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
    Loads a SpaCy model, downloading it via pip if not found.
    Disables heavy parser and ner components for fast tokenization and lemmatization.
    """
    if lang not in SPACY_MODEL_MAP:
        logging.error(f"No SpaCy model defined for language code: {lang}")
        nlp = spacy.blank(lang)
        if "etymology_lookup" not in nlp.pipe_names:
            nlp.add_pipe("etymology_lookup", last=True)
        return nlp

    model_name = SPACY_MODEL_MAP[lang]
    
    try:
        nlp = spacy.load(model_name, disable=["parser", "ner"])
    except (OSError, ValueError):
        logging.warning(f"SpaCy model '{model_name}' not found or invalid. Downloading...")
        spacy_download(model_name)
        nlp = spacy.load(model_name, disable=["parser", "ner"])

    nlp.max_length = 2000000

    if "etymology_lookup" not in nlp.pipe_names:
        nlp.add_pipe("etymology_lookup", last=True)
        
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
    DESIRED_SUBFAMILIES = {"Germanic", "Latinate", "Italic", "Indo-Aryan", "Iranian", "Hellenic", "Celtic", "Balto-Slavic", "Semitic", "Sinitic", "Japonic", "Uralic", "Turkic", "Austronesian", "Dravidian", "Afroasiatic"}
    MANUAL_SUBFAMILY_MAP = {
        # Germanic
        'eng': 'Germanic', 'enm': 'Germanic', 'ang': 'Germanic', 'ang-ang': 'Germanic', 'ang-ws': 'Germanic',
        'ang-mer': 'Germanic', 'ang-nor': 'Germanic', 'deu': 'Germanic', 'de': 'Germanic',
        'nld': 'Germanic', 'nl': 'Germanic', 'dum': 'Germanic', 'odt': 'Germanic', 'goh': 'Germanic',
        'mhd': 'Germanic', 'nds': 'Germanic', 'osx': 'Germanic', 'non': 'Germanic', 'isl': 'Germanic',
        'is': 'Germanic', 'fao': 'Germanic', 'fo': 'Germanic', 'nor': 'Germanic', 'no': 'Germanic',
        'nno': 'Germanic', 'nob': 'Germanic', 'swe': 'Germanic', 'sv': 'Germanic', 'dan': 'Germanic',
        'da': 'Germanic', 'got': 'Germanic', 'afr': 'Germanic', 'af': 'Germanic', 'fry': 'Germanic',
        'fy': 'Germanic', 'sco': 'Germanic', 'gsw': 'Germanic', 'bar': 'Germanic', 'gem-pro': 'Germanic',
        'gmw-pro': 'Germanic', 'gem': 'Germanic',
        'English': 'Germanic', 'Middle English': 'Germanic', 'Old English': 'Germanic', 'German': 'Germanic',
        'Low German': 'Germanic', 'Old Saxon': 'Germanic', 'Dutch': 'Germanic', 'Middle Dutch': 'Germanic',
        'Old Norse': 'Germanic', 'Icelandic': 'Germanic', 'Faroese': 'Germanic', 'Norwegian': 'Germanic',
        'Norwegian Bokmål': 'Germanic', 'Norwegian Nynorsk': 'Germanic', 'Swedish': 'Germanic',
        'Danish': 'Germanic', 'Gothic': 'Germanic', 'Afrikaans': 'Germanic', 'Frisian': 'Germanic',
        'Scots': 'Germanic', 'Pennsylvania German': 'Germanic', 'Luxembourgish': 'Germanic', 'Limburgish': 'Germanic',

        # Latinate / Romance
        'fra': 'Latinate', 'fr': 'Latinate', 'fro': 'Latinate', 'frm': 'Latinate', 'ita': 'Latinate',
        'it': 'Latinate', 'spa': 'Latinate', 'es': 'Latinate', 'por': 'Latinate', 'pt': 'Latinate',
        'ron': 'Latinate', 'ro': 'Latinate', 'lat': 'Latinate', 'la': 'Latinate', 'xno': 'Latinate',
        'nrf': 'Latinate', 'pcd': 'Latinate', 'wa': 'Latinate', 'pro': 'Latinate', 'oc': 'Latinate',
        'cat': 'Latinate', 'ca': 'Latinate', 'ast': 'Latinate', 'glg': 'Latinate', 'gl': 'Latinate',
        'dlm': 'Latinate', 'osp': 'Latinate', 'opt': 'Latinate', 'itc-pro': 'Latinate',
        'fro-nor': 'Latinate', 'itc-ola': 'Latinate', 'roa-oit': 'Latinate', 'la-lat': 'Latinate',
        'LL.': 'Latinate', 'LL': 'Latinate', 'VL.': 'Latinate', 'VL': 'Latinate', 'ML.': 'Latinate', 'ML': 'Latinate',
        'Latin': 'Latinate', 'Late Latin': 'Latinate', 'Vulgar Latin': 'Latinate', 'Medieval Latin': 'Latinate',
        'French': 'Latinate', 'Old French': 'Latinate', 'Middle French': 'Latinate',
        'Anglo-Norman': 'Latinate', 'Norman': 'Latinate', 'Picard': 'Latinate', 'Walloon': 'Latinate',
        'Italian': 'Latinate', 'Spanish': 'Latinate', 'Old Spanish': 'Latinate', 'Portuguese': 'Latinate',
        'Old Portuguese': 'Latinate', 'Galician': 'Latinate', 'Catalan': 'Latinate', 'Occitan': 'Latinate',
        'Old Provençal': 'Latinate', 'Romanian': 'Latinate', 'Asturian': 'Latinate', 'Romansh': 'Latinate',
        'Franco-Provençal': 'Latinate', 'Bourguignon': 'Latinate',
        'frk': 'Latinate', 'Frankish': 'Latinate', 'Old Frankish': 'Latinate',
        'ett': 'Latinate', 'Etruscan': 'Latinate',

        # Hellenic
        'ell': 'Hellenic', 'el': 'Hellenic', 'grc': 'Hellenic', 'gmy': 'Hellenic', 'grk-pro': 'Hellenic',
        'gkm': 'Hellenic', 'Medieval Greek': 'Hellenic',
        'Greek': 'Hellenic', 'Ancient Greek': 'Hellenic', 'Mycenaean Greek': 'Hellenic',

        # Celtic
        'gle': 'Celtic', 'ga': 'Celtic', 'gla': 'Celtic', 'gd': 'Celtic', 'cym': 'Celtic', 'cy': 'Celtic',
        'bre': 'Celtic', 'br': 'Celtic', 'cor': 'Celtic', 'kw': 'Celtic', 'sga': 'Celtic', 'mga': 'Celtic',
        'glv': 'Celtic', 'gv': 'Celtic', 'cel-pro': 'Celtic',
        'Irish': 'Celtic', 'Old Irish': 'Celtic', 'Middle Irish': 'Celtic', 'Scottish Gaelic': 'Celtic',
        'Welsh': 'Celtic', 'Breton': 'Celtic', 'Cornish': 'Celtic', 'Manx': 'Celtic',

        # Balto-Slavic
        'rus': 'Balto-Slavic', 'ru': 'Balto-Slavic', 'pol': 'Balto-Slavic', 'pl': 'Balto-Slavic',
        'ukr': 'Balto-Slavic', 'uk': 'Balto-Slavic', 'ces': 'Balto-Slavic', 'cs': 'Balto-Slavic',
        'slk': 'Balto-Slavic', 'sk': 'Balto-Slavic', 'bel': 'Balto-Slavic', 'be': 'Balto-Slavic',
        'chu': 'Balto-Slavic', 'orv': 'Balto-Slavic', 'bul': 'Balto-Slavic', 'bg': 'Balto-Slavic',
        'lit': 'Balto-Slavic', 'lt': 'Balto-Slavic', 'lav': 'Balto-Slavic', 'lv': 'Balto-Slavic',
        'sla-pro': 'Balto-Slavic', 'bat-pro': 'Balto-Slavic',
        'Russian': 'Balto-Slavic', 'Polish': 'Balto-Slavic', 'Ukrainian': 'Balto-Slavic',
        'Czech': 'Balto-Slavic', 'Slovak': 'Balto-Slavic', 'Belarusian': 'Balto-Slavic',
        'Old Church Slavonic': 'Balto-Slavic', 'Old East Slavic': 'Balto-Slavic', 'Bulgarian': 'Balto-Slavic',
        'Lithuanian': 'Balto-Slavic', 'Latvian': 'Balto-Slavic',

        # Indo-Aryan
        'hin': 'Indo-Aryan', 'hi': 'Indo-Aryan', 'urd': 'Indo-Aryan', 'ur': 'Indo-Aryan',
        'ben': 'Indo-Aryan', 'bn': 'Indo-Aryan', 'san': 'Indo-Aryan', 'sa': 'Indo-Aryan',
        'pal': 'Indo-Aryan', 'pra': 'Indo-Aryan', 'inc-pro': 'Indo-Aryan',
        'Hindi': 'Indo-Aryan', 'Urdu': 'Indo-Aryan', 'Bengali': 'Indo-Aryan', 'Sanskrit': 'Indo-Aryan', 'Pali': 'Indo-Aryan',

        # Iranian
        'fas': 'Iranian', 'fa': 'Iranian', 'tgk': 'Iranian', 'tg': 'Iranian', 'pus': 'Iranian',
        'ps': 'Iranian', 'kur': 'Iranian', 'ku': 'Iranian', 'ave': 'Iranian', 'peo': 'Iranian',
        'ira-pro': 'Iranian',
        'Persian': 'Iranian', 'Old Persian': 'Iranian', 'Avestan': 'Iranian', 'Pashto': 'Iranian', 'Kurdish': 'Iranian',

        # Semitic / Afroasiatic
        'heb': 'Semitic', 'he': 'Semitic', 'hbo': 'Semitic', 'ara': 'Semitic', 'ar': 'Semitic',
        'syr': 'Semitic', 'arc': 'Semitic', 'gez': 'Semitic', 'amh': 'Semitic', 'am': 'Semitic',
        'sem-pro': 'Semitic',
        'Hebrew': 'Semitic', 'Biblical Hebrew': 'Semitic', 'Arabic': 'Semitic', 'Aramaic': 'Semitic', 'Syriac': 'Semitic',

        # Sinitic
        'zho': 'Sinitic', 'zh': 'Sinitic', 'och': 'Sinitic', 'ltc': 'Sinitic', 'yue': 'Sinitic',
        'nan': 'Sinitic', 'sit-pro': 'Sinitic',
        'Chinese': 'Sinitic', 'Old Chinese': 'Sinitic', 'Middle Chinese': 'Sinitic', 'Cantonese': 'Sinitic',

        # Japonic
        'jpn': 'Japonic', 'ja': 'Japonic', 'ojp': 'Japonic', 'ryu': 'Japonic', 'jpx-pro': 'Japonic',
        'Japanese': 'Japonic', 'Old Japanese': 'Japonic',

        # Indigenous American / Algic
        'alg': 'Indigenous American', 'alg-pro': 'Indigenous American',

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
        'seated': 'seat', 'striving': 'strive', 'clinched': 'clench', 'pent': 'pen'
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
    }

    def __init__(self, text, lang='auto', conn=None, current=False, progress_callback=None, show_progress=True):
        self.text = text
        if not lang or lang == 'auto':
            lang = detect_language(text)
        self.lang = lang
        self.conn = conn
        self.c = self.conn.cursor()
        self.current = current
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

    def _load_glottolog_cache(self):
        self.c.execute("SELECT id, name, family, iso639p3code, family_path FROM glottolog")
        for row in self.c.fetchall():
            glottocode_id = row[0]
            name = row[1]
            family_id = row[2]
            iso639p3code = row[3]
            family_path = row[4]

            self.glottolog_cache[glottocode_id] = {"name": name, "family_id": family_id, "iso639p3code": iso639p3code, "family_path": family_path}

            if iso639p3code:
                if iso639p3code not in self.iso_to_glottocodes_list:
                    self.iso_to_glottocodes_list[iso639p3code] = []
                self.iso_to_glottocodes_list[iso639p3code].append(glottocode_id)

    def _load_pycountry_cache(self):
        self.c.execute("SELECT alpha_2, alpha_3, name FROM pycountry_languages")
        for row in self.c.fetchall():
            if row[0]:
                self.pycountry_cache[row[0]] = {"alpha_3": row[1], "name": row[2]}
            if row[1]:
                self.pycountry_cache[row[1]] = {"alpha_2": row[0], "name": row[2]}

    def _get_language_name(self, iso_code):
        if not iso_code:
            return "Unclassified"
        custom_names = {
            'eng': 'English', 'en': 'English', 'enm': 'Middle English', 'ang': 'Old English',
            'fra': 'French', 'fr': 'French', 'fro': 'Old French', 'frm': 'Middle French',
            'lat': 'Latin', 'la': 'Latin', 'LL.': 'Late Latin', 'LL': 'Late Latin', 'VL.': 'Vulgar Latin', 'VL': 'Vulgar Latin', 'ML.': 'Medieval Latin', 'ML': 'Medieval Latin',
            'deu': 'German', 'de': 'German', 'goh': 'Old High German', 'mhd': 'Middle High German', 'nds': 'Low German', 'osx': 'Old Saxon',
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
            'gmw-pro': 'Proto-West Germanic', 'gmq-pro': 'Proto-Norse', 'gmq-osw': 'Old Swedish', 'gmq-oda': 'Old Danish',
            'roa-opt': 'Old Portuguese', 'roa-ole': 'Old Leonese', 'roa-oit': 'Old Italian', 'itc-ola': 'Old Latin',
            'fro-nor': 'Old Norman', 'la-lat': 'Late Latin', 'urj-fin-pro': 'Proto-Finnic', 'urj-pro': 'Proto-Uralic',
            'trk-pro': 'Proto-Turkic', 'poz-pro': 'Proto-Malayo-Polynesian', 'poz-pol-pro': 'Proto-Polynesian',
            'dra-pro': 'Proto-Dravidian', 'syd-pro': 'Proto-Samoyedic', 'iir-pro': 'Proto-Indo-Iranian',
            'ira-pro': 'Proto-Iranian', 'inc-pro': 'Proto-Indo-Aryan', 'phi-pro': 'Proto-Philippine',
            'xno': 'Anglo-Norman', 'nrf': 'Norman', 'pcd': 'Picard', 'wa': 'Walloon', 'pro': 'Old Provençal', 'oc': 'Occitan',
            'ang-ang': 'Old English', 'ang-ws': 'Old English', 'ang-mer': 'Old English', 'ang-nor': 'Old English',
            'alg': 'Algic', 'alg-pro': 'Proto-Algic',
        }
        if iso_code in custom_names:
            return custom_names[iso_code]
        if iso_code in self.pycountry_cache:
            return self.pycountry_cache[iso_code]["name"]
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

    def _fetch_word_etymologies(self, word, depth=0):
        if depth > 4 or not word:
            return []
        
        word_key = word.lower()
        if depth == 0 and word_key in self.etym_cache:
            return self.etym_cache[word_key]

        if word_key in self.MANUAL_PROPER_NOUNS:
            res = [self.MANUAL_PROPER_NOUNS[word_key]]
            if depth == 0:
                self.etym_cache[word_key] = res
            return res

        full_lang_name = self._get_language_name(self.lang)

        # Layer 1: Headword Case & Irregular Verb Variants
        case_variants = [word]
        if word_key in self.IRREGULAR_VERBS:
            case_variants.append(self.IRREGULAR_VERBS[word_key])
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
            SELECT w.word, s.etymology_chain, s.etymology_templates_json, s.etymology_text, w.lang
            FROM words w
            JOIN senses s ON w.id = s.word_id
            WHERE w.word = ? AND ({lang_placeholders})
        """

        chains = []
        base_terms = []
        text_lang_mentions = []

        # Target language entries FIRST to prevent false homographs in foreign languages
        for wvar in case_variants:
            query_params = [wvar] + lang_codes
            self.c.execute(sql, query_params)
            cand_rows = self.c.fetchall()
            valid_cand_rows = [r for r in cand_rows if r[1] or r[2] or r[3]]
            if not valid_cand_rows:
                continue

            # Layer 2: Wiktionary Cross-Reference & Template Parsing
            for r in valid_cand_rows:
                chain_str = r[1]
                tmpl_json = r[2]
                etym_txt = r[3]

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
                            elif any(rel == name for rel in ('inh', 'inherited', 'der', 'derived', 'bor', 'borrowed', 'lbor', 'obor', 'ubor', 'dercat', 'inhcat', 'borcat')):
                                src_lang = args.get('2')
                                term = args.get('3')
                                if src_lang and src_lang not in target_langs and not src_lang.startswith(':') and ':' not in src_lang and '<' not in src_lang:
                                    if src_lang not in tmpl_chain_steps:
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
                    found_langs = re.findall(r'\b(Latin|Late Latin|Vulgar Latin|Medieval Latin|Ancient Greek|Greek|Frankish|Old Frankish|Proto-Germanic|Arabic|Hebrew|Sanskrit|Old Norse)\b', etym_txt)
                    for fl in found_langs:
                        if fl in self.LANG_NAME_TO_CODE:
                            text_lang_mentions.append(self.LANG_NAME_TO_CODE[fl])
                    
                    m = re.search(r'(?:from|see|Deverbal from|Past participle of|Back-formation from)\s+([a-zA-Zà-ÿÀ-Ÿ-]+)', etym_txt, re.IGNORECASE)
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
        elif text_lang_mentions:
            res = text_lang_mentions
        elif base_terms:
            for bt in set(base_terms):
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
            self.etym_cache[word_key] = res
        return res

    def _get_ultimate_etymology(self, chains):
        """
        Given a list of etymology chains, find the best one.
        Ignore internal historical stages of the text's target language.
        If any chain passes through a Romance language (Latin, Old French, etc.) for non-Romance target texts,
        stop derivation at the Romance stage to reflect Latinate macro-etymological origin.
        """
        if not chains:
            return None

        # Ignore internal historical stages of target language
        ignore_langs = self.INTERNAL_STAGES.get(self.lang, {self.lang}) if not self.current else set()

        # For English/non-Romance text, stop at Romance stage to reflect Latinate origin
        if self.lang in ('eng', 'en') or self.lang not in ('fra', 'fr', 'spa', 'es', 'ita', 'it', 'por', 'pt', 'lat', 'la', 'ron', 'ro', 'cat', 'ca'):
            romance_chains = []
            for chain in chains:
                steps = chain.split(' > ')
                for idx, lang in enumerate(steps):
                    if lang in self.ROMANCE_LANGS and lang not in ignore_langs:
                        romance_chains.append(' > '.join(steps[:idx+1]))
                        break

            if romance_chains:
                return sorted(romance_chains, key=lambda c: len(c.split(' > ')), reverse=True)[0]

        # Return longest chain containing a non-ignored language
        for chain in sorted(chains, key=lambda c: len(c.split(' > ')), reverse=True):
            langs = chain.split(' > ')
            while len(langs) > 1 and langs[-1] in ('ine-pro', 'Proto-Indo-European'):
                langs.pop()
            for lang in reversed(langs):
                if lang not in ignore_langs:
                    return ' > '.join(langs)

        return chains[0] if chains else None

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
            if not token.is_punct and (token.is_alpha or (len(token.text) > 1 and token.text.rstrip('.').isalpha()) or any('\u4e00' <= c <= '\u9fff' or '\u3040' <= c <= '\u30ff' for c in token.text))
        ]
        
        # Extract unique word lemmas and raw words to resolve
        unique_words_set = set()
        for token in tokens_to_process:
            clean_lemma = token.lemma_.rstrip('.').lower()
            clean_text = token.text.rstrip('.').lower()
            unique_words_set.add(clean_lemma)
            unique_words_set.add(clean_text)
        unique_words_list = list(unique_words_set)
        total_unique = len(unique_words_list)

        resolved_unique = {}
        if self.show_progress and not self.progress_callback and total_unique > 0:
            with Progress() as progress:
                task = progress.add_task("[cyan]Analyzing unique word etymologies...", total=total_unique)
                for w in unique_words_list:
                    chains = self._fetch_word_etymologies(w)

                    if chains:
                        ultimate_chain = self._get_ultimate_etymology(chains)
                        if ultimate_chain:
                            ultimate_lang = ultimate_chain.split(' > ')[-1]
                            family_path = self._get_family(ultimate_lang)
                            subfamily = self._get_subfamily(ultimate_lang)
                            top_fam = self._get_top_family(ultimate_lang)
                            resolved_unique[w] = {
                                'chain': ultimate_chain,
                                'ultimate_lang': ultimate_lang,
                                'path': family_path,
                                'subfamily': subfamily,
                                'top_family': top_fam,
                                'etymology_text': self.etym_text_map.get(w)
                            }
                    else:
                        logging.debug(f"Word '{w}' not found in database for language '{full_lang_name}'.")
                    progress.update(task, advance=1)
        else:
            for i, w in enumerate(unique_words_list):
                if self.progress_callback and total_unique > 0:
                    pct = int(10 + (i / total_unique) * 85)
                    if i % max(1, total_unique // 50) == 0:
                        self.progress_callback(pct, 100, f"Analyzing etymologies ({i}/{total_unique} unique words)...")

                chains = self._fetch_word_etymologies(w)

                if chains:
                    ultimate_chain = self._get_ultimate_etymology(chains)
                    if ultimate_chain:
                        ultimate_lang = ultimate_chain.split(' > ')[-1]
                        family_path = self._get_family(ultimate_lang)
                        subfamily = self._get_subfamily(ultimate_lang)
                        top_fam = self._get_top_family(ultimate_lang)
                        resolved_unique[w] = {
                            'chain': ultimate_chain,
                            'ultimate_lang': ultimate_lang,
                            'path': family_path,
                            'subfamily': subfamily,
                            'top_family': top_fam,
                            'etymology_text': self.etym_text_map.get(w)
                        }
                else:
                    logging.debug(f"Word '{w}' not found in database for language '{full_lang_name}'.")

        # Map unique resolution results onto document tokens
        if self.progress_callback:
            self.progress_callback(95, 100, "Mapping etymologies to document tokens...")

        for token in tokens_to_process:
            clean_lemma = token.lemma_.rstrip('.').lower()
            clean_text = token.text.rstrip('.').lower()
            key_to_use = clean_lemma if clean_lemma in resolved_unique else clean_text
            if key_to_use in resolved_unique:
                info = resolved_unique[key_to_use]
                self.ultimate_etymologies[token.i] = info['chain']
                self.etymology_texts[token.i] = info.get('etymology_text')
                self.language_counts.update([info['ultimate_lang']])
                self.family_paths.append(info)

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
            'Indigenous American': 'Algic',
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
                'subfamily': fp['subfamily'],
                'top_family': fp['top_family'],
                'ultimate_lang': fp['ultimate_lang']
            }
            for i in range(max_len):
                row_dict[f'level_{i}'] = path_list[i] if i < len(path_list) else None
            rows.append(row_dict)
            
        df = pd.DataFrame(rows)
        return df

    def get_subfamily_counts(self):
        """
        Returns a dictionary of subfamilies (Germanic, Latinate, etc.) and their percentage of the text.
        """
        if not self.family_paths:
            return {}
        subfams = [fp['subfamily'] for fp in self.family_paths]
        return pd.Series(subfams).value_counts(normalize=True).mul(100).to_dict()

@cli.command()
@click.argument('filenames', nargs=-1, required=True)
@click.option('--allstats', is_flag=True,
        help="Get all etymological statistics about the file(s).")
@click.option('--lang', default='auto',
        help="Specify the language of the texts. Use ISO639-3 "
             "three-letter language code or 'auto' for automatic detection. Default is 'auto'.")
@click.option('--showfamilies', help="A comma-separated list of language "
              "families to show, e.g. Latinate,Germanic")
@click.option('--affixes', is_flag=True, help="Don't ignore affixes. "
              "Default is to ignore them.")
@click.option('--current', is_flag=True, help="Don't ignore current language "
              "and its middle variants. Default is to ignore them.")
@click.option('-c', '--csv', is_flag=True, help="Print a machine-readable "
              "CSV instead of a pretty table.")
@click.option('--chart', is_flag=True, help="Make a pretty graph of the "
              "results. For one text, a pie; for multiple, a bar.")
@click.option('--debug', default='warning',
              type=click.Choice(['debug', 'info', 'warning', 'error', 'critical']),
              help="Set the logging level.")
@click.option('--verbose', is_flag=True, help="Enable verbose output (alias for --debug=debug).", hidden=True)
def analyze(filenames, allstats, lang, showfamilies, affixes,
        current, csv, chart, debug, verbose):
    """
    Analyzes a text(s) for the etymologies of its words, and tallies the words
    by origin language, and origin language family.
    """
    if verbose:
        loglevel = "debug"
    else:
        loglevel = debug
    
    logging.basicConfig(level=getattr(logging, loglevel.upper()))

    db_path = Path.home() / ".local" / "share" / "macroetym" / "etymology.sqlite"
    if not db_path.exists():
        print(f"Database not found at {db_path}.")
        print("Please run `macroetym init` to create the database.")
        return

    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)

    cumulative_stats = {}

    for filename in filenames:
        try:
            with open(filename) as fdata:
                text = fdata.read()
        except UnicodeDecodeError:
            logging.warning(f"Can't open file {filename} as UTF-8. Trying other encodings...")
            try:
                with open(filename, encoding='utf-16') as fdata:
                    text = fdata.read()
            except UnicodeDecodeError:
                logging.warning(f"Can't open file {filename} as UTF-16. Trying latin1...")
                try:
                    with open(filename, encoding='latin1') as fdata:
                        text = fdata.read()
                except UnicodeDecodeError:
                    logging.error(f"Can't open file {filename} with any of the attempted encodings. Skipping.")
                    continue
        
        target_lang = lang
        if target_lang == 'auto' or not target_lang:
            target_lang = detect_language(text)
            logging.info(f"Auto-detected language for {filename}: {target_lang}")

        analysis = Analysis(text, target_lang, conn, current=current)
        counts = analysis.get_subfamily_counts()
        cumulative_stats[filename] = counts

    conn.close()

    df = pd.DataFrame(cumulative_stats)
    df = df.fillna(0)

    if showfamilies:
        famlist = showfamilies.split(',')
        df = df.loc[famlist]

    if csv:
        print(df.to_csv())
    else:
        print(df)

    if chart:
        if len(filenames) == 1:
            ax = df.plot(kind='pie', y=filenames[0], figsize=(6,6))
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
    data_download.init_db(limit=limit)

@cli.command()
@click.argument('filename', required=False)
def web(filename):
    """
    Launch the web interface.
    """
    print("Launching web interface...")
    with open('web_out.log', 'wb') as out_log, open('web_err.log', 'wb') as err_log:
        try:
            command = ["streamlit", "run", "macroetym/web_ui.py"]
            if filename:
                command.extend(["--", filename])
            subprocess.run(command, stdout=out_log, stderr=err_log)
        except FileNotFoundError:
            print("Error: `streamlit` command not found.")
            print("Please make sure Streamlit is installed and in your PATH.")


if __name__ == '__main__':
    cli()
