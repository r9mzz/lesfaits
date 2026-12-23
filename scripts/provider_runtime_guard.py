"""Validation minimale de la configuration du fournisseur LLM.

Le runtime ne doit jamais mélanger les identifiants Groq et ceux d'un
fournisseur externe. ``LLM_BASE_URL`` et ``LLM_API_KEY`` forment donc une
configuration atomique : soit les deux sont absents (Groq par défaut), soit
les deux sont présents.

Le runner V3 historique résout encore son fallback Groq avant d'appeler ce
prévol. Quand une base Mistral est configurée sans override explicite utile,
il peut donc arriver ici avec ``openai/gpt-oss-120b`` déjà injecté. Ce nom
n'existe pas chez Mistral : on le remplace par le défaut Mistral canonique
avant tout import du pipeline. Un override Mistral explicite est conservé.

Depuis le run #297 (29/08), le prévol vérifie aussi qu'au moins une clé du
fournisseur externe peut réellement appeler le modèle configuré. Les erreurs
401/402/403/404 sont permanentes pour le couple clé/modèle : si TOUTES les clés
échouent ainsi, continuer la collecte et tenter des dizaines de sujets ne peut
rien produire. Les erreurs transitoires (429, 5xx, réseau) restent au contraire
à la charge des mécanismes de retry du pipeline et ne bloquent pas le run ici.
"""
from __future__ import annotations

import os
import re
import time


_GROQ_RUNTIME_DEFAULT = "openai/gpt-oss-120b"
_MISTRAL_RUNTIME_DEFAULT = "mistral-large-latest"
_PERMANENT_PROVIDER_STATUS = {401, 402, 403, 404}
_MODELE_HORS_SERVICE_RE = re.compile(r"DEGRADED function cannot be invoked|function cannot be invoked", re.I)


def _provider_keys(values) -> list[str]:
    """Retourne les clés LLM dédiées, dans l'ordre, sans doublons ni blancs."""
    found: list[tuple[int, str]] = []
    for name, raw in values.items():
        if name == "LLM_API_KEY":
            rank = 1
        else:
            match = re.fullmatch(r"LLM_API_KEY_(\d+)", str(name))
            if not match:
                continue
            rank = int(match.group(1))
        key = str(raw or "").strip()
        if key:
            found.append((rank, key))
    found.sort(key=lambda item: item[0])
    result: list[str] = []
    for _, key in found:
        if key not in result:
            result.append(key)
    return result


# 21/12 — le run 50898314054 est mort sur UNE sonde de 30 s, alors que le même
# modèle avait répondu tout l'après-midi. Un créneau entier perdu pour un silence
# passager. On resonde avant d'abandonner : ~30 min d'attente au plus, sur les
# 300 du job, et l'arrêt avant collecte reste le même si le silence dure.
_PAUSES_RESONDE_S = (60, 120, 240, 480, 900)


class FournisseurMuet(RuntimeError):
    """Toutes les clés ont expiré : silence, pas refus. Seul cas resondé."""


def validate_provider_access(values=None, post=None, dormir=None) -> None:
    """Sonde le fournisseur, en réessayant tant qu'il est seulement MUET."""
    dormir = time.sleep if dormir is None else dormir
    for pause in _PAUSES_RESONDE_S:
        try:
            return _sonder_une_fois(values, post)
        except FournisseurMuet:
            print(f"[PRÉVOL FOURNISSEUR] fournisseur muet — nouvelle sonde dans {pause} s", flush=True)
            dormir(pause)
    return _sonder_une_fois(values, post)


# 21/12 — UN SEUL MODÈLE GRATUIT, C'EST UN SEUL POINT DE PANNE. Du 19 au 21/12,
# nemotron-3-ultra hors service = zéro brève pendant trois jours. Le secours ne
# sert QUE si le modèle principal est refusé ou muet, c'est-à-dire quand le run
# ne produirait rien ; tous les contrôles éditoriaux s'appliquent à l'identique.
# Écarté le 21/12 sur « 141-149 mots, plancher 350 » : c'est le plancher d'un
# ARTICLE. La production est en brèves (110-200 mots), où cette longueur convient.
_MODELES_SECOURS_NVIDIA = ("nvidia/nemotron-3.5-super-vl-120b-a12b",)


def assurer_fournisseur(values=None, post=None, dormir=None) -> str:
    """Garde le modèle principal s'il répond, sinon bascule sur un secours.

    Rend le modèle retenu. Lève l'erreur D'ORIGINE si aucun secours ne répond :
    c'est elle qui dit ce qui est en panne.
    """
    values = os.environ if values is None else values
    principal = str(values.get("GROQ_MODEL_OVERRIDE", "") or "").strip()
    try:
        validate_provider_access(values, post, dormir)
        return principal
    except RuntimeError as erreur:
        if "nvidia" not in str(values.get("LLM_BASE_URL", "") or "").lower():
            raise
        for secours in _MODELES_SECOURS_NVIDIA:
            if secours == principal:
                continue
            values["GROQ_MODEL_OVERRIDE"] = secours
            try:
                _sonder_une_fois(values, post)
            except RuntimeError:
                continue
            values["LLM_MODELE_PRINCIPAL"], values["LLM_MODELE_SECOURS"] = principal, secours
            print(f"[PRÉVOL FOURNISSEUR] /!\\ {principal} indisponible — ce run "
                  f"utilise le modèle de SECOURS {secours}. Cause : {erreur}", flush=True)
            return secours
        values["GROQ_MODEL_OVERRIDE"] = principal
        raise


# 23/12 — LE SECOURS TENAIT TOUT LE RUN. Deux runs partis pendant un silence de
# Qwen ont fini sur Nemotron : 23 brèves refusées pour des motifs « légaux »
# souvent inventés, contre 0 sur 32 la veille avec Qwen, qui répondait pourtant
# de nouveau par moments. On resonde donc le principal entre deux sujets.
_PAUSE_RETOUR_S = 300
_PROCHAINE_SONDE = [0.0]


def modele_du_sujet(values=None, post=None, maintenant=None) -> str:
    """Modèle du prochain sujet, dans un run parti sur le secours ; "" sinon.

    Appelé ENTRE deux sujets : rédaction et vérification d'une même brève ne
    changent jamais de modèle. Le principal ne revient que sur une réponse
    réelle (un 429 ou un 5xx n'en est pas une) ; s'il se tait de nouveau, on
    repasse au secours au lieu de perdre les sujets restants en attente."""
    values = os.environ if values is None else values
    principal = str(values.get("LLM_MODELE_PRINCIPAL", "") or "")
    secours = str(values.get("LLM_MODELE_SECOURS", "") or "")
    if not principal or not secours:
        return ""
    actuel = values["GROQ_MODEL_OVERRIDE"]
    instant = time.monotonic() if maintenant is None else maintenant
    if actuel == secours and instant < _PROCHAINE_SONDE[0]:
        return actuel
    try:
        repond = _sonder_une_fois({**values, "GROQ_MODEL_OVERRIDE": principal}, post)
    except RuntimeError:
        repond = False
    choisi = principal if repond else secours
    if not repond:
        _PROCHAINE_SONDE[0] = instant + _PAUSE_RETOUR_S
    if choisi != actuel:
        values["GROQ_MODEL_OVERRIDE"] = choisi
        print(f"[MODÈLE] {principal} " + ("répond de nouveau — il reprend"
              if repond else f"ne répond plus — retour au secours {secours}")
              + " à partir du sujet suivant", flush=True)
    return choisi


def assurer_second_lecteur(values=None, post=None) -> str:
    """Sonde le second lecteur (date du fait) et le coupe s'il est refusé : il ne
    doit ni arrêter le run ni disparaître en silence. Rend le modèle retenu."""
    from modele_fournisseur import modele_second_lecteur
    values = os.environ if values is None else values
    second = modele_second_lecteur(values)
    if not second:
        return ""
    try:
        _sonder_une_fois({**values, "GROQ_MODEL_OVERRIDE": second}, post)
        return second
    except RuntimeError as erreur:
        values["SECOND_LECTEUR"] = "aucun"
        print(f"[PRÉVOL FOURNISSEUR] /!\\ second lecteur {second} indisponible — la date du "
              f"fait n'est relue que par le vérificateur. Cause : {erreur}", flush=True)
        return ""


def _sonder_une_fois(values=None, post=None) -> bool:
    """Échoue tôt si toutes les clés ont une panne d'accès permanente.

    Ce contrôle est volontairement étroit : 401/402/403/404 seulement. Un 429,
    un 5xx ou une exception réseau peut disparaître quelques secondes plus tard
    et ne doit donc jamais transformer un incident transitoire en panne globale.
    ``post`` est injectable afin que la régression soit 100 % déterministe et
    ne consomme aucune API. Rend True seulement si le modèle a répondu.
    """
    values = os.environ if values is None else values
    base_url = str(values.get("LLM_BASE_URL", "") or "").strip()
    if not base_url:
        return False
    model = str(values.get("GROQ_MODEL_OVERRIDE", "") or "").strip()
    keys = _provider_keys(values)
    if not model or not keys:
        return False  # validate_provider_env porte le contrat de présence des variables.

    if post is None:
        import requests
        post = requests.post

    endpoint = base_url.rstrip("/") + "/chat/completions"
    permanent_failures: list[tuple[int, str]] = []
    transient_seen = False
    # 24/10 — NVIDIA NIM gratuit : l'endpoint reste parfois muet des heures. Un
    # run entier se perdait alors en timeouts (4 h pour 2 appels aboutis). La
    # sonde y est donc plus patiente (30 s) et, si TOUTES les clés expirent, on
    # arrête avant la collecte : le créneau suivant réessaiera.
    est_nvidia = "nvidia" in base_url.lower()
    delai_sonde = 30 if est_nvidia else 20
    expirations = 0
    for key in keys:
        try:
            response = post(
                endpoint,
                headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                json={
                    "model": model,
                    "messages": [{"role": "user", "content": "Réponds uniquement OK."}],
                    "max_tokens": 1,
                    "temperature": 0,
                },
                timeout=delai_sonde,
            )
        except Exception as exc:
            transient_seen = True
            if "timeout" in type(exc).__name__.lower() or "timed out" in str(exc).lower():
                expirations += 1
            print(f"[PRÉVOL FOURNISSEUR] sonde réseau transitoirement indisponible : {type(exc).__name__}")
            continue

        status = int(getattr(response, "status_code", 0) or 0)
        if 200 <= status < 400:
            print(f"[PRÉVOL FOURNISSEUR] accès modèle confirmé : {model}")
            return True
        body_txt = str(getattr(response, "text", "") or "")
        # 21/12 — NVIDIA a rendu « 400 DEGRADED function cannot be invoked » sur
        # nemotron-3-ultra du 19/12 au moins jusqu'au 21/12. La sonde est une
        # requête minimale valide : ce 400 n'est pas un défaut de notre requête
        # mais un modèle hors service. Lu comme transitoire, il laissait passer
        # le prévol et le run échouait sur chaque sujet, en vert, 0 article.
        # Seul ce corps précis est permanent : un 400 quelconque reste transitoire.
        if status == 400 and _MODELE_HORS_SERVICE_RE.search(body_txt):
            permanent_failures.append((status, body_txt.replace("\n", " ")[:240]))
            continue
        if status in _PERMANENT_PROVIDER_STATUS:
            body = body_txt.replace("\n", " ")[:240]
            permanent_failures.append((status, body))
            continue
        # 429, 5xx et statuts inconnus : laisser le pipeline appliquer ses
        # retries/rotations plutôt que conclure trop tôt à une panne permanente.
        transient_seen = True

    if est_nvidia and expirations == len(keys):
        raise FournisseurMuet(
            f"Fournisseur injoignable avant génération : modèle {model}, la sonde a "
            f"expiré ({delai_sonde} s) sur toutes les clés. Arrêt avant collecte : "
            "inutile de perdre des heures en timeouts, le prochain créneau réessaiera."
        )

    if permanent_failures and len(permanent_failures) == len(keys) and not transient_seen:
        statuses = ", ".join(str(status) for status, _ in permanent_failures)
        details = " | ".join(body for _, body in permanent_failures if body)[:500]
        suffix = f" — {details}" if details else ""
        raise RuntimeError(
            f"Accès fournisseur impossible avant génération : modèle {model}, "
            f"toutes les clés refusées par erreur permanente ({statuses}){suffix}. "
            "Arrêt avant collecte pour éviter de retenter chaque sujet avec une configuration inutilisable."
        )
    return False


def validate_provider_env(env: dict[str, str] | None = None) -> None:
    """Refuse une configuration partielle et aligne le fallback au fournisseur."""
    values = os.environ if env is None else env
    base_url = str(values.get("LLM_BASE_URL", "") or "").strip()
    api_key = str(values.get("LLM_API_KEY", "") or "").strip()
    if bool(base_url) != bool(api_key):
        if base_url:
            detail = "LLM_BASE_URL est défini mais LLM_API_KEY est vide"
        else:
            detail = "LLM_API_KEY est défini mais LLM_BASE_URL est vide"
        raise RuntimeError(
            "Configuration fournisseur incomplète : " + detail
            + ". Les deux variables doivent être définies ensemble ou laissées vides. "
            "Refus avant tout appel réseau."
        )

    if base_url and "mistral.ai" in base_url.lower():
        model = str(values.get("GROQ_MODEL_OVERRIDE", "") or "").strip()
        if not model or model == _GROQ_RUNTIME_DEFAULT:
            values["GROQ_MODEL_OVERRIDE"] = _MISTRAL_RUNTIME_DEFAULT

    # Le runner de production appelle sans ``env`` : c'est le seul chemin où
    # l'on effectue une sonde réelle. Les tests de résolution de modèle lancent
    # volontairement le runner avec de fausses clés ; ils posent donc le garde
    # explicite ci-dessous. Cette variable n'est pas câblée dans pipeline.yml :
    # la production sonde toujours réellement le fournisseur.
    skip_probe = str(values.get("LLM_SKIP_ACCESS_PROBE", "") or "").strip() == "1"
    if env is None and base_url and not skip_probe:
        assurer_fournisseur(values)
        assurer_second_lecteur(values)
