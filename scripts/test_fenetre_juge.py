# -*- coding: utf-8 -*-
"""Fenêtre du juge de pertinence : les candidats au MÊME ÉVÉNEMENT sont jugés.

Mesure du run du 06/12 (07h26 UTC) : 36 sujets, 23 rejetés avant génération
sur « 0 ou 1 source traite le sujet précis », avec 35 à 77 sources trouvées.
Le juge ne lit que les JUGE_SOURCES_MAX premières, triées par qualité de
domaine : 35 sujets sur 36 ne lui ont soumis que des pages institutionnelles.

Importe la fonction RÉELLE de pipeline.py, jamais une copie.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from pipeline import _fenetre_du_juge as fenetre  # noqa: E402


def _lot():
    # 12 primaires générales d'abord (ordre de qualité de l'appelant), puis
    # deux articles de presse sur l'événement et une reprise de la veille.
    lot = [{"url": f"https://gouv.fr/p{i}"} for i in range(12)]
    lot.append({"url": "https://presse.fr/a", "_meme_fait": True})
    lot.append({"url": "https://blog.fr/b"})
    lot.append({"url": "https://presse.fr/c", "_meme_fait": True})
    lot.append({"url": "https://veille.fr/d", "_reprise_veille": True})
    return lot


def test_les_candidats_entrent_dans_les_dix_premiers():
    out = fenetre(_lot())
    tete = {s["url"] for s in out[:10]}
    assert {"https://presse.fr/a", "https://presse.fr/c",
            "https://veille.fr/d"} <= tete


def test_aucune_source_ajoutee_ni_retiree():
    lot = _lot()
    out = fenetre(lot)
    assert sorted(s["url"] for s in out) == sorted(s["url"] for s in lot)
    assert len(out) == len(lot)


def test_ordre_de_qualite_conserve_dans_chaque_groupe():
    out = fenetre(_lot())
    assert [s["url"] for s in out[:3]] == [
        "https://presse.fr/a", "https://presse.fr/c", "https://veille.fr/d"]
    assert [s["url"] for s in out[3:15]] == [f"https://gouv.fr/p{i}" for i in range(12)]
    assert out[-1]["url"] == "https://blog.fr/b"


def test_sans_candidat_l_ordre_ne_change_pas():
    lot = [{"url": f"https://x.fr/{i}"} for i in range(5)]
    assert fenetre(lot) == lot


def test_la_liste_d_origine_n_est_pas_modifiee():
    lot = _lot()
    avant = [s["url"] for s in lot]
    fenetre(lot)
    assert [s["url"] for s in lot] == avant


if __name__ == "__main__":
    test_les_candidats_entrent_dans_les_dix_premiers()
    test_aucune_source_ajoutee_ni_retiree()
    test_ordre_de_qualite_conserve_dans_chaque_groupe()
    test_sans_candidat_l_ordre_ne_change_pas()
    test_la_liste_d_origine_n_est_pas_modifiee()
    print("OK — test_fenetre_juge.py")
