"""Busca nas definições (busca reversa), em português e em inglês."""


def test_portuguese_definitions(database):
    assert "uir" in database.search_definitions("varão homem", limit=100000)
    assert "uir" in database.search_definitions("varao homem", limit=100000)  # sem acento


def test_english_definitions(database):
    assert "rosa" in database.search_definitions("rose", limit=100000)


def test_truncation_notice(database):
    from app.ui import render
    keys = database.search_definitions("de", limit=300)
    assert len(keys) == 301
    page = render.definitions_html(database, "de", keys)
    assert "Mais de 300 verbetes" in page


def test_list_shows_lemmas(database):
    from app.ui import render
    page = render.definitions_html(database, "rose", ["rosa", "uir"])
    assert 'href="l:uir">vir</a>' in page  # o lema com a grafia do dicionário, e o link pela chave
