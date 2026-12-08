"""Tokenização e normalização de palavras latinas.

Usado na construção (build/) e no aplicativo.

* `fold` dá a forma de busca: minúsculas, sem mácrons, breves nem acentos, com æ -> ae,
  œ -> oe, ę -> ae, ſ -> s, e i/u no lugar de j/v. Assim, "Iūvenēs", "juvenes" e "iuuenes"
  dão todos "iuuenes".
* `skel1` e `skel2` dão "esqueletos" que juntam grafias variantes: caelum, coelum e celum;
  gratia e gracia; adfero e affero; mihi e michi. Só servem para palavras desconhecidas.
* `Rules` aplica as regras exatas do Collatinus (GPL-3.0): a assimilação dos prefixos, nos
  dois sentidos (adfero e affero), e as contrações (amasti -> amauisti). Vêm antes da
  enclítica e dos esqueletos, e o lema que dão conta como certo.
* As enclíticas -que, -ne e -ve só se separam quando a palavra inteira não é forma
  conhecida (itaque, bene e sive ficam inteiras).
* `Normalizer.analyze()` dá os termos de índice de cada palavra de um texto: a forma
  dobrada; a forma-padrão, se a grafia for variante; as partes, se houver enclítica; e as
  marcas de lema: "0" + lema quando o lema é certo, "1" + lema quando é só possível
  (est -> 1sum 1edo).

O aplicativo não precisa do Normalizer: a construção grava na tabela `variants` os termos
de toda palavra do corpus cuja análise não é trivial.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Callable, Iterable, Mapping, Sequence

# ---------------------------------------------------------------------------
# Tokenização
# ---------------------------------------------------------------------------
# Diacríticos combinantes (soltos), como um mácron ou uma breve escritos à parte da letra.
_MARK_RANGES = ((0x0300, 0x036F), (0x1AB0, 0x1AFF), (0x1DC0, 0x1DFF), (0x20D0, 0x20FF),
                (0xFE20, 0xFE2F))
_MARKS = "".join(f"\\u{a:04x}-\\u{b:04x}" for a, b in _MARK_RANGES)
# Palavra: letras, cada uma seguida ou não de diacríticos soltos.
WORD_RE = re.compile(rf"(?:[^\W\d_][{_MARKS}]*)+")


def tokenize(text: str) -> list[tuple[int, int, str]]:
    """Lista de (início, fim, palavra) do texto."""
    return [(m.start(), m.end(), m.group()) for m in WORD_RE.finditer(text)]


def words(text: str) -> list[str]:
    return WORD_RE.findall(text)


# ---------------------------------------------------------------------------
# Dobra
# ---------------------------------------------------------------------------
_BEFORE = {"ę": "ae"}  # e caudata dos textos medievais (= ae); vem antes de tirar o diacrítico
_AFTER = {"æ": "ae", "œ": "oe", "ſ": "s", "ĳ": "ii", "j": "i", "v": "u"}
# Ligaduras tipográficas que aparecem em textos de OCR: ff, fi, fl, ffi, ffl, ſt, st.
_OCR = {"\ufb00": "ff", "\ufb01": "fi", "\ufb02": "fl", "\ufb03": "ffi", "\ufb04": "ffl",
        "\ufb05": "st", "\ufb06": "st"}


def _fold_char(ch: str) -> str:
    low = ch.lower()
    if low in _BEFORE:
        return _BEFORE[low]
    base = "".join(c for c in unicodedata.normalize("NFD", low) if not unicodedata.combining(c))
    return "".join(_AFTER.get(c, c) for c in base)


def _build_fold_table() -> dict[int, str | None]:
    tbl: dict[int, str | None] = {cp: None for a, b in _MARK_RANGES for cp in range(a, b + 1)}
    for cp in (ord("j"), ord("v"), *range(0xC0, 0x250), *range(0x1E00, 0x1F00)):
        f = _fold_char(chr(cp))
        if f != chr(cp):
            tbl[cp] = f
    tbl.update({ord(k): v for k, v in _OCR.items()})
    return tbl


_FOLD = _build_fold_table()


def fold(s: str) -> str:
    """Forma de busca: 'Iūvenēs' -> 'iuuenes'; 'Cæsar' -> 'caesar'; 'pręsens' -> 'praesens'."""
    return s.lower().translate(_FOLD)


def demacron(s: str) -> str:
    """Tira mácrons, breves e acentos, sem mudar mais nada: 'Amō' -> 'Amo'."""
    d = unicodedata.normalize("NFD", s)
    return unicodedata.normalize("NFC", "".join(c for c in d if not unicodedata.combining(c)))


def normalize_token(token: str) -> str:
    """Forma de busca de uma palavra digitada ou tirada do texto."""
    return fold(token).strip("-'’ ")


# ---------------------------------------------------------------------------
# Lemas no índice de texto
# ---------------------------------------------------------------------------
SURE, MAYBE = "0", "1"  # marcas de lema: 0amo (lema certo), 1amo (lema possível)


def lemma_key(lemma: str) -> str:
    """Chave do lema no índice: dobrada e só com letras.
    amō -> amo; sum1 -> sum; rēs pūblica -> respublica; -que -> que."""
    return "".join(c for c in fold(lemma) if c.isalpha())


# Lema do lematizador da lascivaroma -> lemas do banco que são a mesma palavra em outra
# convenção: grafia (quatuor/quattuor), forma breve (ab/ā, ex/ē) ou grau que o lematizador põe
# sob o positivo (magnus: maior, maximus). Na construção valem como o lema do lematizador (marca
# certa); no painel de abonações, as formas deles também são destacadas.
LEMMA_ALIAS: dict[str, set[str]] = {
    "ab": {"a"}, "ex": {"e"}, "inquio": {"inquam"}, "quatuor": {"quattuor"},
    "intelligo": {"intellego"}, "cum": {"quum"}, "atque": {"ac", "adque"}, "ut": {"uti"},
    "magis": {"maxime"}, "multus": {"plus", "plurimus", "plurimum"}, "multum": {"plus", "plurimum"},
    "magnus": {"maior", "maximus"}, "paruus": {"minor", "minimus"}, "bonus": {"melior", "optimus"},
    "bene": {"melius", "optime"}, "malus": {"peior", "pessimus"}, "male": {"peius", "pessime"},
    "superus": {"superior", "summus", "supremus"}, "inferus": {"inferior", "infimus", "imus"},
    "exter": {"exterior", "extremus"}, "exterus": {"exterior", "extremus"},
    "posterus": {"posterior", "postremus"},
}


# ---------------------------------------------------------------------------
# Esqueletos ortográficos (grafias variantes)
# ---------------------------------------------------------------------------
def _rules(*pairs: tuple[str, str]) -> list[tuple[re.Pattern[str], str]]:
    return [(re.compile(p), r) for p, r in pairs]


_SKEL1 = _rules(
    ("ph", "f"), ("th", "t"), ("rh", "r"),
    ("ch", "c"),                      # charta/carta, pulcher/pulcer
    ("h", ""),                        # hiems/iems, Hadria/Adria
    ("y", "i"),                       # sylva/silva, lacryma/lacrima
    ("k", "c"),                       # Kalendae/Calendae
    ("[ao]e", "e"),                   # caelum/coelum/celum, poena/pena
    ("xs", "x"),                      # exspecto/expecto
    ("quu", "cu"),                    # quum/cum, sequuntur/secuntur
    ("t(?=i[aeiou])", "c"),           # gratia/gracia, nuntius/nuncius
    ("mp(?=[nst])", "m"),             # dampnum/damnum, hiemps/hiems, sumpsi/sumsi
    ("m(?=[dq])", "n"),               # umquam/unquam, eumdem/eundem
    # assimilação dos prefixos: adfero/affero, conligo/colligo, inmitto/immitto...
    ("^a[cd](?=q)", "a"),
    ("^ad(?=[cfglnprst])", "a"),
    ("^con(?=[lr])", "co"), ("^con(?=[bmp])", "com"),
    ("^in(?=[lr])", "i"), ("^in(?=[bmp])", "im"),
    ("^ob(?=[cfp])", "o"), ("^sub(?=[cfgmpr])", "su"),
    ("^ex(?=f)", "e"), ("^dis(?=f)", "di"),
    (r"([a-z])\1+", r"\1"),           # letras dobradas: littera, quattuor, caussa
)

# Segunda camada, mais solta: só quando a primeira não acha nada.
_SKEL2 = _rules(
    ("qu", "c"),                      # quotidie/cottidie, quur/cur
    ("(?<=[a-z])u(?=[mb][aeiou])", "i"),  # maxumus/maximus, lubet/libet, lacrumae/lacrimae
    ("(?<=u)o(?=[ms]$)", "u"),        # seruom/seruum, diuos/diuus
    (r"([a-z])\1+", r"\1"),
)


def _apply(s: str, rules: list[tuple[re.Pattern[str], str]]) -> str:
    for rx, rep in rules:
        s = rx.sub(rep, s)
    return s


def _skel1_f(f: str) -> str:
    return _apply(f, _SKEL1)


def _skel2_f(f: str) -> str:
    # Aqui "ch" vale "h" (michi/mihi, nichil/nihil); na primeira camada vale "c".
    return _apply(_apply(f.replace("ch", "h"), _SKEL1), _SKEL2)


def skel1(word: str) -> str:
    return _skel1_f(fold(word))


def skel2(word: str) -> str:
    return _skel2_f(fold(word))


# ---------------------------------------------------------------------------
# Enclíticas
# ---------------------------------------------------------------------------
ENCLITICS = ("que", "ne", "ue")  # -que, -ne, -ve (o v já dobrado em u)


def split_enclitic(f: str, known: Callable[[str], bool]) -> tuple[str, str] | None:
    """Separa a enclítica de uma forma dobrada: uirumque -> ('uirum', 'que').
    Não separa se a forma inteira é conhecida (itaque, bene, siue) nem se o resto não é."""
    if known(f):
        return None
    for enc in ENCLITICS:
        stem = f[: -len(enc)]
        if f.endswith(enc) and len(stem) >= 2 and known(stem):
            return stem, enc
    return None


# ---------------------------------------------------------------------------
# Regras do Collatinus (assimilations.la e contractions.la)
# ---------------------------------------------------------------------------
def parse_rules(text: str) -> list[tuple[str, str]]:
    """Pares "a:b" de um arquivo .la do Collatinus, dobrados ("ādf:āff" -> ("adf", "aff")).
    As linhas que começam com "!" são comentários ou regras desativadas no próprio Collatinus."""
    pairs: list[tuple[str, str]] = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("!") or ":" not in line:
            continue
        a, b = (fold(x.strip()) for x in line.split(":", 1))
        if a and a != b:
            pairs.append((a, b))
    return pairs


class Rules:
    """Grafias variantes dadas pelas regras do Collatinus, para uma forma dobrada:

    * assimilação de prefixos, no início da palavra e nos dois sentidos:
      adfero <-> affero, conlega <-> collega, obtineo <-> optineo;
    * contrações, no fim da palavra, da forma contraída para a plena:
      amasti -> amauisti, delerunt -> deleuerunt, seruom -> seruum.
    """

    def __init__(self, assim: Iterable[tuple[str, str]] = (),
                 contr: Iterable[tuple[str, str]] = ()) -> None:
        pairs = list(assim)
        self.assim = pairs + [(b, a) for a, b in pairs]
        self.contr = list(contr)

    def variants(self, f: str) -> list[str]:
        """Grafias que as regras dão para `f`, sem conferir se existem."""
        out = [b + f[len(a):] for a, b in self.assim if f.startswith(a) and len(f) > len(a)]
        out += [f[: -len(a)] + b for a, b in self.contr if f.endswith(a) and len(f) > len(a)]
        return [v for v in dict.fromkeys(out) if v != f]


# ---------------------------------------------------------------------------
# Análise para o índice (construção)
# ---------------------------------------------------------------------------
SKIP_SKELETON_BELOW = 3  # palavras mais curtas não passam pelos esqueletos


def _add(d: dict, k: str, f: str) -> None:
    cur = d.get(k)
    if cur is None:
        d[k] = f
    elif isinstance(cur, str):
        if cur != f:
            d[k] = (cur, f)
    elif f not in cur and len(cur) < 16:
        d[k] = cur + (f,)


def _get(d: dict, k: str) -> tuple[str, ...]:
    v = d.get(k)
    if v is None:
        return ()
    return (v,) if isinstance(v, str) else v


class Normalizer:
    """Analisador completo; exige o léxico de formas em memória (só na construção).

    `lemmas`: forma dobrada -> chaves dos lemas possíveis (lemma_key).
    `alt`: grafia variante dobrada -> formas-padrão dobradas (michi -> mihi), do Wiktionary.
    `rules`: regras do Collatinus (adfero -> affero, amasti -> amauisti).
    """

    def __init__(self, lemmas: Mapping[str, Sequence[str]],
                 alt: Mapping[str, Iterable[str]] | None = None, max_cands: int = 4,
                 rules: Rules | None = None) -> None:
        self.lemmas = lemmas
        self.rules = rules or Rules()
        self.alt: dict[str, list[str]] = {}
        for k, v in (alt or {}).items():
            std = [m for m in dict.fromkeys(v) if m != k and m in lemmas]
            if std:
                self.alt[k] = std
        self.max_cands = max_cands
        self.s1_idx, self.s2_idx = self.build_indexes(lemmas)
        self.memo: dict[str, list[str]] = {}

    @staticmethod
    def build_indexes(forms: Iterable[str]) -> tuple[dict, dict]:
        """Esqueleto -> formas conhecidas (até 16), nas duas camadas."""
        s1: dict = {}
        s2: dict = {}
        for f in forms:
            k1 = _skel1_f(f)
            _add(s1, k1, f)
            _add(s2, _skel2_f(f) if "ch" in f else _apply(k1, _SKEL2), f)
        return s1, s2

    def known(self, f: str) -> bool:
        return f in self.lemmas or f in self.alt or bool(self.by_rules(f))

    def by_rules(self, f: str) -> list[str]:
        """Formas conhecidas que as regras do Collatinus dão para `f` (adfero -> affero)."""
        return [v for v in self.rules.variants(f) if v in self.lemmas]

    def respell(self, f: str) -> list[str]:
        """Formas conhecidas com o mesmo esqueleto de uma forma desconhecida (celum -> caelum).
        Vazio se não houver nenhuma ou se houver mais de max_cands."""
        if len(f) < SKIP_SKELETON_BELOW:
            return []
        for idx, key in ((self.s1_idx, _skel1_f(f)), (self.s2_idx, _skel2_f(f))):
            cands = [c for c in _get(idx, key) if c != f]
            if cands:
                return cands if len(cands) <= self.max_cands else []
        return []

    def markers(self, forms: Sequence[str], sure: bool = True) -> list[str]:
        """Marcas de lema: 0lema se há um lema só (e sure); senão, 1lema para cada um."""
        keys = list(dict.fromkeys(k for f in forms for k in self.lemmas.get(f, ())))
        if sure and len(keys) == 1:
            return [SURE + keys[0]]
        return [MAYBE + k for k in keys]

    def _terms(self, f: str) -> list[str]:
        if f in self.lemmas:
            return [f, *self.markers([f])]
        std = self.alt.get(f) or self.by_rules(f)
        if std:
            return [f, *std, *self.markers(std)]
        sp = split_enclitic(f, self.known)
        if sp:
            stem, enc = sp
            return [f, *self._terms(stem), enc, SURE + enc]
        cands = self.respell(f)
        if cands:
            return [f, *cands, *self.markers(cands, sure=False)]
        return [f]

    def analyze(self, token: str) -> list[str]:
        """Termos de índice de uma palavra do texto (com memória)."""
        f = normalize_token(token)
        r = self.memo.get(f)
        if r is None:
            r = list(dict.fromkeys(self._terms(f))) if f else []
            self.memo[f] = r
        return r

    def terms_for_text(self, text: str) -> list[str]:
        out: list[str] = []
        for w in WORD_RE.findall(text):
            out.extend(self.analyze(w))
        return out


def make_terms_lookup(variants_get: Callable[[str], str | None]) -> Callable[[str], list[str]]:
    """Versão leve para o aplicativo: usa a tabela `variants` gravada na construção."""

    cache: dict[str, list[str]] = {}

    def terms(token: str) -> list[str]:
        t = normalize_token(token)
        r = cache.get(t)
        if r is None:
            v = variants_get(t)
            r = v.split(" ") if v else [t]
            cache[t] = r
        return r

    return terms
