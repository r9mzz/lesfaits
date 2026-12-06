# -*- coding: utf-8 -*-
"""Mesure des dates complètes (06/12) : elle relève, elle ne décide rien.

Run du 06/12 : deux brèves rejetées après trois passes de fact-check pour une
année réécrite (source « 22 mai 2025 », brève « 2026 »). L'ancrage vérifie
chaque nombre séparément et laisse passer ce décalage. La mesure le relève ;
l'innocuité sur le texte publié est verrouillée par test_ancrage_mesure.py.

Importe les fonctions RÉELLES de pipeline.py. Aucun réseau, aucun jeton.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pipeline as P  # noqa: E402

OMS = ("Organisation mondiale de la santé, 04-11-2026. L'épidémie a été déclarée "
       "le 22 mai 2025 dans la province du Kasaï. " * 4)


def test_formats_reconnus():
    d = P._dates_completes("le 1er juin 2025, le 08/07/2025, le 2026-11-04, "
                           "le 3 décembre 2026")
    assert d == {(1, 6, 2025), (8, 7, 2025), (4, 11, 2026), (3, 12, 2026)}


def test_annee_decalee_relevee_alors_que_2026_figure_dans_la_source():
    assert P._dates_non_portees("Déclarée le 22 mai 2026.", [OMS]) == ["22/05/2026"]


def test_date_exacte_dans_un_autre_format_non_relevee():
    assert P._dates_non_portees("Déclarée le 22/05/2025.", [OMS]) == []


def test_phrase_sans_date_complete_ignoree():
    assert P._dates_non_portees("Déclarée en mai, il y a 17 mois.", [OMS]) == []
    assert P._dates_non_portees("Depuis 2025, 390 décès.", [OMS]) == []


def test_dates_impossibles_ignorees():
    assert P._dates_completes("version 45/13/2026 et 2026-13-40") == set()


if __name__ == "__main__":
    test_formats_reconnus()
    test_annee_decalee_relevee_alors_que_2026_figure_dans_la_source()
    test_date_exacte_dans_un_autre_format_non_relevee()
    test_phrase_sans_date_complete_ignoree()
    test_dates_impossibles_ignorees()
    print("OK — test_dates_mesure.py")
