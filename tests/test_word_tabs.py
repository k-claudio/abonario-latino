"""Duplo clique numa palavra latina das definições: abre a palavra numa aba nova."""
import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QGuiApplication, QTextCursor, QTextDocument

from app.core.textnorm import normalize_token
from app.ui.main_window import palavra_em
from test_tabs import make_window, settle, titles

QTest = pytest.importorskip("PySide6.QtTest").QTest

LATIM = {"arma", "uirumque", "cano"}


def known(w):
    return normalize_token(w) in LATIM


def test_palavra_em():
    t = "Arma virumque cano, Troiae qui primus."
    assert palavra_em(t, t.index("virumque") + 2) == (5, 13, "virumque")
    assert palavra_em(t, t.index("virumque") + 2, known) == (5, 13, "virumque")
    assert palavra_em(t, t.index(" cano")) is None  # espaço
    assert palavra_em(t, t.index(",")) is None  # pontuação
    assert palavra_em(t, t.index("Troiae") + 1, known) is None  # fora do léxico deste teste
    assert palavra_em("man (adult male human)", 1, known) is None  # inglês
    assert palavra_em("3 vezes", 0) is None  # número
    assert palavra_em("cano", 3, known) == (0, 4, "cano")


def show_word(qt, database, key="uir"):
    win = make_window(database)
    win.resize(1280, 860)
    win.show()
    if key:
        win.open_key(key)
    settle(qt)
    return win


def point_of(win, phrase, word=None):
    """Ponto (na área visível do verbete) no meio de `word`, dentro da 1ª ocorrência de `phrase`."""
    doc = win.entry.document()
    found = doc.find(phrase, 0, QTextDocument.FindCaseSensitively)
    assert not found.isNull(), phrase
    start = found.selectionStart() + (phrase.index(word) if word else 0)
    cur = QTextCursor(doc)
    cur.setPosition(start + len(word or phrase) // 2)
    win.entry.setTextCursor(cur)
    win.entry.ensureCursorVisible()
    r = win.entry.cursorRect(cur)
    return QPoint(r.center().x() + 1, r.center().y())


def dclick(qt, win, phrase, word=None):
    vp, p = win.entry.viewport(), point_of(win, phrase, word)
    QTest.mouseDClick(vp, Qt.LeftButton, Qt.NoModifier, p)
    QTest.mouseRelease(vp, Qt.LeftButton, Qt.NoModifier, p)  # a aba abre ao soltar o 2º clique
    qt.processEvents()
    settle(qt)


def test_double_click_opens_word_in_new_tab(qt, database):
    win = show_word(qt, database)
    dclick(qt, win, "Arma virumque cano", "cano")
    res = win.lookup.resolve("cano")
    assert titles(win) == ["vir", res.main[0].lemma]
    assert win.tabbar.currentIndex() == 1 and win._cur_key == res.key
    assert win.search.text() == "cano"
    win.tabbar.setCurrentIndex(0)
    assert win._cur_key == "uir"  # a 1ª aba continua com o verbete de antes
    win.hide()


def test_double_click_capitalized_word(qt, database):
    win = show_word(qt, database)
    dclick(qt, win, "Arma virumque cano", "Arma")
    assert titles(win) == ["vir", win.lookup.resolve("Arma").main[0].lemma]
    win.hide()


@pytest.mark.parametrize("phrase,word", [
    ("varão, homem", "homem"),  # português: não é forma latina
    ("I sing of arms", "sing"),  # inglês
    ("Wikcionário", None),  # título de seção
    ("Declinação de vir", "vir"),  # título da tabela
    ("Singular", None),  # tabela de declinação
])
def test_double_click_ignored(qt, database, phrase, word):
    win = show_word(qt, database)
    dclick(qt, win, phrase, word)
    assert titles(win) == ["vir"]
    win.hide()


def test_header_before_first_section_is_ignored(qt, database):
    win = show_word(qt, database, "sum")
    dclick(qt, win, "sum, esse, fuī", "esse")  # cabeçalho: "esse" é latim, mas fica fora
    assert titles(win) == ["sum"]
    win.hide()


def test_single_click_does_nothing(qt, database):
    win = show_word(qt, database)
    QTest.mouseClick(win.entry.viewport(), Qt.LeftButton, Qt.NoModifier, point_of(win, "Arma virumque cano", "cano"))
    settle(qt)
    assert titles(win) == ["vir"]
    win.hide()


def test_welcome_page_has_no_word_links(qt, database):
    win = show_word(qt, database, key=None)
    dclick(qt, win, "forma flexionada", "forma")  # "forma" também é latim
    assert titles(win) == ["Início"]
    win.hide()


def test_hover_underlines_word(qt, database):
    win = show_word(qt, database)
    vp = win.entry.viewport()
    QTest.mouseMove(vp, point_of(win, "Arma virumque cano", "cano"))
    assert [s.cursor.selectedText() for s in win.entry.extraSelections()] == ["cano"]
    assert vp.cursor().shape() == Qt.PointingHandCursor
    QTest.mouseMove(vp, point_of(win, "varão, homem", "homem"))
    assert win.entry.extraSelections() == []
    assert vp.cursor().shape() != Qt.PointingHandCursor
    win.hide()


def test_ctrl_click_in_quotes_panel_acts_as_click(qt, database):
    if not database.has_corpus:
        pytest.skip("sem os textos das abonações (etapa B)")
    win = show_word(qt, database)
    ql = win.quotes.all
    assert ql.sents, "nenhum trecho carregado"
    sid, s = next(iter(ql.sents.items()))
    QGuiApplication.clipboard().clear()
    ql.view.link_new_tab.emit("cp", str(sid))  # o que o Ctrl+clique em "copiar" pede
    assert QGuiApplication.clipboard().text().startswith(s.text)
    win.hide()
