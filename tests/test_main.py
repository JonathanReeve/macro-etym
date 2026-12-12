import pytest
from click.testing import CliRunner
from macroetym.main import cli

def test_moby_dick():
    runner = CliRunner()
    result = runner.invoke(cli, ['texts/moby-dick.txt', '--lang', 'eng'])
    assert result.exit_code == 0
    assert 'Germanic' in result.output
    assert 'Latinate' in result.output

def test_temps_perdu():
    runner = CliRunner()
    result = runner.invoke(cli, ['texts/temps-perdu.txt', '--lang', 'fra'])
    assert result.exit_code == 0
    # We expect French to be mostly Latinate
    assert 'Latinate' in result.output

def test_japanese_text():
    runner = CliRunner()
    result = runner.invoke(cli, ['texts/殉情詩集.txt', '--lang', 'jpn'])
    assert result.exit_code == 0
    # For Japanese, we might not get Germanic/Latinate, but the command should succeed.
    # A simple check is that it doesn't crash and produces some output.
    assert 'Japonic' in result.output or 'Other' in result.output

def test_an_not_kartvelian_and_cli_features(tmp_path):
    runner = CliRunner()
    html_file = tmp_path / "annotated.html"
    result = runner.invoke(cli, [
        'moby-dick',
        '--truncate', '2000',
        '--allstats',
        '--passages',
        '--uncommon',
        '--html', str(html_file)
    ])
    assert result.exit_code == 0
    assert 'Kartvelian' not in result.output
    assert 'Passage Extremes' in result.output
    assert 'Uncommon Language Families' in result.output
    assert html_file.exists()
    html_content = html_file.read_text(encoding='utf-8')
    assert 'class="etym-details"' in html_content
    assert 'clean-reading-view' in html_content
    assert 'data-subfamily="Germanic"' in html_content
    assert 'data-subfamily="Latinate"' in html_content

def test_etymological_depths():
    runner = CliRunner()
    # Medieval depth with language grouping should stop at Old English / Old Norse / Old French / Latin, not Proto-Germanic
    res_med_lang = runner.invoke(cli, ['moby-dick', '--truncate', '2000', '--depth', 'medieval', '--grouping', 'language'])
    assert res_med_lang.exit_code == 0
    assert 'Old English' in res_med_lang.output
    assert 'Old Norse' in res_med_lang.output
    assert 'Old French' in res_med_lang.output
    assert 'Latin' in res_med_lang.output
    assert 'Proto-Germanic' not in res_med_lang.output

    # Medieval depth with higher-level family ('top') grouping should show Indo-European
    res_med_top = runner.invoke(cli, ['moby-dick', '--truncate', '2000', '--depth', 'medieval', '--grouping', 'top'])
    assert res_med_top.exit_code == 0
    assert 'Indo-European' in res_med_top.output

    # Classical Antiquity should trace back to Proto-Germanic and Latin
    res_class = runner.invoke(cli, ['moby-dick', '--truncate', '2000', '--depth', 'classical', '--grouping', 'language'])
    assert res_class.exit_code == 0
    assert 'Proto-Germanic' in res_class.output
    assert 'Latin' in res_class.output

    # Deep should include Indo-European (Proto-Indo-European)
    res_deep = runner.invoke(cli, ['moby-dick', '--truncate', '2000', '--depth', 'deep'])
    assert res_deep.exit_code == 0
    assert 'Indo-European' in res_deep.output

    # Modern depth should run cleanly and stop at Middle English
    res_modern = runner.invoke(cli, ['moby-dick', '--truncate', '2000', '--depth', 'modern', '--grouping', 'language'])
    assert res_modern.exit_code == 0
    assert 'Middle English' in res_modern.output
    assert 'Proto-Indo-European' not in res_med_lang.output
    assert 'Proto-West Germanic' not in res_med_lang.output
    assert 'gmq' not in res_med_lang.output

def test_em_dashes_and_indigenous_american():
    import sqlite3
    from pathlib import Path
    from macroetym.main import Analysis
    db_path = Path.home() / ".local" / "share" / "macroetym" / "etymology.sqlite"
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    a = Analysis("In Tennessee—where bayous–and fields—are right.", lang="eng", conn=conn, depth="medieval", show_progress=False)
    conn.close()
    words_resolved = {
        tok.text: (
            a._get_language_name(a.ultimate_etymologies[i].split(' > ')[-1]),
            a._get_subfamily(a.ultimate_etymologies[i].split(' > ')[-1]),
            a._get_top_family(a.ultimate_etymologies[i].split(' > ')[-1])
        )
        for i, tok in enumerate(a.doc) if i in a.ultimate_etymologies
    }
    assert words_resolved["Tennessee"] == ("Cherokee", "Indigenous American", "Indigenous American")
    assert words_resolved["bayous"] == ("Choctaw", "Indigenous American", "Indigenous American")
    assert words_resolved["fields"][0] == "Old English"
    assert words_resolved["are"][0] == "Old English"
    assert words_resolved["right"][0] == "Old English"
    fstats = a.get_family_stats()
    assert "Indo-European" not in fstats["subfamily"].tolist()
    wc_all = a.get_language_word_clouds(exclude_stopwords=False)
    assert "Old English" in wc_all
    assert "fields" in wc_all["Old English"]["cloud_html"]
    assert "font-size:" in wc_all["Old English"]["cloud_html"]
    wc_nostop = a.get_language_word_clouds(exclude_stopwords=True)
    assert "fields" in wc_nostop["Old English"]["cloud_html"]
    assert ">in<" not in wc_nostop["Old English"]["cloud_html"]


def test_global_stopword_exclusion_and_collapse_other():
    import sqlite3
    from pathlib import Path
    from macroetym.main import Analysis
    db_path = Path.home() / ".local" / "share" / "macroetym" / "etymology.sqlite"
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    a_no_stops = Analysis(
        "The sailors in the ships are in the royal palace of the sovereign.",
        lang="eng",
        conn=conn,
        depth="medieval",
        exclude_stopwords=True,
        show_progress=False,
    )
    conn.close()
    analyzed_words = {fp["word"].lower() for fp in a_no_stops.family_paths}
    assert "the" not in analyzed_words
    assert "in" not in analyzed_words
    assert "of" not in analyzed_words
    assert "sailors" in analyzed_words
    assert "palace" in analyzed_words

    # Test collapse_small_categories_with_details
    sample_counts = {"Old English": 72.5, "Old French": 26.8, "Dutch": 0.4, "Arabic": 0.2, "Yiddish": 0.1}
    collapsed, details = Analysis.collapse_small_categories_with_details(sample_counts, min_pct=0.5)
    assert "Other" in collapsed
    assert abs(collapsed["Other"] - 0.7) < 1e-6
    assert "Dutch" not in collapsed
    assert "Dutch (0.40%)" in details

    # Single small category should not be renamed to 'Other'
    fam_counts = {"Germanic": 82.0, "Latinate": 17.7, "Hellenic": 0.3}
    fam_collapsed, fam_details = Analysis.collapse_small_categories_with_details(
        fam_counts, min_pct=Analysis.get_default_collapse_threshold("subfamily")
    )
    assert "Hellenic" in fam_collapsed
    assert "Other" not in fam_collapsed


def test_medieval_horizon_normalization_and_treemap_colors():
    import sqlite3
    from pathlib import Path
    from macroetym.main import Analysis
    db_path = Path.home() / ".local" / "share" / "macroetym" / "etymology.sqlite"
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    # Test words that previously produced 'Middle English', 'Middle French', 'French', 'Medieval Latin', 'Late Latin'
    a = Analysis(
        "Whenever the artist considered the magnificent metaphysics and romantic reveries.",
        lang="eng",
        conn=conn,
        depth="medieval",
        grouping="language",
        show_progress=False,
    )
    conn.close()
    langs = set(a.get_language_counts_pct().keys())
    assert "Middle English" not in langs
    assert "Middle French" not in langs
    assert "French" not in langs
    assert "Medieval Latin" not in langs
    assert "Late Latin" not in langs
    assert "Old English" in langs
    assert "Old French" in langs

    # Treemap language colors should differentiate sibling languages within Germanic and Latinate
    c_oe = Analysis.get_treemap_language_color("Old English", "Germanic")
    c_on = Analysis.get_treemap_language_color("Old Norse", "Germanic")
    c_of = Analysis.get_treemap_language_color("Old French", "Latinate")
    c_la = Analysis.get_treemap_language_color("Latin", "Latinate")
    assert c_oe != c_on
    assert c_of != c_la


def test_web_cache_roundtrip_and_hit(tmp_path, monkeypatch):
    from macroetym.main import get_db_path
    from macroetym.text_loader import TextLoader
    from macroetym.web_cache import load_or_compute_item

    db_path = get_db_path()
    monkeypatch.setenv("MACROETYM_PRECOMPUTED_CACHE_DIR", str(tmp_path / "precomputed"))
    monkeypatch.setenv("MACROETYM_CACHE_DIR", str(tmp_path / "runtime"))

    item = TextLoader.prepare_text_item(
        title="Cache Test",
        raw_text=(
            "The old brown dog ran fast down the cold dark street at dusk. "
            "He saw three men stand by the warm fire near the wooden bridge and heard them speak softly.\n\n"
            "The magnificent sovereign contemplated the extraordinary constitutional republic with profound philosophical reflection. "
            "Numerous diplomatic representatives assembled to deliberate concerning international commercial regulations and judicial authority."
        ),
        truncate_mode="Truncate to first 2000 words",
        division_mode="Don't divide",
    )

    payload1, hit1 = load_or_compute_item(
        item=item,
        lang="auto",
        depth="medieval",
        grouping="subfamily",
        exclude_stopwords=False,
        truncate_mode="Truncate to first 2000 words",
        division_mode="Don't divide",
        db_path=db_path,
    )
    assert hit1 is False
    assert payload1["divided"] is False
    assert payload1["title"] == "Cache Test"
    assert "Germanic" in payload1["raw_counts"]
    assert "Latinate" in payload1["raw_counts"]
    assert len(payload1["family_stats_records"]) > 0

    # Second call with explicit 'eng' (matching auto-detected 'eng') should be an instant disk cache hit
    payload2, hit2 = load_or_compute_item(
        item=item,
        lang="eng",
        depth="medieval",
        grouping="subfamily",
        exclude_stopwords=False,
        truncate_mode="Truncate to first 2000 words",
        division_mode="Don't divide",
        db_path=db_path,
    )
    assert hit2 is True
    assert payload2 == payload1

