"""
Streaming, resumable macro-etymological analysis over HathiTrust Research Center (HTRC)
Extracted Features 2.0 (`features-2020.03`) using Ted Underwood's NovelTM English Fiction
metadata (1700–2009).

Key properties:
  - Zero SpaCy neural parsing: consumes HTRC EF 2.0 per-page `body.tokenPosCount`
    (automatically excluding running headers & footers) with SpaCy's lightweight
    lookup/rule lemmatizer + exact `STOP_WORDS`.
  - Historical OCR & spelling fallback: uses NovelTM's `CorrectionRules.txt` and
    `VariantSpellings.txt` ONLY when direct Wiktionary lookup fails, rescuing 18th/19th-c.
    long-s OCR (`majefty` -> `majesty`, `fhe` -> `she`) and archaic spellings
    (`publick` -> `public`, `compleat` -> `complete`) without altering valid modern words.
  - Low disk footprint: downloads `.json.bz2` volumes via `rsync --files-from` in small
    batches (default 400 volumes ≈ 60 MB), parses in parallel, commits atomically to a
    checkpointed SQLite database, and removes each processed scratch batch immediately.
  - Crash-resumable & priority-ordered: processes gold-standard manually-verified NovelTM
    subsets first (Tier 1), then the 1700–1860 historical gap (Tier 2), then 1861–2009
    early editions (Tier 3), exporting DuckDB/Pandas-ready Apache Parquet datasets.
"""

from __future__ import annotations

import bz2
import concurrent.futures
import datetime as dt
import gzip
import json
import os
import re
import shutil
import sqlite3
import subprocess
import time
from collections import Counter
from pathlib import Path
from typing import Any

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import spacy
from spacy.lang.en.stop_words import STOP_WORDS
from spacy.tokens import Doc

from .corpus_batch import DEPTHS, _LexiconResolver, _choose_resolution
from .main import get_db_path
from .web_cache import get_db_fingerprint

HTRC_RSYNC_MODULE = "data.analytics.hathitrust.org::features-2020.03/"

# Penn Treebank POS -> Universal POS (UPOS). Proper nouns (NNP/NNPS), numbers (CD),
# punctuation, symbols, and UNK are excluded to match `corpus_batch.py`.
PTB_TO_UPOS: dict[str, str] = {
    "NN": "NOUN",
    "NNS": "NOUN",
    "VB": "VERB",
    "VBD": "VERB",
    "VBG": "VERB",
    "VBN": "VERB",
    "VBP": "VERB",
    "VBZ": "VERB",
    "MD": "AUX",
    "JJ": "ADJ",
    "JJR": "ADJ",
    "JJS": "ADJ",
    "RB": "ADV",
    "RBR": "ADV",
    "RBS": "ADV",
    "WRB": "ADV",
    "IN": "ADP",
    "DT": "DET",
    "WDT": "DET",
    "PDT": "DET",
    "PRP": "PRON",
    "PRP$": "PRON",
    "WP": "PRON",
    "WP$": "PRON",
    "EX": "PRON",
    "CC": "CCONJ",
    "RP": "PART",
    "TO": "PART",
    "UH": "INTJ",
    "FW": "X",
}

# MARC 008 country/place codes -> broad publishing region for British vs. American stratification
UK_PLACES = {"enk", "stk", "wlk", "nik", "xxk", "uk"}
IE_PLACES = {"ie"}
AU_PLACES = {"at", "aca", "qea", "tma", "vra", "wea", "xna", "xoa", "xra"}
NZ_PLACES = {"nz"}
CA_PLACES = {"xxc", "onc", "quc", "bcc", "abc", "mbc", "nkc", "nsc", "nfc", "pic", "snc", "ntc", "ykc"}
IN_PLACES = {"ii"}
US_PLACES = {
    "xxu", "alu", "aku", "azu", "aru", "cau", "cou", "ctu", "deu", "dcu", "flu", "gau",
    "hiu", "idu", "ilu", "inu", "iau", "ksu", "kyu", "lau", "meu", "mdu", "mau", "miu",
    "mnu", "msu", "mou", "mtu", "nbu", "nvu", "nhu", "nju", "nmu", "nyu", "ncu", "ndu",
    "ohu", "oku", "oru", "pau", "riu", "scu", "sdu", "tnu", "txu", "utu", "vtu", "vau",
    "wau", "wvu", "wiu", "wyu",
}

_ALPHA_RE = re.compile(r"^[a-z]+$")

# Only these Penn Treebank POS tags can differ from their base lemma in English
INFLECTED_PTB_TAGS = frozenset(
    {"NNS", "VBD", "VBG", "VBN", "VBP", "VBZ", "JJR", "JJS", "RBR", "RBS", "PRP", "PRP$"}
)


def _load_or_build_eng_vocab(conn: sqlite3.Connection, cache_path: Path) -> set[str]:
    """
    Loads (or builds once in ~16s) the set of all lowercase alphabetic English headwords
    in `etymology.sqlite` (~900k words) so random OCR garbage tokens are rejected in O(1)
    without ever touching SpaCy or SQLite.
    """
    if cache_path.exists():
        with gzip.open(cache_path, "rt", encoding="utf-8") as fh:
            vocab = {line.strip() for line in fh if line.strip()}
        if len(vocab) > 100_000:
            return vocab

    t0 = time.perf_counter()
    print("Building one-time English Wiktionary vocabulary index for fast OCR filtering...", flush=True)
    vocab: set[str] = set()
    for (w,) in conn.execute("SELECT word FROM words WHERE lang IN ('English', 'en', 'eng')"):
        if not w:
            continue
        lw = w.lower()
        if _ALPHA_RE.match(lw):
            vocab.add(lw)
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = cache_path.with_suffix(".tmp.gz")
    with gzip.open(tmp_path, "wt", encoding="utf-8", compresslevel=3) as fh:
        for w in sorted(vocab):
            fh.write(w + "\n")
    tmp_path.replace(cache_path)
    print(f"Cached {len(vocab):,} English Wiktionary headwords in {time.perf_counter() - t0:.1f}s -> {cache_path.name}", flush=True)
    return vocab


def _has_wikt_stem(word: str, vocab: set[str]) -> bool:
    """Fast O(1) check whether a surface form could lemmatize/stem to a known English word."""
    n = len(word)
    if n < 3:
        return False
    # Regular plurals / 3rd-person singular
    if word.endswith("s"):
        if word[:-1] in vocab:
            return True
        if n > 4 and word.endswith("ies") and (word[:-3] + "y") in vocab:
            return True
        if n > 3 and word.endswith("es") and word[:-2] in vocab:
            return True
        if n > 4 and word.endswith("ves") and ((word[:-3] + "f") in vocab or (word[:-3] + "fe") in vocab):
            return True
    # Past tense / participles
    if word.endswith("ed"):
        if word[:-2] in vocab or word[:-1] in vocab:
            return True
        if n > 4 and word.endswith("ied") and (word[:-3] + "y") in vocab:
            return True
        if n > 5 and word[-3] == word[-4] and word[:-3] in vocab:
            return True
    # Progressives / gerunds
    if n > 4 and word.endswith("ing"):
        base = word[:-3]
        if base in vocab or (base + "e") in vocab:
            return True
        if len(base) >= 3 and base[-1] == base[-2] and base[:-1] in vocab:
            return True
        if base.endswith("y") and (base[:-1] + "ie") in vocab:
            return True
    # Comparatives / superlatives
    if n > 4 and word.endswith("er"):
        if word[:-2] in vocab or word[:-1] in vocab:
            return True
        if word.endswith("ier") and (word[:-3] + "y") in vocab:
            return True
        if n > 5 and word[-3] == word[-4] and word[:-3] in vocab:
            return True
    if n > 5 and word.endswith("est"):
        if word[:-3] in vocab or word[:-2] in vocab:
            return True
        if word.endswith("iest") and (word[:-4] + "y") in vocab:
            return True
        if n > 6 and word[-4] == word[-5] and word[:-4] in vocab:
            return True
    # Derivational suffixes handled by Analysis._fetch_word_etymologies
    for suf in ("ly", "ness", "ment", "ful", "less", "able", "ible"):
        if n > len(suf) + 2 and word.endswith(suf):
            stem = word[: -len(suf)]
            if stem in vocab or (stem + "e") in vocab or (stem.endswith("i") and (stem[:-1] + "y") in vocab):
                return True
    return False


def place_to_region(place: str | None, nationality: str | None = None) -> str:
    """Maps human-verified nationality or MARC 008 place code to a normalized region."""
    if nationality and isinstance(nationality, str):
        n = nationality.strip().lower()
        if n in {"uk", "gb", "england", "scotland", "wales"}:
            return "UK"
        if n in {"us", "usa"}:
            return "US"
        if n in {"ir", "ie", "ireland"}:
            return "Ireland"
        if n in {"ca", "canada"}:
            return "Canada"
        if n in {"au", "aus", "australia"}:
            return "Australia"
        if n in {"nz"}:
            return "New Zealand"
        if n in {"in", "india"}:
            return "India"
        if n in {"fr", "de", "ru", "it", "es", "sa", "ni"}:
            return n.upper()
    if place and isinstance(place, str):
        p = place.strip().lower()
        if p in UK_PLACES:
            return "UK"
        if p in US_PLACES:
            return "US"
        if p in IE_PLACES:
            return "Ireland"
        if p in CA_PLACES:
            return "Canada"
        if p in AU_PLACES:
            return "Australia"
        if p in NZ_PLACES:
            return "New Zealand"
        if p in IN_PLACES:
            return "India"
    return "Other/Unknown"


def htid_to_ef2_path(docid: str) -> str:
    """Converts a HathiTrust volume ID (clean or raw) to its EF 2.0 stubbytree relative path."""
    lib, vol = docid.split(".", 1)
    clean_vol = vol.replace(":", "+").replace("/", "=").replace(".", ",")
    stub = clean_vol[::3]
    return f"{lib}/{stub}/{lib}.{clean_vol}.json.bz2"


def alt_uc1_docid(docid: str) -> str | None:
    """Handles NovelTM's `uc1.b...` <-> `uc1.$b...` ID variance."""
    if docid.startswith("uc1.b"):
        return "uc1.$b" + docid[5:]
    if docid.startswith("uc1.$b"):
        return "uc1.b" + docid[6:]
    return None


def _safe_int(val: Any) -> int | None:
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return None
    try:
        v = int(float(val))
        return v if 1500 <= v <= 2025 else None
    except (TypeError, ValueError):
        return None


def _safe_float(val: Any) -> float | None:
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def _safe_str(val: Any) -> str:
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return ""
    return str(val).strip()


def build_noveltm_worklist(
    noveltm_dir: Path,
    subset: str = "all",
    min_year: int = 1700,
    max_year: int = 2010,
    max_nonficprob: float = 0.5,
    max_per_decade: int | None = None,
    limit: int | None = None,
) -> list[dict[str, Any]]:
    """
    Constructs a priority-ordered, deduplicated worklist from NovelTM metadata TSVs:
      - Tier 1 (`curated`): Human-checked `manual_title_subset` + `weighted_subset` (excluding
        notfiction/poetry/drama) + `frequently_reprinted_subset`.
      - Tier 2 (`gap_1700_1860`): All `titlemeta.tsv` `earlyedition=True` works in 1700–1860
        with `nonficprob < max_nonficprob`.
      - Tier 3 (`modern_1861_2009`): Remaining `titlemeta.tsv` `earlyedition=True` works in
        1861–2010 with `nonficprob < max_nonficprob`.
    """
    meta_dir = Path(noveltm_dir) / "metadata"
    if not meta_dir.exists():
        raise FileNotFoundError(f"NovelTM metadata directory not found at {meta_dir}")

    # Load human-checked overrides first so we both enrich metadata AND exclude human-flagged errors
    human_info: dict[str, dict[str, Any]] = {}
    excluded_docids: set[str] = set()
    for fname, tag in [
        ("manual_title_subset.tsv", "manual"),
        ("weighted_subset.tsv", "weighted"),
    ]:
        p = meta_dir / fname
        if not p.exists():
            continue
        df = pd.read_csv(p, sep="\t", low_memory=False)
        for row in df.to_dict(orient="records"):
            did = _safe_str(row.get("docid"))
            if not did:
                continue
            cat = _safe_str(row.get("category")).lower()
            if cat in {"notfiction", "poetry", "drama"}:
                excluded_docids.add(did)
                continue
            existing = human_info.get(did)
            if existing is None:
                human_info[did] = {
                    "in_manual": tag == "manual",
                    "in_weighted": tag == "weighted",
                    "gender": _safe_str(row.get("gender")) or None,
                    "nationality": _safe_str(row.get("nationality")) or None,
                    "first_pub": _safe_int(row.get("firstpub")),
                    "category": cat or None,
                    "author": _safe_str(row.get("author")),
                    "title": _safe_str(row.get("shorttitle")),
                    "inferred_date": _safe_int(row.get("inferreddate")),
                    "latest_comp": _safe_int(row.get("latestcomp")),
                    "allcopiesofwork": _safe_int(row.get("allcopiesofwork")),
                    "copiesin25yrs": _safe_int(row.get("copiesin25yrs")),
                }
            else:
                if tag == "manual":
                    existing["in_manual"] = True
                if tag == "weighted":
                    existing["in_weighted"] = True

    freq_reprinted_ids: set[str] = set()
    p_freq = meta_dir / "frequently_reprinted_subset.tsv"
    if p_freq.exists():
        df_freq = pd.read_csv(p_freq, sep="\t", low_memory=False)
        freq_reprinted_ids = {
            _safe_str(x) for x in df_freq["docid"].tolist() if _safe_str(x) and _safe_str(x) not in excluded_docids
        }

    # Load master deduplicated titlemeta.tsv
    tdf = pd.read_csv(meta_dir / "titlemeta.tsv", sep="\t", low_memory=False)
    tmap: dict[str, dict[str, Any]] = {}
    for row in tdf.to_dict(orient="records"):
        did = _safe_str(row.get("docid"))
        if did:
            tmap[did] = row

    tier1: list[dict[str, Any]] = []
    tier2: list[dict[str, Any]] = []
    tier3: list[dict[str, Any]] = []
    seen: set[str] = set()

    def _make_record(did: str, tier: str, trow: dict[str, Any] | None) -> dict[str, Any] | None:
        h = human_info.get(did)
        trow = trow or {}
        inferred = _safe_int(trow.get("inferreddate")) or (h["inferred_date"] if h else None)
        first_pub = (h["first_pub"] if h else None)
        latest_comp = _safe_int(trow.get("latestcomp")) or (h["latest_comp"] if h else None)
        # Prefer human-verified firstpub, else earliest of inferreddate / latestcomp (if within plausible bounds)
        pub_year = first_pub or inferred or latest_comp
        if pub_year is None or pub_year < min_year or pub_year > max_year:
            return None
        place = _safe_str(trow.get("place")) or None
        nat = (h["nationality"] if h else None)
        return {
            "docid": did,
            "tier": tier,
            "in_manual": bool(h["in_manual"]) if h else False,
            "in_weighted": bool(h["in_weighted"]) if h else False,
            "in_freq_reprinted": did in freq_reprinted_ids,
            "title": (h["title"] if h and h["title"] else _safe_str(trow.get("shorttitle")) or _safe_str(trow.get("title"))),
            "author": (h["author"] if h and h["author"] else _safe_str(trow.get("author"))),
            "gender": (h["gender"] if h else None),
            "nationality": nat,
            "place": place,
            "pub_region": place_to_region(place, nat),
            "pub_year": pub_year,
            "inferred_date": inferred,
            "first_pub": first_pub,
            "latest_comp": latest_comp,
            "category": (h["category"] if h else None),
            "nonficprob": _safe_float(trow.get("nonficprob")),
            "juvenileprob": _safe_float(trow.get("juvenileprob")),
            "allcopiesofwork": _safe_int(trow.get("allcopiesofwork")) or (h["allcopiesofwork"] if h else None),
            "copiesin25yrs": _safe_int(trow.get("copiesin25yrs")) or (h["copiesin25yrs"] if h else None),
            "earlyedition": bool(trow.get("earlyedition")) if "earlyedition" in trow else True,
        }

    # Tier 1: curated gold subsets (manual + weighted + frequently reprinted)
    curated_ids = sorted(set(human_info.keys()) | freq_reprinted_ids)
    for did in curated_ids:
        if did in excluded_docids or did in seen:
            continue
        rec = _make_record(did, "curated", tmap.get(did))
        if rec is not None:
            tier1.append(rec)
            seen.add(did)

    if subset != "curated":
        # Sort titlemeta deterministically (prefer lower nonficprob & higher copiesin25yrs first within each decade)
        for did, trow in tmap.items():
            if did in excluded_docids or did in seen:
                continue
            if trow.get("earlyedition") is not True:
                continue
            nfp = _safe_float(trow.get("nonficprob"))
            if nfp is not None and nfp >= max_nonficprob:
                continue
            rec = _make_record(did, "gap_1700_1860", trow)
            if rec is None:
                continue
            if rec["pub_year"] <= 1860:
                tier2.append(rec)
                seen.add(did)
            elif subset in {"all", "balanced"}:
                rec["tier"] = "modern_1861_2009"
                tier3.append(rec)
                seen.add(did)

    # Sort Tier 2 & Tier 3 so higher-confidence fiction & earlier/more-reprinted works come first
    tier2.sort(key=lambda r: (r["pub_year"], r["nonficprob"] if r["nonficprob"] is not None else 0.5, r["docid"]))
    tier3.sort(key=lambda r: (r["nonficprob"] if r["nonficprob"] is not None else 0.5, -(r["copiesin25yrs"] or 0), r["docid"]))

    if subset == "curated":
        worklist = tier1
    elif subset == "gap":
        worklist = [r for r in tier1 if r["pub_year"] <= 1860] + tier2
    elif subset == "balanced":
        # Tier 1 + ALL Tier 2 (1700–1860) + up to max_per_decade (default 500) per decade in 1861–2009
        cap = max_per_decade or 500
        dec_counts: Counter[int] = Counter((r["pub_year"] // 10) * 10 for r in tier1 + tier2)
        kept_t3: list[dict[str, Any]] = []
        for r in tier3:
            dec = (r["pub_year"] // 10) * 10
            if dec_counts[dec] < cap:
                kept_t3.append(r)
                dec_counts[dec] += 1
        worklist = tier1 + tier2 + kept_t3
    else:
        if max_per_decade is not None:
            dec_counts = Counter()
            worklist = []
            for r in tier1 + tier2 + tier3:
                dec = (r["pub_year"] // 10) * 10
                if dec_counts[dec] < max_per_decade:
                    worklist.append(r)
                    dec_counts[dec] += 1
        else:
            worklist = tier1 + tier2 + tier3

    if limit is not None:
        worklist = worklist[:limit]
    return worklist


def _load_ocr_and_variant_maps(noveltm_dir: Path) -> tuple[dict[str, str], dict[str, str]]:
    """
    Loads Underwood's CorrectionRules.txt (OCR fixes) and VariantSpellings.txt (18th/19th-c.
    orthography) for fallback normalization when a surface token fails Wiktionary lookup.
    """
    ef_dir = Path(noveltm_dir) / "get_EF"
    ocr_map: dict[str, str] = {}
    var_map: dict[str, str] = {}

    p_ocr = ef_dir / "CorrectionRules.txt"
    if p_ocr.exists():
        with p_ocr.open("r", encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                parts = line.strip().split("\t")
                if len(parts) >= 2:
                    src = parts[0].strip().lower()
                    dst = parts[1].strip().lower()
                    if src and dst and src != dst and _ALPHA_RE.match(dst):
                        ocr_map[src] = dst

    p_var = ef_dir / "VariantSpellings.txt"
    if p_var.exists():
        raw = p_var.read_text(encoding="utf-8", errors="ignore")
        # VariantSpellings.txt mixes \r (classic Mac) and \n line endings!
        for line in raw.replace("\r\n", "\n").replace("\r", "\n").splitlines():
            parts = line.strip().split("\t")
            if len(parts) >= 2:
                src = parts[0].strip().lower()
                dst = parts[1].strip().lower()
                if src and dst and src != dst and _ALPHA_RE.match(dst):
                    var_map[src] = dst

    return ocr_map, var_map


def _parse_ef2_volume_worker(task: tuple[str, str]) -> tuple[str, int, int, Counter] | None:
    """
    Stateless worker: decompresses one HTRC EF 2.0 `.json.bz2` volume and aggregates
    body-only `(clean_surface, ptb_tag) -> count`, skipping headers/footers, proper nouns,
    punctuation, digits, and non-alphabetic OCR noise.
    """
    docid, path_str = task
    p = Path(path_str)
    if not p.exists():
        return None
    try:
        with bz2.open(p, "rt", encoding="utf-8", errors="ignore") as fh:
            data = json.load(fh)
    except Exception:
        return None

    pages = (data.get("features") or {}).get("pages") or []
    page_count = len(pages)
    raw_body_tokens = 0
    tok_counter: Counter[tuple[str, str]] = Counter()

    for page in pages:
        body = page.get("body")
        if not body:
            continue
        raw_body_tokens += int(body.get("tokenCount") or 0)
        tpc = body.get("tokenPosCount")
        if not tpc:
            continue
        for raw_tok, pos_dict in tpc.items():
            if not raw_tok or not pos_dict:
                continue
            # Normalize Unicode long-s and strip boundary punctuation
            cleaned = raw_tok.replace("ſ", "s").strip(".,;:!?\"'()[]{}—–-`’‘“”").lower()
            if not cleaned:
                continue
            if len(cleaned) == 1 and cleaned not in ("a", "i"):
                continue
            if not _ALPHA_RE.match(cleaned):
                continue
            for ptb_tag, cnt in pos_dict.items():
                if ptb_tag in PTB_TO_UPOS and cnt > 0:
                    tok_counter[(cleaned, ptb_tag)] += int(cnt)

    return (docid, page_count, raw_body_tokens, tok_counter)


class _HtrcTokenResolver:
    """
    Cross-corpus cached resolver combining:
      1. O(1) English Wiktionary vocabulary + stem gate (skips OCR garbage with zero SQLite/SpaCy cost)
      2. Uninflected PTB tag fast-path + standalone SpaCy `attribute_ruler`/`lemmatizer` for inflected tags
      3. Exact SpaCy `STOP_WORDS`
      4. `_LexiconResolver` (Wiktionary + Glottolog across all 4 historical depths)
      5. Fallback OCR & 18th/19th-c. variant spelling normalization via NovelTM dictionaries
    """

    def __init__(self, conn: sqlite3.Connection, noveltm_dir: Path, vocab_cache_path: Path, lang: str = "eng"):
        self.lex = _LexiconResolver(conn, lang=lang)
        self.wikt_words = _load_or_build_eng_vocab(conn, vocab_cache_path)
        ref_a = self.lex.resolvers["medieval"]
        self._known_extra = set(STOP_WORDS) | set(ref_a.IRREGULAR_VERBS.keys()) | set(ref_a.MANUAL_PROPER_NOUNS.keys())
        self.ocr_map, self.var_map = _load_ocr_and_variant_maps(noveltm_dir)
        # Load lightweight SpaCy lemmatizer + attribute_ruler (no tok2vec/parser/ner!)
        for model_name in ("en_core_web_md", "en_core_web_sm"):
            try:
                self.nlp = spacy.load(model_name, enable=["attribute_ruler", "lemmatizer"])
                break
            except OSError:
                continue
        else:
            raise RuntimeError("No SpaCy English model (en_core_web_md/sm) installed for lemmatization.")
        self._attr_ruler = self.nlp.get_pipe("attribute_ruler")
        self._lemmatizer = self.nlp.get_pipe("lemmatizer")
        self._lemma_cache: dict[tuple[str, str], tuple[str, str, bool]] = {}
        # Cache final (surface_lower, ptb_tag) -> (lemma, upos, is_stop, was_ocr_fixed, res)
        self._resolved_cache: dict[tuple[str, str], tuple[str, str, bool, bool, dict[str, Any] | None]] = {}
        self.ocr_garbage_skipped = 0

    def _lemmatize(self, surface: str, ptb_tag: str) -> tuple[str, str, bool]:
        if ptb_tag not in INFLECTED_PTB_TAGS:
            return (surface, PTB_TO_UPOS[ptb_tag], surface in STOP_WORDS)
        key = (surface, ptb_tag)
        cached = self._lemma_cache.get(key)
        if cached is not None:
            return cached
        upos = PTB_TO_UPOS[ptb_tag]
        doc = Doc(self.nlp.vocab, words=[surface])
        tok = doc[0]
        tok.tag_ = ptb_tag
        tok.pos_ = upos
        self._attr_ruler(doc)
        self._lemmatizer(doc)
        lemma = (tok.lemma_ or surface).lower()
        is_stop = (surface in STOP_WORDS) or (lemma in STOP_WORDS)
        val = (lemma, upos, is_stop)
        self._lemma_cache[key] = val
        return val

    def resolve(self, surface: str, ptb_tag: str) -> tuple[str, str, bool, bool, dict[str, Any] | None]:
        key = (surface, ptb_tag)
        cached = self._resolved_cache.get(key)
        if cached is not None:
            return cached

        # Fast O(1) gate: reject unclassifiable OCR noise before touching SpaCy or SQLite
        in_wikt = (surface in self.wikt_words) or (surface in self._known_extra)
        in_fix = (surface in self.var_map) or (surface in self.ocr_map)
        if not in_wikt and not in_fix and not _has_wikt_stem(surface, self.wikt_words):
            self.ocr_garbage_skipped += 1
            return (surface, PTB_TO_UPOS[ptb_tag], False, False, None)

        lemma, upos, is_stop = self._lemmatize(surface, ptb_tag)
        res = None
        if in_wikt or (lemma in self.wikt_words) or (lemma in self._known_extra):
            _, res = _choose_resolution(self.lex, lemma, surface, upos)
        was_ocr_fixed = False

        if res is None:
            # Fallback 1: historical spelling variant (e.g. publick -> public, compleat -> complete)
            alt = self.var_map.get(surface) or self.var_map.get(lemma)
            # Fallback 2: OCR correction rule (e.g. majefty -> majesty, fhe -> she, tbe -> the)
            if alt is None:
                alt = self.ocr_map.get(surface)
            if alt and alt != surface and (alt in self.wikt_words or _has_wikt_stem(alt, self.wikt_words)):
                alt_lemma, alt_upos, alt_stop = self._lemmatize(alt, ptb_tag)
                _, alt_res = _choose_resolution(self.lex, alt_lemma, alt, alt_upos)
                if alt_res is not None:
                    lemma = alt_lemma
                    upos = alt_upos
                    is_stop = alt_stop
                    res = alt_res
                    was_ocr_fixed = True

        out = (lemma, upos, is_stop, was_ocr_fixed, res)
        self._resolved_cache[key] = out
        return out


def _init_checkpoint_db(db_path: Path) -> sqlite3.Connection:
    con = sqlite3.connect(db_path)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA synchronous=NORMAL")
    con.executescript(
        """
        CREATE TABLE IF NOT EXISTS works_etymology (
            docid TEXT PRIMARY KEY,
            tier TEXT NOT NULL,
            in_manual INTEGER NOT NULL,
            in_weighted INTEGER NOT NULL,
            in_freq_reprinted INTEGER NOT NULL,
            title TEXT,
            author TEXT,
            gender TEXT,
            nationality TEXT,
            place TEXT,
            pub_region TEXT,
            pub_year INTEGER,
            inferred_date INTEGER,
            first_pub INTEGER,
            latest_comp INTEGER,
            category TEXT,
            nonficprob REAL,
            juvenileprob REAL,
            allcopiesofwork INTEGER,
            copiesin25yrs INTEGER,
            page_count INTEGER,
            raw_body_tokens INTEGER,
            total_word_tokens INTEGER,
            content_word_tokens INTEGER,
            stopword_tokens INTEGER,
            unique_lemmas INTEGER,
            ocr_corrected_tokens INTEGER,
            classified_pct REAL,
            modern_classified INTEGER,
            medieval_classified INTEGER,
            classical_classified INTEGER,
            deep_classified INTEGER,
            medieval_unclassified INTEGER,
            medieval_content_classified INTEGER,
            germanic_pct REAL,
            latinate_pct REAL,
            hellenic_pct REAL,
            celtic_pct REAL,
            semitic_pct REAL,
            germanic_content_pct REAL,
            latinate_content_pct REAL,
            hellenic_content_pct REAL,
            old_english_pct REAL,
            old_norse_pct REAL,
            old_french_pct REAL,
            latin_pct REAL,
            ancient_greek_pct REAL,
            old_english_content_pct REAL,
            old_norse_content_pct REAL,
            old_french_content_pct REAL,
            latin_content_pct REAL,
            ancient_greek_content_pct REAL,
            processed_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS work_language_counts (
            docid TEXT NOT NULL,
            depth TEXT NOT NULL,
            ultimate_lang_code TEXT NOT NULL,
            language_name TEXT,
            subfamily TEXT,
            branch_subfamily TEXT,
            top_family TEXT,
            token_count INTEGER NOT NULL,
            content_token_count INTEGER NOT NULL,
            unique_type_count INTEGER NOT NULL,
            PRIMARY KEY (docid, depth, ultimate_lang_code)
        );

        CREATE TABLE IF NOT EXISTS skipped_volumes (
            docid TEXT PRIMARY KEY,
            reason TEXT NOT NULL,
            checked_at TEXT NOT NULL
        );
        """
    )
    con.commit()
    return con


def _rsync_batch(rel_paths: list[str], dest_dir: Path, retries: int = 3) -> None:
    """Downloads a batch of HTRC EF 2.0 stubbytree paths via `rsync --files-from`."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    files_list = dest_dir / "_batch_files.txt"
    files_list.write_text("\n".join(rel_paths) + "\n", encoding="utf-8")

    cmd = [
        "rsync",
        "-a",
        "--ignore-missing-args",
        "--contimeout=30",
        "--timeout=120",
        f"--files-from={files_list}",
        HTRC_RSYNC_MODULE,
        str(dest_dir) + "/",
    ]
    for attempt in range(1, retries + 1):
        res = subprocess.run(cmd, capture_output=True, text=True)
        # rsync exit code 0 = perfect; 23/24 = partial transfer (some requested files missing upstream)
        if res.returncode in (0, 23, 24):
            return
        if attempt < retries:
            time.sleep(3 * attempt)
        else:
            raise RuntimeError(f"rsync failed (code {res.returncode}): {res.stderr.strip()[:400]}")


def export_htrc_parquets(
    checkpoint_db: Path,
    output_dir: Path,
    etym_db_fp: str,
    subset: str,
) -> dict[str, Any]:
    """Exports the checkpoint SQLite database into compressed, DuckDB/Pandas-ready Parquet tables."""
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(f"file:{checkpoint_db}?mode=ro", uri=True)
    try:
        now_iso = dt.datetime.now(dt.timezone.utc).isoformat()
        pq_meta = {
            b"macroetym.source": b"htrc-ef-2.0-noveltm",
            b"macroetym.subset": subset.encode("utf-8"),
            b"macroetym.etymology_db_fingerprint": etym_db_fp.encode("utf-8"),
            b"macroetym.created_at": now_iso.encode("utf-8"),
        }

        df_sum = pd.read_sql_query("SELECT * FROM works_etymology ORDER BY pub_year, docid", con)
        p_sum = output_dir / "htrc_works_etymology_summary.parquet"
        tbl_sum = pa.Table.from_pandas(df_sum, preserve_index=False).replace_schema_metadata(pq_meta)
        pq.write_table(tbl_sum, p_sum, compression="zstd", compression_level=6, use_dictionary=True)

        p_lang = output_dir / "htrc_work_language_counts.parquet"
        lang_row_count = 0
        writer = None
        for chunk_df in pd.read_sql_query(
            "SELECT * FROM work_language_counts ORDER BY docid, depth, token_count DESC",
            con,
            chunksize=250_000,
        ):
            tbl = pa.Table.from_pandas(chunk_df, preserve_index=False).replace_schema_metadata(pq_meta)
            if writer is None:
                writer = pq.ParquetWriter(p_lang, tbl.schema, compression="zstd", compression_level=6, use_dictionary=True)
            writer.write_table(tbl)
            lang_row_count += len(chunk_df)
        if writer is not None:
            writer.close()

        skipped_cnt = con.execute("SELECT COUNT(*) FROM skipped_volumes").fetchone()[0]
        total_toks = int(df_sum["total_word_tokens"].sum()) if len(df_sum) else 0
        manifest = {
            "created_at": now_iso,
            "source": "HTRC Extracted Features 2.0 (features-2020.03) + NovelTM Metadata",
            "subset": subset,
            "etymology_db_fingerprint": etym_db_fp,
            "works_analyzed": len(df_sum),
            "skipped_volumes": skipped_cnt,
            "total_word_tokens": total_toks,
            "language_rows": lang_row_count,
            "files": {
                "works_etymology_summary": p_sum.name,
                "work_language_counts": p_lang.name,
                "checkpoint_sqlite": checkpoint_db.name,
            },
        }
        (output_dir / "htrc_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        return manifest
    finally:
        con.close()


def run_htrc_batch(
    noveltm_dir: Path,
    output_dir: Path,
    db_path: Path | None = None,
    subset: str = "all",
    min_year: int = 1700,
    max_year: int = 2010,
    max_nonficprob: float = 0.5,
    max_per_decade: int | None = None,
    batch_size: int = 400,
    limit: int | None = None,
    workers: int | None = None,
    keep_ef: bool = False,
    store_all_depths_langs: bool = False,
    export_every_batches: int = 5,
) -> dict[str, Any]:
    """
    Streams HTRC Extracted Features 2.0 `.json.bz2` fiction volumes in small batches,
    computes full macro-etymological statistics across all 4 historical depths, checkpoints
    atomically to SQLite, deletes temporary `.json.bz2` files after each batch, and exports
    Apache Parquet datasets.
    """
    noveltm_dir = Path(noveltm_dir).resolve()
    output_dir = Path(output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    scratch_dir = output_dir / "_tmp_ef_batch"

    if db_path is None:
        db_path = get_db_path()
    if not db_path.exists():
        raise FileNotFoundError(f"Etymology database not found at {db_path}")
    etym_db_fp = get_db_fingerprint(db_path)

    if workers is None:
        workers = max(1, min(8, (os.cpu_count() or 4)))

    worklist = build_noveltm_worklist(
        noveltm_dir=noveltm_dir,
        subset=subset,
        min_year=min_year,
        max_year=max_year,
        max_nonficprob=max_nonficprob,
        max_per_decade=max_per_decade,
        limit=limit,
    )

    checkpoint_db = output_dir / "htrc_etymology.sqlite"
    chk_con = _init_checkpoint_db(checkpoint_db)
    etym_con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    etym_con.execute("PRAGMA cache_size = -131072")  # 128 MB SQLite page cache

    try:
        done_ids = {r[0] for r in chk_con.execute("SELECT docid FROM works_etymology")}
        skip_ids = {r[0] for r in chk_con.execute("SELECT docid FROM skipped_volumes")}
        pending = [w for w in worklist if w["docid"] not in done_ids and w["docid"] not in skip_ids]

        print(
            f"HTRC NovelTM worklist ({subset}): {len(worklist):,} target volumes | "
            f"{len(done_ids):,} already done | {len(skip_ids):,} skipped | {len(pending):,} remaining",
            flush=True,
        )
        if not pending:
            return export_htrc_parquets(checkpoint_db, output_dir, etym_db_fp, subset)

        vocab_cache_path = output_dir / f"eng_vocab_{etym_db_fp}.txt.gz"
        resolver = _HtrcTokenResolver(etym_con, noveltm_dir=noveltm_dir, vocab_cache_path=vocab_cache_path)
        t0 = time.perf_counter()
        session_done = 0
        session_tokens = 0
        lang_depths_to_store = DEPTHS if store_all_depths_langs else ("medieval",)

        executor = (
            concurrent.futures.ProcessPoolExecutor(max_workers=workers)
            if workers > 1 and len(pending) > 1
            else None
        )
        dl_executor = concurrent.futures.ThreadPoolExecutor(max_workers=1)

        def _fetch_batch_dir(b_idx_arg: int, batch_arg: list[dict[str, Any]]) -> tuple[Path, dict[str, str], float]:
            t_dl0 = time.perf_counter()
            bdir = (output_dir / "ef_cache") if keep_ef else (scratch_dir / f"b{b_idx_arg:05d}")
            if not keep_ef and bdir.exists():
                shutil.rmtree(bdir, ignore_errors=True)
            d2r: dict[str, str] = {}
            to_fetch: list[str] = []
            for w_item in batch_arg:
                rel = htid_to_ef2_path(w_item["docid"])
                d2r[w_item["docid"]] = rel
                if not (bdir / rel).exists():
                    to_fetch.append(rel)
            if to_fetch:
                _rsync_batch(to_fetch, bdir)
            uc1_retries: dict[str, str] = {}
            for w_item in batch_arg:
                did = w_item["docid"]
                if not (bdir / d2r[did]).exists():
                    alt = alt_uc1_docid(did)
                    if alt:
                        uc1_retries[did] = htid_to_ef2_path(alt)
            if uc1_retries:
                _rsync_batch(list(uc1_retries.values()), bdir)
                for did, alt_rel in uc1_retries.items():
                    if (bdir / alt_rel).exists():
                        d2r[did] = alt_rel
            return bdir, d2r, time.perf_counter() - t_dl0

        try:
            num_batches = (len(pending) + batch_size - 1) // batch_size
            next_dl_fut = (
                dl_executor.submit(_fetch_batch_dir, 0, pending[0:batch_size])
                if num_batches > 0
                else None
            )
            for b_idx in range(num_batches):
                batch = pending[b_idx * batch_size : (b_idx + 1) * batch_size]
                batch_dir, doc_to_rel, dl_s = next_dl_fut.result()  # type: ignore[union-attr]
                # Immediately kick off background rsync prefetch for the NEXT batch while CPU processes this one
                if b_idx + 1 < num_batches:
                    next_batch = pending[(b_idx + 1) * batch_size : (b_idx + 2) * batch_size]
                    next_dl_fut = dl_executor.submit(_fetch_batch_dir, b_idx + 1, next_batch)
                else:
                    next_dl_fut = None

                tasks: list[tuple[str, str]] = []
                meta_by_id: dict[str, dict[str, Any]] = {}
                now_iso = dt.datetime.now(dt.timezone.utc).isoformat()
                missing_rows: list[tuple[str, str, str]] = []

                for w in batch:
                    did = w["docid"]
                    fp = batch_dir / doc_to_rel[did]
                    if fp.exists():
                        tasks.append((did, str(fp)))
                        meta_by_id[did] = w
                    else:
                        missing_rows.append((did, "missing_on_ef2_rsync", now_iso))

                t_proc0 = time.perf_counter()
                parsed_results = (
                    list(executor.map(_parse_ef2_volume_worker, tasks, chunksize=4))
                    if executor is not None
                    else [_parse_ef2_volume_worker(t) for t in tasks]
                )

                work_inserts: list[tuple[Any, ...]] = []
                lang_inserts: list[tuple[Any, ...]] = []

                for res_item in parsed_results:
                    if res_item is None:
                        continue
                    did, page_count, raw_body_tokens, tok_counter = res_item
                    w = meta_by_id[did]
                    if not tok_counter:
                        missing_rows.append((did, "empty_body_tokens", now_iso))
                        continue

                    work_total_tokens = sum(tok_counter.values())
                    work_content_tokens = 0
                    ocr_fixed_tokens = 0
                    lemmas_seen: set[str] = set()
                    depth_classified: dict[str, list[int]] = {d: [0, 0] for d in DEPTHS}
                    med_subfam_all: Counter[str] = Counter()
                    med_subfam_con: Counter[str] = Counter()
                    med_lang_all: Counter[str] = Counter()
                    med_lang_con: Counter[str] = Counter()
                    work_langs: dict[tuple[str, str], list[Any]] = {}

                    for (surface, ptb_tag), cnt in tok_counter.items():
                        lemma, upos, is_stop, was_ocr, res = resolver.resolve(surface, ptb_tag)
                        lemmas_seen.add(lemma)
                        if not is_stop:
                            work_content_tokens += cnt
                        if was_ocr:
                            ocr_fixed_tokens += cnt
                        if res is None:
                            continue

                        depths_map = res["depths"]
                        for d, info in depths_map.items():
                            depth_classified[d][0] += cnt
                            if not is_stop:
                                depth_classified[d][1] += cnt
                            if d in lang_depths_to_store:
                                ul = info["ultimate_lang"]
                                wl_key = (d, ul)
                                wl_entry = work_langs.get(wl_key)
                                if wl_entry is None:
                                    wl_entry = [0, 0, set(), info["branch_subfamily"]]
                                    work_langs[wl_key] = wl_entry
                                wl_entry[0] += cnt
                                if not is_stop:
                                    wl_entry[1] += cnt
                                wl_entry[2].add(lemma)

                            if d == "medieval":
                                med_subfam_all[info["subfamily"]] += cnt
                                med_lang_all[info["language_name"]] += cnt
                                if not is_stop:
                                    med_subfam_con[info["subfamily"]] += cnt
                                    med_lang_con[info["language_name"]] += cnt

                    work_stop_tokens = work_total_tokens - work_content_tokens
                    med_cls_all = max(1, depth_classified["medieval"][0])
                    med_cls_con = max(1, depth_classified["medieval"][1])
                    classified_pct = (depth_classified["medieval"][0] / max(1, work_total_tokens)) * 100.0

                    work_inserts.append(
                        (
                            did,
                            w["tier"],
                            int(w["in_manual"]),
                            int(w["in_weighted"]),
                            int(w["in_freq_reprinted"]),
                            w["title"],
                            w["author"],
                            w["gender"],
                            w["nationality"],
                            w["place"],
                            w["pub_region"],
                            w["pub_year"],
                            w["inferred_date"],
                            w["first_pub"],
                            w["latest_comp"],
                            w["category"],
                            w["nonficprob"],
                            w["juvenileprob"],
                            w["allcopiesofwork"],
                            w["copiesin25yrs"],
                            page_count,
                            raw_body_tokens,
                            work_total_tokens,
                            work_content_tokens,
                            work_stop_tokens,
                            len(lemmas_seen),
                            ocr_fixed_tokens,
                            classified_pct,
                            depth_classified["modern"][0],
                            depth_classified["medieval"][0],
                            depth_classified["classical"][0],
                            depth_classified["deep"][0],
                            work_total_tokens - depth_classified["medieval"][0],
                            depth_classified["medieval"][1],
                            (med_subfam_all["Germanic"] / med_cls_all) * 100.0,
                            (med_subfam_all["Latinate"] / med_cls_all) * 100.0,
                            (med_subfam_all["Hellenic"] / med_cls_all) * 100.0,
                            (med_subfam_all["Celtic"] / med_cls_all) * 100.0,
                            (med_subfam_all["Semitic"] / med_cls_all) * 100.0,
                            (med_subfam_con["Germanic"] / med_cls_con) * 100.0,
                            (med_subfam_con["Latinate"] / med_cls_con) * 100.0,
                            (med_subfam_con["Hellenic"] / med_cls_con) * 100.0,
                            (med_lang_all["Old English"] / med_cls_all) * 100.0,
                            (med_lang_all["Old Norse"] / med_cls_all) * 100.0,
                            (med_lang_all["Old French"] / med_cls_all) * 100.0,
                            (med_lang_all["Latin"] / med_cls_all) * 100.0,
                            (med_lang_all["Ancient Greek"] / med_cls_all) * 100.0,
                            (med_lang_con["Old English"] / med_cls_con) * 100.0,
                            (med_lang_con["Old Norse"] / med_cls_con) * 100.0,
                            (med_lang_con["Old French"] / med_cls_con) * 100.0,
                            (med_lang_con["Latin"] / med_cls_con) * 100.0,
                            (med_lang_con["Ancient Greek"] / med_cls_con) * 100.0,
                            now_iso,
                        )
                    )

                    for (d, ul), (all_c, con_c, lem_set, branch_sf) in work_langs.items():
                        lm = resolver.lex.get_lang_meta(ul)
                        lang_inserts.append(
                            (
                                did,
                                d,
                                ul,
                                lm["language_name"],
                                lm["subfamily"],
                                branch_sf,
                                lm["top_family"],
                                all_c,
                                con_c,
                                len(lem_set),
                            )
                        )

                    session_done += 1
                    session_tokens += work_total_tokens

                with chk_con:
                    if work_inserts:
                        chk_con.executemany(
                            """
                            INSERT OR REPLACE INTO works_etymology VALUES (
                                ?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,
                                ?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?
                            )
                            """,
                            work_inserts,
                        )
                    if lang_inserts:
                        chk_con.executemany(
                            """
                            INSERT OR REPLACE INTO work_language_counts VALUES (?,?,?,?,?,?,?,?,?,?)
                            """,
                            lang_inserts,
                        )
                    if missing_rows:
                        chk_con.executemany(
                            "INSERT OR REPLACE INTO skipped_volumes VALUES (?,?,?)",
                            missing_rows,
                        )

                if not keep_ef and batch_dir.exists():
                    shutil.rmtree(batch_dir, ignore_errors=True)

                proc_s = time.perf_counter() - t_proc0
                elapsed = max(0.001, time.perf_counter() - t0)
                total_done_now = len(done_ids) + session_done
                rate_vols = session_done / elapsed
                rem = len(pending) - (b_idx + 1) * batch_size
                eta_m = max(0.0, rem / max(0.001, rate_vols) / 60.0)
                print(
                    f"[batch {b_idx + 1}/{num_batches}] +{len(work_inserts)} ok, +{len(missing_rows)} skip | "
                    f"total={total_done_now:,}/{len(worklist):,} | "
                    f"dl={dl_s:.1f}s proc={proc_s:.1f}s | "
                    f"tokens={session_tokens:,} | cache={len(resolver._resolved_cache):,} | "
                    f"rate={rate_vols:.1f} vol/s | ETA={eta_m:.1f}m",
                    flush=True,
                )

                if export_every_batches > 0 and ((b_idx + 1) % export_every_batches == 0):
                    export_htrc_parquets(checkpoint_db, output_dir, etym_db_fp, subset)
        finally:
            dl_executor.shutdown(wait=True)
            if executor is not None:
                executor.shutdown(wait=True)
            if not keep_ef and scratch_dir.exists():
                shutil.rmtree(scratch_dir, ignore_errors=True)

        return export_htrc_parquets(checkpoint_db, output_dir, etym_db_fp, subset)
    finally:
        chk_con.close()
        etym_con.close()
