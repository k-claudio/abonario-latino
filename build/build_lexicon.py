"""Léxico latino: forma -> lema, a partir do kaikki (Wiktionary em inglês), com as regras do
Collatinus e os esqueletos de grafia.

Uso:  python build/build_lexicon.py                    constrói as tabelas abaixo
      python build/build_lexicon.py --smoke w1 w2 ...  mostra a análise de algumas palavras

Lê cache/kaikki_la.jsonl.gz e os 2 arquivos do Collatinus, e refaz estas tabelas em
data/abonario_latino.db (as outras tabelas do banco ficam como estão):

* lemmas(id, word, disp, pos, head, cls, base, rel, rank)
  Um lema por verbete do Wiktionary com tabela de flexão ou acepção própria. word: chave de
  busca (dobrada); disp: forma de citação com mácrons; head: cabeçalho em inglês, traduzido
  na hora de mostrar (morph_la.parse_head); cls: etiquetas da tabela (conjugation-1
  deponent...); base e rel: palavra de origem e relação com ela (amātus -> amō, "perf part
  pass"; melior -> bonus, "comp"; coelum -> caelum, "var"); rank: ordem provisória entre
  homógrafos (nº de acepções, depois tamanho do verbete), até a etapa B pôr a frequência no
  corpus. Rank 0 = lema
  sem verbete, criado porque um verbete de forma aponta para ele.
* forms(form, lid, disp, tags, src)
  Forma dobrada -> lema, com a forma com mácrons e as etiquetas (códigos do morph_la;
  leituras separadas por "|"). src soma bits: 1 tabela do lema; 2 verbete de forma
  (form-of), só o que a tabela não tem; 4 forma de citação; 8 forma do cabeçalho que não
  aparece em nenhum outro lugar.
* alt(old, modern, tags): grafia variante -> grafia-padrão, dobradas (michi -> mihi, "tard").
* lexicon_known(word, lemmas): forma de uma palavra só -> chaves dos lemas (lemma_key), do
  maior verbete para o menor. É o léxico do Normalizer (só para a construção).
* spelling_rules(kind, a, b): regras do Collatinus (GPL-3.0), dobradas; kind "assim"
  (assimilação de prefixo) ou "contr" (contração).
* skeletons(key, form): "1" + esqueleto da 1ª camada, ou "2" + o da 2ª -> forma conhecida,
  só quando o esqueleto difere da forma. Com ela o programa acha grafias variantes
  digitadas (celum -> caelum).

Ficam de fora: prefixos e sufixos (-que, ad-), que não são formas soltas; reconstruções do
latim vulgar; formas com etiquetas de reconstrução, em IPA ou com letras fora de a-z.
"""
from __future__ import annotations

import collections
import functools
import gzip
import itertools
import json
import re
import sqlite3
import sys
import time
import unicodedata

from common import CACHE, DATA, DB_PATH, check_disk, log
from app.core.morph_la import (CASES, GENDERS, LABELS, NUMBERS, ODD_TAGS, PERSONS,
                               codes_from_en, norm_codes)
from app.core.textnorm import (Normalizer, Rules, lemma_key, normalize_token, parse_rules,
                               skel1, skel2)

KAIKKI = CACHE / "kaikki_la.jsonl.gz"
ASSIM = CACHE / "collatinus_assimilations.la"
CONTR = CACHE / "collatinus_contractions.la"

SRC_TABLE, SRC_FORMOF, SRC_CITE, SRC_HEAD = 1, 2, 4, 8
TABLE_SOURCES = {"declension", "conjugation", "inflection"}
PSEUDO_TAGS = {"table-tags", "inflection-template", "class"}
# Formas do cabeçalho que não viram forma do lema: a citação, as variantes (vão para alt) e
# o advérbio derivado (bene, no cabeçalho de bonus), que é outro lema.
HEAD_SKIP_TAGS = {"canonical", "alternative", "adverb", "romanization"}
VALID = re.compile(r"[a-z]+(?: [a-z]+)*")
JUNK = "*†‡?!¹²³⁴⁵⁶⁷⁸⁹⁰"  # notas e marcas de dúvida coladas à forma
LABEL_SET = frozenset(LABELS)
# Grupos de códigos que, juntos numa leitura, são alternativas ("gen dat s" = gen s ou dat s).
GROUPS = (frozenset(CASES), frozenset(GENDERS), frozenset(PERSONS), frozenset(NUMBERS),
          frozenset(("ind", "sub", "imp")))

SCHEMA = """
PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF;
DROP TABLE IF EXISTS lemmas; DROP TABLE IF EXISTS forms; DROP TABLE IF EXISTS alt;
DROP TABLE IF EXISTS lexicon_known; DROP TABLE IF EXISTS spelling_rules;
DROP TABLE IF EXISTS skeletons;
CREATE TABLE lemmas(id INTEGER PRIMARY KEY, word TEXT NOT NULL, disp TEXT NOT NULL,
                    pos TEXT NOT NULL, head TEXT, cls TEXT, base TEXT, rel TEXT,
                    rank INTEGER NOT NULL);
CREATE TABLE forms(form TEXT NOT NULL, lid INTEGER NOT NULL, disp TEXT NOT NULL, tags TEXT,
                   src INTEGER NOT NULL, PRIMARY KEY(form, lid, disp)) WITHOUT ROWID;
CREATE TABLE alt(old TEXT NOT NULL, modern TEXT NOT NULL, tags TEXT,
                 PRIMARY KEY(old, modern)) WITHOUT ROWID;
CREATE TABLE lexicon_known(word TEXT PRIMARY KEY, lemmas TEXT NOT NULL) WITHOUT ROWID;
CREATE TABLE spelling_rules(kind TEXT NOT NULL, a TEXT NOT NULL, b TEXT NOT NULL);
CREATE TABLE skeletons(key TEXT NOT NULL, form TEXT NOT NULL,
                       PRIMARY KEY(key, form)) WITHOUT ROWID;
CREATE TEMP TABLE raw(form TEXT, lid INTEGER, disp TEXT, codes TEXT, src INTEGER);
CREATE TEMP TABLE pend(form TEXT, disp TEXT, target TEXT, pos TEXT, tags TEXT);
CREATE TEMP TABLE heads(form TEXT, lid INTEGER, disp TEXT, tags TEXT);
"""


# ---------------------------------------------------------------------------
# Utilidades
# ---------------------------------------------------------------------------
def nfc(s: str) -> str:
    return unicodedata.normalize("NFC", s).strip()


def clean_form(text: str) -> tuple[str, str] | None:
    """(forma dobrada, forma com mácrons) de um texto do kaikki, ou None se não for forma
    latina (IPA, letras gregas, siglas com ponto, lixo de tabela)."""
    disp = nfc(text).strip(JUNK).strip()
    f = normalize_token(disp)
    return (f, disp) if f and VALID.fullmatch(f) else None


def label_codes(tags) -> set[str]:
    """Só os rótulos de uso (arc, tard, med...) de uma lista de etiquetas em inglês."""
    return set(codes_from_en(tags or ()).split()) & LABEL_SET


@functools.lru_cache(maxsize=None)
def atoms(codes: str) -> frozenset[frozenset[str]]:
    """Leituras atômicas de um campo de etiquetas, sem os rótulos de uso:
    "nom abl voc f s" -> {nom f s, abl f s, voc f s}."""
    out = set()
    for reading in codes.split("|"):
        cs = set(reading.split()) - LABEL_SET
        if "sigm" in cs:  # a tabela grava faxō, tāxis sem modo; o verbete de forma, com
            cs -= {"ind", "sub"}
        rest = frozenset(cs.difference(*GROUPS))
        for combo in itertools.product(*(sorted(cs & g) or [""] for g in GROUPS)):
            out.add(rest | {c for c in combo if c})
    return frozenset(out)


def covered(codes: str, existing: list[str]) -> bool:
    """A leitura `codes` já está nas etiquetas `existing` da mesma forma e do mesmo lema?
    Uma leitura mais genérica conta como coberta: "dat abl" (sem número) está em
    "dat s|abl s"; "gen s" (sem gênero) está em "gen f s". O gênero também não conta quando a
    tabela não o tem (substantivos): "dat m s" de liber está em "dat s"."""
    if not existing:
        return False
    if not codes:
        return True
    have: set = set()
    for c in existing:
        have |= atoms(c or "")
    genders = GROUPS[1]
    return all(any((a if h & genders else a - genders) <= h for h in have)
               for a in atoms(codes))


def nominal_codes(codes: str) -> str:
    """Tira "part" das leituras com caso: "voc m s part" de minūtus é só "voc m s", como na
    tabela do particípio."""
    cs = codes.split()
    return " ".join(c for c in cs if c != "part") if GROUPS[0].intersection(cs) else codes


_SKIP_WORDS = {"m", "f", "n", "c", "pl", "sg", "and", "or"}  # gênero e ligações


def target_names(target: str) -> list[str]:
    """Nomes de lema dentro do alvo de um verbete de forma: "ālus and ālum" -> ālus, ālum;
    "pār m or f" -> pār; "and lacte" -> lacte; "amō" -> amō."""
    names = [target]
    for part in re.split(r" (?:and|or) |, ", target):
        words = [w for w in part.split() if w not in _SKIP_WORDS]
        if words:
            names.append(" ".join(words))
    return list(dict.fromkeys(names))


def head_text(e: dict) -> str:
    ht = e.get("head_templates") or []
    return nfc(ht[0].get("expansion") or "") if ht else ""


def citation(e: dict) -> tuple[str, str] | None:
    """Forma de citação: a "canonical" do kaikki (que só existe quando difere do título da
    página, como amō de amo) ou o próprio título (rosa, ad hoc)."""
    for f in e.get("forms") or ():
        if "canonical" in (f.get("tags") or ()):
            c = clean_form(f.get("form") or "")
            if c:
                return c
            break
    return clean_form(e.get("word") or "")


def own_sense(s: dict) -> bool:
    """Acepção própria: tem definição e não é só "forma de" nem "variante de"."""
    return (bool(s.get("glosses")) and not s.get("form_of") and not s.get("alt_of")
            and not {"form-of", "alt-of"} & set(s.get("tags") or ()))


def read_rules(path) -> list[tuple[str, str]]:
    return parse_rules(path.read_text(encoding="utf-8")) if path.exists() else []


# ---------------------------------------------------------------------------
# Construção
# ---------------------------------------------------------------------------
class Lexicon:
    def __init__(self, db: sqlite3.Connection) -> None:
        self.db = db
        self.st: collections.Counter = collections.Counter()
        self.examples: dict[str, list[str]] = collections.defaultdict(list)
        self.bad_chars: collections.Counter = collections.Counter()
        self.lemmas: list[tuple] = []
        self.by_disp: dict[str, list[int]] = collections.defaultdict(list)
        self.by_word: dict[str, list[int]] = collections.defaultdict(list)
        self.pos_of: dict[int, str] = {}
        self.rank_of: dict[int, int] = {}
        self.dep: set[int] = set()
        self.alts: dict[tuple[str, str], set[str]] = collections.defaultdict(set)
        self.raw: list[tuple] = []
        self.pend: list[tuple] = []
        self.heads: list[tuple] = []

    def example(self, kind: str, text: str, limit: int = 12) -> None:
        if len(self.examples[kind]) < limit:
            self.examples[kind].append(text)

    def flush(self) -> None:
        self.db.executemany("INSERT INTO raw VALUES (?,?,?,?,?)", self.raw)
        self.db.executemany("INSERT INTO pend VALUES (?,?,?,?,?)", self.pend)
        self.db.executemany("INSERT INTO heads VALUES (?,?,?,?)", self.heads)
        self.raw.clear()
        self.pend.clear()
        self.heads.clear()

    def new_lemma(self, word: str, disp: str, pos: str, head, cls, base, rel, rank: int) -> int:
        lid = len(self.lemmas) + 1
        self.lemmas.append((lid, word, disp, pos, head, cls, base, rel, rank))
        self.by_disp[disp].append(lid)
        self.by_word[word].append(lid)
        self.pos_of[lid] = pos
        self.rank_of[lid] = rank
        return lid

    # -- 1ª passada: verbetes ------------------------------------------------------------
    def read_entry(self, e: dict, size: int) -> None:
        st = self.st
        st["verbetes lidos"] += 1
        word = e.get("word") or ""
        if word.startswith("-") or word.endswith("-"):
            st["prefixos e sufixos (fora)"] += 1
            return
        senses = e.get("senses") or []
        if any("reconstruction" in (s.get("tags") or ()) for s in senses):
            st["reconstruções (fora)"] += 1
            return
        cit = citation(e)
        if cit is None:
            st["verbetes sem forma latina válida (fora)"] += 1
            self.example("verbete fora", word)
            return
        cf, cdisp = cit
        pos = e.get("pos") or ""
        forms = e.get("forms") or []
        for s in senses:  # grafias variantes: michi -> mihi
            for a in s.get("alt_of") or ():
                t = clean_form(a.get("word") or "")
                if t and t[0] != cf:
                    self.alts[(cf, t[0])] |= label_codes(s.get("tags"))
        table = [f for f in forms if f.get("source") in TABLE_SOURCES
                 and not PSEUDO_TAGS.intersection(f.get("tags") or ())]
        if table or any(own_sense(s) for s in senses):
            self.read_lemma(e, size, cf, cdisp, pos, senses, forms, table)
            return
        st["verbetes de forma"] += 1
        for s in senses:
            tags = " ".join(s.get("tags") or ())
            for t in s.get("form_of") or ():
                target = nfc(t.get("word") or "")
                if target:
                    self.pend.append((cf, cdisp, target, pos, tags))
                    st["acepções de forma"] += 1

    def read_lemma(self, e: dict, size: int, cf: str, cdisp: str, pos: str,
                   senses: list, forms: list, table: list) -> None:
        st = self.st
        st["lemas"] += 1
        cls = " ".join(f.get("form") or "" for f in forms if "table-tags" in (f.get("tags") or ()))
        cls = "" if cls == "no-table-tags" else cls
        deponent = "deponent" in cls.split()
        base = rel = ""
        for s in senses:  # palavra de origem: amātus -> amō, melior -> bonus, coelum -> caelum
            if s.get("form_of"):
                base = nfc(s["form_of"][0].get("word") or "")
                rel = codes_from_en(s.get("tags") or ())
                break
            if s.get("alt_of"):
                base = nfc(s["alt_of"][0].get("word") or "")
                rel = " ".join(["var", *sorted(label_codes(s.get("tags")))])
                break
        if base and normalize_token(base) == cf:
            base = rel = ""
        # ordem provisória: nº de acepções próprias e, no empate, tamanho do verbete (sum antes
        # de edō, cuja tabela é maior); a etapa B troca pela frequência no corpus
        rank = sum(map(own_sense, senses)) * 10_000_000 + min(size, 9_999_999)
        lid = self.new_lemma(cf, cdisp, pos, head_text(e) or None, cls or None, base or None,
                             rel or None, rank)
        if deponent:
            self.dep.add(lid)
        have = set()
        for f in table:
            text = f.get("form") or ""
            tags = f.get("tags") or []
            if text.strip() in ("", "-", "—") or " + " in text:
                st["linhas de descrição ou vazias (fora)"] += 1
                continue
            if ODD_TAGS.intersection(tags):
                st["formas de reconstrução (fora)"] += 1
                continue
            c = clean_form(text)
            if c is None:
                st["formas inválidas (fora)"] += 1
                self.example("forma inválida", f"{text} ({e.get('word')})")
                self.bad_chars.update(ch for ch in normalize_token(text)
                                      if not ("a" <= ch <= "z" or ch == " "))
                continue
            self.raw.append((c[0], lid, c[1], codes_from_en(tags, deponent), SRC_TABLE))
            have.add(c[0])
            st["formas de tabela"] += 1
        if cf not in have:
            self.raw.append((cf, lid, cdisp, "", SRC_CITE))
            have.add(cf)
        for f in forms:  # formas do cabeçalho
            if f.get("source") in TABLE_SOURCES:
                continue
            tags = f.get("tags") or []
            c = clean_form(f.get("form") or "")
            if c is None or c[0] == cf:
                continue
            if "alternative" in tags:
                self.alts[(c[0], cf)] |= label_codes(tags)
            elif (not HEAD_SKIP_TAGS.intersection(tags) and not ODD_TAGS.intersection(tags)
                  and c[0] not in have and " " not in c[0]):
                self.heads.append((c[0], lid, c[1], codes_from_en(tags, deponent)))

    # -- 2ª passada: verbetes de forma -> lemas ------------------------------------------
    def find_lemmas(self, target: str, pos: str) -> list[int]:
        """Lemas do alvo de um verbete de forma, de preferência da mesma classe."""
        for name in target_names(target):
            cands = self.by_disp.get(name) or self.by_word.get(normalize_token(name))
            if cands:
                return [l for l in cands if self.pos_of[l] == pos] or cands
        # alvo que é ele mesmo uma forma (abdicāre -> abdicō): o lema cuja tabela a tem
        t = clean_form(target)
        if t is None:
            return []
        lids = [r[0] for r in self.db.execute(
            "SELECT DISTINCT lid FROM raw WHERE form=? AND src=?", (t[0], SRC_TABLE))]
        return [l for l in lids if self.pos_of[l] == pos]

    def resolve_formof(self) -> None:
        db, st = self.db, self.st
        db.execute("CREATE INDEX temp.raw_fl ON raw(form, lid)")
        added: dict[tuple[str, int], list[str]] = collections.defaultdict(list)
        new: list[tuple] = []

        def existing(f: str, lid: int) -> list[str]:
            rows = [r[0] for r in db.execute("SELECT codes FROM raw WHERE form=? AND lid=?", (f, lid))]
            return rows + added.get((f, lid), [])

        cur = db.cursor()
        cur.execute("SELECT form, disp, target, pos, tags FROM pend")
        while batch := cur.fetchmany(50_000):
            for f, fdisp, target, pos, tags in batch:
                cands = self.find_lemmas(target, pos)
                if not cands:
                    names = target_names(target)
                    # só nomes de uma palavra ("to be born" não é lema latino)
                    t = next((c for c in map(clean_form, names[1:] + names[:1])
                              if c and " " not in c[0]), None)
                    if t is None:
                        st["acepções com alvo inválido (fora)"] += 1
                        continue
                    lid = self.new_lemma(t[0], t[1], pos, None, None, None, None, 0)
                    new.append((t[0], lid, t[1], "", SRC_CITE))
                    added[(t[0], lid)].append("")
                    cands = [lid]
                    st["lemas sem verbete (criados)"] += 1
                    self.example("lema criado", f"{t[1]} ({fdisp})")
                have = {l: existing(f, l) for l in cands}
                codes_of = {l: nominal_codes(codes_from_en(tags.split(), l in self.dep))
                            for l in cands}
                # homógrafos (mandō "confiar" e mandō "mastigar"): se um já tem a leitura,
                # ela não vai para nenhum outro
                if any(covered(codes_of[l], have[l]) for l in cands):
                    st["acepções de forma já nas tabelas"] += 1
                    continue
                for lid in [l for l in cands if have[l]] or cands:
                    codes = codes_of[lid]
                    # forma que a tabela já tem: só entra leitura com rótulo de uso (virum,
                    # genitivo plural poético); as sem rótulo são quase sempre leituras
                    # juntadas numa linha só pelo Wiktionary (alumnī "nom gen voc s p")
                    if have[lid] and not LABEL_SET.intersection(codes.split()):
                        st["leituras sem rótulo em formas de tabela (fora)"] += 1
                        continue
                    new.append((f, lid, fdisp, codes, SRC_FORMOF))
                    added[(f, lid)].append(codes)
                    if have[lid]:
                        st["leituras novas em formas de tabela"] += 1
                        self.example("leitura nova",
                                     f"{fdisp} = {codes} de {target} (tabela: {' | '.join(have[lid])})")
                    else:
                        st["formas novas (fora das tabelas)"] += 1
                        self.example("forma nova", f"{fdisp} = {codes} de {target}")
        db.executemany("INSERT INTO raw VALUES (?,?,?,?,?)", new)

    # -- 3ª passada: formas que só o cabeçalho traz ---------------------------------------
    def add_heads(self) -> None:
        db, st = self.db, self.st
        for f, lid, disp, codes in db.execute("SELECT form, lid, disp, tags FROM heads").fetchall():
            if not db.execute("SELECT 1 FROM raw WHERE form=? LIMIT 1", (f,)).fetchone():
                db.execute("INSERT INTO raw VALUES (?,?,?,?,?)", (f, lid, disp, codes, SRC_HEAD))
                st["formas só do cabeçalho"] += 1
                self.example("forma do cabeçalho", f"{disp} = {codes}")

    # -- gravação ------------------------------------------------------------------------
    def write(self) -> None:
        db = self.db
        db.executemany("INSERT INTO lemmas VALUES (?,?,?,?,?,?,?,?,?)", self.lemmas)

        def merged():
            cur = db.execute("SELECT form, lid, disp, codes, src FROM raw "
                             "ORDER BY form, lid, disp, rowid")
            for (f, lid, disp), grp in itertools.groupby(cur, key=lambda r: r[:3]):
                codes: list[str] = []
                src = 0
                for r in grp:
                    src |= r[4]
                    if r[3] and r[3] not in codes:
                        codes.append(r[3])
                yield f, lid, disp, "|".join(codes) or None, src

        db.executemany("INSERT INTO forms VALUES (?,?,?,?,?)", merged())
        db.execute("CREATE INDEX forms_by_lemma ON forms(lid)")
        db.execute("CREATE INDEX lemmas_by_word ON lemmas(word)")
        db.executemany("INSERT INTO alt VALUES (?,?,?)",
                       ((o, m, norm_codes(t) or None) for (o, m), t in sorted(self.alts.items())))
        key_of = {row[0]: lemma_key(row[2]) for row in self.lemmas}

        def known():
            cur = db.execute("SELECT form, lid FROM forms WHERE instr(form, ' ') = 0 ORDER BY form")
            for f, grp in itertools.groupby(cur, key=lambda r: r[0]):
                lids = sorted({lid for _, lid in grp}, key=lambda l: -self.rank_of[l])
                yield f, " ".join(dict.fromkeys(key_of[l] for l in lids))

        db.executemany("INSERT INTO lexicon_known VALUES (?,?)", known())

        def skeletons():
            for (f,) in db.execute("SELECT word FROM lexicon_known"):
                k1, k2 = skel1(f), skel2(f)
                if k1 != f:
                    yield "1" + k1, f
                if k2 != f:
                    yield "2" + k2, f

        db.executemany("INSERT OR IGNORE INTO skeletons VALUES (?,?)", skeletons())
        rules = [("assim", a, b) for a, b in read_rules(ASSIM)]
        rules += [("contr", a, b) for a, b in read_rules(CONTR)]
        if not rules:
            log("  AVISO: arquivos do Collatinus ausentes; spelling_rules fica vazia")
        db.executemany("INSERT INTO spelling_rules VALUES (?,?,?)", rules)
        db.commit()

    def report(self) -> None:
        for k, v in self.st.items():
            log(f"  {k}: {v}")
        for kind, ex in self.examples.items():
            log(f"  exemplos ({kind}): " + "; ".join(ex))
        if self.bad_chars:
            log("  caracteres das formas recusadas: "
                + " ".join(f"{c!r}:{n}" for c, n in self.bad_chars.most_common(25)))
        for t in ("lemmas", "forms", "alt", "lexicon_known", "spelling_rules", "skeletons"):
            log(f"  tabela {t}: {self.db.execute(f'SELECT count(*) FROM {t}').fetchone()[0]}")
        by_src = self.db.execute("SELECT src, count(*) FROM forms GROUP BY src").fetchall()
        log("  forms por origem (src): " + ", ".join(f"{s}={n}" for s, n in by_src))


def build() -> None:
    if not KAIKKI.exists():
        raise SystemExit(f"Falta {KAIKKI}; rode antes: python build/fetch.py kaikki")
    check_disk()
    t0 = time.perf_counter()
    DATA.mkdir(exist_ok=True)
    db = sqlite3.connect(DB_PATH)
    db.executescript(SCHEMA)
    lx = Lexicon(db)
    log(f"lendo {KAIKKI.name} ...")
    with gzip.open(KAIKKI, "rt", encoding="utf-8") as fh:
        for n, line in enumerate(fh, 1):
            lx.read_entry(json.loads(line), len(line))
            if len(lx.raw) > 200_000 or len(lx.pend) > 200_000:
                lx.flush()
            if n % 100_000 == 0:
                log(f"  {n} verbetes ({time.perf_counter() - t0:.0f} s)")
    lx.flush()
    log("ligando os verbetes de forma aos lemas ...")
    lx.resolve_formof()
    lx.add_heads()
    log("gravando as tabelas ...")
    lx.write()
    lx.report()
    db.close()
    log(f"pronto em {time.perf_counter() - t0:.0f} s")


# ---------------------------------------------------------------------------
# Leitura (construção do corpus, testes)
# ---------------------------------------------------------------------------
def load_rules(db: sqlite3.Connection) -> Rules:
    """Regras do Collatinus: da tabela spelling_rules ou, sem ela (banco de construção
    separado pelo finalize), dos arquivos do cache."""
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='spelling_rules'").fetchone():
        rows = db.execute("SELECT kind, a, b FROM spelling_rules").fetchall()
    else:
        rows = [("assim", a, b) for a, b in read_rules(ASSIM)]
        rows += [("contr", a, b) for a, b in read_rules(CONTR)]
    return Rules([(a, b) for k, a, b in rows if k == "assim"],
                 [(a, b) for k, a, b in rows if k == "contr"])


def load_normalizer(db: sqlite3.Connection) -> Normalizer:
    lex = {w: tuple(k.split()) for w, k in db.execute("SELECT word, lemmas FROM lexicon_known")}
    alt: dict[str, list[str]] = collections.defaultdict(list)
    for o, m in db.execute("SELECT old, modern FROM alt"):
        alt[o].append(m)
    return Normalizer(lex, alt, rules=load_rules(db))


SMOKE_Q = ("SELECT l.disp, l.pos, f.disp, f.tags, l.base, l.rel FROM forms f "
           "JOIN lemmas l ON l.id = f.lid WHERE f.form = ? ORDER BY l.rank DESC")


def smoke(words: list[str]) -> None:
    """Mostra, para cada palavra, os termos do Normalizer e as leituras do banco."""
    from app.core.morph_la import describe
    db = sqlite3.connect(DB_PATH)
    t = time.perf_counter()
    n = load_normalizer(db)
    log(f"Normalizer carregado em {time.perf_counter() - t:.0f} s")
    for w in words:
        f = normalize_token(w)
        terms = n.analyze(w)
        print(f"{w}: {' '.join(terms)}")
        for m, tags in db.execute("SELECT modern, tags FROM alt WHERE old=?", (f,)):
            print(f"    alt: {m} {tags or ''}")
        sk = [r[0] for r in db.execute("SELECT form FROM skeletons WHERE key IN (?, ?)",
                                       ("1" + skel1(f), "2" + skel2(f)))]
        if sk:
            print(f"    esqueletos no banco: {' '.join(sk[:8])}")
        for form in [x for x in terms if x[:1] not in ("0", "1")][:3]:
            for ld, pos, fd, tags, base, rel in db.execute(SMOKE_Q, (form,)):
                extra = f"  [{rel or 'de'} {base}]" if base else ""
                print(f"    {fd}: {ld} ({pos}){extra}: {'; '.join(describe(tags)) or '-'}")
    db.close()


if __name__ == "__main__":
    if sys.argv[1:2] == ["--smoke"]:
        smoke(sys.argv[2:])
    else:
        build()
