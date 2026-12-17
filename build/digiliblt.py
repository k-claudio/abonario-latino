"""Obras da digilibLT baixadas do site (cache/digiliblt/DLTxxxxxx.xml, TEI P5).

São as obras que a lascivaroma não traz (comparação título a título de 17/12/2026). O site não
tem lematizador: as marcas de lema vêm do léxico, como na Wikisource (build_corpus.WsMarker).

* Autor: o nome que o autor já tem no banco (Boethius -> Boécio); os conhecidos em português;
  os demais em latim, na ordem direta ("Sacerdos, Marius Plotius" -> Marius Plotius Sacerdos);
  "X (Ps.)" -> Pseudo-X.
* Data: profileDesc/creation/date from-to. "0399" é o século IV (ano 350); "-1" é sem data.
* Texto: cada <p> é um parágrafo (o divisor da Wikisource o corta em trechos); <lg>/<l> são
  versos. Ficam de fora <head>, <del> (riscado pelo editor), <note>, <figure> e as divisões de
  índice; <gap> vira "…"; o grego (<foreign xml:lang="grc">) fica.
* Local: os n das divisões (livro.capítulo...) e, se houver, o último marco de parágrafo.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import Iterator

from common import CACHE
from autores_latinos import AUTHORS, clean_title, period_of
from textproc import POEM_MARK, units_from_paragraph

DLT_DIR = CACHE / "digiliblt"
T = "{http://www.tei-c.org/ns/1.0}"
SOURCE = "digilibLT"

# nome da digilibLT (sem o "(Ps.)") -> nome no banco
NAMES = {
    "Anonymus": "Anônimo",
    "Boethius": "Boécio",
    "Caelius Aurelianus": "Célio Aureliano",
    "Calcidius": "Calcídio",
    "Cassiodorus": "Cassiodoro",
    "Cassius Felix": "Cássio Félix",
    "Dictys Cretensis": "Díctis Cretense",
    "Dioscorides Latinus": "Dioscórides latino",
    "Donatus, Aelius": "Élio Donato",
    "Donatus, Tiberius Claudius": "Tibério Cláudio Donato",
    "Euclides Latinus": "Euclides latino",
    "Euricus": "Eurico",
    "Festus": "Sexto Pompeu Festo",  # o "Festus" do banco é Rufo Festo (Breviarium)
    "Fulgentius": "Fulgêncio",
    "Gargilius Martialis": "Gargílio Marcial",
    "Hadrianus Caesar": "Adriano",
    "Hegesippus": "Hegesipo",
    "Hippocrates Latinus": "Hipócrates latino",
    "Isidorus": "Isidoro de Sevilha",
    "Iulius Obsequens": "Júlio Obsequente",
    "Iulius Paulus": "Júlio Paulo",
    "Lactantius Placidus": "Lactâncio Plácido",
    "Macrobius": "Macróbio",
    "Mallius Theodorus": "Málio Teodoro",
    "Marcellinus comes": "Marcelino Conde",
    "Marius Victorinus": "Mário Vitorino",
    "Maxim(ian)us Victorinus": "Maximus Victorinus",
    "Oribasius Latinus": "Oribásio latino",
    "Palladius": "Paládio",
    "Papinianus, Aemilius": "Papiniano",
    "Papiri(an)us": "Papirianus",
    "Philargyrius": "Filargírio",
    "Philargyrius/Philagrius": "Filargírio",
    "Seruius": "Sérvio",
    "Theodorus Priscianus": "Teodoro Prisciano",
    "Ulpianus, Domitius": "Ulpiano",
    "Vegetius": "Vegécio",
    "Vibius Sequester": "Víbio Sequestre",
    "Vindicianus": "Vindiciano",
}
_PSEUDO = re.compile(r"\s*\((?:ps\.|Ps\.)\)\s*$")
_DATES = {name: (b, d) for name, b, d, _y in AUTHORS.values()}


@dataclass
class DltWork:
    did: str
    title: str
    author: str
    birth: int | None
    death: int | None
    year: int | None
    period: str
    ref: str


def author_name(raw: str) -> str:
    raw = clean_title(raw).replace(" (?)", "")
    pseudo = bool(_PSEUDO.search(raw))
    base = _PSEUDO.sub("", raw)
    name = NAMES.get(base)
    if name is None:
        if "," in base:  # "Sacerdos, Marius Plotius" -> "Marius Plotius Sacerdos"
            last, first = (s.strip() for s in base.split(",", 1))
            base = f"{first} {last}"
        name = base or "Anônimo"
    return f"Pseudo-{name}" if pseudo and name != "Anônimo" else name


def work_year(frm: str | None, to: str | None) -> int | None:
    """"0399" = século IV (350); "0399"-"0499" = 400; "-1" = sem data."""
    def one(s: str | None) -> int | None:
        try:
            y = int(s or "")
        except ValueError:
            return None
        if y == -1:
            return None
        return y - 49 if y % 100 == 99 else y
    a, b = one(frm), one(to)
    if a is None or b is None:
        return a if b is None else b
    return (a + b) // 2


def _tag(e: ET.Element) -> str:
    return e.tag.replace(T, "") if isinstance(e.tag, str) else ""


SKIP = {"head", "del", "note", "figure", "graphic", "speaker", "stage"}


def _text(e: ET.Element, out: list[str]) -> None:
    for c in e:
        t = _tag(c)
        if t == "gap":
            out.append(" … ")
        elif t == "lb":
            out.append(" ")
        elif t not in SKIP:
            if c.text:
                out.append(c.text)
            _text(c, out)
        if c.tail:
            out.append(c.tail)


def plain(e: ET.Element) -> str:
    out = [e.text or ""]
    _text(e, out)
    return re.sub(r"\s+", " ", "".join(out)).strip()


def units(body: ET.Element) -> Iterator[tuple[str, str]]:
    """(trecho, local) do corpo do texto."""
    par = [""]  # último marco de parágrafo visto
    verse: list[str] = []
    verse_loc = [""]

    def loc_of(path: list[str]) -> str:
        return ".".join([*path, par[0]] if par[0] else path)

    def flush_verse() -> Iterator[tuple[str, str]]:
        if verse:
            for u in units_from_paragraph([POEM_MARK + l for l in verse]):
                yield u, verse_loc[0]
            verse.clear()

    def walk(e: ET.Element, path: list[str]) -> Iterator[tuple[str, str]]:
        for c in e:
            t = _tag(c)
            if t != "l":
                yield from flush_verse()
            if t == "div":
                if c.get("type") == "index":
                    continue
                n = (c.get("n") or "").strip()
                par[0] = ""
                yield from walk(c, [*path, n] if n else path)
            elif t == "milestone":
                if c.get("unit") == "par" and c.get("n"):
                    par[0] = c.get("n").strip()
            elif t == "p":
                here = loc_of(path)
                for m in c.iter(f"{T}milestone"):
                    if m.get("unit") == "par" and m.get("n"):
                        par[0] = m.get("n").strip()
                txt = plain(c)
                if txt and not txt.lower().startswith("testo in allestimento"):  # texto ainda não publicado
                    for u in units_from_paragraph([txt]):
                        yield u, here
            elif t == "lg":
                lines = [plain(l) for l in c.iter(f"{T}l")]
                lines = [l for l in lines if l]
                if lines:
                    for u in units_from_paragraph([POEM_MARK + l for l in lines]):
                        yield u, loc_of(path)
            elif t == "l":
                txt = plain(c)
                if txt:
                    if not verse:
                        verse_loc[0] = loc_of(path)
                    verse.append(txt)
            elif t not in SKIP:
                yield from walk(c, path)
        yield from flush_verse()

    yield from walk(body, [])


def read_work(path) -> tuple[DltWork, ET.Element]:
    root = ET.parse(path).getroot()
    hdr = root.find(f"{T}teiHeader")
    did = path.stem
    title = clean_title(" ".join(hdr.find(f".//{T}titleStmt/{T}title").itertext()))
    a = hdr.find(f".//{T}titleStmt/{T}author/{T}persName[@type='usualname']")
    author = author_name(" ".join(a.itertext()) if a is not None else "")
    d = hdr.find(f".//{T}profileDesc/{T}creation/{T}date")
    year = work_year(d.get("from"), d.get("to")) if d is not None else None
    birth, death = _DATES.get(author, (None, None))
    if birth is not None or death is not None:
        period = period_of(birth, death, None, "")
        year = None  # a citação mostra as datas do autor
    else:
        period = period_of(None, None, year, "") if year is not None else "TA"
    low = did.lower()
    w = DltWork(did, title, author, birth, death, year, period, f"urn:cts:latinLit:{low}.{low}.digilibLT-lat1")
    return w, root.find(f".//{T}body")


def iter_works(limit: int = 0) -> Iterator[tuple[DltWork, list[tuple[str, str]]]]:
    files = sorted(DLT_DIR.glob("DLT*.xml"))
    if limit:
        files = files[:: max(1, len(files) // max(1, limit // 4))]
    for f in files:
        w, body = read_work(f)
        yield w, list(units(body)) if body is not None else []
