# -*- coding: utf-8 -*-
"""La photo choisie montre le sujet (23/12 : passants parisiens pour Macron au
Liban, soldats pour une usine serbe, tours de la City pour le fonds chaleur)."""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import choix_image as ci  # noqa: E402


def premier(requete, contexte, *alts):
    return ci.classer([{"id": i, "alt": a} for i, a in enumerate(alts)], requete, contexte)[0]


# « un » est l'ONU, et l'habillage JSON de la réponse ne part pas dans la recherche.
assert ci.requete_propre("content UN peacekeepers Lebanon") == "united nations peacekeepers lebanon"
assert ci.requetes("rocket launch tower", "SpaceX réussit un double rattrapage")[1] == "spacex rocket launch"
assert len(ci.requetes("factory building", "Explosion en Serbie")) == 1

n, p = premier("explosive factory building", "Explosion en Serbie : 20 morts",
               "Soldiers standing by a wall during an explosion", "Industrial factory building with chimneys")
assert p["id"] == 1 and n >= ci.NOTE_MIN
n, p = premier("united nations peacekeeper helmet", "Macron en visite au Liban",
               "Two people crossing a street in Paris, France", "United Nations blue helmet on a table")
assert p["id"] == 1 and n >= ci.NOTE_MIN
n, p = premier("rocket launch tower", "SpaceX réussit un double rattrapage de Starship",
               "Vostok rocket stands poised on launch pad", "SpaceX rocket on its launch pad")
assert p["id"] == 1
n, p = premier("assembly building paris", "Les budgets 2027 adoptés par le Parlement",
               "Aerial view of Paris' historic Opera building",
               "French National Assembly building in Paris with waving flag")
assert p["id"] == 1, "le drapeau français est à sa place sur l'Assemblée"
n, p = premier("government building dakar", "Le FMI approuve un prêt pour le Sénégal",
               "Contemporary Mexican government building", "Street and church in Dakar, Senegal")
assert p["id"] == 1
n, _ = premier("heat wave france", "Mortalité en hausse de 29 % pendant la canicule",
               "Visitors enjoy a sunny day at Cabourg Beach in Normandy, France, with calm waves")
assert n < ci.NOTE_MIN, "pas de plage de vacances pour des morts"
n, _ = premier("government building dakar", "Le FMI approuve un prêt pour le Sénégal",
               "Detail of a historic government building in Baku, Azerbaijan, under a cloudy sky.")
assert n < ci.NOTE_MIN, "un pays absent de la table reste un autre pays"
n, _ = premier("european parliament building", "L'Union européenne taxe le vapotage",
               "European Parliament building in Strasbourg, France")
assert n >= ci.NOTE_MIN, "le siège d'une institution n'est pas un pays étranger"
n, _ = premier("united nations headquarters", "Catherine Pollard, secrétaire générale par intérim de l'ONU",
               "Manhattan's skyline and United Nations Headquarters along East River")
assert n >= ci.NOTE_MIN
n, p = premier("hospital corridor winter", "Grippe : la circulation du SARS-CoV-2 reste faible",
               "Abandoned corridor featuring graffiti-covered walls", "Bright hospital corridor with doors")
assert p["id"] == 1
# Objets marqués par un pays que la description ne dit pas (27/12).
for q, ctx, urne in (("ballot box serbia voting", "La Serbie élit son président", "Close-up of man voting at ballot box"),
                     ("bank building canada", "Le Canada recommande de garder des espèces", "Exterior of historic national bank building")):
    pays = q.replace("ballot box ", "").replace("bank building ", "").split()[0]
    n, p = premier(q, ctx, urne, f"Scenic city skyline in {pays.title()}")
    assert p["id"] == 1 and n >= ci.NOTE_PASSABLE, (q, n)
    assert f"{pays} city" in ci.requetes(q, ctx)
n, _ = premier("ballot box voting", "Les États-Unis votent pour les élections de mi-mandat", "Close-up of man voting at ballot box")
assert n >= ci.NOTE_MIN, "une urne américaine est à sa place pour les États-Unis"
n, _ = premier("bank building canada", "Le Canada recommande des espèces", "Bank building in Toronto, Canada")
assert n >= ci.NOTE_MIN
# Rien qui convienne : la note le dit, au lieu de prendre la première venue.
assert premier("tax office paperwork", "Impôts", "Woman portrait outdoors")[0] < ci.NOTE_PASSABLE
assert ci.classer([], "x") == []
# 31/12 : une route d'İzmir pour le Liban, Alcatraz pour des opposants congolais.
_liban = "Israël frappe un car près de Tripoli, au nord du Liban"
assert ci.note("Traffic flows along a highway in İzmir with a bus", "burned bus highway", _liban) < ci.NOTE_MIN
assert ci.note("Traffic flows along a highway with a bus", "burned bus highway", _liban) >= ci.NOTE_MIN
_congo = "Deux opposants congolais libérés après dix ans de détention à Brazzaville"
_cellule = "Moody black and white photo of a prison building with an open barred door"
assert ci.note(_cellule, "prison building africa", _congo) >= ci.NOTE_MIN
assert ci.note(_cellule, "prison building africa", _congo,
               "https://www.pexels.com/photo/grille-in-alcatraz-prison-17765365/") < ci.NOTE_MIN
# 30/12 : un lieu nommé sans virgule, que la brève ne cite pas, compte comme ailleurs.
for q, ctx, alt in (("assembly national building", "Le site de l'Assemblée nationale piraté", "View of the National Assembly Building in Hanoi with lush green trees"),
                    ("train station platform", "Les tarifs Intercités Paris-Clermont gelés", "A view of Flinders Street Station platforms in Melbourne with trains"),
                    ("collapsed building debris", "Un immeuble s'effondre à Leverkusen", "Collapsed building and debris in Antakya, showing destruction")):
    assert ci.note(alt, q, ctx) < ci.NOTE_MIN, alt
for q, ctx, alt in (("town street snow", "Fortes chutes de neige", "Snow on a town street in December"),
                    ("alsace town street", "À Erstein, un courrier raciste", "Colorful town street in Alsace"),
                    ("alsace town street", "À Erstein, un courrier raciste", "Colorful town street in Colmar, France"),
                    ("man office building", "Le chômage recule", "Man Standing In Front Of Office Building At Night")):
    assert ci.note(alt, q, ctx) == ci.note(re.sub(r" (?:in|In|At) .*", "", alt) if "December" in alt else alt.lower(), q, ctx), alt
# 01/01 : un feu d'artifice illustrait une explosion qui a fait 23 blessés ; des bouteilles, une loi sur les voitures.
feu = "Colorful fireworks lighting up the night sky"
assert ci.note(feu, "fireworks night sky", "Vingt-trois blessés dans l’explosion d’un feu de joie") < ci.NOTE_PASSABLE
assert ci.note(feu, "fireworks night sky", "Auckland et Sydney ouvrent les célébrations du Nouvel An") >= ci.NOTE_MIN
chaine = "Green glass bottles on an assembly line in a factory"
assert ci.note(chaine, "car factory assembly line", "Trump signe une loi interdisant les voitures chinoises") < ci.NOTE_MIN
assert ci.note(chaine, "glass bottles factory", "La consigne du verre revient") >= ci.NOTE_MIN

# 29/12 : pas de photo de fête pour un décès, même demandée par la recherche.
fete = "Elderly woman smiling holding a birthday cake"
assert premier("elderly woman birthday", "La doyenne des Français est morte à 114 ans", fete)[0] < ci.NOTE_PASSABLE
assert ci.note(fete, "elderly woman birthday", "La doyenne des Français fête ses 114 ans") \
    == ci.note(fete, "elderly woman birthday", "La doyenne des Français est morte à 114 ans") + 12, "un vrai anniversaire garde sa photo"

from PIL import Image, ImageDraw  # noqa: E402
import io  # noqa: E402

im = Image.linear_gradient("L").resize((1200, 800)).convert("RGB")
ImageDraw.Draw(im).ellipse((300, 200, 800, 700), fill="white")
tampon = io.BytesIO()
im.resize((800, 533)).save(tampon, "JPEG", quality=60)
assert ci.deja_vue(ci.empreinte(Image.open(tampon)), {ci.empreinte(im)}), "même photo recompressée"
assert not ci.deja_vue(ci.empreinte(im.rotate(90)), {ci.empreinte(im)})
print("OK test_choix_image")
