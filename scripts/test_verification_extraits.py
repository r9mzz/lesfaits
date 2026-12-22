# -*- coding: utf-8 -*-
"""Le fact-check et le correcteur lisent le texte des sources (21/12).

Verrouille des propriétés, pas des valeurs : le texte part dans les DEUX
prompts, numéroté comme les [n] ; il ne fuit pas d'un article au suivant ;
l'ancrage est rejoué après la correction.
"""
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
os.environ.setdefault("GROQ_API_KEY", "test")
import verification_legacy as V

prompts = []
REPONSE = {"conforme": True, "problemes": []}
V._llm_call = lambda prompt, max_tokens=0: (prompts.append(prompt), json.dumps(REPONSE))[1]
V._log = lambda *a, **k: None
V.GROQ_KEYS = ["test"]
V.fenetre_du_modele = lambda *a, **k: 500_000

art = {"slug": "x", "titre": "T", "resume": "R", "corps": {"faits": "Il y a 41 cas [2]."},
       "sources": [{"institution": "A", "titre": "a", "url": "https://a.fr/un"},
                   {"institution": "B", "titre": "b", "url": "https://www.b.fr/deux"}]}
extraits = [{"url": "http://b.fr/deux?utm=1", "titre": "b", "texte": "MARQUEUR-B 41 cas"},
            {"url": "https://c.fr/trois", "titre": "c", "texte": "MARQUEUR-C"}]

V.verifier_article(dict(art), "breve", extraits=extraits)
assert "MARQUEUR-B" in prompts[-1] and "MARQUEUR-C" in prompts[-1], "détection sans les sources"
assert re.search(r"\[2\][^\n]*\n<<<\nMARQUEUR-B", prompts[-1]), "l'extrait ne porte pas son [n]"
assert re.search(r"non citée\][^\n]*\n<<<\nMARQUEUR-C", prompts[-1])

V.corriger(dict(art), {"problemes": [], "controle": ["MARQUEUR-CTRL"]}, "breve")
assert "MARQUEUR-B" in prompts[-1], "correcteur sans les sources"
assert "MARQUEUR-CTRL" not in prompts[-1], "le correcteur reçoit la relecture du juge"

V.verifier_article(dict(art), "breve")
assert "MARQUEUR" not in prompts[-1], "les extraits du sujet précédent ont fui"

# Quelle que soit la fenêtre, prompt + réponse réservée n'en débordent jamais.
gros = [{"url": f"https://s{i}.fr/x", "titre": "s", "texte": "z" * 9000} for i in range(8)]
for fenetre in (12_000, 20_000, 500_000):
    V.fenetre_du_modele = lambda *a, _f=fenetre, **k: _f
    V.verifier_article(dict(art), "breve", extraits=gros)
    assert len(prompts[-1]) / V._CHARS_PAR_TOKEN < fenetre - 4000, fenetre
assert prompts[-1].count("z" * 9000) == 8, "extraits coupés alors que la fenêtre est large"

source = (Path(__file__).parent / "pipeline.py").read_text(encoding="utf-8")
verdict = source.index("art, statut_verif = verifier_article(")
assert "extraits=" in source[verdict:verdict + 500], "le pipeline ne transmet pas les extraits"
enveloppe = (Path(__file__).parent / "run_pipeline.py").read_text(encoding="utf-8")
assert "ancrer_article(art, extra, contenu_origine=content," in enveloppe, (
    "l'ancrage n'est plus rejoué après correction, ou l'est sans l'article d'origine")

# Date du fait : retenue seulement si la citation existe dans un extrait.
from datetime import date
V._JOUR_REFERENCE[0] = date(2026, 12, 21)
V._EXTRAITS_COURANTS[:] = [{"url": "u", "texte": "Publié le 18 juin 2026 par l'équipe."}]
assert V.age_evenement({"date_evenement": "2026-06-18", "date_evenement_extrait": "publié le 18 JUIN 2026"}) == 186
assert V.age_evenement({"date_evenement": "2026-06-18", "date_evenement_extrait": "Paru le 18 juin 2026"}) is None
assert V.age_evenement({"date_evenement": "2026-12", "date_evenement_extrait": "le 18 juin 2026"}) == -10
assert V.age_evenement({"date_evenement": "", "date_evenement_extrait": ""}) is None
assert V.age_evenement({"date_evenement": "2026-13-40", "date_evenement_extrait": "18 juin 2026"}) is None

# Branché : un fait de juin donné en décembre est refusé même si tout est « conforme »,
# et une date récente ne change rien au verdict.
def _rapport(jour, passage):
    return {"conforme": True, "problemes": [], "date_evenement": jour, "date_evenement_extrait": passage}
_detecter, _cles, _journal = V.detecter, V.GROQ_KEYS, V._log
V.GROQ_KEYS, V._log = ["x"], lambda *a, **k: None
_src = [{"url": "u", "texte": "Publié le 18 juin 2026 par l'équipe, repris le 20 décembre 2026."}]
V.detecter = lambda *a, **k: _rapport("2026-06-18", "le 18 juin 2026")
assert V.verifier_article({"slug": "s"}, "breve", extraits=_src)[1] == "rejete_qualite"
V.detecter = lambda *a, **k: _rapport("2026-12-20", "le 20 décembre 2026")
assert V.verifier_article({"slug": "s"}, "breve", extraits=_src)[1] == "conforme_du_premier_coup"
# Entre 15 et 30 jours : la date doit être dans le titre ou le chapeau.
_src2 = [{"url": "u", "texte": "Bulletin du 26 novembre 2026."}]
V.detecter = lambda *a, **k: _rapport("2026-11-26", "Bulletin du 26 novembre 2026")
assert V.verifier_article({"slug": "s", "resume": ["Les virus circulent."]}, "breve", extraits=_src2)[1] == "rejete_qualite"
assert V.verifier_article({"slug": "s", "resume": ["Le 26 novembre, le bulletin."]}, "breve",
                          extraits=_src2)[1] == "conforme_du_premier_coup"

# Second lecteur : appelé seulement si la passe 2 n'a pas prouvé de date, sur SON
# modèle, et ni sa panne ni son passage ne touchent au vérificateur principal.
import modele_fournisseur as F
_second, _appel, vus = F.modele_second_lecteur, V._llm_call, []
F.modele_second_lecteur = lambda env=None: "autre/modele"
V._llm_call = lambda prompt, max_tokens=0: (vus.append(V.GROQ_MODEL), json.dumps(_rapport("2026-06-18", "le 18 juin 2026")))[1]
_principal = V.GROQ_MODEL
V.detecter = lambda *a, **k: _rapport("2026-12-20", "le 20 décembre 2026")
assert V.verifier_article({"slug": "s"}, "breve", extraits=_src)[1] == "conforme_du_premier_coup" and not vus
V.detecter = lambda *a, **k: _rapport("", "")
assert V.verifier_article({"slug": "s"}, "breve", extraits=_src)[1] == "rejete_qualite"
assert vus == ["autre/modele"] and V.GROQ_MODEL == _principal
def _panne(prompt, max_tokens=0):
    vus.append("panne")
    raise RuntimeError("Groq 404: absent")
V._llm_call = _panne
for _ in range(2):
    assert V.verifier_article({"slug": "s"}, "breve", extraits=_src)[1] == "conforme_du_premier_coup"
assert vus.count("panne") == 1 and V.GROQ_MODEL == _principal and V.GROQ_KEYS == ["x"]
F.modele_second_lecteur, V._llm_call, V._SECOND_LECTEUR_COUPE[0] = _second, _appel, False

V.detecter, V.GROQ_KEYS, V._log, V._JOUR_REFERENCE[0] = _detecter, _cles, _journal, None

import pipeline as P
for u in ("https://news.google.com/stories/abc123", "https://www.1001rss.com/article/46651"):
    assert not P._est_source_citables(u), f"agrégateur citable : {u}"
assert P._est_source_citables("https://www.lemonde.fr/idees/article/x")
assert P._media_name_from_url("https://ansm.sante.fr/actualites/x") == "ANSM"
assert P._media_name_from_url("https://www.bretagne.ars.sante.fr/x") == "ARS"
assert P._media_name_from_url("https://fr.euronews.com/x") == P._media_name_from_url("https://euronews.com/x")
print("OK — test_verification_extraits.py")
