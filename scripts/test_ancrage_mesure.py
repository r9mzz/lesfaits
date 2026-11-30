# -*- coding: utf-8 -*-
"""L'instrument de mesure de l'ancrage ne décide RIEN (30/11).

`ancrer_article` journalise depuis le 30/11 deux verdicts par phrase : celui
qui s'applique (la phrase est confrontée à `tout`, les extraits de toutes les
sources MIS EN COMMUN) et celui d'une règle candidate (« au moins UNE source
porte la phrase entière »). Reproduction qui a motivé la mesure : un « 29 »
emprunté à une source SANS RAPPORT valide une phrase que la source citée
seule faisait retirer.

Un instrument qui change ce qu'il mesure ne mesure rien. Ce test verrouille
donc l'innocuité, pas le résultat :

  · le texte publié est IDENTIQUE avec et sans la mesure ;
  · le verdict publiable/rejeté est IDENTIQUE ;
  · le journal des retraits est IDENTIQUE ;
  · une panne d'écriture du fichier de mesure ne coûte aucun article ;
  · et la règle candidate voit bien le défaut qu'elle est censée voir, sinon
    la mesure à venir ne vaudra rien.

Aucun appel réseau, aucun jeton.

    python scripts/test_ancrage_mesure.py
"""
import copy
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


SENAT = ("Rapport d'information numero huit cent cinquante neuf, depose le 7 juillet 2026. "
         "Climat : la France, puissance oceanique au coeur des defis du siecle. "
         "President Rachid Temal, rapporteur Teva Rohfritsch. La mission d'information "
         "propose 34 recommandations pour la diplomatie climatique francaise, la "
         "gouvernance europeenne des oceans et la strategie nationale quinquennale. "
         "Avec plus de 30 auditions menees, la mission a travaille pendant six mois.")
AUTRE = ("Conference de presse du 29 novembre sur la gouvernance europeenne des oceans. "
         "Les 29 Etats observateurs ont examine la strategie quinquennale et les "
         "objectifs climatiques internationaux pendant la session pleniere consacree "
         "au developpement durable des territoires ultramarins et aux auditions.")

SOURCES = [
    {"url": "https://www.senat.fr/notice-rapport/2025/r25-859-notice.html",
     "title": "Senat", "snippet": SENAT},
    {"url": "https://exemple-sans-rapport.fr/conference", "title": "Exemple",
     "snippet": AUTRE},
]

PHRASE_FAUTIVE = ("Selon le rapport du Senat, la mission d'information a rendu ses "
                  "conclusions apres 29 auditions et propose 34 recommandations.")


def article() -> dict:
    return {
        "titre": "Le Senat publie 34 recommandations pour la diplomatie climatique",
        "slug": "senat-diplomatie-climatique",
        "resume": ["La mission d'information du Senat sur la diplomatie climatique "
                   "propose 34 recommandations."],
        "corps": {"faits": PHRASE_FAUTIVE, "contexte": "", "nuances": ""},
        "sources": [dict(s) for s in SOURCES],
        "nb_sources": 2,
    }


# ── 1. La règle candidate voit le défaut, la règle en vigueur ne le voit pas ──
print("\n1. L'instrument mesure bien quelque chose")

ok_union, motif_union = P._phrase_ancree(PHRASE_FAUTIVE, SENAT + " " + AUTRE, frozenset({"senat"}))
ok_seule, motif_seule = P._phrase_ancree(PHRASE_FAUTIVE, SENAT, frozenset({"senat"}))
verifier("le vivier mis en commun ancre la phrase fautive", ok_union, motif_union)
verifier("la source citee seule la retire", not ok_seule, "elle aurait du etre retiree")
verifier("et c'est bien le chiffre emprunte qui est en cause",
         "29" in (motif_seule or ""), motif_seule)

ok_cand, _ = P._ancrage_verdict_par_source(PHRASE_FAUTIVE, [SENAT, AUTRE],
                                           frozenset({"senat"}))
verifier("la regle candidate (au moins une source entiere) la refuse aussi",
         not ok_cand, "aucune source ne porte la phrase entiere")

# ── 2. INNOCUITÉ — avec et sans la mesure, le résultat est identique ─────────
print("\n2. L'instrument ne change rien à ce qui est publié")

avant = P.ANCRAGE_MESURE
try:
    P.ANCRAGE_MESURE = False
    a1 = article()
    pub1, journal1 = P.ancrer_article(a1, [dict(s) for s in SOURCES])
    P.ANCRAGE_MESURE = True
    a2 = article()
    pub2, journal2 = P.ancrer_article(a2, [dict(s) for s in SOURCES])
finally:
    P.ANCRAGE_MESURE = avant

verifier("verdict publiable identique", pub1 == pub2, f"{pub1} vs {pub2}")
verifier("journal des retraits identique", journal1 == journal2,
         f"{journal1} vs {journal2}")
verifier("texte des faits identique",
         a1["corps"]["faits"] == a2["corps"]["faits"],
         f"{a1['corps']['faits'][:60]} vs {a2['corps']['faits'][:60]}")
verifier("chapeau identique", a1["resume"] == a2["resume"])
verifier("sources intactes", len(a2.get("sources") or []) == len(SOURCES))

# ── 3. Une panne d'écriture ne coûte pas un article ──────────────────────────
print("\n3. Une panne de l'instrument ne coûte aucun article")

fichier = P._ancrage_mesure_fichier
try:
    P._ancrage_mesure_fichier = lambda: "/chemin/qui/n/existe/pas/mesure.jsonl"
    a3 = article()
    pub3, journal3 = P.ancrer_article(a3, [dict(s) for s in SOURCES])
finally:
    P._ancrage_mesure_fichier = fichier

verifier("verdict inchangé malgré l'échec d'écriture", pub3 == pub1,
         f"{pub3} vs {pub1}")
verifier("texte inchangé malgré l'échec d'écriture",
         a3["corps"]["faits"] == a1["corps"]["faits"])

# ── 4. L'interrupteur existe et coupe tout ───────────────────────────────────
print("\n4. La mesure est coupable par variable d'environnement")

verifier("ANCRAGE_MESURE est un drapeau lisible", isinstance(P.ANCRAGE_MESURE, bool))
_src = Path(__file__).with_name("pipeline.py").read_text(encoding="utf-8")
verifier("la mesure n'est jamais appliquée comme décision",
         'if ANCRAGE_MESURE:' in _src and '_ok2' in _src
         and 'ok = _ok2' not in _src and 'ok, motif = _ok2' not in _src,
         "le verdict candidat ne doit jamais etre reaffecte au verdict reel")

print("\n" + "=" * 70)
if echecs:
    print(f"ÉCHEC — {len(echecs)} test(s) : " + ", ".join(echecs))
    sys.exit(1)
print("Tous les tests passent.")
