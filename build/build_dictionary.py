"""Dicionário latino -> data/abonario_latino.db: entries, headwords, entries_fts e cites.

Uso:  python build/build_dictionary.py      (depois do build_lexicon.py)

Fontes (entries.source), na ordem em que o programa as mostra:
  1 Wikcionário (pt): verbetes latinos tirados do cache do Abonário (cache/wikt_pt_la.jsonl.gz).
  2 Faria (1962): chunks_faria.json do Fabio3rs/Dicionarios-Latim, transcrição automática (OCR
    por IA) sem revisão. Blocos com dois verbetes grudados são separados aqui.
  4 Wiktionary (en): verbetes do kaikki com tabela ou acepção própria. entries.lid aponta para o
    lema do build_lexicon (lemmas.id), que dá o cabeçalho e a tabela.
  8 Lewis & Short: lat.ls.perseus-eng2.xml. As citações (<bibl n="urn:cts:...">) vão para cites.

Tabelas (refeitas a cada execução; as outras ficam como estão):
* entries(id, key, lemma, source, homograph, pos, html, lid)
* headwords(key, lemma, fold, srcmask): key é a chave de busca (dobrada; os afixos mantêm o
  hífen: -que); fold, só as letras (res publica -> respublica; -que -> que).
* entries_fts: texto das definições (pt e en), para a busca "Nas definições".
* cites(eid, urn, label): citações do Lewis & Short, com a URN CTS e o texto ("Cic. Fin. 2, 24").
"""
from __future__ import annotations

import collections
import gzip
import html
import json
import re
import sqlite3
import xml.etree.ElementTree as ET

from common import CACHE, DB_PATH, check_disk, log
from app.core.morph_la import parse_head
from app.core.textnorm import fold, lemma_key, normalize_token

SRC_WIKT_PT, SRC_FARIA, SRC_WIKT_EN, SRC_LS = 1, 2, 4, 8
WIKT_PT = CACHE / "wikt_pt_la.jsonl.gz"
FARIA = CACHE / "faria_chunks.json.gz"
LS = CACHE / "ls.xml.gz"
# Preferência do lema mostrado em headwords: o do Wiktionary (com mácrons) primeiro.
DISPLAY_PRIO = {SRC_WIKT_EN: 0, SRC_LS: 1, SRC_FARIA: 2, SRC_WIKT_PT: 3}

POS_PT = {
    "verb": "verbo", "noun": "substantivo", "adj": "adjetivo", "adv": "advérbio",
    "prep": "preposição", "postp": "posposição", "conj": "conjunção", "pron": "pronome",
    "det": "determinante", "intj": "interjeição", "num": "numeral", "name": "nome próprio",
    "phrase": "locução", "proverb": "provérbio", "prefix": "prefixo", "suffix": "sufixo",
    "infix": "infixo", "interfix": "interfixo", "affix": "afixo", "particle": "partícula",
    "participle": "particípio", "abbrev": "abreviatura", "letter": "letra",
    "character": "caractere", "symbol": "símbolo", "contraction": "contração",
}
LABEL_PT = {
    "figuratively": "figurado", "metonymically": "metonímia", "literally": "literal",
    "broadly": "por extensão", "transitive": "transitivo", "intransitive": "intransitivo",
    "impersonal": "impessoal", "reflexive": "reflexivo", "pronominal": "pronominal",
    "in-plural": "no plural", "with-dative": "+ dativo", "with-accusative": "+ acusativo",
    "with-ablative": "+ ablativo", "with-genitive": "+ genitivo",
    "with-infinitive": "+ infinitivo", "with-subjunctive": "+ subjuntivo",
    "poetic": "poético", "rare": "raro", "uncommon": "pouco usado", "archaic": "arcaico",
    "Old-Latin": "latim arcaico", "Late-Latin": "latim tardio",
    "post-Classical": "pós-clássico", "Medieval-Latin": "latim medieval",
    "New-Latin": "neolatim", "Ecclesiastical": "eclesiástico", "obsolete": "obsoleto",
    "colloquial": "coloquial", "informal": "informal", "familiar": "familiar",
    "popular": "popular", "vulgar": "vulgar", "pejorative": "pejorativo",
    "derogatory": "depreciativo", "euphemistic": "eufemismo", "ironic": "irônico",
    "slang": "gíria", "dialectal": "dialetal", "historical": "histórico",
}
# Acepções do Wikcionário que só dizem "forma de" (nominativo plural de rosa...).
PT_FORM_GLOSS = re.compile(
    r"^(?:(?:primeira|segunda|terceira) pessoa|(?:nominativo|genitivo|dativo|acusativo|"
    r"ablativo|vocativo|locativo)\b|partic[ií]pio|infinitivo|ger[uú]ndio|supino|"
    r"forma (?:flexionada|do plural|do singular|feminina|neutra))"
    r".*\bd[eoa]s?\s+\S+\s*\.?$", re.I)


def esc(s: str) -> str:
    return html.escape(s, quote=False)


def entry_key(disp: str) -> str:
    """Chave de busca: dobrada; os afixos mantêm o hífen (-que, ad-)."""
    k = fold(disp).strip()
    return k if k.startswith("-") or k.endswith("-") else normalize_token(disp)


# ---------------------------------------------------------------------------
# Acepções no formato do kaikki (Wiktionary en e Wikcionário pt)
# ---------------------------------------------------------------------------
def example_html(ex: dict) -> str:
    text = ex.get("text") or ""
    offs = sorted(ex.get("bold_text_offsets") or [])
    if offs:
        parts, last = [], 0
        for a, b in offs:
            if a < last:
                continue
            parts.append(esc(text[last:a]))
            parts.append(f"<b>{esc(text[a:b])}</b>")
            last = b
        parts.append(esc(text[last:]))
        t = "".join(parts)
    else:
        t = esc(text)
    tr = (ex.get("english") or ex.get("translation") or "").strip()
    trh = f' <span class="tr">({esc(tr)})</span>' if tr else ""
    ref = (ex.get("ref") or "").strip(" -;")
    r = f' <span class="ref">— {esc(ref)}</span>' if ref else ""
    return f'<div class="ex">{t}{trh}{r}</div>'


def senses_html(senses: list[dict]) -> tuple[str, str]:
    items, plain = [], []
    for s in senses:
        g = s["glosses"][-1]
        labels = [LABEL_PT[t] for t in s.get("tags") or () if t in LABEL_PT]
        lab = f'<span class="usg">({esc(", ".join(dict.fromkeys(labels)))})</span> ' if labels else ""
        exs = "".join(example_html(e) for e in (s.get("examples") or [])[:2])
        items.append(f"<li>{lab}{esc(g)}{exs}</li>")
        plain.append(g)
    return "<ol>" + "".join(items) + "</ol>", " ".join(plain)


def load_wikt_pt() -> list[tuple]:
    out = []
    with gzip.open(WIKT_PT, "rt", encoding="utf-8") as fh:
        for line in fh:
            d = json.loads(line)
            if d.get("lang_code") != "la":
                continue
            w = (d.get("word") or "").strip()
            senses = [s for s in d.get("senses") or [] if s.get("glosses") and not s.get("form_of")
                      and not PT_FORM_GLOSS.search(s["glosses"][-1])]
            key = entry_key(w) if w else ""
            if not key or not senses:
                continue
            pos = POS_PT.get(d.get("pos", ""), d.get("pos_title") or d.get("pos") or "")
            body, plain = senses_html(senses)
            ety = " ".join(d.get("etymology_texts") or [])
            page = (f'<p class="sensehead"><span class="gram">{esc(pos)}</span></p>' + body
                    + (f'<p class="etym">{esc(ety[:600])}</p>' if ety else ""))
            out.append((key, w, 0, pos, page, plain, None, ()))
    log(f"Wikcionário (pt): {len(out)} verbetes")
    return out


def load_wikt_en(db: sqlite3.Connection) -> list[tuple]:
    """Verbetes do kaikki com tabela ou acepção própria, ligados aos lemas do build_lexicon
    pela chave, classe e cabeçalho (na mesma ordem do arquivo)."""
    from build_lexicon import (KAIKKI, PSEUDO_TAGS, TABLE_SOURCES, citation, head_text,
                               own_sense)
    queue: dict[tuple, collections.deque] = collections.defaultdict(collections.deque)
    for lid, word, pos, head in db.execute(
            "SELECT id, word, pos, head FROM lemmas WHERE rank > 0 ORDER BY id"):
        queue[(word, pos, head)].append(lid)
    expected = sum(map(len, queue.values()))
    out, linked = [], 0
    with gzip.open(KAIKKI, "rt", encoding="utf-8") as fh:
        for line in fh:
            e = json.loads(line)
            senses = e.get("senses") or []
            if any("reconstruction" in (s.get("tags") or ()) for s in senses):
                continue
            forms = e.get("forms") or []
            table = [f for f in forms if f.get("source") in TABLE_SOURCES
                     and not PSEUDO_TAGS.intersection(f.get("tags") or ())]
            if not table and not any(own_sense(s) for s in senses):
                continue  # verbete só de forma: o lookup cuida dele
            word = e.get("word") or ""
            pos = e.get("pos") or ""
            head = head_text(e)
            lid = None
            if word.startswith("-") or word.endswith("-"):  # afixo: sem lema nem tabela
                disp = next((f.get("form") for f in forms
                             if "canonical" in (f.get("tags") or ())), None) or word
                disp = disp.strip()
                key = entry_key(disp)
            else:
                cit = citation(e)
                if cit is None:
                    continue
                key, disp = cit
                q = queue.get((key, pos, head or None))
                if q:
                    lid = q.popleft()
                    linked += 1
            shown = [s for s in senses if s.get("glosses")]
            if not key or not shown:
                continue
            body, plain = senses_html(shown)
            posl = POS_PT.get(pos, pos)
            parts = []
            if lid is None and head:  # sem lema: o cabeçalho vai já traduzido no verbete
                parts.append(f'<p class="head">{esc(parse_head(head).text())}</p>')
            parts.append(f'<p class="sensehead"><span class="gram">{esc(posl)}</span></p>')
            parts.append(body)
            ety = (e.get("etymology_text") or "").strip()
            if ety:
                parts.append(f'<p class="etym">{esc(ety[:600])}</p>')
            out.append((key, disp, 0, posl, "".join(parts), plain, lid, ()))
    log(f"Wiktionary (en): {len(out)} verbetes; ligados a lemas: {linked} de {expected}")
    if linked != expected:
        log("  AVISO: nem todo lema do build_lexicon achou o seu verbete")
    return out


# ---------------------------------------------------------------------------
# Faria
# ---------------------------------------------------------------------------
_QUANT = "āēīōūȳăĕĭŏŭĀĒĪŌŪȲĂĔĬŎŬ"
# Novo verbete grudado no bloco anterior: parágrafo que começa por palavra com mácron ou
# breve ("virūi i perf. de..."). O português nunca as usa; "1ª letra" e "Abreviações" ficam.
_NEW_ENTRY = re.compile(r"\n\n(?=[^\s,.;:()]*[" + _QUANT + r"][^\s,]*[ ,])")
_HEADWORD = re.compile(r"^([^\s,]+)")
_SENSE_NO = re.compile(r" (?=\d+\) )")


def load_faria() -> list[tuple]:
    blocks = json.load(gzip.open(FARIA, "rt", encoding="utf-8"))
    out, split = [], 0
    for block in blocks:
        parts = [p.strip() for p in _NEW_ENTRY.split(block or "") if p.strip()]
        split += len(parts) - 1
        for text in parts:
            m = _HEADWORD.match(text)
            hw = m.group(1).strip(".;:") if m else ""
            key = entry_key(hw) if hw else ""
            if not key:
                continue
            rest = _SENSE_NO.sub("<br>", esc(text[m.end():]))
            rest = rest.replace("\n\n", "<br>").replace("\n", "<br>")
            out.append((key, hw, 0, "", f'<p class="faria"><b>{esc(hw)}</b>{rest}</p>', text,
                        None, ()))
    log(f"Faria: {len(out)} verbetes ({split} separados de blocos grudados)")
    return out


# ---------------------------------------------------------------------------
# Lewis & Short
# ---------------------------------------------------------------------------
_ENTRY_RX = re.compile(r"<entryFree\b.*?</entryFree>", re.S)
_NAMED_ENT = re.compile(r"&(?!amp;|lt;|gt;|quot;|apos;|#)\w+;")


def _ls_inner(el: ET.Element, cites: list) -> str:
    parts = [esc(el.text or "")]
    for ch in el:
        parts.append(_ls_elem(ch, cites))
        parts.append(esc(ch.tail or ""))
    return "".join(parts)


def _ls_elem(el: ET.Element, cites: list) -> str:
    tag = el.tag
    inner = _ls_inner(el, cites)
    if tag == "sense":
        n = el.get("n") or ""
        lvl = el.get("level") or "1"
        lab = f"<b>{esc(n)}</b> " if n else ""
        return f'<div class="sense l{esc(lvl)}">{lab}{inner}</div>'
    if tag == "hi":
        rend = el.get("rend") or ""
        return f"<i>{inner}</i>" if "ital" in rend else f"<b>{inner}</b>" if "bold" in rend else inner
    if tag == "quote":
        return f'<i class="cit">{inner}</i>'
    if tag == "bibl":
        n = el.get("n") or ""
        if n.startswith("urn:cts:"):
            cites.append((n, " ".join("".join(el.itertext()).split())))
        return f'<span class="ref">{inner}</span>'
    if tag == "orth":
        return f"<b>{inner}</b>"
    if tag == "foreign" and (el.get("lang") or "").startswith("gr"):
        return f'<span class="gr">{inner}</span>'
    if tag in ("itype", "pos", "gen"):
        return f'<span class="gram">{inner}</span>'
    return inner


def load_ls() -> list[tuple]:
    text = gzip.open(LS, "rt", encoding="utf-8").read()
    out, bad, ncites = [], 0, 0
    for m in _ENTRY_RX.finditer(text):
        xml = _NAMED_ENT.sub(lambda x: html.unescape(x.group()), m.group())
        try:
            el = ET.fromstring(xml)
        except ET.ParseError:
            bad += 1
            continue
        km = re.match(r"^(.*?)(\d*)$", el.get("key") or "")
        base, digits = km.group(1), km.group(2)
        key = entry_key(base) if base else ""
        if not key:
            continue
        cites: list = []
        body = _ls_inner(el, cites)
        orth = el.find("orth")
        lemma = "".join(orth.itertext()).strip() if orth is not None else base
        posel = el.find("pos")
        pos = "".join(posel.itertext()).strip() if posel is not None else ""
        plain = " ".join("".join(el.itertext()).split())
        out.append((key, lemma or base, int(digits) if digits else 0, pos,
                    f'<div class="ls">{body}</div>', plain, None, tuple(cites)))
        ncites += len(cites)
    log(f"Lewis & Short: {len(out)} verbetes, {ncites} citações com URN ({bad} com XML irregular)")
    return out


# ---------------------------------------------------------------------------
def number_homographs(rows: list[tuple]) -> list[tuple]:
    """Numera 1, 2... os verbetes de mesma chave numa fonte (0 quando a chave é única)."""
    count = collections.Counter(r[0] for r in rows)
    seen: collections.Counter = collections.Counter()
    out = []
    for r in rows:
        if count[r[0]] > 1:
            seen[r[0]] += 1
            r = (r[0], r[1], seen[r[0]], *r[3:])
        out.append(r)
    return out


def build() -> None:
    check_disk()
    db = sqlite3.connect(DB_PATH)
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='lemmas'").fetchone():
        raise SystemExit("Falta a tabela lemmas: rode antes build/build_lexicon.py")
    db.executescript(
        """
        PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF;
        DROP TABLE IF EXISTS entries; DROP TABLE IF EXISTS headwords;
        DROP TABLE IF EXISTS entries_fts; DROP TABLE IF EXISTS cites;
        CREATE TABLE entries(id INTEGER PRIMARY KEY, key TEXT NOT NULL, lemma TEXT NOT NULL,
                             source INTEGER NOT NULL, homograph INTEGER, pos TEXT,
                             html TEXT NOT NULL, lid INTEGER);
        CREATE TABLE headwords(key TEXT PRIMARY KEY, lemma TEXT NOT NULL, fold TEXT NOT NULL,
                               srcmask INTEGER NOT NULL) WITHOUT ROWID;
        CREATE VIRTUAL TABLE entries_fts USING fts5(body, content='', detail=none,
                                                   tokenize='unicode61 remove_diacritics 2');
        CREATE TABLE cites(eid INTEGER NOT NULL, urn TEXT NOT NULL, label TEXT NOT NULL);
        """
    )
    sources = [(SRC_WIKT_PT, number_homographs(load_wikt_pt())),
               (SRC_FARIA, number_homographs(load_faria())),
               (SRC_WIKT_EN, number_homographs(load_wikt_en(db))),
               (SRC_LS, load_ls())]
    heads: dict[str, list] = {}
    for src, rows in sources:
        rows.sort(key=lambda r: (r[0], r[2]))
        for key, lemma, hom, pos, body, plain, lid, cites in rows:
            cur = db.execute("INSERT INTO entries(key, lemma, source, homograph, pos, html, lid) "
                             "VALUES (?,?,?,?,?,?,?)", (key, lemma, src, hom, pos, body, lid))
            eid = cur.lastrowid
            db.execute("INSERT INTO entries_fts(rowid, body) VALUES (?,?)", (eid, plain))
            if cites:
                db.executemany("INSERT INTO cites VALUES (?,?,?)", ((eid, u, l) for u, l in cites))
            h = heads.get(key)
            if h is None:
                heads[key] = [lemma, src]
            else:  # o lema mostrado vem da fonte preferida (o Wiktionary, com mácrons)
                if DISPLAY_PRIO[src] < min(DISPLAY_PRIO[s] for s in DISPLAY_PRIO if s & h[1]):
                    h[0] = lemma
                h[1] |= src
    db.executemany("INSERT INTO headwords VALUES (?,?,?,?)",
                   ((k, l, lemma_key(k), m) for k, (l, m) in heads.items()))
    db.execute("CREATE INDEX entries_key ON entries(key)")
    db.execute("CREATE INDEX entries_lid ON entries(lid)")
    db.execute("CREATE INDEX headwords_fold ON headwords(fold)")
    db.execute("CREATE INDEX cites_eid ON cites(eid)")
    db.commit()
    for t in ("entries", "headwords", "cites"):
        log(f"  {t}: {db.execute(f'SELECT count(*) FROM {t}').fetchone()[0]}")
    for src, n in db.execute("SELECT source, count(*) FROM entries GROUP BY source"):
        log(f"  fonte {src}: {n} verbetes")
    db.close()


if __name__ == "__main__":
    build()
