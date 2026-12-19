# -*- coding: utf-8 -*-
"""Rejet « événement ancien » quand TOUTES les sources sont datées de plus de 30 jours.

Cas d'origine (19/12) : la brève « Budget 2027 : amendement UDR » publiée le
16/12 sur un amendement du 4 octobre et un rapport de mai 2026. Bords : une source
non datée, datée de l'année seule, ou récente → aucune décision.
"""
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pipeline as P  # noqa: E402

J = date(2026, 12, 16)
f = P.sources_toutes_anciennes

# Cas réel : amendement du 4 octobre + rapport de mai → rejet
udr = {"sources": [{"date": "2026-10-04"}, {"date": "2026-05"}]}
assert f(udr, J) == "73 jours", f(udr, J)
# Formats français et « 1er »
assert f({"sources": [{"date": "1er septembre 2026"}, {"date": "mai 2026"}]}, J)

# Une source récente suffit à ne rien décider (Cerballiance, grippe…)
assert f({"sources": [{"date": "2026-10-04"}, {"date": "16 décembre 2026"}]}, J) == ""
# Année seule : indécidable (Cour des comptes européenne, rapport « 2026 »)
assert f({"sources": [{"date": "2026"}, {"date": "2023-05-01"}, {"date": "2021-01-01"}]}, J) == ""
# Source non datée : indécidable (France Vaccins)
assert f({"sources": [{"date": "2026-10-04"}, {"titre": "x"}]}, J) == ""
# Le mois en cours n'est pas « ancien » : fin du mois dans le futur
assert f({"sources": [{"date": "2026-12"}]}, J) == ""
# Exactement 30 jours : pas encore ancien
assert f({"sources": [{"date": "2026-11-16"}]}, J) == ""
# Rien à juger, entrée invalide : ne lève jamais
assert f({}, J) == "" and f({"sources": None}, J) == "" and f({"sources": ["x"]}, J) == ""

print("OK — toutes les sources anciennes → rejet ; une seule récente, non datée ou à l'année → rien")
