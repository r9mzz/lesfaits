# -*- coding: utf-8 -*-
"""COUVERTURE DE PRESSE : combien de rédactions parlent du même fait (22/12).

Mesuré le 22/12 : sur les 34 titres à la une de Google Actualités, le robot
n'en retenait AUCUN. Son premier sujet (125 points) était une « École
thématique : comprendre les sols tassés ». Le barème note la forme (source
institutionnelle, longueur, chiffres), jamais l'importance.

La piste était écrite depuis le 01/08 (« quand 8 flux sur 36 couvrent le même
fait, c'est le signal d'importance le plus fiable »), et abandonnée parce que
le regroupement par MOTS DE TITRE fusionnait des sujets sans rapport. Ici :
  - titre ET résumé, chaque mot pesé par sa rareté du jour (TF-IDF, cosinus) ;
  - aucun chaînage : on compte les voisins DIRECTS d'un article ;
  - une rédaction compte une fois, quel que soit son nombre de flux.
Relu à la main sur 1 073 articles : ONU (15 rédactions), puces (15),
Eisenkot-Trump (14), Macron au Liban (12) ; 22 paires tirées au sort au-dessus
de 0,26 : toutes sur le même événement ou son suivi immédiat.

Signal d'IMPORTANCE seulement : plusieurs journaux peuvent reprendre la même
dépêche, ce n'est donc pas une preuve. Aucun contrôle de fond n'en dépend.
Aucun appel réseau, aucun jeton.
"""
import math
import re
import unicodedata
from collections import Counter, defaultdict
from urllib.parse import urlparse

SEUIL_MEME_FAIT = 0.26      # compte comme reprise du même fait
SEUIL_SUJET_VOISIN = 0.18   # trop proche pour occuper deux places d'un run
COUVERTURE_MIN = 3          # rédactions distinctes : le fait compte
AGE_MAX_H = 48

_VIDES = frozenset(
    "pour dans avec les des une que qui sur plus son sont ont ete aux par est "
    "apres leur cette entre contre selon comme tout tous toute faire aussi mais "
    "pas ses ces elle ils nous vous dont sans sous etre fait deux trois avant "
    "depuis meme encore tres peut lors ainsi alors leurs autre autres cela the "
    "and direct video".split())

# Titres qui n'énoncent pas un fait : direct fleuve, tribune, question…
_FORME_FAIBLE_RE = re.compile(
    r"^\W*(?:en )?direct\b|^\W*(?:vid[ée]o|[ée]dito|podcast|carte|en images|"
    r"analyse|d[ée]cryptage|tribune|portrait|reportage|t[ée]moignages?|entretien|"
    r"opinion|chronique|revue de presse)\b|^\s*[«\"“]|\?|"
    r"\b(?:pourquoi|comment|ce qu(?:e l['’]on|['’]on|['’]il faut)|on vous|"
    r"les images|r[ée]sum[ée])\b",
    re.IGNORECASE)


def _mots(texte: str) -> list[str]:
    t = unicodedata.normalize("NFD", (texte or "").lower())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    return [m[:7] for m in re.findall(r"[a-z]{3,}|\d{2,}", t) if m not in _VIDES]


def editeur(url: str, defaut: str = "") -> str:
    """Rédaction derrière une adresse (`www.` et sous-domaines réunis)."""
    try:
        hote = (urlparse(url).hostname or "").lower()
    except ValueError:
        hote = ""
    if not hote:
        return defaut
    d = ".".join(hote.split(".")[-2:])
    return {"franceinfo.fr": "francetvinfo.fr"}.get(d, d)


def forme_faible(titre: str) -> bool:
    return bool(_FORME_FAIBLE_RE.search(titre or ""))


def _vecteurs(items: list[dict]) -> list[dict]:
    docs = []
    for i in items:
        c: Counter = Counter()
        titre = i.get("title", "")
        for m in _mots(titre):
            c[m] += 2
        # `content` commence par le titre : ne pas le compter une 3e fois.
        for m in _mots((i.get("content") or "")[len(titre):][:300]):
            c[m] += 1
        docs.append(c)
    df = Counter(m for c in docs for m in c)
    n = len(docs)
    out = []
    for c in docs:
        v = {m: (1 + math.log(x)) * math.log(n / df[m])
             for m, x in c.items() if df[m] < n}
        # Les mots propres à un seul article comptent dans la norme : les
        # oublier rendait jumeaux deux textes qui ne partagent qu'un mot.
        norme = math.sqrt(sum(x * x for x in v.values())) or 1.0
        out.append({m: x / norme for m, x in v.items() if df[m] > 1})
    return out


def annoter(items: list[dict], age_heures) -> int:
    """Pose sur chaque item récent `_couverture` (nombre de rédactions) et
    `_voisins` : [(proximité, item)], du plus proche au plus lointain.
    Rend le nombre d'items couverts par au moins COUVERTURE_MIN rédactions."""
    vus, recents = set(), []
    for i in items:
        i["_couverture"], i["_voisins"] = 1, []
        if i.get("url") in vus or age_heures(i.get("date", "")) > AGE_MAX_H:
            continue
        vus.add(i.get("url"))
        recents.append(i)
    if len(recents) < 2:
        return 0
    vecteurs = _vecteurs(recents)
    index = defaultdict(list)
    for k, v in enumerate(vecteurs):
        for m, x in v.items():
            index[m].append((k, x))
    for k, v in enumerate(vecteurs):
        proches: Counter = Counter()
        for m, x in v.items():
            for j, y in index[m]:
                if j != k:
                    proches[j] += x * y
        voisins = sorted(((s, j) for j, s in proches.items()
                          if s >= SEUIL_SUJET_VOISIN), reverse=True)
        recents[k]["_voisins"] = [(s, recents[j]) for s, j in voisins]
        recents[k]["_couverture"] = len(
            {editeur(recents[k].get("url", ""), str(k))}
            | {editeur(recents[j].get("url", ""), str(j))
               for s, j in voisins if s >= SEUIL_MEME_FAIT})
    return sum(1 for i in recents if i["_couverture"] >= COUVERTURE_MIN)


def reprises(item: dict, plafond: int = 6) -> list[dict]:
    """Articles d'AUTRES rédactions sur le même fait, une par rédaction, au
    format des sources candidates. Les textes les plus fournis d'abord."""
    vues = {editeur(item.get("url", ""))}
    out = []
    for _s, v in sorted((x for x in item.get("_voisins", []) if x[0] >= SEUIL_MEME_FAIT),
                        key=lambda x: -min(len(x[1].get("content") or ""), 1500) * x[0]):
        e = editeur(v.get("url", ""))
        if e in vues:
            continue
        vues.add(e)
        out.append({"title": v.get("title", ""), "url": v.get("url", ""),
                    "snippet": v.get("content", ""),
                    "date_flux": v.get("date", ""),
                    "institution": v.get("source_name", "")})
        if len(out) >= plafond:
            break
    return out


def faits_du_jour(candidats: list[dict], est_lisible) -> list[dict]:
    """UN candidat par fait couvert, du plus couvert au moins couvert.

    `candidats` : items publiables (déjà passés par les filtres). Pour chaque
    fait, on prend l'article qui énonce le fait (pas un direct, une tribune ou
    une question), de préférence un article qu'on a le droit de lire."""
    restants = sorted(
        (c for c in candidats if c.get("_couverture", 1) >= COUVERTURE_MIN),
        key=lambda c: (-c["_couverture"], -sum(s for s, _ in c["_voisins"])))
    ids = {id(c) for c in restants}
    pris: set = set()
    out = []
    for chef in restants:
        if id(chef) in pris:
            continue
        # Sujet voisin d'un fait déjà retenu : une seule place par événement.
        if any(id(v) in pris for _s, v in chef["_voisins"]):
            pris.add(id(chef))
            continue
        groupe = [(1.0, chef)] + [(s, v) for s, v in chef["_voisins"]
                                  if s >= SEUIL_MEME_FAIT and id(v) in ids]
        choix = min(groupe, key=lambda x: (forme_faible(x[1].get("title", "")),
                                           not est_lisible(x[1].get("url", "")),
                                           -x[1]["_couverture"], -x[0]))[1]
        if choix is not chef and choix["_couverture"] < COUVERTURE_MIN:
            choix = chef
        pris.update(id(v) for _s, v in groupe)
        # Que des directs, tribunes ou questions : pas d'article à en tirer.
        if not forme_faible(choix.get("title", "")):
            out.append(choix)
    return out
