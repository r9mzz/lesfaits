# -*- coding: utf-8 -*-
"""Le sourcing garde les reprises du même fait, pas la même dépêche deux fois."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("GROQ_API_KEY", "x")
from pipeline import (_texte_quasi_identique, _mots_evenement,  # noqa: E402
                      _empreinte_texte)

DEPECHE = ("Le Costa Rica a refoulé la rapporteuse spéciale des Nations unies sur les "
           "droits humains à son arrivée à l'aéroport de San José. Les autorités "
           "justifient la décision par des liens avec des actes terroristes. L'ONU "
           "s'est déclarée préoccupée par ce refoulement. ")
REPRISE = ("Arrivée à San José, la rapporteuse spéciale de l'ONU n'a pas été autorisée "
           "à entrer sur le territoire costaricien. Le gouvernement invoque un "
           "soupçon de liens terroristes, que les Nations unies contestent, disant "
           "leur inquiétude devant une mesure sans précédent. ")


def test_la_meme_depeche_republiee_compte_pour_une_source():
    assert _texte_quasi_identique(DEPECHE, DEPECHE)
    assert _texte_quasi_identique(DEPECHE, DEPECHE + "Lire aussi notre analyse.")


def test_deux_redactions_sur_le_meme_fait_comptent_pour_deux():
    """C'est la corroboration cherchée : titres proches, textes différents."""
    assert not _texte_quasi_identique(DEPECHE, REPRISE)


def test_un_texte_trop_court_reste_deduplique_par_prudence():
    assert _texte_quasi_identique("Trois mots ici", DEPECHE)


def test_le_meme_evenement_est_reconnu_par_les_mots_du_titre():
    sujet = "Le Costa Rica refoule la rapporteuse de l'ONU sur les droits humains"
    reprise = "La rapporteuse spéciale refoulée par le Costa Rica, l'ONU préoccupée"
    autre = "Nouvelle fuite de données au Danemark"
    assert len(_mots_evenement(sujet) & _mots_evenement(reprise)) >= 3
    assert len(_mots_evenement(sujet) & _mots_evenement(autre)) < 3


def test_empreinte_vide_sur_texte_minuscule():
    assert _empreinte_texte("") == set()


if __name__ == "__main__":
    n = 0
    for nom, fn in sorted(globals().items()):
        if nom.startswith("test_"):
            fn(); n += 1; print(f"  OK {nom}")
    print(f"{n} tests OK")
