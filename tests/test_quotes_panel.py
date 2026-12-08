"""Painel de abonações: filtro de período, expressões com várias palavras e troca de busca."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def need_corpus(database):
    if not database.has_corpus:
        pytest.skip("sem os textos das abonações (etapa B)")


def test_period_filter_choices(qt, database):
    from app.ui.main_window import QuotesPanel
    panel = QuotesPanel(database)
    codes = [panel.period.itemData(i) for i in range(panel.period.count())]
    assert codes == ["", "CL", "TA", "ME", "MO"]
    assert panel.period.itemText(1) == "Só latim clássico"
    panel.period.setCurrentIndex(2)
    assert panel.filters() == ("TA", "")


def test_message_without_corpus(qt, database):
    if database.has_corpus:
        pytest.skip("o banco já tem os textos das abonações")
    from PySide6.QtCore import QThreadPool
    from app.ui.main_window import QuotesPanel
    panel = QuotesPanel(database)
    panel.set_queries("amavissemus", "amō", [], "amavissemus")
    QThreadPool.globalInstance().waitForDone()
    qt.processEvents()
    assert "ainda não foram incluídos" in panel.exact.view.toPlainText()
    assert panel.tabs.tabText(0).startswith("Esta forma: amavissemus")
    assert panel.tabs.tabText(1).startswith("Todas as formas de amō")


def test_bad_match_expression_does_not_raise(database):
    # termo com espaço viraria "frase" no FTS5 (não suportado): deve só retornar vazio
    assert database.count_sentences(["res publica"]) == 0
    assert database.sentences(["res publica"], 0, 5) == ([], 0)


def test_phrase_search_finds_exact_sequence(database):
    need_corpus(database)
    from app.ui import render
    words = ["res", "publica"]
    sents, _ = database.sentences(words, 0, 10, op="AND",
                                  accept=lambda t: render.contains_phrase(t, words, database.terms_for))
    assert sents, "deveria haver trechos com 'res publica'"
    for s in sents:
        assert render.phrase_spans(s.text, words, database.terms_for)
        assert '<span class="hl">' in render.highlight_phrase(s.text, words, database.terms_for)


def test_expression_after_word_replaces_quotes(qt, database):
    need_corpus(database)
    from PySide6.QtCore import QThreadPool
    from app.ui.main_window import QuotesPanel
    panel = QuotesPanel(database)
    panel.set_queries("amor", "amor", ["amor", "amoris"], "amor")
    QThreadPool.globalInstance().waitForDone()
    assert panel.exact.sents and panel.all.sents
    expr = "res publica"
    panel.set_queries(expr, expr, [expr], expr)
    QThreadPool.globalInstance().waitForDone()
    qt.processEvents()
    assert panel.exact.phrase == ["res", "publica"]
    assert not panel.tabs.isTabEnabled(1)
    assert panel.tabs.tabText(0).startswith("Esta expressão: res publica")


def test_all_forms_by_lemma_marks(qt, database):
    """Todas as formas pelas marcas de lema: em edo, o est de sum não é destacado (em sum, é);
    "excluir formas ambíguas" busca só o lema certo; o filtro de período e o local funcionam."""
    need_corpus(database)
    import re
    from PySide6.QtCore import QThreadPool
    from app.core.lookup import Lookup
    from app.ui import render
    from app.ui.main_window import QuotesPanel
    panel = QuotesPanel(database)
    lookup = Lookup(database)
    hl_re = re.compile(r'<span class="hl">(.*?)</span>')

    def open_word(q: str) -> set[str]:
        res = lookup.resolve(q)
        _, forms, freq = render.entry_html(database, res)
        panel.set_queries(res.query, res.main[0].lemma, [f for f in forms if freq.get(f)], res.query)
        QThreadPool.globalInstance().waitForDone()
        qt.processEvents()
        panel.all.load_more()
        return {h.lower() for p in panel.all.parts for h in hl_re.findall(p)}

    shown = open_word("edo")
    assert panel.all.terms == ["0edo", "1edo"] and panel.all.sents
    assert {"est", "esse"} <= panel.all.termset  # formas de edo também...
    assert not shown & {"est", "esse", "es"}     # ...mas, nos trechos, são de sum
    total = panel.all.total
    panel.no_amb.setChecked(True)
    QThreadPool.globalInstance().waitForDone()
    qt.processEvents()
    assert panel.all.terms == ["0edo"] and panel.all.total <= total
    panel.period.setCurrentIndex(1)  # só latim clássico
    QThreadPool.globalInstance().waitForDone()
    sents = list(panel.all.sents.values())
    assert sents and all(s.work.period == "CL" for s in sents)
    assert any(s.loc for s in sents) and all(s.citation().endswith(s.loc) for s in sents)
    panel.no_amb.setChecked(False)
    panel.period.setCurrentIndex(0)
    assert "est" in open_word("sum")
