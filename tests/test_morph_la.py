"""Testes do morph_la: códigos, descrições, paradigmas e cabeçalhos."""
from app.core.morph_la import (codes_from_en, describe, nominal_paradigm, parse_head,
                               periphrastic, verb_paradigm)


def test_codes_from_en():
    tags = ["active", "first-person", "form-of", "pluperfect", "plural", "subjunctive"]
    assert codes_from_en(tags) == "1 p mqp sub act"
    deponent = ["active", "indicative", "present", "singular", "third-person"]
    assert codes_from_en(deponent, deponent=True) == "3 s pres ind"
    assert codes_from_en(["genitive", "gerund", "noun-from-verb"]) == "gen ger"
    assert codes_from_en(["form-of", "genitive", "plural", "poetic"]) == "gen p poet"
    bona = ["ablative", "feminine", "form-of", "nominative", "singular", "vocative"]
    assert codes_from_en(bona) == "nom abl voc f s"


def test_describe_verbs():
    assert describe("1 p mqp sub act") == [
        "1ª pessoa do plural do mais-que-perfeito do subjuntivo ativo"]
    assert describe("3 s pres ind") == [  # depoente: sem voz
        "3ª pessoa do singular do presente do indicativo"]
    assert describe("2 s fut imp act|3 s fut imp act") == [
        "2ª e 3ª pessoa do singular do imperativo futuro ativo"]
    assert describe("pres inf act|2 s pres ind pass|2 s pres imp pass") == [
        "infinitivo presente ativo",
        "2ª pessoa do singular do presente do indicativo passivo",
        "2ª pessoa do singular do imperativo presente passivo"]
    assert describe("1 s fut perf ind act") == [
        "1ª pessoa do singular do futuro perfeito do indicativo ativo"]
    assert describe("1 s fut sigm act") == ["1ª pessoa do singular do futuro sigmático ativo"]
    assert describe("3 s aor sigm act") == ["3ª pessoa do singular do aoristo sigmático ativo"]
    assert describe("perf part pass") == ["particípio perfeito passivo"]
    assert describe("fut part pass") == ["gerundivo (particípio futuro passivo)"]
    assert describe("perf pot inf act") == ["infinitivo perfeito potencial ativo"]
    assert describe("gen ger") == ["gerúndio (genitivo)"]
    assert describe("dat ger|abl ger") == ["gerúndio (dativo e ablativo)"]
    assert describe("acc supin") == ["supino (acusativo)"]


def test_describe_nominal():
    assert describe("gen s|dat s|nom p|voc p") == [  # rosae
        "genitivo e dativo singular", "nominativo e vocativo plural"]
    assert describe("nom n s|acc m s|acc n s|voc n s") == [  # bonum
        "nominativo, acusativo e vocativo neutro singular", "acusativo masculino singular"]
    assert describe("dat m s|dat n s|abl m s|abl n s") == [  # bonō
        "dativo e ablativo masculino e neutro singular"]
    assert describe("dat m f n p|abl m f n p") == ["dativo e ablativo plural"]  # bonīs
    assert describe("nom acc m f p") == [  # iuvenēs (adjetivo)
        "nominativo e acusativo masculino e feminino plural"]
    assert describe("gen p poet") == ["genitivo plural (poético)"]  # virum
    assert describe("comp") == ["comparativo"]
    assert describe("loc s") == ["locativo singular"]
    assert describe("") == [] and describe(None) == []


def test_periphrastic():
    f = periphrastic("amātus", "ind", "perf")
    assert f[("1", "s")] == "amātus sum" and f[("3", "p")] == "amātī sunt"
    assert periphrastic("locūtus", "sub", "mqp")[("2", "p")] == "locūtī essētis"
    assert periphrastic("amātus", "ind", "pres") == {}


def test_verb_paradigm():
    rows = [
        ("amō", "1 s pres ind act"), ("amat", "3 s pres ind act"),
        ("amāvistī", "2 s perf ind act"), ("amāstī", "2 s perf ind act"),
        ("amātur", "3 s pres ind pass"),
        ("amātus + present active indicative of sum", "perf ind pass"),
        ("amāre", "pres inf act|2 s pres ind pass|2 s pres imp pass"),
        ("amārī", "pres inf pass"), ("amātus", "perf part pass"), ("amandus", "fut part pass"),
        ("amāns", "pres part act"), ("-", "pres part pass"),
        ("amandī", "gen ger"), ("amandō", "dat ger|abl ger"), ("amātū", "abl supin"),
    ]
    vp = verb_paradigm(rows)
    p = vp["pessoais"]
    assert p[("ind", "act", "perf")][("2", "s")] == ["amāvistī", "amāstī"]
    assert p[("ind", "pass", "pres")][("2", "s")] == ["amāre"]
    assert p[("imp", "pass", "pres")][("2", "s")] == ["amāre"]
    # tempos compostos, montados com o particípio perfeito + sum
    assert p[("ind", "pass", "perf")][("3", "p")] == ["amātī sunt"]
    assert p[("sub", "pass", "mqp")][("1", "s")] == ["amātus essem"]
    assert ("ind", "pass", "perf") in vp["compostos"]
    assert ("ind", "act", "perf") not in vp["compostos"]
    assert [label for label, _ in vp["nominais"]] == [
        "infinitivo presente ativo", "infinitivo presente passivo",
        "particípio presente ativo", "particípio perfeito passivo",
        "gerundivo (particípio futuro passivo)"]
    assert vp["gerundio"] == {"gen": ["amandī"], "dat": ["amandō"], "abl": ["amandō"]}
    assert vp["supino"] == {"abl": ["amātū"]}


def test_verb_paradigm_deponent():
    vp = verb_paradigm([("loquitur", "3 s pres ind"), ("locūtus", "perf part")])
    assert vp["pessoais"][("ind", "", "perf")][("3", "s")] == ["locūtus est"]


def test_nominal_paradigm():
    rows = [("bonus", "nom m s"), ("bona", "nom f s|nom n p|acc n p"),
            ("bonīs", "dat m f n p|abl m f n p")]
    t = nominal_paradigm(rows)
    assert t["generos"] == ["m", "f", "n"]
    assert t["casos"] == ["nom", "dat", "acc", "abl"]
    assert t["celulas"][("nom", "f", "s")] == ["bona"]
    assert t["celulas"][("abl", "n", "p")] == ["bonīs"]
    assert nominal_paradigm([("rosa", "nom s"), ("rosae", "gen s|nom p")])["generos"] == [""]


def test_parse_head():
    h = parse_head("amō (present infinitive amāre, perfect active amāvī, supine amātum); "
                   "first conjugation")
    assert h.parts() == ["amō", "amāre", "amāvī", "amātum"]
    assert h.text() == ("amō (infinitivo presente amāre, perfeito ativo amāvī, "
                        "supino amātum); 1ª conjugação")
    h = parse_head("rosa f (genitive rosae); first declension")
    assert (h.parts(), h.extra, h.classes) == (["rosa", "rosae"], "f.", ["1ª declinação"])
    h = parse_head("bonus (feminine bona, neuter bonum, comparative melior, superlative "
                   "optimus or optumus, adverb bene); first/second-declension adjective")
    assert h.parts() == ["bonus", "bona", "bonum"]
    assert ("superlativo", "optimus ou optumus") in h.items
    assert h.classes == ["adjetivo de 1ª/2ª declinação"]
    assert parse_head("diēs m or f (genitive diēī); fifth declension").extra == "m. ou f."
    assert parse_head("in (+ ablative)").text() == "in (+ ablativo)"
    assert parse_head("et").text() == "et"
    h = parse_head("ūnus (feminine ūna, neuter ūnum); first/second-declension adjective "
                   "(pronominal declension)")
    assert h.classes == ["adjetivo de 1ª/2ª declinação (declinação pronominal)"]
    h = parse_head("loquor (present infinitive loquī or loquier, perfect active locūtus sum); "
                   "third conjugation, deponent")
    assert h.parts() == ["loquor", "loquī ou loquier", "locūtus sum"]
    assert h.classes == ["3ª conjugação", "depoente"]
    h = parse_head("capiō (present infinitive capere, perfect active cēpī, supine captum); "
                   "third (-iō variant) conjugation")
    assert h.classes == ["3ª conjugação (variante em -iō)"]
    h = parse_head("ācer (feminine ācris, neuter ācre); third-declension three-termination "
                   "adjective")
    assert h.classes == ["adjetivo de 3ª declinação de três terminações"]
