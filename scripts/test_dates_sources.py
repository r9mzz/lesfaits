# -*- coding: utf-8 -*-
"""Dates des sources et pages lues d'abord : défauts vus le 22/12."""
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import dates_sources as D  # noqa: E402
import pipeline as P  # noqa: E402

J = date(2026, 12, 22)
NAT = ("https://la1ere.franceinfo.fr/polynesie/tahiti/polynesie-francaise/"
       "depression-tropicale-nat-les-dernieres-infos-maj-sur-sa-trajectoire-1463499.html")
ko = []


def verifie(nom, cond):
    print(("ok    " if cond else "ÉCHEC ") + nom)
    if not cond:
        ko.append(nom)


# 1. La date se lit
verifie("page, JSON-LD", D.dans_la_page('{"datePublished":"2024-02-08T06:15:28+01:00"}') == date(2024, 2, 8))
verifie("page, balise meta", D.dans_la_page(
    '<meta property="article:published_time" content="2026-12-21T10:00:00Z">') == date(2026, 12, 21))
verifie("page, attributs inversés", D.dans_la_page(
    '<meta content="2026-12-21T10:00:00Z" property="article:published_time">') == date(2026, 12, 21))
verifie("page sans date", D.dans_la_page('<meta content="2026-12-21" name="autre">') is None)
for u, d in (("https://www.lemonde.fr/economie/article/2026/12/21/x_1.html", date(2026, 12, 21)),
             ("https://www.la-croix.com/culture/hausse-de-la-tva-20261221", date(2026, 12, 21)),
             ("https://www.leparisien.fr/meteo/iles-22-12-2026-5J6E.php", date(2026, 12, 22)),
             ("https://www.lapresse.ca/bresil/2026-12-22/flavio.php", date(2026, 12, 22)),
             # Dépêche AFP de novembre, citée le 26/12 comme une réaction du jour.
             ("https://www.courrierinternational.com/depeche/x.afp.com.20261119.doc.d7xx99e.xml",
              date(2026, 11, 19)),
             ("https://www.senat.fr/rap/r25-504/r25-504.html", None), (NAT, None)):
    verifie(f"adresse {u[-34:]}", D.dans_l_adresse(u) == d)
verifie("préfixe du moteur", D.dans_l_extrait("Nov 14, 2026 · SpaceX", J) == date(2026, 11, 14))
verifie("préfixe relatif", D.dans_l_extrait("2 days ago · Texte", J) == date(2026, 12, 20))
verifie("date du flux RSS", D.connue({"url": "https://a.fr/x", "date_flux":
        "Mon, 21 Dec 2026 10:00:00 +0000"}, J) == date(2026, 12, 21))
verifie("jamais une date future", D.connue({"url": "https://a.fr/article-20270105"}, J) is None)

# 2. Ce qui peut nourrir une brève du jour
nat = {"url": NAT, "title": "Dépression tropicale Nat", "_axe": "générique",
       "snippet": "Le centre de la dépression pourrait passer à 100km au Sud de Tahiti"}
verifie("Nat, extrait sans date : écarté", bool(D.hors_actualite(nat, False, J)))
D.noter(NAT, '{"datePublished":"2024-02-08T06:15:28+01:00"}')
verifie("Nat, page datée de 2024 : écartée", "jours" in D.hors_actualite(nat, False, J))
verifie("document officiel ancien : gardé", D.hors_actualite(
    {"url": "https://www.senat.fr/x-20200101"}, True, J) == "")
verifie("presse de 38 jours : gardée", D.hors_actualite(
    {"url": "https://www.lemonde.fr/sciences/article/2026/11/14/x.html"}, False, J) == "")
verifie("page lue sans date : gardée", D.hors_actualite(
    {"url": "https://www.ici.fr/x", "snippet": "a" * 900}, False, J) == "")
verifie("résultat d'actualité sans date : gardé", D.hors_actualite(
    {"url": "https://www.ici.fr/y", "_axe": "actualités"}, False, J) == "")
verifie("institution non soumise à l'âge", P.source_officielle("https://www.insee.fr/x")
        and not P.source_officielle("https://www.lemonde.fr/x"))

verifie("page de novembre : pas du moment", not D.du_moment(
    {"url": "https://www.lorientlejour.com/a-20261127", "_axe": "actualités"}, 7, J))
verifie("page d'hier : du moment", D.du_moment({"url": "https://a.fr/x-20261221"}, 7, J))
verifie("sans date hors actualités : pas du moment", not D.du_moment(
    {"url": "https://a.fr/x", "_axe": "générique"}, 7, J))

# 3. La date affichée n'est plus celle du rédacteur
art = {"sources": [{"url": NAT, "date": "23 décembre 2026"},
                   {"url": "https://www.ici.fr/z", "date": "21 décembre 2026"},
                   {"url": "https://www.ici.fr/w", "date": "21 décembre 2026"}]}
four = [nat, {"url": "https://www.ici.fr/z", "snippet": "Publié le 21 décembre 2026 à Nancy"},
        {"url": "https://www.ici.fr/w", "snippet": "Aucun jour ici"}]
D.dater(art, four, P._date_source, jour=J)
verifie("vraie date remise", art["sources"][0]["date"] == "8 février 2024")
verifie("avant le rendu, rien n'est effacé", art["sources"][2]["date"] == "21 décembre 2026")
D.dater(art, four, P._date_source, effacer=True, jour=J)
verifie("date portée par le texte : gardée", art["sources"][1]["date"] == "21 décembre 2026")
verifie("date que rien n'établit : retirée", art["sources"][2]["date"] == "")

# 4. Une page lue passe devant dix titres
fait = P._mots_du_fait("Volodymyr Zelensky annonce avoir frappé une cible russe avec un missile")
texte = "Volodymyr Zelensky annonce une cible russe frappée par un missile. " * 20
verifie("page lue sur le fait", P.couverture_lue({"snippet": texte}, fait) >= 0.5)
verifie("titre seul : pas une page lue", P.couverture_lue({"snippet": texte[:200]}, fait) == 0)
verifie("longue page sur autre chose", P.couverture_lue({"snippet": "Budget de la Sécu. " * 90}, fait) == 0)
trump = P._mots_du_fait("Gadi Eisenkot va rencontrer Donald Trump")
verifie("« Donald Trump » seul ne suffit pas", P.couverture_lue(
    {"snippet": "Donald Trump a publié un faux message. " * 40}, trump) == 0)
titres = [{"url": f"https://a{i}.fr/x", "_meme_fait": True} for i in range(12)]
euronews = {"url": "https://fr.euronews.com/x", "_lue": 0.9, "_presse_lue": True}
f = P._fenetre_du_juge(titres + [euronews])
verifie("la page lue entre dans la fenêtre du juge", f[0] is euronews)
verifie("aucune source perdue ni dupliquée", len(f) == 13 and len({s["url"] for s in f}) == 13)

src = Path(__file__).with_name("pipeline.py").read_text(encoding="utf-8")
verifie("dates corrigées avant les règles d'âge",
        src.index("dates_sources.dater(art, extra, _date_source):") < src.index("_evt_vieux = evenement_ancien(art)"))
verifie("dates relues juste avant le rendu", "dater(art, extra, _date_source, effacer=True)" in src)
sys.exit(1 if ko else 0)
