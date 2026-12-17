"""Leitura do dump da Wikisource latina (la.wikisource.org): obras, autores e texto limpo.

Passagem 1 (`stage_dump`): o dump .bz2 vai para um SQLite temporário (cache/wikisource/ws_tmp.db)
com as páginas dos espaços 0 (textos), 102 (Scriptor, autores), 104 (Pagina, páginas
escaneadas) e 106 (Liber, índices), com o texto comprimido (zlib).

Passagem 2 (`iter_works`): cada página de texto com o cabeçalho {{Titulus2}} (ou {{Titulus}})
dá (obra, texto limpo). Ficam de fora:
* dicionários e glossários ({{Lexuniv}}, categorias de glossário e léxico), desambiguações
  ({{Discretiva}}) e páginas marcadas para apagar ({{Delenda}});
* traduções para o latim feitas depois de 1900 (ou sem data), por decisão do usuário;
* os autores que já estão na lascivaroma (`skip_authors`).

Período da obra: o ano ou o século do campo Annus; a categoria "Saeculi ... opera"; o volume
da Patrologia de Migne (que segue a ordem cronológica); as datas do autor; e, por fim, o
período mais comum das outras obras do mesmo autor.
"""
from __future__ import annotations

import bz2
import collections
import html
import re
import sqlite3
import xml.etree.ElementTree as ET
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

from common import CACHE, WORK_DIR, check_disk, log

DIR = CACHE / "wikisource"
TMP_DB = (WORK_DIR or DIR) / "ws_tmp.db"
KEEP_NS = {"0", "102", "104", "106"}
MAX_TRANSLATION_YEAR = 1900


def dump_path() -> Path:
    dumps = sorted(DIR.glob("lawikisource-*-pages-articles.xml.bz2"))
    if not dumps:
        raise FileNotFoundError(f"falta o dump da Wikisource latina em {DIR}")
    return dumps[-1]


# ---------------------------------------------------------------------------
# Passagem 1: dump -> SQLite temporário
# ---------------------------------------------------------------------------
def stage_dump() -> None:
    if TMP_DB.exists():
        log("Wikisource: banco temporário já existe")
        return
    check_disk()
    part = TMP_DB.with_suffix(".part")
    part.unlink(missing_ok=True)
    db = sqlite3.connect(part)
    db.execute("PRAGMA journal_mode=OFF")
    db.execute("CREATE TABLE pages(ns INTEGER, title TEXT PRIMARY KEY, text BLOB)")
    n = 0
    batch = []
    with bz2.open(dump_path(), "rb") as fh:
        for _, el in ET.iterparse(fh, events=("end",)):
            if not el.tag.endswith("}page"):
                continue
            ns = title = text = None
            redirect = False
            for sub in el:
                tag = sub.tag.rsplit("}", 1)[-1]
                if tag == "ns":
                    ns = sub.text
                elif tag == "title":
                    title = sub.text
                elif tag == "redirect":
                    redirect = True
                elif tag == "revision":
                    for r in sub:
                        if r.tag.endswith("}text"):
                            text = r.text or ""
            if ns in KEEP_NS and title and text and not redirect:
                batch.append((int(ns), title, zlib.compress(text.encode("utf-8"), 6)))
                n += 1
                if len(batch) >= 2000:
                    db.executemany("INSERT OR REPLACE INTO pages VALUES (?,?,?)", batch)
                    batch.clear()
            el.clear()
    db.executemany("INSERT OR REPLACE INTO pages VALUES (?,?,?)", batch)
    db.execute("CREATE INDEX pages_ns ON pages(ns, title)")
    db.commit()
    db.close()
    part.rename(TMP_DB)
    log(f"Wikisource: {n} páginas guardadas em {TMP_DB.name} ({TMP_DB.stat().st_size / 2**20:.0f} MB)")


def unz(blob: bytes) -> str:
    return zlib.decompress(blob).decode("utf-8")


def page_text(db: sqlite3.Connection, title: str) -> str | None:
    row = db.execute("SELECT text FROM pages WHERE title=?", (title,)).fetchone()
    return unz(row[0]) if row else None


# ---------------------------------------------------------------------------
# Limpeza do wikitexto
# ---------------------------------------------------------------------------
TPL_TEXT = {  # predefinição sem argumentos -> texto literal
    "nop": "", "dhr": "\n", "gap": " ", "br": "\n", "!": "|", "'": "'", "--": "—", "-": "-",
    "ae": "æ", "oe": "œ", "ndash": "–", "mdash": "—", "finis": "", "ls": "s",
}
# Abreviaturas dos impressos antigos escritas como predefinição: {{que}} -> que
ABBR_TPL = {"que", "um", "is", "en", "on", "am", "un", "an", "us", "em", "et", "ur", "rum", "per", "pro",
            "prae", "quod", "con"}
KEEP_LAST = {  # formatação: fica o último argumento posicional
    "c", "center", "centrum", "sc", "smallcaps", "small caps", "larger", "x-larger", "xx-larger",
    "xxx-larger", "smaller", "x-smaller", "small", "right", "left", "ct", "x-maior", "maior", "nowrap",
    "font-size", "lang", "sic", "uc", "block center", "fine", "underline", "italic", "bold", "spaced",
    "letterspace", "versalitas", "indent", "type", "spatium", "wl", "ancora+", "ancora",
}
KEEP_FIRST = {"dropinitial", "dropcap", "capitular", "tooltip", "lh", "t2", "t3", "w", "is"}
HYPH_START = {"hws"}
HYPH_END = {"hwe"}
CORR = {"corr"}

_COMMENT = re.compile(r"<!--.*?-->", re.S)
_DROP_TAGS = re.compile(
    r"<(noinclude|ref|math|score|gallery|includeonly|timeline|syntaxhighlight|imagemap)\b[^>]*?(?:/>|>.*?</\1\s*>)",
    re.S | re.I)
_REF_SINGLE = re.compile(r"<ref\b[^>]*/>", re.I)
_LINK = re.compile(r"\[\[([^\[\]]*)\]\]")
_EXTLINK = re.compile(r"\[(?:https?:)?//[^\s\]]+\s*([^\]]*)\]")
_TPL = re.compile(r"\{\{([^{}]*)\}\}")
_TAG = re.compile(r"</?([a-zA-Z]+)\b[^>]*?/?>")
_BOLDITAL = re.compile(r"'{2,}")
_HEADING = re.compile(r"^\s*=+.*?=+\s*$", re.M)
_SECTION_TAG = re.compile(r"<section\b[^>]*/>", re.I)
_DROP_NS = re.compile(r"^\s*:?\s*(categoria|category|imago|image|fasciculus|file|media|"
                      r"[a-z]{2,3}(?:-[a-z]+)?)\s*:", re.I)
_PREFIX_NS = re.compile(r"^\s*:?\s*(scriptor|author|w|wikipedia|vicipaedia|wikt|victionarium|pagina|liber|s)"
                        r"\s*:\s*", re.I)
# Colunas da Patrologia de Migne no meio do texto: [0123A], (0123B), |0123C|, 121.0775B|, pag. 0585C|
_PL_COL = re.compile(r"[\[(|]\s*(?:col\.\s*)?0\d{3}[A-D]\s*[\])|]|\b\d{1,3}\.\d{4}[A-D]\b\|?"
                     r"|(?:\bpag\.\s*)?\b0\d{3}[A-D]\|")
_SIZE_ONLY = re.compile(r"\s*[\d.,]*\s*(?:em|px|%|pt)?\s*")
POEM_MARK = "\u0001"


def _link_sub(m: re.Match) -> str:
    inner = m.group(1)
    target, _, label = inner.partition("|")
    pm = _PREFIX_NS.match(target)
    if not pm and _DROP_NS.match(target):
        return ""
    if label:
        return label.split("|")[-1]
    t = _PREFIX_NS.sub("", target)
    return t.split("#")[0]


def _tpl_sub(m: re.Match) -> str:
    body = m.group(1)
    parts = body.split("|")
    name = parts[0].strip().lower().replace("_", " ")
    args = parts[1:]
    positional = [a for a in args if not re.match(r"^\s*[\w\s-]+\s*=", a)]
    if name in TPL_TEXT:
        return TPL_TEXT[name]
    if name in ABBR_TPL and not args:
        return name
    if name in HYPH_START:
        return (positional[1] if len(positional) > 1 else (positional[0] if positional else "")).strip()
    if name in HYPH_END:
        return ""
    if name in CORR:
        return (positional[-1] if positional else "").strip()
    if name == "pt":  # palavra partida na virada da página: {{pt|ve-|verbum}} -> verbum
        return (positional[1] if len(positional) > 1 else (positional[0] if positional else "")).strip()
    if name in KEEP_FIRST or name in KEEP_LAST:
        v = (positional[0] if name in KEEP_FIRST else positional[-1]) if positional else ""
        return "" if _SIZE_ONLY.fullmatch(v) else v
    if not args and len(name) == 1:
        return name  # letras soltas usadas como predefinição
    return ""


def wikitext_to_text(wt: str) -> str:
    t = _COMMENT.sub("", wt)
    t = _DROP_TAGS.sub("", t)
    t = _REF_SINGLE.sub("", t)
    t = _SECTION_TAG.sub("", t)
    t = re.sub(r"##\s*[^#\n]+?\s*##", "", t)
    t = re.sub(r"__[A-Z]+__", "", t)

    def poem(m):
        lines = m.group(1).split("\n")
        return "\n\n" + "\n".join(POEM_MARK + l if l.strip() else "" for l in lines) + "\n\n"

    t = re.sub(r"<poem[^>]*>(.*?)</poem>", poem, t, flags=re.S | re.I)
    for _ in range(6):
        t2 = _LINK.sub(_link_sub, t)
        if t2 == t:
            break
        t = t2
    t = _EXTLINK.sub(lambda m: m.group(1), t)
    for _ in range(8):
        t2 = _TPL.sub(_tpl_sub, t)
        if t2 == t:
            break
        t = t2
    t = re.sub(r"\{\{|\}\}", "", t)
    t = re.sub(r"<br\s*/?>", "\n", t, flags=re.I)
    t = _TAG.sub("", t)
    t = _BOLDITAL.sub("", t)
    t = _HEADING.sub("", t)
    t = _PL_COL.sub(" ", t)
    out_lines = []
    in_table = 0
    for line in t.split("\n"):
        s = line.strip()
        if s.startswith("{|"):
            in_table += 1
            continue
        if s.startswith("|}"):
            in_table = max(0, in_table - 1)
            continue
        if in_table or s.startswith(("|", "!")):
            continue
        if s.lstrip(POEM_MARK).startswith(("*", "#")):
            continue
        line = re.sub(r"^(\u0001?)\s*:+", r"\1", line)
        out_lines.append(line)
    t = "\n".join(out_lines)
    # todas as entidades HTML (&lt;in&gt; -> <in>, &mdash;, &#233;, &#x101;...); &nbsp; vira espaço comum
    return html.unescape(t).replace("\xa0", " ")


# ---------------------------------------------------------------------------
# Páginas escaneadas transcluídas (<pages index=... from=... to=... />)
# ---------------------------------------------------------------------------
_PAGES_TAG = re.compile(r"<pages\b([^>]*?)/?>", re.I)


def _attrs(s: str) -> dict[str, str]:
    return {k.lower(): (v1 or v2 or v3) for k, v1, v2, v3 in
            re.findall(r"(\w+)\s*=\s*(?:\"([^\"]*)\"|'([^']*)'|([^\s/>]+))", s)}


def _section(text: str, name: str, begin: bool) -> str:
    """Recorta o texto a partir (begin) ou até (not begin) da seção `name`."""
    if begin:
        m = re.search(r"<section\s+begin\s*=\s*[\"']?" + re.escape(name) + r"[\"']?\s*/>", text, re.I) \
            or re.search(r"##\s*" + re.escape(name) + r"\s*##", text)
        return text[m.end():] if m else text
    m = re.search(r"<section\s+end\s*=\s*[\"']?" + re.escape(name) + r"[\"']?\s*/>", text, re.I)
    if m:
        return text[:m.start()]
    m = re.search(r"##\s*" + re.escape(name) + r"\s*##", text)
    if m:
        nxt = re.search(r"##\s*[^#\n]+?\s*##", text[m.end():])
        return text[:m.end() + nxt.start()] if nxt else text
    return text


def _ranges(spec: str) -> list[int]:
    out = []
    for part in re.split(r"[,\s]+", spec or ""):
        if "-" in part:
            a, _, b = part.partition("-")
            if a.isdigit() and b.isdigit():
                out.extend(range(int(a), int(b) + 1))
        elif part.isdigit():
            out.append(int(part))
    return out


def expand_pages(wt: str, db: sqlite3.Connection) -> str:
    def sub(m: re.Match) -> str:
        a = _attrs(m.group(1))
        index = a.get("index", "")
        if not index:
            return ""
        nums: list[int] = []
        if a.get("from", "").isdigit():
            start = int(a["from"])
            end = int(a["to"]) if a.get("to", "").isdigit() else start
            nums = list(range(start, end + 1))
        nums += [n for n in _ranges(a.get("include", "")) if n not in nums]
        excl = set(_ranges(a.get("exclude", "")))
        nums = [n for n in nums if n not in excl][:1500]
        texts = []
        for i, n in enumerate(nums):
            pt = page_text(db, f"Pagina:{index}/{n}")
            if pt is None:
                continue
            if i == 0 and a.get("fromsection"):
                pt = _section(pt, a["fromsection"], True)
            if i == len(nums) - 1 and a.get("tosection"):
                pt = _section(pt, a["tosection"], False)
            texts.append(pt)
        return "\n".join(texts)

    return _PAGES_TAG.sub(sub, wt)


# ---------------------------------------------------------------------------
# Metadados
# ---------------------------------------------------------------------------
_HEAD = re.compile(r"\{\{\s*titulus2?\s*\|", re.I)
SKIP_TPL = {"lexuniv", "lexuniv2", "discretiva", "delenda", "dab", "versiones", "delete"}
SKIP_CATS = re.compile(r"glossar|lexic|dictionar|vocabular|onomastic", re.I)
BIBLE_CATS = re.compile(r"^(?:Vulgata|Biblia(?: Sacra)?|Novum Testamentum|Vetus Testamentum)$", re.I)
# Bíblias sem a categoria, tiradas por decisão do usuário (07/12/2026); a Vetus Latina (Codex
# Vercellensis) fica
SKIP_ROOTS = {
    "Novum Testamentum (Codex Amiatinus)": "Bíblia (a Vulgata já está na lascivaroma)",
    "Codex Amiatinus": "Bíblia (a Vulgata já está na lascivaroma)",
    "Biblia Sacra interprete Sebastiano Castellione": "Bíblia de Castellio (decisão do usuário)",
}
ORDINALS = {"primi": 1, "secundi": 2, "tertii": 3, "quarti": 4, "quinti": 5, "sexti": 6, "septimi": 7,
            "octavi": 8, "noni": 9, "decimi": 10, "undecimi": 11, "duodecimi": 12, "tertii decimi": 13,
            "quarti decimi": 14, "quinti decimi": 15, "sexti decimi": 16, "septimi decimi": 17,
            "duodevicesimi": 18, "undevicesimi": 19, "vicesimi": 20, "primi vicesimi": 21}
_ROMAN = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100}
# Patrologia Latina: volume -> ano aproximado (a coleção segue a ordem cronológica)
PL_ANCHORS = [(1, 200), (4, 250), (8, 310), (13, 370), (16, 397), (22, 420), (32, 430), (50, 450),
              (54, 461), (63, 524), (69, 580), (75, 604), (82, 636), (90, 735), (100, 804), (107, 856),
              (125, 882), (139, 1000), (158, 1109), (178, 1142), (182, 1153), (205, 1200), (217, 1216)]


def _roman(s: str) -> int:
    v = 0
    for a, b in zip(s, s[1:] + " "):
        x = _ROMAN.get(a, 0)
        v += -x if _ROMAN.get(b, 0) > x else x
    return v


def period_of(year: int | None) -> str:
    if year is None:
        return ""
    return "CL" if year <= 200 else "TA" if year <= 600 else "ME" if year <= 1450 else "MO"


def parse_year(v: str) -> tuple[int | None, bool]:
    """(ano, exato?) de um campo Annus: "1873", "45 a.C.n.", "saeculo XIII"."""
    v = v or ""
    bc = bool(re.search(r"a\.?\s*C(?:hr)?\.?\s*n?\b|ante\s+Christ", v, re.I))
    m = re.search(r"(?:\bsaec\w*\.?|\bs\.)\s*([IVXLC]+)\b", v, re.I)
    if m:
        y = _roman(m.group(1).upper()) * 100 - 50
        return (-y if bc else y), False
    m = re.search(r"\b(\d{1,4})\b", v)
    if m:
        y = int(m.group(1))
        return (-y if bc else y), True
    return None, False


def pl_year(volume: int) -> int:
    for (v1, y1), (v2, y2) in zip(PL_ANCHORS, PL_ANCHORS[1:]):
        if v1 <= volume <= v2:
            return round(y1 + (y2 - y1) * (volume - v1) / (v2 - v1))
    return PL_ANCHORS[-1][1] if volume > PL_ANCHORS[-1][0] else PL_ANCHORS[0][1]


def _header(wt: str) -> str:
    """O bloco {{Titulus2 ...}} (com predefinições aninhadas), ou ""."""
    m = _HEAD.search(wt[:4000])
    if not m:
        return ""
    depth, i = 0, m.start()
    while i < len(wt) - 1:
        two = wt[i:i + 2]
        if two == "{{":
            depth += 1
            i += 2
            continue
        if two == "}}":
            depth -= 1
            i += 2
            if depth == 0:
                return wt[m.start():i]
            continue
        i += 1
    return ""


def _param(block: str, name: str) -> str:
    m = re.search(r"\|[ \t]*" + re.escape(name) + r"[ \t]*=[ \t]*(.*?)(?=\n[ \t]*\||\|[ \t]*[\w-]+[ \t]*=|\n?\}\}\s*$|$)",
                  block, re.S | re.I)
    v = m.group(1).strip() if m else ""
    return "" if v.startswith("|") else v


def _plain(v: str, title: str = "") -> str:
    v = re.sub(r"\{\{\s*PAGENAME\s*\}\}", title, v, flags=re.I)
    v = _LINK.sub(_link_sub, v)
    v = _TPL.sub("", v)
    v = re.sub(r"<[^>]+>", "", v)
    v = _BOLDITAL.sub("", v)
    return re.sub(r"\s+", " ", v).strip(" ,;.")


def _author_key(v: str) -> str:
    m = re.search(r"\[\[\s*:?\s*Scriptor\s*:\s*([^\]|#]+)", v, re.I)
    return (m.group(1) if m else _plain(v)).strip()


def _categories(wt: str) -> list[str]:
    return [c.strip() for c in re.findall(r"\[\[\s*(?:Categoria|Category)\s*:\s*([^\]|]+)", wt, re.I)]


def _templates(wt: str) -> set[str]:
    return {m.strip().lower() for m in re.findall(r"\{\{\s*([^|}\n<]+?)\s*(?=[|}])", wt)}


def _century_cat(cats: list[str], kind: str) -> int | None:
    for c in cats:
        m = re.match(r"Saeculi (.+?) (ante Christum )?" + kind + r"$", c)
        if m and m.group(1) in ORDINALS:
            y = ORDINALS[m.group(1)] * 100 - 50
            return -y if m.group(2) else y
    return None


@dataclass
class WsWork:
    key: str                 # título da página-raiz
    title: str
    author: str              # chave do autor (título da página Scriptor, sem o prefixo)
    translator: str
    year: int | None         # ano exato, quando o Annus traz
    period: str
    page: str = ""           # título completo da página (a subpágina dá o local do trecho)
    trans_year: int | None = None  # ano (ou século) da tradução, quando há Interpres


def read_meta(title: str, wt: str) -> tuple[WsWork | None, str]:
    """(metadados, motivo da exclusão)."""
    tpls = _templates(wt[:6000])
    if tpls & SKIP_TPL:
        return None, "dicionário, desambiguação ou página a apagar"
    cats = _categories(wt)
    if any(SKIP_CATS.search(c) for c in cats):
        return None, "glossário ou léxico"
    if any(BIBLE_CATS.match(c) for c in cats):
        return None, "Bíblia (a Vulgata já está na lascivaroma)"
    block = _header(wt)
    if not block:
        return None, "sem cabeçalho Titulus"
    root = title.split("/")[0]
    translator = _author_key(_param(block, "Interpres"))
    ty = None
    if "Hieronymus" in translator and root.endswith("(Hieronymus)"):
        return None, "Bíblia (a Vulgata já está na lascivaroma)"  # livros da Vulgata: "Liber Genesis (Hieronymus)"
    if translator:
        ty, _ = parse_year(_param(block, "AnnusInterpretationis"))
        ty = ty if ty is not None else _century_cat(cats, "interpretationes")
        if ty is None or ty > MAX_TRANSLATION_YEAR:
            return None, "tradução recente ou sem data"
    year, exact = parse_year(_plain(_param(block, "Annus"), title))
    if year is None:
        year = _century_cat(cats, "opera")
    if year is None:
        m = re.search(r"Patrologia[ _]Latina/(\d{1,3})\b", wt)
        if m and "Patrologi" in " ".join(cats) + wt[:3000]:
            year = pl_year(int(m.group(1)))
    work_title = _plain(_param(block, "OperaeTitulus"), root) or root
    return WsWork(root, work_title, _author_key(_param(block, "Scriptor")), translator,
                  year if exact else None, period_of(year), trans_year=ty), ""


@dataclass
class Author:
    key: str
    name: str


def load_authors(db: sqlite3.Connection) -> dict[str, Author]:
    out: dict[str, Author] = {}
    for title, blob in db.execute("SELECT title, text FROM pages WHERE ns=102"):
        key = title.split(":", 1)[1].strip()
        out[key] = Author(key, key)
    return out


def iter_works(db: sqlite3.Connection, skip_authors: set[str], stats: collections.Counter
               ) -> Iterator[tuple[WsWork, str]]:
    """(obra, texto limpo) de cada página aproveitável, na ordem dos títulos (as subpáginas
    de uma obra vêm juntas). A subpágina herda da página-raiz o título e, se não os tiver, o
    autor, o tradutor e a data; se a raiz foi pulada (tradução recente, Bíblia, dicionário),
    as subpáginas também são."""
    roots: dict[str, WsWork] = {}
    root_skip: dict[str, str] = {}
    for title, blob in db.execute("SELECT title, text FROM pages WHERE ns=0 AND instr(title, '/') = 0"):
        w, why = read_meta(title, unz(blob))
        if w:
            roots[title] = w
        elif why != "sem cabeçalho Titulus":
            root_skip[title] = why
    for title, blob in db.execute("SELECT title, text FROM pages WHERE ns=0 ORDER BY title"):
        root = title.split("/")[0]
        if root in SKIP_ROOTS:
            stats[f"páginas puladas: {SKIP_ROOTS[root]}"] += 1
            continue
        if "/" in title and root in root_skip:
            stats[f"páginas puladas: {root_skip[root]}"] += 1
            continue
        wt = unz(blob)
        w, why = read_meta(title, wt)
        if w is None:
            stats[f"páginas puladas: {why}"] += 1
            continue
        r = roots.get(root) if "/" in title else None
        if r:
            w.title = r.title
            w.author = w.author or r.author
            if not w.translator and r.translator:
                w.translator, w.trans_year = r.translator, r.trans_year
            if not w.period:
                w.year, w.period = r.year, r.period
        if w.author in skip_authors:
            stats["páginas puladas: autor já na lascivaroma"] += 1
            continue
        w.page = title
        body = expand_pages(wt, db) if "<pages" in wt.lower() else wt
        stats["páginas lidas"] += 1
        yield w, wikitext_to_text(body)
