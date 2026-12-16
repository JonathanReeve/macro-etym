# Plan: Co-Hosting Macro-Etym on Vultr & Full-Granularity Corpus-DB Analysis

**Date:** 2026-12-16
**Related Corpus-DB Plan:** `/home/jon/Programaroj/corpus-db/plans/spacy-linguistic-annotations.md`

---

## Goals

1. **Part 1 — Deploy `macro-etym` on the existing Vultr NixOS VPS (`corpus-db.org`):**
   - Run `macroetym.service` (Streamlit web UI + precomputed example caches + all 8 SpaCy `_md` models) on `127.0.0.1:8501` alongside `corpus-db`.
   - Keep Caddy's public `macro-etym` virtual host disabled (`enableMacroetymPublicDomain = false`) until the new domain is registered and DNS points to the VPS, avoiding failed Let's Encrypt ACME retries.
   - Sync `etymology.sqlite` (2.1 GB), `texts/` (52 MB), and precomputed example caches (`~/.local/share/macroetym/cache/`, 63 MB) to `/var/lib/macroetym/`.
   - Tonight (post-registration): flip `macroetymDomain` + `enableMacroetymPublicDomain = true` and redeploy with `deploy-rs` (takes ~15s).
   - When upgrading the VPS from 2 GB to 4 GB RAM: raise `services.macroetym.memoryMax` from `"1536M"` to `"2500M"`.

2. **Part 2 — Full-Pipeline SpaCy Annotation in `corpus-db` (`en_core_web_lg`, full `parser` + `ner` + `tagger` + `lemmatizer`):**
   - Rather than running SpaCy separately inside `macro-etym` and throwing away the parses, run SpaCy **once** in `corpus-db` using **`en_core_web_lg`** with **every component enabled** (`tok2vec`, `tagger`, `parser`, `attribute_ruler`, `lemmatizer`, `ner`) across all 14k+ English novels (~1.1–1.4B tokens) so researchers and `macro-etym` both benefit.
   - Store canonical token-level annotations as **zstd-compressed Apache Parquet** (lossless round-trip to CoNLL-U or SpaCy `Doc`, ~8–12 GB total, natively readable from Rust, DuckDB, Polars, Pandas, R, and Nushell) plus a materialized `entities.parquet` (~300 MB).
   - Version every annotation run with exact SpaCy version, model name (`en_core_web_lg`), model version, enabled pipeline components, and `source_plain_text_sha256`.
   - See `/home/jon/Programaroj/corpus-db/plans/spacy-linguistic-annotations.md` for the full storage schema, `meta.sqlite` provenance tables, `corpus-server` serving endpoints, and resumable multiprocessing runner design.

3. **Part 3 — Full-Granularity `macro-etym` Derivation-Chain Analysis over 14k+ English Novels:**
   - Once Part 2's Parquet token tables exist, `macro-etym` reads ONLY `[work_id, text, lemma, pos, is_stop, is_alpha]` directly from Parquet (skipping SpaCy entirely!).
   - Because Zipf's law reduces ~1.2B tokens to ~300k–500k unique `(word, pos)` pairs across the entire corpus, a shared cross-corpus `(word, pos) -> etymology` cache resolves all 14k+ novels in **minutes** instead of hours.
   - **Capture full derivation chains per work** (e.g., `enm > fro > la`, `enm > ang > gmw-pro > gem-pro > ine-pro`) so grouping schemes and historical horizons (`modern`, `medieval`, `classical`, `deep`, or future custom horizons) can be recomputed at any time without re-running the corpus pass.

---

## Part 3 Output Schema (Parquet + Checkpointed SQLite)

1. **`works_etymology_summary.parquet`** (~14k rows, 1 per novel):
   - `work_id`, `manifestation_id`, `title`, `author`, `pub_year`, `word_count`
   - `total_word_tokens`, `content_word_tokens`, `stopword_tokens`, `unique_lemmas`
   - Per-depth (`modern`, `medieval`, `classical`, `deep`) classified/unclassified counts and top-level percentages (`germanic_pct`, `latinate_pct`, `old_english_pct`, `old_french_pct`, `latin_pct`, `old_norse_pct`, `ancient_greek_pct`, etc.), for both all-tokens and content-only (no stopwords).
2. **`work_derivation_chains.parquet`** (highest granularity, 1 row per `(work_id, raw_chain)`):
   - `work_id`, `raw_chain` (complete Wiktionary derivation chain, e.g., `enm > fro > la > itc-pro > ine-pro`)
   - Pre-resolved language codes & names at all 4 depths (`modern_lang`, `medieval_lang`, `classical_lang`, `deep_lang`), plus `subfamily`, `branch_subfamily`, `top_family`, `family_path` (Glottolog), `first_year`, `last_year`
   - `token_count` (all tokens), `content_token_count` (excluding stopwords), `unique_lemma_count`
   - Because the raw chain is preserved per work, any future depth boundary or taxonomic grouping can be derived in DuckDB/Pandas in seconds!
3. **`work_language_counts.parquet`** (convenience rollup per `(work_id, depth, ultimate_lang_code)`):
   - Ready-to-plot tidy table with full language name, family branch, top family, Glottolog lineage/dates, `token_count`, `content_token_count`, and `unique_type_count`.
4. **`corpus_etymology_lexicon.parquet`** (~400k rows, 1 per unique `(word, pos)` seen across all 14k+ novels):
   - Corpus-wide token frequency, document frequency (`doc_count`), full raw derivation chain, resolved origins at all 4 depths, and `is_classified` flag (for auditing unclassified literary vocabulary).
5. **Provenance metadata** embedded in Parquet footer & `manifest.json`:
   - `macroetym_version`, `etymology_db_fingerprint`, `spacy_annotation_run_id`, `spacy_version`, `spacy_model`, `corpus_snapshot_id`, `created_at`.

---

## Execution Order

1. Deploy `macro-etym` to the Vultr VPS (Part 1, public Caddy vhost gated off until tonight's DNS setup).
2. Build & test the `corpus-db` SpaCy `en_core_web_lg` (`parser` + `ner`) Parquet annotator on a 10-novel sample, verify size/speed/CoNLL-U round-trip, then run the full resumable pass over all 14k+ English novels on the 12-thread local machine (and serve via `corpus-server` + sync to Vultr Block Storage).
3. Build & run `macroetym corpus-batch` directly over the saved Parquet tokens to produce full derivation-chain and language/family Parquet datasets.
4. Once `macro-etym`'s `next` branch is pushed to GitHub, switch `corpus-db/flake.nix`'s `macro-etym` input from `git+file://` to `github:JonathanReeve/macro-etym/next` so GitHub Actions CI passes cleanly.
