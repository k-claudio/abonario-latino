"""Resolução da busca: forma digitada -> verbete(s), análise gramatical e termos de busca.

Ordem da busca (a do Normalizer da construção, mais os passos só do programa):
1. forma conhecida (tabela forms), ou verbete com essa chave;
2. grafia variante registrada no Wiktionary (michi -> mihi);
3. regras do Collatinus: assimilação do prefixo (adfero -> affero) e contração
   (amasti -> amāvistī);
4. enclítica -que, -ne, -ve (virumque -> vir + -que);
5. verbete com as mesmas letras (respublica -> res publica; que -> -que). Vem antes do
   esqueleto para que "que" não vire "quae";
6. esqueleto ortográfico (celum -> caelum), só com até 4 candidatos;
7. sugestões pelo começo da palavra.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .db import Database, FormRow
from .morph_la import LABEL_PT, POS_PT, describe
from .textnorm import lemma_key, normalize_token, split_enclitic

ENCLITIC_DISP = {"que": "que", "ne": "ne", "ue": "ve"}


def relation_pt(rel: str | None) -> str:
    """Relação de um lema com a palavra de origem, em português:
    'perf part pass' -> 'particípio perfeito passivo'; 'comp' -> 'comparativo';
    'var tard' -> 'variante (latim tardio)'."""
    codes = (rel or "").split()
    if codes[:1] == ["var"]:
        labels = [LABEL_PT[c] for c in codes[1:] if c in LABEL_PT]
        return "variante" + (f" ({', '.join(labels)})" if labels else "")
    return ("; ".join(describe(rel)) if rel else "") or "forma"


def labels_pt(tags: str | None) -> str:
    """'tard med' -> 'latim tardio, latim medieval'."""
    return ", ".join(LABEL_PT[c] for c in (tags or "").split() if c in LABEL_PT)


@dataclass
class Reading:
    key: str                                             # chave do verbete (amo): abre a página
    lemma: str                                           # forma de citação com mácrons (amō)
    pos: str = ""
    descriptions: list[str] = field(default_factory=list)
    forms: list[str] = field(default_factory=list)       # a forma lida, com mácrons (amāvissēmus)
    lids: list[int] = field(default_factory=list)        # lemas (lemmas.id) juntados nesta leitura
    rel: str = ""                                        # "particípio perfeito passivo"
    base: str = ""                                       # palavra de origem, com mácrons (amō)
    base_key: str = ""                                   # chave dela (amo)
    is_headword: bool = False

    @property
    def pos_pt(self) -> str:
        return POS_PT.get(self.pos, self.pos)

    @property
    def note(self) -> str:
        """'particípio perfeito passivo de amō', ou vazio."""
        return f"{self.rel} de {self.base}" if self.base else ""


@dataclass
class LookupResult:
    query: str
    form: str
    main: list[Reading] = field(default_factory=list)       # leituras do verbete principal
    also: list[Reading] = field(default_factory=list)       # leituras de outros verbetes
    via: str = ""                                           # como se chegou ao verbete
    exact_terms: list[str] = field(default_factory=list)    # termos da aba "esta forma"
    suggestions: list[str] = field(default_factory=list)
    wildcard: list[str] = field(default_factory=list)

    @property
    def found(self) -> bool:
        return bool(self.main)

    @property
    def key(self) -> str:
        """Chave do verbete principal."""
        return self.main[0].key if self.main else ""


class Lookup:
    def __init__(self, db: Database) -> None:
        self.db = db

    # -- leituras de uma forma ---------------------------------------------------------
    def readings(self, form: str) -> list[Reading]:
        """Leituras de uma forma dobrada, do lema mais importante para o menos: uma por
        verbete, classe, análise e relação. Homógrafos com a mesma análise (volō "voar" e
        volō "querer", em volo) e grafias com j (juvenis, ao lado de iuvenis) abrem a mesma
        página e por isso ficam numa leitura só, com a grafia sem j."""
        db = self.db
        per_lid: dict[int, tuple[FormRow, list[str], list[str]]] = {}
        for r in db.lemmas_of(form):
            x = per_lid.setdefault(r.lid, (r, [], []))
            if r.tags:
                x[1].append(r.tags)
            if r.disp not in x[2]:
                x[2].append(r.disp)
        groups: dict[tuple, Reading] = {}
        for r, tags, disps in per_lid.values():
            descs = describe("|".join(tags))
            rel = relation_pt(r.rel) if r.base else ""
            k = (r.key, r.pos, tuple(descs), rel, r.base or "")
            rd = groups.get(k)
            if rd is None:
                groups[k] = Reading(r.key, r.lemma, r.pos, descs, list(disps), [r.lid], rel,
                                    r.base or "", normalize_token(r.base) if r.base else "",
                                    db.is_headword(r.key))
                continue
            rd.lids.append(r.lid)
            rd.forms += [d for d in disps if d not in rd.forms]
            if "j" in rd.lemma.lower() and "j" not in r.lemma.lower():
                rd.lemma = r.lemma
        out = list(groups.values())
        for rd in out:
            rd.forms.sort(key=lambda d: "j" in d.lower())  # iuvenēs antes de juvenēs
        return out

    def headword_reading(self, key: str) -> Reading:
        """Leitura de um verbete sem forma no léxico (afixos, locuções, só no L&S ou no Faria)."""
        db = self.db
        return Reading(key, db.headword_lemma(key) or key, is_headword=db.is_headword(key))

    def _from_form(self, form: str, res: LookupResult) -> bool:
        """Leituras da forma; o verbete principal é o que tem a forma como chave (amor ->
        amor, e não amō), senão o do lema mais importante (est -> sum).
        Um verbete sem lema com essa chave (nota de forma do Faria, como "est"; palavra só
        do L&S) só é o principal se a forma não tiver leituras (que -> quĕ, no L&S); se
        tiver, abre a lista de "ver também"."""
        readings = self.readings(form)
        extra: list[Reading] = []
        if self.db.is_headword(form) and all(r.key != form for r in readings):
            extra = [self.headword_reading(form)]
        if not readings:
            readings, extra = extra, []
        if not readings:
            return False
        key = form if any(r.key == form for r in readings) else readings[0].key
        res.main = [r for r in readings if r.key == key]
        res.also = extra + [r for r in readings if r.key != key]
        return True

    def _shown(self, res: LookupResult) -> str:
        """A forma analisada, com mácrons (para dizer 'grafia variante de mihi')."""
        for r in res.main:
            if r.forms:
                return r.forms[0]
        return res.main[0].lemma if res.main else ""

    # -- passos 1 a 3: forma conhecida, grafia variante e Collatinus -------------------------
    def _known_spelling(self, form: str, res: LookupResult) -> bool:
        if self._from_form(form, res):
            return True
        db = self.db
        for modern, tags in db.alt_modern(form):
            if modern != form and self._from_form(modern, res):
                lab = labels_pt(tags)
                res.via = f"grafia variante de {self._shown(res)}" + (f" ({lab})" if lab else "")
                return True
        rules = db.rules()
        contracted = {form[: -len(a)] + b for a, b in rules.contr if form.endswith(a) and len(form) > len(a)}
        for v in rules.variants(form):
            if self._from_form(v, res):
                shown = self._shown(res)
                res.via = (f"forma contraída de {shown}" if v in contracted
                           else f"outra grafia de {shown} (assimilação do prefixo)")
                return True
        return False

    def _known(self, f: str) -> bool:
        """Forma reconhecida pelos passos 1 a 3 (para separar a enclítica)."""
        db = self.db
        return (db.known_form(f) or bool(db.alt_modern(f))
                or any(db.known_form(v) for v in db.rules().variants(f)))

    # -- busca principal ------------------------------------------------------------------
    def resolve(self, query: str) -> LookupResult:
        q = query.strip()
        form = normalize_token(q)
        res = LookupResult(query=q, form=form, exact_terms=[form] if form else [])
        if not form:
            return res
        db = self.db
        if any(c in q for c in "*?"):
            res.wildcard = db.headwords_glob(q)
            return res
        if self._known_spelling(form, res):
            return res
        # 4. enclítica: uirumque -> uirum + -que
        sp = split_enclitic(form, self._known)
        if sp:
            stem, enc = sp
            tmp = LookupResult(query=q, form=stem)
            if self._known_spelling(stem, tmp):
                res.main, res.also = tmp.main, tmp.also
                enc_key = "-" + enc
                if db.is_headword(enc_key):
                    r = self.headword_reading(enc_key)
                    r.descriptions = ["enclítica"]
                    res.also.append(r)
                via = f"{self._shown(tmp)} + -{ENCLITIC_DISP[enc]}"
                res.via = f"{via}; {tmp.via}" if tmp.via else via
                return res
        # 5. verbete com as mesmas letras: respublica -> res publica; que -> -que
        keys = db.headwords_by_fold(lemma_key(form))
        if keys:
            first = self.open_key(keys[0])
            res.main, res.also = first.main, first.also
            res.also += [self.headword_reading(k) for k in keys[1:]]
            return res
        # 6. esqueleto: celum -> caelum (no máximo 4 candidatos)
        cands = db.skeleton_candidates(form)
        if cands:
            seen: set[tuple] = set()
            for cand in cands:
                tmp = LookupResult(query=q, form=cand)
                if not self._from_form(cand, tmp):
                    continue
                if not res.main:
                    res.main = tmp.main
                    res.via = f"grafia aproximada de {self._shown(tmp)}"
                    seen.update((r.key, tuple(r.descriptions)) for r in tmp.main)
                    rest = tmp.also
                else:
                    rest = tmp.main + tmp.also
                for r in rest:
                    k = (r.key, tuple(r.descriptions))
                    if k not in seen:
                        seen.add(k)
                        res.also.append(r)
            if res.main:
                return res
        # 7. sugestões
        res.suggestions = db.headwords_prefix(form, 30)
        return res

    def open_key(self, key: str) -> LookupResult:
        """Resultado para abrir um verbete pela chave (lista de verbetes e links l:).
        As leituras da própria forma de citação vão em `also` quando são de outro verbete
        (amor: também é forma de amō)."""
        key = self.db.key_of(key)
        res = LookupResult(query=key, form=key, exact_terms=[normalize_token(key)])
        readings = self.readings(key)
        res.main = [r for r in readings if r.key == key] or [self.headword_reading(key)]
        res.also = [r for r in readings if r.key != key]
        res.query = res.main[0].lemma  # o lema com mácrons (vir, e não a chave uir)
        return res
