# -*- coding: utf-8 -*-
"""Le signal « en direct » de l'accueil ne ment pas sur la fraîcheur (06/12).

L'accueil animait un point vert devant « Dernière publication : 14 août » en
décembre, et promettait « 2× créneaux de publication par jour ». Fonction
RÉELLE de pipeline.py, aucun réseau."""
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pipeline as P  # noqa: E402

MAINTENANT = datetime(2026, 12, 6, 12, 0)


def test_publication_de_la_veille_est_recente():
    assert P._publication_recente("5 décembre 2026, 18h05", maintenant=MAINTENANT)


def test_publication_d_aout_ne_l_est_pas():
    assert not P._publication_recente("14 août 2026, 15h40", maintenant=MAINTENANT)


def test_date_illisible_ou_future_jamais_recente():
    assert not P._publication_recente("", maintenant=MAINTENANT)
    assert not P._publication_recente("31 février 2026, 10h00", maintenant=MAINTENANT)
    assert not P._publication_recente("7 décembre 2026, 10h00", maintenant=MAINTENANT)


def test_accueil_ne_promet_plus_de_cadence():
    src = Path(P.__file__).read_text(encoding="utf-8")
    assert "créneaux de publication par jour" not in src


if __name__ == "__main__":
    test_publication_de_la_veille_est_recente()
    test_publication_d_aout_ne_l_est_pas()
    test_date_illisible_ou_future_jamais_recente()
    test_accueil_ne_promet_plus_de_cadence()
    print("OK — test_fraicheur_accueil.py")
