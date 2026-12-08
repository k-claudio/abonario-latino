"""Testes do textnorm latino: dobra, palavras, esqueletos, enclíticas e termos de índice."""
from app.core.textnorm import (MAYBE, SURE, Normalizer, Rules, demacron, fold, lemma_key,
                               make_terms_lookup, normalize_token, parse_rules, skel1, skel2,
                               split_enclitic, tokenize, words)

BREVE = "\u0306"   # breve combinante (solta), como nas edições que marcam mácron e breve
MACRON = "\u0304"  # mácron combinante (solto)


def test_fold():
    assert fold("Amāvissēmus") == "amauissemus"
    assert fold("JŪVENĒS") == fold("iuvenes") == fold("Iuuenes") == "iuuenes"
    assert fold("Cæsar") == "caesar"
    assert fold("pœna") == "poena"
    assert fold("pręsens") == "praesens"
    assert fold("ſanctus") == "sanctus"
    assert fold("poëta") == "poeta"
    assert fold("ǣquor") == "aequor"
    assert fold("quàm") == "quam"
    assert fold("michī" + BREVE) == "michi"   # ī seguido de breve solta
    assert fold("Ro" + MACRON + "ma") == "roma"     # mácron solto
    assert fold("o\ufb03cium") == "officium"        # ligadura ffi de OCR


def test_demacron():
    assert demacron("Amō, amāre") == "Amo, amare"
    assert demacron("Iūlius") == "Iulius"


def test_words_and_tokenize():
    text = "Arma virumque canō, Trōiae quī prīmus ab ōrīs"
    assert words(text) == ["Arma", "virumque", "canō", "Trōiae", "quī", "prīmus", "ab", "ōrīs"]
    assert words("michī" + BREVE + " dat") == ["michī" + BREVE, "dat"]
    assert tokenize("  Rōma.") == [(2, 6, "Rōma")]
    assert words("SPQR 2024 rosa_rosae") == ["SPQR", "rosa", "rosae"]


def test_normalize_token():
    assert normalize_token("Jūlius") == "iulius"
    assert normalize_token("viden'") == "uiden"
    assert normalize_token("-que") == "que"


def test_lemma_key():
    assert lemma_key("amō") == "amo"
    assert lemma_key("sum1") == "sum"
    assert lemma_key("rēs pūblica") == "respublica"
    assert lemma_key("-que") == "que"


def test_skel1_joins_spelling_variants():
    pairs = [
        ("celum", "caelum"), ("coelum", "caelum"), ("gracia", "gratia"), ("sylva", "silva"),
        ("litera", "littera"), ("adfero", "affero"), ("conligo", "colligo"),
        ("inmortalis", "immortalis"), ("exspecto", "expecto"), ("quum", "cum"),
        ("unquam", "umquam"), ("dampnum", "damnum"), ("Kalendae", "Calendae"),
        ("hyems", "hiems"), ("hiemps", "hiems"), ("carta", "charta"), ("adquiro", "acquiro"),
        ("Juppiter", "Iupiter"), ("caussa", "causa"),
    ]
    for a, b in pairs:
        assert skel1(a) == skel1(b), (a, b)
    assert skel1("rosa") != skel1("rota")
    assert skel1("amo") != skel1("emo")


def test_skel2_is_looser():
    pairs = [("michi", "mihi"), ("nichil", "nihil"), ("maxumus", "maximus"),
             ("lubet", "libet"), ("quotidie", "cottidie"), ("seruom", "servum")]
    for a, b in pairs:
        assert skel1(a) != skel1(b), (a, b)  # a primeira camada não junta estes...
        assert skel2(a) == skel2(b), (a, b)  # ...a segunda, sim


def test_split_enclitic():
    known = {"uirum", "itaque", "ita", "bene", "plus", "uides", "siue", "si"}.__contains__
    assert split_enclitic("uirumque", known) == ("uirum", "que")
    assert split_enclitic("itaque", known) is None   # a palavra inteira é conhecida
    assert split_enclitic("bene", known) is None
    assert split_enclitic("siue", known) is None
    assert split_enclitic("plusue", known) == ("plus", "ue")
    assert split_enclitic("uidesne", known) == ("uides", "ne")
    assert split_enclitic("xyzque", known) is None    # o resto também é desconhecido


def test_parse_rules():
    text = ("!   assimilations.la\n!\nādf:āff\ncōnl:cōll\n\n"
            "!ast:a\nuom:uum\n")
    assert parse_rules(text) == [("adf", "aff"), ("conl", "coll"), ("uom", "uum")]


def test_rules_variants():
    r = Rules(assim=[("adst", "ast"), ("ads", "ass"), ("exs", "ex")],
              contr=[("asti", "auisti"), ("erunt", "euerunt"), ("uom", "uum")])
    assert r.variants("adstringo") == ["astringo", "asstringo"]
    assert r.variants("astringo") == ["adstringo"]                # no outro sentido
    assert "expecto" in r.variants("exspecto")
    assert "exspecto" in r.variants("expecto")
    assert r.variants("amasti") == ["amauisti"]
    assert r.variants("delerunt") == ["deleuerunt"]
    assert r.variants("seruom") == ["seruum"]
    assert r.variants("uom") == []                                # sem radical
    assert r.variants("rosa") == []


def test_normalizer_collatinus_rules():
    rules = Rules(assim=[("adf", "aff")], contr=[("asti", "auisti")])
    lemmas = {"affero": ("affero",), "amauisti": ("amo",)}
    n = Normalizer(lemmas, rules=rules)
    assert n.analyze("adfero") == ["adfero", "affero", SURE + "affero"]   # lema certo
    assert n.analyze("amasti") == ["amasti", "amauisti", SURE + "amo"]
    assert n.analyze("adferoque") == ["adferoque", "adfero", "affero", SURE + "affero",
                                      "que", SURE + "que"]
    assert n.analyze("affero") == ["affero", SURE + "affero"]   # conhecida: regra não entra


def _normalizer() -> Normalizer:
    lemmas = {
        "rosa": ("rosa",), "rosae": ("rosa",), "est": ("sum", "edo"), "uirum": ("uir",),
        "mihi": ("ego",), "caelum": ("caelum",), "caeli": ("caelum",), "gratia": ("gratia",),
        "itaque": ("itaque",), "nihil": ("nihil",),
    }
    return Normalizer(lemmas, {"michi": ["mihi"]})


def test_normalizer_terms():
    n = _normalizer()
    assert n.analyze("Rosae") == ["rosae", SURE + "rosa"]
    assert n.analyze("est") == ["est", MAYBE + "sum", MAYBE + "edo"]          # ambígua
    assert n.analyze("michi") == ["michi", "mihi", SURE + "ego"]              # grafia variante
    assert n.analyze("Virumque") == ["uirumque", "uirum", SURE + "uir", "que", SURE + "que"]
    assert n.analyze("itaque") == ["itaque", SURE + "itaque"]                 # não separa
    assert n.analyze("celum") == ["celum", "caelum", MAYBE + "caelum"]       # 1ª camada
    assert n.analyze("gracia") == ["gracia", "gratia", MAYBE + "gratia"]
    assert n.analyze("nichil") == ["nichil", "nihil", MAYBE + "nihil"]       # 2ª camada
    assert n.analyze("xyzzy") == ["xyzzy"]
    assert n.analyze("") == []
    assert n.terms_for_text("Rosae est.") == ["rosae", "0rosa", "est", "1sum", "1edo"]


def test_respell_gives_up_when_too_ambiguous():
    forms = {f: (f,) for f in ("pena", "penna", "poena", "paena", "paenna")}
    assert Normalizer(forms, max_cands=4).respell("poenna") == []
    assert Normalizer(forms, max_cands=5).respell("poenna") == list(forms)


def test_make_terms_lookup():
    table = {"uirumque": "uirumque uirum 0uir que 0que"}
    terms = make_terms_lookup(table.get)
    assert terms("Virumque") == ["uirumque", "uirum", "0uir", "que", "0que"]
    assert terms("Rōma") == ["roma"]
