import pytest
import sqlite3
import os
from macroetym.main import Analysis

def test_specific_words_etymology():
    db_path = os.path.expanduser('~/.local/share/macroetym/etymology.sqlite')
    if not os.path.exists(db_path):
        pytest.skip("Etymology database not found")
        
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    
    test_text = "precisely nothing whenever drizzly myself involuntarily regulating November especially street warehouses hats tied knew Manhattoes"
    analysis = Analysis(test_text, 'eng', conn, current=False)
    conn.close()
    
    # Map tokens to resolved subfamily
    resolved = {}
    for token in analysis.doc:
        chain = analysis.ultimate_etymologies.get(token.i)
        subfam = analysis._get_subfamily(chain.split(' > ')[-1]) if chain else None
        resolved[token.text.lower()] = subfam
        
    assert resolved.get("precisely") == "Latinate"
    assert resolved.get("nothing") == "Germanic"
    assert resolved.get("whenever") == "Germanic"
    assert resolved.get("drizzly") == "Germanic"
    assert resolved.get("myself") == "Germanic"
    assert resolved.get("involuntarily") == "Latinate"
    assert resolved.get("regulating") == "Latinate"
    assert resolved.get("november") == "Latinate"
    assert resolved.get("especially") == "Latinate"
    assert resolved.get("street") == "Latinate"
    assert resolved.get("warehouses") == "Germanic"
    assert resolved.get("hats") == "Germanic"
    assert resolved.get("tied") == "Germanic"
    assert resolved.get("knew") == "Germanic"
    assert resolved.get("manhattoes") == "Indigenous American"

