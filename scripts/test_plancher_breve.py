# -*- coding: utf-8 -*-
"""La breve n'a plus de plancher de MOTS, et garde son plancher de SOURCES.

Mesure qui a motive la bascule, run 46237882481 (36 sujets, 54 generations) :
sur 11 rejets « matiere », 5 breves etaient bien sourcees et ne mouraient que
sur 3 a 12 mots manquants — 88 mots pour 8 sources citees, 97 pour 3, 95 / 91 /
75 pour 2. Le plancher de 100 mots datait de l'epoque ou la relance
d'etoffement comblait l'ecart ; depuis que l'etoffement est coupe en mode
breves, il ne protege plus rien et jette du texte entierement ancre.

Ce test verrouille une PROPRIETE, jamais une valeur (defaut recense sept fois
dans ce depot) : il n'ecrit nulle part « plancher == 0 », il verifie qu'une
breve courte et bien sourcee n'est plus recalee sur sa longueur, et qu'une
breve mono-source l'est toujours.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("BREVES_UNIQUEMENT", "1")

import pipeline as P  # noqa: E402

ECHECS = []


def verifier(label, condition, detail=""):
    if condition:
        print(f"  OK   {label}")
    else:
        print(f"  ECHEC {label}  {detail}")
        ECHECS.append(label)


def main() -> int:
    seuils = P.SEUILS_FORMAT["breve"]

    print("1. la longueur d'une breve ne peut plus la faire rejeter")
    # Le seuil de relance est cible - (cible - plancher) = plancher.
    tolerance = seuils["cible"] - seuils["plancher"]
    seuil_relance = seuils["cible"] - tolerance
    verifier("aucune breve non vide n'est sous le seuil de longueur",
             seuil_relance <= 0,
             f"seuil_relance={seuil_relance}")
    for mots in (75, 88, 91, 95, 97):
        verifier(f"une breve de {mots} mots passe la longueur",
                 mots >= seuil_relance and mots > 0)

    print("2. le plancher de SOURCES est intact — decision de Romeo, 27/11")
    verifier("deux sources distinctes restent exigees",
             seuils["sources"] == 2, f"sources={seuils['sources']}")
    verifier("une breve a 1 source reste insuffisante",
             1 < seuils["sources"])

    print("3. la cible du prompt n'a pas bouge")
    # On demande toujours 130 mots au redacteur : retirer le plancher ne doit
    # pas se lire comme « ecris plus court », seulement comme « on ne jette
    # plus ce qui est court et bien etaye ».
    verifier("la cible reste largement au-dessus du seuil de rejet",
             seuils["cible"] >= 100)

    print("4. l'article long n'est PAS touche")
    verifier("le plancher de l'article reste 350 mots",
             P.SEUILS_FORMAT["article"]["plancher"] == 350,
             str(P.SEUILS_FORMAT["article"]["plancher"]))
    verifier("l'article garde 3 sources",
             P.SEUILS_FORMAT["article"]["sources"] == 3)

    print("5. le cas degenere reste rejete")
    # Un texte vide n'est pas une breve courte : il n'y a rien a publier. La
    # condition du pipeline porte explicitement `mots == 0`.
    import inspect
    src = inspect.getsource(P)
    verifier("le pipeline teste encore le texte vide",
             "mots == 0" in src)

    print()
    if ECHECS:
        print(f"{len(ECHECS)} echec(s) : {ECHECS}")
        return 1
    print("Tout est conforme.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
