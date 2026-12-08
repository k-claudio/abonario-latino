"""Gramática de Allen & Greenough: § de cada tabela, páginas, busca e navegação na janela."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def need_grammar(database):
    if not database.has_grammar:
        pytest.skip("sem a gramática (etapa C)")


@pytest.mark.parametrize("word, pos, head, rel, verb, sec", [
    ("amo", "verb", "amō (present infinitive amāre); first conjugation", None, True, 184),
    ("capio", "verb", "capiō (present infinitive capere); third (-iō variant) conjugation", None, True, 188),
    ("edo", "verb", "edō (present infinitive edere or ēsse); third conjugation, irregular", None, True, 200),
    ("edo", "verb", "ēdō (present infinitive ēdere); third conjugation", None, True, 186),
    ("hortor", "verb", "hortor (present infinitive hortārī); first conjugation, deponent", None, True, 190),
    ("uolo", "verb", "volō (present infinitive velle); irregular conjugation", None, True, 199),
    ("rosa", "noun", "rosa f (genitive rosae); first declension", None, False, 40),
    ("res", "noun", "rēs f (genitive reī); fifth declension", None, False, 95),
    ("acer", "adj", "ācer (feminine ācris); third-declension three-termination adjective", None, False, 115),
    ("melior", "adj", "melior (comparative, neuter melius); third declension", "comp", False, 120),
    ("amatus", "verb", "amātus (feminine amāta); first/second-declension participle", "perf part pass", False, 110),
    ("hic", "det", "hic (feminine haec, neuter hoc); first/second-declension determiner", None, False, 146),
    ("eo", "adv", "eō (not comparable)", None, False, None),
])
def test_ag_section(word, pos, head, rel, verb, sec):
    from app.core.morph_la import ag_section
    assert ag_section(word, pos, head, rel, verb) == sec


def test_grammar_pages(database):
    need_grammar(database)
    page = database.grammar_page("§41")
    assert page and page[1] == "1st-declension-stem-paradigm-and-gender"
    assert '<a name="s41"></a>' in page[4] and 'src="gimg:' in page[4]
    assert database.grammar_page("41.a")[0] == page[0]
    assert database.grammar_page("§607") is None  # métrica: fora da edição do DCC
    assert database.grammar_page("index")[2] == "Index"
    toc = database.grammar_toc()
    assert toc[0][2] == "alphabet" and [t for _, t, _ in toc[-3:]] == ["Glossary", "Index", "Credits and Reuse"]
    prev, nxt = database.grammar_neighbors(page[0])
    assert prev and nxt
    name = page[4].split('src="gimg:', 1)[1].split('"', 1)[0]
    assert database.grammar_image(name)[:2] == b"\xff\xd8"  # JPEG


def test_grammar_search(database):
    need_grammar(database)
    hits = database.search_grammar("ablative absolute")
    assert any(kind == "s" and sec == 419 for kind, sec, *_ in hits)
    assert any(kind == "i" for kind, *_ in hits)  # também no índice remissivo
    assert database.search_grammar("") == [] and database.search_grammar('"(') == []
    from app.ui import render
    html = render.grammar_search_html("deponent", database.search_grammar("deponent"))
    assert 'href="g:%C2%A7190"' in html and '<span class="hl">' in html


def test_table_links_to_section(database):
    """A tabela da 1ª declinação leva ao § 40 (o plano dizia § 37, que é a regra geral)."""
    need_grammar(database)
    from app.core.lookup import Lookup
    from app.ui import render
    html, _, _ = render.entry_html(database, Lookup(database).resolve("rosa"))
    assert 'href="g:%C2%A740"' in html


def test_window_opens_section(qt, database):
    need_grammar(database)
    from PySide6.QtCore import QUrl
    from app.ui.main_window import MainWindow
    win = MainWindow(database)
    win.show()
    win.open_grammar("")
    assert "Gramática latina" in win._entry_body
    win.on_link("g", "§420")  # no meio da página do ablativo absoluto
    qt.processEvents()
    qt.processEvents()
    assert win.entry.verticalScrollBar().value() > 0
    assert win.windowTitle().startswith("Ablative Absolute")
    win.go_history(-1)
    assert win.windowTitle().startswith("Gramática")
    page = database.grammar_page("§41")
    name = page[4].split('src="gimg:', 1)[1].split('"', 1)[0]
    img = win.entry.loadResource(2, QUrl(f"gimg:{name}?w=300"))
    assert img.width() == round(300 * win.entry.devicePixelRatioF())
    win.mode.setCurrentIndex(win.mode.findData("gram"))
    win.search.setText("deponent")
    win.do_search()
    assert "na gramática" in win.windowTitle()
    win.close()
