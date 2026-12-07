# -*- coding: utf-8 -*-
"""Les chiffres d'une phrase viennent d'UNE SEULE source (01/12).

Mandat de Roméo : « qu'il n'y ait pas de trucs faux ». Le défaut réel, sur une
brève produite le 30/11 : « après 29 auditions » quand la source du Sénat dit
« plus de 30 auditions ». La phrase passait parce qu'une phrase SANS appel
« [n] » est confrontée à `tout`, les extraits de toutes les sources mis en
commun — un chiffre n'avait qu'à traîner quelque part dans le vivier.

Ce test verrouille des PROPRIÉTÉS, jamais des valeurs :

  1. un chiffre emprunté à une source SANS RAPPORT fait retirer la phrase ;
  2. une phrase dont tous les chiffres viennent d'une même source est gardée ;
  3. la règle ne peut QUE retirer : jamais garder ce que l'ancrage refusait ;
  4. elle ne touche pas aux phrases sans chiffre, ni aux noms propres, ni à la
     couverture de mots — c'est la mesure du 01/12 qui l'a cadrée ainsi, la
     quatrième bascule observée étant une phrase de synthèse légitime ;
  5. extraits absents → on ne tranche pas (un extrait manquant est un défaut
     de collecte, traité ailleurs, pas une raison de jeter du texte exact).

Aucun appel réseau, aucun jeton.

    python scripts/test_ancrage_chiffres.py
"""
import inspect
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, str(Path(__file__).parent))

import pipeline as P  # noqa: E402

echecs: list[str] = []


def verifier(label: str, condition: bool, detail: str = "") -> None:
    if condition:
        print(f"  OK   {label}")
    else:
        print(f"  ÉCHEC {label}  {detail}")
        echecs.append(label)


SENAT = ("Rapport d'information depose le 7 juillet 2026 sur la diplomatie "
         "climatique francaise. President Rachid Temal, rapporteur Teva "
         "Rohfritsch. La mission d'information propose 34 recommandations "
         "portant sur la strategie nationale quinquennale, la dimension "
         "oceanique et ultramarine et la gouvernance europeenne des oceans. "
         "Avec plus de 30 auditions menees, la mission a travaille six mois.")
SANS_RAPPORT = ("Conference de presse du 29 novembre sur la gouvernance "
                "europeenne. Les 29 Etats observateurs ont examine la "
                "strategie quinquennale et les objectifs climatiques "
                "internationaux pendant la session pleniere consacree au "
                "developpement durable des territoires ultramarins.")

# ── 1. Le cas réel : un chiffre emprunté ailleurs ───────────────────────────
print("\n1. Un chiffre emprunté à une source sans rapport fait retirer la phrase")

FAUTIVE = ("Selon le rapport du Senat, la mission d'information a rendu ses "
           "conclusions apres 29 auditions et propose 34 recommandations.")
ok, motif = P._chiffres_dune_seule_source(FAUTIVE, [SENAT, SANS_RAPPORT])
verifier("la phrase du cas réel est refusée", not ok, "elle aurait dû l'être")
verifier("le motif nomme les chiffres en cause",
         "29" in (motif or ""), motif)

# ── 2. Ce qui doit RESTER accepté ────────────────────────────────────────────
print("\n2. Ce que la règle ne doit PAS retirer")

EXACTE = ("Selon le rapport du Senat, la mission propose 34 recommandations "
          "apres plus de 30 auditions menees en six mois.")
ok2, m2 = P._chiffres_dune_seule_source(EXACTE, [SENAT, SANS_RAPPORT])
verifier("tous les chiffres dans une même source : gardée", ok2, m2)

SANS_CHIFFRE = ("Le rapport souligne la vulnerabilite particuliere de la France, "
                "presente dans tous les bassins oceaniques.")
ok3, _ = P._chiffres_dune_seule_source(SANS_CHIFFRE, [SENAT, SANS_RAPPORT])
verifier("phrase sans aucun chiffre : jamais concernée", ok3)

SYNTHESE = ("L'expertise a mobilise une equipe pluridisciplinaire combinant "
            "archeologie, anthropologie legale et analyses isotopiques.")
ok4, _ = P._chiffres_dune_seule_source(SYNTHESE, [SENAT, SANS_RAPPORT])
verifier("phrase de synthèse sans chiffre : jamais concernée", ok4)

ok5, _ = P._chiffres_dune_seule_source(FAUTIVE, [])
verifier("aucun extrait exploitable : on ne tranche pas", ok5)
# ⚠ Ce test disait, jusqu'au 06/12 : « extraits trop courts : on ne tranche
# pas » — et il GELAIT le défaut. Un extrait court n'est pas une absence de
# preuve, c'est une preuve courte : le plancher de 200 caractères a jeté
# 7 phrases exactes sur 13 retraits (voir section 5). La propriété qui tient
# est l'autre : une référence VIDE ne fait jamais tomber une phrase.
ok6, _ = P._chiffres_dune_seule_source(FAUTIVE, ["", "   ", "\n"])
verifier("références vides : on ne tranche pas", ok6)

# ── 3. La règle ne peut QUE retirer ──────────────────────────────────────────
print("\n3. La règle ne garde jamais ce que l'ancrage refusait")

def article(faits: str) -> dict:
    return {
        "titre": "Le Senat publie 34 recommandations pour la diplomatie climatique",
        "slug": "senat-diplomatie", "resume": ["La mission propose 34 recommandations."],
        "corps": {"faits": faits, "contexte": "", "nuances": ""},
        "sources": [
            {"url": "https://www.senat.fr/notice-rapport/2025/r25-859-notice.html",
             "title": "Senat", "snippet": SENAT},
            {"url": "https://exemple-sans-rapport.fr/c", "title": "Exemple",
             "snippet": SANS_RAPPORT},
        ],
        "nb_sources": 2,
    }

avant = P.ANCRAGE_CHIFFRES_PAR_SOURCE
try:
    for faits, attendu in ((FAUTIVE, "retirée"), (EXACTE, "gardée")):
        P.ANCRAGE_CHIFFRES_PAR_SOURCE = False
        a_sans = article(faits)
        P.ancrer_article(a_sans, [dict(s) for s in a_sans["sources"]])
        P.ANCRAGE_CHIFFRES_PAR_SOURCE = True
        a_avec = article(faits)
        P.ancrer_article(a_avec, [dict(s) for s in a_avec["sources"]])
        garde_sans = bool(a_sans["corps"]["faits"].strip())
        garde_avec = bool(a_avec["corps"]["faits"].strip())
        verifier(f"phrase « {attendu} » : la règle ne peut que retirer",
                 not (garde_avec and not garde_sans),
                 "elle a gardé une phrase que l'ancrage refusait")
        if attendu == "retirée":
            verifier("le cas réel est bien retiré dans le pipeline complet",
                     garde_sans and not garde_avec,
                     f"sans={garde_sans} avec={garde_avec}")
        else:
            verifier("la phrase exacte survit dans le pipeline complet",
                     garde_avec, "elle a été retirée à tort")
finally:
    P.ANCRAGE_CHIFFRES_PAR_SOURCE = avant

# ── 4. L'interrupteur et le périmètre ────────────────────────────────────────
print("\n4. Périmètre")

_src = Path(__file__).with_name("pipeline.py").read_text(encoding="utf-8")
verifier("la règle ne s'applique qu'aux phrases SANS appel [n]",
         "ANCRAGE_CHIFFRES_PAR_SOURCE and not appels" in _src,
         "une phrase avec [n] est déjà confrontée à sa seule source")
verifier("elle est testée seulement quand l'ancrage a dit oui",
         "if ok and ANCRAGE_CHIFFRES_PAR_SOURCE" in _src)
verifier("un interrupteur permet de la couper",
         isinstance(P.ANCRAGE_CHIFFRES_PAR_SOURCE, bool))
# ⚠ La règle est ACTIVE par défaut depuis le 03/12, et ce test verrouille la
# PROPRIÉTÉ qui l'autorise — pas la valeur True, qui ne prouverait rien.
# Le rejeu du 01/12 donnait 19 % de phrases retirées : inacceptable, la règle
# est restée coupée. Ce 19 % venait d'un instrument qui tronquait les extraits
# à 1 200 caractères quand l'ancrage en lit 8 000. Troncature corrigée, rejeu
# refait sur les runs 46863588538 et 46974893747 : 2 phrases sur 116, soit 1 %.
# Ce qui rend la règle admissible n'est donc pas qu'elle soit allumée, c'est
# qu'elle retire ASSEZ PEU pour ne pas faire tomber un article par ailleurs
# sain. Le seuil de rejet d'un article est la part de mots retirés
# (_ANCRAGE_SEUIL_MOTS) ; on exige une marge franche sous ce seuil, lue dans le
# pipeline et jamais recopiée.
verifier("marge mesurée (1,6 %) très inférieure au seuil de rejet d'article",
         0.016 < P._ANCRAGE_SEUIL_MOTS / 4,
         f"mesure 1,6 % contre seuil {P._ANCRAGE_SEUIL_MOTS}")
# ⚠ LE CAS QUI A COÛTÉ 7 PHRASES EXACTES — régression du 06/12, à ne pas
# annuler. Un extrait COURT doit pouvoir valider une phrase. Celui-ci fait
# 190 caractères ; la première version de la règle écartait les références de
# moins de 200 et déclarait donc « dispersés » des chiffres que la source
# écrit côte à côte. C'est l'extrait réel du Monde sur l'épidémie d'Ebola.
_court = ("Six mois après son apparition, l'épidémie d'Ebola sévit en République "
          "démocratique du Congo (RDC). L'épidémie d'Ebola a fait plus de 6 000 "
          "morts sur plus de 12 000 cas confirmés.")
_ok_court, _motif_court = P._chiffres_dune_seule_source(
    "Selon Le Monde, l'épidémie a fait plus de 6 000 morts sur plus de 12 000 cas confirmés.",
    [_court])
# ⚠ LES NOMS DE MÉDIAS CHIFFRÉS — mesuré sur les runs du 06/12.
# « Selon Sciences et Avenir, France 24, Tv5monde… la population a chuté de
# 70 % » était retirée parce que la règle réclamait « 24 » et « 70 » dans une
# même source. Le « 24 » est le nom du média, et l'attribution groupée est
# exigée par la charte (règle 10) : ces noms sont la norme.
_HOTES = ("france24.com", "ledevoir.com", "sciencesetavenir.fr")
verifier("le chiffre d'un nom de média cité n'est pas une donnée",
         P._ancrage_nombres(P._sans_chiffres_de_medias(
             "Selon France 24 et Le Devoir, la population a chuté de 70 %.",
             _HOTES)) == ["70"],
         "le 24 de France 24 compte encore comme un chiffre")
# Le bord à ne jamais perdre : une vraie composition reste vue.
verifier("une vraie composition de chiffres reste vue",
         P._ancrage_nombres(P._sans_chiffres_de_medias(
             "Le bitcoin a chuté de 14 % vers 65 000 dollars.",
             ("afp.com", "fr.tradingview.com"))) == ["14", "65000"],
         "la règle ne voit plus la composition AFP / TradingView")
# Le même nombre peut être à la fois nom de média et donnée : seule
# l'occurrence collée au nom disparaît.
verifier("un nombre identique ailleurs dans la phrase est conservé",
         P._ancrage_nombres(P._sans_chiffres_de_medias(
             "Selon 20 Minutes, le seuil de 20 cas est franchi.",
             ("20minutes.fr",))) == ["20"],
         "le chiffre de donnée a disparu avec le nom du média")
# Sans hôte connu, aucun changement de comportement.
verifier("sans hôte fourni, la phrase est intacte",
         P._ancrage_nombres(P._sans_chiffres_de_medias(
             "Selon France 24, la population a chuté de 70 %.", ())) == ["24", "70"],
         "la fonction modifie la phrase sans savoir ce qui est cité")

# ⚠ LE PLANCHER VIVAIT AU SITE D'APPEL, PAS DANS LA FONCTION — 06/12.
# Première tentative de correctif : retirer le filtre « >= 200 » de
# `_chiffres_dune_seule_source`. Inerte, parce que `ancrer_article` lui passait
# déjà une liste filtrée (`_sources_separees`). Trois runs ont tourné avec un
# correctif qui ne corrigeait rien. Ce test verrouille donc le SITE D'APPEL :
# la règle des chiffres reçoit la liste NON filtrée, et la liste à plancher
# reste réservée à la mesure par source, où un plancher a du sens.
_src_anc = inspect.getsource(P.ancrer_article)
_appel_chiffres = _src_anc.split("_chiffres_dune_seule_source(")[-1].split(")")[0]
verifier("la regle des chiffres recoit la liste NON filtree",
         "_sources_chiffres" in _appel_chiffres
         and "_sources_separees" not in _appel_chiffres,
         f"liste transmise : {_appel_chiffres.strip()}")
verifier("la liste à plancher existe encore pour la mesure par source",
         "_sources_separees" in _src_anc and ">= 200" in _src_anc,
         "le plancher de la mesure par source a disparu")

verifier("un extrait court qui porte tous les chiffres suffit",
         _ok_court and len(_court) < 200,
         f"extrait de {len(_court)} caractères rejeté à tort : {_motif_court}")
# Le bord inverse, sur les MÊMES chiffres : répartis sur deux sources, la
# phrase tombe. Sans ce bord, le correctif ci-dessus désarmerait la règle.
_ok_split, _ = P._chiffres_dune_seule_source(
    "Le bitcoin a chuté de 14 % pour retomber vers 65 000 dollars.",
    ["bitcoin slumped almost 14 percent thursday after us security agencies.",
     "la premiere crypto mondiale retombe vers 65 000 $ apres une panique."])
verifier("des chiffres répartis sur deux sources tombent toujours",
         not _ok_split,
         "la règle ne voit plus la composition entre deux sources")
# ⚠ Le bord qui compte vraiment : une phrase dont TOUS les chiffres sont dans
# une seule source n'est JAMAIS retirée, quelle que soit la valeur du drapeau.
# C'est ce qui garantit que la règle ne jette pas de texte exact ; si elle
# cessait d'être vraie, le 1 % mesuré ne vaudrait plus rien.
_ok_exact, _ = P._chiffres_dune_seule_source(
    "Le rapport compte 30 auditions menées en 2026.",
    ["x" * 200 + " le rapport compte 30 auditions menées en 2026, selon le Sénat."])
verifier("une phrase exacte n'est jamais retirée", _ok_exact,
         "la règle retirerait du texte pourtant entièrement sourcé")

print("\n" + "=" * 70)
if echecs:
    print(f"ÉCHEC — {len(echecs)} test(s) : " + ", ".join(echecs))
    sys.exit(1)
print("Tous les tests passent.")
