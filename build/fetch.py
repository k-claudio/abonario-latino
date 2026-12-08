"""Baixa as fontes do Abonário Latino para cache/ (uma única vez).

Uso:  python build/fetch.py kaikki|lexica|corpus
  kaikki  formas, etiquetas e definições do Wiktionary (kaikki.org), gravadas já compactadas
  lexica  Lewis & Short e Faria (gravados compactados), 2 arquivos do Collatinus e a parte
          latina do Wikcionário (pt), tirada do cache do Abonário, que só é lido
  corpus  lascivaroma (.zip, lido depois sem extrair) e Wikisource latina (.bz2)
"""
from __future__ import annotations

import gzip
import json
import sys

from common import ABONARIO_CACHE, CACHE, download, download_gz, log

# O kaikki marcou este arquivo como obsoleto ("será removido"); por isso é baixado primeiro.
KAIKKI = ("kaikki_la.jsonl.gz",
          "https://kaikki.org/dictionary/Latin/kaikki.org-dictionary-Latin.jsonl")

LEXICA = {
    "ls.xml.gz": "https://raw.githubusercontent.com/PerseusDL/lexica/master/"
                 "CTS_XML_TEI/perseus/pdllex/lat/ls/lat.ls.perseus-eng2.xml",
    # Faria (1962): a transcrição fiel, verbete por verbete (OCR por IA, sem revisão humana).
    # A versão reescrita/resumida (normalized_results_v2.json) não é usada.
    "faria_chunks.json.gz": "https://raw.githubusercontent.com/Fabio3rs/Dicionarios-Latim/main/"
                            "resultados/chunks_faria.json",
}

# Collatinus (GPL-3.0): assimilação de prefixos e contrações; poucos bytes cada.
COLLATINUS = {
    "collatinus_assimilations.la": "https://raw.githubusercontent.com/biblissima/collatinus/"
                                   "master/bin/data/assimilations.la",
    "collatinus_contractions.la": "https://raw.githubusercontent.com/biblissima/collatinus/"
                                  "master/bin/data/contractions.la",
}

CORPUS = {
    "lascivaroma.zip": "https://codeload.github.com/lascivaroma/latin-lemmatized-texts/zip/refs/heads/main",
    "lawikisource.xml.bz2": "https://dumps.wikimedia.org/lawikisource/latest/"
                            "lawikisource-latest-pages-articles.xml.bz2",
}


def fetch_kaikki() -> None:
    name, url = KAIKKI
    log(f"baixando {name} (kaikki.org, ~1,2 GB, gravado compactado) ...")
    dest = download_gz(url, CACHE / name)
    n = 0
    langs: dict[str, int] = {}
    with gzip.open(dest, "rt", encoding="utf-8") as f:
        for line in f:
            n += 1
            if n <= 1000:  # amostra: confere que são verbetes de latim
                code = json.loads(line).get("lang_code", "?")
                langs[code] = langs.get(code, 0) + 1
    log(f"kaikki OK: {n} verbetes; línguas na amostra: {langs}")


def extract_wikt_pt() -> None:
    """Grava em cache/ só os verbetes latinos do Wikcionário (pt) já baixado pelo Abonário."""
    src = ABONARIO_CACHE / "wikt_pt.jsonl.gz"
    dest = CACHE / "wikt_pt_la.jsonl.gz"
    if dest.exists():
        return
    part = dest.with_suffix(".part")
    n = 0
    with gzip.open(src, "rt", encoding="utf-8") as fin, \
            gzip.open(part, "wt", encoding="utf-8") as fout:
        for line in fin:
            if '"la"' in line and json.loads(line).get("lang_code") == "la":
                fout.write(line)
                n += 1
    part.replace(dest)
    log(f"Wikcionário (pt): {n} verbetes latinos")


def fetch_lexica() -> None:
    for name, url in LEXICA.items():
        log(f"baixando {name} ...")
        download_gz(url, CACHE / name)
    for name, url in COLLATINUS.items():
        log(f"baixando {name} ...")
        download(url, CACHE / name)
    extract_wikt_pt()
    log("léxicos OK")


def fetch_corpus() -> None:
    for name, url in CORPUS.items():
        log(f"baixando {name} ...")
        download(url, CACHE / name)
    log("corpus OK")


if __name__ == "__main__":
    steps = {"kaikki": fetch_kaikki, "lexica": fetch_lexica, "corpus": fetch_corpus}
    what = sys.argv[1] if len(sys.argv) > 1 else ""
    if what not in steps:
        raise SystemExit(__doc__)
    steps[what]()
