"""Geração do HTML exibido no QTextBrowser (verbete e abonações)."""
from __future__ import annotations

import html
import re
from urllib.parse import quote

from ..core.db import PERIODS, Database, Sentence
from ..core.lookup import LookupResult, Reading, relation_pt
from ..core.morph_la import (CASE_PT, CASES, FINITE_LAYOUT, GENDER_PT, NUMBER_PT, PERSON_ROWS,
                             POS_PT, VOICE_PT, ag_section, nominal_paradigm, parse_head, verb_paradigm)
from ..core.textnorm import WORD_RE, fold, normalize_token
from . import themes

SRC_WIKT_PT, SRC_FARIA, SRC_WIKT_EN, SRC_LS = 1, 2, 4, 8
# Fontes de definição, na ordem da página: (código, título h2, complemento do título).
# O main_window põe o ícone de copiar nos títulos h2 que começam por estes nomes.
SOURCES = (
    (SRC_WIKT_PT, "Wikcionário", "pt.wiktionary.org"),
    (SRC_FARIA, "Faria", "Dicionário Escolar Latino-Português, 1962 · transcrição automática por IA, sem revisão"),
    (SRC_WIKT_EN, "Wiktionary", "en.wiktionary.org, em inglês"),
    (SRC_LS, "Lewis & Short", "A Latin Dictionary, 1879, em inglês"),
)
SOURCE_NAMES = tuple(name for _, name, _ in SOURCES)

CSS = themes.css(themes.THEMES["claro"])  # trocado por MainWindow.apply_theme

TABLE = '<table border="0" cellspacing="0" cellpadding="3">'
MOOD_TITLE = {"ind": "Indicativo", "sub": "Subjuntivo", "imp": "Imperativo",
              "sigm": "Formas sigmáticas (arcaicas)"}
TENSE_SHORT = {"pres": "Presente", "imperf": "Imperfeito", "fut": "Futuro", "perf": "Perfeito",
               "mqp": "Mais-que-perfeito", "futp": "Futuro perfeito", "aor": "Aoristo"}


def e(s: str) -> str:
    return html.escape(s or "", quote=False)


def href(kind: str, value: str) -> str:
    return f"{kind}:{quote(value, safe='')}"


def fmt_n(n: int) -> str:
    return f"{n:,}".replace(",", ".")


def key_link(db: Database, key: str) -> str:
    """Link para um verbete, mostrando o lema com mácrons."""
    return f'<a href="{href("l", key)}">{e(db.headword_lemma(key) or key)}</a>'


def form_link(disp: str, freq: dict[str, int] | None, amb: dict[str, int] | None = None) -> str:
    """Forma com mácrons; o link abre os trechos dela (o painel dobra a forma para buscar).
    Sem corpus (freq None), a forma não fica cinza nem leva número."""
    f = normalize_token(disp)
    if freq is None:
        return f'<a href="{href("f", disp)}">{e(disp)}</a>'
    n = freq.get(f, 0)
    cls = "" if n else ' class="zero"'
    mark = '<span class="amb">*</span>' if amb and amb.get(f, 0) > 1 else ""
    num = f' <span class="num">{fmt_n(n)}</span>' if n else ""
    return f'<a href="{href("f", disp)}"{cls}>{e(disp)}</a>{mark}{num}'


# -- análise da forma pesquisada --------------------------------------------------------
def _lemma_link(r: Reading) -> str:
    return f'<a href="{href("l", r.key)}">{e(r.lemma)}</a>'


def _note_html(r: Reading) -> str:
    """'particípio perfeito passivo de <a>amō</a>', ou vazio."""
    if not r.base:
        return ""
    return f'{e(r.rel)} de <a href="{href("l", r.base_key)}">{e(r.base)}</a>'


def _analysis_html(res: LookupResult) -> list[str]:
    out = []
    if res.via:
        out.append(f'<p class="analysis"><b>{e(res.query)}</b>: {e(res.via)}</p>')
    for r in res.main:
        form = r.forms[0] if r.forms else ""
        # a própria forma de citação (amō, melior) não leva análise: o cabeçalho já diz tudo
        if not r.descriptions or not form or normalize_token(form) == r.key:
            continue
        line = f"<b>{e(form)}</b>: {e('; '.join(r.descriptions))} de <b>{e(r.lemma)}</b>"
        note = _note_html(r)
        if note:
            line += f" ({note})"
        out.append(f'<p class="analysis">{line}</p>')
    other = [r for r in res.also if r.lids]
    if other:
        lines = []
        for r in other:
            form = r.forms[0] if r.forms else res.query
            d = "; ".join(r.descriptions)
            s = f"<b>{e(form)}</b>: " + (f"{e(d)} de " if d else "") + _lemma_link(r)
            if r.pos:
                s += f' <span class="gram">{e(r.pos_pt)}</span>'
            note = _note_html(r)
            if note:
                s += f" ({note})"
            lines.append(s)
        out.append('<p class="also">Também é forma de:<br/>' + "<br/>".join(lines) + "</p>")
    see = [r for r in res.also if not r.lids]
    if see:
        items = [_lemma_link(r) + (f" ({e('; '.join(r.descriptions))})" if r.descriptions else "")
                 for r in see]
        out.append('<p class="also">Ver também: ' + "; ".join(items) + "</p>")
    return out


# -- lemas da página e cabeçalho ----------------------------------------------------------
def page_lemmas(db: Database, key: str) -> list[tuple]:
    """Lemas do verbete (id, word, disp, pos, head, cls, base, rel, rank), do mais importante
    para o menos, sem as duplicatas de grafia com j (juvenis, ao lado de iuvenis)."""
    rows = [db.lemma(lid) for lid in db.lemmas_for_key(key)]
    rows.sort(key=lambda r: "j" in r[2].lower())  # ordenação estável: iuvenis antes de juvenis
    seen: set[tuple] = set()
    out = []
    for r in rows:
        sig = (r[3], fold(r[4] or r[2]))
        if sig not in seen:
            seen.add(sig)
            out.append(r)
    return out


def _head_line(row: tuple) -> str:
    """'<b>amō, amāre, amāvī, amātum</b> verbo; 1ª conjugação'."""
    _, _, disp, pos, head, _, base, rel, _ = row
    h = parse_head(head) if head else None
    parts = ", ".join(h.parts()) if h else disp
    s = f"<b>{e(parts)}</b>"
    if h and h.extra:
        s += f" {e(h.extra)}"
    pos_pt = POS_PT.get(pos, pos)
    classes = h.classes if h else []
    if classes and classes[0].startswith(pos_pt):  # "adjetivo de 1ª/2ª declinação"
        s += f' <span class="gram">{e(", ".join(classes))}</span>'
    else:
        s += f' <span class="gram">{e(pos_pt)}</span>' + (f"; {e(', '.join(classes))}" if classes else "")
    if base:
        s += f' — {e(relation_pt(rel))} de <a href="{href("l", normalize_token(base))}">{e(base)}</a>'
    return f'<p class="head">{s}</p>'


# -- tabelas -------------------------------------------------------------------------------
def _verb_html(para: dict, link) -> list[str]:
    out = []
    pess = para["pessoais"]
    voices = [v for v in ("act", "pass", "") if any(k[1] == v for k in pess)]
    for mood, tenses in FINITE_LAYOUT:
        for voice in voices:
            present = [t for t in tenses if (mood, voice, t) in pess]
            if not present:
                continue
            title = MOOD_TITLE[mood] + (f" {VOICE_PT[voice]}" if voice else "")
            rows = [TABLE, "<tr><td></td>"]
            rows += [f"<td><b>{e(TENSE_SHORT[t])}</b></td>" for t in present]
            rows.append("</tr>")
            for p, n, pron in PERSON_ROWS:
                cells = [pess[(mood, voice, t)].get((p, n), []) for t in present]
                if not any(cells):
                    continue  # imperativo: sem 1ª pessoa
                rows.append(f'<tr><td class="muted">{e(pron)}</td>')
                for t, cell in zip(present, cells):
                    if (mood, voice, t) in para["compostos"]:  # amātus sum: não é uma forma só
                        rows.append(f'<td class="muted">{e(", ".join(cell))}</td>')
                    else:
                        rows.append("<td>" + ", ".join(link(f) for f in cell) + "</td>")
                rows.append("</tr>")
            rows.append("</table>")
            out.append(f"<h3>{e(title)}</h3>" + "".join(rows))
    extra = [(label, ", ".join(link(f) for f in forms)) for label, forms in para["nominais"]]
    for name, by_case in (("gerúndio", para["gerundio"]), ("supino", para["supino"])):
        if by_case:
            cases: dict[str, list[str]] = {}
            for c in CASES:
                for f in by_case.get(c, []):
                    cases.setdefault(f, []).append(CASE_PT[c])
            extra.append((name, ", ".join(f'{link(f)} <span class="muted">({e(", ".join(cs))})</span>'
                                          for f, cs in cases.items())))
    if extra:
        rows = "".join(f'<tr><td class="muted">{e(label)}</td><td>{forms}</td></tr>' for label, forms in extra)
        out.append(f"<h3>Formas nominais</h3>{TABLE}{rows}</table>")
    return out


def _nominal_html(para: dict, link) -> str:
    cells = para["celulas"]
    cols = [(n, g) for n in para["numeros"] for g in para["generos"]
            if any(k[1] == g and k[2] == n for k in cells)]
    if not cols:
        return ""
    rows = [TABLE]
    if any(n for n, _ in cols):
        nums = list(dict.fromkeys(n for n, _ in cols))
        rows.append("<tr><td></td>" + "".join(
            f'<td colspan="{sum(1 for x, _ in cols if x == n)}"><b>{e(NUMBER_PT.get(n, "").capitalize())}</b></td>'
            for n in nums) + "</tr>")
    if any(g for _, g in cols):
        rows.append("<tr><td></td>" + "".join(
            f'<td class="muted">{e(GENDER_PT.get(g, ""))}</td>' for _, g in cols) + "</tr>")
    for c in para["casos"]:
        rows.append(f'<tr><td class="muted">{e(CASE_PT[c])}</td>' + "".join(
            "<td>" + ", ".join(link(f) for f in cells.get((c, g, n), [])) + "</td>" for n, g in cols) + "</tr>")
    rows.append("</table>")
    return "".join(rows)


def tables_html(db: Database, lemmas: list[tuple], link) -> list[str]:
    """Conjugação ou declinação de cada lema da página (sem repetir tabelas iguais)."""
    out, seen = [], set()
    for row in lemmas:
        rows = [(disp, tags) for _, disp, tags, _ in db.forms_of(row[0]) if tags]
        sig = frozenset((fold(d), t) for d, t in rows)
        if not rows or sig in seen:
            continue
        seen.add(sig)
        vp = verb_paradigm(rows)

        def ag(verb_table: bool, r=row) -> list[str]:  # link para o § da gramática
            sec = ag_section(r[1], r[3], r[4], r[7], verb_table) if db.has_grammar else None
            return [ag_link(sec)] if sec else []

        if vp["pessoais"] or vp["nominais"]:
            out.append(f"<h2>Conjugação de {e(row[2])}</h2>")
            out += ag(True)
            out += _verb_html(vp, link)
            continue
        table = _nominal_html(nominal_paradigm(rows), link)
        if table:
            out.append(f"<h2>Declinação de {e(row[2])}</h2>")
            out += ag(False)
            out.append(table)
    return out


# -- verbete ----------------------------------------------------------------------------
_REF_RE = re.compile(r'<span class="ref">(.*?)</span>', re.S)
_TAG_RE = re.compile(r"<[^>]+>")


def link_cites(body: str, cites: list[tuple[str, int, int]]) -> str:
    """Citações do Lewis & Short com trecho no corpus viram links (cite:<id do trecho>). Os
    <span class="ref"> do verbete são percorridos na ordem junto com as citações gravadas (só as
    que têm URN estão lá): um span cujo texto não é o da próxima citação fica como está."""
    if not cites:
        return body
    j = 0

    def sub(m: re.Match) -> str:
        nonlocal j
        if j >= len(cites):
            return m.group(0)
        label, sid, ok = cites[j]
        if " ".join(html.unescape(_TAG_RE.sub("", m.group(1))).split()) != label:
            return m.group(0)
        j += 1
        # cite:<trecho>.<1 se a palavra foi achada no trecho, 0 se só o local>
        return f'<span class="ref"><a href="cite:{sid}.{ok}">{m.group(1)}</a></span>' if sid else m.group(0)

    return _REF_RE.sub(sub, body)


def entry_html(db: Database, res: LookupResult) -> tuple[str, list[str], dict[str, int]]:
    """HTML do verbete res.key; devolve também as formas dobradas dos lemas (para as
    abonações) e as frequências delas no corpus."""
    key = res.key
    title = res.main[0].lemma if res.main else (db.headword_lemma(key) or key)
    out = [f"<h1>{e(title)}</h1>"]
    lemmas = page_lemmas(db, key)
    out += [_head_line(r) for r in lemmas if r[4] or r[6]]
    out += _analysis_html(res)

    entries = db.entries(key)
    if not entries:
        out.append('<p class="muted">Sem definição nas fontes do dicionário; '
                   "veja abaixo as formas.</p>")
    for src, name, sub in SOURCES:
        items = [x for x in entries if x[1] == src]
        if not items:
            continue
        out.append(f'<h2>{e(name)} <span class="src">({e(sub)})</span></h2>')
        cites = db.ls_cites(key, src) if src == SRC_LS else []  # citações com trecho no corpus
        for n_item, (lem, _, hom, pos, body, lid) in enumerate(items):
            if n_item < len(cites):
                body = link_cites(body, cites[n_item])
            if src == SRC_WIKT_EN and lid:
                row = db.lemma(lid)
                head = parse_head(row[4]).text() if row and row[4] else lem
                out.append(f"<h3>{e(head)}</h3>")
            elif src == SRC_WIKT_PT and len(items) > 1:
                out.append(f"<h3>{e(lem)}</h3>")
            out.append(body)

    freq: dict[str, int] | None = None
    names = list(dict.fromkeys(f for r in lemmas for f, _, _, _ in db.forms_of(r[0])))
    if db.has_corpus:
        freq = db.freq(names)
        amb = db.lemma_count(names)
    else:
        amb = None

    def link(disp: str) -> str:
        return form_link(disp, freq, amb)

    out += tables_html(db, lemmas, link)
    if freq:
        attested = sorted((f for f in names if freq.get(f)), key=lambda f: -freq[f])
        if attested:
            out.append(f'<h2>Formas encontradas nos textos <span class="src">({len(attested)})</span></h2>')
            out.append("<p>" + " · ".join(form_link(f, freq, amb) for f in attested) + "</p>")
            if any(amb.get(f, 0) > 1 for f in attested):
                out.append('<p class="muted"><span class="amb">*</span> forma que também pertence a outro '
                           "lema (os trechos podem ser do outro sentido).</p>")
    return "\n".join(out), names, freq or {}


def not_found_html(db: Database, res: LookupResult) -> str:
    out = [f"<h1>{e(res.query)}</h1>"]
    if res.wildcard:
        out.append(f"<p>{len(res.wildcard)} verbetes para o padrão <b>{e(res.query)}</b>:</p><p>")
        out.append(" · ".join(key_link(db, k) for k in res.wildcard))
        out.append("</p>")
        return "".join(out)
    out.append('<p class="muted">Palavra não encontrada no dicionário nem no léxico de formas.</p>')
    if res.suggestions:
        out.append("<p>Verbetes próximos: " + " · ".join(key_link(db, k) for k in res.suggestions) + "</p>")
    if db.has_corpus:
        out.append('<p class="muted">Os trechos abaixo mostram a forma exata, se ela aparecer nos textos.</p>')
    return "".join(out)


def definitions_html(db: Database, query: str, keys: list[str], limit: int = 300) -> str:
    out = [f"<h1>“{e(query)}” nas definições</h1>"]
    if not keys:
        out.append('<p class="muted">Nenhum verbete contém esses termos.</p>')
    else:
        if len(keys) > limit:
            keys = keys[:limit]
            out.append(f'<p class="muted">Mais de {limit} verbetes contêm esses termos; mostrando os {limit} '
                       "primeiros em ordem alfabética. Acrescente palavras para refinar a busca.</p><p>")
        else:
            out.append(f"<p>{len(keys)} verbetes:</p><p>")
        out.append(" · ".join(key_link(db, k) for k in keys))
        out.append("</p>")
    return "".join(out)


# -- gramática (Allen & Greenough, edição do DCC) ---------------------------------------
AG_CREDIT = ('<p class="muted">Allen and Greenough, <i>New Latin Grammar for Schools and Colleges</i> (1903), '
             "edição digital de Meagan Ayer, Dickinson College Commentaries (2014), com base na digitalização "
             "do Perseus — CC BY-SA 3.0. Os §§ 607–629 (métrica) não fazem parte dessa edição.</p>")
_SEC_NUM_RE = re.compile(r"(?<![\w.§])(\d{1,3})((?:\.[a-z]\b)?(?:\.\d\b)?)")


def ag_link(sec: int) -> str:
    """'Allen & Greenough: § 41' (link para a seção), para pôr sob as tabelas."""
    return (f'<p class="muted">Allen &amp; Greenough: <a href="{href("g", f"§{sec}")}">§ {sec}</a></p>')


def grammar_toc_html(db: Database) -> str:
    out = ["<h1>Gramática latina</h1>",
           '<p class="muted">Allen &amp; Greenough, <i>New Latin Grammar</i> (texto em inglês). Para '
           "pesquisar na gramática, escolha <i>Na gramática</i> ao lado da caixa de pesquisa; as tabelas de "
           "declinação e conjugação dos verbetes têm um link para a seção correspondente.</p>"]
    for level, title, slug in db.grammar_toc():
        label = f'<a href="{href("g", slug)}">{e(title)}</a>' if slug else e(title)
        if level <= 1:
            out.append(f"<h3>{label}</h3>")
        else:
            out.append(f'<p class="l{min(level, 6)}" style="margin-top:0; margin-bottom:0">{label}</p>')
    out.append(AG_CREDIT)
    return "".join(out)


def _grammar_nav(db: Database, page_id: int) -> str:
    prev, nxt = db.grammar_neighbors(page_id)
    parts = [f'<a href="{href("g", "")}">Sumário</a>']
    if prev:
        parts.insert(0, f'<a href="{href("g", prev[0])}">‹ {e(prev[1])}</a>')
    if nxt:
        parts.append(f'<a href="{href("g", nxt[0])}">{e(nxt[1])} ›</a>')
    return '<p class="muted">' + " · ".join(parts) + "</p>"


def grammar_page_html(db: Database, page: tuple[int, str, str, str, str]) -> str:
    pid, _, title, secs, body = page
    nums = [int(x) for x in secs.split(",") if x]
    nav = _grammar_nav(db, pid)
    out = [nav, f"<h1>{e(title)}</h1>"]
    if nums:
        span = f"§ {nums[0]}" if len(nums) == 1 else f"§§ {nums[0]}–{nums[-1]}"
        out.append(f'<p class="muted">Allen &amp; Greenough, {span}</p>')
    # a largura de exibição vai no endereço da imagem: o Browser a reduz com suavização
    body = re.sub(r'<img src="gimg:([^"?]+)" width="(\d+)"', r'<img src="gimg:\1?w=\2" width="\2"', body)
    out += [body, nav, AG_CREDIT]
    return "".join(out)


def _marked(text: str, link_secs: bool = False) -> str:
    """Texto da busca com as palavras achadas (entre \\x02 e \\x03) destacadas; no índice remissivo,
    os números de § viram links."""
    s = e(text)
    if link_secs:
        s = _SEC_NUM_RE.sub(lambda m: f'<a href="{href("g", "§" + m.group(1))}">{m.group(0)}</a>', s)
    return s.replace("\x02", '<span class="hl">').replace("\x03", "</span>")


def grammar_search_html(query: str, hits: list[tuple]) -> str:
    out = [f"<h1>“{e(query)}” na gramática</h1>"]
    if not hits:
        out.append('<p class="muted">Nenhum trecho da gramática contém essas palavras (a gramática é em '
                   "inglês; as palavras latinas podem ir sem mácrons). Use * para buscar o começo da palavra: "
                   "<i>deponent*</i>.</p>")
        return "".join(out)
    secs = [h for h in hits if h[0] != "i"]
    index = [h for h in hits if h[0] == "i"]
    for kind, sec, slug, title, snip in secs:
        target, label = (f"§{sec}", f"§ {sec}") if sec else (slug, title)
        out.append(f'<p><a href="{href("g", target)}"><b>{e(label)}</b></a> '
                   f'<span class="muted">{e(title)}</span><br>{_marked(snip)}</p>')
    if index:
        out.append("<h2>No índice remissivo</h2>")
        out += [f"<p>{_marked(snip, link_secs=True)}</p>" for *_, snip in index]
    return "".join(out)


# -- vocabulário de uma obra ou de um autor ------------------------------------------------
def _vocab_cells(db: Database, item: tuple[str, int] | None) -> str:
    if item is None:
        return "<td></td><td></td>"
    key, n = item
    lemma = db.headword_lemma(key)
    link = (f'<a href="{href("l", key)}">{e(lemma)}</a>' if lemma
            else f'<a href="{href("w", key)}">{e(key)}</a>')  # sem verbete: busca a forma
    return f'<td>{link}</td><td align="right" class="muted">{fmt_n(n)}</td>'


def vocabulary_html(db: Database, title: str, about: str, total: int, top: list[tuple[str, int]],
                    key: list[tuple[str, int]], more: str = "") -> str:
    """Vocabulário: as palavras mais frequentes e as características (bem mais usadas ali do que
    no resto dos textos), lado a lado."""
    out = [f"<h1>Vocabulário: {e(title)}</h1>",
           f'<p class="muted">{about} {fmt_n(total)} palavras contadas pelo lema (nos textos lematizados, '
           "o lema dado pelo contexto; nos da Wikisource, o mais provável pelo dicionário de formas).</p>"]
    if more:
        out.append(f"<p>{more}</p>")
    if not top:
        out.append('<p class="muted">Sem vocabulário para esta obra.</p>')
        return "".join(out)
    rows = [TABLE, '<tr><td></td><td colspan="2"><b>Mais frequentes</b></td><td>&nbsp;&nbsp;&nbsp;</td>'
                   '<td colspan="2"><b>Características</b> <span class="muted">(bem mais usadas aqui do que '
                   "no resto dos textos)</span></td></tr>"]
    for i in range(max(len(top), len(key))):
        rows.append(f'<tr><td class="muted" align="right">{i + 1}</td>'
                    f"{_vocab_cells(db, top[i] if i < len(top) else None)}<td></td>"
                    f"{_vocab_cells(db, key[i] if i < len(key) else None)}</tr>")
    rows.append("</table>")
    return "".join(out + rows)


# -- abonações ----------------------------------------------------------------------------
_SENT_START = (".", "!", "?", ":", "…", ";")


def has_common_match(text: str, termset: set[str], terms_for, none_ok: bool = False) -> bool:
    """Há ao menos uma ocorrência que não parece nome próprio (maiúscula no meio da frase)?
    none_ok: se nenhuma palavra casar, aceita o trecho (busca pela marca de lema, quando o
    lematizador deu o lema a uma forma que o léxico não liga a ele: secum, para cum)."""
    found = False
    for m in WORD_RE.finditer(text):
        tok = m.group()
        if not termset.intersection(terms_for(tok)):
            continue
        found = True
        if not tok[:1].isupper():
            return True
        before = text[:m.start()].rstrip(" \t\n—–-«\"“'(¡¿")
        if not before or before.endswith(_SENT_START):
            return True  # início de frase: maiúscula normal
    return none_ok and not found


def phrase_spans(text: str, words: list[str], terms_for) -> list[tuple[int, int]]:
    """Posições em que as palavras da expressão aparecem em sequência (aceita grafia variante)."""
    toks = list(WORD_RE.finditer(text))
    n = len(words)
    if not n or len(toks) < n:
        return []
    sets: list[set[str] | None] = [None] * len(toks)

    def terms_at(i: int) -> set[str]:
        if sets[i] is None:
            sets[i] = set(terms_for(toks[i].group()))
        return sets[i]

    spans, i = [], 0
    while i <= len(toks) - n:
        if all(words[j] in terms_at(i + j) for j in range(n)):
            spans.append((toks[i].start(), toks[i + n - 1].end()))
            i += n
        else:
            i += 1
    return spans


def contains_phrase(text: str, words: list[str], terms_for) -> bool:
    return bool(phrase_spans(text, words, terms_for))


def highlight_phrase(text: str, words: list[str], terms_for) -> str:
    out, last = [], 0
    for a, b in phrase_spans(text, words, terms_for):
        out.append(e(text[last:a]))
        out.append(f'<span class="hl">{e(text[a:b])}</span>')
        last = b
    out.append(e(text[last:]))
    return "".join(out).replace("\n", "<br/>")


def highlight(text: str, termset: set[str], terms_for, skip: set[str] | frozenset = frozenset()) -> str:
    """Destaca as palavras cujas formas estão em termset, menos as de skip: formas que neste
    trecho são, provavelmente, de outro lema (o est de sum, num trecho de edo)."""
    toks = list(WORD_RE.finditer(text))
    hit = [termset.intersection(terms_for(m.group())) - skip for m in toks]
    out, last = [], 0
    for m, h in zip(toks, hit):
        out.append(e(text[last:m.start()]))
        tok = m.group()
        if h:
            out.append(f'<span class="hl">{e(tok)}</span>')
        else:
            out.append(e(tok))
        last = m.end()
    out.append(e(text[last:]))
    return "".join(out).replace("\n", "<br/>")


def hit_spans(text: str, termset: set[str], terms_for, phrase: list[str] | None = None,
              skip: set[str] | frozenset = frozenset()) -> list[tuple[int, int]]:
    """Posições das palavras destacadas (as mesmas de highlight e highlight_phrase)."""
    if phrase:
        return phrase_spans(text, phrase, terms_for)
    return [(m.start(), m.end()) for m in WORD_RE.finditer(text)
            if termset.intersection(terms_for(m.group())) - skip]


def near_ok(text: str, set_a: set[str], set_b: set[str], terms_for, dist: int) -> bool:
    """Há uma palavra de set_a e outra de set_b a até `dist` palavras uma da outra?"""
    pa, pb = [], []
    for i, m in enumerate(WORD_RE.finditer(text)):
        t = set(terms_for(m.group()))
        if t & set_a:
            pa.append(i)
        if t & set_b:
            pb.append(i)
    return any(i != j and abs(i - j) <= dist for i in pa for j in pb)


def kwic_html(items: list[tuple[Sentence, list[tuple[int, int]]]], width: int = 50) -> str:
    """Concordância: uma linha por ocorrência, a palavra no centro, o contexto dos dois lados e a
    referência curta (link para o contexto)."""
    rows = ['<table width="100%" border="0" cellspacing="0" cellpadding="2">']
    for s, spans in items:
        text = s.text.replace("\n", " ")
        ref = f"{s.work.author or '?'}, {s.work.title}"
        ref = ref if len(ref) <= 34 else ref[:33] + "…"
        for a, b in spans:
            left = ("…" if a > width else "") + text[max(0, a - width):a]
            right = text[b:b + width] + ("…" if b + width < len(text) else "")
            rows.append(f'<tr><td width="40%" align="right">{e(left)}</td>'
                        f'<td><span class="hl">{e(text[a:b])}</span></td>'
                        f'<td width="40%">{e(right)}</td>'
                        f'<td class="qcit"><a href="ctx:{s.id}">{e(ref)}</a></td></tr>')
    rows.append("</table>")
    return "".join(rows)


def quote_html(s: Sentence, termset: set[str], terms_for, phrase: list[str] | None = None,
               skip: set[str] | frozenset = frozenset()) -> str:
    period = PERIODS.get(s.work.period, "")
    tag = f" · {period}" if period else ""
    body = highlight_phrase(s.text, phrase, terms_for) if phrase else highlight(s.text, termset, terms_for, skip)
    return (f'<p class="qtext" style="margin-bottom:0px">{body}</p>'
            f'<p class="qcit" style="margin-top:1px; margin-bottom:12px">— {e(s.citation())}{e(tag)}'
            f' &nbsp;<a href="ctx:{s.id}">contexto</a> · <a href="cp:{s.id}">copiar</a>'
            f' · <a href="voc:{s.id}">vocabulário</a></p>')
