# -*- coding: utf-8 -*-
"""Le compte de sources affiche doit egaler les sources REELLEMENT rendues.

Defaut rejoue DEUX fois dans ce depot, et visible par le lecteur :

  30/10  le motif cherchait `<li>` alors que les notes sont `<li id="source-n">`
  09/12  le motif exigeait `class` en PREMIER attribut du conteneur, alors que
         le rendu ecrit `<section aria-label="Sources" class="sources">`

Les deux fois, l'echec du motif n'a pas ete signale : le code a ecrit ZERO.
La breve du CHU de Bordeaux (run 48289103494) citait 6 sources et l'index a
enregistre `nb_sources: 0` ; les cartes affichaient « 0 sources ».

On verrouille donc deux PROPRIETES, pas un motif :
  1. le compte lu dans un rendu reel egale le nombre de sources rendues ;
  2. un rendu illisible ne vaut JAMAIS zero quand des sources existent.

Importe la fonction REELLE de pipeline.py, jamais une copie.
"""
from __future__ import annotations

import inspect
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pipeline as P  # noqa: E402

echecs: list[str] = []


def verifier(nom: str, condition: bool, detail: str = "") -> None:
    if condition:
        print(f"  OK   {nom}")
    else:
        print(f"  ECHEC {nom}  {detail}")
        echecs.append(nom)


def _compteur_du_code():
    """Extrait le motif de comptage utilise en PRODUCTION, sans le recopier."""
    src = inspect.getsource(P.generer_article)
    m = re.search(r"real_nb = len\(re\.findall\(r'([^']+)', html\)\)", src)
    assert m, "motif de comptage des sources introuvable dans generer_article"
    return m.group(1)


MOTIF = _compteur_du_code()

print("1. Le compte egale les sources rendues, quel que soit l'ordre des attributs")

# Rendus reels rencontres en production. L'ordre des attributs du conteneur a
# change une fois et a suffi a casser le controle : on le fait donc varier.
RENDUS = {
    "conteneur avec aria-label avant class (rendu du 09/12)":
        '<section aria-label="Sources" class="sources"><h3>SOURCES</h3><ol>'
        '<li id="source-1">a</li><li id="source-2">b</li>'
        '<li id="source-3">c</li></ol></section>',
    "conteneur avec class en premier (ancien rendu)":
        '<section class="sources" aria-label="Sources"><ol>'
        '<li id="source-1">a</li><li id="source-2">b</li></ol></section>',
    "conteneur en div":
        '<div class="sources"><ol><li id="source-1">a</li></ol></div>',
    "attributs supplementaires sur le li":
        '<section class="sources"><ol>'
        '<li class="src" id="source-1" data-x="1">a</li>'
        '<li class="src" id="source-2">b</li></ol></section>',
}

for nom, html in RENDUS.items():
    attendu = html.count("id=\"source-")
    compte = len(re.findall(MOTIF, html))
    verifier(nom, compte == attendu, f"compte {compte}, attendu {attendu}")

print()
print("2. Un rendu illisible ne vaut jamais zero")
src_art = inspect.getsource(P.generer_article)
verifier("le code refuse d'ecrire 0 quand des sources existent",
         "if real_nb == 0 and _declare > 0:" in src_art,
         "rien ne protege contre l'ecrasement par zero")
verifier("le compte declare sert de repli",
         "real_nb = _declare" in src_art,
         "aucun repli sur le tableau de sources")
verifier("l'anomalie est journalisee et non silencieuse",
         "compte illisible" in src_art,
         "un echec de lecture passerait inapercu")

print()
print("3. Le motif ne depend pas du CONTENEUR")
# C'est ce qui l'a casse deux fois : le conteneur et ses attributs.
verifier("le motif ne mentionne ni section ni div ni class",
         not any(x in MOTIF for x in ("section", "div", "class=")),
         f"motif dependant du conteneur : {MOTIF}")
verifier("le motif vise les ancres de notes numerotees",
         "source-" in MOTIF,
         f"motif : {MOTIF}")

print()
print("=" * 70)
if echecs:
    print(f"ECHEC - {len(echecs)} test(s) : " + ", ".join(echecs))
    sys.exit(1)
print("Tous les tests passent.")
