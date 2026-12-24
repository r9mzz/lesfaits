"""Contrôles déterministes du texte d'une brève, nés de la relecture du 24/12.

- citation : ce qui est entre « » doit se lire tel quel dans une source reçue ;
- jour et date : « vendredi 26 décembre » quand le 26 est un samedi ;
- chapeau sans aucun repère de temps : le lecteur ne sait pas quand.

Aucun appel réseau, aucun modèle.
"""
from __future__ import annotations

import re
import unicodedata
from datetime import date

from doublon_texte import JOURS, MOIS

_CITATION_RE = re.compile(r"«\s*([^«»]+?)\s*»")
_COUPE_RE = re.compile(r"\[[^\]]*\]|\([.…]+\)|…|\.\.\.")
_PREMIERE_PERSONNE_RE = re.compile(r"\b(?:je|nous|mon|ma|mes|notre|nos|moi)\b|\b[jm]['’]", re.I)
_JOUR_DATE_RE = re.compile(
    r"\b(" + "|".join(JOURS) + r")\s+(\d{1,2})(?:er)?\s+(" + "|".join(MOIS) + r")(?:\s+(20\d\d))?", re.I)
_REPERE_RE = re.compile(
    r"\b(?:" + "|".join(list(JOURS) + list(MOIS)) + r"|hier|aujourd['’]hui|demain|20\d\d|"
    r"ce (?:matin|soir|week-end)|cette (?:nuit|semaine|année)|"
    r"(?:cet|cette|ce) (?:hiver|été|automne|printemps))\b", re.I)


def norme(texte: str) -> str:
    t = unicodedata.normalize("NFKD", str(texte or "").lower().replace("œ", "oe").replace("æ", "ae"))
    return " ".join(re.findall(r"[a-z0-9]+", "".join(c for c in t if not unicodedata.combining(c))))


def citations_inexactes(texte: str, sources: list) -> list:
    """Citations de deux mots ou plus introuvables mot pour mot dans les sources.
    `sources` : textes déjà passés par `norme`. Sans source lisible, rien à dire."""
    sources = [f" {s} " for s in sources if s]
    if not sources:
        return []
    fautes = []
    for q in _CITATION_RE.findall(texte or ""):
        morceaux = [m for m in map(norme, _COUPE_RE.split(q)) if m]
        if sum(len(m.split()) for m in morceaux) < 2:
            continue
        if not any(all(f" {m} " in s for m in morceaux) for s in sources):
            fautes.append(q)
    return fautes


def sans_guillemets(phrase: str, citation: str) -> str | None:
    """La phrase en discours indirect ; None si c'est impossible (« je… », « : »)."""
    m = re.search(r"«\s*" + re.escape(citation) + r"\s*»", phrase)
    if not m or _PREMIERE_PERSONNE_RE.search(citation) or phrase[:m.start()].rstrip().endswith(":"):
        return None
    return phrase[:m.start()] + citation + phrase[m.end():]


def jours_faux(texte: str, publie: date) -> list:
    """« vendredi 26 décembre » dont le 26 n'est pas un vendredi. Sans année écrite,
    on prend la date la plus proche de la publication."""
    fautes = []
    for m in _JOUR_DATE_RE.finditer(texte or ""):
        annees = [int(m[4])] if m[4] else [publie.year - 1, publie.year, publie.year + 1]
        candidats = []
        for an in annees:
            try:
                candidats.append(date(an, MOIS[m[3].lower()], int(m[2])))
            except ValueError:
                continue
        if candidats:
            d = min(candidats, key=lambda x: abs((x - publie).days))
            if d.weekday() != JOURS[m[1].lower()]:
                fautes.append(m[0])
    return fautes


def sans_repere_de_temps(chapeau: str) -> bool:
    return bool((chapeau or "").strip()) and not _REPERE_RE.search(chapeau)
