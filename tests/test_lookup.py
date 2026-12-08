"""Busca: forma flexionada -> verbete, análise gramatical e grafias variantes."""
import time

import pytest


def lemmas(res):
    return [r.lemma for r in res.main]


@pytest.mark.parametrize("form,key", [
    ("amavissemus", "amo"), ("cepit", "capio"), ("juvenes", "iuuenis"), ("iuuenes", "iuuenis"),
    ("Iūvenēs", "iuuenis"), ("rem", "res"), ("michi", "ego"), ("celum", "caelum"),
    ("adfero", "adfero"), ("amasti", "amo"), ("virumque", "uir"), ("est", "sum"),
    ("volat", "uolo"), ("que", "que"), ("respublica", "respublica"), ("inpetus", "impetus"),
])
def test_form_to_entry(lookup, form, key):
    res = lookup.resolve(form)
    assert res.key == key, (form, res.key, lemmas(res), res.via)


def test_analysis_text(lookup):
    r = lookup.resolve("amavissemus").main[0]
    assert r.lemma == "amō" and r.forms == ["amāvissēmus"]
    assert r.descriptions == ["1ª pessoa do plural do mais-que-perfeito do subjuntivo ativo"]


def test_jv_spellings_are_merged(lookup):
    res = lookup.resolve("juvenes")
    assert {r.lemma for r in res.main} == {"iuvenis"}  # juvenis fica junto, com a grafia sem j
    assert all(len(r.lids) == 2 and r.forms[0] == "iuvenēs" for r in res.main)


def test_homographs_with_same_analysis_are_merged(lookup):
    res = lookup.resolve("volo")  # volō "voar" e volō "querer": a mesma página
    assert len(res.main) == 1 and len(res.main[0].lids) == 2
    assert len(lookup.resolve("volat").main[0].lids) == 1  # volat só é de volō "voar"


def test_typed_citation_form_is_main_entry(lookup):
    res = lookup.resolve("amor")
    assert res.key == "amor"
    assert "amo" in [r.key for r in res.also]  # amor também é forma de amō


def test_most_important_lemma_first(lookup):
    res = lookup.resolve("est")
    assert res.key == "sum"
    keys = [r.key for r in res.also]
    assert "edo" in keys
    assert keys[0] == "est"  # nota de forma do Faria: em "ver também"


def test_relation_notes(lookup):
    also = lookup.resolve("amatam").also
    assert any(r.note == "particípio perfeito passivo de amō" and r.base_key == "amo" for r in also)
    assert lookup.resolve("melior").main[0].note == "comparativo de bonus"


@pytest.mark.parametrize("form,via", [
    ("michi", "grafia variante de mihī̆ (latim tardio)"),
    ("inpetus", "outra grafia de impetus (assimilação do prefixo)"),
    ("conrumpo", "outra grafia de corrumpō (assimilação do prefixo)"),
    ("deleram", "forma contraída de dēlēveram"),
    ("virumque", "virum + -que"),
])
def test_spelling_variants(lookup, form, via):
    assert lookup.resolve(form).via == via


def test_enclitic_entry_in_see_also(lookup):
    res = lookup.resolve("virumque")
    assert res.key == "uir"
    assert any(r.key == "-que" and r.descriptions == ["enclítica"] for r in res.also)


def test_wildcard(lookup):
    res = lookup.resolve("*tio")
    assert not res.found and len(res.wildcard) > 100
    assert all(k.endswith("tio") for k in res.wildcard)


def test_not_found(lookup):
    res = lookup.resolve("xyzqw")
    assert not res.found and not res.wildcard


def test_open_key(lookup):
    res = lookup.open_key("uir")
    assert res.key == "uir" and res.query == "vir"
    res = lookup.open_key("-que")
    assert res.key == "-que" and res.main[0].is_headword


def test_lookup_is_fast(lookup):
    for w in ("amavissemus", "est", "virumque", "celum", "deleram", "xyzqw", "*tio"):
        t = time.perf_counter()
        lookup.resolve(w)
        assert time.perf_counter() - t < 0.2, w
