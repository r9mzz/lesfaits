# -*- coding: utf-8 -*-
"""Choisir, parmi les photos proposées par la banque d'images, celle qui montre
le sujet — au lieu de prendre la première (jusqu'au 23/12 : deux passants à Paris
pour la visite de Macron au Liban, des soldats pour une usine serbe).

Pexels décrit chaque photo en anglais (`alt`). On compare cette description aux
mots-clés du rédacteur, et on écarte ce qui induirait en erreur : un autre pays,
un drapeau, des militaires ou des inconnus que personne n'a demandés.
Fonctions pures, sans réseau.
"""
import re

_VIDES = {
    "a", "an", "the", "of", "in", "on", "at", "by", "with", "and", "or", "for", "to",
    "from", "is", "are", "near", "over", "under", "view", "photo", "image", "content",
    "keywords", "keyword", "beautiful", "modern", "s",
}
# Présents sans avoir été demandés, ces éléments changent le sens de la photo.
_INTRUS = {
    "militaire": (3, r"soldiers?|troops|military|army|armed|rifles?|guns?|weapons?|combat|warships?"),
    "drapeau": (3, r"flags?"),
    "personne": (2, r"man|men|woman|women|people|person|girl|boy|child|children|couple|portrait|"
                    r"businessm[ae]n|businesswom[ae]n|crowd|friends|tourists?|protest\w*|worker|workers"),
    "fiction": (3, r"toys?|figurines?|miniature|lego|illustration|render\w*|3d|cartoon"),
}
# Lieu nommé par la photo → racine française cherchée dans la brève.
_LIEUX = {
    "france": "franc|paris|français", "french": "franc|français", "paris": "paris|île-de-france",
    "germany": "allem", "german": "allem", "berlin": "berlin|allem", "italy": "itali", "rome": "rome|itali",
    "spain": "espagn", "portugal": "portug", "london": "londres|royaume-uni|britann", "uk": "royaume-uni|britann",
    "england": "angle|royaume-uni|britann", "scotland": "écoss", "ireland": "irland", "europe": "europ",
    "switzerland": "suisse", "belgium": "belg", "brussels": "bruxelles|europ", "netherlands": "pays-bas|néerland",
    "poland": "polog|polon", "ukraine": "ukrain", "kyiv": "ukrain|kiev", "russia": "russ", "moscow": "russ|moscou",
    "serbia": "serb", "greece": "grèce|grec", "turkey": "turqu|turc", "istanbul": "turqu|istanbul",
    "usa": "états-unis|améric", "united states": "états-unis|améric", "american": "états-unis|améric",
    "washington": "washington|états-unis|améric", "new york": "new york", "california": "califor",
    "texas": "texas", "florida": "florid", "canada": "canad", "mexico": "mexi", "brazil": "brés",
    "peru": "pérou|péruv", "colombia": "colomb", "argentina": "argentin", "chile": "chili", "cuba": "cub",
    "china": "chin", "beijing": "chin|pékin", "japan": "japon", "tokyo": "japon|tokyo", "korea": "corée|coréen",
    "india": "inde|indien", "thailand": "thaï", "vietnam": "vietnam|viêt", "indonesia": "indonés",
    "bangladesh": "bangladesh|bangladais", "singapore": "singapour", "hong kong": "hong kong",
    "australia": "austral", "israel": "israél|israël", "jerusalem": "jérusalem|israél|israël",
    "gaza": "gaza", "lebanon": "liban", "beirut": "liban|beyrouth", "iran": "iran", "iraq": "irak|irak",
    "syria": "syri", "egypt": "égypt", "dubai": "duba|émirat", "morocco": "maroc", "algeria": "algér",
    "tunisia": "tunis", "senegal": "sénégal", "nigeria": "nigéri", "kenya": "kenya", "south africa": "afrique du sud",
}


def requete_propre(texte: str) -> str:
    """Mots-clés envoyés à la banque d'images. « un » y désigne l'ONU : pris pour
    l'article français, il faisait partir une recherche de passants."""
    t = re.sub(r"[^\w\s'-]", " ", (texte or "").lower())
    t = re.sub(r"\bun\b", "united nations", t)
    garde = [m for m in t.split() if m not in {"content", "keywords", "keyword", "s"}]
    return " ".join(garde[:7])


def _racines(texte: str) -> set[str]:
    return {m[:5] if len(m) > 5 else m.rstrip("s")
            for m in re.findall(r"[a-z0-9]+", (texte or "").lower())
            if m not in _VIDES and len(m) > 1}


def note(alt: str, requete: str, contexte: str = "") -> int:
    """Points gagnés par la description `alt`. `contexte` : titre et résumé français."""
    alt_l, req_l, ctx = (alt or "").lower(), (requete or "").lower(), (contexte or "").lower()
    points = 2 * len(_racines(alt_l) & _racines(req_l))
    for malus, motif in _INTRUS.values():
        if re.search(rf"\b(?:{motif})\b", alt_l) and not re.search(rf"\b(?:{motif})\b", req_l):
            points -= malus
    for lieu, racines in _LIEUX.items():
        if (re.search(rf"\b{lieu}\b", alt_l) and not re.search(rf"\b{lieu}\b", req_l)
                and not re.search(racines, ctx)):
            points -= 3
            break
    return points


# Deux mots du sujet dans la description, sans intrus. En dessous, la photo ne
# montre pas le sujet : on essaie la recherche suivante.
NOTE_MIN = 4


def classer(photos: list, requete: str, contexte: str = "") -> list[tuple[int, dict]]:
    """Photos de la meilleure à la moins bonne ; à égalité, l'ordre de la banque."""
    notes = [(note(p.get("alt", ""), requete, contexte), p) for p in photos]
    return sorted(notes, key=lambda x: -x[0])


def empreinte(img) -> int:
    """Empreinte visuelle (dHash 256 bits) : la même photo recompressée garde la
    même empreinte, contrairement au MD5 du fichier."""
    g = img.convert("L").resize((17, 16)).tobytes()
    return sum((g[r * 17 + c] > g[r * 17 + c + 1]) << (r * 16 + c)
               for r in range(16) for c in range(16))


def deja_vue(e: int, connues, ecart: int = 14) -> bool:
    return any(bin(e ^ k).count("1") <= ecart for k in connues)
