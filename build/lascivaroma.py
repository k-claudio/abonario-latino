"""Textos lematizados da lascivaroma (latin-lemmatized-texts), lidos de dentro do .zip.

Cada palavra vem com o lema que o lematizador (Pie-Extended, modelo LASLA) escolheu pelo
contexto: <w n="1.1.1" pos="VER" lemma="sum1">est</w>. A pontuação vem como palavra
(pos="PUNC"), sem informação de espaços; as enclíticas vêm repetidas entre chaves logo
depois da palavra ({virumque}, lema "que").

* `iter_texts()` dá os metadados de cada texto (do corpus.csv e de autores_latinos) e o XML.
  Os 4 textos grandes que no .zip são só ponteiros do Git LFS são lidos dos .gz do cache.
* `units(xml)` remonta o texto e o corta em trechos, com o local na obra ("1.1.1", "1.1–4"):
  até 6 versos; frases em prosa (até 480 caracteres); versículos, notas e escólios um a um.
* `Marker.unit_terms()` dá os termos de índice de um trecho: os do Normalizer (forma, grafia
  padrão, partes da enclítica) e as marcas do lema do lematizador (0lema certo; 1lema
  possível, quando o lema vem com "?"). Os lemas do banco derivados do lema do lematizador
  (particípio, comparativo, grafia variante: diuisus de diuido) também recebem a marca; se o
  lema do lematizador não casa com nenhum lema que o banco conhece para a forma, estes entram
  como possíveis.

Amostra, sem gravar nada:  python build/lascivaroma.py --amostra phi0448.phi001 [quantos]
"""
from __future__ import annotations

import collections
import csv
import gzip
import html
import io
import re
import sqlite3
import sys
import zipfile
from dataclasses import dataclass, field
from typing import Iterator

import common  # noqa: F401  (põe a raiz do projeto no sys.path)
from common import CACHE, DB_PATH, log
from app.core.textnorm import LEMMA_ALIAS, MAYBE, SURE, WORD_RE, Normalizer, lemma_key, normalize_token
from autores_latinos import author_info, work_title
from textproc import MAX_LEN, good_unit

DIR = CACHE / "lascivaroma"
ZIP = DIR / "lascivaroma_main.zip"

# Ordem de leitura: quando o mesmo trecho está em duas coleções, fica o da primeira.
ORDER = ("perseus", "ogl", "opp", "digilibLT", "corpuscorporum", "droitromain", "thayer",
         "latinlibrary", "lascivaroma", "horatiusNet", "musisquedeoque", "remacle", "alim",
         "corpcorp", "mgh", "bolton", "csl", "obi")

_FILE = re.compile(r"urn:cts:(\w+):([^.]+)\.([^.]+)\.([^.:]+)\.xml$")
_AB = re.compile(r"<ab\b([^>]*)>(.*?)</ab>", re.S)
_W = re.compile(r"<w\b([^>]*)>([^<]*)</w>")
_ATTR = re.compile(r'(\w+)="([^"]*)"')


# ---------------------------------------------------------------------------
# Textos
# ---------------------------------------------------------------------------
@dataclass
class TextInfo:
    path: str          # caminho no .zip, a partir da raiz
    stem: str          # phi0448.phi001.perseus-lat2
    group: str         # phi0448
    work: str          # phi001
    collection: str    # perseus
    urn: str           # urn:cts:latinLit:phi0448.phi001.perseus-lat2
    title: str
    author: str
    birth: int | None
    death: int | None
    year: int | None
    period: str
    words: int


def read_catalog(z: zipfile.ZipFile) -> tuple[str, list[TextInfo]]:
    root = z.namelist()[0].split("/")[0]
    rows = list(csv.DictReader(io.StringIO(z.read(f"{root}/corpus.csv").decode("utf-8"))))
    infos: list[TextInfo] = []
    for r in rows:
        m = _FILE.search(r["File"])
        if not m:
            log(f"  lascivaroma: nome de arquivo inesperado: {r['File']}")
            continue
        ns, group, work, edition = m.groups()
        name, birth, death, year, period = author_info(group, r["Author"])
        stem = f"{group}.{work}.{edition}"
        infos.append(TextInfo(r["File"], stem, group, work, re.sub(r"-lat\d+$", "", edition),
                              f"urn:cts:{ns}:{stem}", work_title(group, work, r["Title"]), name,
                              birth, death, year, period, int(r["Word-count"] or 0)))
    rank = {c: i for i, c in enumerate(ORDER)}
    # Coletâneas que repetem obras de autores com grupo próprio vão depois deles, para o trecho
    # ficar com o autor (os Panegyrici Latini da DigiLibLT repetem Eumênio, Mamertino etc.).
    anthologies = {"dlt000386"}
    infos.sort(key=lambda t: (rank.get(t.collection, len(ORDER)), t.group in anthologies, t.stem))
    return root, infos


def iter_texts(limit: int = 0, only: set[str] | None = None) -> Iterator[tuple[TextInfo, str]]:
    """(metadados, XML) de cada texto. `limit` pega textos espalhados por todas as coleções;
    `only` escolhe obras pelo começo do nome (phi0448.phi001)."""
    z = zipfile.ZipFile(ZIP)
    root, infos = read_catalog(z)
    if only:
        infos = [t for t in infos if any(t.stem.startswith(o) for o in only)]
    if limit and len(infos) > limit:
        step = len(infos) / limit
        infos = [infos[int(i * step)] for i in range(limit)]
    for info in infos:
        raw = z.read(f"{root}/{info.path}").decode("utf-8")
        if "<body" not in raw:  # ponteiro do Git LFS
            gz = DIR / f"{info.stem}.xml.gz"
            if not gz.exists():
                log(f"  lascivaroma: {info.stem} só tem ponteiro do Git LFS e falta {gz.name}; pulado")
                continue
            raw = gzip.decompress(gz.read_bytes()).decode("utf-8")
        yield info, raw


# ---------------------------------------------------------------------------
# Palavras e montagem do texto
# ---------------------------------------------------------------------------
@dataclass(slots=True)
class Tok:
    text: str
    n: str                      # local na obra (1.1.1)
    punc: bool
    lemmas: list[str] = field(default_factory=list)  # do lematizador; a enclítica vem depois


def tokens(inner: str) -> list[Tok]:
    out: list[Tok] = []
    for attrs, text in _W.findall(inner):
        a = dict(_ATTR.findall(attrs))
        lemma = a.get("lemma", "")
        if "&" in lemma:
            lemma = html.unescape(lemma)
        if "&" in text:
            text = html.unescape(text)
        text = text.strip()
        if text.startswith("{"):  # enclítica repetida: o lema dela vai para a palavra anterior
            if out and not out[-1].punc:
                out[-1].lemmas.append(lemma)
            continue
        if not text:
            continue
        punc = a.get("pos") == "PUNC" or not any(c.isalnum() for c in text)
        out.append(Tok(text, a.get("n", ""), punc, [lemma]))
    return out


CLOSE = set(",.;:?!)]}»”’›⟩᾽…")       # colam na palavra anterior
OPEN = set("([{«“‘‹⟨‛¿¡")              # colam na palavra seguinte
TOGGLE = {'"', "'"}                    # aspas retas: abrem e fecham alternadamente
DASH = {"-", "–", "—", "―"}
DROP = set("\\•*∗#|=+§†\xad·")         # marcas editoriais e de digitalização
ENDERS = {".", "?", "!"}
CLOSERS = {")", "]", "»", "”", "’", "›", "⟩"}


def _run(toks: list[Tok | None], i: int, s: str) -> int:
    """Fim de uma sequência de sinais iguais (". . ." ou "/ / /") que começa em i."""
    j = i
    while j < len(toks) and toks[j] is not None and toks[j].punc and toks[j].text == s:
        j += 1
    return j


def render(toks: list[Tok | None]) -> str:
    """Texto de uma lista de palavras; None marca a quebra de verso."""
    parts: list[str] = []
    glue = True
    quotes: set[str] = set()
    i = 0
    while i < len(toks):
        t = toks[i]
        if t is None:
            parts.append("\n")
            glue = True
            i += 1
            continue
        s = t.text
        sp = "" if glue else " "
        if not t.punc:
            parts.append(sp + s)
            glue = False
        elif s in (".", "/") and _run(toks, i, s) - i >= 2:  # lacuna ou reticências
            parts.append(sp + "…")
            glue = False
            i = _run(toks, i, s)
            continue
        elif all(c in DROP for c in s):
            pass
        elif s in TOGGLE:
            if s in quotes:
                quotes.discard(s)
                parts.append(s)
                glue = False
            else:
                quotes.add(s)
                parts.append(sp + s)
                glue = True
        elif all(c in OPEN for c in s):
            parts.append(sp + s)
            glue = True
        elif s in DASH or s == "/":
            parts.append(sp + s)
            glue = False
        elif all(c in CLOSE for c in s):
            parts.append(s)
            glue = False
        else:
            parts.append(sp + s)
            glue = False
        i += 1
    text = "".join(parts)
    return re.sub(r"[ \t]+\n", "\n", text).strip()


# ---------------------------------------------------------------------------
# Corte em trechos
# ---------------------------------------------------------------------------
# Abreviaturas com o ponto separado (praenomina, datas, cargos); letras soltas também contam.
# "id" e "non" ficam de fora: são palavras comuns no fim de frase.
ABBREV = {
    "ap", "app", "cn", "mam", "ser", "sex", "sp", "ti", "tib",
    "kal", "kalend", "ian", "febr", "mart", "apr", "mai", "iun", "iul", "quint", "quinct",
    "sext", "sept", "oct", "nov", "dec", "prid",
    "cos", "coss", "procos", "pr", "propr", "tr", "pl", "imp", "leg", "praef", "aed", "cens",
    "des", "trib", "pont", "max", "aug", "augg", "sc", "cf", "ep", "lib", "cap",
}
HARD = ("verse", "comment", "scholia", "entry", "lemma", "note", "gloss")
MAX_LINES = 8          # versos: o grupo fecha no fim da frase (. ? !), ou numa pausa (; :) a
MIN_LINES_PAUSE = 4    # partir do 4º verso, ou aos 8 versos
PAUSES = {";", ":"}
MAX_TOKENS = 250  # proteção para textos sem pontuação: o trecho é cortado pelo tamanho


def _kind(ab_type: str, toks: list[Tok]) -> str:
    t = ab_type.lower()
    if "line" in t and sum(1 for x in toks if not x.punc) <= 20:
        return "verse"
    if any(h in t for h in HARD):
        return "hard"
    return "prose"


def _is_end(toks: list[Tok], i: int) -> bool:
    t = toks[i]
    if not t.punc or t.text not in ENDERS:
        return False
    if t.text == ".":
        if _run(toks, i, ".") - i >= 2 or (i and toks[i - 1].punc and toks[i - 1].text == "."):
            return False  # reticências
        if i and not toks[i - 1].punc:
            w = toks[i - 1].text.lower()
            if w in ABBREV or (len(w) == 1 and w.isalpha()):
                return False
    return True


def _tlen(toks: list[Tok | None]) -> int:
    return sum(len(t.text) + 1 for t in toks if t is not None)


def split_long(toks: list[Tok]) -> list[list[Tok]]:
    """Corta um trecho longo em ; : — , (nessa ordem de preferência), entre 120 e 480 caracteres,
    ou no último espaço que couber."""
    out: list[list[Tok]] = []
    while _tlen(toks) > MAX_LEN:
        pos, cut = 0, -1
        best: dict[str, int] = {}
        for i, t in enumerate(toks):
            pos += len(t.text) + 1
            if pos > MAX_LEN:
                break
            cut = i
            if t.punc and pos >= 120 and t.text in (";", ":", "—", "–", ","):
                best["—" if t.text == "–" else t.text] = i
        for sep in (";", ":", "—", ","):
            if sep in best:
                cut = best[sep]
                break
        else:
            while cut > 0 and toks[cut + 1].punc and toks[cut + 1].text in CLOSE:
                cut -= 1  # não deixa vírgula ou ponto no começo do pedaço seguinte
        cut = max(cut, 0)
        out.append(toks[: cut + 1])
        toks = toks[cut + 1:]
    if toks:
        out.append(toks)
    return out


def _loc(a: str, b: str) -> str:
    if a == b or not b:
        return a
    pa, pb = a.split("."), b.split(".")
    if len(pa) == len(pb) and pa[:-1] == pb[:-1]:
        return f"{a}–{pb[-1]}"
    return f"{a}–{b}"


def units(xml: str) -> list[tuple[str, str, list[Tok]]]:
    """Trechos de um texto: (texto, local, palavras)."""
    out: list[tuple[str, str, list[Tok]]] = []
    cur: list[Tok | None] = []
    kind = ""
    lines = 0

    def flush() -> None:
        nonlocal cur, lines
        if cur:
            pieces = [cur] if kind == "verse" else split_long([t for t in cur if t is not None])
            for p in pieces:
                words = [t for t in p if t is not None and not t.punc]
                if not words:
                    continue
                text = render(p)
                if good_unit(text):
                    out.append((text, _loc(words[0].n, words[-1].n), [t for t in p if t is not None]))
        cur = []
        lines = 0

    body = xml[xml.find("<body"):]
    for attrs, inner in _AB.findall(body):
        if "<w" not in inner:
            continue
        toks = tokens(inner)
        if not toks:
            continue
        k = _kind(dict(_ATTR.findall(attrs)).get("type", ""), toks)
        if k != kind or k == "hard":
            flush()
        kind = k
        if k == "verse":
            if cur and _tlen(cur) + _tlen(toks) > MAX_LEN:
                flush()
            if cur:
                cur.append(None)
            cur.extend(toks)
            lines += 1
            last = next((t for t in reversed(toks) if not (t.punc and (t.text in CLOSERS or t.text in TOGGLE))),
                        None)
            end = last.text if last is not None and last.punc else ""
            if end in ENDERS or (lines >= MIN_LINES_PAUSE and end in PAUSES) or lines >= MAX_LINES:
                flush()
            continue
        i = 0
        while i < len(toks):
            cur.append(toks[i])
            if _is_end(toks, i):
                j = i + 1
                while j < len(toks) and toks[j].punc and (
                        toks[j].text in CLOSERS
                        or (toks[j].text in TOGGLE
                            and sum(1 for t in cur if t is not None and t.text == toks[j].text) % 2)):
                    cur.append(toks[j])
                    j += 1
                nxt = j
                while nxt < len(toks) and toks[nxt].punc:
                    nxt += 1
                if nxt >= len(toks) or toks[nxt].text[:1].isupper() or toks[nxt].text[:1].isdigit():
                    flush()
                i = j
                continue
            i += 1
            if len(cur) >= MAX_TOKENS:
                flush()
        if k == "hard":
            flush()
    flush()
    return out


# ---------------------------------------------------------------------------
# Termos de índice
# ---------------------------------------------------------------------------
# Lema do lematizador -> lemas do banco que são a mesma palavra em outra convenção (ab/ā,
# magnus: maior, maximus). Valem como o lema do lematizador (marca certa). A tabela fica no
# textnorm porque o painel de abonações também a usa, para destacar essas formas.
ALIAS = LEMMA_ALIAS


def load_base_keys(db: sqlite3.Connection) -> dict[str, set[str]]:
    """Chave do lema -> chaves das palavras de origem (diuisus -> {diuido}; melior -> {bonus})."""
    base: dict[str, set[str]] = collections.defaultdict(set)
    for disp, b in db.execute("SELECT disp, base FROM lemmas WHERE base IS NOT NULL AND base != ''"):
        kb = lemma_key(b)
        if kb:
            base[lemma_key(disp)].add(kb)
    return dict(base)


class Marker:
    def __init__(self, normalizer: Normalizer, base_keys: dict[str, set[str]]) -> None:
        self.N = normalizer
        self.base = base_keys
        self.st: collections.Counter[str] = collections.Counter()
        self.unmatched: collections.Counter[tuple[str, str]] = collections.Counter()
        # forma ambígua -> {"": ocorrências, lema possível: vezes em que o lematizador o escolheu};
        # serve à Wikisource, que não tem lematizador (est: sum quase sempre, edo quase nunca)
        self.form_stats: dict[str, collections.Counter[str]] = {}

    def token_terms(self, tok: Tok) -> tuple[list[str], list[str]]:
        """(termos de índice da palavra, chaves dos lemas dados pelo lematizador)."""
        ws = WORD_RE.findall(tok.text)
        if not ws:
            return [], []
        if len(ws) == 1:
            analysis = self.N.analyze(ws[0])
        else:
            analysis = self.N.terms_for_text(tok.text)
        keys: list[str] = []
        unsure = False
        for raw in tok.lemmas:
            unsure |= "?" in raw
            k = lemma_key(raw)
            if k and k not in keys:
                keys.append(k)
        if not keys:
            self.st["palavras sem lema do lematizador"] += 1
            return analysis, []
        plain = [t for t in analysis if t[:1] not in (SURE, MAYBE)]
        cands = [t[1:] for t in analysis if t[:1] in (SURE, MAYBE)]
        mark = MAYBE if unsure else SURE
        marks = [mark + k for k in keys]
        hits: list[str] = []
        for c in cands:
            if c in keys:
                hits.append(c)
            elif self.base.get(c, set()).intersection(keys):
                marks.append(mark + c)
                hits.append(c)
                self.st["marcas de lema derivado (particípio etc.)"] += 1
            elif any(c in ALIAS.get(k, ()) for k in keys):
                marks.append(mark + c)
                hits.append(c)
                self.st["marcas por equivalência de convenção (ab/ā etc.)"] += 1
        matched = bool(hits)
        if len(ws) == 1 and len(cands) > 1:
            f = normalize_token(ws[0])
            fs = self.form_stats.get(f)
            if fs is None:
                fs = self.form_stats[f] = collections.Counter()
            fs[""] += 1
            fs.update(hits)
        self.st["palavras"] += 1
        if unsure:
            self.st["lema incerto (?)"] += 1
        if not cands:
            self.st["forma desconhecida do banco"] += 1
        elif not matched:
            marks += [MAYBE + c for c in cands]
            self.st["lema sem par no banco (lemas do banco como possíveis)"] += 1
            self.unmatched[(keys[0], ws[0].lower())] += 1
        return plain + marks, keys

    def unit_terms(self, toks: list[Tok]) -> tuple[list[str], list[str]]:
        """(termos do trecho, sem repetição; chaves de lema de cada palavra, para o vocabulário)."""
        terms: dict[str, None] = {}
        keys: list[str] = []
        for t in toks:
            if t.punc:
                continue
            tt, ks = self.token_terms(t)
            terms.update(dict.fromkeys(tt))
            keys.extend(ks)
        return list(terms), keys

    def report(self) -> None:
        for k, v in self.st.most_common():
            log(f"  {k}: {v:,}".replace(",", "."))
        if self.unmatched:
            log("  lemas sem par mais comuns (lema: forma): " + "; ".join(
                f"{k}: {f} ({n})" for (k, f), n in self.unmatched.most_common(30)))


# ---------------------------------------------------------------------------
# Amostra (não grava nada)
# ---------------------------------------------------------------------------
def sample(stem: str, n: int) -> None:
    from build_lexicon import load_normalizer
    db = sqlite3.connect(f"file:{DB_PATH.as_posix()}?mode=ro", uri=True)
    log("carregando o normalizador...")
    marker = Marker(load_normalizer(db), load_base_keys(db))
    db.close()
    for info, xml in iter_texts(only={stem}):
        log(f"{info.stem}: {info.author} ({info.birth}–{info.death}; ano {info.year}; {info.period}), "
            f"{info.title} [{info.collection}]")
        us = units(xml)
        log(f"  {len(us)} trechos")
        for text, loc, toks in us[:n]:
            terms, _ = marker.unit_terms(toks)
            print(f"\n[{loc}] {text}")
            print("   termos:", " ".join(terms))
        break
    marker.report()


if __name__ == "__main__":
    if sys.argv[1:2] == ["--amostra"] and len(sys.argv) >= 3:
        sample(sys.argv[2], int(sys.argv[3]) if len(sys.argv) > 3 else 12)
    else:
        print(__doc__)
