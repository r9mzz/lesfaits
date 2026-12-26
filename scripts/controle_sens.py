# -*- coding: utf-8 -*-
"""Les mots et les chiffres sont dans la source, mais la phrase dit autre chose.

25 et 26/12 : « un centre abrite 56 355 personnes » (le total de tous les centres),
« les préfectures autorisent le remplissage » (elles dérogent sur les espèces
protégées). L'ancrage ne peut pas le voir : tout y est. La grande consigne de
`verification_legacy` le demande, au milieu de trente autres points.

Ici, une seule question, phrase par phrase. Un reproche n'est retenu que si le
passage invoqué se retrouve mot pour mot dans un extrait et la phrase dans la brève.
"""
from __future__ import annotations

import json
import re

from controles_texte import couper_phrases

PLAFOND_EXTRAITS = 60_000
# Mesuré le 26/12 sur 15 brèves fautives et 24 justes. Sans raisonnement : 2 erreurs vues
# sur 15. Avec : environ la moitié, et aucun reproche à tort quand les extraits sont
# entiers. Un autre modèle (nemotron) accusait 11 brèves justes sur 24.
MODELES_MESURES = ("qwen4-35b",)
RESERVE = 16_000

CONSIGNE = """Tu compares une brève de presse à ses sources. Une seule question, phrase par phrase : la phrase dit-elle LA MÊME CHOSE que la source ? Les mots et les chiffres ont déjà été vérifiés, ils sont dans les sources. S'il y a une erreur, elle est dans ce qu'on leur fait dire.

Pour chaque phrase numérotée, trouve le passage qui l'établit, recopie-le mot pour mot, puis compare :
- qui : la même personne ou le même organisme agit, parle ou subit ;
- quoi : le même acte (reporter n'est pas annuler, proposer n'est pas décider, un acte voisin n'est pas le même acte) ;
- chiffre : il compte la même chose, sur le même territoire et la même période (une partie n'est pas le total, un cas n'est pas l'ensemble) ;
- lien : même cause, même conséquence, même affaire (deux affaires différentes ne sont pas réunies, deux événements proches ne deviennent pas cause et effet) ;
- certitude : probable, annoncé, demandé, contesté ou soumis à condition dans la source ne devient pas établi, fait ou acquis ;
- moment : le même jour, et un fait passé n'est pas annoncé comme à venir.

"meme_sens" vaut false SEULEMENT si un lecteur qui croit la phrase croirait quelque chose de faux. Il vaut true pour un synonyme, un arrondi fidèle, un détail laissé de côté, une phrase moins précise mais juste, ou un fait donné par un autre extrait. Si deux extraits se contredisent, la phrase est juste dès qu'elle suit l'un des deux.

Réponds en JSON, une entrée par phrase :
{"phrases": [{"n": 0, "passage": "recopié mot pour mot d'un extrait", "point": "qui | quoi | chiffre | lien | certitude | moment | aucun", "ecart": "la phrase fait croire que… alors que la source dit que…, ou vide", "meme_sens": true}]}

PHRASES DE LA BRÈVE :
{PHRASES}

EXTRAITS DES SOURCES :
{EXTRAITS}"""


def _compact(t) -> str:
    import unicodedata
    t = unicodedata.normalize("NFD", str(t or "").lower())
    return re.sub(r"[^a-z0-9]+", " ", "".join(c for c in t if unicodedata.category(c) != "Mn")).strip()


def phrases(art: dict) -> list:
    resume = art.get("resume")
    resume = " ".join(map(str, resume)) if isinstance(resume, list) else str(resume or "")
    faits = str((art.get("corps") or {}).get("faits") or "")
    nettoyer = lambda t: re.sub(r"\s*\[\d+\]", "", t).strip()
    return [p for p in map(nettoyer, [str(art.get("titre") or ""), *couper_phrases(resume),
                                      *couper_phrases(faits)]) if p]


def consigne(art: dict, extraits: list) -> str:
    utiles = [e for e in extraits if str(e.get("texte") or "").strip()]
    part = PLAFOND_EXTRAITS // max(1, len(utiles))
    blocs = "\n\n".join(f"<<< {e.get('titre') or e.get('url') or ''}\n{str(e['texte'])[:part]}\n>>>" for e in utiles)
    return (CONSIGNE.replace("{PHRASES}", "\n".join(f"{i}. {p}" for i, p in enumerate(phrases(art))))
            .replace("{EXTRAITS}", blocs))


def lire(reponse: str, art: dict, extraits: list) -> list:
    """Écarts retenus : passage retrouvé mot pour mot, phrase existante."""
    m = re.search(r"\{.*\}", re.sub(r"<think>.*?</think>", "", reponse or "", flags=re.S), re.S)
    lignes = (json.loads(m[0]) if m else {}).get("phrases")
    if not lignes:
        raise ValueError("réponse illisible")  # « rien à redire » et « pas de réponse » ne se confondent pas
    textes, ps, sortie = [_compact(e.get("texte")) for e in extraits], phrases(art), []
    for q in lignes:
        if not isinstance(q, dict) or q.get("meme_sens") is not False:
            continue
        n, passage = q.get("n"), _compact(q.get("passage"))
        if not str(n).isdigit() or int(n) >= len(ps) or len(passage.split()) < 4:
            continue
        if not any(passage in t for t in textes):
            continue
        sortie.append({"n": int(n), "phrase": ps[int(n)], "point": str(q.get("point") or ""),
                       "ecart": str(q.get("ecart") or ""), "passage": str(q.get("passage"))})
    return sortie


def ecarts(art: dict, extraits: list, appel) -> list:
    return lire(appel(consigne(art, extraits), RESERVE), art, extraits)
