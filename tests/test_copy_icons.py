"""Ícones de copiar: um ao lado de cada fonte de definição e um, ao lado da palavra, para todas as fontes."""
import pytest
from PySide6.QtCore import QPoint, Qt, QUrl
from PySide6.QtGui import QGuiApplication, QTextCursor, QTextDocument

from app.ui import themes
from app.ui.main_window import ICONE_COPIAR, section_text
from test_tabs import settle, titles
from test_word_tabs import show_word

QTest = pytest.importorskip("PySide6.QtTest").QTest

OBJ = chr(0xFFFC)  # caractere que ocupa, no texto do documento, o lugar de uma imagem
TODAS = "Copiar as definições de todas as fontes"
WIK = "Copiar a definição (Wikcionário)"
FAR = "Copiar a definição (Faria)"
WIKT = "Copiar a definição (Wiktionary)"
LS = "Copiar a definição (Lewis & Short)"
ALL_TIPS = [TODAS, WIK, FAR, WIKT, LS]


def icons(win):
    """(posição, link, dica) de cada ícone de copiar do verbete exibido, na ordem do texto."""
    out = []
    b = win.entry.document().begin()
    while b.isValid():
        it = b.begin()
        while not it.atEnd():
            f = it.fragment()
            fmt = f.charFormat()
            if f.isValid() and fmt.isImageFormat() and fmt.toImageFormat().name() == ICONE_COPIAR:
                out.append((f.position(), fmt.anchorHref(), fmt.toolTip()))
            it += 1
        b = b.next()
    return out


def tips(win):
    return [tip for _, _, tip in icons(win)]


def click_icon(qt, win, tip):
    """Clica com o mouse no meio do ícone de copiar que tem a dica `tip`."""
    pos = next(p for p, _, t in icons(win) if t == tip)
    cur = QTextCursor(win.entry.document())
    cur.setPosition(pos)
    win.entry.setTextCursor(cur)
    win.entry.ensureCursorVisible()
    r = win.entry.cursorRect(cur)
    QTest.mouseClick(win.entry.viewport(), Qt.LeftButton, Qt.NoModifier, QPoint(r.left() + 7, r.center().y()))
    qt.processEvents()


def clipboard():
    return QGuiApplication.clipboard().text()


def test_icons_in_entry(qt, database):
    win = show_word(qt, database)
    # a Declinação fica sem ícone
    assert tips(win) == ALL_TIPS
    hrefs = [h for _, h, _ in icons(win)]
    assert hrefs[0] == "copy:todas" and all(h.startswith("copy:") for h in hrefs)
    win.hide()


def test_no_icons_on_welcome_page(qt, database):
    win = show_word(qt, database, key=None)
    assert icons(win) == []
    win.hide()


def test_click_copies_one_source(qt, database):
    win = show_word(qt, database)
    QGuiApplication.clipboard().clear()
    click_icon(qt, win, WIK)
    assert clipboard() == "vir\nsubstantivo\n1. varão, homem"
    assert win.statusBar().currentMessage() == "Definição copiada (Wikcionário)."
    QGuiApplication.clipboard().clear()
    click_icon(qt, win, WIKT)
    text = clipboard()
    assert text.startswith("vir\nvir m. (genitivo virī); 2ª declinação\nsubstantivo\n1. man (adult male human)\n"
                           "   Arma virumque cano.")
    assert "Wiktionary" not in text and OBJ not in text  # a palavra e a definição, sem a fonte
    assert titles(win) == ["vir"]  # copiar não abre aba
    win.hide()


def test_click_copies_all_sources(qt, database):
    win = show_word(qt, database)
    QGuiApplication.clipboard().clear()
    click_icon(qt, win, TODAS)
    text = clipboard()
    assert text.startswith("vir\nsubstantivo\n1. varão, homem\n\nvir, viri, subs. m.")  # fontes separadas
    for name in ("Wikcionário", "Dicionário Escolar", "Lewis & Short", "Declinação", "nominativo"):
        assert name not in text, name
    assert OBJ not in text
    assert win.statusBar().currentMessage() == \
        "Definições copiadas (Wikcionário, Faria, Wiktionary, Lewis & Short)."
    win.hide()


def test_ctrl_click_on_icon_copies_without_new_tab(qt, database):
    win = show_word(qt, database)
    QGuiApplication.clipboard().clear()
    win.entry.link_new_tab.emit("copy", "todas")  # o que o Ctrl+clique (ou o botão do meio) pede
    assert clipboard().startswith("vir\nsubstantivo")
    assert titles(win) == ["vir"]
    win.hide()


def test_icons_follow_theme(qt, database):
    win = show_word(qt, database)
    try:
        win.apply_theme("escuro", save=False)
        assert tips(win) == ALL_TIPS
        img = win.entry.document().resource(QTextDocument.ImageResource, QUrl(ICONE_COPIAR))
        colors = {img.pixelColor(x, y).name() for x in range(img.width()) for y in range(img.height())
                  if img.pixelColor(x, y).alpha() == 255}
        assert colors == {themes.THEMES["escuro"]["css"]["muted"]}
    finally:
        win.apply_theme("claro", save=False)  # não deixa o tema escuro para os outros testes
    win.hide()


def test_icons_survive_tab_switch(qt, database):
    win = show_word(qt, database)
    win.new_tab()
    settle(qt)
    assert icons(win) == []  # aba nova: página inicial
    win.tabbar.setCurrentIndex(0)
    settle(qt)
    assert tips(win) == ALL_TIPS
    win.hide()


def test_copied_text_rules(qt, database):
    body = (
        "<h1>vir</h1><h2>Wiktionary</h2>"
        "<p>1. Homem adulto.</p>"
        "<p style='margin-left: 12px'>Exemplo recuado.</p>"
        "<ol><li>item numerado</li></ol>"
        "<table><tr><td>tabela</td></tr></table>"
        "<h3>subtítulo</h3><p>Fim.</p>"
        "<h2>Declinação de vir</h2><p>virī</p>"
    )
    doc = QTextDocument()
    doc.setHtml(body)
    b = doc.begin()
    while b.text() != "Wiktionary":
        b = b.next()
    expected = "1. Homem adulto.\n   Exemplo recuado.\n1. item numerado\nsubtítulo\nFim."
    assert section_text(b) == expected

    win = show_word(qt, database)
    win.set_entry(body)
    assert tips(win) == [TODAS, WIKT]
    win.copy_definition("todas")
    assert clipboard() == "vir\n" + expected
    win.hide()
