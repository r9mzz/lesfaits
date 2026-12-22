# -*- coding: utf-8 -*-
"""Le choix des sujets suit ce que la presse couvre (22/12).

    python scripts/test_couverture.py
"""
import contextlib
import io
import os
import sys
from email.utils import format_datetime
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
os.environ.setdefault("GROQ_API_KEY", "x")
import pipeline as P  # noqa: E402
import couverture as C  # noqa: E402

echecs = []


def verifie(libelle, condition, detail=""):
    print(("  OK   " if condition else "  ÉCHEC ") + libelle + ("" if condition else f" {detail}"))
    if not condition:
        echecs.append(libelle)


def it(titre, site, resume="", heures=2, cat="societe"):
    d = datetime.now(timezone.utc) - timedelta(hours=heures)
    return {"id": titre + site, "title": titre, "url": f"https://{site}/{abs(hash(titre))}",
            "content": f"{titre} {resume}", "source_name": site, "_cat": cat,
            "date": format_datetime(d)}


FAIT = [
    it("Le Congrès américain adopte des restrictions sur les exportations de puces", "www.rfi.fr",
       "Le texte limite la vente de puces à la Chine."),
    it("EN DIRECT - Congrès américain : restrictions sur les exportations de puces", "www.france24.com",
       "Le Congrès limite la vente de puces à la Chine."),
    it("Puces : le Congrès américain restreint les exportations vers la Chine", "www.lemonde.fr",
       "Le texte adopté limite la vente de puces."),
    it("Puces : le Congrès américain adopte des restrictions à l'exportation", "pixels.lemonde.fr",
       "La Chine proteste après la vente de puces limitée."),
]
BRUIT = [it(t, f"site{n}.fr", r, cat="science") for n, (t, r) in enumerate([
    ("Une exposition consacrée aux vitraux médiévaux ouvre à Chartres", "Cent panneaux restaurés."),
    ("Les huîtres de Noël surveillées dans le bassin d'Arcachon", "Contrôles renforcés."),
    ("Un sentier de randonnée rouvre dans les Vosges", "Travaux achevés cet automne."),
    ("La bibliothèque de Rennes numérise ses manuscrits", "Six mille pages en ligne."),
    ("Un village du Jura installe une chaufferie collective", "Bois local et réseau de chaleur."),
    ("Le musée de Lille prête trois tableaux flamands", "Prêt accordé pour un an."),
    ("Une espèce de papillon observée en Corse", "Relevé réalisé par des naturalistes."),
    ("Le tramway de Brest prolonge sa ligne vers le port", "Deux stations nouvelles.")])]

print("1. Compter les rédactions")
tous = FAIT + BRUIT
C.annoter(tous, P._age_heures)
verifie("trois rédactions, Le Monde compté une fois", FAIT[0]["_couverture"] == 3, FAIT[0]["_couverture"])
verifie("un sujet isolé reste à 1", all(b["_couverture"] == 1 for b in BRUIT))
vieux = [dict(f, date=format_datetime(datetime.now(timezone.utc) - timedelta(days=4))) for f in FAIT]
C.annoter(vieux + BRUIT, P._age_heures)
verifie("un fait vieux de quatre jours ne compte plus", all(v["_couverture"] == 1 for v in vieux))
C.annoter(tous, P._age_heures)

print("2. Le fait couvert passe devant, une seule fois")
for i in tous:
    i["_score"] = 20
for b in BRUIT:
    b["_score"] = 125
with contextlib.redirect_stdout(io.StringIO()):
    sel = P.selectionner_meilleurs(list(tous), nb_max=20)
verifie("premier choisi : le fait couvert, article lisible, pas le direct", sel[0] is FAIT[0], sel[0]["title"])
verifie("les autres reprises ne prennent pas de place",
        sum(any(s is f for f in FAIT) for s in sel) == 1)
verifie("les places restantes gardent le quota par rubrique",
        sum(s["_cat"] == "science" for s in sel) == P.QUOTA_CATEGORIE)

print("3. Reprises fournies au rédacteur")
r = C.reprises(FAIT[0])
verifie("une par rédaction, jamais la sienne",
        sorted(C.editeur(x["url"]) for x in r) == ["france24.com", "lemonde.fr"], r)

print("4. Les règles sensibles restent")
soldes = it("Le gouvernement prolonge les soldes d'hiver d'une semaine", "www.rfi.fr",
            "Mesure annoncée pour soutenir les commerçants de centre-ville touchés.")
attentat = it("Projet d'attentat déjoué, deux suspects interpellés près de la capitale", "www.rfi.fr",
              "Les enquêteurs poursuivent les recherches depuis plusieurs jours déjà.")
verifie("« soldes » seul : rejeté", P.score_editorial(dict(soldes), "RFI", set())[0] == -1)
soldes["_couverture"] = attentat["_couverture"] = 8
verifie("« soldes » couvert par 8 rédactions : accepté", P.score_editorial(soldes, "RFI", set())[0] != -1)
verifie("« attentat » couvert par 8 rédactions : toujours rejeté",
        P.score_editorial(attentat, "RFI", set())[0] == -1)
verifie("liste levée incluse dans la liste noire", P._BLACKLIST_FORME <= set(P.BLACKLIST))
verifie("un flux de mesure n'est jamais un point de départ",
        not {s["url"] for s in P.RSS_SIGNAL} & {s["url"] for s in P.RSS_SOURCES})

print("5. Mineurs : la catégorie du droit, pas la personne")
rejet = lambda t: P._est_rejete_sensible_deterministe({"titre": t, "corps": {}})[0]  # noqa: E731
verifie("amende pour la protection des mineurs : accepté",
        not rejet("La Commission sanctionne TikTok sur la protection des mineurs"))
verifie("la même brève avec un mineur impliqué : rejeté",
        rejet("Protection des mineurs : un mineur blessé à Lyon"))

print("6. Chapeau de secours")
SRC = [{"url": "https://www.rfi.fr/a", "title": "Budget", "snippet":
        "Le budget de l'État a été définitivement adopté par le Parlement vendredi. " * 6}]
ART = {"titre": "Le budget de l'État adopté", "resume": [],
       "corps": {"faits": "Le budget de l'État a été définitivement adopté par le Parlement."},
       "sources": [{"url": "https://www.rfi.fr/a"}]}
P.ANCRAGE_MESURE = False
essai = lambda rep: P.chapeau_de_secours(ART, SRC, appel=lambda m: rep)  # noqa: E731
BON = "Le budget de l'État a été définitivement adopté par le Parlement."
verifie("phrase étayée : gardée", essai(BON) == BON, essai(BON))
verifie("chiffre inventé : refusé",
        essai("Le budget de l'État a été définitivement adopté par le Parlement avec 1700 voix.") == "")
verifie("deux phrases : refusé", essai(BON + " " + BON) == "")


def panne(_m):
    raise TimeoutError


verifie("panne du modèle : refus, sans exception", P.chapeau_de_secours(ART, SRC, appel=panne) == "")

print("7. Dates Atom")
iso = (datetime.now(timezone.utc) - timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
verifie("date ISO avec fuseau lue", 2.9 < P._age_heures(iso) < 3.1, P._age_heures(iso))
verifie("date posée faute de mieux : âge inconnu", P._age_heures(datetime.now().isoformat()) == 48.0)

print("8. Tableau aplati et sources interdites (brèves retirées le 22/12)")
TAB = ("Prévisions de solde des administrations publiques. Solde effectif (en % du PIB) "
       "........ -5,1 -5,4 -5,0 -2,7 Solde effectif (en milliards d'euros) "
       "-151,6 -166,2 -159,9 -84,8 Taux de prélèvements. " + "Texte du projet de loi. " * 8)
verifie("chiffre d'une case de tableau : refusé",
        not P._phrase_ancree("Le solde effectif des administrations est de −2,7 % du PIB.", TAB)[0])
verifie("le même chiffre écrit dans une phrase : accepté",
        P._phrase_ancree("Le solde effectif des administrations est de −2,7 % du PIB.",
                         TAB + "Le solde effectif des administrations atteint 2,7 % du PIB.")[0])
verifie("énumération de texte : pas un tableau",
        not P._nombres_de_tableau("Il cite 45 cas.", "on compte 40, 45 et 52 cas"))
verifie("numéro de téléphone : pas un tableau",
        not P._nombres_de_tableau("Un numéro vert (0800 95 27 27).", "numéro vert 0800 95 27 27 ouvert"))
verifie("RT et ses miroirs ne sont pas citables",
        not any(P._est_source_citables(u) for u in (
            "https://rtenfrancais.tv/economie/1", "https://francais.rt.com/x",
            "https://sputniknews.africa/x")))
verifie("un domaine qui finit pareil n'est pas pris pour RT", not P._est_source_exclue("https://www.smart.com/x"))

print()
sys.exit(1 if echecs else 0)
