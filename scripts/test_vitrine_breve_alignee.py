# -*- coding: utf-8 -*-
"""La grille vitrine de la BRÈVE suit la charte, elle ne la devance pas (30/11).

Deux portes décident du sort d'une brève : `SEUILS_FORMAT` dans `pipeline.py`
(la charte) et la grille vitrine de `showcase_quality` (le DERNIER filtre, sans
relance possible). Quand elles ne disent pas la même chose, c'est la seconde qui
gagne, en silence, après qu'on a payé la génération.

C'est arrivé deux fois :

  · 12/08 — la vitrine exigeait 4 sources là où la charte en demandait 3 ;
  · 27/11 — la charte est descendue à 2 pour la brève, la vitrine est restée
    à 3. Trois runs (46304430941, 46306150156, 46379480264) ont tué 23 sujets
    ayant exactement 2 sources jugées pertinentes.

Ce test verrouille la PROPRIÉTÉ, jamais les valeurs : la vitrine ne doit pas
être plus stricte que la charte sur le COMPTE de sources, et le plancher de mots
ne doit refuser que le cas dégénéré. Il vaut donc pour n'importe quelles valeurs
futures — c'est tout l'objet de ce fichier, puisque le défaut « un test qui gèle
une VALEUR au lieu de verrouiller une PROPRIÉTÉ » est recensé huit fois dans ce
dépôt, et que c'est lui qui a laissé passer les deux décalages ci-dessus.

    python scripts/test_vitrine_breve_alignee.py
"""
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, str(Path(__file__).parent))

import pipeline as P  # noqa: E402
import showcase_quality as SQ  # noqa: E402

echecs: list[str] = []


def verifier(label: str, condition: bool, detail: str = "") -> None:
    if condition:
        print(f"  OK   {label}")
    else:
        print(f"  ÉCHEC {label}  {detail}")
        echecs.append(label)


def breve(faits: str, sources: list[tuple[str, str]], resume: str | None = None) -> dict:
    resume = resume if resume is not None else (
        "Le ministère a placé 70 % du territoire sous restriction d'eau au 9 août.")
    return {
        "titre": "Sécheresse : des restrictions d'eau sur 70 % du territoire",
        "resume": [resume],
        "corps": {"faits": faits, "contexte": "", "nuances": ""},
        "sources": [{"institution": n, "titre": f"T{i}", "date": "9 août 2026", "url": u}
                    for i, (n, u) in enumerate(sources, 1)],
        "nb_sources": len(sources),
        "categorie": "environnement",
        "positions": {"verifie": False, "acteurs": []},
    }


# Un primaire + un secondaire : la hiérarchie (≥1 primaire OU ≥2 secondaires)
# passe avec DEUX sources, ce qui est exactement le cas que la charte autorise.
DEUX_SOURCES = [("Ministère", "https://www.ecologie.gouv.fr/secheresse-aout"),
                ("Le Monde", "https://www.lemonde.fr/planete/secheresse-2026")]
UNE_SOURCE = [("Le Monde", "https://www.lemonde.fr/planete/secheresse-2026")]

# ── 1. La vitrine ne devance pas la charte ───────────────────────────────────
print("\n1. Le plancher de sources de la vitrine suit celui de la charte")

charte = P._seuils("breve")["sources"]
verifier("vitrine ≤ charte sur le compte de sources",
         SQ.MIN_SOURCES_BREVE <= charte,
         f"(vitrine {SQ.MIN_SOURCES_BREVE}, charte {charte}) — la vitrine "
         "refuserait ce que la charte autorise, au dernier filtre")
verifier("vitrine = charte (aucun écart silencieux)",
         SQ.MIN_SOURCES_BREVE == charte,
         f"(vitrine {SQ.MIN_SOURCES_BREVE}, charte {charte})")
verifier("le plancher de domaines distincts est atteignable",
         SQ.MIN_DISTINCT_DOMAINS_BREVE <= SQ.MIN_SOURCES_BREVE,
         f"(domaines {SQ.MIN_DISTINCT_DOMAINS_BREVE} > sources "
         f"{SQ.MIN_SOURCES_BREVE}) — arithmétiquement impossible")

# ── 2. Les brèves courtes RÉELLEMENT mesurées passent ────────────────────────
# Longueurs relevées sur le run 46237882481 : 5 brèves bien sourcées mouraient
# sur 3 à 12 mots manquants. Ce sont elles qui doivent passer, puisque la
# décision du 29/11 est « pas de limite de longueur pour la brève ».
print("\n2. Une brève bien sourcée n'est plus refusée sur sa longueur")

MOT = ("Le ministère relève quarante-deux départements en situation de crise "
       "contre dix-neuf en 2025, et un déficit de précipitations de quarante "
       "pour cent depuis mars sur le pourtour méditerranéen. ")
for cible in (75, 88, 91, 95, 97):
    texte = ""
    while P._mots_totaux({"resume": [""], "corps": {"faits": texte + MOT,
                                                    "contexte": "", "nuances": ""}}) <= cible:
        texte += MOT
    art = breve(texte.strip(), DEUX_SOURCES)
    ok, raisons = SQ.validate_generated_article(art, "breve")
    longueur = [r for r in raisons if "court" in r or "trop courte" in r]
    verifier(f"brève d'environ {cible} mots : aucun refus de LONGUEUR",
             not longueur, str(longueur))

# ── 3. Ce qui doit RESTER refusé — un garde-fou qui attrape un cas de trop
#      devient un desserrage silencieux, et c'est là que ça se vérifie ───────
print("\n3. Les garde-fous de FOND mordent toujours")

ok1, r1 = SQ.validate_generated_article(breve(MOT * 2, UNE_SOURCE), "breve")
verifier("une seule source citée : toujours refusé",
         not ok1 and any("sourcing" in r for r in r1), str(r1))

ok2, r2 = SQ.validate_generated_article(breve("", DEUX_SOURCES), "breve")
verifier("faits VIDES : toujours refusé (cas dégénéré)", not ok2, str(r2))

ok3, r3 = SQ.validate_generated_article(breve(MOT * 2, DEUX_SOURCES, resume=""), "breve")
verifier("chapeau VIDE : toujours refusé (cas dégénéré)", not ok3, str(r3))

art4 = breve(MOT * 2, DEUX_SOURCES)
art4["corps"]["contexte"] = "Un historique de la sécheresse en France depuis 1976."
ok4, r4 = SQ.validate_generated_article(art4, "breve")
verifier("une brève qui remplit « contexte » : toujours refusée",
         not ok4 and any("contexte" in r for r in r4), str(r4))

art5 = breve(MOT * 2, [("Le Monde", "https://www.lemonde.fr/a"),
                       ("Le Monde", "https://www.lemonde.fr/b")])
ok5, r5 = SQ.validate_generated_article(art5, "breve")
verifier("deux URLs du MÊME domaine : toujours refusé",
         not ok5 and any("concentré" in r or "hiérarchie" in r for r in r5), str(r5))

art5b = breve(MOT * 2, [("Commission européenne", "https://home-affairs.ec.europa.eu/news/a"),
                        ("EUROPA", "https://europa.eu/newsroom/b.pdf")])
ok5b, r5b = SQ.validate_generated_article(art5b, "breve")
verifier("la Commission européenne sous deux adresses compte pour une",
         not ok5b and any("concentré" in r for r in r5b), str(r5b))
verifier("des institutions distinctes restent distinctes",
         len({SQ._maison(u) for u in ("https://www.ecb.europa.eu/a", "https://ec.europa.eu/b", "https://sante.gouv.fr/c",
                                      "https://www.education.gouv.fr/d", "https://www.bbc.co.uk/e")}) == 5)

art6 = breve(MOT * 2, DEUX_SOURCES)
art6["resume"] = ["Première phrase.", "Deuxième phrase.", "Troisième phrase."]
ok6, r6 = SQ.validate_generated_article(art6, "breve")
verifier("chapeau en trois phrases : toujours refusé",
         not ok6 and any("phrase" in r for r in r6), str(r6))

# ── 4. Une brève courte et bien sourcée est ADMISE de bout en bout ───────────
print("\n4. Le cas visé par la décision du 29/11 passe réellement la grille")

art7 = breve(MOT * 2, DEUX_SOURCES)
ok7, r7 = SQ.validate_generated_article(art7, "breve")
verifier(f"brève de {P._mots_totaux(art7)} mots, 2 sources : ADMISE", ok7, str(r7))

print("\n" + "=" * 70)
if echecs:
    print(f"ÉCHEC — {len(echecs)} test(s) : " + ", ".join(echecs))
    sys.exit(1)
print("Tous les tests passent.")
