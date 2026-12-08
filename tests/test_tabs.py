"""Abas: cada aba guarda a sua palavra, o seu "voltar/avançar" e a sua posição."""
import pytest
from PySide6.QtCore import Qt, QThreadPool


def make_window(database):
    from app.ui.main_window import MainWindow
    win = MainWindow(database)
    win.persist = False  # não grava preferências do usuário
    return win


def settle(qt):
    """Espera as tarefas em segundo plano (contagens) e processa os avisos delas."""
    QThreadPool.globalInstance().waitForDone()
    qt.processEvents()


def titles(win):
    return [win.tabbar.tabText(i) for i in range(win.tabbar.count())]


def test_each_tab_keeps_its_word(qt, database):
    win = make_window(database)
    assert titles(win) == ["Início"]
    win.open_key("amo")
    win.new_tab()
    win.open_key("capio")
    settle(qt)
    assert titles(win) == ["amō", "capiō"]
    win.tabbar.setCurrentIndex(0)
    assert win._cur_key == "amo" and win.quotes.lemma == "amō"
    assert win.windowTitle().startswith("amō")
    win.tabbar.setCurrentIndex(1)
    assert win._cur_key == "capio" and win.quotes.lemma == "capiō"
    settle(qt)


def test_history_is_per_tab(qt, database):
    win = make_window(database)
    win.open_key("amo")
    win.open_key("sum")
    win.new_tab()
    win.open_key("capio")
    assert not win.act_back.isEnabled()  # aba nova: só uma palavra, nada para voltar
    win.tabbar.setCurrentIndex(0)
    assert win.act_back.isEnabled()
    win.go_history(-1)
    assert win._cur_key == "amo"
    win.tabbar.setCurrentIndex(1)
    assert win._cur_key == "capio"  # o "voltar" da primeira aba não mexeu na segunda
    settle(qt)


def test_close_tabs(qt, database):
    win = make_window(database)
    win.open_key("amo")
    win.new_tab()
    win.open_key("capio")
    win.close_tab(1)  # fecha a aba atual: volta para a vizinha
    assert titles(win) == ["amō"] and win._cur_key == "amo"
    win.close_tab(0)  # última aba: não fecha, volta para o início
    assert titles(win) == ["Início"]
    assert win._cur_key is None and win.history == []
    settle(qt)


def test_link_opens_in_new_tab(qt, database):
    win = make_window(database)
    win.open_key("amo")
    win.on_link_new_tab("w", "rosa")  # o que o Ctrl+clique / botão do meio num link faz
    assert win.tabbar.count() == 2 and win.tabbar.currentIndex() == 1
    assert win._cur_key == "rosa"
    win.tabbar.setCurrentIndex(0)
    assert win._cur_key == "amo"
    settle(qt)


def test_alt_enter_searches_in_new_tab(qt, database):
    QTest = pytest.importorskip("PySide6.QtTest").QTest
    win = make_window(database)
    win.open_key("amo")
    win.search.setText("cepit")
    QTest.keyClick(win.search, Qt.Key_Return, Qt.AltModifier)
    assert titles(win) == ["amō", "capiō"]
    assert win._cur_key == "capio"
    settle(qt)


def test_list_marks_open_entry(qt, database):
    win = make_window(database)
    win.navigate("amavissemus")
    assert win.model.heads[win.list.currentIndex().row()][0] == "amo"
    win.open_key("rosa")
    assert win.model.heads[win.list.currentIndex().row()][0] == "rosa"
    settle(qt)
