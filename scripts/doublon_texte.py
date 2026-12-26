"""Doublon d'une brève déjà publiée, vu sur le TEXTE et sur la DATE du fait.

24/12 : la même annonce sur la grippe et le même rattrapage de Starship ont été
publiés deux jours de suite. Les filtres existants demandent une source commune ;
ici les sources différaient toutes. Le titre seul ne suffit pas (trois rustines,
trois échecs), le texte seul non plus : « SpaceX tente » puis « SpaceX réussit »
se ressemblent autant que le vrai doublon. Il faut donc les deux : un texte
proche ET un chapeau qui donne le même jour. Une suite porte une autre date.

26/12 : « Au moins 115 morts à Kinshasa » publié deux fois, l'un daté du bilan (25),
l'autre des pluies (21). Au-delà de SEUIL_SANS_JOUR, le même jour n'est plus exigé :
sur les brouillons de huit runs, trois vrais doublons au-dessus (0,58 à 0,66), et
aucune suite (« recommande » puis « prête serment » 0,52, vigilance orange puis rouge
0,51, Starship 0,56). Du neuf laisse toujours passer : un chiffre nouveau dans le titre
(un bilan qui monte), ou un jour que la brève publiée ne pouvait pas connaître.
"""
from __future__ import annotations

import html
import math
import re
import unicodedata
from collections import Counter
from datetime import date, timedelta

MOIS = {m: i for i, m in enumerate(
    "janvier février mars avril mai juin juillet août septembre octobre novembre décembre".split(), 1)}
JOURS = {j: i for i, j in enumerate("lundi mardi mercredi jeudi vendredi samedi dimanche".split())}
SEUIL = 0.40
SEUIL_SANS_JOUR = 0.57
JOURS_MAX = 7
AGE_VIEUX_J = 15

_DATE_RE = re.compile(r"\b(\d{1,2})(?:er)?\s+(" + "|".join(MOIS) + r")(?:\s+(20\d\d))?", re.I)
_JOUR_RE = re.compile(r"\b(" + "|".join(JOURS) + r")\b(?!\s+(?:\d|1er))", re.I)
_VIDES = set("dans pour avec sans plus moins leur leurs cette sont etre avoir apres avant entre selon "
             "comme tout tous toute toutes aussi fait faits avait ainsi alors dont mais".split())


def date_publication(texte: str):
    m = _DATE_RE.search(str(texte or ""))
    return date(int(m[3]), MOIS[m[2].lower()], int(m[1])) if m and m[3] else None


def jours_du_chapeau(chapeau: str, publie: date) -> set:
    """Jours précis que le chapeau donne ; « mardi » = le dernier mardi écoulé."""
    jours = set()
    for j, mois, an in _DATE_RE.findall(chapeau or ""):
        try:
            d = date(int(an or publie.year), MOIS[mois.lower()], int(j))
            # Sans année : jusqu'à 60 jours devant, c'est à venir (« le 10 janvier »
            # lu le 24 décembre) ; au-delà, c'est l'année d'avant.
            if not an and (d - publie).days > 60:
                d = d.replace(year=publie.year - 1)
            elif not an and (publie - d).days > 305:
                d = d.replace(year=publie.year + 1)
            jours.add(d)
        except ValueError:
            continue
    for j in _JOUR_RE.findall(chapeau or ""):
        jours.add(publie - timedelta(days=(publie.weekday() - JOURS[j.lower()]) % 7))
    return jours


def chapeau_vieux(chapeau: str, aujourd_hui: date):
    """Jour le plus récent du chapeau si TOUS ses jours ont 15 jours ou plus, sinon None.

    24/12 : le flux parlait de Noël à Taybeh, la brève racontait une opération du
    2 décembre. Un mois seul (« en novembre ») n'est pas un jour : les chiffres
    mensuels officiels, publiés avec retard, ne sont pas concernés."""
    jours = jours_du_chapeau(chapeau, aujourd_hui)
    if jours and (aujourd_hui - max(jours)).days >= AGE_VIEUX_J:
        return max(jours)
    return None


def mots(texte: str) -> Counter:
    t = unicodedata.normalize("NFD", str(texte or "").lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return Counter(m for m in re.findall(r"[a-z0-9]+", t)
                   if (len(m) > 3 or m.isdigit()) and m not in _VIDES)


def chiffres(texte: str) -> set:
    """Nombres du texte hors dates et années, « 34 800 » lu en un seul nombre."""
    t = _DATE_RE.sub(" ", re.sub(r"(?<=\d)[\s\u00a0\u202f.](?=\d{3}\b)", "", str(texte or "")))
    return {n.replace(",", ".") for n in re.findall(r"\d+(?:[.,]\d+)?", t)
            if not re.fullmatch(r"(?:19|20)\d\d", n)}


def fiche(titre: str, chapeau: str, faits: str, publie: date) -> dict:
    corps = re.sub(r"\[\d+\]", " ", f"{chapeau} {faits}")
    return {"titre": titre, "publie": publie, "jours": jours_du_chapeau(chapeau, publie),
            "jours_texte": jours_du_chapeau(f"{titre} {corps}", publie),
            "chiffres_titre": chiffres(titre), "chiffres": chiffres(f"{titre} {corps}"),
            "mots": mots(f"{titre} {corps}")}


def fiche_page(page: str, meta: dict):
    """Fiche d'une page publiée, None si elle n'a ni chapeau ni date."""
    publie = date_publication(meta.get("date"))
    m = re.search(r'<p class="art__resume">(.*?)</p>(.*?)<div class="art__share', page, re.S)
    if not m or not publie:
        return None

    def nu(x):
        x = re.sub(r'<sup.*?</sup>|<p class="art__correction">.*?</p>', " ", x, flags=re.S)
        return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", x)).split())
    return fiche(str(meta.get("titre") or ""), nu(m[1]), nu(m[2]), publie)


def ressemblance(a: dict, b: dict, frequence: Counter, total: int) -> float:
    """Cosinus des mots, chacun pesé par sa rareté parmi les brèves publiées."""
    def poids(f):
        v = {m: (1 + math.log(n)) * math.log((total + 1) / (1 + frequence[m]))
             for m, n in f["mots"].items()}
        return v, math.sqrt(sum(x * x for x in v.values())) or 1.0
    va, na = poids(a)
    vb, nb = poids(b)
    return sum(x * vb.get(m, 0.0) for m, x in va.items()) / (na * nb)


def du_neuf(nouvelle: dict, publiee: dict) -> bool:
    return bool(nouvelle["chiffres_titre"] - publiee["chiffres"]) or any(
        j >= publiee["publie"] and j not in publiee["jours_texte"] for j in nouvelle["jours"])


def doublon(nouvelle: dict, publiees: list) -> tuple | None:
    """(titre publié, ressemblance) si `nouvelle` redit une brève récente, sinon None."""
    frequence = Counter(m for f in publiees for m in f["mots"])
    for f in publiees:
        if abs((nouvelle["publie"] - f["publie"]).days) <= JOURS_MAX:
            r = ressemblance(nouvelle, f, frequence, len(publiees))
            if r >= SEUIL and nouvelle["jours"] & f["jours"] or (
                    r >= SEUIL_SANS_JOUR and not du_neuf(nouvelle, f)):
                return f["titre"], round(r, 2)
    return None
