"""Baixa a gramática de Allen & Greenough do DCC (dcc.dickinson.edu, CC BY-SA) para cache/grammar/.

Uso:  python build/fetch_grammar.py paginas|imagens
  paginas  as páginas da gramática (~260), na ordem do sumário e seguindo os links "próxima";
           cada uma gravada compactada em cache/grammar/pages/<nome>.html.gz
  imagens  as imagens que aparecem no texto das páginas (tabelas de declinação e conjugação),
           em cache/grammar/img/

Um pedido por segundo (o robots.txt do site não pede intervalo; é cortesia). O que já foi
baixado não é pedido de novo, então o script pode ser interrompido e retomado.
"""
from __future__ import annotations

import gzip
import re
import sys
import time
from pathlib import Path
from urllib.parse import quote, unquote, urljoin

from common import CACHE, check_disk, fetch_bytes, log

SITE = "https://dcc.dickinson.edu"
START = SITE + "/grammar/latin/alphabet"
DIR = CACHE / "grammar"
PAGES = DIR / "pages"
IMAGES = DIR / "img"
DELAY = 1.0  # segundos entre pedidos

# páginas de busca do site (não são seções da gramática)
NOT_SECTIONS = {"text-search", "category-search"}
LINK_RE = re.compile(r'href="(?:https?://dcc\.dickinson\.edu)?/grammar/latin/([^"#?/]+)[^"]*"')
NEXT_RE = re.compile(r'field--name-field-gl-next-page[^>]*>\s*<a href="/grammar/latin/([^"#?/]+)"')
MAIN_RE = re.compile(r'id="node-grammar-latin-full-group-main"(.*?)id="node-grammar-latin-full-group-extras"',
                     re.S)
IMG_RE = re.compile(r'<img[^>]*\ssrc="([^"]+)"')

_last = 0.0


def get(url: str) -> bytes | None:
    """Pede url respeitando o intervalo de DELAY segundos entre pedidos."""
    global _last
    wait = _last + DELAY - time.monotonic()
    if wait > 0:
        time.sleep(wait)
    try:
        return fetch_bytes(url)
    finally:
        _last = time.monotonic()


def slug_file(slug: str) -> Path:
    return PAGES / f"{quote(unquote(slug), safe='-_.')}.html.gz"


def page_html(slug: str) -> str | None:
    f = slug_file(slug)
    if f.exists():
        return gzip.decompress(f.read_bytes()).decode("utf-8")
    data = get(f"{SITE}/grammar/latin/{quote(unquote(slug), safe='-_.')}")
    if data is None:
        return None
    check_disk()
    part = f.with_suffix(".part")
    part.write_bytes(gzip.compress(data, 9))
    part.replace(f)
    return data.decode("utf-8")


def fetch_pages() -> None:
    PAGES.mkdir(parents=True, exist_ok=True)
    start = page_html("alphabet")
    if start is None:
        raise SystemExit(f"não consegui abrir {START}")
    queue = list(dict.fromkeys(s for s in LINK_RE.findall(start) if s not in NOT_SECTIONS))
    log(f"sumário: {len(queue)} páginas")
    seen: set[str] = set()
    missing: list[str] = []
    i = 0
    while i < len(queue):
        slug = queue[i]
        i += 1
        key = unquote(slug)
        if key in seen:
            continue
        seen.add(key)
        html = page_html(slug)
        if html is None:
            missing.append(slug)
            log(f"  não encontrada: {slug}")
            continue
        nxt = NEXT_RE.search(html)
        if nxt and unquote(nxt.group(1)) not in seen and nxt.group(1) not in queue:
            queue.append(nxt.group(1))  # página fora do sumário, achada pelo link "próxima"
        if len(seen) % 25 == 0:
            log(f"  {len(seen)} páginas")
    n = sum(1 for _ in PAGES.glob("*.html.gz"))
    log(f"páginas OK: {n} gravadas em {PAGES}; não encontradas: {len(missing)} {missing[:10]}")


def fetch_images() -> None:
    IMAGES.mkdir(parents=True, exist_ok=True)
    srcs: list[str] = []
    for f in sorted(PAGES.glob("*.html.gz")):
        m = MAIN_RE.search(gzip.decompress(f.read_bytes()).decode("utf-8"))
        if m:
            srcs += IMG_RE.findall(m.group(1))
    srcs = list(dict.fromkeys(srcs))
    log(f"imagens no texto: {len(srcs)}")
    got = failed = 0
    for src in srcs:
        url = urljoin(SITE + "/", src)
        dest = IMAGES / quote(unquote(url.rsplit("/", 1)[1].split("?")[0]), safe="-_.")
        if dest.exists():
            continue
        data = get(quote(unquote(url), safe=":/?=&-_.~%"))
        if data is None:
            failed += 1
            log(f"  falhou: {src}")
            continue
        check_disk()
        dest.write_bytes(data)
        got += 1
    size = sum(p.stat().st_size for p in IMAGES.iterdir()) / 2**20
    log(f"imagens OK: {got} baixadas agora, {failed} falhas; pasta com {size:.1f} MB")


if __name__ == "__main__":
    steps = {"paginas": fetch_pages, "imagens": fetch_images}
    what = sys.argv[1] if len(sys.argv) > 1 else ""
    if what not in steps:
        raise SystemExit(__doc__)
    steps[what]()
