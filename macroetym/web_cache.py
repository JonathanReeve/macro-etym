"""
Persistent and precomputable analysis cache for the Macro-Etymological Analyzer web UI.

Stores compact, JSON-serializable, gzip-compressed analysis payloads keyed by
content hash, analysis options, and a fast fingerprint of etymology.sqlite so
example texts (and repeated queries) render instantaneously without recomputing
SpaCy pipelines or SQLite lookups.
"""

import gzip
import hashlib
import json
import logging
import os
import sqlite3
import tempfile
import threading
from pathlib import Path

from .main import Analysis, detect_language, get_data_dir, get_db_path
from .text_loader import TextLoader

CACHE_SCHEMA_VERSION = 1

_DB_FP_CACHE = {}
_DB_FP_LOCK = threading.Lock()


def get_precomputed_cache_dir() -> Path:
    """Read-only directory containing pre-warmed example caches (synced to server)."""
    env_dir = os.environ.get("MACROETYM_PRECOMPUTED_CACHE_DIR")
    if env_dir:
        return Path(env_dir)
    return get_data_dir() / "cache"


def get_runtime_cache_dir() -> Path:
    """Writable directory for caching newly computed analyses at runtime."""
    env_dir = os.environ.get("MACROETYM_CACHE_DIR")
    if env_dir:
        return Path(env_dir)
    return Path.home() / ".cache" / "macroetym" / "web_cache"


def get_db_fingerprint(db_path: Path) -> str:
    """
    Fast content-based fingerprint of etymology.sqlite using file size plus the
    first and last 64 KiB. Independent of filesystem mtime so caches precomputed
    locally remain valid after rsyncing to a server.
    """
    resolved = Path(db_path).resolve()
    st = os.stat(resolved)
    stat_key = (str(resolved), st.st_mtime_ns, st.st_size)

    cached = _DB_FP_CACHE.get(stat_key)
    if cached is not None:
        return cached

    with _DB_FP_LOCK:
        cached = _DB_FP_CACHE.get(stat_key)
        if cached is not None:
            return cached

        h = hashlib.sha256()
        h.update(str(st.st_size).encode("ascii"))
        chunk_size = 65536
        with open(resolved, "rb") as f:
            h.update(f.read(chunk_size))
            if st.st_size > chunk_size:
                f.seek(max(0, st.st_size - chunk_size))
                h.update(f.read(chunk_size))
        fp = h.hexdigest()[:16]
        _DB_FP_CACHE[stat_key] = fp
        return fp


def resolve_analysis_lang(text: str, lang: str) -> str:
    """Resolves 'auto' to a concrete ISO 639-3 code so 'auto' and explicit lang share cache keys."""
    if not lang or lang == "auto":
        return detect_language(text or "")
    return lang


def make_item_cache_key(
    item: dict,
    lang: str,
    depth: str,
    grouping: str,
    exclude_stopwords: bool,
    truncate_mode: str,
    division_mode: str,
    db_fingerprint: str,
) -> str:
    """Builds a deterministic SHA-256 cache key for a prepared text item and analysis options."""
    resolved_lang = resolve_analysis_lang(item.get("text", ""), lang)
    content_hasher = hashlib.sha256()
    content_hasher.update(item.get("title", "").encode("utf-8"))
    content_hasher.update(b"\0")
    content_hasher.update(item.get("text", "").encode("utf-8"))
    if item.get("divided"):
        for seg in item.get("segments", []):
            content_hasher.update(b"\0SEG\0")
            content_hasher.update(seg.get("title", "").encode("utf-8"))
            content_hasher.update(b"\0")
            content_hasher.update(seg.get("text", "").encode("utf-8"))

    payload = {
        "schema": CACHE_SCHEMA_VERSION,
        "db_fp": db_fingerprint,
        "content": content_hasher.hexdigest(),
        "lang": resolved_lang,
        "depth": depth,
        "grouping": grouping,
        "exclude_stopwords": bool(exclude_stopwords),
        "truncate_mode": truncate_mode,
        "division_mode": division_mode,
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:32]


def _read_cache_file(path: Path):
    if not path.is_file():
        return None
    try:
        with gzip.open(path, "rt", encoding="utf-8") as f:
            return json.load(f)
    except Exception as exc:
        logging.warning(f"Ignoring unreadable cache file {path}: {exc}")
        return None


def _write_cache_file(directory: Path, cache_key: str, data: dict) -> bool:
    try:
        directory.mkdir(parents=True, exist_ok=True)
        dest = directory / f"{cache_key}.json.gz"
        fd, tmp_name = tempfile.mkstemp(prefix=f".{cache_key}.", suffix=".tmp", dir=str(directory))
        try:
            with os.fdopen(fd, "wb") as raw_f:
                with gzip.GzipFile(fileobj=raw_f, mode="wb", compresslevel=6) as gz_f:
                    gz_f.write(json.dumps(data, separators=(",", ":")).encode("utf-8"))
            os.chmod(tmp_name, 0o644)
            os.replace(tmp_name, dest)
            return True
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
    except OSError as exc:
        logging.debug(f"Could not persist web cache to {directory}: {exc}")
        return False


def lookup_disk_cache(cache_key: str):
    """Checks precomputed cache directory first, then runtime cache directory."""
    for d in (get_precomputed_cache_dir(), get_runtime_cache_dir()):
        hit = _read_cache_file(d / f"{cache_key}.json.gz")
        if hit is not None:
            return hit
    return None


def _serialize_extremes(extremes):
    """Strips non-JSON-serializable SpaCy Token lists from passage extremes dicts."""
    if not extremes:
        return None
    out = {"total_passages": extremes.get("total_passages", 0)}
    for key in ("most_latinate", "least_latinate"):
        if key in extremes and extremes[key]:
            out[key] = {k: v for k, v in extremes[key].items() if k != "tokens"}
    return out


def compute_item_payload(
    item: dict,
    lang: str,
    depth: str,
    grouping: str,
    exclude_stopwords: bool,
    conn: sqlite3.Connection,
    progress_callback=None,
) -> dict:
    """
    Runs etymological analysis on a prepared text item and returns a compact,
    100% JSON-serializable payload containing everything web_ui.py needs to render.
    """
    title = item["title"]
    resolved_lang = resolve_analysis_lang(item.get("text", ""), lang)
    collapse_min_pct = Analysis.get_default_collapse_threshold(grouping)

    if item.get("divided"):
        segments = item.get("segments", [])
        total_segs = max(1, len(segments))
        segment_rows = []
        segment_details = {}

        for idx, seg in enumerate(segments, start=1):
            seg_title = seg["title"]
            seg_text = seg["text"]
            if progress_callback:
                progress_callback(
                    int(idx * 90 / total_segs),
                    100,
                    f"Analyzing {title} - {seg_title} ({idx}/{total_segs})...",
                )

            a = Analysis(
                seg_text,
                lang=resolved_lang,
                conn=conn,
                depth=depth,
                grouping=grouping,
                exclude_stopwords=exclude_stopwords,
                show_progress=False,
            )
            counts = a.get_counts_by_grouping(grouping, collapse_threshold=collapse_min_pct)
            word_count = seg.get("word_count", len(seg_text.split()))
            segment_details[seg_title] = {
                "title": seg_title,
                "html_clean": a.render_annotated_html(
                    title=f"{title} — {seg_title}", default_clean_view=True, show_toolbar=False
                ),
                "html_badges": a.render_annotated_html(
                    title=f"{title} — {seg_title}", default_clean_view=False, show_toolbar=False
                ),
                "html_export": a.render_annotated_html(
                    title=f"{title} — {seg_title}", default_clean_view=True, show_toolbar=True
                ),
                "counts": counts,
                "word_count": word_count,
                "uncommon": a.get_uncommon_and_unclassified_words(),
                "extremes": _serialize_extremes(a.get_latinate_passage_extremes()),
            }
            for grp_cat, pct in counts.items():
                segment_rows.append(
                    {
                        "Text": title,
                        "Segment": seg_title,
                        "Category": grp_cat,
                        "Percentage": pct,
                        "Word Count": word_count,
                    }
                )

        if progress_callback:
            progress_callback(95, 100, f"Finalizing overview for {title}...")

        full_a = Analysis(
            item["text"],
            lang=resolved_lang,
            conn=conn,
            depth=depth,
            grouping=grouping,
            exclude_stopwords=exclude_stopwords,
            show_progress=False,
        )
        overall_details = {
            "html_clean": full_a.render_annotated_html(title=title, default_clean_view=True, show_toolbar=False),
            "html_badges": full_a.render_annotated_html(title=title, default_clean_view=False, show_toolbar=False),
            "html_export": full_a.render_annotated_html(title=title, default_clean_view=True, show_toolbar=True),
            "extremes": _serialize_extremes(full_a.get_latinate_passage_extremes()),
            "uncommon": full_a.get_uncommon_and_unclassified_words(),
        }

        return {
            "divided": True,
            "title": title,
            "grouping": grouping,
            "segment_rows": segment_rows,
            "segment_details": segment_details,
            "overall_details": overall_details,
        }

    # Undivided text
    if progress_callback:
        progress_callback(20, 100, f"Analyzing {title}...")

    a = Analysis(
        item["text"],
        lang=resolved_lang,
        conn=conn,
        depth=depth,
        grouping=grouping,
        exclude_stopwords=exclude_stopwords,
        show_progress=False,
    )
    family_stats = a.get_family_stats()
    if not family_stats.empty:
        # Keep only columns needed for treemap rendering to minimize payload size
        fs_trimmed = family_stats[["top_family", "subfamily", "ultimate_lang"]].fillna("Unclassified")
        unique_langs = fs_trimmed["ultimate_lang"].unique().tolist()
        origin_lang_names = {code: a._get_language_name(code) for code in unique_langs}
        # Aggregate counts per (top_family, subfamily, ultimate_lang) so the treemap payload stays tiny
        fs_grouped = (
            fs_trimmed.groupby(["top_family", "subfamily", "ultimate_lang"], dropna=False)
            .size()
            .reset_index(name="Count")
        )
        family_stats_records = fs_grouped.to_dict(orient="records")
    else:
        origin_lang_names = {}
        family_stats_records = []

    raw_counts = a.get_counts_by_grouping()
    counts = a.get_counts_by_grouping(grouping, collapse_threshold=collapse_min_pct)
    word_clouds = a.get_language_word_clouds(max_words=32)

    return {
        "divided": False,
        "title": title,
        "grouping": grouping,
        "family_stats_records": family_stats_records,
        "origin_lang_names": origin_lang_names,
        "raw_counts": raw_counts,
        "counts": counts,
        "word_clouds": word_clouds,
        "html_clean": a.render_annotated_html(title=title, default_clean_view=True, show_toolbar=False),
        "html_badges": a.render_annotated_html(title=title, default_clean_view=False, show_toolbar=False),
        "html_export": a.render_annotated_html(title=title, default_clean_view=True, show_toolbar=True),
        "extremes": _serialize_extremes(a.get_latinate_passage_extremes()),
        "uncommon": a.get_uncommon_and_unclassified_words(),
    }


def load_or_compute_item(
    item: dict,
    lang: str,
    depth: str,
    grouping: str,
    exclude_stopwords: bool,
    truncate_mode: str,
    division_mode: str,
    db_path: Path = None,
    conn: sqlite3.Connection = None,
    progress_callback=None,
    write_dir: Path = None,
):
    """
    Returns (payload, from_cache). Checks disk caches before running Analysis,
    and writes newly computed results to disk for instant future loads.
    """
    if db_path is None:
        db_path = get_db_path()
    db_fp = get_db_fingerprint(db_path)
    cache_key = make_item_cache_key(
        item=item,
        lang=lang,
        depth=depth,
        grouping=grouping,
        exclude_stopwords=exclude_stopwords,
        truncate_mode=truncate_mode,
        division_mode=division_mode,
        db_fingerprint=db_fp,
    )

    if write_dir is not None:
        cached = _read_cache_file(Path(write_dir) / f"{cache_key}.json.gz")
    else:
        cached = lookup_disk_cache(cache_key)
    if cached is not None:
        return cached, True

    owns_conn = conn is None
    if owns_conn:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        payload = compute_item_payload(
            item=item,
            lang=lang,
            depth=depth,
            grouping=grouping,
            exclude_stopwords=exclude_stopwords,
            conn=conn,
            progress_callback=progress_callback,
        )
    finally:
        if owns_conn:
            conn.close()

    target_dir = Path(write_dir) if write_dir is not None else get_runtime_cache_dir()
    _write_cache_file(target_dir, cache_key, payload)
    return payload, False


def precompute_example_caches(output_dir=None, full: bool = False, db_path: Path = None):
    """
    Precomputes and writes compressed cache files for all preloaded Standard Ebooks
    example texts so they load instantaneously in the web UI.
    """
    if db_path is None:
        db_path = get_db_path()
    if not db_path.exists():
        raise FileNotFoundError(f"Database not found at {db_path}. Run `macroetym init` first.")

    target_dir = Path(output_dir) if output_dir else get_precomputed_cache_dir()
    target_dir.mkdir(parents=True, exist_ok=True)

    books = TextLoader.get_books_metadata()
    available_books = [b for b in books if b.get("available")]
    if not available_books:
        raise FileNotFoundError(
            f"No preloaded Standard Ebooks found in {TextLoader.get_texts_dir()}."
        )

    if full:
        presets = []
        for depth in ("modern", "medieval", "classical", "deep"):
            for grouping in ("subfamily", "language", "top"):
                for stop in (False, True):
                    presets.append(("Truncate to first 2000 words", "Don't divide", depth, grouping, stop))
        for grouping in ("subfamily", "language", "top"):
            presets.append(("Truncate to first chapter", "Don't divide", "medieval", grouping, False))
            presets.append(("Truncate to first 2000 words", "Divide by 500-word window", "medieval", grouping, False))
    else:
        presets = [
            # Default UI preset & popular variations of the first 2000 words
            ("Truncate to first 2000 words", "Don't divide", "medieval", "subfamily", False),
            ("Truncate to first 2000 words", "Don't divide", "medieval", "subfamily", True),
            ("Truncate to first 2000 words", "Don't divide", "medieval", "language", False),
            ("Truncate to first 2000 words", "Don't divide", "medieval", "language", True),
            ("Truncate to first 2000 words", "Don't divide", "medieval", "top", False),
            ("Truncate to first 2000 words", "Don't divide", "modern", "subfamily", False),
            ("Truncate to first 2000 words", "Don't divide", "classical", "subfamily", False),
            ("Truncate to first 2000 words", "Don't divide", "deep", "subfamily", False),
            # First chapter & windowed progression with default depth/grouping
            ("Truncate to first chapter", "Don't divide", "medieval", "subfamily", False),
            ("Truncate to first 2000 words", "Divide by 500-word window", "medieval", "subfamily", False),
        ]

    total = len(available_books) * len(presets)
    computed = 0
    hits = 0

    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        idx = 0
        for book in available_books:
            chapters = TextLoader.load_chapters_from_repo(book["repo_dir"])
            for trunc, div, depth, grouping, stop in presets:
                idx += 1
                item = TextLoader.prepare_text_item(
                    title=book["title"],
                    chapters=chapters,
                    truncate_mode=trunc,
                    division_mode=div,
                )
                _, from_cache = load_or_compute_item(
                    item=item,
                    lang="auto",
                    depth=depth,
                    grouping=grouping,
                    exclude_stopwords=stop,
                    truncate_mode=trunc,
                    division_mode=div,
                    db_path=db_path,
                    conn=conn,
                    write_dir=target_dir,
                )
                if from_cache:
                    hits += 1
                else:
                    computed += 1
                status = "cached" if from_cache else "built"
                print(
                    f"[{idx}/{total}] ({status}) {book['title']} | {trunc} | {div} | "
                    f"depth={depth} grouping={grouping} no_stopwords={stop}"
                )
    finally:
        conn.close()

    return {"total": total, "computed": computed, "hits": hits, "output_dir": str(target_dir)}
