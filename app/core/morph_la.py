"""Morfologia latina: códigos das etiquetas, descrição em português, paradigmas e
cabeçalhos do Wiktionary traduzidos.

Formato das etiquetas (campo `forms.tags`), o mesmo do Abonário: códigos separados por
espaço; leituras alternativas separadas por "|". Ex. (rosae): "gen s|dat s|nom p|voc p".

O banco guarda o cabeçalho do Wiktionary em inglês, como veio; `parse_head` o traduz na
hora de mostrar.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

# ---------------------------------------------------------------------------
# Códigos
# ---------------------------------------------------------------------------
EN_TAGS = {
    # pessoa e número
    "first-person": "1", "second-person": "2", "third-person": "3",
    "singular": "s", "plural": "p",
    # caso
    "nominative": "nom", "genitive": "gen", "dative": "dat", "accusative": "acc",
    "ablative": "abl", "vocative": "voc", "locative": "loc",
    # gênero
    "masculine": "m", "feminine": "f", "neuter": "n",
    # tempo
    "present": "pres", "imperfect": "imperf", "future": "fut", "perfect": "perf",
    "pluperfect": "mqp", "aorist": "aor", "sigmatic": "sigm", "potential": "pot",
    # modo e formas nominais do verbo
    "indicative": "ind", "subjunctive": "sub", "imperative": "imp", "infinitive": "inf",
    "participle": "part", "gerund": "ger", "supine": "supin",
    # voz, grau e derivação
    "active": "act", "passive": "pass",
    "comparative": "comp", "superlative": "superl", "diminutive": "dim",
    "frequentative": "freq", "emphatic": "enf",
    # uso
    "Old-Latin": "arc", "archaic": "arc", "Late-Latin": "tard", "post-Classical": "posc",
    "Medieval-Latin": "med", "New-Latin": "neo", "Ecclesiastical": "ecl",
    "poetic": "poet", "rare": "raro", "uncommon": "raro", "syncope": "sinc",
    "contraction": "sinc", "nonstandard": "naop", "proscribed": "naop", "obsolete": "obs",
}

# Etiquetas das tabelas de reconstruções (latim vulgar, protorromance: excambiare,
# exferrare, formas em IPA): a construção descarta as formas que as têm. "Greek-type" não
# entra: marca variantes gregas legítimas (Polyphēmos).
ODD_TAGS = frozenset({"conditional", "conditional-ii", "oblique", "multiword-construction",
                      "preterite", "past", "reconstruction"})

PERSONS = ("1", "2", "3")
NUMBERS = ("s", "p")
CASES = ("nom", "gen", "dat", "acc", "abl", "voc", "loc")
GENDERS = ("m", "f", "n")
LABELS = ("arc", "tard", "posc", "med", "neo", "ecl", "poet", "raro", "sinc", "naop", "obs")

CODE_ORDER = [*CASES, *GENDERS, *PERSONS, *NUMBERS,
              "pres", "imperf", "fut", "perf", "mqp", "aor", "sigm", "pot",
              "ind", "sub", "imp", "inf", "part", "ger", "supin",
              "act", "pass", "comp", "superl", "dim", "freq", "enf", *LABELS]
_ORDER = {c: i for i, c in enumerate(CODE_ORDER)}


def norm_codes(codes) -> str:
    return " ".join(sorted(set(codes), key=lambda c: _ORDER.get(c, 99)))


def codes_from_en(tags, deponent: bool = False) -> str:
    """Etiquetas do kaikki -> códigos. Nos depoentes, "ativo" sai: a forma é passiva e o
    sentido é ativo, e o cabeçalho do verbete já diz que o verbo é depoente."""
    codes = {EN_TAGS[t] for t in tags if t in EN_TAGS}
    if deponent:
        codes.discard("act")
    return norm_codes(codes)


# ---------------------------------------------------------------------------
# Descrição em português
# ---------------------------------------------------------------------------
NUMBER_PT = {"s": "singular", "p": "plural"}
CASE_PT = {"nom": "nominativo", "gen": "genitivo", "dat": "dativo", "acc": "acusativo",
           "abl": "ablativo", "voc": "vocativo", "loc": "locativo"}
GENDER_PT = {"m": "masculino", "f": "feminino", "n": "neutro"}
TENSE_PT = {"pres": "presente", "imperf": "imperfeito", "fut": "futuro", "perf": "perfeito",
            "mqp": "mais-que-perfeito", "futp": "futuro perfeito"}
VOICE_PT = {"act": "ativo", "pass": "passivo"}
MOOD_PT = {"ind": "indicativo", "sub": "subjuntivo", "imp": "imperativo",
           "sigm": "formas sigmáticas (arcaicas)"}
LABEL_PT = {"arc": "arcaico", "tard": "latim tardio", "posc": "pós-clássico",
            "med": "latim medieval", "neo": "neolatim", "ecl": "eclesiástico",
            "poet": "poético", "raro": "raro", "sinc": "forma sincopada",
            "naop": "não padrão", "obs": "obsoleto"}
# Grau e derivação, na ordem em que aparecem na descrição.
DERIV_PT = (("comp", "comparativo"), ("superl", "superlativo"), ("dim", "diminutivo"),
            ("freq", "frequentativo"), ("enf", "enfático"))
# Classes gramaticais do kaikki (lemmas.pos e entries.pos).
POS_PT = {
    "verb": "verbo", "noun": "substantivo", "adj": "adjetivo", "adv": "advérbio",
    "prep": "preposição", "postp": "posposição", "conj": "conjunção", "pron": "pronome",
    "det": "determinante", "intj": "interjeição", "num": "numeral", "name": "nome próprio",
    "phrase": "locução", "proverb": "provérbio", "prefix": "prefixo", "suffix": "sufixo",
    "infix": "infixo", "interfix": "interfixo", "affix": "afixo", "particle": "partícula",
    "participle": "particípio", "abbrev": "abreviatura", "letter": "letra",
    "character": "caractere", "symbol": "símbolo", "contraction": "contração",
}


def _join(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " e " + items[-1]


def _append(lst: list[str], form: str) -> None:
    if form not in lst:
        lst.append(form)


def _voice(c: set[str]) -> str:
    return "act" if "act" in c else ("pass" if "pass" in c else "")


def tense_of(c: set[str]) -> str | None:
    if "fut" in c and "perf" in c:
        return "futp"
    for t in ("mqp", "perf", "imperf", "fut", "pres"):
        if t in c:
            return t
    return None


def finite_key(c: set[str]) -> tuple[str, str, str] | None:
    """(modo, voz, tempo) de uma forma pessoal, ou None. Modos: ind, sub, imp e sigm
    (futuro e aoristo sigmáticos, com tempo "fut" ou "aor"). Voz "" = depoente."""
    if "sigm" in c:
        return ("sigm", _voice(c), "aor" if "aor" in c else "fut")
    for mood in ("ind", "sub", "imp"):
        if mood in c:
            t = tense_of(c)
            return (mood, _voice(c), t) if t else None
    return None


def finite_label(mood: str, voice: str, tense: str) -> str:
    """'presente do indicativo ativo', 'imperativo futuro passivo', 'futuro sigmático ativo'."""
    if mood == "sigm":
        s = "aoristo sigmático" if tense == "aor" else "futuro sigmático"
    elif mood == "imp":
        s = f"imperativo {TENSE_PT[tense]}"
    else:
        s = f"{TENSE_PT[tense]} do {MOOD_PT[mood]}"
    return s + (f" {VOICE_PT[voice]}" if voice else "")


def _nonfinite_key(c: set[str]) -> tuple[str, str, bool, str]:
    """(inf|part, tempo, potencial, voz) de um infinitivo ou particípio."""
    return ("inf" if "inf" in c else "part", tense_of(c) or "", "pot" in c, _voice(c))


def nonfinite_label(key: tuple[str, str, bool, str]) -> str:
    kind, tense, pot, voice = key
    if kind == "part" and tense == "fut" and voice == "pass":
        return "gerundivo (particípio futuro passivo)"
    s = "infinitivo" if kind == "inf" else "particípio"
    if tense:
        s += " " + TENSE_PT[tense]
    if pot:
        s += " potencial"
    return s + (f" {VOICE_PT[voice]}" if voice else "")


def _render(key: tuple, merged: set[str]) -> str:
    kind, labels = key[0], key[-1]
    if kind == "V":
        _, label, nums, _ = key
        persons = [f"{p}ª" for p in PERSONS if p in merged]
        num = _join([NUMBER_PT[n] for n in nums]) if nums else ""
        if persons:
            head = f"{_join(persons)} pessoa" + (f" do {num}" if num else "")
        else:
            head = num
        text = f"{head} do {label}" if head else label
    elif kind == "X":
        text = key[1]
    elif kind == "C":
        cases = [CASE_PT[x] for x in CASES if x in merged]
        text = key[1] + (f" ({_join(cases)})" if cases else "")
    else:  # "N": casos, números e grau; os gêneros vêm em merged
        _, cases, nums, degree, _ = key
        genders = [] if set(merged) >= set(GENDERS) else [GENDER_PT[g] for g in GENDERS if g in merged]
        parts = []
        if cases:
            parts.append(_join([CASE_PT[x] for x in cases]))
        if genders:
            parts.append(_join(genders))
        if nums:
            parts.append(_join([NUMBER_PT[n] for n in nums]))
        if degree:
            parts.append(degree)
        text = " ".join(parts)
    if text and labels:
        text += f" ({', '.join(LABEL_PT[x] for x in labels)})"
    return text


def describe(tags: str | None) -> list[str]:
    """Descrições em português de cada leitura, juntando pessoas, casos e gêneros:
    "gen s|dat s|nom p|voc p" -> ["genitivo e dativo singular", "nominativo e vocativo plural"]."""
    if not tags:
        return []
    groups: dict[tuple, set[str]] = {}
    for alt in tags.split("|"):
        c = set(alt.split())
        if not c:
            continue
        labels = tuple(x for x in LABELS if x in c)
        nums = tuple(x for x in NUMBERS if x in c)
        fk = finite_key(c)
        if fk:
            key = ("V", finite_label(*fk), nums, labels)
            merged = {p for p in PERSONS if p in c}
        elif "inf" in c or "part" in c:
            key, merged = ("X", nonfinite_label(_nonfinite_key(c)), labels), set()
        elif "ger" in c or "supin" in c:
            key = ("C", "gerúndio" if "ger" in c else "supino", labels)
            merged = {x for x in CASES if x in c}
        else:
            genders = tuple(g for g in GENDERS if g in c)
            degree = " ".join(pt for code, pt in DERIV_PT if code in c)
            key = ("N", genders, nums, degree, labels)
            merged = {x for x in CASES if x in c}
        groups.setdefault(key, set()).update(merged)
    # Segunda fusão, nos nominais: mesmos casos e número, gêneros diferentes
    # (bonō: dativo e ablativo masculino e neutro singular).
    final: dict[tuple, set[str]] = {}
    for key, merged in groups.items():
        if key[0] == "N":
            _, genders, nums, degree, labels = key
            k2 = ("N", tuple(x for x in CASES if x in merged), nums, degree, labels)
            final.setdefault(k2, set()).update(genders)
        else:
            final[key] = merged
    out: list[str] = []
    for key, merged in final.items():
        text = _render(key, merged)
        if text and text not in out:
            out.append(text)
    generic = {"singular", "plural"}
    if any(d not in generic for d in out):
        out = [d for d in out if d not in generic]
    return out


# ---------------------------------------------------------------------------
# Paradigma verbal
# ---------------------------------------------------------------------------
PERSON_ROWS = [("1", "s", "ego"), ("2", "s", "tū"), ("3", "s", "is, ea, id"),
               ("1", "p", "nōs"), ("2", "p", "vōs"), ("3", "p", "eī, eae, ea")]

# Tempos de cada modo, na ordem das gramáticas.
FINITE_LAYOUT = [
    ("ind", ("pres", "imperf", "fut", "perf", "mqp", "futp")),
    ("sub", ("pres", "imperf", "perf", "mqp")),
    ("imp", ("pres", "fut")),
    ("sigm", ("fut", "aor")),
]

# Formas de sum nos tempos compostos (particípio perfeito + sum).
_SUM = {
    ("ind", "perf"): ("sum", "es", "est", "sumus", "estis", "sunt"),
    ("ind", "mqp"): ("eram", "erās", "erat", "erāmus", "erātis", "erant"),
    ("ind", "futp"): ("erō", "eris", "erit", "erimus", "eritis", "erunt"),
    ("sub", "perf"): ("sim", "sīs", "sit", "sīmus", "sītis", "sint"),
    ("sub", "mqp"): ("essem", "essēs", "esset", "essēmus", "essētis", "essent"),
}


def periphrastic(participle: str, mood: str, tense: str) -> dict[tuple[str, str], str]:
    """Tempo composto: ('amātus', 'ind', 'perf') -> {('1','s'): 'amātus sum', ...,
    ('3','p'): 'amātī sunt'}."""
    aux = _SUM.get((mood, tense))
    if not aux:
        return {}
    plural = participle[:-2] + "ī" if participle.endswith("us") else participle
    return {(p, n): f"{participle if n == 's' else plural} {a}"
            for (p, n, _), a in zip(PERSON_ROWS, aux)}


def verb_paradigm(rows: list[tuple[str, str]]) -> dict:
    """rows: (forma com mácrons, códigos). Devolve:

    * 'pessoais': {(modo, voz, tempo): {(pessoa, número): [formas]}};
    * 'nominais': [(rótulo, [formas])] dos infinitivos e particípios, na ordem da gramática;
    * 'gerundio' e 'supino': {caso: [formas]};
    * 'compostos': as chaves de 'pessoais' montadas com o particípio + sum.
    """
    pessoais: dict[tuple[str, str, str], dict[tuple[str, str], list[str]]] = {}
    nominais: dict[tuple[str, str, bool, str], list[str]] = {}
    gerundio: dict[str, list[str]] = {}
    supino: dict[str, list[str]] = {}
    for form, tags in rows:
        if not tags or not form or form == "-" or " + " in form:  # " + ": descrição, não forma
            continue
        for alt in tags.split("|"):
            c = set(alt.split())
            fk = finite_key(c)
            if fk:
                pn = [(p, n) for p in PERSONS for n in NUMBERS if p in c and n in c]
                if pn:
                    cells = pessoais.setdefault(fk, {})
                    for k in pn:
                        _append(cells.setdefault(k, []), form)
            elif "inf" in c or "part" in c:
                _append(nominais.setdefault(_nonfinite_key(c), []), form)
            elif "ger" in c or "supin" in c:
                target = gerundio if "ger" in c else supino
                for x in CASES:
                    if x in c:
                        _append(target.setdefault(x, []), form)
    # Tempos compostos: onde o tempo do perfeito falta numa voz que o verbo tem, monta-se
    # com o particípio perfeito dessa voz (amātus sum; nos depoentes, locūtus sum).
    compostos: set[tuple[str, str, str]] = set()
    for voice in {v for (_, v, _) in pessoais}:
        part = nominais.get(("part", "perf", False, voice))
        if not part:
            continue
        for mood, tense in _SUM:
            key = (mood, voice, tense)
            if key not in pessoais:
                pessoais[key] = {pn: [f] for pn, f in periphrastic(part[0], mood, tense).items()}
                compostos.add(key)
    order_kind = {"inf": 0, "part": 1}
    order_tense = {"pres": 0, "perf": 1, "fut": 2, "futp": 3, "": 4}
    order_voice = {"act": 0, "": 0, "pass": 1}
    keys = sorted(nominais, key=lambda k: (order_kind[k[0]], order_tense[k[1]], k[2], order_voice[k[3]]))
    return {
        "pessoais": pessoais,
        "nominais": [(nonfinite_label(k), nominais[k]) for k in keys],
        "gerundio": gerundio,
        "supino": supino,
        "compostos": compostos,
    }


# ---------------------------------------------------------------------------
# Paradigma nominal (substantivos, adjetivos, pronomes, numerais e particípios)
# ---------------------------------------------------------------------------
def nominal_paradigm(rows: list[tuple[str, str]]) -> dict:
    """rows: (forma com mácrons, códigos). Devolve {'casos': [...], 'generos': [...],
    'numeros': [...], 'celulas': {(caso, gênero, número): [formas]}}.
    As tabelas de substantivos não marcam gênero: nelas o gênero é ""."""
    cells: dict[tuple[str, str, str], list[str]] = {}
    for form, tags in rows:
        if not tags or not form or form == "-":
            continue
        for alt in tags.split("|"):
            c = set(alt.split())
            if c & {"ger", "supin", "ind", "sub", "imp", "inf"}:
                continue
            genders = [g for g in GENDERS if g in c] or [""]
            numbers = [n for n in NUMBERS if n in c] or [""]
            for x in CASES:
                if x in c:
                    for g in genders:
                        for n in numbers:
                            _append(cells.setdefault((x, g, n), []), form)

    def present(seq, i):
        return [v for v in seq if any(k[i] == v for k in cells)]

    return {"casos": present(CASES, 0), "generos": present((*GENDERS, ""), 1),
            "numeros": present((*NUMBERS, ""), 2), "celulas": cells}


# ---------------------------------------------------------------------------
# Cabeçalho do Wiktionary em português
# ---------------------------------------------------------------------------
# Rótulos dentro do parêntese (os mais longos primeiro).
_HEAD_LABELS = sorted({
    "present infinitive": "infinitivo presente", "perfect infinitive": "infinitivo perfeito",
    "perfect active": "perfeito ativo", "future active participle": "particípio futuro ativo",
    "supine": "supino", "gerundive": "gerundivo", "genitive": "genitivo",
    "feminine": "feminino", "masculine": "masculino", "neuter": "neutro",
    "comparative": "comparativo", "superlative": "superlativo", "positive": "positivo",
    "adverb": "advérbio", "adjective": "adjetivo", "plural": "plural", "singular": "singular",
    "not comparable": "sem grau", "no positive": "sem positivo",
    "no comparative": "sem comparativo", "no superlative": "sem superlativo",
    "no plural": "sem plural", "no singular": "sem singular",
    "indeclinable": "indeclinável", "first person": "1ª pessoa", "second person": "2ª pessoa",
    "third person": "3ª pessoa", "nominative": "nominativo", "accusative": "acusativo",
    "dative": "dativo", "ablative": "ablativo", "definite": "definido",
    "indefinite": "indefinido", "interrogative": "interrogativo", "negative": "negativo",
    "possessive": "possessivo",
    "+ ablative": "+ ablativo", "+ accusative": "+ acusativo", "+ genitive": "+ genitivo",
    "+ dative": "+ dativo", "+ subjunctive": "+ subjuntivo", "+ indicative": "+ indicativo",
}.items(), key=lambda kv: -len(kv[0]))

# Rótulos cujas formas são partes principais (amō, amāre, amāvī, amātum; rosa, rosae).
_PRINCIPAL = {"infinitivo presente", "infinitivo perfeito", "perfeito ativo", "supino",
              "particípio futuro ativo", "genitivo", "feminino", "neutro"}

_GENDER_MARKS = {"m": "m.", "f": "f.", "n": "n.", "c": "c.", "pl": "pl.", "sg": "sg.", "or": "ou"}

_ORD = {"first": "1ª", "second": "2ª", "third": "3ª", "fourth": "4ª", "fifth": "5ª",
        "first/second": "1ª/2ª"}
_KIND = {"adjective": "adjetivo", "participle": "particípio", "numeral": "numeral",
         "suffix": "sufixo", "pronoun": "pronome", "determiner": "determinante",
         "noun": "substantivo"}
_TERM = {"one": "uma terminação", "two": "duas terminações", "three": "três terminações"}
_QUAL = {"feminine-only": "só feminino", "masculine-only": "só masculino", "neuter": "neutro",
         "masculine/feminine": "masculino/feminino", "defective": "defectivo"}
_PAREN = {
    "pronominal declension": "declinação pronominal", "Greek-type": "tipo grego",
    "non-i-stem": "tema não terminado em -i", "hic-type": "tipo hic",
    "nominative masculine singular in -er": "nominativo masculino singular em -er",
}
_CLASS_PHRASES = {
    "third (-iō variant) conjugation": "3ª conjugação (variante em -iō)",
    "irregular conjugation": "conjugação irregular",
    "deponent": "depoente", "semi-deponent": "semidepoente",
    "optionally semi-deponent": "às vezes semidepoente", "suppletive": "supletivo",
    "irregular": "irregular", "indeclinable": "indeclinável",
    "semi-indeclinable numeral": "numeral semi-indeclinável",
    "variously declined": "declinação variada", "plural only": "só no plural",
    "singular only": "só no singular", "with locative": "com locativo",
    "no passive": "sem voz passiva", "no perfect or supine stems": "sem perfeito nem supino",
    "no supine stem": "sem supino", "no perfect stem": "sem perfeito",
    "no present stem": "sem tema de presente", "no gerund": "sem gerúndio",
    "no imperative": "sem imperativo", "no infinitive": "sem infinitivo",
    "no future": "sem futuro", "imperative-only": "só no imperativo",
    "no future active participle": "sem particípio futuro ativo",
    "no supine stem except in the future active participle":
        "sem supino, exceto no particípio futuro ativo",
    "impersonal": "impessoal", "impersonal in the passive": "impessoal na voz passiva",
    "third person-only": "só na 3ª pessoa",
    "third person-only in the passive": "só na 3ª pessoa na voz passiva",
    "irregular short imperative": "imperativo curto irregular",
    "irregular alternative forms": "formas alternativas irregulares",
    "highly defective": "muito defectivo", "defective": "defectivo",
    "perfect forms have present meaning": "o perfeito tem sentido de presente",
    "numeral": "numeral", "relative pronoun": "pronome relativo",
    "personal pronoun": "pronome pessoal", "reflexive pronoun": "pronome reflexivo",
    "indefinite pronoun": "pronome indefinido", "interrogative pronoun": "pronome interrogativo",
    "interrogative/indefinite pronoun": "pronome interrogativo/indefinido",
    "demonstrative pronoun": "pronome demonstrativo",
    "demonstrative determiner": "determinante demonstrativo",
    "relative/interrogative determiner": "determinante relativo/interrogativo",
}
_DECL_RX = re.compile(
    r"^(first/second|first|second|third|fourth|fifth)[- ]declension"
    r"(?: (one|two|three)-termination)?"
    r"(?: (feminine-only|masculine-only|neuter|masculine/feminine|defective))?"
    r"(?: (adjective|participle|numeral|suffix|pronoun|determiner|noun))?$")
_CONJ_RX = re.compile(r"^(first|second|third|fourth) conjugation$")
_PAREN_RX = re.compile(r"^(.+?) \((.+)\)$")
_PORTION_RX = re.compile(r"^indeclinable portion with an? (.+)$")
_WITH_RX = re.compile(r"^(.+?) with an? (.+)$")
_HEAD_RX = re.compile(r"^(?P<head>[^(;]*?)\s*(?:\((?P<par>[^)]*)\))?\s*(?:;\s*(?P<tail>.*))?$")


def class_pt(phrase: str) -> str:
    """Uma classe do cabeçalho em português; sem tradução, fica como está."""
    p = phrase.strip()
    if p in _CLASS_PHRASES:
        return _CLASS_PHRASES[p]
    m = _CONJ_RX.match(p)
    if m:
        return f"{_ORD[m.group(1)]} conjugação"
    m = _DECL_RX.match(p)
    if m:
        ordinal, term, qual, kind = m.groups()
        s = f"{_ORD[ordinal]} declinação"
        q = f" {_QUAL[qual]}" if qual else ""
        if kind:
            s = f"{_KIND[kind]}{q} de {s}"
        elif q:
            s = f"{q.strip()}, {s}"
        if term:
            s += f" de {_TERM[term]}"
        return s
    m = _PAREN_RX.match(p)  # classe seguida de parêntese
    if m:
        base, paren = m.groups()
        tb = class_pt(base)
        if tb != base:
            return f"{tb} ({_PAREN.get(paren, paren)})"
    m = _PORTION_RX.match(p)
    if m:
        return f"parte indeclinável + {class_pt(m.group(1))}"
    if p.endswith(" with an indeclinable portion"):
        return f"{class_pt(p[: -len(' with an indeclinable portion')])} + parte indeclinável"
    m = _WITH_RX.match(p)
    if m:
        a, b = m.groups()
        ta, tb = class_pt(a), class_pt(b)
        if ta != a or tb != b:
            return f"{ta} + {tb}"
    return p


def _split_classes(tail: str) -> list[str]:
    """Separa as classes por vírgula, sem quebrar o que está entre parênteses."""
    out, depth, cur = [], 0, ""
    for ch in tail:
        depth += (ch == "(") - (ch == ")")
        if ch == "," and depth == 0:
            out.append(cur)
            cur = ""
        else:
            cur += ch
    out.append(cur)
    return [x.strip() for x in out if x.strip()]


@dataclass
class Head:
    lemma: str                                                  # amō
    extra: str = ""                                             # "f.", "m. ou f.", "ou quei ou quis"
    items: list[tuple[str, str]] = field(default_factory=list)  # (rótulo, formas) do parêntese
    classes: list[str] = field(default_factory=list)            # "1ª conjugação", "depoente"

    def parts(self) -> list[str]:
        """Partes principais: amō, amāre, amāvī, amātum; rosa, rosae; bonus, bona, bonum."""
        return [self.lemma] + [v for k, v in self.items if k in _PRINCIPAL and v]

    def text(self) -> str:
        """O cabeçalho inteiro em português."""
        s = " ".join(x for x in (self.lemma, self.extra) if x)
        if self.items:
            s += " (" + ", ".join(" ".join(x for x in kv if x) for kv in self.items) + ")"
        if self.classes:
            s += "; " + ", ".join(self.classes)
        return s


def parse_head(expansion: str) -> Head:
    """'amō (present infinitive amāre, perfect active amāvī, supine amātum); first conjugation'
    -> Head('amō', items=[('infinitivo presente', 'amāre'), ...], classes=['1ª conjugação'])."""
    m = _HEAD_RX.match(expansion.strip())
    if not m:
        return Head(expansion.strip())
    words = (m.group("head") or "").split()
    lemma = words[0] if words else ""
    extra = " ".join(_GENDER_MARKS.get(w, w) for w in words[1:])
    items: list[tuple[str, str]] = []
    for item in (m.group("par") or "").split(", "):
        item = item.strip()
        if not item:
            continue
        for en, pt in _HEAD_LABELS:
            if item == en or item.startswith(en + " "):
                items.append((pt, item[len(en):].strip().replace(" or ", " ou ")))
                break
        else:
            items.append(("", item.replace(" or ", " ou ")))
    classes = [class_pt(c) for c in _split_classes(m.group("tail") or "")]
    return Head(lemma, extra, items, classes)


# ---------------------------------------------------------------------------
# Allen & Greenough: o § de cada tabela (link das tabelas do verbete para a gramática)
# ---------------------------------------------------------------------------
def _ag_keys(words: str, sec: int) -> dict[str, int]:
    return {w.replace("v", "u").replace("j", "i"): sec for w in words.split()}


_AG_VERBS = {**_ag_keys("sum", 170),
             **_ag_keys("possum prosum absum adsum desum insum intersum obsum praesum subsum supersum", 197),
             **_ag_keys("volo nolo malo", 199), **_ag_keys("fero", 200), **_ag_keys("do eo", 202),
             **_ag_keys("fio", 204)}
_AG_PRONOUNS = {**_ag_keys("ego tu nos vos", 142), **_ag_keys("sui", 144),
                **_ag_keys("meus tuus suus noster vester", 145),
                **_ag_keys("hic iste ille is idem ipse", 146), **_ag_keys("qui", 147), **_ag_keys("quis", 148),
                **_ag_keys("aliquis aliqui quidam quisque quisquam quivis quilibet quisquis quispiam ecquis "
                           "quicumque quisnam", 151)}
_AG_CONJ = {"first conjugation": 184, "second conjugation": 185, "third conjugation": 186,
            "fourth conjugation": 187, "third (-iō variant) conjugation": 188}
_AG_DECL = {"first": 40, "second": 45, "third": 53, "fourth": 88, "fifth": 95}
_AG_DECL_RX = re.compile(r"^(first|second|third|fourth|fifth) declension")


def ag_section(word: str, pos: str, head: str | None, rel: str | None, verb_table: bool) -> int | None:
    """§ de Allen & Greenough para a tabela do lema (chave do verbete, classe, cabeçalho do
    Wiktionary em inglês, relação com a palavra de origem); None se não houver um § certo.
    verb_table: a tabela é de conjugação (senão, de declinação)."""
    key = word.lower().replace("v", "u").replace("j", "i")
    head = head or ""
    tail = head.split(";", 1)[1] if ";" in head else ""
    classes = _split_classes(tail)
    if verb_table:
        if pos == "verb" and key in _AG_VERBS:
            return _AG_VERBS[key]
        if key == "edo" and "irregular" in tail:  # edō "comer" (ēdō "publicar" é 3ª conjugação)
            return 200
        for cls, sec in (("highly defective", 206), ("no present stem", 205), ("semi-deponent", 192),
                         ("optionally semi-deponent", 192), ("deponent", 190), ("impersonal", 207)):
            if cls in classes:
                return sec
        return next((_AG_CONJ[c] for c in classes if c in _AG_CONJ), None)
    if pos in ("pron", "det") and key in _AG_PRONOUNS:
        return _AG_PRONOUNS[key]
    if pos == "num":
        return 134
    if rel == "comp":
        return 120
    for c in classes:
        if "participle" in c:
            return 110 if c.startswith("first/second") else 118
        if "pronominal declension" in c:
            return 113
        if "nominative masculine singular in -er" in c:
            return 111
        if c.startswith("first/second"):
            return 110
        if c.startswith("third-declension") or (pos == "adj" and c.startswith("third declension")):
            if "three-termination" in c:
                return 115
            if "two-termination" in c:
                return 116
            if "one-termination" in c:
                return 118
            return 114
        m = _AG_DECL_RX.match(c)
        if m:
            return _AG_DECL[m.group(1)]
    return 140 if pos in ("pron", "det") else None
