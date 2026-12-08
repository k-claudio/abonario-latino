"""Citações do Lewis & Short -> trechos do corpus: tabela cite_map(eid, n, label, sid, ok).

Roda depois de build_dictionary.py (tabela cites) e de build_corpus.py (works, sentences), e de
novo a cada reconstrução do corpus, porque os números dos trechos mudam:
    .venv\\Scripts\\python -X utf8 build\\build_cites.py [--teste]

* Cada citação tem uma URN CTS: urn:cts:latinLit:phi0550.phi001:3:397 é o livro 3, verso 397,
  da obra phi0550.phi001 (Lucrécio). A obra do corpus é a que tem a mesma obra na URN de
  works.ref; a edição não importa.
* O local do corpus (sentences.loc) nem sempre se escreve como o da citação:
    - o De divinatione vai por livro e parágrafo (1.12), e o L&S cita livro, capítulo e
      parágrafo (1, 6, 12);
    - na URN do De oratore há uma parte com letras (Orat::1:1:2);
    - em Plínio a URN traz livro e parágrafo (2:128), e o corpus vai por livro e capítulo; o
      capítulo está só no texto da citação (Plin. 2, 47, 48, § 128).
  Por isso, as leituras do local vêm de três fontes (a URN, a URN só com os números e os
  números do texto da citação). De cada uma, tentam-se todas as escolhas de partes, na ordem,
  com a profundidade do corpus; uma citação mais curta que os locais vale como começo deles
  (Vitr. 5, 7 -> o capítulo 5.7 inteiro). O padrão é escolhido por obra e por número de partes
  da citação. Fica o que mais vezes leva a um trecho com uma forma da palavra do verbete: no
  exemplo do De divinatione, o local 1.6 também existe, mas quase nunca tem a palavra citada.
* Nas comédias (Plauto, Terêncio), o L&S cita ato, cena e verso da cena (Trin. 2, 4, 120), e o
  corpus numera os versos da peça inteira. O verso em que cada cena começa é descoberto pelas
  próprias citações (scene_offsets) e vira mais um padrão, "cena + verso".
* Cada trecho cobre um local ou um intervalo (1.1.1–4, 1.1.9–1.2.3). A palavra é procurada nos
  trechos do local citado (até MAX_SCOPE) e, depois, em até 2 vizinhos de cada lado.
* Há obras com mais de uma edição no corpus: cada citação fica com a edição em que a palavra
  aparece. Se o melhor padrão acerta a palavra em menos da metade das citações, tentam-se as
  outras obras do mesmo autor (o L&S põe as Odes de Horácio na URN do Carmen saeculare); uma
  delas só entra se acertar mais da metade.
* cite_map(eid, n, label, sid, ok): todas as citações com URN de cada verbete, na ordem do
  verbete (n = 0, 1, ...), com o texto (label), o trecho ligado (sid; 0 = sem trecho) e ok
  (1 = o trecho tem uma forma da palavra). A ordem fica gravada em n porque o VACUUM pode
  renumerar as linhas de cites. Quando nenhum padrão acerta a palavra em pelo menos metade das
  citações, só ficam ligadas as citações com ok = 1.

Com --teste, só mostra os acertos por obra, sem gravar nada.
"""
from __future__ import annotations

import bisect
import collections
import itertools
import re
import sqlite3
import sys
import time

from common import DB_PATH, log
from app.core.db import Database
from app.core.textnorm import ENCLITICS, WORD_RE, lemma_key, normalize_token

MIN_OK_RATE = 0.5  # abaixo disso, o padrão (ou a obra) só vale para as citações conferidas
MAX_SCOPE = 80     # trechos de um local citado em que se procura a palavra
MAX_PARTS = 6      # fontes com mais partes que isso não geram combinações
NUM_RE = re.compile(r"\d+")


def work_key(urn: str) -> str:
    """phi0474.phi053 de urn:cts:latinLit:phi0474.phi053.perseus-lat2[:...]."""
    parts = urn.split(":")
    return ".".join(parts[3].split(".")[:2]) if len(parts) > 3 else ""


def cite_parts(urn: str) -> list[str]:
    """Local da citação: urn:...:phi0474.phi058:fr::2:3:1 -> [fr, 2, 3, 1]."""
    return [p for p in urn.split(":")[4:] if p]


def parse_loc(loc: str) -> tuple[list[str], list[str]]:
    """Começo e fim do local de um trecho: 1.1.1–4 -> ([1,1,1], [1,1,4]); 1.1.9–1.2.3 ->
    ([1,1,9], [1,2,3]); 3.397 -> ([3,397], [3,397])."""
    a, _, b = loc.partition("–")
    s = [p for p in a.split(".") if p]
    if not b:
        return s, s
    e = [p for p in b.split(".") if p]
    if len(e) < len(s):
        e = s[:len(s) - len(e)] + e
    return s, e


def nums(parts: list[str]) -> tuple[int, ...] | None:
    return tuple(int(p) for p in parts) if parts and all(p.isdigit() for p in parts) else None


def _extend(d: dict[str, list[int]], key: str, i: int) -> None:
    """Primeira sequência de trechos seguidos com a chave: [primeiro, último]."""
    sp = d.get(key)
    if sp is None:
        d[key] = [i, i]
    elif i - sp[1] <= 1:
        sp[1] = i


class WorkIndex:
    """Os trechos de uma obra, com a busca dos trechos de um local."""

    def __init__(self, rows: list[tuple[int, str, str]]) -> None:
        self.sids = [sid for sid, _, _ in rows]
        self.texts = [text for _, _, text in rows]
        self._tokens: dict[int, set[str]] = {}
        self._inv: dict[str, list[int]] | None = None
        self.lines: list[tuple[int, int] | None] = [None] * len(rows)  # versos (obras de um número só)
        self.span: dict[str, list[int]] = {}    # local (começo ou fim de um trecho) -> trechos
        self.prefix: dict[str, list[int]] = {}  # começo de local (5.7 de 5.7.1) -> trechos
        by_depth: dict[int, list[tuple[tuple[int, ...], int, tuple[int, ...]]]] = collections.defaultdict(list)
        depths: collections.Counter = collections.Counter()
        for i, (_, loc, _) in enumerate(rows):
            if not loc:
                continue
            s, e = parse_loc(loc)
            depths[len(s)] += 1
            for key in dict.fromkeys((".".join(s), ".".join(e))):
                _extend(self.span, key, i)
            for j in range(1, len(s)):
                _extend(self.prefix, ".".join(s[:j]), i)
            ns, ne = nums(s), nums(e)
            if ns and ne and len(ns) == len(ne) and ne >= ns:
                by_depth[len(ns)].append((ns, i, ne))
                if len(ns) == 1:
                    self.lines[i] = (ns[0], ne[0])
        self.depth = depths.most_common(1)[0][0] if depths else 0
        self.ranges = {d: sorted(v) for d, v in by_depth.items()}
        self.starts = {d: [r[0] for r in v] for d, v in self.ranges.items()}

    def find(self, p: list[str]) -> tuple[int, int] | None:
        """Trechos (primeiro e último, pela posição na obra) do local p."""
        if not p:
            return None
        key = ".".join(p)
        sp = self.span.get(key)
        if sp is not None:
            return sp[0], sp[1]
        t = nums(p)
        if t and len(t) in self.ranges:  # dentro de um intervalo (1.1.2 em 1.1.1–4)
            j = bisect.bisect_right(self.starts[len(t)], t) - 1
            if j >= 0:
                _, i, end = self.ranges[len(t)][j]
                if t <= end:
                    return i, i
        if len(p) < self.depth:
            sp = self.prefix.get(key)
            if sp is not None:
                return sp[0], sp[1]
        return None

    def tokens(self, i: int) -> set[str]:
        """Palavras dobradas do trecho, também sem a enclítica (patriaeque -> patriae)."""
        t = self._tokens.get(i)
        if t is None:
            t = set()
            for m in WORD_RE.finditer(self.texts[i]):
                w = normalize_token(m.group())
                t.add(w)
                for enc in ENCLITICS:
                    if w.endswith(enc) and len(w) > len(enc) + 1:
                        t.add(w[:-len(enc)])
            self._tokens[i] = t
        return t

    def inverted(self) -> dict[str, list[int]]:
        """Palavra dobrada -> trechos da obra que a têm."""
        if self._inv is None:
            inv: dict[str, list[int]] = collections.defaultdict(list)
            for i in range(len(self.texts)):
                for t in self.tokens(i):
                    inv[t].append(i)
            self._inv = inv
        return self._inv

    def with_word(self, lo: int, hi: int, forms: set[str]) -> int | None:
        """O primeiro trecho do local (lo..hi) ou, depois, dos vizinhos que tem uma das formas."""
        hi = min(hi, lo + MAX_SCOPE - 1)
        for j in (*range(lo, hi + 1), lo - 1, hi + 1, lo - 2, hi + 2):
            if 0 <= j < len(self.texts) and not self.tokens(j).isdisjoint(forms):
                return j
        return None


def variants(p: list[str], label: str, depth: int) -> dict[str, list[str]]:
    """Leituras do local citado, por padrão (nome -> partes)."""
    sources = {"URN": p}
    digits = [x for x in p if x.isdigit()]
    if digits != p:
        sources["URN só números"] = digits
    in_label = NUM_RE.findall(label)
    if in_label and in_label not in (p, digits):
        sources["texto"] = in_label
    out: dict[str, list[str]] = {}
    for src, s in sources.items():
        if not s:
            continue
        out[f"{src}, igual"] = s
        if depth and depth < len(s) <= MAX_PARTS:
            for idx in itertools.combinations(range(len(s)), depth):
                out[f"{src}, partes {'+'.join(str(i + 1) for i in idx)}"] = [s[i] for i in idx]
    return out


class Forms:
    """Formas dobradas da palavra de cada verbete (o lema, as derivadas e as equivalentes)."""

    def __init__(self, db: Database) -> None:
        self.db = db
        self.cache: dict[str, set[str]] = {}

    def __call__(self, key: str) -> set[str]:
        s = self.cache.get(key)
        if s is None:
            db = self.db
            s = {f for lid in db.lemmas_for_key(key) for f, *_ in db.forms_of(lid)}
            s.update(db.derived_forms(key))
            s.add(normalize_token(key))
            s.add(lemma_key(key))
            s.discard("")
            self.cache[key] = s
        return s


Cite = tuple[tuple[int, int], str, list[str], str]  # ((eid, n), chave do verbete, partes, texto)


def scene_offsets(idx: WorkIndex, cites: list[Cite], forms: Forms) -> dict[tuple[str, ...], int]:
    """Comédias (Plauto, Terêncio): o L&S cita ato, cena e verso da cena (Trin. 2, 4, 120), e o
    corpus numera os versos da peça inteira. Para cada cena, o início (verso da peça = início +
    verso da cena) é o que mais citações levam a um verso com a palavra citada: cada citação vota
    nos inícios que a levariam a um trecho com uma forma da palavra. Só vale com pelo menos 3
    citações na cena e com votos de pelo menos 30% delas."""
    if idx.depth != 1:
        return {}
    scenes: dict[tuple[str, ...], list[tuple[int, str]]] = collections.defaultdict(list)
    for _, key, p, _ in cites:
        d = [x for x in p if x.isdigit()]
        if len(d) >= 2:
            scenes[tuple(d[:-1])].append((int(d[-1]), key))
    if not scenes:
        return {}
    inv = idx.inverted()
    out = {}
    for scene, items in scenes.items():
        if len(items) < 3:
            continue
        votes: collections.Counter = collections.Counter()
        for line, key in items:
            offs = set()
            for f in forms(key):
                for i in inv.get(f, ()):
                    r = idx.lines[i]
                    if r:
                        offs.update(range(max(r[0] - line, 0), r[1] - line + 1))
            votes.update(offs)
        if votes:
            o, v = votes.most_common(1)[0]
            if v >= max(3, 0.3 * len(items)):
                out[scene] = o
    return out


def map_group(idx: WorkIndex, cites: list[Cite], forms: Forms):
    """Melhor padrão de uma obra para um grupo de citações: (padrão, {cid: (sid, ok)}, conferidas)."""
    var = {cid: variants(p, label, idx.depth) for cid, _, p, label in cites}
    offs = scene_offsets(idx, cites, forms)
    for cid, _, p, _ in cites:  # comédias: verso da peça = início da cena + verso da cena
        d = [x for x in p if x.isdigit()]
        o = offs.get(tuple(d[:-1])) if len(d) >= 2 else None
        if o is not None:
            var[cid]["cena + verso"] = [str(o + int(d[-1]))]
    names = list(dict.fromkeys(n for v in var.values() for n in v))
    best: tuple[str, dict, int] = ("", {}, -1)
    for name in names:
        res, ok = {}, 0
        for cid, key, _, _ in cites:
            q = var[cid].get(name)
            r = idx.find(q) if q else None
            if r is None:
                continue
            j = idx.with_word(r[0], r[1], forms(key))
            if j is not None:
                res[cid] = (idx.sids[j], 1)
                ok += 1
            else:
                res[cid] = (idx.sids[r[0]], 0)
        if ok > best[2]:
            best = (name, res, ok)
    return best


def main() -> None:
    test = "--teste" in sys.argv[1:]
    t0 = time.time()
    db = Database(DB_PATH)
    c = db.conn
    if not db.has_corpus or "cites" not in db.tables:
        sys.exit("faltam as tabelas do corpus ou a tabela cites")
    # obras do corpus por obra da URN (pode haver mais de uma: edições) e por autor (phi0893)
    works: dict[str, list[int]] = collections.defaultdict(list)
    by_author: dict[str, list[int]] = collections.defaultdict(list)
    for w in db.works.values():
        if (w.ref or "").startswith("urn:cts:"):
            k = work_key(w.ref)
            works[k].append(w.id)
            by_author[k.split(".")[0]].append(w.id)
    groups: dict[tuple[str, int], list[Cite]] = collections.defaultdict(list)
    labels: list[tuple[int, int, str]] = []  # (eid, n, texto) de todas as citações com URN
    total = no_loc = 0
    prev, n = None, 0
    for eid, urn, label, key in c.execute("SELECT c.eid, c.urn, c.label, e.key FROM cites c "
                                          "JOIN entries e ON e.id = c.eid ORDER BY c.eid, c.rowid"):
        n = n + 1 if eid == prev else 0
        prev = eid
        labels.append((eid, n, label))
        total += 1
        p = cite_parts(urn)
        if not p:
            no_loc += 1
            continue
        groups[(work_key(urn), len(p))].append(((eid, n), key, p, label))
    in_corpus = {g: v for g, v in groups.items() if g[0] in works}
    log(f"{total} citações; {no_loc} sem local; {sum(map(len, in_corpus.values()))} de obras do corpus "
        f"({len({g[0] for g in in_corpus})} obras)")

    forms = Forms(db)
    cache: dict[int, WorkIndex] = {}
    cache_author = ""

    def index(wid: int) -> WorkIndex:
        if wid not in cache:
            rows = c.execute("SELECT id, coalesce(loc, ''), text FROM sentences WHERE work_id=? ORDER BY id",
                             (wid,)).fetchall()
            cache[wid] = WorkIndex(rows)
        return cache[wid]

    link: dict[tuple[int, int], tuple[int, int]] = {}
    report: dict[str, list] = {}  # obra da URN -> [citações, ligadas, conferidas, padrões, obras]
    for g_i, ((k, _), cites) in enumerate(sorted(in_corpus.items()), 1):
        author = k.split(".")[0]
        if author != cache_author:  # guarda só os trechos das obras de um autor
            cache.clear()
            cache_author = author
        need = MIN_OK_RATE * len(cites)
        results = [(wid, *map_group(index(wid), cites, forms)) for wid in works[k]]
        if max(r[3] for r in results) < need:  # tenta as outras obras do autor
            more = [(wid, *map_group(index(wid), cites, forms)) for wid in by_author[author] if wid not in works[k]]
            results += [r for r in more if r[3] >= need]
        results.sort(key=lambda r: -r[3])
        good = results[0] if results[0][3] >= need else None
        used = set()
        for cid, *_ in cites:
            hit = next(((r[0], r[1], r[2][cid]) for r in results if r[2].get(cid, (0, 0))[1]), None)
            if hit is None and good and cid in good[2]:
                hit = (good[0], good[1], good[2][cid])
            if hit:
                link[cid] = hit[2]
                used.add((hit[0], hit[1]))
        rep = report.setdefault(k, [0, 0, 0, set(), set()])
        rep[0] += len(cites)
        rep[1] += sum(1 for cid, *_ in cites if cid in link)
        rep[2] += sum(1 for cid, *_ in cites if link.get(cid, (0, 0))[1])
        rep[3].update(name for _, name in used)
        rep[4].update(wid for wid, _ in used)
        if g_i % 100 == 0:
            log(f"  {g_i} grupos de citações")
    db.conn.close()

    log("citações | ligadas | com a palavra | obra | padrões")
    rows = sorted(report.items(), key=lambda kv: -kv[1][0])
    low = [kv for kv in rows if kv[1][0] >= 300 and kv[1][2] < 0.5 * kv[1][0]]
    for k, (nc, nl, ok, names, wids) in rows[:40] + [("", (0, 0, 0, (), ()))] + low:
        if not nc:
            log("--- obras com 300 citações ou mais e menos de 50% com a palavra ---")
            continue
        titles = "; ".join(f"{db.works[w].author}, {db.works[w].title}" for w in sorted(wids)) or k
        log(f"{nc:7d} | {nl:7d} | {ok:7d} ({ok / nc:4.0%}) | {titles} | {', '.join(sorted(names))}")
    nl = len(link)
    ok = sum(v[1] for v in link.values())
    log(f"total: {nl} citações ligadas a trechos ({ok} com a palavra no trecho), de {total}; "
        f"{time.time() - t0:.0f} s")
    if test:
        log("--teste: nada gravado")
        return
    con = sqlite3.connect(DB_PATH)
    con.executescript("DROP TABLE IF EXISTS cite_map;"
                      "CREATE TABLE cite_map(eid INTEGER NOT NULL, n INTEGER NOT NULL, label TEXT NOT NULL, "
                      "sid INTEGER NOT NULL, ok INTEGER NOT NULL, PRIMARY KEY (eid, n)) WITHOUT ROWID;")
    con.executemany("INSERT INTO cite_map VALUES (?,?,?,?,?)",
                    ((eid, n, label, *link.get((eid, n), (0, 0))) for eid, n, label in labels))
    con.commit()
    con.close()
    log("cite_map gravada")


if __name__ == "__main__":
    main()
