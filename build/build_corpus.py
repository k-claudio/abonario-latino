"""Corpus de abonações -> authors, works, sentences, sent_fts, variants, term_freq e work_vocab.

Fontes, nesta ordem:
1. os textos lematizados da lascivaroma (lascivaroma.py): lema dado pelo contexto;
2. as obras da digilibLT que a lascivaroma não traz (digiliblt.py, baixadas do site): lema dado
   pelo léxico (WsMarker), com o mesmo filtro de língua da Wikisource;
3. a Wikisource latina (wikisource.py), só os autores que não estão na lascivaroma: lema dado
   pelo léxico (WsMarker), e só os trechos com 60% ou mais de palavras latinas conhecidas.

* Cada trecho recebe um número (rk), que é o rowid no índice de texto: o bloco do período da
  obra (db.PERIOD_BLOCK) mais um sorteio único. O programa intercala os blocos pelo sorteio, e as
  abonações de uma palavra saem misturadas entre autores e épocas; com filtro de período, a busca
  e a contagem ficam num bloco só.
* Trechos repetidos (o mesmo texto em duas coleções ou edições) entram uma vez só; a chave é
  o esqueleto das palavras (skel2), que ignora a pontuação e as diferenças de grafia.
* `work_vocab` conta, por obra, as palavras de cada lema dado pelo lematizador.

Teste rápido, com alguns textos espalhados pelas coleções: ABONARIO_LIMIT=20.
"""
from __future__ import annotations

import collections
import hashlib
import os
import random
import sqlite3
import time

from common import DB_PATH, check_disk, log
from build_lexicon import load_normalizer
from app.core.db import PERIOD_BLOCK, RK_BITS
from app.core.textnorm import MAYBE, SURE, WORD_RE, normalize_token, skel2
import digiliblt as dl
import lascivaroma as lr
import textproc
import wikisource as ws
from autores_latinos import WS_SKIP, period_of as author_period, ws_author_info

LIMIT = int(os.environ.get("ABONARIO_LIMIT", "0"))
RK_SPACE = 1 << RK_BITS  # sorteio de cada trecho (a parte baixa do rk; a alta é o bloco do período)
MIN_KNOWN = 0.6     # Wikisource: parte mínima de palavras latinas conhecidas num trecho
# Wikisource, poda dos lemas possíveis pela estatística da lascivaroma (decisão do usuário,
# 07/12/2026): numa forma vista ao menos MIN_FORM_N vezes, sai o lema que o lematizador
# escolheu em menos de MIN_SHARE delas (est: sai edo)
MIN_FORM_N = 20
MIN_SHARE = 0.01


class CorpusWriter:
    def __init__(self, db: sqlite3.Connection) -> None:
        self.db = db
        self.author_ids: dict[str, int] = {}
        self.work_ids: dict[tuple[str, str], int] = {}
        self.seen: set[int] = set()
        self.used_rk: set[int] = set()
        self.skel_memo: dict[str, str] = {}
        self.next_sid = 1
        self.sent_rows: list[tuple] = []
        self.fts_rows: list[tuple] = []
        self.work_counts: dict[int, int] = {}
        self.vocab: collections.Counter[str] = collections.Counter()
        self.dups = 0
        self.rng = random.Random(20261206)
        self.work_period: dict[int, str] = {}
        # obras cujo período só se decide no fim (Wikisource: o mais comum do autor); os trechos
        # delas esperam numa tabela temporária, porque o rk depende do período
        self.pending: set[int] = set()
        db.execute("CREATE TEMP TABLE IF NOT EXISTS pending_units(id INTEGER PRIMARY KEY, work_id INTEGER, "
                   "r INTEGER, text TEXT, loc TEXT, terms TEXT)")

    def author(self, name: str, birth: int | None = None, death: int | None = None) -> int:
        name = (name or "").strip() or "Anônimo"
        aid = self.author_ids.get(name)
        if aid is None:
            cur = self.db.execute("INSERT INTO authors(name, birth, death) VALUES (?,?,?)", (name, birth, death))
            aid = self.author_ids[name] = cur.lastrowid
        elif birth is not None or death is not None:
            self.db.execute("UPDATE authors SET birth=coalesce(birth,?), death=coalesce(death,?) WHERE id=?",
                            (birth, death, aid))
        return aid

    def work(self, source: str, key: str, title: str, author_id: int, period: str, year: int | None,
             ref: str) -> int:
        wid = self.work_ids.get((source, key))
        if wid is None:
            cur = self.db.execute(
                "INSERT INTO works(author_id, title, period, year, source, ref) VALUES (?,?,?,?,?,?)",
                (author_id, title, period, year, source, ref))
            wid = self.work_ids[(source, key)] = cur.lastrowid
            self.work_period[wid] = period or ""
        return wid

    def _dedup_key(self, text: str) -> int:
        sk = []
        memo = self.skel_memo
        for w in WORD_RE.findall(text):
            lw = w.lower()
            s = memo.get(lw)
            if s is None:
                s = memo[lw] = skel2(lw)
            sk.append(s)
        return int.from_bytes(hashlib.blake2b(" ".join(sk).encode(), digest_size=8).digest(), "little")

    def add_unit(self, work_id: int, text: str, loc: str, terms: list[str], lemma_keys: list[str]) -> bool:
        k = self._dedup_key(text)
        if k in self.seen:
            self.dups += 1
            return False
        self.seen.add(k)
        r = self.rng.randrange(1, RK_SPACE)  # sorteio único no corpus inteiro (intercala os blocos)
        while r in self.used_rk:
            r = self.rng.randrange(1, RK_SPACE)
        self.used_rk.add(r)
        if work_id in self.pending:
            self.db.execute("INSERT INTO temp.pending_units VALUES (?,?,?,?,?,?)",
                            (self.next_sid, work_id, r, text, loc or None, " ".join(terms)))
        else:
            rk = (PERIOD_BLOCK.get(self.work_period.get(work_id, ""), PERIOD_BLOCK[""]) << RK_BITS) | r
            self.sent_rows.append((self.next_sid, work_id, rk, text, loc or None))
            self.fts_rows.append((rk, " ".join(terms)))
        self.next_sid += 1
        self.work_counts[work_id] = self.work_counts.get(work_id, 0) + 1
        self.vocab.update(lemma_keys)
        if len(self.sent_rows) >= 20000:
            self.flush()
        return True

    def end_work(self, work_id: int) -> None:
        """Grava o vocabulário da obra (só das palavras dos trechos que entraram)."""
        if self.vocab:
            self.db.executemany("INSERT INTO work_vocab(work_id, lemma, n) VALUES (?,?,?) "
                                "ON CONFLICT(work_id, lemma) DO UPDATE SET n = n + excluded.n",
                                ((work_id, k, n) for k, n in self.vocab.items()))
            self.vocab.clear()

    def flush(self) -> None:
        if self.sent_rows:
            self.db.executemany("INSERT INTO sentences(id, work_id, rk, text, loc) VALUES (?,?,?,?,?)",
                                self.sent_rows)
            self.db.executemany("INSERT INTO sent_fts(rowid, terms) VALUES (?,?)", self.fts_rows)
            self.sent_rows.clear()
            self.fts_rows.clear()

    def resolve_pending(self, periods: dict[int, str]) -> int:
        """Grava os trechos das obras de período pendente, com o período decidido no fim."""
        self.flush()
        n = last = 0
        while True:  # em lotes, para não pôr tudo na memória
            rows = self.db.execute("SELECT id, work_id, r, text, loc, terms FROM temp.pending_units "
                                   "WHERE id > ? ORDER BY id LIMIT 20000", (last,)).fetchall()
            if not rows:
                break
            for sid, wid, r, text, loc, terms in rows:
                rk = (PERIOD_BLOCK.get(periods.get(wid, ""), PERIOD_BLOCK[""]) << RK_BITS) | r
                self.sent_rows.append((sid, wid, rk, text, loc))
                self.fts_rows.append((rk, terms))
                last = sid
            n += len(rows)
            self.flush()
        self.db.execute("DELETE FROM temp.pending_units")
        self.pending.clear()
        return n


def create_tables(db: sqlite3.Connection) -> None:
    # journal_mode=DELETE: se a construção cair no meio, o dicionário já gravado não se perde
    db.executescript(
        """
        PRAGMA journal_mode=DELETE; PRAGMA synchronous=OFF; PRAGMA cache_size=-200000;
        DROP TABLE IF EXISTS authors; DROP TABLE IF EXISTS works; DROP TABLE IF EXISTS sentences;
        DROP TABLE IF EXISTS sent_fts; DROP TABLE IF EXISTS variants; DROP TABLE IF EXISTS term_freq;
        DROP TABLE IF EXISTS work_vocab;
        CREATE TABLE authors(id INTEGER PRIMARY KEY, name TEXT NOT NULL, birth INTEGER, death INTEGER);
        CREATE TABLE works(id INTEGER PRIMARY KEY, author_id INTEGER, title TEXT, period TEXT, year INTEGER,
                           source TEXT, ref TEXT, nsent INTEGER);
        CREATE TABLE sentences(id INTEGER PRIMARY KEY, work_id INTEGER NOT NULL, rk INTEGER NOT NULL,
                               text TEXT NOT NULL, loc TEXT);
        CREATE VIRTUAL TABLE sent_fts USING fts5(terms, content='', detail=none,
            tokenize="unicode61 remove_diacritics 0 tokenchars '-'''");
        CREATE TABLE variants(tok TEXT PRIMARY KEY, terms TEXT NOT NULL) WITHOUT ROWID;
        CREATE TABLE term_freq(term TEXT PRIMARY KEY, n INTEGER NOT NULL) WITHOUT ROWID;
        CREATE TABLE work_vocab(work_id INTEGER NOT NULL, lemma TEXT NOT NULL, n INTEGER NOT NULL,
                                PRIMARY KEY(work_id, lemma)) WITHOUT ROWID;
        """
    )


def do_lascivaroma(cw: CorpusWriter, marker: lr.Marker) -> None:
    n = 0
    for info, xml in lr.iter_texts(limit=LIMIT):
        aid = cw.author(info.author, info.birth, info.death)
        year = info.year if info.birth is None and info.death is None else None
        wid = cw.work(info.collection, info.stem, info.title, aid, info.period, year, info.urn)
        for text, loc, toks in lr.units(xml):
            terms, keys = marker.unit_terms(toks)
            cw.add_unit(wid, text, loc, terms, keys)
        cw.end_work(wid)
        n += 1
        if n % 25 == 0:
            cw.flush()
            log(f"  lascivaroma: {n} textos, {cw.next_sid - 1} trechos, {cw.dups} repetidos")
            check_disk()
    cw.flush()
    log(f"lascivaroma OK: {n} textos, {cw.next_sid - 1} trechos, {cw.dups} repetidos")
    marker.report()


class WsMarker:
    """Marcas de lema da Wikisource, que não tem lematizador: as do léxico, com a regra do
    particípio e do comparativo (decisão do usuário: marcar os dois).

    * Se os lemas possíveis de uma forma são todos da mesma família (amatus: amo ou amatus),
      a marca vira certa (0) para todos. A palavra de origem recebe a mesma marca da palavra
      (diuisa: 0diuisus e 0diuido).
    * Numa forma ambígua, sai o lema possível que o lematizador da lascivaroma quase nunca dá a
      ela (form_stats); se sobra um lema só, ele vira certo (est: 0sum, sem edo).
    * O vocabulário da obra conta, por palavra, a palavra de origem do lema; numa forma que
      continua ambígua, o lema mais frequente na lascivaroma.
    """

    def __init__(self, normalizer, base_keys: dict[str, set[str]], freq: dict[str, int],
                 form_stats: dict[str, collections.Counter[str]]) -> None:
        self.N = normalizer
        self.base = base_keys
        self.freq = freq
        self.form_stats = form_stats
        self.memo: dict[str, tuple[list[str], list[str], bool]] = {}
        self.st: collections.Counter[str] = collections.Counter()

    def root(self, k: str, keys: set[str]) -> str:
        bs = self.base.get(k)
        if not bs:
            return k
        inside = sorted(b for b in bs if b in keys)
        return inside[0] if inside else min(bs)

    def word(self, w: str) -> tuple[list[str], list[str], bool]:
        """(termos de índice, lemas para o vocabulário, forma latina conhecida?)"""
        f = normalize_token(w)
        r = self.memo.get(f)
        if r is not None:
            return r
        terms = self.N.analyze(w)
        if len(terms) <= 1:
            return terms, [], False  # forma desconhecida (não guarda: o Normalizer já guarda)
        plain = [t for t in terms if t[:1] not in (SURE, MAYBE)]
        sure = [t[1:] for t in terms if t[:1] == SURE]
        maybe = [t[1:] for t in terms if t[:1] == MAYBE]
        fs = self.form_stats.get(f) if len(maybe) > 1 else None
        if fs and fs[""] >= MIN_FORM_N:
            kept = [k for k in maybe if fs[k] >= MIN_SHARE * fs[""]]
            if kept and len(kept) < len(maybe):
                self.st["formas ambíguas podadas pela estatística da lascivaroma"] += 1
                if len(kept) == 1:
                    sure, kept = sure + kept, []
                    self.st["formas podadas que ficaram com um lema só (marca certa)"] += 1
                maybe = kept
        keys = set(sure) | set(maybe)
        if len(maybe) > 1 and self.N.known(f) and len({self.root(k, keys) for k in maybe}) == 1:
            sure += maybe
            maybe = []
            self.st["formas com lemas da mesma família (marca certa)"] += 1
        marks = dict.fromkeys(SURE + k for k in sure)
        for k in sure:
            for b in self.base.get(k, ()):
                marks.setdefault(SURE + b)
        for k in maybe:
            marks.setdefault(MAYBE + k)
            for b in self.base.get(k, ()):
                if SURE + b not in marks:
                    marks.setdefault(MAYBE + b)
        vocab = list(dict.fromkeys(self.root(k, keys) for k in sure))
        roots = {self.root(k, keys) for k in maybe} - set(vocab)
        if roots:
            vocab.append(max(sorted(roots), key=lambda k: self.freq.get(k, 0)))
        r = self.memo[f] = (plain + list(marks), vocab, True)
        return r

    def unit(self, text: str) -> tuple[list[str], list[str], float]:
        """(termos do trecho, lemas para o vocabulário, parte de palavras conhecidas)."""
        terms: dict[str, None] = {}
        vocab: list[str] = []
        n = known = 0
        for w in WORD_RE.findall(text):
            t, v, k = self.word(w)
            terms.update(dict.fromkeys(t))
            vocab.extend(v)
            n += 1
            known += k
        return list(terms), vocab, (known / n if n else 0.0)


def do_digiliblt(cw: CorpusWriter, wm: WsMarker) -> None:
    """Obras da digilibLT baixadas do site, depois da lascivaroma e antes da Wikisource (um texto
    repetido fica com a edição da digilibLT, que é mais cuidada)."""
    stats: collections.Counter[str] = collections.Counter()
    for w, units in dl.iter_works(limit=LIMIT):
        aid = cw.author(w.author, w.birth, w.death)
        wid = cw.work(dl.SOURCE, w.did, w.title, aid, w.period, w.year, w.ref)
        for text, loc in units:
            terms, vocab, share = wm.unit(text)
            if share < MIN_KNOWN:
                stats["trechos fora do filtro de língua"] += 1
            elif cw.add_unit(wid, text, loc, terms, vocab):
                stats["trechos novos"] += 1
            else:
                stats["trechos repetidos"] += 1
        cw.end_work(wid)
        stats["obras lidas"] += 1
    cw.flush()
    log("digilibLT OK: " + ", ".join(f"{k} {v}" for k, v in sorted(stats.items())))


def do_wikisource(cw: CorpusWriter, wm: WsMarker) -> None:
    """Wikisource latina, depois da lascivaroma (os trechos repetidos ficam com a lascivaroma).
    Período da obra: na tradução, o ano da tradução; senão as datas do autor; senão o Annus, a
    categoria de século ou o volume da Patrologia; senão o ano aproximado da tabela de autores;
    senão, no fim, o período mais comum das outras obras do mesmo autor."""
    ws.stage_dump()
    tdb = sqlite3.connect(f"file:{ws.TMP_DB.as_posix()}?mode=ro", uri=True)
    stats: collections.Counter[str] = collections.Counter()
    anonymous = {ws_author_info("")[0], ws_author_info("Auctor incertus")[0]}
    author_periods: dict[int, collections.Counter[str]] = collections.defaultdict(collections.Counter)
    blank: dict[int, int] = {}  # obra sem período -> autor
    current = None
    pages = 0
    for w, text in ws.iter_works(tdb, WS_SKIP, stats):
        if LIMIT and stats["páginas lidas"] % 40:
            continue  # teste: 1 página em 40, espalhadas pelo alfabeto
        name, birth, death, ayear = ws_author_info(w.author)
        title = w.title
        if w.translator:
            title += f" (trad. {ws_author_info(w.translator)[0]})"
            year, period = w.trans_year, ws.period_of(w.trans_year)
        elif birth is not None or death is not None:
            year, period = None, author_period(birth, death, None, "")
        elif w.period:
            year, period = w.year, w.period
        else:
            year, period = ayear, ws.period_of(ayear)
        aid = cw.author(name, birth, death)
        new_work = ("wikisource", w.key) not in cw.work_ids
        wid = cw.work("wikisource", w.key, title, aid, period, year, w.key)
        if new_work and not period and name not in anonymous:
            blank[wid] = aid
            cw.pending.add(wid)  # o rk dos trechos espera o período do autor, decidido no fim
        if wid != current:
            if current is not None:
                cw.end_work(current)
            current = wid
        loc = w.page[len(w.key) + 1:].replace("/", ", ") if w.page.startswith(w.key + "/") else ""
        for u in textproc.text_units(text):
            terms, vocab, share = wm.unit(u)
            if share < MIN_KNOWN:
                stats["trechos fora do filtro de língua (menos de 60% de palavras conhecidas)"] += 1
                continue
            if cw.add_unit(wid, u, loc, terms, vocab):
                stats["trechos novos"] += 1
                if period:
                    author_periods[aid][period] += 1
            else:
                stats["trechos repetidos (já na lascivaroma ou em outra página)"] += 1
        pages += 1
        if pages % 1000 == 0:
            cw.flush()
            log(f"  wikisource: {pages} páginas, {stats['trechos novos']} trechos novos")
            check_disk()
    if current is not None:
        cw.end_work(current)
    cw.flush()
    tdb.close()
    fixed = 0
    final: dict[int, str] = {}
    for wid, aid in blank.items():
        if author_periods.get(aid):
            final[wid] = author_periods[aid].most_common(1)[0][0]
            cw.db.execute("UPDATE works SET period=? WHERE id=?", (final[wid], wid))
            fixed += 1
    stats["obras sem período que receberam o do autor"] = fixed
    stats["trechos gravados no fim (obras de período pendente)"] = cw.resolve_pending(final)
    log(f"wikisource OK: {pages} páginas aproveitadas")
    for k, v in [*sorted(stats.items()), *wm.st.most_common()]:
        log(f"  {k}: {format(v, ',').replace(',', '.')}")


def finish(db: sqlite3.Connection, cw: CorpusWriter, normalizer) -> None:
    db.executemany("UPDATE works SET nsent=? WHERE id=?", ((n, w) for w, n in cw.work_counts.items()))
    empty = [r[0] for r in db.execute("SELECT id FROM works WHERE nsent IS NULL")]
    if empty:
        db.executemany("DELETE FROM work_vocab WHERE work_id=?", ((w,) for w in empty))
        db.executemany("DELETE FROM works WHERE id=?", ((w,) for w in empty))
        db.execute("DELETE FROM authors WHERE id NOT IN (SELECT author_id FROM works WHERE author_id IS NOT NULL)")
    log(f"obras sem nenhum trecho novo (edições repetidas), removidas: {len(empty)}")
    db.commit()
    log("gravando variantes...")
    db.executemany("INSERT OR IGNORE INTO variants VALUES (?,?)",
                   ((t, " ".join(r)) for t, r in normalizer.memo.items() if r != [t] and t))
    log("índices auxiliares...")
    db.execute("CREATE UNIQUE INDEX sentences_rk ON sentences(rk)")
    db.execute("CREATE INDEX sentences_work ON sentences(work_id)")
    db.commit()
    log("otimizando índice de texto (pode demorar)...")
    db.execute("INSERT INTO sent_fts(sent_fts) VALUES('optimize')")
    db.commit()
    db.execute("CREATE VIRTUAL TABLE temp.vocab USING fts5vocab(main, sent_fts, row)")
    db.execute("INSERT INTO term_freq SELECT term, doc FROM temp.vocab")
    db.commit()
    # total de cada lema no corpus: base das "palavras características" do vocabulário de uma obra
    log("totais dos lemas...")
    db.execute("DROP TABLE IF EXISTS lemma_total")
    db.execute("CREATE TABLE lemma_total(lemma TEXT PRIMARY KEY, n INTEGER NOT NULL) WITHOUT ROWID")
    db.execute("INSERT INTO lemma_total SELECT lemma, sum(n) FROM work_vocab GROUP BY lemma")
    db.commit()
    def fmt(n: int | None) -> str:
        return f"{n or 0:,}".replace(",", ".")

    for t in ("authors", "works", "sentences", "variants", "term_freq", "work_vocab"):
        log(f"  {t}: {fmt(db.execute(f'SELECT count(*) FROM {t}').fetchone()[0])}")
    for period, nw, ns in db.execute("SELECT period, count(*), sum(nsent) FROM works GROUP BY 1 ORDER BY 3 DESC"):
        log(f"  período {period}: {fmt(nw)} obras, {fmt(ns)} trechos")
    for source, nw, ns in db.execute("SELECT source, count(*), sum(nsent) FROM works GROUP BY 1 ORDER BY 3 DESC"):
        log(f"  coleção {source}: {fmt(nw)} obras, {fmt(ns)} trechos")


def build() -> None:
    check_disk()
    t0 = time.time()
    db = sqlite3.connect(DB_PATH)
    normalizer = load_normalizer(db)
    marker = lr.Marker(normalizer, lr.load_base_keys(db))
    log("normalizador carregado")
    create_tables(db)
    cw = CorpusWriter(db)
    do_lascivaroma(cw, marker)
    db.commit()
    freq = dict(db.execute("SELECT lemma, sum(n) FROM work_vocab GROUP BY lemma"))
    wm = WsMarker(normalizer, marker.base, freq, marker.form_stats)
    do_digiliblt(cw, wm)
    db.commit()
    do_wikisource(cw, wm)
    db.commit()
    finish(db, cw, normalizer)
    db.close()
    log(f"corpus pronto em {(time.time() - t0) / 60:.1f} min")


if __name__ == "__main__":
    build()
