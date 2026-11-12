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
    # Medium (Medieval Grouped) language granularity should stop at Old English / Old French, not Proto-Germanic
    res_med_orig = runner.invoke(cli, ['moby-dick', '--truncate', '2000', '--depth', 'medium', '--granularity', 'language'])
    assert res_med_orig.exit_code == 0
    assert 'Old English' in res_med_orig.output
    assert 'Old French' in res_med_orig.output
    assert 'Proto-Germanic' not in res_med_orig.output

    # Medium 2 (Medieval Granular) should distinguish French and Latin at subfamily level
    res_m2 = runner.invoke(cli, ['moby-dick', '--truncate', '2000', '--depth', 'medium2'])
    assert res_m2.exit_code == 0
    assert 'French' in res_m2.output
    assert 'Latin' in res_m2.output

    # Classical Antiquity should trace back to Proto-Germanic and Latin
    res_class = runner.invoke(cli, ['moby-dick', '--truncate', '2000', '--depth', 'classical', '--granularity', 'language'])
    assert res_class.exit_code == 0
    assert 'Proto-Germanic' in res_class.output
    assert 'Latin' in res_class.output

    # Deep should include Indo-European (Proto-Indo-European)
    res_deep = runner.invoke(cli, ['moby-dick', '--truncate', '2000', '--depth', 'deep'])
    assert res_deep.exit_code == 0
    assert 'Indo-European' in res_deep.output

    # Shallow should run cleanly and stop at Middle English
    res_shallow = runner.invoke(cli, ['moby-dick', '--truncate', '2000', '--depth', 'shallow', '--granularity', 'language'])
    assert res_shallow.exit_code == 0
    assert 'Middle English' in res_shallow.output
