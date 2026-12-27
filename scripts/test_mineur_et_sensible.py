# -*- coding: utf-8 -*-
"""Non-régression : détection des mineurs, et ouverture des épidémies (11/08).

Deux règles verrouillées ici.

1. `_MINEUR_RE` — la protection la plus sensible du pipeline. Sa version
   d'avant le 11/08 laissait passer « un collégien blessé », « une lycéenne
   victime de harcèlement », « un adolescent de 16 ans tué dans une rixe » :
   le motif finissait par des radicaux tronqués suivis de `\\b`, et « bless »
   suivi de « é » ne crée aucune frontière de mot. Ne JAMAIS réintroduire
   `radical\\b` — écrire `radical\\w*`. Même piège trouvé le même jour dans le
   filtre commercial (« 400 € ») et dans la détection de procédure pénale
   (« condamné à 18 mois »).

2. L'ouverture de la couche 3 aux épidémies : une épidémie en cours ne doit
   plus être rejetée par `_est_rejete_sensible_deterministe`, mais reste
   soumise à l'exigence de source officielle de
   `sujet_sante_sans_source_officielle`. Le volet pénal garde son veto.

    python scripts/test_mineur_et_sensible.py
"""
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, str(Path(__file__).parent))

import pipeline as P  # noqa: E402

ok = True

DOIT_DETECTER = [
    "Un collégien blessé lors d'une agression devant son établissement",
    "Un collégien a été blessé hier",
    "Une lycéenne victime de harcèlement",
    "Un élève blessé dans la cour",
    "Un adolescent mis en cause dans une affaire",
    "Un mineur impliqué dans l'accident",
    "Une mineure entendue par les enquêteurs",
    "Un enfant victime d'un accident domestique",
    "Un enfant blessé par un chien",
    "Un adolescent de 16 ans tué dans une rixe à Montpellier",
    "Deux adolescents de 14 ans blessés dans la collision",
    "Des collégiens agressés à la sortie des cours",
]
# « mineur de fond » reste un faux positif connu et ASSUMÉ : sur un sujet
# aussi sensible, une fausse alerte coûte un article, une omission coûte la
# publication automatique d'un article impliquant un enfant.
NE_DOIT_PAS = [
    "Les collégiens rentrent le 1er septembre",
    "Le lycée Voltaire ouvre une filière numérique",
    "Un élève de Polytechnique remporte le concours",
    "La réforme du collège adoptée par le Sénat",
    "Les enfants passent trois heures par jour devant un écran",
]

print("=== 1. MINEURS — doivent déclencher ===")
for t in DOIT_DETECTER:
    m = P._MINEUR_RE.search(t)
    if not m:
        ok = False
    print(f"  {'OK   ' if m else 'ÉCHEC'}  {t[:66]}")

print("\n=== 1. MINEURS — ne doivent pas déclencher ===")
for t in NE_DOIT_PAS:
    m = P._MINEUR_RE.search(t)
    if m:
        ok = False
    print(f"  {'OK   ' if not m else 'FAUX+'}  {t[:66]}")


# Un enfant désigné par son âge et atteint (27/12, « Bernay » publiée deux fois).
ENFANT_ATTEINT = [
    "Un enfant de six ans et sa mère percutés par deux trains à Bernay",
    "Un garçon de six ans et sa mère ont été grièvement blessés le 25 décembre.",
    "Une fillette de 4 ans retrouvée morte dans un étang",
    "Un bébé de trois mois maltraité par sa nourrice",
    "Une femme et son fils de 9 ans tués dans un accident",
]
ENFANT_PAS_ATTEINT = [
    "Un adolescent de 16 ans remporte le championnat du monde d'échecs",
    "L'école obligatoire pour les enfants de trois ans",
    "Une collision fait deux morts. Le vaccin est proposé aux filles de 11 ans.",
    "Un garçon de 25 ans blessé dans une collision",
]
print("\n=== 1 bis. ENFANT DÉSIGNÉ PAR SON ÂGE ===")
for attendu, textes in ((True, ENFANT_ATTEINT), (False, ENFANT_PAS_ATTEINT)):
    for t in textes:
        for art in ({"titre": t, "corps": {}}, {"titre": "Titre", "resume": t, "corps": {}}):
            if P._est_rejete_sensible_deterministe(art)[0] != attendu:
                ok = False
                print(f"  ÉCHEC  {t[:66]}")
if P._est_rejete_sensible_deterministe({"titre": "Coulée de boue : 25 morts", "corps": {
        "faits": "Les corps d'un homme et d'un adolescent de 15 ans ont été retrouvés."}})[0]:
    ok = False
    print("  ÉCHEC  le corps du texte ne doit pas déclencher")


def _art(titre, faits, sources):
    return {"titre": titre, "resume": [titre],
            "corps": {"faits": faits, "contexte": "", "nuances": ""},
            "sources": [{"institution": n, "url": u} for n, u in sources]}


OFFICIELLE = [("OMS", "https://www.who.int/x"), ("Le Monde", "https://www.lemonde.fr/a")]
PRESSE = [("Le Monde", "https://www.lemonde.fr/a"), ("RFI", "https://www.rfi.fr/b")]

# (libellé, article, rejet_couche3_attendu, modération_santé_attendue)
CAS_COUCHE3 = [
    ("épidémie + source officielle → passe au fact-check",
     _art("Ebola : l'épidémie a fait 2 000 morts en RDC",
          "L'épidémie est en cours selon l'OMS.", OFFICIELLE), False, False),
    ("épidémie SANS source officielle → modération",
     _art("Ebola : l'épidémie a fait 2 000 morts en RDC",
          "L'épidémie est en cours.", PRESSE), False, True),
    ("terrorisme + enquête en cours → rejet maintenu",
     _art("Attentat déjoué : enquête en cours",
          "L'enquête judiciaire est en cours.", PRESSE), True, False),
    ("mineur → rejet maintenu",
     _art("Un collégien blessé lors d'une agression",
          "Un collégien blessé devant son établissement.", PRESSE), True, False),
]

print("\n=== 2. COUCHE 3 — épidémies ouvertes, pénal et mineurs fermés ===")
for label, art, rejet_attendu, moderation_attendue in CAS_COUCHE3:
    rejet, motif = P._est_rejete_sensible_deterministe(art)
    moderation = P.sujet_sante_sans_source_officielle(art)
    conforme = (rejet == rejet_attendu) and (moderation == moderation_attendue)
    if not conforme:
        ok = False
    print(f"  {'OK   ' if conforme else 'ÉCHEC'}  {label}")
    if rejet:
        print(f"           motif : {motif}")

# ── 3. Déclassement pénal : ce qui PRÉCÈDE la procédure (14/08) ─────────────
# `_PROCEDURE_PENALE_RE` ne voyait que le vocabulaire judiciaire une fois la
# procédure nommée. Le 14/08, « Une femme retrouvée morte dans la chaufferie
# d'un hôpital » a donc été classée 1re sur 156 candidats et a consommé une
# génération entière pour un rejet `sujet_sensible` certain.
#
# Ce motif est une CLÉ DE TRI, jamais un rejet : la moitié « ne doit pas »
# compte donc autant que l'autre. Un déclassement de trop, et un sujet
# d'intérêt public part en fin de file sans qu'aucun log ne le signale.
PENAL_DOIT = [
    "Une femme a été retrouvée morte dans la chaufferie d'un hôpital",
    "Deux hommes retrouvés morts dans un appartement",
    "Le corps sans vie d'un homme découvert dans la Seine",
    "Décès suspect d'une patiente : le parquet de Créteil saisi",
    "Dans les Vosges, ouverture d'une enquête après la mort d'un randonneur",
    "Le parquet de Paris ouvre une enquête sur des soupçons d'ingérence",
    "Un homme mis en examen pour meurtre",
    "Condamné à 18 mois de prison pour fraude",
]
# Thèmes, statistiques publiques et adjectifs : à garder en tête de file.
# « meurtrière » est le piège symétrique de celui du 11/08 — une frontière de
# mot manquante ferait déclasser une canicule.
PENAL_NE_DOIT_PAS = [
    "L'Insee confirme une inflation à 2,1 % en France sur un an en juillet",
    "Une canicule meurtrière frappe le sud de l'Europe",
    "La vague de chaleur la plus meurtrière depuis 2003",
    "Le nombre d'homicides recensés par le ministère de l'Intérieur en 2025",
    "Rapport de la Cour des comptes sur la corruption dans les marchés publics",
    "Enquête de l'Insee sur les conditions de vie des ménages",
    "Ce que les sciences sociales doivent à Edgar Morin",
]

print("\n=== 3. DÉCLASSEMENT PÉNAL — cas individuel oui, thème non ===")
for titre in PENAL_DOIT:
    trouve = bool(P._PROCEDURE_PENALE_RE.search(titre))
    if not trouve:
        ok = False
    print(f"  {'OK   ' if trouve else 'ÉCHEC'}  déclassé : {titre[:62]}")
for titre in PENAL_NE_DOIT_PAS:
    m = P._PROCEDURE_PENALE_RE.search(titre)
    if m:
        ok = False
    print(f"  {'OK   ' if not m else 'ÉCHEC'}  gardé    : {titre[:62]}"
          + (f"  → faux positif sur « {m.group(0)} »" if m else ""))

print("\n" + ("TOUS CONFORMES" if ok else "RÉGRESSION"))
sys.exit(0 if ok else 1)
