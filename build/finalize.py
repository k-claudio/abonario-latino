"""Etapa final: tira do banco do programa o léxico de construção, ANALYZE, VACUUM e relatório.

Uso, depois de build_lexicon, build_dictionary, build_corpus, build_cites e build_grammar:
    .venv\\Scripts\\python -X utf8 build\\finalize.py [--relatorio]

* O léxico de construção (lexicon_known) sai do banco do programa. Ele vai para
  cache/build_lexicon.db junto com cópias de alt, spelling_rules e skeletons, e os testes usam o
  normalizador de lá. Depois do finalize, para reconstruir o corpus é preciso rodar antes o
  build_lexicon.py, porque o build_corpus lê o léxico do banco principal.
* A tabela cites (entrada do build_cites.py) fica no banco. Sem ela, religar as citações depois de
  uma reconstrução do corpus exigiria refazer o dicionário.
* O relatório confere o banco (quick_check), mostra os números e mede o tempo do que o programa
  faz ao abrir uma palavra: a busca, o verbete (com as tabelas e as citações) e a primeira página
  das duas abas de abonações. A contagem por período roda em segundo plano no programa e é medida
  à parte.
* --relatorio: só o relatório, sem mexer no banco.
"""
from __future__ import annotations

import sqlite3
import sys
import time

from common import CACHE, DB_PATH, check_disk, log
from app.core.db import PERIODS, Database
from app.core.lookup import Lookup
from app.core.textnorm import MAYBE, SURE, WORD_RE, lemma_key, normalize_token
from app.ui import render

BUILD_LEX = CACHE / "build_lexicon.db"
BUILD_TABLES = ("lexicon_known", "alt", "spelling_rules", "skeletons")  # copiadas para BUILD_LEX
QUERIES = ("amavissemus", "cepit", "est", "michi", "virumque", "juvenes", "adfero", "rosae", "amo",
           "edo", "res publica", "*tio")
PAGE = 25
SLOW_MS = 200  # busca + verbete + primeira página das abonações


def _ms(t: float) -> float:
    return (time.perf_counter() - t) * 1000


def report() -> int:
    """Mostra o relatório; devolve o número de problemas."""
    problems = 0
    con = sqlite3.connect(DB_PATH.resolve().as_uri() + "?mode=ro", uri=True)
    check = con.execute("PRAGMA quick_check").fetchone()[0]
    con.close()
    log(f"quick_check: {check}")
    problems += check != "ok"

    db = Database(DB_PATH)
    lk = Lookup(db)
    c = db.conn
    log(f"tamanho do banco: {DB_PATH.stat().st_size / 2**20:.0f} MB")
    for k, v in db.stats.items():
        log(f"  {k}: {v:,}".replace(",", "."))
    if db.has_corpus:
        for period, n, s in c.execute(
                "SELECT coalesce(period,''), count(*), sum(nsent) FROM works GROUP BY 1 ORDER BY 3 DESC"):
            log(f"  obras {PERIODS.get(period, 'sem período')}: {n:,} obras; {s or 0:,} trechos".replace(",", "."))
    else:
        log("  AVISO: banco sem os textos das abonações")
        problems += 1
    if "cite_map" in db.tables:
        n, linked, ok = c.execute("SELECT count(*), sum(sid > 0), sum(ok) FROM cite_map").fetchone()
        log(f"  citações do Lewis & Short: {linked:,} de {n:,} ligadas a trechos ({ok:,} conferidas)"
            .replace(",", "."))
    else:
        log("  AVISO: sem cite_map (rode build_cites.py)")
        problems += 1
    if db.has_grammar:
        log(f"  gramática: {c.execute('SELECT count(*) FROM grammar_secs').fetchone()[0]} §§, "
            f"{c.execute('SELECT count(*) FROM grammar_pages').fetchone()[0]} páginas")
    else:
        log("  AVISO: sem a gramática (rode build_grammar.py)")
        problems += 1
    if "lexicon_known" in db.tables:
        log("  o léxico de construção ainda está no banco (o finalize ainda não rodou)")

    slow = 0
    for q in QUERIES:
        t = time.perf_counter()
        res = lk.resolve(q)
        lemma = ""
        if res.found:
            render.entry_html(db, res)
            lemma = res.main[0].lemma
        t_entry = _ms(t)
        # aba "esta forma": a forma (ou a expressão, em sequência); aba "todas as formas": as marcas
        # do lema, como no painel
        words = [normalize_token(w) for w in WORD_RE.findall(res.query)] if not res.wildcard else []
        t = time.perf_counter()
        n_form = n_lemma = 0
        if len(words) > 1:
            n_form = len(db.sentences(words, 0, PAGE, op="AND",
                                      accept=lambda s, w=words: render.contains_phrase(s, w, db.terms_for))[0])
        elif words:
            n_form = len(db.sentences(words, 0, PAGE)[0])
        key = lemma_key(lemma) if lemma and len(WORD_RE.findall(lemma)) == 1 else ""
        terms = [SURE + key, MAYBE + key] if key else []
        if terms:
            n_lemma = len(db.sentences(terms, 0, PAGE)[0])
        t_pages = _ms(t)
        t = time.perf_counter()
        counts = [sum(db.period_counts(x).values()) for x in (words if len(words) == 1 else [], terms) if x]
        t_count = _ms(t)
        flag = " LENTA" if t_entry + t_pages > SLOW_MS else ""
        slow += bool(flag)
        found = f"{lemma} via={res.via!r}" if lemma else f"{len(res.wildcard)} verbetes" if res.wildcard else "—"
        log(f"  {q!r}: {found} | busca+verbete {t_entry:.0f} ms | 1ª página (forma {n_form}, lema {n_lemma}) "
            f"{t_pages:.0f} ms | contagem {'/'.join(f'{x:,}'.replace(',', '.') for x in counts) or '-'} "
            f"{t_count:.0f} ms{flag}")
    log(f"consultas acima de {SLOW_MS} ms: {slow} de {len(QUERIES)}; problemas: {problems}")
    return problems


def finalize() -> None:
    check_disk()
    db = sqlite3.connect(DB_PATH)
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "lexicon_known" in tables:  # léxico de construção: para fora do banco do programa
        BUILD_LEX.unlink(missing_ok=True)
        db.execute("ATTACH ? AS b", (str(BUILD_LEX),))
        for t in BUILD_TABLES:
            if t in tables:
                db.execute(f"CREATE TABLE b.{t} AS SELECT * FROM main.{t}")
        db.commit()
        db.execute("DETACH b")
        db.execute("DROP TABLE lexicon_known")
        db.commit()
        log(f"léxico de construção copiado para {BUILD_LEX} e tirado do banco")
    else:
        log("o léxico de construção já tinha saído do banco")
    log("ANALYZE...")
    db.execute("ANALYZE")
    db.commit()
    log("VACUUM...")
    db.execute("VACUUM")
    db.close()


if __name__ == "__main__":
    if "--relatorio" not in sys.argv[1:]:
        finalize()
    sys.exit(1 if report() else 0)
