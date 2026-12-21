# -*- coding: utf-8 -*-
"""Résolution du modèle, partagée génération / vérification.

⚠ TROISIÈME BUG DE LA MÊME FAMILLE. Le 19/08, la génération et le fact-check
lisaient deux listes de CLÉS différentes → 401 silencieux, 32 articles générés,
zéro publié. Corrigé par `cles_fournisseur`. Le 24/08, ils lisent deux MODÈLES
différents pour la même raison : chacun résout dans son coin.

Ce que le run 273 montrait :

    run_pipeline_v3.py force GROQ_MODEL_OVERRIDE = "openai/gpt-oss-120b"
    …avant l'import de pipeline, et LLM_BASE_URL pointe sur api.mistral.ai

Un nom de modèle GROQ envoyé à l'API MISTRAL. Ce garde-fou datait du 16/08,
quand Groq a retiré llama-3.3-70b : il était juste à ce moment-là, et il est
devenu faux au changement de fournisseur sans que rien ne le signale — comme
la table des fenêtres, comme les 11 clés, comme le ratio caractères/token.

Règle qui en sort : **un défaut propre à un fournisseur ne doit s'appliquer que
si c'est ce fournisseur qui sert.** D'où `est_mistral()`, testé plutôt que
supposé.
"""
from __future__ import annotations

import os

# Modèles par défaut, PAR FOURNISSEUR. Un nom de modèle n'est jamais portable :
# c'est la leçon du 16/08 (Groq retire un modèle) rejouée à l'envers.
MODELE_REDACTION_MISTRAL = "mistral-large-latest"
MODELE_REDACTION_GROQ = "openai/gpt-oss-120b"


def _fournisseur(env: dict | None = None) -> str:
    """Nom du fournisseur qui SERT, lu sur l'URL. Jamais supposé."""
    base = ((env or os.environ).get("LLM_BASE_URL", "") or "").lower()
    if not base:
        return "groq"
    if "mistral.ai" in base:
        return "mistral"
    if "googleapis.com" in base or "generativelanguage" in base:
        return "gemini"
    return "inconnu"


def est_mistral(env: dict | None = None) -> bool:
    """Le fournisseur qui sert est-il Mistral ? Lu sur l'URL, jamais supposé."""
    return _fournisseur(env) == "mistral"


def modele_redaction(env: dict | None = None) -> str:
    """Modèle de rédaction ET de fact-check — une seule source de vérité.

    `GROQ_MODEL_OVERRIDE` reste prioritaire : c'est le levier d'essai A/B
    branché le 17/08, et le retirer empêcherait de tester un modèle sans
    engager la production. Mais il ne sert plus de VALEUR PAR DÉFAUT — un
    défaut doit suivre le fournisseur.
    """
    lire = (env or os.environ).get
    choix = (lire("GROQ_MODEL_OVERRIDE", "") or "").strip()
    if choix:
        return choix

    fournisseur = _fournisseur(env)
    if fournisseur == "mistral":
        return MODELE_REDACTION_MISTRAL
    if fournisseur == "groq":
        return MODELE_REDACTION_GROQ

    # ── 25/08 : un fournisseur INCONNU ne doit pas recevoir un nom Groq ─────
    # L'essai Gemini l'a montré : `[VERIF-AUTH] modèle=openai/gpt-oss-120b` sur
    # une base Google. La génération marchait (essai_fournisseur patche
    # `pipeline.GROQ_MODEL` après l'import) mais la VÉRIFICATION serait partie
    # avec un nom Groq — donc un 404 sur chaque article, et un run entier
    # perdu à croire que le fournisseur écrit mal.
    #
    # C'est la 4e occurrence de « un défaut propre à un fournisseur survit au
    # changement de fournisseur ». On ne devine plus : hors Groq et Mistral, le
    # modèle doit être NOMMÉ explicitement (GROQ_MODEL_OVERRIDE, ou l'entrée
    # `modele` des workflows d'essai). Lever ici est volontaire — un nom
    # silencieusement faux coûte un run, une exception coûte une seconde.
    raise RuntimeError(
        f"Fournisseur non reconnu ({lire('LLM_BASE_URL', '')!r}) : aucun modèle "
        "par défaut ne peut être deviné. Nommer le modèle via "
        "GROQ_MODEL_OVERRIDE (ou l'entrée `modele` du workflow)."
    )


SECOND_LECTEUR_NVIDIA = "nvidia/nemotron-3.5-super-vl-120b-a12b"


def modele_second_lecteur(env: dict | None = None) -> str:
    """Modèle d'une AUTRE famille que le rédacteur, qui relit la date du fait.

    21/12, banc de 35 brèves (`essai_verificateur.py`) : Qwen, qui rédige, voit
    12 chiffres faussés sur 12 mais rate des faits anciens ; Nemotron trouve ces
    dates sans une seule fausse, mais reproche à tort 8 brèves justes sur 9. On ne
    lui demande donc que la date, que le code vérifie mot pour mot.
    `SECOND_LECTEUR` impose un modèle ; « aucun » le coupe (posé par le prévol
    quand il ne répond pas). Rend "" s'il n'y a pas de second lecteur distinct."""
    lire = (env or os.environ).get
    choix = (lire("SECOND_LECTEUR", "") or "").strip()
    if not choix and "nvidia" in (lire("LLM_BASE_URL", "") or "").lower():
        choix = SECOND_LECTEUR_NVIDIA
    if not choix or choix == "aucun" or choix == modele_redaction(env):
        return ""
    return choix


def corps_sans_reflexion(modele: str, env: dict | None = None) -> dict:
    """Paramètres de requête qui coupent la « réflexion » d'un modèle raisonneur.

    24/10 — `nvidia/nemotron-3-ultra-550b-a55b` (NVIDIA NIM) réfléchit avant de
    répondre et dépense tout son budget de sortie à ça : « Pas de JSON dans la
    réponse » sur 15 vérifications, rédactions coupées à 3 500 tokens. Mesuré :
    avec `chat_template_kwargs.enable_thinking = false`, la réflexion tombe à 0
    caractère et le JSON arrive directement (45 tokens au lieu de 128).

    21/12 - MEME PANNE, AUTRE MODELE : `qwen/qwen4-35b-a3b`. Le run 50856853989
    a genere 57 fois sans une seule erreur (la panne `400 DEGRADED` de nemotron
    est finie), puis a perdu SIX articles deja ecrits et deja ancres sur
    `[VERIF] Erreur API detection ('NoneType' object has no attribute 'strip')`.
    MESURE, lue dans le journal et non supposee : les six appels de detection
    rendent `completion=4000` - EXACTEMENT le `max_tokens` reserve - et
    `message.content` a None. Le budget entier est parti en reflexion, la
    reponse a ete coupee avant le JSON. C'est la pathologie du 24/10 au
    caractere pres.

    Le parametre n'est PAS une invention nemotron : `enable_thinking` vient du
    gabarit de conversation Qwen3, dont Qwen4 herite. On ne l'etend donc pas par
    analogie - c'est la meme option, portee par la meme famille de gabarits. Un
    fournisseur qui l'ignore repond 400, cas deja traite sans perdre le sujet.

    Rend {} partout ailleurs : un paramètre inconnu ne doit pas être envoyé à un
    autre fournisseur. Même corps pour le SDK (`extra_body`) et pour `requests`.

    21/12 — même défaut sur `qwen/qwen4-35b-a3b` : 6 vérifications perdues,
    4 000 tokens de complétion tous en réflexion, `content` nul. Les modèles
    Qwen et GLM servis par NIM lisent le même interrupteur de gabarit.
    """
    base = ((env or os.environ).get("LLM_BASE_URL", "") or "").lower()
    m = (modele or "").lower()
    if "nvidia" in base and any(f in m for f in ("nemotron", "qwen", "z-ai/glm")):
        return {"chat_template_kwargs": {"enable_thinking": False}}
    return {}


# -- UN content A None N'EST PAS UNE PANNE D'API - 21/12 -----------------------
#
# Six articles du run 50856853989 sont morts sur
# `[VERIF] Erreur API detection ('NoneType' object has no attribute 'strip')`.
# Le message ne dit rien de ce qui s'est passe : il nomme un attribut Python la
# ou la cause est « le modele a brule tout son budget en reflexion et la
# reponse a ete coupee avant le JSON » (completion = max_tokens exactement).
# C'est la famille `finish_reason` du 18/08 : « coupe » et « jamais ecrit » ont
# le meme symptome et appellent des correctifs OPPOSES.
#
# Trois chemins construisaient ce `.strip()` separement (deux dans
# verification_legacy, un dans pipeline). On partage, parce que « corriger un
# cote d'un chemin duplique, c'est laisser le bug entier sur l'autre ».


class ReponseVide(RuntimeError):
    """Le fournisseur a repondu, mais sans texte exploitable."""


def texte_du_message(message, fin: str | None = None, reserve: int | None = None,
                     consomme: int | None = None) -> str:
    """Texte d'une reponse, ou une ReponseVide qui DIT ce qui a manque.

    Accepte un dict (chemin `requests`) comme un objet du SDK.

    `reasoning_content` n'est JAMAIS lu. Une reflexion contient des brouillons :
    un rapport de fact-check esquisse (« problemes: [] ») y serait pris pour le
    verdict, et un article non verifie serait publie. Pas de reponse = rejet.

    Ne decide RIEN : aucune relance, aucun seuil. Elle rend le texte ou leve.
    """
    def _champ(nom):
        if isinstance(message, dict):
            return message.get(nom)
        return getattr(message, nom, None)

    valeur = _champ("content")
    if isinstance(valeur, str) and valeur.strip():
        return valeur.strip()

    detail = []
    if fin:
        detail.append(f"fin={fin}")
    if consomme is not None and reserve is not None:
        detail.append(f"completion={consomme}/{reserve} reserves")
        if consomme >= reserve:
            detail.append("budget de sortie ENTIEREMENT consomme "
                          "(reflexion non coupee ? voir corps_sans_reflexion)")
    raise ReponseVide("reponse sans texte"
                      + (" - " + " - ".join(detail) if detail else ""))
