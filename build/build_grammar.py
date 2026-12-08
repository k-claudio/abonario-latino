"""Monta no banco a gramática de Allen & Greenough (edição do DCC, CC BY-SA).

Uso:  python build/build_grammar.py
Lê o que build/fetch_grammar.py baixou em cache/grammar/ e grava:
  grammar_pages(id, slug, title, secs, html)  texto limpo de cada página, na ordem do livro (id)
  grammar_secs(sec, page)                     § -> página; no html, cada § tem a âncora s<§>
  grammar_toc(ord, level, title, page)        sumário (a árvore do menu do site)
  grammar_img(name, data)                     imagens das tabelas (links gimg:<nome>)
  grammar_fts(title, body, sec, page, kind)   busca: um registro por § (kind 's'), por verbete
                                              do glossário ('g') e por linha do índice ('i')

O HTML do site é reduzido ao que o QTextBrowser mostra bem: parágrafos, negrito, itálico,
tabelas, listas e notas. Links para outras seções viram g:<página>[#âncora]; links externos,
de PDF e de imagem grande saem (fica o texto).
"""
from __future__ import annotations

import gzip
import html
import re
import sqlite3
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlsplit

from common import CACHE, DB_PATH, check_disk, log

DIR = CACHE / "grammar"
PAGES = DIR / "pages"
IMAGES = DIR / "img"
START = "alphabet"
MAX_SEC = 638
# página repetida no site com o nome errado
DUPLICATES = {"si-and-its-compoounds": "si-and-its-compounds"}
# páginas sem o layout das seções (o texto está no <article>), no fim do sumário
EXTRA_PAGES = {"glossary": "Glossary", "index": "Index", "credits-and-reuse": "Credits and Reuse"}

MAIN_RE = re.compile(r'id="node-grammar-latin-full-group-main"(.*?)id="node-grammar-latin-full-group-extras"',
                     re.S)
SECS_RE = re.compile(r'field--name-field-gl-section-number.*?</div>\s*</div>\s*</div>', re.S)
NEXT_RE = re.compile(r'field--name-field-gl-next-page[^>]*>\s*<a href="/grammar/latin/([^"#?/]+)"')
TITLE_RE = re.compile(r"<title>(.*?)</title>", re.S)
TAG_RE = re.compile(r"<[^>]+>")
ANCHOR_RE = re.compile(r'<a name="s(\d+)"></a>')
BLOCK_START_RE = re.compile(r"<(?:p|li|td|th|h3|h4|blockquote)\b[^>]*>")


def slug_of(name: str) -> str:
    return unquote(name[: -len(".html.gz")])


def img_name(src: str) -> str:
    base = urlsplit(src).path.rsplit("/", 1)[-1]
    return quote(unquote(base), safe="-_.")


# ---------------------------------------------------------------------------
# Limpeza do HTML
# ---------------------------------------------------------------------------
class Cleaner(HTMLParser):
    RENAME = {"strong": "b", "srtong": "b", "b": "b", "em": "i", "i": "i", "h1": "h3", "h2": "h3", "h3": "h3",
              "h4": "h4", "h5": "h4", "h6": "h4", "p": "p", "blockquote": "blockquote", "li": "li", "ol": "ol",
              "ul": "ul", "table": "table", "tr": "tr", "td": "td", "th": "td", "sup": "sup", "sub": "sub",
              "u": "u"}
    VOID = {"br", "img", "hr", "col"}

    def __init__(self, link, images: set[str]) -> None:
        super().__init__(convert_charrefs=True)
        self.link = link          # href do site -> href do programa (ou None: tira o link)
        self.images = images      # imagens baixadas
        self.out: list[str] = []
        self.stack: list[tuple[str, str]] = []  # (tag do site, fechamento a escrever)
        self.skip = 0             # dentro de <script>/<style>
        self.missing_img: list[str] = []

    def _anchor(self, attrs: dict) -> None:
        name = attrs.get("id") or attrs.get("name")
        if name:
            self.out.append(f'<a name="{html.escape(name)}"></a>')

    def handle_starttag(self, tag: str, attrs_list) -> None:
        if tag in ("script", "style"):
            self.skip += 1
            return
        a = {k: (v or "") for k, v in attrs_list}
        style = a.get("style", "").lower()
        if tag == "br":
            self.out.append("<br>")
            return
        if tag == "img":
            name = img_name(a.get("src", ""))
            if name in self.images:
                size = "".join(f' {k}="{a[k]}"' for k in ("width", "height") if a.get(k, "").isdigit())
                self.out.append(f'<img src="gimg:{name}"{size}>')
            else:
                self.missing_img.append(a.get("src", ""))
                alt = a.get("alt") or "tabela"
                self.out.append(f"[{html.escape(alt)}]")
            return
        if tag in self.VOID:
            return
        if tag == "a":
            self._anchor(a)
            target = self.link(a["href"]) if a.get("href") else None
            if target:
                self.out.append(f'<a href="{html.escape(target)}">')
                self.stack.append((tag, "</a>"))
            else:
                self.stack.append((tag, ""))
            return
        if tag == "span":
            cls = a.get("class", "")
            italic = "foreign" in cls or "gloss" in cls or "italic" in style
            bold = "bold" in style
            opening = ("<i>" if italic else "") + ("<b>" if bold else "")
            closing = ("</b>" if bold else "") + ("</i>" if italic else "")
            self._anchor(a)
            self.out.append(opening)
            self.stack.append((tag, closing))
            return
        if tag == "div":
            cls = a.get("class", "")
            self._anchor(a)
            if "field" in cls or "clearfix" in cls:  # moldura do site
                self.stack.append((tag, ""))
            else:
                self.out.append("<p>")
                self.stack.append((tag, "</p>"))
            return
        new = self.RENAME.get(tag)
        if new is None:  # tbody, font, tags inventadas (gl, pstyle...): fica só o conteúdo
            self.stack.append((tag, ""))
            return
        extra = ""
        if new in ("p", "blockquote", "li", "h3", "h4"):
            m = re.search(r"(?:padding|margin)-left:\s*(\d+)px", style)
            if m and int(m.group(1)):
                extra += f' style="margin-left:{m.group(1)}px"'
            m = re.search(r"text-align:\s*(center|right)", style)
            if m:
                extra += f' align="{m.group(1)}"'
        elif new == "td":
            for k in ("colspan", "rowspan"):
                if a.get(k, "").isdigit():
                    extra += f' {k}="{a[k]}"'
            m = re.search(r"text-align:\s*(center|right)", style) or re.match(r"(center|right)$", a.get("align", ""))
            if m:
                extra += f' align="{m.group(1)}"'
            if tag == "th":
                extra += ' style="font-weight:bold"'
        elif new == "table":
            extra = ' border="0" cellspacing="0" cellpadding="3"'
        elif new == "ol":
            for k in ("type", "start"):
                if a.get(k):
                    extra += f' {k}="{html.escape(a[k])}"'
        self.out.append(f"<{new}{extra}>")
        self._anchor(a)
        self.stack.append((tag, f"</{new}>"))

    def handle_startendtag(self, tag: str, attrs) -> None:
        self.handle_starttag(tag, attrs)
        if tag not in self.VOID and tag not in ("script", "style"):
            self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style"):
            self.skip = max(0, self.skip - 1)
            return
        if tag in self.VOID:
            return
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                while len(self.stack) > i:
                    self.out.append(self.stack.pop()[1])
                return

    def handle_data(self, data: str) -> None:
        if not self.skip:
            self.out.append(html.escape(data, quote=False))

    def result(self) -> str:
        while self.stack:
            self.out.append(self.stack.pop()[1])
        s = "".join(self.out)
        s = re.sub(r"<(b|i|u|sup|sub)>(\s*)</\1>", r"\2", s)
        # parágrafos vazios (só espaços, quebras e formatação, sem texto nem imagem)
        s = re.sub(r"<p[^>]*>(?:\s|\xa0|<br>|</?(?:b|i|u)>)*</p>", "", s)
        return s.strip()


def clean(fragment: str, link, images: set[str]) -> tuple[str, list[str]]:
    c = Cleaner(link, images)
    c.feed(fragment)
    c.close()
    return c.result(), c.missing_img


# ---------------------------------------------------------------------------
# Âncoras dos §§
# ---------------------------------------------------------------------------
def _at_block_start(s: str, pos: int) -> bool:
    """O número em pos abre um bloco (só tags e espaços entre o início do bloco e ele)?"""
    last = None
    for m in BLOCK_START_RE.finditer(s, 0, pos):
        last = m
    if last is None:
        return not TAG_RE.sub("", s[:pos]).strip()
    between = TAG_RE.sub("", s[last.end():pos])
    return not between.replace("\xa0", " ").strip()


def find_sec(s: str, n: int, start: int = 0) -> int | None:
    """Posição do número do § n em negrito no início de um bloco ("<b>40.</b>", "<b>41</b>.")."""
    for m in re.finditer(rf"<b>\s*(?:<[^>]+>\s*)*{n}\s*(?:\.|</b>\s*\.|</b>\s)", s[start:]):
        p = start + m.start()
        if _at_block_start(s, p):
            return p
    return None


def add_anchors(s: str, secs: list[int]) -> tuple[str, list[int]]:
    """Põe <a name="s<n>"></a> antes de cada § achado; devolve o html e os §§ não achados."""
    found: list[tuple[int, int]] = []
    missing = []
    pos = 0
    for n in secs:
        p = find_sec(s, n, pos)
        if p is None:
            missing.append(n)
            continue
        found.append((p, n))
        pos = p + 1
    for p, n in sorted(found, reverse=True):
        s = s[:p] + f'<a name="s{n}"></a>' + s[p:]
    return s, missing


BLOCK_TAG_RE = re.compile(r"</?(?:p|li|td|tr|table|h3|h4|blockquote|ol|ul)\b[^>]*>|<br>")


def plain(fragment: str) -> str:
    """Texto para a busca: tags de bloco viram quebra de linha; as de formatação somem sem deixar
    espaço ("(<i>absolūtus</i>, i.e." -> "(absolūtus, i.e.")."""
    t = html.unescape(TAG_RE.sub("", BLOCK_TAG_RE.sub("\n", fragment)))
    return re.sub(r"[ \t\xa0]+", " ", re.sub(r"\s*\n\s*", "\n", t)).strip()


# ---------------------------------------------------------------------------
# Sumário (menu do site)
# ---------------------------------------------------------------------------
class MenuParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.depth = 0
        self.href: str | None = None
        self.text = ""
        self.items: list[tuple[int, str, str]] = []  # (nível, título, href)

    def handle_starttag(self, tag, attrs) -> None:
        if tag == "ul":
            self.depth += 1
        elif tag == "a":
            self.href = dict(attrs).get("href") or ""
            self.text = ""

    def handle_endtag(self, tag) -> None:
        if tag == "ul":
            self.depth -= 1
        elif tag == "a" and self.href is not None:
            title = re.sub(r"\s+", " ", self.text).strip()
            if title:
                self.items.append((self.depth, title, self.href))
            self.href = None

    def handle_data(self, data) -> None:
        if self.href is not None:
            self.text += data


def menu_items(start_html: str) -> list[tuple[int, str, str]]:
    i = start_html.find('id="block-dcc-theme-dxpr-8-grammarlatinmenu"')
    if i < 0:
        raise SystemExit("não achei o menu da gramática na página inicial")
    j = start_html.find("<section", i + 10)
    p = MenuParser()
    p.feed(start_html[i:j if j > 0 else None])
    return p.items


def href_slug(href: str) -> str | None:
    u = urlsplit(href)
    if u.netloc not in ("", "dcc.dickinson.edu") or not u.path.startswith("/grammar/latin/"):
        return None
    slug = unquote(u.path[len("/grammar/latin/"):].strip("/"))
    return DUPLICATES.get(slug, slug) or None


# ---------------------------------------------------------------------------
def load_pages() -> dict[str, str]:
    out = {}
    for f in sorted(PAGES.glob("*.html.gz")):
        slug = slug_of(f.name)
        if slug in DUPLICATES:
            continue
        out[slug] = gzip.decompress(f.read_bytes()).decode("utf-8")
    return out


def page_secs(h: str) -> list[int]:
    m = SECS_RE.search(h)
    if not m:
        return []
    return sorted({int(x) for x in re.findall(r'field__item">\s*(\d+)\s*<', m.group(0))})


def body_of(h: str) -> str | None:
    m = MAIN_RE.search(h)
    if m:  # o trecho vai do fim da tag de abertura ao começo da tag seguinte ao texto
        frag = m.group(1)
        return frag[frag.find(">") + 1: frag.rfind("<")]
    i = h.find("<article")
    j = h.find("field--name-body", i)
    if i < 0 or j < 0:
        return None
    k = h.find("</article>", j)
    return h[h.find(">", j) + 1:k]


def book_order(pages: dict[str, str], menu: list[tuple[int, str, str]]) -> list[str]:
    """Ordem do livro: a corrente de links "próxima" a partir de START; depois o que sobrar,
    na ordem do menu; por fim as páginas extras."""
    order, seen = [], set()
    slug: str | None = START
    while slug and slug in pages and slug not in seen and slug not in EXTRA_PAGES:
        order.append(slug)
        seen.add(slug)
        m = NEXT_RE.search(pages[slug])
        slug = DUPLICATES.get(unquote(m.group(1)), unquote(m.group(1))) if m else None
    for _, _, href in menu:
        s = href_slug(href)
        if s and s in pages and s not in seen and s not in EXTRA_PAGES:
            order.append(s)
            seen.add(s)
    for s in sorted(pages):
        if s not in seen and s not in EXTRA_PAGES:
            order.append(s)
            seen.add(s)
    return order + [s for s in EXTRA_PAGES if s in pages]


SEC_LINK_RE = re.compile(r'<a href="g:([^"#]+)">((?:§\s*)?(?:<b>\s*)?(\d{1,3})(?!\d))')


def link_secs(s: str, secs_of: dict[str, set[int]]) -> str:
    """Link para uma página cujo texto começa por um § dela ("604.i", "§ 323.b") vai direto ao §."""
    def repl(m: re.Match) -> str:
        n = int(m.group(3))
        if n in secs_of.get(unquote(m.group(1)), ()):
            return f'<a href="g:{quote("§" + str(n), safe="")}">{m.group(2)}'
        return m.group(0)
    return SEC_LINK_RE.sub(repl, s)


IMG_TAG_RE = re.compile(r'<img src="gimg:([^"]+)"((?: (?:width|height)="\d+")*)>')
DEFAULT_IMG_WIDTH = 600  # largura de exibição das imagens que vêm sem largura no site
MAX_IMG_WIDTH = 700


def fix_img_sizes(s: str, widths: dict[str, int]) -> str:
    """Toda imagem com largura de exibição (as do site têm ~3000 px); anota a maior largura de
    cada imagem em widths. A altura só fica se veio com a largura (senão é proporcional)."""
    def repl(m: re.Match) -> str:
        name, attrs = m.group(1), m.group(2)
        w = re.search(r'width="(\d+)"', attrs)
        h = re.search(r'height="(\d+)"', attrs)
        width = int(w.group(1)) if w else DEFAULT_IMG_WIDTH
        if width > MAX_IMG_WIDTH:
            if h and w:
                h = None
            width = MAX_IMG_WIDTH
        widths[name] = max(widths.get(name, 0), width)
        size = f' width="{width}"' + (f' height="{h.group(1)}"' if h and w else "")
        return f'<img src="gimg:{name}"{size}>'
    return IMG_TAG_RE.sub(repl, s)


def shrink(path: Path, width: int) -> bytes:
    """A imagem no dobro da largura de exibição (telas de alta densidade), em JPEG; o original
    se ele já for menor."""
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt
    from PySide6.QtGui import QImage
    original = path.read_bytes()
    img = QImage()
    if not img.loadFromData(original):
        return original
    target = 2 * width
    if img.width() > target:
        img = img.scaledToWidth(target, Qt.SmoothTransformation)
    data = QByteArray()
    buf = QBuffer(data)
    buf.open(QIODevice.WriteOnly)
    img.save(buf, "JPG", 88)
    buf.close()
    out = bytes(data)
    return out if out and len(out) < len(original) else original


def build() -> None:
    check_disk()
    if not PAGES.exists():
        raise SystemExit("faltam as páginas: rode antes build/fetch_grammar.py paginas")
    pages = load_pages()
    images = {p.name for p in IMAGES.iterdir()} if IMAGES.exists() else set()
    menu = menu_items(pages[START])
    order = book_order(pages, menu)
    ids = {slug: i + 1 for i, slug in enumerate(order)}
    log(f"gramática: {len(order)} páginas, {len(images)} imagens, menu com {len(menu)} itens")

    def link(href: str) -> str | None:
        u = urlsplit(href)
        if not u.scheme and not u.netloc and not u.path:
            return f"#{u.fragment}" if u.fragment else None  # nota de rodapé na mesma página
        if u.path.rstrip("/").endswith("/grammar/latin/category-search"):
            n = parse_qs(u.query).get("field_gl_section_number_value", [""])[0]
            m = re.match(r"\d+", n)
            return f"g:{quote('§' + m.group(0), safe='')}" if m else None
        slug = href_slug(href)
        if slug in ids:
            return "g:" + quote(slug + (f"#{u.fragment}" if u.fragment else ""), safe="")
        return None

    rows, sec_page, fts = [], {}, []
    unanchored, missing_imgs = [], []
    listed: dict[str, list[int]] = {s: page_secs(pages[s]) for s in order}
    cleaned: dict[str, str] = {}
    for slug in order:
        body = body_of(pages[slug])
        if body is None:
            raise SystemExit(f"página sem texto: {slug}")
        s, miss = clean(body, link, images)
        missing_imgs += miss
        cleaned[slug] = s
    # §§ que nenhuma página lista: procura no texto da página anterior a eles
    all_listed = {n for v in listed.values() for n in v}
    extra: dict[str, list[int]] = {}
    for n in range(1, MAX_SEC + 1):
        if n in all_listed:
            continue
        for slug in order:
            before = [x for x in listed[slug] if x < n]
            if before and n - max(before) <= 5 and find_sec(cleaned[slug], n) is not None:
                extra.setdefault(slug, []).append(n)
                break
    widths: dict[str, int] = {}
    secs_of = {slug: set(listed[slug]) | set(extra.get(slug, [])) for slug in order}
    for slug in order:
        cleaned[slug] = link_secs(cleaned[slug], secs_of)
    for slug in order:
        h = pages[slug]
        title = EXTRA_PAGES.get(slug) or html.unescape(TITLE_RE.search(h).group(1).split("|")[0]).strip()
        title = re.sub(r"\s+", " ", title)
        secs = sorted(set(listed[slug] + extra.get(slug, [])))
        s, missing = add_anchors(cleaned[slug], secs)
        s = fix_img_sizes(s, widths)
        unanchored += [(slug, n) for n in missing]
        pid = ids[slug]
        for n in secs:
            sec_page.setdefault(n, pid)
        rows.append((pid, slug, title, ",".join(map(str, secs)), s))
        # busca
        if slug == "index":
            for line in re.split(r"</p>|<br>", s):
                t = plain(line)
                if len(t) > 2 and re.search(r"\d", t):
                    fts.append((title, t, None, pid, "i"))
        elif slug == "glossary":
            for line in re.split(r"</p>", s):
                t = plain(line)
                if len(t) > 2:
                    fts.append((title, t, None, pid, "g"))
        elif slug in EXTRA_PAGES:
            continue
        else:
            cuts = [(m.start(), int(m.group(1))) for m in ANCHOR_RE.finditer(s)]
            first = secs[0] if secs else None
            bounds = [(0, first)] + cuts if not cuts or cuts[0][0] > 0 else cuts
            for k, (p, n) in enumerate(bounds):
                end = bounds[k + 1][0] if k + 1 < len(bounds) else len(s)
                t = plain(s[p:end])
                if t:
                    fts.append((title, t, n, pid, "s"))

    # sumário: os itens do menu que levam a uma página (fora links externos, como os vídeos);
    # glossário, índice e créditos uma vez só, no fim
    toc = []
    for level, title, href in menu:
        slug = href_slug(href)
        if slug in ids and slug not in EXTRA_PAGES:
            toc.append((len(toc), level, title, ids[slug]))
    for slug in EXTRA_PAGES:
        if slug in ids:
            toc.append((len(toc), 1, EXTRA_PAGES[slug], ids[slug]))

    db = sqlite3.connect(DB_PATH)
    db.executescript(
        """
        DROP TABLE IF EXISTS grammar_pages; DROP TABLE IF EXISTS grammar_secs;
        DROP TABLE IF EXISTS grammar_toc; DROP TABLE IF EXISTS grammar_img;
        DROP TABLE IF EXISTS grammar_fts;
        CREATE TABLE grammar_pages(id INTEGER PRIMARY KEY, slug TEXT UNIQUE NOT NULL, title TEXT NOT NULL,
                                   secs TEXT NOT NULL, html TEXT NOT NULL);
        CREATE TABLE grammar_secs(sec INTEGER PRIMARY KEY, page INTEGER NOT NULL);
        CREATE TABLE grammar_toc(ord INTEGER PRIMARY KEY, level INTEGER NOT NULL, title TEXT NOT NULL,
                                 page INTEGER);
        CREATE TABLE grammar_img(name TEXT PRIMARY KEY, data BLOB NOT NULL) WITHOUT ROWID;
        CREATE VIRTUAL TABLE grammar_fts USING fts5(title, body, sec UNINDEXED, page UNINDEXED,
                                                    kind UNINDEXED,
                                                    tokenize='unicode61 remove_diacritics 2');
        """
    )
    db.executemany("INSERT INTO grammar_pages VALUES (?,?,?,?,?)", rows)
    db.executemany("INSERT INTO grammar_secs VALUES (?,?)", sorted(sec_page.items()))
    db.executemany("INSERT INTO grammar_toc VALUES (?,?,?,?)", toc)
    used = sorted({m for r in rows for m in re.findall(r'src="gimg:([^"]+)"', r[4])})
    img_rows = [(n, shrink(IMAGES / n, widths[n])) for n in used]
    db.executemany("INSERT INTO grammar_img VALUES (?,?)", img_rows)
    log(f"imagens reduzidas: {sum(len(d) for _, d in img_rows) / 2**20:.1f} MB no banco")
    db.executemany("INSERT INTO grammar_fts(title, body, sec, page, kind) VALUES (?,?,?,?,?)", fts)
    db.commit()
    db.close()

    kinds = {k: sum(1 for r in fts if r[4] == k) for k in "sgi"}
    gaps = [n for n in range(1, MAX_SEC + 1) if n not in sec_page]
    log(f"páginas: {len(rows)}; §§ com página: {len(sec_page)}; §§ sem página: {gaps}")
    log(f"§§ listados mas sem âncora no texto ({len(unanchored)}): {unanchored[:30]}")
    log(f"§§ achados só no texto: {extra}")
    log(f"busca: {kinds['s']} trechos de §, {kinds['g']} do glossário, {kinds['i']} linhas do índice")
    log(f"imagens: {len(used)} usadas; faltando no cache: {len(missing_imgs)} {missing_imgs[:5]}")
    log(f"sumário: {len(toc)} itens")


if __name__ == "__main__":
    build()
