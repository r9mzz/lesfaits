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

V.corriger(dict(art), {"problemes": []}, "breve")
assert "MARQUEUR-B" in prompts[-1], "correcteur sans les sources"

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
assert "ancrer_article(art, extra)" in enveloppe, "l'ancrage n'est plus rejoué après correction"

import pipeline as P
for u in ("https://news.google.com/stories/abc123", "https://www.1001rss.com/article/46651"):
    assert not P._est_source_citables(u), f"agrégateur citable : {u}"
assert P._est_source_citables("https://www.lemonde.fr/idees/article/x")
assert P._media_name_from_url("https://ansm.sante.fr/actualites/x") == "ANSM"
assert P._media_name_from_url("https://www.bretagne.ars.sante.fr/x") == "ARS"
assert P._media_name_from_url("https://fr.euronews.com/x") == P._media_name_from_url("https://euronews.com/x")
print("OK — test_verification_extraits.py")
