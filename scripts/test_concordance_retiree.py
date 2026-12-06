# -*- coding: utf-8 -*-
"""Aucune page publiée n'affiche « ✓ Sources concordantes » (retiré le 31/07,
corrigé rétroactivement le 06/12 sur 156 pages). Aucun réseau."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import patch_retirer_concordance as P  # noqa: E402


def test_retrait_cible_et_idempotent():
    html = f'<div>a{P.BALISE}b</div>'
    sortie, n = P.retirer(html)
    assert (sortie, n) == ("<div>ab</div>", 1)
    assert P.retirer(sortie) == (sortie, 0)


def test_aucune_page_publiee_ne_porte_la_mention():
    restantes = [f.name for f in (P.RACINE / "articles").glob("*.html")
                 if "Sources concordantes" in f.read_text(encoding="utf-8")]
    assert not restantes, restantes[:5]


if __name__ == "__main__":
    test_retrait_cible_et_idempotent()
    test_aucune_page_publiee_ne_porte_la_mention()
    print("OK — test_concordance_retiree.py")
