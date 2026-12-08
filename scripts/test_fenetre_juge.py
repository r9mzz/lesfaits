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


def test_le_seuil_du_meme_fait_ne_depasse_pas_la_mediane_mesuree():
    """Le drapeau _meme_fait decide quelles sources le juge voit.

    Propriete verrouillee, pas une valeur : le seuil ne doit jamais etre
    AU-DESSUS du recouvrement median des sources REELLEMENT citees par les
    articles publies. Ces sources traitent par construction le meme fait que
    le titre : ce sont les vrais positifs. Un seuil au-dessus de leur mediane
    elimine la majorite de la couverture d'un evenement et met la fenetre du
    juge a k=0 -- ce qui est arrive au run 47858002471 avec un seuil de 3
    (il ne reconnaissait que 44,2 % des sources reelles).

    Le test se remesure sur le corpus a chaque execution : il reste vrai
    quand le corpus change, au lieu de figer 2.
    """
    import re
    import statistics

    import pipeline as P

    seuil = _seuil_du_meme_fait()
    recouvrements = _recouvrements_du_corpus(P, re)
    if len(recouvrements) < 100:
        return  # corpus trop mince pour mesurer : on ne conclut pas
    mediane = statistics.median(recouvrements)
    assert seuil <= mediane, (
        f'seuil _meme_fait = {seuil} alors que le recouvrement median des '
        f'sources reellement citees vaut {mediane} '
        f'(n={len(recouvrements)}). Un seuil au-dessus de la mediane des '
        f'vrais positifs vide la fenetre du juge.')


def test_le_meme_fait_ne_sert_qu_a_ordonner():
    """Il n'accepte ni ne rejette : baisser le seuil ne desserre rien.

    Si un jour _meme_fait servait a ecarter une source, le seuil deviendrait
    un garde-fou et le test precedent autoriserait a le desserrer. On
    verrouille donc l'invariant qui rend cette baisse legitime.
    """
    import inspect

    import pipeline as P

    src = inspect.getsource(P)
    for ligne in src.splitlines():
        nu = ligne.strip()
        if '_meme_fait' not in nu or nu.startswith('#'):
            continue
        # Un filtre de SELECTION se reconnait a ce qu'il saute ou rejette.
        assert not nu.startswith('continue'), nu
        interdits = ('raise ', 'rejet', 'REJET', 'ecarte', 'exclu')
        assert not any(m in nu for m in interdits), (
            f'_meme_fait semble servir a ecarter une source : {nu}')


def _seuil_du_meme_fait() -> int:
    """Lit le seuil dans le code reel, sans le recopier."""
    import inspect
    import re

    import pipeline as P

    src = inspect.getsource(P)
    i = src.index('"_meme_fait": len(_mots_evenement')
    m = re.search(r'_mots_sujet\)\s*>=\s*(\d+)', src[i:i + 400])
    assert m, 'seuil du _meme_fait introuvable dans pipeline.py'
    return int(m.group(1))


def _recouvrements_du_corpus(P, re):
    """Recouvrement titre/source sur les articles publies."""
    from pathlib import Path

    racine = Path(__file__).resolve().parent.parent / 'articles'
    boiler = ('Sources :', 'Garde-fous', 'Fact-check', 'Notre r',
              'Methodo', 'Méthodo')
    out = []
    for f in sorted(racine.glob('*.html')):
        h = f.read_text(encoding='utf-8', errors='replace')
        m = re.search(r'<title>(.*?)</title>', h, re.S)
        if not m:
            continue
        titre = re.sub(r'\s*[—|]\s*Les Faits.*$', '',
                       re.sub(r'<[^>]+>', '', m.group(1))).strip()
        mots = P._mots_evenement(titre)
        if not mots:
            continue
        bloc = h.split('SOURCES')[-1]
        for li in re.findall(r'<li[^>]*>(.*?)</li>', bloc, re.S)[:12]:
            txt = re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', li)).strip()
            if not txt or ' · ' not in txt:
                continue
            if any(txt.startswith(b) for b in boiler):
                continue
            parts = txt.split(' · ')
            titre_src = parts[1] if len(parts) > 1 else txt
            out.append(len(P._mots_evenement(titre_src) & mots))
    return out


if __name__ == "__main__":
    test_les_candidats_entrent_dans_les_dix_premiers()
    test_aucune_source_ajoutee_ni_retiree()
    test_ordre_de_qualite_conserve_dans_chaque_groupe()
    test_sans_candidat_l_ordre_ne_change_pas()
    test_la_liste_d_origine_n_est_pas_modifiee()
    test_le_seuil_du_meme_fait_ne_depasse_pas_la_mediane_mesuree()
    test_le_meme_fait_ne_sert_qu_a_ordonner()
    print("OK — test_fenetre_juge.py")
