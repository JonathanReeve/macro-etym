"""
Batch macro-etymological analysis over pre-annotated Corpus-DB v2 SpaCy Parquet tokens.

Reads ONLY the lightweight token columns (`division`, `text`, `lemma`, `pos`, `is_stop`,
`is_alpha`) from Corpus-DB's versioned SpaCy Parquet blobs — skipping SpaCy completely —
counts per-work `(lemma, text, pos, is_stop)` in parallel worker processes, resolves every
unique `(word, pos)` once across the entire corpus using a shared cross-document cache,
and streams full-granularity outputs via `pq.ParquetWriter` so 14,500+ novels (1.5B+
tokens) finish in a few minutes with < 1.5 GB RAM.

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

import concurrent.futures
import datetime as dt
import json
import os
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

CHAIN_SCHEMA = pa.schema(
    [
        pa.field("work_id", pa.string()),
        pa.field("manifestation_id", pa.string()),
        pa.field("raw_chain", pa.string()),
        pa.field("modern_lang", pa.string()),
        pa.field("medieval_lang", pa.string()),
        pa.field("classical_lang", pa.string()),
        pa.field("deep_lang", pa.string()),
        pa.field("medieval_language_name", pa.string()),
        pa.field("medieval_subfamily", pa.string()),
        pa.field("medieval_branch_subfamily", pa.string()),
        pa.field("medieval_top_family", pa.string()),
        pa.field("medieval_family_path", pa.string()),
        pa.field("medieval_first_year", pa.int32()),
        pa.field("medieval_last_year", pa.int32()),
        pa.field("token_count", pa.int64()),
        pa.field("content_token_count", pa.int64()),
        pa.field("unique_lemma_count", pa.int32()),
    ]
)

LANG_SCHEMA = pa.schema(
    [
        pa.field("work_id", pa.string()),
        pa.field("manifestation_id", pa.string()),
        pa.field("depth", pa.string()),
        pa.field("ultimate_lang_code", pa.string()),
        pa.field("language_name", pa.string()),
        pa.field("subfamily", pa.string()),
        pa.field("branch_subfamily", pa.string()),
        pa.field("top_family", pa.string()),
        pa.field("family_path", pa.string()),
        pa.field("first_year", pa.int32()),
        pa.field("last_year", pa.int32()),
        pa.field("token_count", pa.int64()),
        pa.field("content_token_count", pa.int64()),
        pa.field("unique_type_count", pa.int32()),
    ]
)


class _LexiconResolver:
    """
    Wraps Analysis's exact Wiktionary/Glottolog resolution logic across all 4 historical
    depths with a persistent cross-corpus `(word, pos)` cache so each unique `(word, pos)`
    is queried in SQLite at most once across 14,500+ novels.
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

        self.cache: dict[tuple[str, str], dict[str, Any] | None] = {}
        self._lang_meta_cache: dict[str, dict[str, Any]] = {}
        self.chain_meta: dict[str, dict[str, Any]] = {}

    def get_lang_meta(self, lang_code: str) -> dict[str, Any]:
        cached = self._lang_meta_cache.get(lang_code)
        if cached is not None:
            return cached
        ref = self.resolvers["medieval"]
        yrs = ref.get_language_years(lang_code)
        raw_fp = ref._get_family(lang_code)
        if isinstance(raw_fp, (list, tuple)):
            family_path_str = " > ".join(str(x) for x in raw_fp if x)
        elif raw_fp is None:
            family_path_str = None
        else:
            family_path_str = str(raw_fp)
        meta = {
            "language_name": ref._get_language_name(lang_code),
            "subfamily": ref._get_subfamily(lang_code),
            "top_family": ref._get_top_family(lang_code),
            "family_path": family_path_str,
            "first_year": yrs[0] if yrs else None,
            "last_year": yrs[1] if yrs else None,
        }
        self._lang_meta_cache[lang_code] = meta
        return meta

    def resolve_word_pos(self, word: str, pos: str) -> dict[str, Any] | None:
        key = (word, pos)
        if key in self.cache:
            return self.cache[key]

        # Query deep first: if not found in Wiktionary at all, skip modern/medieval/classical (saves 3x SQLite queries on OCR/rare typos)
        deep_a = self.resolvers["deep"]
        deep_chains = deep_a._fetch_word_etymologies(word, pos=pos)
        if not deep_chains:
            self.cache[key] = None
            return None

        raw_chain = deep_a._get_ultimate_etymology(deep_chains)
        # medieval & classical share identical _fetch_word_etymologies logic (only _get_ultimate_etymology horizon differs)
        med_chains = self.resolvers["medieval"]._fetch_word_etymologies(word, pos=pos)
        mod_chains = self.resolvers["modern"]._fetch_word_etymologies(word, pos=pos)
        chains_by_depth = {
            "modern": mod_chains,
            "medieval": med_chains,
            "classical": med_chains,
            "deep": deep_chains,
        }

        per_depth: dict[str, dict[str, Any]] = {}
        any_found = False
        for d in DEPTHS:
            a = self.resolvers[d]
            chains = chains_by_depth[d]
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


def _count_parquet_tokens_worker(task: tuple[str, str, str, bool]) -> tuple[str, str, Counter] | None:
    """Stateless worker: reads 6 Parquet columns and returns a compact token Counter."""
    mid, wid, pq_path_str, bodymatter_only = task
    pq_path = Path(pq_path_str)
    if not pq_path.exists():
        return None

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

    if bodymatter_only:
        body_tok_cnt = sum(1 for d, a in zip(divs, alphas) if d == "bodymatter" and a)
        total_alpha_cnt = sum(1 for a in alphas if a)
        has_body = body_tok_cnt >= 1000 and body_tok_cnt >= 0.25 * max(1, total_alpha_cnt)
    else:
        has_body = False
    skip_pos = {"PROPN", "PUNCT", "SPACE", "NUM", "SYM", "X"}

    tok_counter: Counter[tuple[str, str, str, bool]] = Counter()
    if bodymatter_only and has_body:
        for d, txt, lem, pos, is_stop, is_alpha in zip(divs, texts, lemmas, poss, stops, alphas):
            if d != "bodymatter" or not is_alpha or pos in skip_pos or not txt:
                continue
            clean_text = txt.rstrip(".").lower()
            if not clean_text:
                continue
            clean_lemma = (lem or txt).rstrip(".").lower()
            tok_counter[(clean_lemma, clean_text, pos, bool(is_stop))] += 1
    else:
        for txt, lem, pos, is_stop, is_alpha in zip(texts, lemmas, poss, stops, alphas):
            if not is_alpha or pos in skip_pos or not txt:
                continue
            clean_text = txt.rstrip(".").lower()
            if not clean_text:
                continue
            clean_lemma = (lem or txt).rstrip(".").lower()
            tok_counter[(clean_lemma, clean_text, pos, bool(is_stop))] += 1

    return (mid, wid, tok_counter)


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
    workers: int | None = None,
    flush_every: int = 100,
) -> dict[str, Any]:
    """
    Runs full-granularity macro-etymological analysis over all annotated manifestations
    in `annotations_dir/annotations.sqlite` and streams Parquet datasets to `output_dir`.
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

    if workers is None:
        workers = max(1, min(6, (os.cpu_count() or 4) // 2))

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
        for wid, title, pub_year, author, author_gender, wc in meta_con.execute(
            """
            SELECT w.work_id, w.title, w.original_pub_year,
                   COALESCE((SELECT GROUP_CONCAT(a.name, '; ')
                             FROM work_agents wa JOIN agents a ON a.agent_id = wa.agent_id
                             WHERE wa.work_id = w.work_id AND wa.role = 'creator'), ''),
                   (SELECT a.gender
                    FROM work_agents wa JOIN agents a ON a.agent_id = wa.agent_id
                    WHERE wa.work_id = w.work_id AND wa.role = 'creator' AND a.gender IS NOT NULL
                    LIMIT 1),
                   COALESCE((SELECT m.word_count FROM manifestations m WHERE m.manifestation_id = w.best_manifestation_id), 0)
            FROM works w
            """
        ):
            work_meta[wid] = {
                "title": title or "",
                "pub_year": pub_year,
                "author": author or "",
                "author_gender": author_gender,
                "word_count": wc or 0,
            }

        resolver = _LexiconResolver(etym_con, lang=lang)
        blobs_root = annotations_dir / "blobs"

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

        p_summary = output_dir / "works_etymology_summary.parquet"
        p_chains = output_dir / "work_derivation_chains.parquet"
        p_langs = output_dir / "work_language_counts.parquet"
        p_lex = output_dir / "corpus_etymology_lexicon.parquet"

        chain_schema = CHAIN_SCHEMA.with_metadata(pq_meta)
        lang_schema = LANG_SCHEMA.with_metadata(pq_meta)
        chain_writer = pq.ParquetWriter(p_chains, chain_schema, compression="zstd", compression_level=6, use_dictionary=True)
        lang_writer = pq.ParquetWriter(p_langs, lang_schema, compression="zstd", compression_level=6, use_dictionary=True)

        summary_rows: list[dict[str, Any]] = []
        chain_buf: list[dict[str, Any]] = []
        lang_buf: list[dict[str, Any]] = []
        total_chain_rows = 0
        total_lang_rows = 0

        lex_tok_counts: Counter[tuple[str, str]] = Counter()
        lex_doc_counts: Counter[tuple[str, str]] = Counter()

        tasks = [
            (mid, wid, str(blobs_root / blob_sha[:2] / f"{blob_sha}.parquet"), bodymatter_only)
            for (mid, wid, blob_sha, _raw_tok_count) in manif_rows
        ]

        t0 = time.perf_counter()
        total_word_tokens_all = 0
        total_works = len(tasks)

        def flush_buffers() -> None:
            nonlocal total_chain_rows, total_lang_rows
            if chain_buf:
                chain_writer.write_table(pa.Table.from_pylist(chain_buf, schema=chain_schema))
                total_chain_rows += len(chain_buf)
                chain_buf.clear()
            if lang_buf:
                lang_writer.write_table(pa.Table.from_pylist(lang_buf, schema=lang_schema))
                total_lang_rows += len(lang_buf)
                lang_buf.clear()

        executor = (
            concurrent.futures.ProcessPoolExecutor(max_workers=workers)
            if workers > 1 and total_works > 1
            else None
        )
        def _bounded_results_iter():
            if executor is None:
                for t in tasks:
                    yield _count_parquet_tokens_worker(t)
                return
            from collections import deque
            max_in_flight = max(8, workers * 4)
            it = iter(tasks)
            pending = deque()
            for _ in range(max_in_flight):
                try:
                    pending.append(executor.submit(_count_parquet_tokens_worker, next(it)))
                except StopIteration:
                    break
            while pending:
                fut = pending.popleft()
                try:
                    pending.append(executor.submit(_count_parquet_tokens_worker, next(it)))
                except StopIteration:
                    pass
                yield fut.result()

        try:
            results_iter = _bounded_results_iter()

            for idx, counted in enumerate(results_iter, start=1):
                if counted is None:
                    continue
                mid, wid, tok_counter = counted

                work_total_tokens = sum(tok_counter.values())
                work_content_tokens = sum(c for (_, _, _, st), c in tok_counter.items() if not st)
                work_stop_tokens = work_total_tokens - work_content_tokens
                unique_lemmas = len({lem for (lem, _, _, _) in tok_counter.keys()})
                total_word_tokens_all += work_total_tokens

                work_chains: dict[str, list[Any]] = {}
                work_langs: dict[tuple[str, str], list[Any]] = {}
                depth_classified: dict[str, list[int]] = {d: [0, 0] for d in DEPTHS}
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

                wm = work_meta.get(
                    wid,
                    {"title": "", "pub_year": None, "author": "", "author_gender": None, "word_count": 0},
                )
                med_cls_all = max(1, depth_classified["medieval"][0])
                med_cls_con = max(1, depth_classified["medieval"][1])

                summary_rows.append(
                    {
                        "work_id": wid,
                        "manifestation_id": mid,
                        "title": wm["title"],
                        "author": wm["author"],
                        "author_gender": wm["author_gender"],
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
                        "celtic_pct": (med_subfam_all["Celtic"] / med_cls_all) * 100.0,
                        "semitic_pct": (med_subfam_all["Semitic"] / med_cls_all) * 100.0,
                        "germanic_content_pct": (med_subfam_content["Germanic"] / med_cls_con) * 100.0,
                        "latinate_content_pct": (med_subfam_content["Latinate"] / med_cls_con) * 100.0,
                        "hellenic_content_pct": (med_subfam_content["Hellenic"] / med_cls_con) * 100.0,
                        "old_english_pct": (med_lang_all["Old English"] / med_cls_all) * 100.0,
                        "old_norse_pct": (med_lang_all["Old Norse"] / med_cls_all) * 100.0,
                        "old_french_pct": (med_lang_all["Old French"] / med_cls_all) * 100.0,
                        "latin_pct": (med_lang_all["Latin"] / med_cls_all) * 100.0,
                        "ancient_greek_pct": (med_lang_all["Ancient Greek"] / med_cls_all) * 100.0,
                        "old_english_content_pct": (med_lang_content["Old English"] / med_cls_con) * 100.0,
                        "old_norse_content_pct": (med_lang_content["Old Norse"] / med_cls_con) * 100.0,
                        "old_french_content_pct": (med_lang_content["Old French"] / med_cls_con) * 100.0,
                        "latin_content_pct": (med_lang_content["Latin"] / med_cls_con) * 100.0,
                        "ancient_greek_content_pct": (med_lang_content["Ancient Greek"] / med_cls_con) * 100.0,
                    }
                )

                for raw_chain, (all_c, con_c, lem_set) in work_chains.items():
                    cm = resolver.chain_meta.get(raw_chain, {})
                    chain_buf.append(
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
                    lang_buf.append(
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

                if idx % flush_every == 0 or idx == total_works:
                    flush_buffers()
                    elapsed = max(0.001, time.perf_counter() - t0)
                    rate = idx / elapsed
                    eta_s = (total_works - idx) / max(0.001, rate)
                    print(
                        f"[{idx}/{total_works}] {mid} ({wm['title'][:36]}) | "
                        f"tokens={total_word_tokens_all:,} ({total_word_tokens_all / elapsed:,.0f} tok/s) | "
                        f"lexicon={len(resolver.cache):,} | ETA={eta_s:.0f}s",
                        flush=True,
                    )
        finally:
            flush_buffers()
            chain_writer.close()
            lang_writer.close()
            if executor is not None:
                executor.shutdown(wait=True)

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

        summary_tbl = pa.Table.from_pylist(summary_rows).replace_schema_metadata(pq_meta)
        pq.write_table(summary_tbl, p_summary, compression="zstd", compression_level=6, use_dictionary=True)

        lex_tbl = pa.Table.from_pylist(lexicon_rows).replace_schema_metadata(pq_meta)
        pq.write_table(lex_tbl, p_lex, compression="zstd", compression_level=6, use_dictionary=True)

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
            "chain_rows": total_chain_rows,
            "language_rows": total_lang_rows,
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
