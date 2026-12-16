"""
Batch macro-etymological analysis over pre-annotated Corpus-DB v2 SpaCy Parquet tokens.

Reads ONLY the lightweight token columns (`division`, `text`, `lemma`, `pos`, `is_stop`,
`is_alpha`) from Corpus-DB's versioned SpaCy Parquet blobs — skipping SpaCy completely —
and resolves every unique `(word, pos)` once across the entire corpus using a shared
cross-document cache.

Emits four versioned, DuckDB/Pandas/R-ready Apache Parquet datasets:
  1. `works_etymology_summary.parquet`   — 1 row per work (metadata, totals, per-depth %s)
  2. `work_derivation_chains.parquet`    — 1 row per (work_id, raw_chain) with all-4-depth
                                           resolutions & token/content/type counts
  3. `work_language_counts.parquet`      — 1 row per (work_id, depth, ultimate_lang_code)
                                           with full family & Glottolog metadata
  4. `corpus_etymology_lexicon.parquet`  — 1 row per unique (word, pos) across the corpus
  5. `etymology_manifest.json`           — exact provenance & versioning metadata
"""

from __future__ import annotations

import datetime as dt
import json
import sqlite3
import time
from collections import Counter
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq

from .main import Analysis, get_db_path
from .web_cache import get_db_fingerprint

DEPTHS = ("modern", "medieval", "classical", "deep")


class _LexiconResolver:
    """
    Wraps Analysis's exact Wiktionary/Glottolog resolution logic across all 4 historical
    depths with a persistent cross-corpus `(word, pos)` cache so each unique `(word, pos)`
    is queried in SQLite at most once across 14,000+ novels.
    """

    def __init__(self, conn: sqlite3.Connection, lang: str = "eng"):
        self.conn = conn
        self.lang = lang
        self.resolvers: dict[str, Analysis] = {}
        for d in DEPTHS:
            a = object.__new__(Analysis)
            a.text = ""
            a.lang = lang
            a.conn = conn
            a.c = conn.cursor()
            a.current = d == "modern"
            a.depth = d
            a.grouping = "subfamily"
            a.exclude_stopwords = False
            a.progress_callback = None
            a.show_progress = False
            a.language_counts = Counter()
            a.family_paths = []
            a.glottolog_cache = {}
            a.iso_to_glottocodes_list = {}
            a.pycountry_cache = {}
            a.doc = None
            a.etymologies = {}
            a.ultimate_etymologies = {}
            a.etymology_texts = {}
            a.etym_cache = {}
            a.etym_text_map = {}
            a._load_glottolog_cache()
            a._load_pycountry_cache()
            self.resolvers[d] = a

        # (word, pos) -> resolved dict or None
        self.cache: dict[tuple[str, str], dict[str, Any] | None] = {}
        # Language metadata memo: lang_code -> metadata dict
        self._lang_meta_cache: dict[str, dict[str, Any]] = {}
        # Full raw chain metadata memo: raw_chain -> per-depth resolved dict
        self.chain_meta: dict[str, dict[str, Any]] = {}

    def get_lang_meta(self, lang_code: str) -> dict[str, Any]:
        cached = self._lang_meta_cache.get(lang_code)
        if cached is not None:
            return cached
        ref = self.resolvers["medieval"]
        yrs = ref.get_language_years(lang_code)
        meta = {
            "language_name": ref._get_language_name(lang_code),
            "subfamily": ref._get_subfamily(lang_code),
            "top_family": ref._get_top_family(lang_code),
            "family_path": ref._get_family(lang_code),
            "first_year": yrs[0] if yrs else None,
            "last_year": yrs[1] if yrs else None,
        }
        self._lang_meta_cache[lang_code] = meta
        return meta

    def resolve_word_pos(self, word: str, pos: str) -> dict[str, Any] | None:
        key = (word, pos)
        if key in self.cache:
            return self.cache[key]

        # Resolve deep first to obtain the richest/fullest raw derivation chain
        deep_a = self.resolvers["deep"]
        deep_chains = deep_a._fetch_word_etymologies(word, pos=pos)
        raw_chain = deep_a._get_ultimate_etymology(deep_chains) if deep_chains else None

        per_depth: dict[str, dict[str, Any]] = {}
        any_found = False
        for d in DEPTHS:
            a = self.resolvers[d]
            chains = deep_chains if d == "deep" else a._fetch_word_etymologies(word, pos=pos)
            if not chains:
                continue
            ult_chain = raw_chain if d == "deep" else a._get_ultimate_etymology(chains)
            if not ult_chain:
                continue
            ult_lang = ult_chain.split(" > ")[-1]
            meta = self.get_lang_meta(ult_lang)
            branch_sf = a._resolve_branch_subfamily(ult_chain, ult_lang)
            per_depth[d] = {
                "chain": ult_chain,
                "ultimate_lang": ult_lang,
                "language_name": meta["language_name"],
                "subfamily": meta["subfamily"],
                "branch_subfamily": branch_sf,
                "top_family": meta["top_family"],
                "family_path": meta["family_path"],
                "first_year": meta["first_year"],
                "last_year": meta["last_year"],
            }
            any_found = True

        if not any_found:
            self.cache[key] = None
            return None

        # Fallback raw_chain if deep didn't yield one (rare edge case)
        if not raw_chain:
            for d in ("classical", "medieval", "modern"):
                if d in per_depth:
                    raw_chain = per_depth[d]["chain"]
                    break

        entry = {
            "raw_chain": raw_chain or "",
            "depths": per_depth,
        }
        self.cache[key] = entry

        if raw_chain and raw_chain not in self.chain_meta:
            med = per_depth.get("medieval") or next(iter(per_depth.values()))
            self.chain_meta[raw_chain] = {
                "modern_lang": per_depth["modern"]["ultimate_lang"] if "modern" in per_depth else None,
                "medieval_lang": per_depth["medieval"]["ultimate_lang"] if "medieval" in per_depth else None,
                "classical_lang": per_depth["classical"]["ultimate_lang"] if "classical" in per_depth else None,
                "deep_lang": per_depth["deep"]["ultimate_lang"] if "deep" in per_depth else None,
                "medieval_language_name": med["language_name"],
                "medieval_subfamily": med["subfamily"],
                "medieval_branch_subfamily": med["branch_subfamily"],
                "medieval_top_family": med["top_family"],
                "medieval_family_path": med["family_path"],
                "medieval_first_year": med["first_year"],
                "medieval_last_year": med["last_year"],
            }
        return entry


def _is_valid_word_token(text: str, pos: str, is_alpha: bool) -> bool:
    if not text or not is_alpha:
        return False
    if pos in ("PROPN", "PUNCT", "SPACE", "NUM", "SYM", "X"):
        return False
    return True


def _choose_resolution(
    resolver: _LexiconResolver,
    clean_lemma: str,
    clean_text: str,
    pos: str,
) -> tuple[tuple[str, str], dict[str, Any] | None]:
    """Matches Analysis._analyze()'s exact lemma vs surface-form preference."""
    res_lemma = resolver.resolve_word_pos(clean_lemma, pos)
    if res_lemma is not None and clean_lemma == clean_text:
        return (clean_lemma, pos), res_lemma

    res_text = resolver.resolve_word_pos(clean_text, pos) if clean_text != clean_lemma else res_lemma
    if res_lemma is not None and res_text is None:
        return (clean_lemma, pos), res_lemma
    if res_text is not None:
        if res_lemma is not None and not clean_text.endswith("ied"):
            return (clean_lemma, pos), res_lemma
        return (clean_text, pos), res_text
    return (clean_lemma, pos), None


def run_corpus_batch(
    snapshot_dir: Path,
    annotations_dir: Path,
    output_dir: Path,
    db_path: Path | None = None,
    run_id: str | None = None,
    bodymatter_only: bool = True,
    limit: int | None = None,
    lang: str = "eng",
) -> dict[str, Any]:
    """
    Runs full-granularity macro-etymological analysis over all annotated manifestations
    in `annotations_dir/annotations.sqlite` and exports Parquet datasets to `output_dir`.
    """
    snapshot_dir = Path(snapshot_dir).resolve()
    annotations_dir = Path(annotations_dir).resolve()
    output_dir = Path(output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    if db_path is None:
        db_path = get_db_path()
    if not db_path.exists():
        raise FileNotFoundError(f"Etymology database not found at {db_path}")

    ann_db = annotations_dir / "annotations.sqlite"
    meta_db = snapshot_dir / "meta.sqlite"
    if not ann_db.exists():
        raise FileNotFoundError(f"annotations.sqlite not found at {ann_db}")
    if not meta_db.exists():
        raise FileNotFoundError(f"meta.sqlite not found at {meta_db}")

    ann_con = sqlite3.connect(f"file:{ann_db}?mode=ro", uri=True)
    meta_con = sqlite3.connect(f"file:{meta_db}?mode=ro", uri=True)
    etym_con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)

    try:
        if run_id is None:
            row = ann_con.execute(
                "SELECT run_id, tool_version, model_name, model_version FROM annotation_runs ORDER BY created_at DESC LIMIT 1"
            ).fetchone()
        else:
            row = ann_con.execute(
                "SELECT run_id, tool_version, model_name, model_version FROM annotation_runs WHERE run_id = ?",
                (run_id,),
            ).fetchone()
        if row is None:
            raise RuntimeError("No annotation run found in annotations.sqlite")
        selected_run_id, spacy_ver, spacy_model, spacy_model_ver = row

        manif_rows = ann_con.execute(
            """
            SELECT manifestation_id, work_id, tokens_blob_sha256, token_count
            FROM manifestation_annotations
            WHERE run_id = ?
            ORDER BY work_id
            """,
            (selected_run_id,),
        ).fetchall()
        if limit is not None:
            manif_rows = manif_rows[:limit]

        # Preload work metadata map from meta.sqlite
        work_meta: dict[str, dict[str, Any]] = {}
        for wid, title, pub_year, author, wc in meta_con.execute(
            """
            SELECT w.work_id, w.title, w.original_pub_year,
                   COALESCE((SELECT GROUP_CONCAT(a.name, '; ')
                             FROM work_agents wa JOIN agents a ON a.agent_id = wa.agent_id
                             WHERE wa.work_id = w.work_id AND wa.role = 'creator'), ''),
                   COALESCE((SELECT m.word_count FROM manifestations m WHERE m.manifestation_id = w.best_manifestation_id), 0)
            FROM works w
            """
        ):
            work_meta[wid] = {
                "title": title or "",
                "pub_year": pub_year,
                "author": author or "",
                "word_count": wc or 0,
            }

        resolver = _LexiconResolver(etym_con, lang=lang)
        blobs_root = annotations_dir / "blobs"

        summary_rows: list[dict[str, Any]] = []
        chain_rows: list[dict[str, Any]] = []
        lang_rows: list[dict[str, Any]] = []

        # Corpus-wide lexicon stats: (word, pos) -> [total_tokens, doc_count]
        lex_tok_counts: Counter[tuple[str, str]] = Counter()
        lex_doc_counts: Counter[tuple[str, str]] = Counter()

        t0 = time.perf_counter()
        total_word_tokens_all = 0

        for idx, (mid, wid, blob_sha, _raw_tok_count) in enumerate(manif_rows, start=1):
            pq_path = blobs_root / blob_sha[:2] / f"{blob_sha}.parquet"
            if not pq_path.exists():
                continue

            tbl = pq.read_table(
                pq_path,
                columns=["division", "text", "lemma", "pos", "is_stop", "is_alpha"],
            )
            divs = tbl["division"].to_pylist()
            texts = tbl["text"].to_pylist()
            lemmas = tbl["lemma"].to_pylist()
            poss = tbl["pos"].to_pylist()
            stops = tbl["is_stop"].to_pylist()
            alphas = tbl["is_alpha"].to_pylist()

            # Check if bodymatter exists in this manifestation; if not, fall back to all divisions
            has_body = any(d == "bodymatter" for d in divs) if bodymatter_only else False

            # Aggregate unique (clean_lemma, clean_text, pos, is_stop) -> count
            tok_counter: Counter[tuple[str, str, str, bool]] = Counter()
            for d, txt, lem, pos, is_stop, is_alpha in zip(divs, texts, lemmas, poss, stops, alphas):
                if bodymatter_only and has_body and d != "bodymatter":
                    continue
                if not _is_valid_word_token(txt, pos, is_alpha):
                    continue
                clean_text = txt.rstrip(".").lower()
                clean_lemma = (lem or txt).rstrip(".").lower()
                if not clean_text:
                    continue
                tok_counter[(clean_lemma, clean_text, pos, bool(is_stop))] += 1

            work_total_tokens = sum(tok_counter.values())
            work_content_tokens = sum(c for (_, _, _, st), c in tok_counter.items() if not st)
            work_stop_tokens = work_total_tokens - work_content_tokens
            unique_lemmas = len({lem for (lem, _, _, _) in tok_counter.keys()})
            total_word_tokens_all += work_total_tokens

            # Per-work raw chain counts: raw_chain -> [all_cnt, content_cnt, set(lemmas)]
            work_chains: dict[str, list[Any]] = {}
            # Per-work (depth, ultimate_lang) -> [all_cnt, content_cnt, set(lemmas), branch_sf]
            work_langs: dict[tuple[str, str], list[Any]] = {}
            # Per-depth classified totals: depth -> [all_classified, content_classified]
            depth_classified: dict[str, list[int]] = {d: [0, 0] for d in DEPTHS}
            # Per-depth subfamily & key language counts for summary table
            med_subfam_all: Counter[str] = Counter()
            med_subfam_content: Counter[str] = Counter()
            med_lang_all: Counter[str] = Counter()
            med_lang_content: Counter[str] = Counter()

            seen_lex_keys_in_doc: set[tuple[str, str]] = set()

            for (clean_lemma, clean_text, pos, is_stop), cnt in tok_counter.items():
                chosen_key, res = _choose_resolution(resolver, clean_lemma, clean_text, pos)
                lex_tok_counts[chosen_key] += cnt
                seen_lex_keys_in_doc.add(chosen_key)

                if res is None:
                    continue

                raw_chain = res["raw_chain"]
                if raw_chain:
                    wc_entry = work_chains.get(raw_chain)
                    if wc_entry is None:
                        wc_entry = [0, 0, set()]
                        work_chains[raw_chain] = wc_entry
                    wc_entry[0] += cnt
                    if not is_stop:
                        wc_entry[1] += cnt
                    wc_entry[2].add(clean_lemma)

                depths_map = res["depths"]
                for d, info in depths_map.items():
                    depth_classified[d][0] += cnt
                    if not is_stop:
                        depth_classified[d][1] += cnt

                    ul = info["ultimate_lang"]
                    wl_key = (d, ul)
                    wl_entry = work_langs.get(wl_key)
                    if wl_entry is None:
                        wl_entry = [0, 0, set(), info["branch_subfamily"]]
                        work_langs[wl_key] = wl_entry
                    wl_entry[0] += cnt
                    if not is_stop:
                        wl_entry[1] += cnt
                    wl_entry[2].add(clean_lemma)

                    if d == "medieval":
                        med_subfam_all[info["subfamily"]] += cnt
                        med_lang_all[info["language_name"]] += cnt
                        if not is_stop:
                            med_subfam_content[info["subfamily"]] += cnt
                            med_lang_content[info["language_name"]] += cnt

            for lk in seen_lex_keys_in_doc:
                lex_doc_counts[lk] += 1

            wm = work_meta.get(wid, {"title": "", "pub_year": None, "author": "", "word_count": 0})
            med_cls_all = max(1, depth_classified["medieval"][0])
            med_cls_con = max(1, depth_classified["medieval"][1])

            summary_rows.append(
                {
                    "work_id": wid,
                    "manifestation_id": mid,
                    "title": wm["title"],
                    "author": wm["author"],
                    "pub_year": wm["pub_year"],
                    "word_count": wm["word_count"],
                    "total_word_tokens": work_total_tokens,
                    "content_word_tokens": work_content_tokens,
                    "stopword_tokens": work_stop_tokens,
                    "unique_lemmas": unique_lemmas,
                    "modern_classified": depth_classified["modern"][0],
                    "medieval_classified": depth_classified["medieval"][0],
                    "classical_classified": depth_classified["classical"][0],
                    "deep_classified": depth_classified["deep"][0],
                    "medieval_unclassified": work_total_tokens - depth_classified["medieval"][0],
                    "medieval_content_classified": depth_classified["medieval"][1],
                    "germanic_pct": (med_subfam_all["Germanic"] / med_cls_all) * 100.0,
                    "latinate_pct": (med_subfam_all["Latinate"] / med_cls_all) * 100.0,
                    "hellenic_pct": (med_subfam_all["Hellenic"] / med_cls_all) * 100.0,
                    "germanic_content_pct": (med_subfam_content["Germanic"] / med_cls_con) * 100.0,
                    "latinate_content_pct": (med_subfam_content["Latinate"] / med_cls_con) * 100.0,
                    "old_english_pct": (med_lang_all["Old English"] / med_cls_all) * 100.0,
                    "old_norse_pct": (med_lang_all["Old Norse"] / med_cls_all) * 100.0,
                    "old_french_pct": (med_lang_all["Old French"] / med_cls_all) * 100.0,
                    "latin_pct": (med_lang_all["Latin"] / med_cls_all) * 100.0,
                    "ancient_greek_pct": (med_lang_all["Ancient Greek"] / med_cls_all) * 100.0,
                    "old_english_content_pct": (med_lang_content["Old English"] / med_cls_con) * 100.0,
                    "old_french_content_pct": (med_lang_content["Old French"] / med_cls_con) * 100.0,
                    "latin_content_pct": (med_lang_content["Latin"] / med_cls_con) * 100.0,
                }
            )

            for raw_chain, (all_c, con_c, lem_set) in work_chains.items():
                cm = resolver.chain_meta.get(raw_chain, {})
                chain_rows.append(
                    {
                        "work_id": wid,
                        "manifestation_id": mid,
                        "raw_chain": raw_chain,
                        "modern_lang": cm.get("modern_lang"),
                        "medieval_lang": cm.get("medieval_lang"),
                        "classical_lang": cm.get("classical_lang"),
                        "deep_lang": cm.get("deep_lang"),
                        "medieval_language_name": cm.get("medieval_language_name"),
                        "medieval_subfamily": cm.get("medieval_subfamily"),
                        "medieval_branch_subfamily": cm.get("medieval_branch_subfamily"),
                        "medieval_top_family": cm.get("medieval_top_family"),
                        "medieval_family_path": cm.get("medieval_family_path"),
                        "medieval_first_year": cm.get("medieval_first_year"),
                        "medieval_last_year": cm.get("medieval_last_year"),
                        "token_count": all_c,
                        "content_token_count": con_c,
                        "unique_lemma_count": len(lem_set),
                    }
                )

            for (d, ul), (all_c, con_c, lem_set, branch_sf) in work_langs.items():
                lm = resolver.get_lang_meta(ul)
                lang_rows.append(
                    {
                        "work_id": wid,
                        "manifestation_id": mid,
                        "depth": d,
                        "ultimate_lang_code": ul,
                        "language_name": lm["language_name"],
                        "subfamily": lm["subfamily"],
                        "branch_subfamily": branch_sf,
                        "top_family": lm["top_family"],
                        "family_path": lm["family_path"],
                        "first_year": lm["first_year"],
                        "last_year": lm["last_year"],
                        "token_count": all_c,
                        "content_token_count": con_c,
                        "unique_type_count": len(lem_set),
                    }
                )

            if idx % 25 == 0 or idx == len(manif_rows):
                elapsed = max(0.001, time.perf_counter() - t0)
                print(
                    f"[{idx}/{len(manif_rows)}] {mid} ({wm['title'][:38]}) | "
                    f"tokens={total_word_tokens_all:,} ({total_word_tokens_all / elapsed:,.0f} tok/s) | "
                    f"lexicon_cache={len(resolver.cache):,}",
                    flush=True,
                )

        # Build corpus-wide lexicon table
        lexicon_rows: list[dict[str, Any]] = []
        for (w, pos), tot_cnt in lex_tok_counts.most_common():
            res = resolver.cache.get((w, pos))
            depths_map = res["depths"] if res else {}
            lexicon_rows.append(
                {
                    "word": w,
                    "pos": pos,
                    "corpus_token_count": tot_cnt,
                    "doc_count": lex_doc_counts[(w, pos)],
                    "is_classified": res is not None,
                    "raw_chain": res["raw_chain"] if res else None,
                    "modern_lang": depths_map["modern"]["ultimate_lang"] if "modern" in depths_map else None,
                    "medieval_lang": depths_map["medieval"]["ultimate_lang"] if "medieval" in depths_map else None,
                    "classical_lang": depths_map["classical"]["ultimate_lang"] if "classical" in depths_map else None,
                    "deep_lang": depths_map["deep"]["ultimate_lang"] if "deep" in depths_map else None,
                    "medieval_subfamily": depths_map["medieval"]["subfamily"] if "medieval" in depths_map else None,
                    "medieval_top_family": depths_map["medieval"]["top_family"] if "medieval" in depths_map else None,
                }
            )

        db_fp = get_db_fingerprint(db_path)
        now_iso = dt.datetime.now(dt.timezone.utc).isoformat()
        pq_meta = {
            b"macroetym.etymology_db_fingerprint": db_fp.encode("utf-8"),
            b"macroetym.spacy_run_id": selected_run_id.encode("utf-8"),
            b"macroetym.spacy_version": str(spacy_ver).encode("utf-8"),
            b"macroetym.spacy_model": f"{spacy_model}-{spacy_model_ver}".encode("utf-8"),
            b"macroetym.bodymatter_only": str(bodymatter_only).lower().encode("utf-8"),
            b"macroetym.created_at": now_iso.encode("utf-8"),
        }

        def write_records(records: list[dict[str, Any]], filename: str) -> Path:
            dest = output_dir / filename
            tbl = pa.Table.from_pylist(records)
            tbl = tbl.replace_schema_metadata(pq_meta)
            pq.write_table(tbl, dest, compression="zstd", compression_level=6, use_dictionary=True)
            return dest

        p_summary = write_records(summary_rows, "works_etymology_summary.parquet")
        p_chains = write_records(chain_rows, "work_derivation_chains.parquet")
        p_langs = write_records(lang_rows, "work_language_counts.parquet")
        p_lex = write_records(lexicon_rows, "corpus_etymology_lexicon.parquet")

        manifest = {
            "created_at": now_iso,
            "etymology_db_fingerprint": db_fp,
            "spacy_run_id": selected_run_id,
            "spacy_version": spacy_ver,
            "spacy_model": spacy_model,
            "spacy_model_version": spacy_model_ver,
            "bodymatter_only": bodymatter_only,
            "works_analyzed": len(summary_rows),
            "total_word_tokens": total_word_tokens_all,
            "unique_word_pos_types": len(lexicon_rows),
            "chain_rows": len(chain_rows),
            "language_rows": len(lang_rows),
            "files": {
                "works_etymology_summary": p_summary.name,
                "work_derivation_chains": p_chains.name,
                "work_language_counts": p_langs.name,
                "corpus_etymology_lexicon": p_lex.name,
            },
        }
        (output_dir / "etymology_manifest.json").write_text(
            json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
        )
        return manifest
    finally:
        ann_con.close()
        meta_con.close()
        etym_con.close()
