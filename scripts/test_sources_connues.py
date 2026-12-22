# -*- coding: utf-8 -*-
"""Un site inconnu n'est jamais une source, et une brève repose sur au moins
deux éditeurs qui parlent du même événement (22/12, brève bâtie sur RT)."""
import os
import sys
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).parent))
os.environ.setdefault("GROQ_API_KEY", "test")
import pipeline as P  # noqa: E402
import sources_connues as S  # noqa: E402

echecs = 0


def verifie(nom, ok):
    global echecs
    echecs += not ok
    print(("  ok     " if ok else "  ÉCHEC  ") + nom)


print("1. Un site inconnu est refusé par défaut")
for u in ("https://rtenfrancais.tv/a/b", "https://francais.rt.com/x", "https://walmart.com/article",
          "https://stephanelarue.com/recession", "https://fr.wikipedia.org/wiki/PIB",
          "https://fr.news.yahoo.com/recession.html", "https://www.aa.com.tr/fr/france/x",
          "https://www-insee-fr.nproxy.org/fr/statistiques/1", "https://journal-inconnu-2027.fr/x"):
    verifie(u, not P._est_source_citables(u))

print("2. Les sources connues passent, sous-domaines compris")
for u in ("https://www.insee.fr/fr/statistiques/1", "https://www.lemonde.fr/economie/article/x",
          "https://www.midilibre.fr/2026/11/26/x", "https://fr.euronews.com/2026/x",
          "https://news.un.org/fr/story/1", "https://pubmed.ncbi.nlm.nih.gov/123456/",
          "https://www.univ-rennes.fr/actu/x", "https://www.legifrance.gouv.fr/jorf/x"):
    verifie(u, P._est_source_citables(u))

print("3. Être connu ne donne aucun poids dans la règle de qualité")
verifie("aucun reconnu de plus en « secondaire »",
        all(P.qualite_source(f"https://{d}/article") == "tertiaire"
            for d in S.PRESSE_FR + S.PRESSE_SPECIALISEE))

print("4. Un homonyme n'est pas une source primaire")
for h in ("combined.fr", "supercell.com", "signature.com", "faux-senat.fr"):
    verifie(h, P.qualite_source(f"https://{h}/x") != "primaire")
verifie("vrai sous-domaine", P.qualite_source("https://presse.inserm.fr/x") == "primaire")

print("5. Chaque flux de la veille est une source citable")
for f in P.RSS_SOURCES + P.RSS_SIGNAL:
    if not P._est_source_citables(f["url"]):
        verifie(f"{f['name']} ({urlparse(f['url']).hostname})", False)
verifie("tous les flux passés en revue", True)

print("6. Presse française reconnue : titre et résumé seulement")
verifie("protégée", all(P._est_presse_protegee(f"https://www.{d}/x") for d in S.PRESSE_FR))

print("7. Deux éditeurs connus sur le même événement")
ART = {"titre": "La France en récession selon les données révisées de l'Insee",
       "resume": ["Le PIB français a reculé de 0,2 % au troisième trimestre, selon les données "
                  "révisées de l'Insee."]}
FAIT = ("Le PIB français a reculé de 0,2 % au troisième trimestre, selon les données révisées "
        "de l'Insee : la France entre en récession.")
VAGUE = "Études économiques : la croissance par habitant progresse lentement."


def nb(*sources):
    return len(P.editeurs_de_l_evenement(ART, [{"url": u, "snippet": t} for u, t in sources]))


verifie("RT + page générale de l'OCDE : aucun éditeur valable",
        nb(("https://rtenfrancais.tv/economie/x", FAIT), ("https://www.oecd.org/fr/pub/x", VAGUE)) == 0)
verifie("deux pages du même éditeur comptent pour un",
        nb(("https://www.rfi.fr/fr/a", FAIT), ("https://www.rfi.fr/fr/b", FAIT)) == 1)
verifie("deux éditeurs connus : accepté",
        nb(("https://www.rfi.fr/fr/a", FAIT), ("https://www.midilibre.fr/b", FAIT)) >= P.EVENEMENT_EDITEURS_MIN)
verifie("l'article d'origine compte",
        P.editeurs_de_l_evenement(ART, [], FAIT, "https://www.france24.com/fr/x") == {"france24.com"})

print("8. La recherche interroge l'actualité, une panne n'arrête rien")


class Faux:
    panne = False

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def news(self, q, **k):
        if Faux.panne:
            raise RuntimeError("limite")
        Faux.vu = q
        return [{"url": "https://www.rfi.fr/fr/france/recession-insee", "title": "Récession Insee",
                 "body": FAIT}]

    def text(self, q, **k):
        return [{"href": "https://rtenfrancais.tv/economie/recession", "title": "Récession", "body": FAIT},
                {"href": "https://www.insee.fr/fr/statistiques/123", "title": "PIB", "body": VAGUE}]


import ddgs  # noqa: E402

ddgs.DDGS = Faux
urls = [r["url"] for r in P.duckduckgo_search("France récession Insee economie", 10, "economie")]
verifie("l'article de presse est trouvé, RT ne l'est pas",
        any("rfi.fr" in u for u in urls) and not any("rtenfrancais" in u for u in urls))
verifie("la rubrique n'est pas envoyée à la recherche d'actualités", Faux.vu == "France récession Insee")
Faux.panne = True
verifie("actualités en panne : les autres axes répondent",
        any("insee.fr" in r["url"] for r in P.duckduckgo_search("France récession Insee", 10, "economie")))

print("9. Défauts vus dans le run du 22/12")
REF = ("Le Conseil de sécurité a adopté la résolution 2846 et recommande la nomination de "
       "Catherine Pollard au poste de Secrétaire générale. " * 3)
verifie("le 24 de « France 24 » n'est pas un chiffre à retrouver",
        P._phrase_ancree("Selon France 24, le Conseil de sécurité a adopté la résolution 2846.", REF,
                         frozenset({"france"}))[0])
verifie("une durée de 20 minutes reste vérifiée",
        not P._phrase_ancree("Le Conseil de sécurité a adopté la résolution 2846 en 20 minutes.", REF)[0])
verifie("noms lisibles", [P._media_name_from_url(f"https://{h}/x") for h in (
    "www.un.org", "news.un.org", "www.ladepeche.fr", "lesoir.be")]
    == ["ONU", "ONU Info", "La Dépêche du Midi", "Le Soir"])
for t, attendu in (("Placement de Denzel, 9 ans : après des jours de tensions", True),
                   ("Une fille de 12 ans portée disparue", True),
                   ("Interdiction des réseaux sociaux aux moins de 15 ans: feu vert", False),
                   ("Le chanteur Mohamed Mounir, 72 ans, est mort", False)):
    verifie(f"mineur en titre : {t}", bool(P._MINEUR_EN_TITRE_RE.search(t)) == attendu)
verifie("« prison à vie pour un homme » n'est pas un fait du jour",
        P._est_procedure_penale_personne("Grande-Bretagne : prison à vie pour un homme") == 1)
verifie("la prison comme sujet public reste permise",
        P._est_procedure_penale_personne("Surpopulation : la prison en hausse de 3 %") == 0)

print()
sys.exit(1 if echecs else 0)
