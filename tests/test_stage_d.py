"""Etapa D: contagem por período, vocabulário de obra, dois lemas próximos, concordância (KWIC) e
citações do Lewis & Short ligadas a trechos do corpus."""
import os
import re

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

HL_RE = re.compile(r'<span class="hl">(.*?)</span>')


def need_corpus(database):
    if not database.has_corpus:
        pytest.skip("sem os textos das abonações (etapa B)")


def wait(qt):
    from PySide6.QtCore import QThreadPool
    QThreadPool.globalInstance().waitForDone()
    qt.processEvents()


def open_word(qt, database, panel, q: str):
    from app.core.lookup import Lookup
    from app.ui import render
    res = Lookup(database).resolve(q)
    _, forms, freq = render.entry_html(database, res)
    panel.set_queries(res.query, res.main[0].lemma, [f for f in forms if freq.get(f)], res.query)
    wait(qt)
    return res


# -- contagem por período --------------------------------------------------------------------------
def test_period_counts_add_up(database):
    need_corpus(database)
    if not database.rk_blocks:
        pytest.skip("banco anterior aos blocos de período")
    for terms in (["amor"], ["0amor", "1amor"]):
        pc = database.period_counts(terms)
        assert pc and set(pc) <= {"CL", "TA", "ME", "MO", ""}
        assert sum(pc.values()) == database.count_sentences(terms)
        assert pc.get("CL", 0) == database.count_sentences(terms, period="CL")
    sents, _ = database.sentences(["amor"], 0, 30, period="TA")
    assert sents and all(s.work.period == "TA" for s in sents)


def test_period_counts_are_links(qt, database):
    need_corpus(database)
    from app.ui.main_window import QuotesPanel
    panel = QuotesPanel(database)
    panel.set_queries("amor", "amor", ["amor"], "amor")
    wait(qt)
    info = panel.exact.info.text()
    assert '<a href="CL">' in info and "clássico" in info
    panel.exact.info.linkActivated.emit("CL")  # clique no período
    wait(qt)
    assert panel.filters()[0] == "CL"
    info = panel.exact.info.text()
    assert "<b>clássico" in info and '<a href="*">todos</a>' in info
    assert all(s.work.period == "CL" for s in panel.exact.sents.values())
    panel.exact.info.linkActivated.emit("*")
    wait(qt)
    assert panel.filters()[0] == ""


# -- vocabulário -----------------------------------------------------------------------------------
def test_vocabulary_of_pro_milone(database):
    need_corpus(database)
    w = next((w for w in database.works.values() if w.title == "Pro Milone" and w.author.startswith("Cícero")),
             None)
    if w is None:
        pytest.skip("Pro Milone fora do corpus")
    total, top, key = database.vocabulary([w.id])
    assert total > 5000
    assert top[0][0] == "sum"
    assert {"milo", "clodius"} <= {k for k, _ in key[:3]}
    author_total, _, _ = database.vocabulary([x.id for x in database.author_works(w.author_id)])
    assert author_total > total


def test_vocabulary_page_from_quote(qt, database, monkeypatch):
    need_corpus(database)
    from app.ui.main_window import MainWindow
    win = MainWindow(database)
    w = next(w for w in database.works.values() if w.title == "Pro Milone")
    win.on_link("v", str(w.id))
    text = win.entry.toPlainText()
    assert "Pro Milone" in text and "Mais frequentes" in text and "Características" in text
    win.close()


# -- dois lemas próximos ---------------------------------------------------------------------------
def test_two_lemmas_near(qt, database):
    need_corpus(database)
    from app.ui import render
    from app.ui.main_window import QuotesPanel
    panel = QuotesPanel(database)
    open_word(qt, database, panel, "amor")
    alone = panel.all.total
    panel.near_word.setText("patria")
    panel.near_word.editingFinished.emit()
    wait(qt)
    lst = panel.all
    assert lst.near and lst.near[2] == 5
    assert "perto de patria" in panel.tabs.tabText(1)
    assert lst.sents and lst.total is not None and lst.total < alone
    set_a, set_b, _ = lst.near
    for s, part in zip(lst.sents.values(), lst.parts):
        assert render.near_ok(s.text, set_a, set_b, database.terms_for, 5)
        shown = HL_RE.findall(part)
        assert any(set(database.terms_for(h)) & set_a for h in shown), s.text
        assert any(set(database.terms_for(h)) & set_b for h in shown), s.text
    at5 = lst.total
    panel.near_dist.setValue(2)  # distância menor: menos trechos
    wait(qt)
    assert lst.near[2] == 2 and lst.total <= at5
    panel.near_word.clear()  # campo limpo: volta a todas as formas
    wait(qt)
    assert lst.near is None and lst.total == alone
    assert "perto de" not in panel.tabs.tabText(1)


def test_near_field_cleared_on_other_lemma(qt, database):
    need_corpus(database)
    from app.ui.main_window import QuotesPanel
    panel = QuotesPanel(database)
    open_word(qt, database, panel, "amor")
    panel.near_word.setText("patria")
    panel.near_word.editingFinished.emit()
    wait(qt)
    assert panel.all.near
    open_word(qt, database, panel, "amoris")  # mesmo lema: o campo fica
    assert panel.near_word.text() == "patria" and panel.all.near
    open_word(qt, database, panel, "rosa")  # outro lema: o campo se esvazia
    assert panel.near_word.text() == "" and panel.all.near is None
    assert "perto de" not in panel.tabs.tabText(1)


def test_context_dialog_close_in_portuguese(qt, database):
    need_corpus(database)
    from PySide6.QtWidgets import QPushButton
    from app.ui.main_window import ContextDialog
    s = database.sentences(["amor"], 0, 1)[0][0]
    dlg = ContextDialog(database, s, {"amor"})  # guardada: senão o Qt a apaga antes da leitura
    texts = {b.text() for b in dlg.findChildren(QPushButton)}
    assert "Fechar" in texts and "Close" not in texts


# -- concordância ----------------------------------------------------------------------------------
def test_kwic_toggle(qt, database):
    need_corpus(database)
    from app.ui import render
    from app.ui.main_window import QuotesPanel
    panel = QuotesPanel(database)
    panel.set_queries("amor", "amor", ["amor"], "amor")
    wait(qt)
    lst = panel.exact
    items = [(s, render.hit_spans(s.text, lst.termset, database.terms_for)) for s in lst.sents.values()]
    assert all(spans for _, spans in items)
    html = render.kwic_html(items)
    assert html.count('<span class="hl">') == sum(len(sp) for _, sp in items)
    lst.kwic_btn.click()
    assert panel.kwic and panel.all.kwic_btn.isChecked()
    assert "amor" in lst.view.toPlainText()
    lst.kwic_btn.click()
    assert not panel.kwic and not panel.all.kwic_btn.isChecked()


# -- citações do Lewis & Short ---------------------------------------------------------------------
def test_ls_citations_open_passage(qt, database, monkeypatch):
    need_corpus(database)
    if "cite_map" not in database.tables:
        pytest.skip("citações ainda não ligadas (build_cites.py)")
    from app.core.lookup import Lookup
    from app.core.textnorm import ENCLITICS, WORD_RE, normalize_token
    from app.ui import render
    from app.ui import main_window as mw
    res = Lookup(database).resolve("amo")
    html, forms, _ = render.entry_html(database, res)
    links = re.findall(r'href="cite:(\d+)\.([01])">(.*?)</a>', html)
    assert len(links) >= 40
    fs = set(forms) | set(database.derived_forms("amo"))  # amantem, amatus...
    with_word = 0
    for sid, ok, _ in links:
        s = database.sentence(int(sid))
        assert s is not None
        words = {normalize_token(m.group()) for m in WORD_RE.finditer(s.text)}
        words |= {w[:-len(e)] for w in words for e in ENCLITICS if w.endswith(e)}  # amatque -> amat
        has = bool(words & fs)
        with_word += has
        if ok == "1":
            assert has, s.text
    assert with_word >= 0.6 * len(links)
    # Ter. And. 1, 2, 14 -> Andria, verso 185 ("Meum gnatum rumor est amare")
    andria = next(sid for sid, _, lab in links if "And. 1, 2, 14" in lab)
    s = database.sentence(int(andria))
    assert s.work.title == "Andria" and "amare" in s.text
    # clique: abre a janela de contexto com o trecho citado
    opened = []
    monkeypatch.setattr(mw.ContextDialog, "exec", lambda self: opened.append(self) or 0)
    win = mw.MainWindow(database)
    win.navigate("amo")
    win.on_link("cite", f"{andria}.1")
    assert opened and "Meum gnatum rumor est amare" in opened[0].findChild(mw.QTextBrowser).toPlainText()
    win.close()


def test_link_cites_alignment():
    """Os spans de referência sem URN (fora de cite_map) não deslocam os links."""
    from app.ui.render import link_cites
    body = ('<span class="ref">Cic. Off. 1, 2</span> x <span class="ref">sem URN</span> '
            '<span class="ref">Verg. <i>A.</i> 1, 5</span> <span class="ref">Liv. 2, 3</span>')
    out = link_cites(body, [("Cic. Off. 1, 2", 11, 1), ("Verg. A. 1, 5", 22, 0), ("Liv. 2, 3", 0, 0)])
    assert '<a href="cite:11.1">Cic. Off. 1, 2</a>' in out
    assert '<span class="ref">sem URN</span>' in out
    assert '<a href="cite:22.0">Verg. <i>A.</i> 1, 5</a>' in out
    assert '<span class="ref">Liv. 2, 3</span>' in out  # sem trecho: sem link
