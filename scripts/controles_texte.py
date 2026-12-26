"""Contrôles déterministes du texte d'une brève, nés de la relecture du 24/12.

- citation : ce qui est entre « » doit se lire tel quel dans une source reçue ;
- jour et date : « vendredi 26 décembre » quand le 26 est un samedi ;
- chapeau sans aucun repère de temps : le lecteur ne sait pas quand ;
- phrases : « J. K. Rowling » n'en termine pas une (25/12) ;
- titre : mot inventé (« vetter »), chiffre que le texte ne donne pas (25/12).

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
    """26/12 : « des affrontements survenus un jeudi » ne dit pas quand non plus."""
    c = re.sub(r"\bun (?:" + "|".join(JOURS) + r")\b(?!\s+\d)", " ", str(chapeau or ""), flags=re.I)
    return bool(c.strip()) and not _REPERE_RE.search(c)


# 25/12 : « les positions de J. » / « K. Rowling, comme étant… » publié en deux
# morceaux. Un découpage qui coupe après une initiale laisse l'ancrage en retirer
# une moitié et publier l'autre.
_FIN_PHRASE_RE = re.compile(r"(?<=[.!?])\s+")
_ABREGE_RE = re.compile(
    r"(?:^|(?<=[\s(«\"'’\-.]))(?:[A-ZÀ-ÖØ-Ý]|MM|Mme|Mlle|Dr|Pr|Me|St|Ste|Mgr|Jr)\.$")
# « hépatite B. », « vitamine D. », « plan B. » : là, la lettre finit la phrase.
_LETTRE_FINALE_RE = re.compile(
    r"\b(?:vitamines?|h[ée]patites?|grippes?|groupes?|plans?|types?|cat[ée]gories?|classes?|"
    r"s[ée]ries?|zones?|ligues?|annexes?|lettres?|halls?|terminal|terminaux|b[âa]timents?|"
    r"lignes?|niveaux?|notes?|poules?|point)\s+[A-Z]\.$", re.I)


def couper_phrases(texte: str, motif=_FIN_PHRASE_RE) -> list:
    """`motif.split(texte)`, sans couper après une initiale ni une civilité."""
    texte = str(texte or "")
    morceaux, debut = [], 0
    for m in motif.finditer(texte):
        avant = texte[debut:m.start()][-40:]
        if _ABREGE_RE.search(avant) and not _LETTRE_FINALE_RE.search(avant):
            continue
        morceaux.append(texte[debut:m.start()])
        debut = m.end()
    return morceaux + [texte[debut:]]


def nuits_impossibles(texte: str) -> list:
    """« la nuit du 21 au 24 décembre » (Kinshasa, 25/12) : deux nuits fondues en une,
    chaque date étant pourtant dans les sources. Une nuit va d'un jour au suivant."""
    fautes = []
    for m in re.finditer(r"nuit du (?:\w+ )?(\d{1,2}|1er)(?: \w+)? au (?:\w+ )?(\d{1,2}|1er)\b",
                         str(texte or ""), re.I):
        a, b = (int(re.match(r"\d+", x)[0]) for x in m.groups())
        if not (b == a + 1 or (b == 1 and a >= 28)):
            fautes.append(m[0])
    return fautes


_LEXIQUE = None


def _lexique():
    """Mots français de pyspellchecker ; vide si le paquet manque : le contrôle
    se tait alors, il ne bloque rien."""
    global _LEXIQUE
    if _LEXIQUE is None:
        try:
            from spellchecker import SpellChecker
            _LEXIQUE = SpellChecker(language="fr", distance=1).word_frequency.dictionary
        except Exception as e:  # noqa: BLE001
            print(f"     [LEXIQUE] indisponible ({type(e).__name__}), titres non contrôlés")
            _LEXIQUE = {}
    return _LEXIQUE


def mots_inventes(titre: str, sources: list) -> list:
    """Mots du titre absents du lexique français ET de toutes les sources :
    « ne pas vetter la loi », « Bethléem celebrate Noël ». Le lexique seul ne
    suffit pas : « drone » et « mégabassine » n'y sont pas. Mesuré le 25/12 sur
    232 titres : 47 mots hors lexique, dont ces deux-là que nulle source n'écrit."""
    lexique = _lexique()
    if not lexique or not any(sources):
        return []
    lus = set()
    for s in sources:
        lus.update(re.findall(r"[a-zà-öø-ÿœæ]+", str(s or "").lower()))
    return [m for m in re.findall(r"(?<![\w.\-])[a-zà-öø-ÿœæ]{4,}(?![\w\-'’]|\.\w)", str(titre or ""))
            if m not in lexique and m not in lus and m.replace("œ", "oe") not in lexique]


def _nombres(texte: str) -> set:
    t = re.sub(r"(?<=\d)[\s\u00a0\u202f.](?=\d{3}\b)", "", str(texte or ""))
    return {n.replace(",", ".") for n in re.findall(r"(?<![\w\-/.])\d+(?:[.,]\d+)?(?![\w\-/])", t)}


def chiffres_du_titre_absents(titre: str, texte: str) -> list:
    """« Au moins 115 morts à Kinshasa », et le texte ne donne aucun bilan (25/12).
    Les années et les nombres d'un chiffre, souvent écrits en lettres, ne comptent pas."""
    titre = re.sub(r"\b\d{1,2}(?:er)?\s+(?:" + "|".join(MOIS) + r")\b", " ", str(titre or ""), flags=re.I)
    return sorted(n for n in _nombres(titre) - _nombres(texte)
                  if len(n) > 1 and not re.fullmatch(r"(?:19|20)\d\d", n))
