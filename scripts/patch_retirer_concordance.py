# -*- coding: utf-8 -*-
"""Retire « ✓ Sources concordantes » des articles déjà publiés.

La mention a été retirée du gabarit le 31/07 (revue éditoriale externe) :
elle s'affichait dès qu'un article avait une source, sans qu'aucune
concordance n'ait jamais été mesurée. Neuf médias qui relaient le même
rapport ne sont pas neuf confirmations indépendantes.

Mais `pipeline.py --rebuild` ne régénère pas le HTML des articles déjà
publiés (voir « Pièges connus » dans CLAUDE.md). Constat du 06/12 :
156 pages en ligne affichaient encore cette affirmation.

Le patch est ciblé : il ne retire que la balise exacte produite par l'ancien
gabarit, rien d'autre. Il est idempotent. `--verifier` sort en code 1 si une
page porte encore la mention, sans rien écrire.

    python scripts/patch_retirer_concordance.py            # applique
    python scripts/patch_retirer_concordance.py --verifier # contrôle seul
"""
from __future__ import annotations

import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
BALISE = '<span class="art__verify-item">✓ Sources concordantes</span>'


def retirer(html: str) -> tuple[str, int]:
    """Retourne (html corrigé, nombre de balises retirées)."""
    n = html.count(BALISE)
    return (html.replace(BALISE, ""), n) if n else (html, 0)


def main(argv: list[str]) -> int:
    verifier = "--verifier" in argv
    dossier = RACINE / "articles"
    restantes, modifiees = [], 0
    for f in sorted(dossier.glob("*.html")):
        html = f.read_text(encoding="utf-8")
        nouveau, n = retirer(html)
        if not n:
            continue
        if verifier:
            restantes.append(f.name)
            continue
        f.write_text(nouveau, encoding="utf-8")
        modifiees += 1
    if verifier:
        if restantes:
            print(f"{len(restantes)} page(s) affichent encore « Sources concordantes »")
            return 1
        print("OK — aucune page n'affiche « Sources concordantes »")
        return 0
    print(f"{modifiees} page(s) corrigée(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
