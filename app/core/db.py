"""Acesso somente leitura ao banco abonario_latino.db (nenhum acesso à rede)."""
from __future__ import annotations

import bisect
import math
import os
import re
import sqlite3
import sys
import threading
from dataclasses import dataclass
from pathlib import Path

from .textnorm import (LEMMA_ALIAS, MAYBE, SKIP_SKELETON_BELOW, SURE, Rules, fold, lemma_key, make_terms_lookup,
                       skel1, skel2)

DB_NAME = "abonario_latino.db"
# períodos das obras (works.period): clássico até 200, tardio 200-600, medieval 600-1450,
# moderno depois de 1450
PERIODS = {"CL": "clássico", "TA": "tardio", "ME": "medieval", "MO": "moderno"}
# Número de cada trecho (rk, o rowid do índice de texto) = bloco do período << RK_BITS | sorteio.
# Sem filtro, os blocos são intercalados pelo sorteio (a ordem aleatória de sempre, misturando
# autores e épocas); com filtro de período, a busca e a contagem ficam no bloco dele.
RK_BITS = 24
RK_MASK = (1 << RK_BITS) - 1
PERIOD_BLOCK = {"CL": 1, "TA": 2, "ME": 3, "MO": 4, "": 5}


def find_db() -> Path | None:
    """Procura o banco ao lado do executável, na pasta data/ do projeto ou em %LOCALAPPDATA%."""
    here = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve()
    candidates = []
    if getattr(sys, "frozen", False):
        candidates += [here.parent / DB_NAME, here.parent / "data" / DB_NAME]
    else:
        root = here.parents[2]
        candidates += [root / "data" / DB_NAME]
    local = os.environ.get("LOCALAPPDATA")
    if local:
        candidates.append(Path(local) / "Programs" / "AbonarioLatino" / DB_NAME)
    env = os.environ.get("ABONARIO_LATINO_DB")
    if env:
        candidates.insert(0, Path(env))
    return next((c for c in candidates if c.exists()), None)


def year_text(y: int | None) -> str:
    """-106 -> '106 a.C.'; 1450 -> '1450'."""
    if y is None:
        return "?"
    return f"{-y} a.C." if y < 0 else str(y)


@dataclass
class Work:
    id: int
    title: str
    author: str
    birth: int | None
    death: int | None
    period: str
    year: int | None
    source: str
    ref: str
    author_id: int = 0

    def citation(self) -> str:
        who = self.author or "Autor desconhecido"
        if self.birth or self.death:
            who += f" ({year_text(self.birth)}–{year_text(self.death)})"
        s = f"{who}, {self.title}"
        if self.year and not (self.birth or self.death):
            s += f" ({year_text(self.year)})"
        return s


@dataclass
class Sentence:
    id: int
    rk: int
    work: Work
    text: str
    loc: str = ""

    def citation(self) -> str:
        """Referência com o local do trecho na obra (Annales 3.12), quando há."""
        c = self.work.citation()
        return f"{c} {self.loc}" if self.loc else c


@dataclass
class FormRow:
    """Uma leitura de uma forma: o lema (com o seu verbete) e as etiquetas."""
    lid: int
    lemma: str          # forma de citação com mácrons (amō)
    key: str            # chave do verbete (amo)
    pos: str
    disp: str           # a forma com mácrons (amāvissēmus)
    tags: str | None
    base: str | None    # palavra de origem (amō, para amātus)
    rel: str | None     # relação com ela ("perf part pass", "comp", "var tard")
    rank: int


class Database:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._local = threading.local()
        c = self.conn
        self.tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type IN ('table', 'view')")}
        self.has_corpus = {"works", "sentences", "sent_fts"} <= self.tables
        self.has_grammar = {"grammar_pages", "grammar_secs", "grammar_toc", "grammar_img",
                            "grammar_fts"} <= self.tables
        self.works: dict[int, Work] = {}
        # trechos numerados por blocos de período (bancos construídos depois de 07/12/2026)
        self.rk_blocks = self.has_corpus and (c.execute("SELECT max(rk) FROM sentences").fetchone()[0] or 0) > RK_MASK
        if self.has_corpus:
            for row in c.execute(
                "SELECT w.id, w.title, coalesce(a.name,''), a.birth, a.death, coalesce(w.period,''), w.year, "
                "w.source, w.ref, coalesce(w.author_id, 0) FROM works w LEFT JOIN authors a ON a.id = w.author_id"
            ):
                self.works[row[0]] = Work(*row)
        self.terms_for = make_terms_lookup(self.variant)
        self._heads: list[tuple[str, str]] | None = None
        self._head_folds: list[str] | None = None
        self._rules: Rules | None = None
        self.stats = {
            "verbetes": c.execute("SELECT count(*) FROM headwords").fetchone()[0],
            "formas": c.execute("SELECT count(*) FROM forms").fetchone()[0],
            "trechos": (c.execute("SELECT max(id) FROM sentences").fetchone()[0] or 0) if self.has_corpus else 0,
            "obras": len(self.works),
        }

    # uma conexão por thread (consultas longas rodam fora da interface)
    @property
    def conn(self) -> sqlite3.Connection:
        c = getattr(self._local, "conn", None)
        if c is None:
            uri = self.path.resolve().as_uri() + "?mode=ro&immutable=1"
            c = sqlite3.connect(uri, uri=True, check_same_thread=False)
            c.execute("PRAGMA cache_size=-64000")
            c.execute("PRAGMA mmap_size=268435456")
            self._local.conn = c
        return c

    @staticmethod
    def key_of(word: str) -> str:
        """Chave de verbete de um texto: dobrada, sem espaços nas pontas (o hífen fica: -que)."""
        return fold(word).strip()

    # -- lista de verbetes -----------------------------------------------------
    def headwords(self) -> list[tuple[str, str]]:
        """[(chave, lema)] em ordem alfabética (só as letras: res publica junto de respublica)."""
        if self._heads is None:
            rows = self.conn.execute("SELECT key, lemma, fold FROM headwords").fetchall()
            rows.sort(key=lambda r: (r[2], r[0]))
            self._heads = [(k, l) for k, l, _ in rows]
            self._head_folds = [f for _, _, f in rows]
        return self._heads

    def headword_position(self, prefix: str) -> int:
        self.headwords()
        return bisect.bisect_left(self._head_folds, lemma_key(prefix))

    def is_headword(self, key: str) -> bool:
        return self.conn.execute("SELECT 1 FROM headwords WHERE key=?", (self.key_of(key),)).fetchone() is not None

    def headword_lemma(self, key: str) -> str | None:
        r = self.conn.execute("SELECT lemma FROM headwords WHERE key=?", (self.key_of(key),)).fetchone()
        return r[0] if r else None

    def headwords_by_fold(self, f: str) -> list[str]:
        """Chaves cujas letras são `f` (lemma_key): respublica -> res publica, respublica."""
        return [r[0] for r in self.conn.execute("SELECT key FROM headwords WHERE fold=?", (f,))]

    def headwords_glob(self, pattern: str, limit: int = 300) -> list[str]:
        return [r[0] for r in self.conn.execute(
            "SELECT key FROM headwords WHERE key GLOB ? ORDER BY fold LIMIT ?", (self.key_of(pattern), limit))]

    def headwords_prefix(self, prefix: str, limit: int = 20) -> list[str]:
        f = lemma_key(prefix)
        if not f:
            return []
        return [r[0] for r in self.conn.execute(
            "SELECT key FROM headwords WHERE fold >= ? AND fold < ? ORDER BY fold LIMIT ?",
            (f, f + chr(0xFFFF), limit))]

    def entries(self, key: str) -> list[tuple]:
        """[(lema, fonte, homógrafo, classe, html, lid)] do verbete, na ordem das fontes."""
        return self.conn.execute(
            "SELECT lemma, source, homograph, pos, html, lid FROM entries WHERE key=? "
            "ORDER BY source, homograph, id", (self.key_of(key),)).fetchall()

    def search_definitions(self, query: str, limit: int = 300) -> list[str]:
        """Verbetes cujas definições (em português ou inglês) contêm todas as palavras."""
        words = re.findall(r"[^\W\d_]+", query.lower())
        if not words:
            return []
        q = " AND ".join(f'"{w}"' for w in dict.fromkeys(words))
        try:
            rows = self.conn.execute(
                "SELECT DISTINCT e.key FROM entries_fts f JOIN entries e ON e.id = f.rowid "
                "WHERE entries_fts MATCH ? LIMIT ?", (q, limit + 1)).fetchall()  # +1: detecta o corte
        except sqlite3.OperationalError:
            return []
        return sorted((r[0] for r in rows), key=lemma_key)

    # -- morfologia ------------------------------------------------------------------
    def lemmas_of(self, form: str) -> list[FormRow]:
        """Leituras de uma forma dobrada, do lema mais importante para o menos."""
        return [FormRow(*r) for r in self.conn.execute(
            "SELECT l.id, l.disp, l.word, l.pos, f.disp, f.tags, l.base, l.rel, l.rank "
            "FROM forms f JOIN lemmas l ON l.id = f.lid WHERE f.form = ? "
            "ORDER BY l.rank DESC, l.id, f.src, f.disp", (form,))]

    def lemma(self, lid: int) -> tuple | None:
        """(id, word, disp, pos, head, cls, base, rel, rank) do lema."""
        return self.conn.execute(
            "SELECT id, word, disp, pos, head, cls, base, rel, rank FROM lemmas WHERE id=?", (lid,)).fetchone()

    def lemmas_for_key(self, key: str) -> list[int]:
        """Lemas cuja chave é a do verbete (homógrafos), do mais importante para o menos."""
        return [r[0] for r in self.conn.execute(
            "SELECT id FROM lemmas WHERE word=? ORDER BY rank DESC, id", (self.key_of(key),))]

    def forms_of(self, lid: int) -> list[tuple[str, str, str | None, int]]:
        """[(forma dobrada, forma com mácrons, etiquetas, origem)] de um lema."""
        return self.conn.execute(
            "SELECT form, disp, tags, src FROM forms WHERE lid=? ORDER BY src, form", (lid,)).fetchall()

    def known_form(self, w: str) -> bool:
        c = self.conn
        return bool(c.execute("SELECT 1 FROM forms WHERE form=? LIMIT 1", (w,)).fetchone()
                    or c.execute("SELECT 1 FROM headwords WHERE key=?", (w,)).fetchone())

    def alt_modern(self, old: str) -> list[tuple[str, str | None]]:
        """Grafias-padrão de uma grafia variante: michi -> [("mihi", "tard")]."""
        return self.conn.execute("SELECT modern, tags FROM alt WHERE old=?", (old,)).fetchall()

    def rules(self) -> Rules:
        """Regras do Collatinus (assimilação de prefixos e contrações)."""
        if self._rules is None:
            rows = self.conn.execute("SELECT kind, a, b FROM spelling_rules").fetchall() \
                if "spelling_rules" in self.tables else []
            self._rules = Rules([(a, b) for k, a, b in rows if k == "assim"],
                                [(a, b) for k, a, b in rows if k == "contr"])
        return self._rules

    def skeleton_candidates(self, f: str, max_cands: int = 4) -> list[str]:
        """Formas conhecidas com o mesmo esqueleto de uma forma desconhecida (celum -> caelum),
        como Normalizer.respell: 1ª camada, depois a 2ª; nada se houver mais de max_cands."""
        if len(f) < SKIP_SKELETON_BELOW or "skeletons" not in self.tables:
            return []
        for layer, fn in (("1", skel1), ("2", skel2)):
            key = fn(f)
            cands = [r[0] for r in self.conn.execute("SELECT form FROM skeletons WHERE key=?", (layer + key,))]
            if fn(key) == key and self.conn.execute("SELECT 1 FROM forms WHERE form=? LIMIT 1", (key,)).fetchone():
                cands.append(key)  # forma que é o próprio esqueleto (não está na tabela)
            cands = [c for c in dict.fromkeys(cands) if c != f]
            if cands:
                return cands if len(cands) <= max_cands else []
        return []

    def variant(self, tok: str) -> str | None:
        if "variants" not in self.tables:
            return None
        r = self.conn.execute("SELECT terms FROM variants WHERE tok=?", (tok,)).fetchone()
        return r[0] if r else None

    def lemma_count(self, forms: list[str]) -> dict[str, int]:
        """Nº de lemas distintos por forma (para marcar formas ambíguas)."""
        out: dict[str, int] = {}
        for i in range(0, len(forms), 500):
            chunk = forms[i:i + 500]
            q = ",".join("?" * len(chunk))
            for f, n in self.conn.execute(
                    f"SELECT f.form, count(DISTINCT l.word) FROM forms f JOIN lemmas l ON l.id = f.lid "
                    f"WHERE f.form IN ({q}) GROUP BY f.form", chunk):
                out[f] = n
        return out

    def derived_forms(self, key: str) -> list[str]:
        """Formas dobradas das palavras derivadas de um lema (particípios, comparativos, variantes:
        amātus e amāns de amō) e dos seus equivalentes (LEMMA_ALIAS: ā de ab; maior de magnus).
        No índice de texto elas levam também a marca do lema; o painel de abonações precisa
        delas para destacar a palavra no trecho."""
        d = getattr(self, "_derived", None)
        if d is None:
            d = {}
            for lid, b in self.conn.execute("SELECT id, base FROM lemmas WHERE base IS NOT NULL AND base != ''"):
                d.setdefault(lemma_key(b), []).append(lid)
            self._derived = d
        lk = lemma_key(key)
        lids = d.get(lk, []) + [i for a in sorted(LEMMA_ALIAS.get(lk, ())) for i in self.lemmas_for_key(a)]
        out: list[str] = []
        for i in range(0, len(lids), 500):
            chunk = lids[i:i + 500]
            q = ",".join("?" * len(chunk))
            out += [r[0] for r in self.conn.execute(f"SELECT DISTINCT form FROM forms WHERE lid IN ({q})", chunk)]
        return list(dict.fromkeys(out))

    def foreign_lemmas(self, key: str, forms: list[str]) -> dict[str, set[str]]:
        """Das formas dadas (as do destaque de um lema), as que também são de lemas fora da família
        dele (o lema, as derivadas e as equivalentes), com as chaves desses lemas: em edo,
        est -> {sum}. Servem para não destacar o est de sum num trecho de edo. Só contam os lemas
        de fora pelo menos tão frequentes no corpus quanto o lema: em sum, o est fica destacado
        mesmo num trecho que tenha também edo."""
        lk = lemma_key(key)
        self.derived_forms(key)  # carrega a ligação lema de origem -> derivadas (self._derived)
        lids = self._derived.get(lk, [])
        family = {lk, *LEMMA_ALIAS.get(lk, ())}
        for i in range(0, len(lids), 500):
            chunk = lids[i:i + 500]
            q = ",".join("?" * len(chunk))
            family.update(lemma_key(r[0]) for r in self.conn.execute(
                f"SELECT word FROM lemmas WHERE id IN ({q})", chunk))
        out: dict[str, set[str]] = {}
        for i in range(0, len(forms), 500):
            chunk = forms[i:i + 500]
            q = ",".join("?" * len(chunk))
            for f, w in self.conn.execute(
                    f"SELECT f.form, l.word FROM forms f JOIN lemmas l ON l.id = f.lid WHERE f.form IN ({q})", chunk):
                k = lemma_key(w)
                if k and k not in family:
                    out.setdefault(f, set()).add(k)
        if out:
            keys = [lk, *sorted({o for os_ in out.values() for o in os_})]
            fr = self.freq([m + k for k in keys for m in (SURE, MAYBE)])
            n = {k: fr.get(SURE + k, 0) + fr.get(MAYBE + k, 0) for k in keys}
            out = {f: keep for f, os_ in out.items() if (keep := {o for o in os_ if n[o] >= n[lk]})}
        return out

    def sentence_has(self, rk: int, terms: list[str]) -> bool:
        """O trecho (rk) tem algum dos termos no índice? (ex.: a marca de outro lema: 0sum, 1sum)"""
        if not terms or not self.has_corpus:
            return False
        try:
            return self.conn.execute("SELECT 1 FROM sent_fts WHERE sent_fts MATCH ? AND rowid = ?",
                                     (self.match_expr(terms), rk)).fetchone() is not None
        except sqlite3.OperationalError:
            return False

    # -- corpus (etapa B; sem as tabelas, tudo vem vazio) ---------------------------------
    def freq(self, terms: list[str]) -> dict[str, int]:
        out: dict[str, int] = {}
        if "term_freq" not in self.tables:
            return out
        for i in range(0, len(terms), 500):
            chunk = terms[i:i + 500]
            q = ",".join("?" * len(chunk))
            out.update(self.conn.execute(f"SELECT term, n FROM term_freq WHERE term IN ({q})", chunk).fetchall())
        return out

    @staticmethod
    def match_expr(terms: list, op: str = "OR") -> str:
        """Expressão FTS5: cada termo entre aspas (termos são palavras isoladas); um grupo (tupla)
        vira "(a OR b)": [("0amor", "1amor"), ("0patria", "1patria")] com AND = os dois lemas."""
        def one(t) -> str:
            if isinstance(t, (tuple, list)):
                inner = " OR ".join('"' + x.replace('"', "") + '"' for x in t if x)
                return f"({inner})" if inner else ""
            return '"' + t.replace('"', "") + '"'
        return f" {op} ".join(x for x in (one(t) for t in terms if t) if x)

    def _ranges(self, period: str = "") -> list[tuple[int, int]]:
        """Faixas de rowid a consultar: a do período, ou as de todos (num banco sem blocos, uma só)."""
        if not self.rk_blocks:
            return [(0, 1 << 62)]
        blocks = [PERIOD_BLOCK[period]] if period in PERIODS else sorted(PERIOD_BLOCK.values())
        return [(b << RK_BITS, (b + 1) << RK_BITS) for b in blocks]

    def count_sentences(self, terms: list[str], op: str = "OR", period: str = "") -> int:
        """Trechos com os termos; com período (e banco em blocos), só os desse período."""
        if not terms or not self.has_corpus:
            return 0
        try:
            if period in PERIODS and self.rk_blocks:
                (lo, hi), = self._ranges(period)
                return self.conn.execute(
                    "SELECT count(*) FROM sent_fts WHERE sent_fts MATCH ? AND rowid >= ? AND rowid < ?",
                    (self.match_expr(terms, op), lo, hi)).fetchone()[0]
            return self.conn.execute("SELECT count(*) FROM sent_fts WHERE sent_fts MATCH ?",
                                     (self.match_expr(terms, op),)).fetchone()[0]
        except sqlite3.OperationalError:
            return 0

    def period_counts(self, terms: list[str], op: str = "OR") -> dict[str, int]:
        """{período: trechos} ("" = sem período); vazio num banco sem blocos."""
        if not terms or not self.has_corpus or not self.rk_blocks:
            return {}
        out = {}
        try:
            for p, b in PERIOD_BLOCK.items():
                n = self.conn.execute(
                    "SELECT count(*) FROM sent_fts WHERE sent_fts MATCH ? AND rowid >= ? AND rowid < ?",
                    (self.match_expr(terms, op), b << RK_BITS, (b + 1) << RK_BITS)).fetchone()[0]
                if n:
                    out[p] = n
        except sqlite3.OperationalError:
            return {}
        return out

    def count_filtered(self, terms: list[str], accept, op: str = "AND", cap: int = 300000, period: str = "",
                       periods: dict[str, int] | None = None) -> int:
        """Conta trechos que casam com os termos e passam em `accept` (ex.: expressão exata); com
        período, só os dele. Se `periods` for dado, recebe a contagem por período."""
        if not terms or not self.has_corpus:
            return 0
        n = seen = 0
        lo, hi = self._ranges(period)[0][0], self._ranges(period)[-1][1]
        try:
            cur = self.conn.execute(
                "SELECT s.text, s.work_id FROM sent_fts f JOIN sentences s ON s.rk = f.rowid "
                "WHERE sent_fts MATCH ? AND f.rowid >= ? AND f.rowid < ?", (self.match_expr(terms, op), lo, hi))
            for text, wid in cur:
                seen += 1
                w = self.works.get(wid)
                if period and w is not None and w.period != period:
                    continue
                if accept(text):
                    n += 1
                    if periods is not None and w is not None:
                        periods[w.period] = periods.get(w.period, 0) + 1
                if seen >= cap:
                    break
        except sqlite3.OperationalError:
            return 0
        return n

    def sentences(self, terms: list[str], after_rk: int = 0, limit: int = 30, period: str = "",
                  author: str = "", accept=None, op: str = "OR") -> tuple[list[Sentence], int]:
        """Trechos com qualquer um dos termos (todos, com op="AND"), numa ordem aleatória estável: a
        do sorteio (bits baixos do rk), com os blocos dos períodos intercalados. `accept(texto)` pode
        descartar trechos (ex.: só nome próprio). Devolve (trechos, cursor da próxima página)."""
        out: list[Sentence] = []
        if not terms or not self.has_corpus:
            return out, after_rk
        expr = self.match_expr(terms, op)
        ranges = self._ranges(period)
        last = after_rk
        slow = author or accept or (period and not self.rk_blocks)
        batch = max(limit * 3, 90) if slow else limit
        while len(out) < limit:
            cand: list[int] = []
            horizon = None  # um bloco com mais trechos: só vale o que veio até o último sorteio dele
            try:
                for lo, hi in ranges:
                    rks = [r[0] for r in self.conn.execute(
                        "SELECT rowid FROM sent_fts WHERE sent_fts MATCH ? AND rowid > ? AND rowid < ? "
                        "ORDER BY rowid LIMIT ?", (expr, lo + last, hi, batch))]
                    cand += rks
                    if len(rks) == batch:
                        h = rks[-1] & RK_MASK
                        horizon = h if horizon is None else min(horizon, h)
            except sqlite3.OperationalError:
                break
            if not cand:
                break
            cand.sort(key=lambda rk: rk & RK_MASK)
            if horizon is not None:
                cand = [rk for rk in cand if rk & RK_MASK <= horizon]
            q = ",".join("?" * len(cand))
            rows = {r[2]: r for r in self.conn.execute(
                f"SELECT id, work_id, rk, text, coalesce(loc, '') FROM sentences WHERE rk IN ({q})", cand)}
            for rk in cand:
                last = rk & RK_MASK
                r = rows.get(rk)
                if not r:
                    continue
                w = self.works.get(r[1])
                if w is None:
                    continue
                if period and w.period != period:
                    continue
                if author and author.lower() not in w.author.lower():
                    continue
                if accept is not None and not accept(r[3]):
                    continue
                out.append(Sentence(r[0], r[2], w, r[3], r[4]))
                if len(out) >= limit:
                    break
            if horizon is None and len(out) < limit:
                break  # todos os blocos lidos até o fim
        return out, last

    def context(self, sentence_id: int, k: int = 3) -> list[tuple[int, str]]:
        if not self.has_corpus:
            return []
        c = self.conn
        r = c.execute("SELECT work_id FROM sentences WHERE id=?", (sentence_id,)).fetchone()
        if not r:
            return []
        return c.execute("SELECT id, text FROM sentences WHERE id BETWEEN ? AND ? AND work_id=? ORDER BY id",
                         (sentence_id - k, sentence_id + k, r[0])).fetchall()

    def sentence(self, sentence_id: int) -> Sentence | None:
        if not self.has_corpus:
            return None
        r = self.conn.execute("SELECT id, work_id, rk, text, coalesce(loc, '') FROM sentences WHERE id=?",
                              (sentence_id,)).fetchone()
        w = self.works.get(r[1]) if r else None
        return Sentence(r[0], r[2], w, r[3], r[4]) if w else None

    # -- citações do Lewis & Short ligadas a trechos (build_cites.py) ---------------------------
    def ls_cites(self, key: str, source: int) -> list[list[tuple[str, int, int]]]:
        """Para cada verbete da fonte (o Lewis & Short), na ordem de entries(): as citações com URN,
        na ordem do verbete, como (texto da citação, id do trecho ou 0, 1 se o trecho tem a palavra)."""
        if not (self.has_corpus and "cite_map" in self.tables):
            return []
        c = self.conn
        eids = [r[0] for r in c.execute("SELECT id FROM entries WHERE key=? AND source=? ORDER BY homograph, id",
                                        (self.key_of(key), source))]
        return [c.execute("SELECT label, sid, ok FROM cite_map WHERE eid=? ORDER BY n", (eid,)).fetchall()
                for eid in eids]

    # -- vocabulário de uma obra ou de um autor ------------------------------------------------
    def author_works(self, author_id: int) -> list[Work]:
        return sorted((w for w in self.works.values() if w.author_id == author_id), key=lambda w: w.title)

    def vocabulary(self, work_ids: list[int], limit: int = 150) -> tuple[int, list[tuple[str, int]],
                                                                         list[tuple[str, int]]]:
        """(palavras contadas, [(lema, n)] mais frequentes, [(lema, n)] características) das obras.

        Características: lemas usados ao menos 3 vezes e, proporcionalmente, mais nas obras do que
        no resto do corpus, na ordem da log-verossimilhança (G²) — os nomes e temas próprios delas."""
        if not work_ids or "work_vocab" not in self.tables:
            return 0, [], []
        counts: dict[str, int] = {}
        for i in range(0, len(work_ids), 500):
            chunk = work_ids[i:i + 500]
            q = ",".join("?" * len(chunk))
            for k, n in self.conn.execute(
                    f"SELECT lemma, sum(n) FROM work_vocab WHERE work_id IN ({q}) GROUP BY lemma", chunk):
                counts[k] = counts.get(k, 0) + n
        total = sum(counts.values())
        top = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]
        if "lemma_total" not in self.tables or not total:
            return total, top, []
        corpus = getattr(self, "_corpus_tokens", None)
        if corpus is None:
            corpus = self._corpus_tokens = self.conn.execute("SELECT sum(n) FROM lemma_total").fetchone()[0] or 0
        rest = corpus - total
        cand = [k for k, a in counts.items() if a >= 3]
        everywhere: dict[str, int] = {}
        for i in range(0, len(cand), 500):
            chunk = cand[i:i + 500]
            q = ",".join("?" * len(chunk))
            everywhere.update(self.conn.execute(f"SELECT lemma, n FROM lemma_total WHERE lemma IN ({q})", chunk))
        scored = []
        for k in cand:
            a = counts[k]
            c = max(everywhere.get(k, a) - a, 0)  # no resto do corpus
            if rest <= 0 or a / total <= c / rest:
                continue
            e1 = total * (a + c) / (total + rest)
            e2 = rest * (a + c) / (total + rest)
            g2 = 2 * (a * math.log(a / e1) + (c * math.log(c / e2) if c else 0))
            scored.append((g2, k, a))
        scored.sort(key=lambda x: (-x[0], x[1]))
        return total, top, [(k, a) for _, k, a in scored[:limit]]

    # -- gramática (Allen & Greenough) ----------------------------------------------------
    def grammar_toc(self) -> list[tuple[int, str, str | None]]:
        """Sumário: (nível, título, página) na ordem do menu; página None é só título de grupo."""
        if not self.has_grammar:
            return []
        return self.conn.execute(
            "SELECT t.level, t.title, p.slug FROM grammar_toc t LEFT JOIN grammar_pages p ON p.id = t.page "
            "ORDER BY t.ord").fetchall()

    def grammar_page(self, ref: str) -> tuple[int, str, str, str, str] | None:
        """(id, nome, título, §§, html) da página pelo nome (1st-conjugation) ou pelo § (§184, 184.a)."""
        if not self.has_grammar:
            return None
        c = self.conn
        m = re.fullmatch(r"§?\s*(\d+)(?:\.\S*)?", ref.strip())
        if m:
            r = c.execute("SELECT page FROM grammar_secs WHERE sec=?", (int(m.group(1)),)).fetchone()
            if not r:
                return None
            return c.execute("SELECT id, slug, title, secs, html FROM grammar_pages WHERE id=?", r).fetchone()
        return c.execute("SELECT id, slug, title, secs, html FROM grammar_pages WHERE slug=?", (ref,)).fetchone()

    def grammar_neighbors(self, page_id: int) -> tuple[tuple[str, str] | None, tuple[str, str] | None]:
        """(nome, título) da página anterior e da seguinte, na ordem do livro."""
        c = self.conn
        prev = c.execute("SELECT slug, title FROM grammar_pages WHERE id < ? ORDER BY id DESC LIMIT 1",
                         (page_id,)).fetchone()
        nxt = c.execute("SELECT slug, title FROM grammar_pages WHERE id > ? ORDER BY id LIMIT 1",
                        (page_id,)).fetchone()
        return prev, nxt

    def grammar_image(self, name: str) -> bytes | None:
        if not self.has_grammar:
            return None
        r = self.conn.execute("SELECT data FROM grammar_img WHERE name=?", (name,)).fetchone()
        return r[0] if r else None

    def search_grammar(self, query: str, limit: int = 80) -> list[tuple[str, int | None, str, str, str]]:
        """Trechos da gramática com todas as palavras (sem acentos; "palavra*" busca o começo):
        [(tipo, §, página, título, trecho)], tipo 's' (§), 'g' (glossário) ou 'i' (linha do índice).
        No trecho, as palavras achadas vêm entre \\x02 e \\x03."""
        if not self.has_grammar:
            return []
        words = re.findall(r"[^\W\d_]+\*?", query.lower())
        if not words:
            return []
        q = " AND ".join(f'"{w.rstrip("*")}"' + ("*" if w.endswith("*") else "") for w in dict.fromkeys(words))
        q = f"body : ({q})"  # só no texto (o título repetiria a página inteira)
        try:
            return self.conn.execute(
                "SELECT f.kind, f.sec, p.slug, f.title, "
                "CASE f.kind WHEN 'i' THEN highlight(grammar_fts, 1, char(2), char(3)) "
                "ELSE snippet(grammar_fts, 1, char(2), char(3), '…', 24) END "
                "FROM grammar_fts f JOIN grammar_pages p ON p.id = f.page "
                "WHERE grammar_fts MATCH ? ORDER BY f.kind = 'i', rank LIMIT ?", (q, limit)).fetchall()
        except sqlite3.OperationalError:
            return []
