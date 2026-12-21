# -*- coding: utf-8 -*-
"""Rejet « source non lue » : le chapeau doit venir d'un texte lu, pas d'un titre.

Cas d'origine (21/12) : une brève bâtie sur le titre d'une tribune du Monde, avec
une page générale du Sénat citée à côté. Textes ci-dessous inventés pour le test.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pipeline as P  # noqa: E402

f = P.chapeau_sans_source_lue
REMPLI = " Le règlement intérieur prévoit une séance hebdomadaire ouverte au public." * 15
art = {"titre": "Trois économistes refusent la tronçonneuse budgétaire",
       "resume": ["Une tribune de trois économistes affirme que l'assainissement ne passera pas par la tronçonneuse."],
       "sources": [{"url": "https://www.journal.fr/idees/tribune"}, {"url": "https://www.assemblee.fr/travaux"}]}
titre_seul = {"url": "https://www.journal.fr/idees/tribune",
              "snippet": "Trois économistes : l'assainissement budgétaire ne passera pas par la tronçonneuse, tribune."}
hors_sujet = {"url": "https://www.assemblee.fr/travaux", "snippet": REMPLI}
article_lu = {"url": "https://journal.fr/idees/tribune?x=1", "snippet": titre_seul["snippet"] + REMPLI}

assert f(art, [titre_seul, hors_sujet]), "bâtie sur un titre : doit être refusée"
assert f(art, []), "aucune source fournie : doit être refusée"
assert f(art, [article_lu, hors_sujet]) == "", "article lu en entier : doit passer"
# Un texte lu mais NON cité ne compte pas : le lecteur ne pourrait pas remonter au fait.
assert f(art, [titre_seul, hors_sujet, {"url": "https://autre.fr/a", "snippet": article_lu["snippet"]}])
# L'article d'origine reçu en entier par le rédacteur compte.
assert f(art, [titre_seul, hors_sujet], article_lu["snippet"]) == ""
# Rien à juger, entrée invalide : ne lève jamais.
assert f({}, []) == "" and f({"titre": "Tribune économistes", "sources": ["x"]}, ["y"]) in ("", "0 %")
source = Path(P.__file__).read_text(encoding="utf-8")
assert "chapeau_sans_source_lue(art, extra, content)" in source, "garde non branché"
print("OK — chapeau tiré d'un titre → rejet ; tiré d'un texte lu et cité → rien")
