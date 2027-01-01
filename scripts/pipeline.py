"""
Les Faits — Pipeline éditorial IA v2
====================================
Sources RSS reelles → Filtre éditorial → Groq (Llama) → HTML → Site reconstruit

Usage:
    python pipeline.py                  # scan toutes les sources RSS
    python pipeline.py --dry-run        # scan sans générer
    python pipeline.py --text "..."     # article depuis texte libre
"""

import os, re, json, time, hashlib, argparse, sys, unicodedata, tempfile
from collections import Counter
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from pathlib import Path
from xml.etree import ElementTree as ET
from urllib.parse import urlparse
import urllib.parse

from groq import Groq
import requests
from bs4 import BeautifulSoup
from dotenv import load_dotenv

# Vérification éditoriale 3 passes (Groq Llama 3.3) — inactive sans clé Groq
from cles_fournisseur import cles_fournisseur
from modele_fournisseur import modele_redaction
from json_robuste import _echapper_controles_json
from verification import verifier_article
from html import escape as _esc
import choix_image
import couverture
import sources_connues
import dates_sources
from controles_texte import couper_phrases as _couper_phrases

def _esc_json(s: str) -> str:
    """Échappement sûr pour insertion dans un bloc <script type=application/ld+json>."""
    return json.dumps(s or "")[1:-1].replace("</", "<\\/")

def _esc_js(s: str) -> str:
    """Échappement sûr pour insertion dans une chaîne JS entre apostrophes."""
    return (s or "").replace("\\", "\\\\").replace("'", "\\'").replace("</", "<\\/")


load_dotenv()
sys.stdout.reconfigure(encoding="utf-8")

# ── Chemins ────────────────────────────────────────────────────────────────────
ROOT      = Path(__file__).parent.parent
ARTICLES  = ROOT / "articles"
DATA      = ROOT / "data"
PUBLISHED = DATA / "published.json"
INDEX_JSON= DATA / "articles.json"
ARTICLES.mkdir(exist_ok=True)
DATA.mkdir(exist_ok=True)

# ── URL de base du site public ─────────────────────────────────────────────────
BASE_URL = "https://lesfaits.info"

# Modèle de génération — extrait en constante (21/07) pour permettre un test
# comparatif A/B sans dupliquer le pipeline (voir scripts/test_model_compare.py).
# Le comportement par défaut est strictement inchangé.
# ── MODÈLES PAR DÉFAUT, SOLIDAIRES DU FOURNISSEUR ──────────────────────────
# Un nom de modèle n'a de sens que chez le fournisseur qui le sert. Basculer
# `LLM_BASE_URL` sans changer les noms produit un 404 sur CHAQUE appel — c'est
# ce qui a tué les runs des 15-17/08 quand Groq a retiré llama-3.3-70b sans
# préavis, et ça se reproduirait à l'identique en pointant Mistral avec des
# noms Groq. Les défauts suivent donc la base d'API, et restent surchargeables.
_MISTRAL = "mistral.ai" in os.getenv("LLM_BASE_URL", "")
# 29/11 — ce drapeau manquait, et l'avertissement ci-dessus décrivait donc
# exactement la panne en cours : le juge de pertinence retombait sur un nom de
# modèle GROQ alors que la production tourne sur NVIDIA depuis la bascule.
# Seul le modèle de RÉDACTION suivait le fournisseur (via `modele_redaction`
# et la variable de dépôt `GROQ_MODEL_OVERRIDE`) ; les modèles auxiliaires,
# non.
_NVIDIA = "nvidia" in os.getenv("LLM_BASE_URL", "")
GROQ_MODEL     = modele_redaction()
GROQ_KEY       = os.getenv("GROQ_API_KEY", "")
# Liste dynamique (23/07, Nahil : 23 clés après nettoyage à 1 clé/compte) :
# GROQ_API_KEY_2 à GROQ_API_KEY_N, N ajustable sans toucher au code — il suffit d'ajouter le
# secret GitHub correspondant et de l'exposer dans pipeline.yml. Remplace les
# 7 variables séparées GROQ_KEY2..GROQ_KEY7 codées en dur (devenu intenable
# au-delà de quelques clés).
GROQ_KEYS_SECONDAIRES = [
    v for i in range(2, 41)
    if (v := os.getenv(f"GROQ_API_KEY_{i}", ""))
]
GROQ_ALL_KEYS: list[tuple[str, str]] = (
    ([(GROQ_KEY, "clé 1")] if GROQ_KEY else [])
    + [(k, f"clé {i+2}") for i, k in enumerate(GROQ_KEYS_SECONDAIRES)]
)

# ── LES CLÉS DU FOURNISSEUR — hypothèse du 18/08 DÉMENTIE le 22/08 ──────────
# Ce bloc affirmait : « un fournisseur dont le palier gratuit accorde 1
# milliard de tokens par mois n'a pas ce problème : une clé suffit, et en
# ouvrir onze n'apporterait rien. » C'était faux.
#
# Run du 22/08 : quota épuisé aux TROIS QUARTS du run (402 « Check your
# subscription » à la ligne 892 sur 1234). Runs des 23 et 24 : 73 refus, zéro
# ligne produite, et un job GitHub vert à chaque fois. Le nombre de clés n'est
# pas une propriété du fournisseur, c'est une variable d'exploitation — la même
# leçon que pour Groq le 10/08.
#
# `LLM_API_KEY`, `LLM_API_KEY_2`, `LLM_API_KEY_3`, … remplacent donc la liste
# entière. Tout le reste du code continue de lire `GROQ_ALL_KEYS` — rotation,
# marquage des clés mortes, tour de clé du juge de pertinence : rien à
# réécrire. La résolution est PARTAGÉE avec `verification.py` via
# `cles_fournisseur` : la panne du 19/08 (401 sur le fact-check) venait
# exactement de deux résolutions divergentes entre les deux côtés.
LLM_API_KEYS = cles_fournisseur()
LLM_API_KEY = LLM_API_KEYS[0] if LLM_API_KEYS else ""
if LLM_API_KEYS:
    GROQ_ALL_KEYS = [(k, f"clé fournisseur {i}")
                     for i, k in enumerate(LLM_API_KEYS, 1)]

# ── Clés CÂBLÉES mais ABSENTES des secrets (constat 10/08) ───────────────────
# Quatre jours sans publication : le pipeline tournait sur 9 clés alors que
# `pipeline.yml` en câble 23. Les secrets GROQ_API_KEY_7 à _18 n'existent plus.
#
# GitHub Actions passe `${{ secrets.X }}` d'un secret inexistant comme chaîne
# VIDE, pas comme variable absente. Le filtre `if v` les écartait donc en
# silence : capacité divisée par 2,5, aucun message, aucun échec. C'est ce qui
# a permis à quatre jours de passer sans qu'on sache pourquoi.
#
# On distingue ici les trois états, ce que `os.environ` permet justement :
#   absente de l'environnement → non câblée dans le workflow, normal
#   présente mais vide         → CÂBLÉE ET MANQUANTE ← la panne silencieuse
#   présente et non vide       → utilisable
GROQ_CLES_CABLEES_VIDES: list[str] = [
    nom for nom in (["GROQ_API_KEY"] + [f"GROQ_API_KEY_{i}" for i in range(2, 41)])
    if nom in os.environ and not os.environ[nom].strip()
]


def diagnostic_cles_groq() -> None:
    """Écrit la capacité en tête de run, et alerte si une clé câblée manque.

    ⚠ LE QUOTA GROQ EST PAR COMPTE, PAS PAR CLÉ (correctif du 10/08, Nahil).
    Quatre clés créées sur un même compte se PARTAGENT ses 100 k tokens/jour :
    elles valent 25 k chacune, pas 100 k. Ajouter des clés sur un compte déjà
    utilisé n'ajoute donc AUCUNE capacité — c'est pourquoi 12 d'entre elles ont
    été retirées le 10/08, sans perte. Ne jamais estimer la capacité en
    multipliant le nombre de clés par 100 k : c'est le nombre de COMPTES
    DISTINCTS qui compte, et le code ne peut pas le connaître depuis une clé.

    Diagnostic seul : n'interrompt rien, ne change aucune décision.
    """
    utilisables = len(GROQ_ALL_KEYS)
    manquantes = len(GROQ_CLES_CABLEES_VIDES)
    print(f"[CLÉS GROQ] {utilisables} clé(s) utilisable(s) sur "
          f"{utilisables + manquantes} câblée(s). Capacité réelle = "
          f"100 k × nombre de COMPTES distincts (non déductible d'ici).")
    if manquantes:
        # ::warning:: remonte dans le résumé du run GitHub, pas seulement dans
        # le journal — c'est ce qui manquait pour qu'une perte soit vue.
        # Ne se déclenche que sur un secret câblé ET absent : les clés
        # volontairement retirées le sont AUSSI du workflow, donc pas d'alerte.
        print(f"::warning::{manquantes} clé(s) Groq câblée(s) dans pipeline.yml mais "
              f"ABSENTE(S) des secrets GitHub : {', '.join(GROQ_CLES_CABLEES_VIDES)}. "
              f"Soit créer les secrets, soit retirer les lignes du workflow — "
              f"une clé câblée et vide est silencieusement ignorée.")
PEXELS_KEY     = os.getenv("PEXELS_API_KEY", "")
PIXABAY_KEY    = os.getenv("PIXABAY_API_KEY", "")

# ══════════════════════════════════════════════════════════════════════════════
# SOURCES RSS — retournent du texte propre, pas de JavaScript
# ══════════════════════════════════════════════════════════════════════════════

# Nombre maximum d'articles retenus par flux à chaque run (voir fetch_rss).
# 8 → 20 le 28/07, puis 20 → 40 le 11/08. Mesure qui l'a motivé : à 20, la
# quasi-totalité des flux rendaient EXACTEMENT 20 items — ils étaient donc tous
# tronqués, et on ignorait systématiquement les mêmes articles (les plus
# anciens du flux). On ne savait pas ce qu'on ne voyait pas.
# Ce plafond ne coûte AUCUN token Groq : il n'élargit que le vivier où
# `selectionner_meilleurs` puise ses candidats. Les appels DuckDuckGo, eux, ne
# concernent que les 6 sujets réellement générés par run — donc inchangés.
MAX_ITEMS_PAR_FLUX = 40

RSS_SOURCES = [
    # Le Monde — rubriques thématiques
    {"name": "Le Monde Science",     "url": "https://www.lemonde.fr/sciences/rss_full.xml"},
    {"name": "Le Monde Planète",     "url": "https://www.lemonde.fr/planete/rss_full.xml"},
    {"name": "Le Monde Santé",       "url": "https://www.lemonde.fr/sante/rss_full.xml"},
    {"name": "Le Monde Economie",    "url": "https://www.lemonde.fr/economie/rss_full.xml"},
    {"name": "Le Monde Société",     "url": "https://www.lemonde.fr/societe/rss_full.xml"},
    {"name": "Le Monde Pixel",       "url": "https://www.lemonde.fr/pixels/rss_full.xml"},
    # Idées (entretiens/décryptages) et Décodeurs (data-journalisme factuel) :
    # rubriques structurellement alignées avec l'angle éditorial de Les Faits
    # (analyse à charge factuelle précise) mais absentes jusqu'ici du flux —
    # constat 26/07, Nahil : le flux généraliste Monde/Parisien est surtout
    # composé de guerre/sport-spectacle/fait-divers/people, hors périmètre
    # par choix éditorial ; ces deux rubriques sont le contenu qui correspond
    # réellement à ce qu'on publie.
    {"name": "Le Monde Idées",       "url": "https://www.lemonde.fr/idees/rss_full.xml"},
    {"name": "Le Monde Décodeurs",   "url": "https://www.lemonde.fr/les-decodeurs/rss_full.xml"},
    # Libération
    {"name": "Libération",           "url": "https://www.liberation.fr/arc/outboundfeeds/rss/?outputType=xml"},
    # France Info
    {"name": "France Info",          "url": "https://www.francetvinfo.fr/titres.rss"},
    # Sciences et Avenir
    {"name": "Sciences et Avenir",   "url": "https://www.sciencesetavenir.fr/rss.xml"},
    # Le Figaro
    {"name": "Le Figaro Société",    "url": "https://www.lefigaro.fr/rss/figaro_societe.xml"},
    # Institutions françaises
    # Science internationale
    {"name": "Futura Sciences",      "url": "https://www.futura-sciences.com/rss/actualites.xml"},
    {"name": "CNRS Actualités",      "url": "https://lejournal.cnrs.fr/rss"},
    # Santé publique
    {"name": "INSERM Actualités",    "url": "https://www.inserm.fr/feed/"},
    # Environnement
    {"name": "Reporterre",           "url": "https://reporterre.net/spip.php?page=backend"},
    # Sécurité sanitaire
    # ── Ajouts du 19/07 (Nahil : besoin de plus de matière) ──
    # fetch_rss ignore déjà silencieusement un flux mort (voir gestion 415/406
    # existante) — un flux qui ne répond pas ne casse rien, il rapporte juste
    # 0 sujet. Confiance haute (format standard, documenté) sauf mention contraire.
    {"name": "The Conversation France", "url": "https://theconversation.com/fr/articles.atom"},
    {"name": "RFI",                  "url": "https://www.rfi.fr/fr/rss"},
    {"name": "Numerama",             "url": "https://www.numerama.com/feed/"},
    {"name": "Novethic",             "url": "https://www.novethic.fr/feed"},
    # Institutionnels à forte valeur (source PRIMAIRE directe) mais URL non
    # vérifiable depuis cet environnement (réseau restreint) — à confirmer
    # dans les logs du prochain run réel (GitHub Actions) : chercher
    # "[COLLECTE RSS]" et le nombre d'items par flux.
    {"name": "Santé Publique France", "url": "https://www.santepubliquefrance.fr/rss/actualites.xml"},
    # ── Deuxième vague (19/07, suite) : couvrir les domaines déjà en liste
    # blanche primaire/secondaire mais qui n'avaient encore AUCUN flux RSS
    # configuré — le levier le plus direct pour plus de matière sans rien
    # assouplir. Mêmes réserves de confiance qu'au-dessus (réseau sandbox
    # bloqué, à confirmer au run réel via "[COLLECTE RSS]").
    # -- Presse déjà secondaire, RSS manquant --
    # ancienne URL "www.leparisien.fr/rss.xml" en 404 depuis leur migration
    # d'infra RSS vers un sous-domaine dédié (constat 26/07) — nouveau flux
    # général confirmé par recherche externe (feeds.leparisien.fr/leparisien/rss).
    {"name": "Le Parisien",          "url": "https://feeds.leparisien.fr/leparisien/rss"},
    {"name": "L'Express",            "url": "https://www.lexpress.fr/rss/alaune.xml"},
    {"name": "Ouest-France",         "url": "https://www.ouest-france.fr/rss-en-continu.xml"},
    {"name": "La Croix",             "url": "https://www.la-croix.com/rss.xml"},
    {"name": "France 24",            "url": "https://www.france24.com/fr/rss"},
    {"name": "Mediapart",            "url": "https://www.mediapart.fr/articles/feed"},
    {"name": "20 Minutes",           "url": "https://www.20minutes.fr/feeds/rss-une.xml"},
    # -- Institutions déjà primaires, RSS manquant --
    {"name": "Sénat",                "url": "https://www.senat.fr/themes/rss/therss4.rss"},
    # ── Sources ajoutées le 28/07 — rendement VÉRIFIÉ par check_feeds.py sur
    # le runner GitHub (8 articles chacune) avant ajout, contrairement à la
    # vague du 19/07 dont 13 flux sur 14 étaient morts faute de test.
    {"name": "Le Monde International", "url": "https://www.lemonde.fr/international/rss_full.xml"},
    {"name": "France Culture",       "url": "https://radiofrance.fr/franceculture/rss"},
    {"name": "Courrier international", "url": "https://www.courrierinternational.com/feed/all/rss.xml"},
    {"name": "Slate.fr",             "url": "https://www.slate.fr/rss.xml"},
    {"name": "France Info Sciences", "url": "https://www.francetvinfo.fr/sciences.rss"},
    {"name": "INSERM presse",        "url": "https://presse.inserm.fr/feed/"},
    {"name": "IRD",                  "url": "https://www.ird.fr/rss.xml"},
    # ── Institutions qui PUBLIENT elles-mêmes (11/08) ────────────────────────
    # 69 % des articles publiés n'ont aucune source primaire, alors que
    # `SOURCES_MAJEURES` valorise déjà l'OMS, la Commission et France Stratégie
    # (+35) [⚠ FAUX pour la Commission et France Stratégie jusqu'au 14/12 —
    # voir `FLUX_INSTITUTIONNELS`] : elles n'étaient simplement jamais collectées. Elles ne pouvaient
    # apparaître qu'en aval, si DuckDuckGo les trouvait.
    #
    # Ces trois-là sont les SEULES retenues sur 30 URL testées avec le parseur
    # du pipeline (`scripts/test_flux_candidats.py`). Rendement mesuré avant
    # ajout, jamais supposé :
    #     OMS français          20 items →  5 candidats (dont un à 85 points,
    #                                       très au-dessus du sommet actuel)
    #     Commission européenne 20 items →  3 candidats
    #     France Stratégie      10 items →  1 candidat
    # Écartées faute de rendement : CNIL (0 candidat), Parlement européen (0),
    # Autorité de la concurrence (1, un titre de formulaire), ANSES et INSEE
    # (offres de stage). Injoignables ou URL fausses : Cour des comptes,
    # Légifrance, Banque de France, Météo-France, INRAE, CEA, IGN, Pasteur,
    # Défenseur des droits, ADEME, Vie publique, Assemblée nationale.
    #
    # ⚠ Testé depuis une machine ordinaire. Les WAF de `.gouv.fr` renvoient 403
    # à l'IP des runners GitHub : surveiller `[RSS ERREUR]` sur France Stratégie
    # au premier run, et le retirer s'il est bloqué. L'OMS et la Commission ne
    # sont pas concernées.
    #
    # L'OMS est prise en FRANÇAIS : la version anglaise rendait 13 candidats
    # mais `detect_category` et les lexiques de score ne fonctionnent que sur du
    # français, les sujets auraient été mal classés.
    # OMS RETIRÉE le 12/08 après un seul run. Elle répond 200 depuis une
    # machine ordinaire — testée avec les en-têtes du pipeline, sans en-tête et
    # avec un UA navigateur, 306 ko à chaque fois — mais renvoie 400 depuis le
    # runner GitHub. Blocage par IP, donc rien à corriger côté code : c'est le
    # cas documenté « il faut remplacer la source, changer d'adresse n'y change
    # rien ». Une source morte coûte jusqu'à 12 s de timeout par run.
    # C'était la meilleure prise de la journée du 11/08 (un candidat à 85
    # points, très au-dessus du reste) : si une adresse OMS accessible depuis un
    # datacenter est trouvée un jour, elle vaut la peine d'être retentée — mais
    # via `check_feeds.py`, qui teste DEPUIS le runner. La tester d'ici ne
    # prouve rien, c'est exactement l'erreur que ce commentaire documente.
    {"name": "Commission européenne", "url": "https://ec.europa.eu/commission/presscorner/api/rss?language=fr&pagesize=30"},
    {"name": "France Stratégie",     "url": "https://www.strategie.gouv.fr/rss.xml"},
    # ── Actualité générale LISIBLE (22/12) ───────────────────────────────────
    # Aucun flux « une » n'était collecté : 9 flux du Monde par rubrique, des
    # flux de science, et l'actualité du jour presque absente. Médias publics
    # et institutions, dont l'article d'origine peut être lu en entier.
    {"name": "TV5Monde", "url": "https://information.tv5monde.com/rss.xml"},
    {"name": "LCP", "url": "https://lcp.fr/rss.xml"},
    {"name": "Public Sénat", "url": "https://www.publicsenat.fr/feed"},
    {"name": "Euronews", "url": "https://fr.euronews.com/rss?format=mrss&level=theme&name=news"},
    {"name": "ONU Info", "url": "https://news.un.org/feed/subscribe/fr/news/all/rss.xml"},
]

# Flux lus pour MESURER l'importance d'un fait (`couverture.py`) et fournir ses
# reprises comme sources candidates. Jamais point de départ d'une brève.
RSS_SIGNAL = [
    {"name": "Le Monde Une", "url": "https://www.lemonde.fr/rss/une.xml"},
    {"name": "Le Monde Politique", "url": "https://www.lemonde.fr/politique/rss_full.xml"},
    {"name": "Le Figaro Une", "url": "https://www.lefigaro.fr/rss/figaro_actualites.xml"},
    {"name": "BFM", "url": "https://www.bfmtv.com/rss/news-24-7/"},
    {"name": "HuffPost", "url": "https://www.huffingtonpost.fr/rss/all_headline.xml"},
    {"name": "Sud Ouest", "url": "https://www.sudouest.fr/rss.xml"},
    {"name": "Europe 1", "url": "https://www.europe1.fr/rss.xml"},
    {"name": "La Tribune", "url": "https://www.latribune.fr/feed.xml"},
    {"name": "France Info Monde", "url": "https://www.francetvinfo.fr/monde.rss"},
    {"name": "France Info Politique", "url": "https://www.francetvinfo.fr/politique.rss"},
    {"name": "France Info Economie", "url": "https://www.francetvinfo.fr/economie.rss"},
    {"name": "RTS", "url": "https://www.rts.ch/info/?format=rss/news"},
    {"name": "RTBF", "url": "https://rss.rtbf.be/article/rss/highlight_rtbf_info.xml"},
    {"name": "Radio-Canada", "url": "https://ici.radio-canada.ca/rss/4159"},
    {"name": "Le Devoir", "url": "https://www.ledevoir.com/rss/manchettes.xml"},
    {"name": "Le Temps", "url": "https://www.letemps.ch/articles.rss"},
    {"name": "La Presse", "url": "https://www.lapresse.ca/actualites/rss"},
]

HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"}


# Éditeurs de presse protégés par les droits voisins (art. L218-1 CPI) :
# on ne scrape JAMAIS leur contenu intégral — seul le titre + la description
# courte du flux RSS public sont utilisés comme matière première.
_PRESSE_PROTEGEE = (
    "lemonde.fr", "liberation.fr", "lefigaro.fr", "leparisien.fr",
    "francetvinfo.fr", "franceinfo.fr", "sciencesetavenir.fr",
    "futura-sciences.com", "reporterre.net", "lepoint.fr", "lexpress.fr",
    "nouvelobs.com", "20minutes.fr", "bfmtv.com", "nicematin.com",
    "ouest-france.fr", "sudouest.fr", "lavoixdunord.fr", "letelegramme.fr",
    "ft.com",
    # 22/12 : leurs flux servent à mesurer la couverture ; mêmes limites que
    # le reste de la presse privée française, on ne lit pas l'article.
    "huffingtonpost.fr", "europe1.fr", "latribune.fr",
) + sources_connues.PRESSE_FR


def _est_presse_protegee(url: str) -> bool:
    try:
        host = (urlparse(url).hostname or "").lower()
    except Exception:
        return False
    return any(host == d or host.endswith("." + d) for d in _PRESSE_PROTEGEE)


# Domaines exclus des sources citables pour raison éditoriale (pas légale) :
# réseaux sociaux (pas de source originale vérifiable) et agrégateurs purs
# (MSN, Orange Actu, Google News republlient sans être la source primaire).
_SOURCES_EXCLUES = (
    "linkedin.com", "facebook.com", "twitter.com", "x.com",
    "instagram.com", "reddit.com", "youtube.com", "tiktok.com", "threads.net",
    "msn.com", "actu.orange.fr", "news.google.com", "flipboard.com",
    "1001rss.com",  # 21/12 : miroir RSS, compté comme 2e source d'un titre du Monde
    # 22/12 : médias d'État russes et relais dont l'Union européenne interdit la
    # diffusion (règlement 833/2014, article 2 septies, et ses mises à jour).
    # Une brève sur le PIB reposait sur RT : publiée, puis retirée.
    "rt.com", "rtenfrancais.tv", "rtfrance.tv", "sputniknews.com",
    "sputnikglobe.com", "sputniknews.africa", "ria.ru", "iz.ru", "rg.ru",
    "lenta.ru", "tsargrad.tv", "eadaily.com", "fondsk.ru", "news-front.su",
    "southfront.press", "strategic-culture.su", "voiceofeurope.com",
    "news-pravda.com",
)


def _est_source_exclue(url: str) -> bool:
    try:
        host = (urlparse(url).hostname or "").lower()
    except Exception:
        return False
    return any(host == d or host.endswith("." + d) for d in _SOURCES_EXCLUES)


# Table hostname→nom lisible pour le bloc SOURCES affiché aux lecteurs.
# Couvre les ~50 domaines les plus fréquents du corpus ; fallback sur le
# hostname nettoyé pour tout le reste.
_MEDIA_NOMS: dict[str, str] = {
    # Presse nationale française
    "lemonde.fr":            "Le Monde",
    "lefigaro.fr":           "Le Figaro",
    "leparisien.fr":         "Le Parisien",
    "liberation.fr":         "Libération",
    "lepoint.fr":            "Le Point",
    "lexpress.fr":           "L'Express",
    "nouvelobs.com":         "Le Nouvel Obs",
    "la-croix.com":          "La Croix",
    "mediapart.fr":          "Mediapart",
    "lopinion.fr":           "L'Opinion",
    "lesechos.fr":           "Les Échos",
    "ledevoir.com":          "Le Devoir",
    # Presse régionale / gratuits
    "20minutes.fr":          "20 Minutes",
    "ouest-france.fr":       "Ouest-France",
    "sudouest.fr":           "Sud Ouest",
    "lavoixdunord.fr":       "La Voix du Nord",
    "letelegramme.fr":       "Le Télégramme",
    "nicematin.com":         "Nice-Matin",
    "actu.fr":               "Actu.fr",
    # TV / Radio
    "franceinfo.fr":         "France Info",
    "radiofrance.fr":        "Radio France",
    "statistiques.developpement-durable.gouv.fr": "SDES",
    "developpement-durable.gouv.fr": "ministère de la Transition écologique",
    "inao.gouv.fr":          "INAO",
    "francetvinfo.fr":       "France TV Info",
    "france24.com":          "France 24",
    "bfmtv.com":             "BFM TV",
    "rtl.fr":                "RTL",
    "rfi.fr":                "RFI",
    "rtbf.be":               "RTBF",
    "rts.ch":                "RTS",
    "tf1info.fr":            "TF1 Info",
    # Presse internationale
    "ft.com":                "Financial Times",
    "bbc.com":               "BBC",
    "bbc.co.uk":             "BBC",
    "theguardian.com":       "The Guardian",
    "nytimes.com":           "New York Times",
    "reuters.com":           "Reuters",
    "afp.com":               "AFP",
    "apnews.com":            "AP News",
    "euronews.com":          "Euronews",
    # Science / Tech
    "futura-sciences.com":   "Futura Sciences",
    "sciencesetavenir.fr":   "Sciences et Avenir",
    "science-et-vie.com":    "Science et Vie",
    "numerama.com":          "Numerama",
    "lesnumeriques.com":     "Les Numériques",
    "generation-nt.com":     "Generation NT",
    "techno-science.net":    "Techno-Science",
    "trustmyscience.com":    "Trust My Science",
    "maxisciences.com":      "Maxisciences",
    "notebookcheck.biz":     "NotebookCheck",
    "futurism.com":          "Futurism",
    "nationalgeographic.fr": "National Geographic",
    "geo.fr":                "Géo",
    # Institutionnel / référence
    "wikipedia.org":         "Wikipédia",
    "wikimedia.org":         "Wikimedia",
    "inserm.fr":             "Inserm",
    "cnrs.fr":               "CNRS",
    "vie-publique.fr":       "Vie Publique",
    "sante.gouv.fr":         "Ministère de la Santé",
    "santepubliquefrance.fr": "Santé publique France",
    "letemps.ch":            "Le Temps",
    # Institutions européennes : sans elles, le repli donnait « Europa » à
    # toutes (brève Cour des comptes européenne, 16/12).
    "eca.europa.eu":         "Cour des comptes européenne",
    "ec.europa.eu":          "Commission européenne",
    "commission.europa.eu":  "Commission européenne",
    "europarl.europa.eu":    "Parlement européen",
    "consilium.europa.eu":   "Conseil de l'UE",
    "eur-lex.europa.eu":     "EUR-Lex",
    "curia.europa.eu":       "Cour de justice de l'UE",
    "eea.europa.eu":         "Agence européenne pour l'environnement",
    "efsa.europa.eu":        "EFSA",
    "ecb.europa.eu":         "Banque centrale européenne",
    "publications.europa.eu": "Office des publications de l'UE",
    "pubmed.ncbi.nlm.nih.gov": "PubMed",
    # Santé / Conso
    "doctissimo.fr":         "Doctissimo",
    "topsante.com":          "Top Santé",
    # Finance / Éco
    "boursorama.com":        "Boursorama",
    "jeanmarcmorandini.com": "JM Morandini",
    "zdnet.fr":              "ZDNet",
    "reporterre.net":        "Reporterre",
    # Institutions (15/12) : sans ces entrées, le repli prenait le domaine
    # racine — « gouv.fr » → « Gouv » pour TOUT site gouvernemental (« Gouv
    # indique que… », 10 articles publiés), « Senat » et « Assemblee Nationale »
    # sans accents.
    "senat.fr":                     "Sénat",
    "assemblee-nationale.fr":       "Assemblée nationale",
    "info.gouv.fr":                 "Gouvernement",
    "gouvernement.fr":              "Gouvernement",
    "elysee.fr":                    "Élysée",
    "data.gouv.fr":                 "data.gouv.fr",
    "service-public.gouv.fr":       "Service-public.fr",
    "service-public.fr":            "Service-public.fr",
    "legifrance.gouv.fr":           "Légifrance",
    "vie-publique.fr":              "Vie publique",
    "ecologie.gouv.fr":             "ministère de la Transition écologique",
    "economie.gouv.fr":             "ministère de l'Économie",
    "sante.gouv.fr":                "ministère de la Santé",
    "solidarites-sante.gouv.fr":    "ministère de la Santé",
    "education.gouv.fr":            "ministère de l'Éducation nationale",
    "enseignementsup-recherche.gouv.fr": "ministère de l'Enseignement supérieur et de la Recherche",
    "interieur.gouv.fr":            "ministère de l'Intérieur",
    "justice.gouv.fr":              "ministère de la Justice",
    "agriculture.gouv.fr":          "ministère de l'Agriculture",
    "travail-emploi.gouv.fr":       "ministère du Travail",
    "culture.gouv.fr":              "ministère de la Culture",
    "defense.gouv.fr":              "ministère des Armées",
    "diplomatie.gouv.fr":           "ministère des Affaires étrangères",
    "strategie.gouv.fr":            "France Stratégie",
    "ansm.sante.fr":               "ANSM",
    "ars.sante.fr":                "ARS",
    "sante.fr":                    "Santé.fr",
    "drees.solidarites-sante.gouv.fr": "Drees",
}
# Noms des sites de `sources_connues` ; cette table garde la priorité. Sans eux,
# le texte publié disait « Selon Ladepeche », « Selon UN » (22/12).
_MEDIA_NOMS = {**sources_connues.NOMS, **_MEDIA_NOMS}


def _media_name_from_url(url: str, title_hint: str = "") -> str:
    """Retourne le nom lisible du média depuis son URL.
    Priorité :
      1. Table _MEDIA_NOMS (lookup exact ou domaine racine)
      2. Suffixe extrait du titre DDG (pattern "Titre — Nom du Média")
      3. Fallback hostname nettoyé (stem, tirets→espaces, acronymes ≤3 car.)
    """
    try:
        host = (urlparse(url).hostname or "").lower().removeprefix("www.")
    except Exception:
        return ""
    # 1. Lookup direct
    if host in _MEDIA_NOMS:
        return _MEDIA_NOMS[host]
    # Sous-domaine d'un site public connu (archeologie.culture.gouv.fr →
    # culture.gouv.fr) : on remonte un niveau à la fois, jamais jusqu'à gouv.fr.
    # Le plus précis d'abord : une ARS (x.ars.sante.fr) n'est pas « Santé.fr ».
    parts = host.split(".")
    for i in range(1, len(parts) - 2):
        parent = ".".join(parts[i:])
        if parent in _MEDIA_NOMS:
            return _MEDIA_NOMS[parent]
    # Lookup sur le domaine racine (ex. fr.euronews.com → euronews.com)
    if len(parts) >= 2:
        root = ".".join(parts[-2:])
        if root in _MEDIA_NOMS:
            return _MEDIA_NOMS[root]
    # 2. Extraction depuis le titre DDG ("Titre de l'article — Nom du Média")
    if title_hint:
        for sep in (" — ", " | ", " – ", " - "):
            if sep in title_hint:
                suffix = title_hint.rsplit(sep, 1)[-1].strip()
                # Valide si court, sans point (pas une URL) et sans "..."
                if 2 < len(suffix) < 45 and "." not in suffix and "..." not in suffix:
                    return suffix
    # 3. Fallback : stem du domaine racine, tirets→espaces, capitalize
    # Un site gouvernemental inconnu garde son adresse : « gouv.fr » n'est
    # pas un nom (le repli donnait « Gouv » à tous les ministères).
    if host.endswith(".gouv.fr") or host.endswith(".europa.eu"):
        return host
    stem = parts[-2] if len(parts) >= 2 else host
    # Rejeter les TLDs purs (com, fr, net, org…) qui donnent des noms absurdes
    _TLDS = {"com", "fr", "net", "org", "info", "be", "ch", "eu", "gov", "edu", "io"}
    if stem in _TLDS:
        return host  # retourner le hostname complet en dernier recours
    words = stem.replace("-", " ").split()
    name = " ".join(w.upper() if len(w) <= 3 else w.capitalize() for w in words)
    return name or host


def _extraire_texte_pdf(contenu: bytes) -> str:
    """Texte d'un PDF officiel (rapport, arrêt, étude) — matière que le
    pipeline n'atteignait jamais avant le 05/08.

    Constat en lisant la page « logiciel libre » d'un confrère 100 % IA plus
    étoffé que nous (Poppler dans leur pile) : nos sources DuckDuckGo pointent
    régulièrement vers des PDF (Cour des comptes, Sénat, IGAS, institutions
    européennes) — exactement les documents que le sourcing par question du
    05/08 est censé aller chercher. Sans extraction dédiée, ces liens ne
    servaient à rien : `fetch_full_content` passait le PDF brut à
    BeautifulSoup comme si c'était du HTML, qui n'en tirait que du bruit ou
    une chaîne vide. pypdf est pur Python — aucun binaire système requis,
    contrairement à poppler/pdftotext, donc rien à installer sur le runner."""
    try:
        from pypdf import PdfReader
        from io import BytesIO
    except Exception:
        # Volontairement large (pas seulement ImportError) : une dépendance
        # de pypdf peut échouer à l'import pour des raisons d'environnement
        # sans rapport avec le PDF lui-même — un sujet entier ne doit jamais
        # se perdre pour ça, on repart avec un simple manque de matière.
        return ""
    try:
        reader = PdfReader(BytesIO(contenu))
        # Un rapport officiel peut faire des centaines de pages : on ne lit
        # que le début, largement suffisant pour le résumé exécutif et les
        # premiers constats chiffrés, et ça borne le temps d'extraction.
        pages = reader.pages[:25]
        texte = " ".join(p.extract_text() or "" for p in pages)
        return re.sub(r"\s+", " ", texte).strip()
    except Exception:
        # PDF corrompu, chiffré ou scanné sans couche texte (image pure) :
        # on ne fait pas d'OCR ici, on repart avec une chaîne vide plutôt que
        # de faire planter l'enrichissement d'un sujet entier.
        return ""


_CONTENU_ORIGINE: dict[str, str] = {}


def _contenu_source_origine(url: str) -> str:
    """Contenu de la source d'origine du sujet, mis en cache : `generate` est
    appele plusieurs fois par sujet (relances), on ne rescrape pas a chaque
    tour. Vide pour la presse protegee par droits voisins."""
    if url not in _CONTENU_ORIGINE:
        texte = fetch_full_content(url)
        _CONTENU_ORIGINE[url] = texte[:8000] if len(texte) > 500 else ""
        if not _CONTENU_ORIGINE[url]:
            print("     [SOURCE ORIGINE] sans contenu exploitable — retiree de "
                  "la liste citable (elle ne pourrait pas etre ancree)")
    return _CONTENU_ORIGINE[url]


# MESURE DE LECTURE (13/12) — ne décide rien. Constat du run du 13/12 : 10
# sujets sur 15 avaient leur article d'origine illisible, et le juge ne voyait
# que des titres pour la presse. Aucun compteur ne disait POURQUOI une source
# n'est pas lue : presse protégée, blocage du serveur (403 sur l'IP du runner),
# délai dépassé, page vide (rendu JavaScript, mur de cookies). Chaque appel à
# `fetch_full_content` range son issue ici ; `[LECTURE]` l'affiche par sujet et
# pour le run. Les valeurs renvoyées par `fetch_full_content` sont INCHANGÉES,
# verrouillé par `test_mesures_lecture.py`.
_STATS_LECTURE: Counter = Counter()
_STATS_LECTURE_DOMAINES: dict = {}


def _noter_lecture(url: str, issue: str) -> None:
    try:
        _STATS_LECTURE[issue] += 1
        hote = (urlparse(url).hostname or "?").lower().removeprefix("www.")
        _STATS_LECTURE_DOMAINES.setdefault(hote, Counter())[issue] += 1
    except Exception:  # noqa: BLE001 — une mesure ne coûte jamais un sujet
        pass


def _issue_lecture(texte: str) -> str:
    return "lue" if len(texte) > 500 else "vide_ou_courte"


def _resume_lecture(avant: Counter, apres: Counter) -> str:
    """Différence entre deux relevés, en clair : « 45 lectures — 28 lues… »."""
    d = {k: apres.get(k, 0) - avant.get(k, 0) for k in apres}
    d = {k: v for k, v in d.items() if v > 0}
    total = sum(d.values())
    if not total:
        return ""
    bloq = sorted((k, v) for k, v in d.items() if k.startswith(("http_", "erreur_", "delai")))
    morceaux = [f"{d.get('lue', 0)} lue(s) en entier",
                f"{d.get('presse_protegee', 0)} presse protégée (titre seul)",
                f"{sum(v for _, v in bloq)} bloquée(s)"
                + (f" ({', '.join(f'{k}×{v}' for k, v in bloq)})" if bloq else ""),
                f"{d.get('vide_ou_courte', 0)} page(s) vide(s) ou < 500 car."]
    return f"{total} lecture(s) — " + " · ".join(morceaux)


def _bilan_lecture() -> None:
    """Bilan du run : issues de lecture, et domaines les plus souvent bloqués."""
    if not _STATS_LECTURE:
        return
    print(f"\n[LECTURE] bilan du run : {_resume_lecture(Counter(), _STATS_LECTURE)}")
    echecs = []
    for hote, c in _STATS_LECTURE_DOMAINES.items():
        n_ko = sum(v for k, v in c.items() if k != "lue")
        if n_ko:
            echecs.append((n_ko, hote, ", ".join(f"{k}×{v}" for k, v in c.most_common())))
    for n_ko, hote, detail in sorted(echecs, reverse=True)[:15]:
        print(f"  [LECTURE] {hote:<32} {n_ko:>3} non lue(s) — {detail}")
        for (h, issue), ech in _ECHANTILLONS_LECTURE.items():
            if h == hote:
                print(f"      exemple {issue} : {ech}")
    if _STATS_REPLIS:
        print("  [LECTURE] replis : " + ", ".join(f"{k}×{v}" for k, v in _STATS_REPLIS.most_common()))


# Un navigateur réel envoie toujours Accept et Accept-Language. Un User-Agent
# de Chrome SANS ces en-têtes est la signature d'un robot la plus simple à
# repérer pour un pare-feu applicatif ; le run du 13/12 a pris 252 refus 403
# (OCDE, FMI, Conseil de l'UE…). Ajouter ces en-têtes ne contourne rien : c'est
# ce que tout navigateur envoie. Ça ne lèvera pas un blocage fondé sur l'IP ou
# l'empreinte TLS — le prochain `[LECTURE]` dira combien de 403 restent.
HEADERS_LECTURE = {
    **HEADERS,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,"
              "application/pdf;q=0.9,*/*;q=0.8",
    "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.8",
}

# Premier exemple vu par (domaine, issue) : statut, serveur, <title>. Sans lui,
# « 34 pages vides sur curia » ne dit pas si c'est un rendu JavaScript, un mur
# de cookies ou un défi anti-robot — trois remèdes différents. MESURE SEULE.
_ECHANTILLONS_LECTURE: dict = {}
# Replis réussis (ex. EUR-Lex lu via CELLAR) : compteur À PART, pour que le
# total des lectures de `_resume_lecture` reste une lecture par URL.
_STATS_REPLIS: Counter = Counter()


def _url_normalisee(url: str) -> str:
    """URL lisible par `requests`, ou "" si ce n'est pas une adresse web.

    Le run du 13/12 a compté 32 `MissingSchema` et 3 `InvalidSchema` : des
    adresses sans « https:// » (« //exemple.fr/… », « www.exemple.fr/… ») et
    des identifiants Atom (« tag:theconversation.com,2011:article/… ») pris
    pour des liens. Les premières se réparent, les seconds non."""
    u = (url or "").strip()
    if u.lower().startswith(("http://", "https://")):
        return u
    if u.startswith("//"):
        return "https:" + u
    if re.match(r"^(?:www\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)+(?:[/?#]|$)", u, re.I):
        return "https://" + u
    return ""


def _echantillon(url: str, issue: str, detail: str) -> None:
    try:
        hote = (urlparse(url).hostname or "?").lower().removeprefix("www.")
        _ECHANTILLONS_LECTURE.setdefault((hote, issue), detail[:160])
    except Exception:  # noqa: BLE001
        pass


def _titre_page(html: str) -> str:
    m = re.search(r"<title[^>]*>(.*?)</title>", html or "", re.I | re.S)
    return re.sub(r"\s+", " ", m.group(1)).strip()[:80] if m else ""


def _texte_html(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    # Supprimer les éléments parasites
    for tag in soup(["script", "style", "nav", "footer", "aside",
                      "header", "form", "ads", "iframe", ".pub", ".ad"]):
        tag.decompose()
    # Cibler les balises de contenu éditorial
    content = ""
    for selector in ["article", "main", ".article-content", ".post-content",
                      ".entry-content", '[itemprop="articleBody"]', ".article__content"]:
        el = soup.select_one(selector)
        if el:
            content = el.get_text(separator=" ", strip=True)
            break
    # Fallback : tout le body
    if len(content) < 300:
        content = soup.get_text(separator=" ", strip=True)
    return re.sub(r"\s+", " ", content).strip()


def _html_decode(r) -> str:
    """HTML de la réponse, dans le bon encodage. Sans charset dans l'en-tête,
    `requests` suppose de l'ISO-8859-1 : Radio France, Numerama et le Sénat
    étaient lus « fÃ©vrier » (23/12), et leurs phrases introuvables."""
    brut = getattr(r, "content", None)
    entete = (getattr(r, "headers", {}) or {}).get("Content-Type") or ""
    if not isinstance(brut, bytes) or not brut or "charset" in entete.lower():
        return r.text or ""
    m = re.search(rb"charset=[\"']?([\w-]+)", brut[:4096], re.I)
    for encodage in ([m.group(1).decode("ascii")] if m else []) + ["utf-8"]:
        try:
            return brut.decode(encodage)
        except (LookupError, UnicodeDecodeError):
            continue
    return r.text or ""


def _lire_url(url: str, headers: dict | None = None) -> tuple[str, str]:
    """(texte, issue) — n'enregistre rien. Issue : lue, vide_ou_courte,
    pdf_illisible, http_<code>, delai_depasse, erreur_<Type>."""
    try:
        r = requests.get(url, headers=headers or HEADERS_LECTURE, timeout=15)
    except requests.exceptions.Timeout:
        return "", "delai_depasse"
    except Exception as e:  # noqa: BLE001
        return "", f"erreur_{type(e).__name__}"
    try:
        if r.status_code >= 400:
            _hdrs = getattr(r, "headers", {}) or {}
            _echantillon(url, f"http_{r.status_code}",
                         f"serveur={_hdrs.get('Server', '?')} · "
                         f"titre={_titre_page(getattr(r, 'text', '') or '')!r}")
            return "", f"http_{r.status_code}"
        content_type = (r.headers.get("Content-Type") or "").lower()
        if "application/pdf" in content_type or url.lower().split("?")[0].endswith(".pdf"):
            _pdf = _extraire_texte_pdf(r.content)[:8000]
            return _pdf, ("lue" if len(_pdf) > 500 else "pdf_illisible")
        page = _html_decode(r)
        content = _texte_html(page)
        dates_sources.noter(url, page)
        issue = _issue_lecture(content)
        if issue != "lue":
            _echantillon(url, issue,
                         f"statut={r.status_code} · {len(page)} octets · "
                         f"titre={_titre_page(page)!r} · texte={content[:60]!r}")
        return content[:8000], issue
    except Exception as e:  # noqa: BLE001
        return "", f"erreur_{type(e).__name__}"


# EUR-Lex sert aux robots une page de défi vide (13/12 : 23 pages vides, 10
# lues). Le même texte est publié par CELLAR, le dépôt de l'Office des
# publications de l'UE, interrogeable par numéro CELEX — c'est l'accès prévu
# pour les machines. Essayé UNIQUEMENT quand la lecture directe a échoué :
# aucune lecture qui marchait ne peut régresser.
_CELEX_RE = re.compile(r"CELEX(?::|%3A)([0-9A-Z()_.-]+)", re.I)


def _repli_eurlex(url: str) -> str:
    m = _CELEX_RE.search(url or "")
    if not m:
        return ""
    celex = m.group(1)
    texte, issue = _lire_url(
        f"https://publications.europa.eu/resource/celex/{celex}",
        headers={**HEADERS_LECTURE, "Accept": "application/xhtml+xml,text/html;q=0.9",
                 "Accept-Language": "fra"})
    if issue == "lue":
        _STATS_REPLIS["eurlex_via_cellar"] += 1
        return texte
    _STATS_REPLIS[f"eurlex_cellar_echec_{issue}"] += 1
    return ""


def _nom_modele_public(modele: str) -> str:
    """Nom du modèle tel qu'affiché au lecteur dans « Pourquoi cet article a
    été publié ». Jusqu'au 14/12 l'encadré écrivait « Groq Llama 3.3 » en dur,
    vrai jusqu'au 17/08 et faux depuis : le site se trompait sur sa propre
    méthode. On affiche le modèle RÉELLEMENT utilisé pour la rédaction."""
    m = (modele or "").strip()
    if not m:
        return "non renseigné"
    fournisseur, _, nom = m.rpartition("/")
    return f"{nom} ({fournisseur})" if fournisseur else nom


def fetch_full_content(url: str) -> str:
    """Scrape le contenu complet d'un article depuis son URL.
    Refuse les éditeurs de presse protégés (droits voisins)."""
    if _est_presse_protegee(url):
        _noter_lecture(url, "presse_protegee")
        return ""
    propre = _url_normalisee(url)
    if not propre:
        _noter_lecture(url, "url_invalide")
        _echantillon(url, "url_invalide", repr((url or "")[:120]))
        return ""
    texte, issue = _lire_url(propre)
    if issue != "lue" and "eur-lex.europa.eu" in propre.lower():
        repli = _repli_eurlex(propre)
        if repli:
            texte, issue = repli, "lue"
    _noter_lecture(propre, issue)
    return texte if issue in ("lue", "vide_ou_courte", "pdf_illisible") else ""


# Domaines JAMAIS citables comme source journalistique : marchands (fiches
# produit — un livre vendu chez 3 libraires est UNE œuvre, pas 3 sources),
# réseaux sociaux, plateformes d'avis. Le run du 15/07 a publié un article
# citant « Selon Amazon » / « Selon Fnac » / « Selon Payot » — trois fiches
# du même livre comptées comme trois sources distinctes.
_DOMAINES_NON_CITABLES_RE = re.compile(
    r"(?:^|\.)(?:"
    r"amazon\.[a-z.]+|fnac\.(?:com|ch|be)|payot\.ch|cultura\.com|decitre\.fr|"
    r"furet\.com|momox-shop\.fr|rakuten\.(?:com|fr)|cdiscount\.com|ebay\.[a-z.]+|"
    r"leboncoin\.fr|aliexpress\.[a-z.]+|temu\.com|etsy\.com|"
    r"babelio\.com|goodreads\.com|booknode\.com|senscritique\.com|"
    r"facebook\.com|instagram\.com|tiktok\.com|x\.com|twitter\.com|"
    r"pinterest\.[a-z.]+|linkedin\.com|reddit\.com|quora\.com|"
    r"tripadvisor\.[a-z.]+|booking\.com|airbnb\.[a-z.]+|"
    r"lisez\.com|editions-[a-z]+\.(?:fr|com)|hachette\.fr|placedeslibraires\.fr"
    r")$",
    re.IGNORECASE,
)


def _est_source_citables(url: str) -> bool:
    """True si le site est CONNU : primaire, secondaire ou `sources_connues`.

    22/12 : jusque-là tout site absent d'une liste noire passait. Une brève a
    été bâtie sur RT, et 706 sites inconnus ont été remis au rédacteur.

    21/12 : `_SOURCES_EXCLUES` (agrégateurs) ne servait qu'à un comptage ; une
    brève citait donc Google Actualités sous le nom « Aperçu », et une autre
    tenait ses deux sources d'un article du Monde et de son miroir RSS."""
    host = (urlparse(url).hostname or "").lower()
    if _DOMAINES_NON_CITABLES_RE.search(host) or _est_source_exclue(url):
        return False
    return (qualite_source(url) in ("primaire", "secondaire")
            or sources_connues.reconnu(url))


# ── Hiérarchie de qualité des sources (liste BLANCHE, pas noire) ─────────────
# primaire   : institutions, gouvernements, revues à comité de lecture —
#              elles PRODUISENT la donnée.
# secondaire : agences de presse et médias de référence — ils VÉRIFIENT.
# tertiaire  : tout le reste (vulgarisation, Wikipédia, blogs) — utilisable
#              en contexte, jamais comme preuve.
# interdite  : marchands/réseaux sociaux (voir _DOMAINES_NON_CITABLES_RE).
_DOMAINES_PRIMAIRES = (
    ".gouv.fr", ".gov", ".europa.eu", ".int", "elysee.fr",
    "assemblee-nationale.fr", "senat.fr", "vie-publique.fr",
    "insee.fr", "banque-france.fr", "has-sante.fr", "anses.fr", "ansm.sante.fr",
    "meteofrance.fr", "ined.fr", "cnrs.fr", "inserm.fr", "inrae.fr",
    "cea.fr", "ademe.fr", "pasteur.fr", "santepubliquefrance.fr",
    "nasa.gov", "esa.int", "cern.ch", "cnes.fr",
    "nature.com", "science.org", "thelancet.com", "nejm.org", "bmj.com",
    "ncbi.nlm.nih.gov", "pubmed.gov", "cell.com", "pnas.org",
    "courdecassation.fr", "conseil-etat.fr", "ccomptes.fr",
    "ird.fr",  # institut public de recherche ajouté le 28/07
    # ── Ajouts du 05/08, avec le sourcing par question ────────────────────
    # Ces domaines sont visés par les nouveaux axes de recherche (voir
    # `_AXES_RECHERCHE`). Sans les déclarer ici, un arrêt de la CJUE ou un
    # rapport de l'OCDE compterait « tertiaire » et ne vaudrait rien pour la
    # règle « ≥1 primaire OU ≥2 secondaires » — la recherche aurait ramené la
    # bonne source et le contrôle l'aurait ignorée.
    # (legifrance/eur-lex/curia/eurostat/drees/dares sont déjà couverts par
    #  les suffixes .gouv.fr, .europa.eu et .int ci-dessus.)
    "oecd.org", "ipcc.ch", "citepa.org", "efsa.europa.eu",
    "imf.org", "worldbank.org", "fao.org", "unesco.org", "ilo.org",
    "eurofound.europa.eu", "echr.coe.int", "coe.int",
    "defenseurdesdroits.fr", "cnil.fr", "arcom.fr", "autoritedelaconcurrence.fr",
    "igas.gouv.fr", "strategie.gouv.fr", "france-strategie.gouv.fr",
    "observatoire-des-inegalites.fr", "ofce.sciences-po.fr",
)
_DOMAINES_SECONDAIRES = (
    "afp.com", "reuters.com", "apnews.com",
    "lemonde.fr", "lefigaro.fr", "liberation.fr", "lesechos.fr",
    "leparisien.fr", "lepoint.fr", "lexpress.fr", "nouvelobs.com",
    "mediapart.fr", "la-croix.com", "ouest-france.fr", "sudouest.fr", "20minutes.fr",
    "francetvinfo.fr", "franceinfo.fr", "france24.com", "rfi.fr",
    "radiofrance.fr", "europe1.fr",
    "bbc.com", "theguardian.com", "nytimes.com", "washingtonpost.com",
    "letemps.ch", "rts.ch", "lesoir.be", "rtbf.be",
    "theconversation.com", "sciencesetavenir.fr", "pourlascience.fr",
    "numerama.com", "novethic.fr",
    "courrierinternational.com", "slate.fr",  # ajoutés le 28/07
    # Organismes de VÉRIFICATION (05/08) — ils ne sont pas « primaires » (ils
    # ne produisent pas le fait) mais ce sont eux qui établissent si une
    # affirmation publique est étayée. C'est la matière qui manquait le plus à
    # nos articles : sans eux, on rapporte une polémique sans jamais pouvoir
    # dire ce que les vérifications en disent.
    "factuel.afp.com", "newtral.es", "fullfact.org", "maldita.es",
    "correctiv.org", "faktencheck.afp.com", "snopes.com", "politifact.com",
)


def qualite_source(url: str) -> str:
    """Classe une URL : primaire / secondaire / tertiaire / interdite."""
    if not url:
        return "tertiaire"
    host = (urlparse(url).hostname or "").lower()
    if _DOMAINES_NON_CITABLES_RE.search(host):
        return "interdite"
    for d in _DOMAINES_PRIMAIRES:
        if sources_connues.sous_domaine(host, d):
            return "primaire"
    for d in _DOMAINES_SECONDAIRES:
        if host == d or host.endswith("." + d):
            return "secondaire"
    return "tertiaire"


def source_officielle(url: str) -> bool:
    """Document primaire, institution ou recherche : pas soumis à l'âge."""
    return qualite_source(url) == "primaire" or sources_connues.officiel_ou_recherche(url)


# ── Juge de pertinence documentaire ──────────────────────────────────────────
# Question FERMÉE et vérifiable : « ce document traite-t-il du sujet précis de
# l'article ? » — à ne pas confondre avec « ce sujet mérite-t-il un article ? »,
# jugement éditorial dont le backtest du 12/08 a rendu 50 %, soit le hasard.
#
# Petit modèle assumé : la réponse tient en un mot. Faire juger la pertinence
# par le modèle qui rédige coûterait le prix d'un article pour une question à
# trois issues.
JUGE_SOURCES_MODELE = (os.getenv("JUGE_SOURCES_MODELE", "")
                       or ("mistral-small-latest" if _MISTRAL
                           else "nvidia/nemotron-3.5-lightning-30b-a3b" if _NVIDIA
                           else "openai/gpt-oss-20b"))
# 29/11 — LE JUGE ÉTAIT MORT DEPUIS LA BASCULE NVIDIA, et en silence.
# Run 46237882481 : « [PERTINENCE] interrompu (APIStatusError) — tri par
# qualité seul » sur 36 sujets sur 36. La valeur par défaut était un nom de
# modèle GROQ (`openai/gpt-oss-20b`) envoyé à l'endpoint NVIDIA, qui ne le
# sert pas. Le garde-fou d'innocuité a fait son travail — il renonce dès la
# première erreur et laisse le tri par qualité — mais c'est précisément ce qui
# a rendu la panne invisible : le run réussit, le tri par pertinence n'a
# simplement jamais eu lieu.
# ⚠ Le modèle n'est PAS choisi de mémoire : `modeles_servis.yml` (GET /models,
# coût nul en tokens) a listé les 30 modèles réellement servis par NVIDIA le
# 29/11, et `nemotron-3.5-lightning-30b-a3b` en fait partie — modèle de chat
# rapide (3 B actifs), distinct du modèle de rédaction comme le garde-fou
# l'exige. C'est l'erreur du 17/08 sur `groq/compound` qu'on évite ici : ne
# jamais retenir un modèle sans vérifier ce que l'API sert.
# ⚠ Reste à vérifier au prochain run, sur la ligne `[PERTINENCE]` du journal :
# le juge RÉPOND-il ? Qu'il soit servi ne dit pas qu'il rend un verdict
# exploitable sur cette question. S'il échoue encore, les autres candidats
# mesurés sont `google/gemma-3-4b-it` et `nvidia/nemotron-3.5-bolt-e4b`.
# `llama-3.1-8b-instant` a été retiré par Groq le 17/08 en même temps que le
# modèle de rédaction : le juge est tombé sur NotFoundError aux 20 sujets du
# run de 18h58. `openai/gpt-oss-20b` est servi (vérifié sur GET /models) et
# convient : la tâche demande UN mot de réponse, pas de raisonnement long.
# Il reste distinct du modèle de rédaction, ce que le garde-fou exige.
# Nombre de sources examinées, dans l'ordre de qualité déjà établi. Les 45
# résultats bruts ne partent pas tous dans le prompt : juger la queue serait
# payer pour classer ce qui ne sera pas lu.
JUGE_SOURCES_MAX = int(os.getenv("JUGE_SOURCES_MAX", "10"))
# Plancher de sources PERTINENTES exigé avant de payer une génération. Aligné
# sur le plancher de PUBLICATION (charte règle 7 : 3 sources citées minimum) —
# ce n'est pas un seuil inventé, c'est le même nombre, appliqué en amont.
PERTINENCE_MIN_POUR_GENERER = 3
# 30/11 — CE NOMBRE EST DÉRIVÉ, PAS CHOISI : il doit valoir le plancher
# EFFECTIVEMENT appliqué au format qu'on est en train d'écrire — c'est-à-dire
# le plus haut des deux planchers que l'article doit franchir, pas le plus bas.
#
# ⚠ PIÈGE ÉVITÉ, et il faut le lire avant de « réaligner » quoi que ce soit.
# `SEUILS_FORMAT["breve"]["sources"]` vaut 2 depuis le 27/11, mais la grille
# vitrine — DERNIER filtre, sans relance — exige `MIN_SOURCES_BREVE = 3` URLs
# distinctes (showcase_quality, recalibré le 12/08 sur les 12 brèves
# réellement publiées). Caler cette porte sur 2 ne publierait donc PAS une
# brève de plus : elle paierait la génération, puis mourrait en
# `[REJET VITRINE] sourcing trop court`. Ce serait exactement « deux portes
# du même tunnel qui se contredisent », et c'est le second qui gagne.
#
# Le plancher effectif vaut donc 3 aujourd'hui, et cette porte ne change pas
# de comportement. Ce qui change : elle le LIT au lieu de le recopier. Le jour
# où la grille vitrine descend à 2 pour la brève, la porte suit toute seule.
def _plancher_sources_vitrine(article_type: str) -> int:
    """Plancher de sources CITÉES de la grille vitrine, ou 0 si illisible."""
    try:
        import showcase_quality as _sq
        return int(_sq.MIN_SOURCES_BREVE if article_type == "breve"
                   else _sq.MIN_SOURCES)
    except Exception:  # noqa: BLE001
        return 0


def _pertinence_min_pour_generer(article_type: str) -> int:
    """Plancher de sources pertinentes = plancher de sources CITÉES du format.

    Dérivé de `SEUILS_FORMAT` ET de la grille vitrine, jamais recopié : on
    exige le MAXIMUM des deux, puisque l'article doit franchir les deux. Ne
    jamais remplacer par un littéral — c'est le défaut recensé sept fois dans
    ce dépôt (un test qui gèle une VALEUR au lieu d'une PROPRIÉTÉ).
    """
    return max(_seuils(article_type)["sources"],
               _plancher_sources_vitrine(article_type))

_PROMPT_PERTINENCE = """Tu vérifies si un document peut servir de source à un article de presse.

On te donne le TITRE de l'article, puis un DOCUMENT (institution, titre, URL).

Question unique : ce document traite-t-il du sujet PRÉCIS de l'article, ou
seulement de son thème général ?

Réponds PERTINENTE si le document porte sur l'événement, l'étude, la décision
ou le chiffre précis annoncé par le titre de l'article.

Réponds GENERALE si le document ne traite que du thème large — une fiche
encyclopédique, une page « données » permanente, un portail de rubrique, un
dossier de fond — sans porter sur le fait précis de l'article.

Réponds HORS_SUJET si le document parle d'autre chose.

On te donne PLUSIEURS documents numérotés. Réponds une ligne par document, dans
l'ordre, au format exact « n: VERDICT » — rien d'autre, aucune explication.

Exemple pour trois documents :
1: PERTINENTE
2: GENERALE
3: HORS_SUJET"""


def juger_pertinence_sources(titre: str, sources: list) -> bool:
    """Annote `sources` d'un `_pertinence` et dit si le jugement a eu lieu.

    NE LÈVE JAMAIS et ne bloque jamais : sans clé, sans réseau, sur erreur API
    ou sur réponse inattendue, la fonction renonce et laisse les sources telles
    quelles — l'appelant retombe alors sur le tri par qualité seul. Perdre un
    article entier parce qu'un juge auxiliaire a échoué serait absurde : il
    améliore le classement, il n'est pas indispensable à la publication.

    ⚠ LEÇON DU 13/08, À NE PAS OUBLIER : ce repli n'a PAS protégé le pipeline.
    Le site d'appel passait `sujet.get("title")` alors que le paramètre de
    `generer_article` s'appelle `item` — un `NameError` levé en ÉVALUANT
    l'argument, donc avant même d'entrer ici. Deux runs morts sur le premier
    sujet, deux jours sans publication.

    Les quatre angles couverts par `test_pertinence_sources.py` (pas de clé,
    pas de réseau, erreur d'API, réponse inattendue) étaient les bons ; le
    cinquième — l'appel ne part jamais — ne pouvait par construction être vu
    par aucun d'eux. **Un garde-fou interne ne protège jamais son propre site
    d'appel.** Tester une fonction en isolation ne dit rien de son intégration :
    c'est `pyflakes` sur tout `scripts/`, ajouté en CI le 13/08, qui attrape
    cette classe d'erreur — en une seconde et sans quota.
    """
    if os.getenv("JUGE_SOURCES", "1") == "0" or not titre or not sources:
        return False
    if not GROQ_ALL_KEYS:
        return False
    # Les limites Groq (TPM comme TPD) sont PAR MODÈLE : voir `_TPM_PAR_MODELE`,
    # qui donne 12 000 tokens/min au 70b et 6 000 au 8b — deux compteurs
    # distincts. Le juge tourne donc sur un stock que le rédacteur n'utilise
    # pas, et son coût contre le budget de génération est nul.
    #
    # Cette propriété disparaît si le juge est pointé sur le modèle de
    # rédaction : il se met alors à consommer le quota qui bloque déjà les runs
    # (les 7 comptes étaient à 90-99 % du TPD le 12/08), et rien ne le
    # signalerait. On refuse plutôt que de le faire en silence.
    if JUGE_SOURCES_MODELE == GROQ_MODEL:
        print(f"     [PERTINENCE] juge désactivé : il utiliserait {GROQ_MODEL}, "
              f"le modèle de rédaction, et mangerait son quota. "
              f"Régler JUGE_SOURCES_MODELE sur un petit modèle distinct.")
        return False
    # UN SEUL APPEL POUR TOUTES LES SOURCES (17/08). La première version posait
    # une question par source — jusqu'à 10 appels par sujet, tous sur
    # `GROQ_ALL_KEYS[0]`, jamais sur la rotation. Compté sur un run à 20 sujets :
    #
    #   génération + vérification   ~72 appels, répartis sur 6 clés  → ~12/clé
    #   juge de pertinence         ~200 appels, TOUS sur la clé 1    → ~200
    #                                                                  ───────
    #   clé 1, par run                                                 ~212
    #
    # Le plafond gratuit est de 250 requêtes/jour et 30/minute : un run passait,
    # deux non — et il y en a deux ou trois de programmés. Le juge aurait donc
    # fait tomber le run sur un plafond de REQUÊTES au moment précis où le
    # passage à `groq/compound` supprime le plafond de TOKENS.
    #
    # Le groupage ramène ~200 appels à ~20 et supprime au passage la répétition
    # du prompt système dix fois par sujet. Le tour de clé suit le sujet, ce qui
    # répartit enfin la charge.
    try:
        _cle = GROQ_ALL_KEYS[abs(hash(titre)) % len(GROQ_ALL_KEYS)][0]
        client = _client(_cle)
    except Exception as e:  # noqa: BLE001
        print(f"     [PERTINENCE] juge indisponible ({type(e).__name__}) — tri par qualité seul")
        return False

    lot = list(sources[:JUGE_SOURCES_MAX])
    blocs = []
    for i, s in enumerate(lot, 1):
        url = s.get("url", "")
        blocs.append(
            f"--- DOCUMENT {i} ---\n"
            f"institution : {s.get('institution') or _media_name_from_url(url, '') or 'Source'}\n"
            f"titre du document : {s.get('titre') or s.get('title') or ''}\n"
            f"adresse : {urlparse(url).netloc}{urlparse(url).path}")
    try:
        r = client.chat.completions.create(
            model=JUGE_SOURCES_MODELE,
            messages=[{"role": "system", "content": _PROMPT_PERTINENCE},
                      {"role": "user",
                       "content": f"ARTICLE : {titre}\n\n" + "\n".join(blocs)}],
            temperature=0, max_tokens=12 * len(lot) + 20,
            **_extra_corps(JUGE_SOURCES_MODELE))
        reponse = (r.choices[0].message.content or "").strip().upper()
    except Exception as e:  # noqa: BLE001
        # On renonce sans insister : le juge n'est qu'un tri, il ne doit jamais
        # faire attendre un run.
        print(f"     [PERTINENCE] interrompu ({type(e).__name__}) — tri par qualité seul")
        return False

    # Lecture par NUMÉRO, jamais par position dans la réponse : un modèle qui
    # saute une ligne ou en ajoute une décalerait tous les verdicts suivants et
    # attribuerait à chaque source celui de sa voisine — silencieusement.
    juges = 0
    for ligne in reponse.splitlines():
        m = re.match(r"\s*(\d+)\s*[:.\)-]\s*(.+)", ligne)
        if not m:
            continue
        idx = int(m.group(1)) - 1
        if not 0 <= idx < len(lot):
            continue
        mot = m.group(2)
        if "HORS" in mot:
            lot[idx]["_pertinence"] = "hors_sujet"
        elif "GENERALE" in mot or "GÉNÉRALE" in mot:
            lot[idx]["_pertinence"] = "generale"
        elif "PERTINENTE" in mot:
            lot[idx]["_pertinence"] = "pertinente"
        else:
            continue  # réponse inattendue : on ne classe pas au hasard
        juges += 1
    if juges < len(lot):
        print(f"     [PERTINENCE] {juges}/{len(lot)} source(s) classée(s) — "
              f"les autres restent triées par qualité")
    return juges > 0


def bilan_qualite_sources(sources: list) -> dict:
    """Compte les sources par niveau de qualité (domaines distincts uniquement)."""
    domaines_vus = {"primaire": set(), "secondaire": set(), "tertiaire": set()}
    for s in sources or []:
        url = (s.get("url") if isinstance(s, dict) else str(s)) or ""
        q = qualite_source(url)
        if q == "interdite":
            continue
        host = (urlparse(url).hostname or "").lower().removeprefix("www.")
        if host:
            domaines_vus[q].add(host)
    return {k: len(v) for k, v in domaines_vus.items()}


# ══════════════════════════════════════════════════════════════════════════════
# SOURCING PAR QUESTION — et non plus par corroboration (05/08)
# ══════════════════════════════════════════════════════════════════════════════
# Constat comparatif du 05/08 (Nahil, sur un confrère 100 % IA) : à sujet égal,
# ils publient 21 sources dont des textes de droit primaire, deux arrêts de
# justice, des séries statistiques et deux organismes de vérification ; nous en
# publions 4, presque toujours des reprises de la même dépêche (médiane mesurée
# sur nos 149 articles).
#
# La cause n'était pas la qualité de la recherche mais sa QUESTION. Nos trois
# requêtes demandaient « qui d'autre parle de ce sujet ? » — une logique de
# corroboration, qui ne peut par construction ramener que des articles de
# presse. Une logique de recherche demande « quels documents établissent les
# faits de ce sujet ? », et va chercher le texte de loi, l'arrêt, la série
# statistique, le rapport d'audit, la vérification.
#
# C'est aussi la racine du déficit de matière qui nous a fait créer le format
# brève : ces documents étaient disponibles, on ne les cherchait pas.
#
# Chaque axe ne coûte AUCUN token Groq — seule l'injection dans le prompt est
# facturée, et elle reste bornée par BUDGET_MATIERE. Le coût d'un axe est une
# requête DDG (~1-2 s), payée une fois par sujet.
_AXES_UNIVERSELS = (
    # (nom, suffixe de requête) — joués sur TOUS les sujets.
    ("générique", ""),
    ("officiel/juridique",
     "site:legifrance.gouv.fr OR site:eur-lex.europa.eu OR site:curia.europa.eu "
     "OR site:conseil-etat.fr OR site:vie-publique.fr"),
    ("contrôle/audit",
     "rapport site:ccomptes.fr OR site:senat.fr OR site:assemblee-nationale.fr "
     "OR site:igas.gouv.fr OR site:defenseurdesdroits.fr"),
    ("vérification",
     "vérification site:factuel.afp.com OR site:lemonde.fr OR site:newtral.es "
     "OR site:fullfact.org"),
    # ── CONTRADICTION (15/08) ────────────────────────────────────────────────
    # Les quatre axes ci-dessus demandent tous QUI ÉTABLIT le fait. Aucun ne
    # demande QUI LE CONTESTE. Un article sourcé uniquement par ce qui va dans
    # son sens n'est pas neutre : il est unanime par construction, et son
    # unanimité est un artefact de la requête, pas un état du débat.
    #
    # C'est aussi la cause matérielle d'un défaut mesuré : « Débats et
    # nuances » doit contenir limites, incertitudes et désaccords. Quand la
    # recherche n'a rapporté aucun désaccord, la section se remplit de
    # généralités — « il est essentiel de renforcer la vigilance ». On ne
    # demandait simplement jamais au moteur de les trouver.
    #
    # Le vocabulaire est volontairement celui du DÉSACCORD ARGUMENTÉ (critiques,
    # limites, réserves, contestation) et non celui de la polémique : on cherche
    # l'objection étayée d'un chercheur, d'une ONG ou d'une autorité, pas la
    # réaction indignée. Coût : une requête DuckDuckGo, zéro token Groq.
    ("contradiction",
     "critiques OR limites OR réserves OR contestation OR \"remis en cause\""),
)

# Axes supplémentaires selon la rubrique — c'est ce qui distingue une recherche
# d'une requête générique : on ne cherche pas les mêmes documents pour un
# sujet santé et pour un sujet économique.
_AXES_PAR_CATEGORIE = {
    "sante": (
        ("santé officielle",
         "site:has-sante.fr OR site:ansm.sante.fr OR site:santepubliquefrance.fr "
         "OR site:who.int OR site:efsa.europa.eu"),
        ("littérature médicale",
         "étude site:pubmed.ncbi.nlm.nih.gov OR site:thelancet.com OR site:nejm.org "
         "OR site:inserm.fr"),
    ),
    "science": (
        ("publication scientifique",
         "site:nature.com OR site:science.org OR site:pnas.org OR site:cnrs.fr "
         "OR site:cea.fr"),
    ),
    "environnement": (
        ("environnement officiel",
         "site:ademe.fr OR site:citepa.org OR site:ipcc.ch OR site:meteofrance.fr "
         "OR site:eea.europa.eu OR site:anses.fr"),
    ),
    "economie": (
        ("statistiques économiques",
         "chiffres site:insee.fr OR site:banque-france.fr OR site:oecd.org "
         "OR site:ec.europa.eu OR site:dares.travail-emploi.gouv.fr"),
    ),
    "societe": (
        ("statistiques publiques",
         "chiffres site:insee.fr OR site:drees.solidarites-sante.gouv.fr "
         "OR site:ined.fr OR site:observatoire-des-inegalites.fr"),
    ),
    "tech": (
        ("régulation numérique",
         "site:cnil.fr OR site:arcom.fr OR site:autoritedelaconcurrence.fr "
         "OR site:digital-strategy.ec.europa.eu"),
    ),
}


def _empreinte_texte(txt: str) -> set:
    """5-grammes de mots, pour reconnaitre DEUX FOIS LE MEME TEXTE."""
    mots = re.findall(r"\w+", (txt or "").lower())
    return {" ".join(mots[i:i + 5]) for i in range(max(0, len(mots) - 4))}


def _texte_quasi_identique(a: str, b: str, seuil: float = 0.5) -> bool:
    """True si les deux textes sont la MEME depeche republiee.

    29/11 — distinction qui decide du sourcing. Jusqu'ici la recherche
    dedupliquait sur le TITRE normalise : « meme oeuvre sur plusieurs sites =
    UNE source ». Mais deux redactions qui couvrent le meme evenement ecrivent
    des titres tres proches et des TEXTES differents — c'est exactement la
    corroboration qu'on cherche, et elle etait jetee. Mesure du 28/11 :
    redondance de 0 % entre les 8 sources injectees dans 18 sujets sur 36, et
    23 generations sur 56 ne citant qu'une source, faute d'une deuxieme disant
    la meme chose. On compare donc les CORPS : une depeche AFP republiee telle
    quelle reste une seule source (elle ne corrobore rien), deux articles
    ecrits separement comptent pour deux."""
    ga, gb = _empreinte_texte(a), _empreinte_texte(b)
    if len(ga) < 10 or len(gb) < 10:
        return True   # trop court pour juger : on garde l'ancienne prudence
    return len(ga & gb) / len(ga | gb) >= seuil


def _mots_evenement(titre: str) -> set:
    """Mots porteurs d'un titre, pour reconnaitre DEUX TITRES DU MEME FAIT.

    Distinct de `_mots_distinctifs` (mots > 4 lettres tronques a 8), qui sert a
    ecarter deux depeches jumelles et se montre trop strict ici : « refoule » et
    « refoulee » ne s'y rejoignent pas, et « Rica » y est perdu (4 lettres). On
    prend donc les mots de 4 lettres et plus, tronques a 6 — assez pour absorber
    les accords, assez long pour ne pas confondre deux sujets."""
    t = _ancrage_norm(titre)
    return {m[:6] for m in re.findall(r"[a-z0-9]{4,}", t) if m not in _MOTS_VIDES}


def _requetes_recherche(query: str, categorie: str = "") -> list[tuple[str, str]]:
    """Construit les requêtes de recherche documentaire pour un sujet.

    Retourne une liste de (nom_axe, requête). 4 axes universels + 1 à 2 axes
    propres à la rubrique, soit 5 à 6 requêtes par sujet."""
    axes = list(_AXES_UNIVERSELS) + list(_AXES_PAR_CATEGORIE.get((categorie or "").lower(), ()))
    return [(nom, f"{query} {suffixe}".strip()) for nom, suffixe in axes]


def _recherche_actualites(ddgs, titre: str) -> list[dict]:
    """La presse du moment sur ce fait, au format des autres résultats.

    22/12 : sur la récession, la recherche de pages rendait RT et des sites
    personnels ; la recherche d'ACTUALITÉS du même outil rendait Midi Libre,
    France 24, RFI, franceinfo et Le Figaro. Une requête de plus par sujet."""
    return [{"href": r.get("url", ""), "title": r.get("title", ""), "body": r.get("body", "")}
            for r in ddgs.news(titre, region="fr-fr", max_results=20)]


def duckduckgo_search(query: str, max_results: int = 8, categorie: str = "") -> list[dict]:
    """Recherche DuckDuckGo via la librairie duckduckgo-search (endpoint API, pas scraping HTML)."""
    try:
        from ddgs import DDGS
    except ImportError:
        try:
            from duckduckgo_search import DDGS
        except ImportError:
            return []

    seen = set()
    seen_titles: dict[str, list[str]] = {}
    results = []
    _mots_sujet = _mots_evenement(query)

    def _titre_norm(t: str) -> str:
        import unicodedata
        t = unicodedata.normalize("NFD", t.lower())
        t = "".join(c for c in t if unicodedata.category(c) != "Mn")
        mots = re.findall(r"[a-z0-9]{3,}", t)
        return " ".join(sorted(mots)[:8])

    rendement_axes: list[str] = []
    _titre_seul = query.removesuffix(" " + categorie) if categorie else query

    def _resultats(ddgs, q):
        if q is None:
            yield from _recherche_actualites(ddgs, _titre_seul)
            return
        for r in ddgs.text(q, max_results=10, region="fr-fr"):
            yield r

    for nom_axe, q in [("actualités", None), *_requetes_recherche(query, categorie)]:
        avant = len(results)
        try:
            with DDGS() as ddgs:
                for r in _resultats(ddgs, q):
                    # Certains moteurs servis par `ddgs` rendent des liens sans
                    # « https:// » : 32 `MissingSchema` le 13/12, autant de
                    # documents trouvés puis jamais lus.
                    url = _url_normalisee(r.get("href", ""))
                    if not url or url in seen:
                        continue
                    if len(urlparse(url).path.rstrip("/")) <= 5:
                        continue
                    if not _est_source_citables(url):
                        continue
                    # Même DÉPÊCHE republiée = UNE source ; deux rédactions
                    # qui couvrent le même événement = DEUX sources. Le titre
                    # ne distingue pas les deux cas, le corps si (voir
                    # `_texte_quasi_identique`).
                    tn = _titre_norm(r.get("title", ""))
                    corps = r.get("body", "")
                    if tn and tn in seen_titles:
                        if any(_texte_quasi_identique(corps, c)
                               for c in seen_titles[tn]):
                            continue
                        seen_titles[tn].append(corps)
                    elif tn:
                        seen_titles[tn] = [corps]
                    seen.add(url)
                    results.append({
                        "title":   r.get("title", ""),
                        "url":     url,
                        "snippet": corps,
                        "_axe":    nom_axe,
                        # Parle-t-il de L'ÉVÉNEMENT du sujet, ou du thème en
                        # général ? Mesuré sur les mots porteurs du titre.
                        #
                        # SEUIL MESURE, pas devine (07/12). Le seuil etait a 3 et mettait la
                        # fenetre du juge a k=0 sur TOUS les sujets rejetes du run 47858002471.
                        # Mesure sur le corpus publie, ou les sources citees traitent par
                        # construction le meme fait que le titre : n=780 sources, 171 articles,
                        # recouvrement median = 2 mots porteurs.
                        #   >= 3 : reconnait 44,2 % des sources reelles, 40/171 articles
                        #          sans AUCUN candidat au meme evenement
                        #   >= 2 : reconnait 67,3 %, 11/171 sans candidat
                        # Le seuil etait donc AU-DESSUS de la mediane des vrais positifs : il
                        # eliminait la majorite de la couverture d'un evenement. On se place
                        # a la mediane mesuree.
                        #
                        # Ce n'est PAS un desserrage de garde-fou : ce drapeau ne sert qu'a
                        # ORDONNER la fenetre du juge (lignes ~9871, 10195) -- il n'accepte
                        # et ne rejette aucune source. Le juge de pertinence reste seul a
                        # trancher. test_fenetre_juge verrouille cette propriete.
                        "_meme_fait": len(_mots_evenement(r.get("title", ""))
                                          & _mots_sujet) >= 2,
                    })
        except Exception:
            pass
        rendement_axes.append(f"{nom_axe} +{len(results) - avant}")

    # Rendement PAR AXE : sans ça, on ne saura pas lesquels rapportent
    # réellement des documents et lesquels sont du temps perdu — c'est la
    # mesure qui permettra d'élaguer ou d'étendre `_AXES_PAR_CATEGORIE` sur
    # des chiffres relevés plutôt que devinés.
    _q = Counter(qualite_source(r["url"]) for r in results)
    print(f"     [SOURCING] {len(results)} sources — "
          f"{_q.get('primaire', 0)} primaire(s), {_q.get('secondaire', 0)} secondaire(s), "
          f"{_q.get('tertiaire', 0)} tertiaire(s)  |  " + " · ".join(rendement_axes))

    # ── SIGNAL D'ÉPUISEMENT DE LA RECHERCHE — 19/08 ─────────────────────────
    # Quand l'axe générique rapporte et que TOUS les axes documentaires
    # rendent zéro, ce n'est pas que les documents n'existent pas : c'est que
    # le moteur ne répond plus. Mesuré ce jour-là — même code, même journée,
    # quatre runs enchaînés :
    #
    #   10h49   générique +16 · officiel +16 · contrôle/audit +16 · vérif +11
    #   18h52   générique +11 · officiel  +0 · contrôle/audit  +0 · vérif  +0
    #
    # Conséquence directe : 20-27 sources au lieu de 100, 0 primaire au lieu
    # de 60, et six sujets rejetés sur « ≥1 primaire OU ≥2 secondaires » —
    # un rejet de SOURCING lu comme un rejet ÉDITORIAL.
    #
    # C'est le renversement à retenir depuis le passage à Mistral : le jeton
    # n'est plus la ressource rare, la RECHERCHE l'est. Ce message ne décide
    # rien, il empêche seulement une mauvaise attribution — la même erreur qui
    # a coûté trois semaines sur la brièveté des articles.
    _axes_docs = [a for a in rendement_axes if not a.startswith(("générique", "actualités"))]
    if _axes_docs and all(a.endswith("+0") for a in _axes_docs):
        print("     [SOURCING] ⚠ TOUS les axes documentaires rendent 0 — moteur de "
              "recherche probablement limité (runs trop rapprochés). Un rejet de "
              "qualité de sources qui suit N'EST PAS un verdict éditorial.")

    # BUG CORRIGÉ (30/07), toujours valable : ne JAMAIS interrompre la boucle
    # sur `len(results) >= max_results`. Les axes documentaires (juridique,
    # audit, vérification, rubrique) passent APRÈS l'axe générique — s'arrêter
    # au plafond revient à ne jamais les exécuter, ce qui était exactement le
    # cas avant le 30/07 : le pipeline exigeait une source primaire tout en
    # sautant la seule requête conçue pour en trouver une.
    # On coupe donc UNIQUEMENT à la fin, après avoir joué tous les axes, et le
    # tri par qualité (primaire d'abord) est fait par l'appelant.
    #
    # ── MAIS COUPER PAR ORDRE D'ARRIVÉE REPRODUISAIT LE MÊME BUG (15/08) ─────
    # `results[:max_results]` tronque dans l'ordre où les axes ont été joués.
    # L'axe générique passe en premier et rapporte le plus, si bien que les
    # DERNIERS axes se faisaient couper les premiers — exactement le défaut du
    # 30/07, déplacé de la boucle vers la troncature. L'ajout d'un cinquième
    # axe (« contradiction », 15/08), placé en fin de liste, l'aurait rendu
    # inopérant sans qu'aucun message ne le signale.
    #
    # On sert donc les axes À TOUR DE RÔLE : chacun place son meilleur
    # résultat, puis son deuxième, et ainsi de suite jusqu'au plafond. L'ordre
    # interne à chaque axe est préservé, aucun axe ne peut être vidé par un
    # autre, et un axe peu productif ne bloque personne — sa file s'épuise et
    # les autres continuent.
    if len(results) <= max_results:
        return results
    files: dict[str, list] = {}
    for r in results:
        files.setdefault(r.get("_axe", "?"), []).append(r)
    equitable, i = [], 0
    while len(equitable) < max_results and any(len(f) > i for f in files.values()):
        for f in files.values():
            if i < len(f):
                equitable.append(f[i])
                if len(equitable) >= max_results:
                    break
        i += 1
    return equitable


# ── DOCUMENTS EUROPÉENS PAR CELLAR — 14/12 ───────────────────────────────────
# Les pages officielles de l'UE ne se lisent pas depuis le runner (14/12 :
# EUR-Lex et Parlement servent un défi JavaScript, le Conseil est derrière
# Cloudflare). CELLAR, le dépôt de l'Office des publications, est l'accès prévu
# pour les machines. Sonde du 14/12 (`sonde_cellar.py`, sur le runner) : la
# recherche répond en 28 à 55 s, et 6 textes sur 8 trouvés se lisent en entier
# (arrêts de la Cour, règlements, avis du JO).
#
# Bornes, toutes délibérées :
# - CANDIDATS, pas retenus : mêmes filtres que la recherche DuckDuckGo (juge de
#   pertinence, qualité, `BUDGET_MATIERE`). Le titre « tabac » ramène aussi une
#   « Déclaration de l'Andorre sur le tabac » : c'est au juge de l'écarter ;
# - sujets EUROPÉENS seulement (`_SUJET_UE_RE`) : une requête coûte ~30 s, en
#   faire 36 allongerait chaque run de vingt minutes pour rien ;
# - UNE requête par sujet, score = nombre de mots du titre présents dans le
#   titre du document, au moins 2 : un ET strict sur trois mots ne trouvait rien
#   (verbes du titre de presse absents du titre juridique) ;
# - limite connue : un texte adopté vendredi n'est au JO que des semaines plus
#   tard (directive tabac du 11/12 : absente le 14/12). Ce chemin trouve le
#   droit EN VIGUEUR et la jurisprudence, pas l'annonce du jour ;
# - jamais d'exception, `CELLAR_RECHERCHE=0` l'éteint.
_SUJET_UE_RE = re.compile(
    r"\b(?:UE|Union européenne|européen(?:ne)?s?|Bruxelles|Commission européenne|"
    r"Parlement européen|eurodéputés?|Conseil de l'UE|CJUE|Cour de justice de l'Union|"
    r"Vingt-Sept|des 27|directive|règlement européen)\b", re.I)
_MOTS_UE_GENERIQUES = {
    "union", "europeenne", "europeen", "europeens", "europeennes", "bruxelles",
    "commission", "parlement", "conseil", "directive", "reglement", "eurodepute",
    "eurodeputes", "vingt", "sept", "nouvelle", "nouvelles", "nouveau", "nouveaux",
    # Verbes de titre de presse : absents des titres juridiques, ils ne font
    # que diluer le score.
    "adopte", "adoptent", "annonce", "releve", "instaure", "lance", "publie",
    "presente", "propose", "approuve", "valide", "devoile", "veulent", "pourrait",
}
CELLAR_SPARQL = "https://publications.europa.eu/webapi/rdf/sparql"


def _mots_requete_ue(titre: str, n: int = 6) -> list[str]:
    """Mots du titre, ACCENTS CONSERVÉS (le titre juridique en porte), sans
    mots vides ni termes génériques européens, dans l'ordre du titre."""
    out = []
    for m in re.findall(r"[^\W\d_]{5,}", (titre or "").lower()):
        cle = _ancrage_norm(m)
        if cle in _MOTS_VIDES or cle in _MOTS_UE_GENERIQUES or m in out:
            continue
        out.append(m)
    return out[:n]


def _requete_cellar(mots: list[str], depuis: str, limite: int = 6) -> str:
    score = " + ".join(f'IF(CONTAINS(?t, "{m.replace(chr(34), "")}"), 1, 0)' for m in mots)
    # Au moins deux mots communs dès que le titre en offre assez ; un seul quand
    # il n'en reste que deux ou trois (« règlement sur les emballages »).
    seuil = 2 if len(mots) >= 4 else 1
    return f"""PREFIX cdm: <http://publications.europa.eu/ontology/cdm#>
PREFIX xsd: <http://www.w3.org/2001/XMLSchema#>
SELECT DISTINCT ?celex ?titre ?date ?score WHERE {{
  ?work cdm:resource_legal_id_celex ?celex ;
        cdm:work_date_document ?date .
  FILTER(?date >= "{depuis}"^^xsd:date)
  ?expr cdm:expression_belongs_to_work ?work ;
        cdm:expression_uses_language <http://publications.europa.eu/resource/authority/language/FRA> ;
        cdm:expression_title ?titre .
  BIND(LCASE(STR(?titre)) AS ?t)
  BIND(({score}) AS ?score)
  FILTER(?score >= {seuil})
}} ORDER BY DESC(?score) DESC(?date) LIMIT {limite}"""


def chercher_documents_ue(titre: str, texte: str = "", limite: int = 4) -> list[dict]:
    """Textes européens (droit, arrêts, avis du JO) dont le titre recoupe celui
    du sujet. Liste vide si le sujet n'est pas européen, si la recherche est
    éteinte ou en cas d'erreur — jamais d'exception."""
    if os.getenv("CELLAR_RECHERCHE", "1") == "0":
        return []
    if not _SUJET_UE_RE.search(f"{titre} {(texte or '')[:600]}"):
        return []
    mots = _mots_requete_ue(titre)
    if not mots:
        return []
    depuis = (datetime.now() - timedelta(days=550)).strftime("%Y-%m-%d")
    t0 = time.time()
    try:
        r = requests.get(CELLAR_SPARQL, timeout=60, headers=HEADERS, params={
            "query": _requete_cellar(mots, depuis, limite),
            "format": "application/sparql-results+json"})
        if r.status_code != 200:
            print(f"     [CELLAR] http_{r.status_code} en {time.time() - t0:.0f} s — {mots}")
            return []
        lignes = r.json().get("results", {}).get("bindings", [])
    except Exception as e:  # noqa: BLE001
        print(f"     [CELLAR] {type(e).__name__} en {time.time() - t0:.0f} s — {mots}")
        return []
    out = []
    for l in lignes:
        celex = (l.get("celex") or {}).get("value", "")
        if not celex or not re.fullmatch(r"[0-9A-Z()_.-]+", celex):
            continue
        out.append({
            "title": (l.get("titre") or {}).get("value", "").replace("#", " — ")[:300],
            "url": f"https://eur-lex.europa.eu/legal-content/FR/TXT/?uri=CELEX:{celex}",
            "snippet": "",
            "institution": "EUR-Lex",
            "_axe": "documents UE (CELLAR)",
            "_meme_fait": False,
        })
    print(f"     [CELLAR] {len(out)} texte(s) européen(s) en {time.time() - t0:.0f} s — "
          f"mots {mots}" + "".join(f"\n        · {d['title'][:110]}" for d in out))
    return out


def pubmed_search(query_en: str, max_results: int = 4, min_year: int = 2022) -> list[dict]:
    """Recherche PubMed — uniquement articles récents (>= min_year), URLs garanties réelles."""
    try:
        r = requests.get(
            "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi",
            params={"db": "pubmed", "term": query_en, "retmax": max_results + 4,
                    "retmode": "json", "sort": "relevance",
                    "datetype": "pdat", "mindate": str(min_year), "maxdate": "3000"},
            headers=HEADERS, timeout=10
        )
        ids = r.json()["esearchresult"]["idlist"]
        results = []
        for pmid in ids:
            if len(results) >= max_results:
                break
            s = requests.get(
                "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi",
                params={"db": "pubmed", "id": pmid, "retmode": "json"},
                headers=HEADERS, timeout=10
            )
            d = s.json()["result"].get(pmid, {})
            title = d.get("title", "")
            year = int(d.get("pubdate", "0")[:4] or 0)
            if title and year >= min_year:
                results.append({
                    "title":   title[:100],
                    "url":     f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
                    "snippet": f"{d.get('fulljournalname','')} ({year})",
                })
            time.sleep(0.35)
        return results
    except Exception:
        return []


def fetch_rss(source: dict) -> list[dict]:
    """Parse un flux RSS et retourne les items avec leur contenu texte."""
    try:
        # Chaque serveur a ses manies : inserm.fr renvoie 415 sans Accept
        # explicite, theconversation.com renvoie 406 si l'Accept ne lui plaît
        # pas, d'autres WAF filtrent sur le User-Agent. Échelle d'essais du
        # plus spécifique au plus permissif.
        accept_rss = ("application/rss+xml, application/atom+xml, "
                      "application/xml;q=0.9, text/xml;q=0.8, */*;q=0.5")
        tentatives = [
            {**HEADERS, "Accept": accept_rss},
            {**HEADERS, "Accept": "*/*"},
            {"User-Agent": "FactuelBot/1.0 (+https://lesfaits.info) RSS reader",
             "Accept": accept_rss},
        ]
        r = None
        derniere = None
        for hdrs in tentatives:
            try:
                r = requests.get(source["url"], headers=hdrs, timeout=12)
                r.raise_for_status()
                break
            except requests.HTTPError as e:
                derniere = e
                r = None
        if r is None:
            raise derniere

        try:
            root = ET.fromstring(r.content)
        except ET.ParseError:
            # Flux mal formé (entité invalide, caractère de contrôle, HTML
            # d'erreur mélangé au XML — cas ANSES) : reparse en mode récupération.
            from lxml import etree as _lxml_etree
            root = _lxml_etree.fromstring(
                r.content, parser=_lxml_etree.XMLParser(recover=True, encoding=r.encoding or "utf-8"))
            if root is None:
                raise ValueError("flux irrécupérable même en mode recover")

        # Namespaces courants
        ns = {
            "content": "http://purl.org/rss/1.0/modules/content/",
            "dc":      "http://purl.org/dc/elements/1.1/",
        }

        # RSS utilise <item>, Atom utilise <entry> — et Atom met tout dans un
        # namespace, donc root.iter("item") ne trouvait RIEN sur un flux Atom.
        # Aucune erreur n'était levée : la source renvoyait simplement 0 article
        # en silence, en paraissant fonctionner dans les logs. C'était le cas de
        # The Conversation France (articles.atom), muette depuis son ajout
        # (constat 28/07). On repère les entrées par leur nom de balise LOCAL,
        # namespace ignoré.
        def _local(tag) -> str:
            return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""

        def _texte(el, *noms) -> str:
            """findtext insensible au namespace, sur plusieurs noms possibles."""
            for enfant in el:
                if _local(enfant.tag) in noms:
                    if enfant.text and enfant.text.strip():
                        return enfant.text.strip()
                    # Atom : <link href="…"/> porte l'URL en attribut
                    href = enfant.get("href")
                    if href:
                        return href.strip()
            return ""

        entrees = [e for e in root.iter() if _local(e.tag) in ("item", "entry")]

        items = []
        for item in entrees:
            title = _texte(item, "title")
            # Atom : `<id>` est souvent un identifiant opaque
            # (« tag:theconversation.com,2011:article/… »), pas une adresse. Le
            # lire en premier faisait de The Conversation une source illisible
            # (13/12 : InvalidSchema). On prend le lien, et `<id>` seulement
            # s'il est lui-même une adresse web.
            link = _texte(item, "link")
            if not link:
                _id = _texte(item, "id")
                link = _id if _id.lower().startswith(("http://", "https://")) else ""
            # RSS : description / content:encoded — Atom : summary / content
            desc  = _texte(item, "description", "summary", "content", "encoded")
            # Contenu complet si disponible (content:encoded, namespacé)
            full  = item.find("content:encoded", ns)
            content_raw = full.text if full is not None and full.text else desc

            # Nettoyer le HTML dans le contenu
            if content_raw:
                soup = BeautifulSoup(content_raw, "html.parser")
                content_clean = soup.get_text(separator=" ", strip=True)
            else:
                content_clean = ""

            pub_date = _texte(item, "pubDate", "published", "updated") or datetime.now().isoformat()

            if not title or not link:
                continue

            # Droits voisins : pour la presse protégée, on se limite à un court
            # extrait (titre + début de description), jamais le texte intégral
            # même s'il figure dans le flux (content:encoded).
            max_len = 1200 if _est_presse_protegee(link) else 6000
            items.append({
                "id":          hashlib.md5(link.encode()).hexdigest()[:14],
                "title":       title,
                "url":         link,
                "content":     (title + " " + content_clean)[:max_len],
                "source_name": source["name"],
                "date":        pub_date,
            })

        # Plafond par flux : 8 → 20 (28/07). À 8, le gisement était borné à
        # ~230 articles/run AVANT tout filtre, alors que Le Monde publie à lui
        # seul plusieurs dizaines d'articles par jour et par rubrique. Ce
        # plafond ne coûte rien en quota Groq : il n'élargit que le vivier où
        # `selectionner_meilleurs` puise ses nb_max sujets — plus de choix à
        # score égal, donc de meilleurs candidats, pas davantage de générations.
        return items[:MAX_ITEMS_PAR_FLUX]

    except Exception as e:
        print(f"  [RSS ERREUR] {source['name']} : {e}")
        return []


# ══════════════════════════════════════════════════════════════════════════════
# FILTRE ÉDITORIAL v2 — Barème par score
# ══════════════════════════════════════════════════════════════════════════════

# TEST 26-28/07 (Nahil, 2 jours) : guerre/faits-divers/politique retirés du
# rejet immédiat pour voir si le prompt strict (charte règles 1-15 +
# garde-fous) suffit à les traiter avec neutralité factuelle sans prendre
# parti, plutôt que de les exclure a priori. La vérification LLM
# (sujet_sensible : mineur impliqué, affaire judiciaire en cours,
# diffamation) continue de s'appliquer indépendamment et rejette toujours
# ce qui l'exige — ce test ne touche qu'au filtre de sujet, pas aux
# garde-fous de sécurité légale. Si le test n'est pas concluant, remettre
# ces mots-clés dans BLACKLIST ci-dessous.
# TEST CLOS (31/07) — NON CONCLUANT, mots-clés réintégrés ci-dessous.
# Mesure sur le run du 31/07 matin : 3 sujets sur 14 tentés (21 %) ont été
# générés en entier — ~17 k tokens chacun — puis rejetés « sujet sensible »
# par la vérification LLM (mineurs, migrants victimes de sévices,
# personnalités politiques). Le prompt strict ne suffit donc PAS à les
# traiter : ils passent la collecte, consomment le quota, et meurent à la
# dernière étape. Les rejeter à la collecte rend ce budget aux sujets
# publiables. Ne pas les retirer à nouveau sans mesurer le taux de rejet
# « sujet sensible » en aval.

BLACKLIST = [
    # ── Sujets sensibles — affinés le 31/07 ────────────────────────────────
    # Le critère de `sujet_sensible` (verification.py) n'est PAS le thème mais
    # la MISE EN CAUSE DE PERSONNES : mineur impliqué, affaire pénale en cours
    # visant des personnes, critique nominale. Bloquer « guerre » ou « parti
    # politique » ratait donc la cible : ça éliminait « guerre commerciale »,
    # « guerre des prix » et l'analyse institutionnelle d'un conflit — des
    # sujets sans aucune personne mise en cause — tout en laissant passer des
    # récits de victimes qui ne contiennent pas ces mots.
    # On bloque désormais le VOCABULAIRE DE VICTIMES ET DE PROCÉDURE PÉNALE,
    # qui est ce que la vérification refuse réellement en aval. Le géopolitique
    # et l'institutionnel sans personnes nommées repassent.
    "fait divers", "meurtre", "assassinat", "accident mortel",
    "attentat", "terrorisme",
    # Victimes (le motif n°1 des rejets mesurés le 31/07)
    "victimes civiles", "sévices", "torture", "massacre", "charnier",
    "viol ", "agression sexuelle", "pédocriminal", "maltraitance",
    "bombardement", "frappe meurtrière", "otage",
    # Procédure pénale visant des personnes
    "mis en examen", "garde à vue", "mise en examen", "inculpé",
    "procès de", "condamné à de la prison",
    # People / opinion
    "célébrité", "scandale people", "vie privée",
    "horoscope", "téléréalité",
    # Contenu commercial / publicitaire
    "prime day", "black friday", "soldes", "promo ", "promotion ",
    "bon plan", "meilleur prix", "moins cher", "réduction ",
    "robot piscine", "spa gonflable", "aspirateur robot",
    "offre limitée", "code promo", "achat conseillé",
    # Spam / hors-sujet éditorial
    "hostinger", "holafly", "esim illimitée",
    "votre pelouse", "jardin connecté",
    # Formats chroniques / lifestyle sans valeur informationnelle
    "de la semaine", "photo de la semaine", "plante de la semaine",
    "recette de", "le guide pour", "nos conseils pour",
    "top 10", "top 5", "sélection ", "notre sélection",
    "le goût musical", "les carnets de",
]

# Partie de BLACKLIST qui vise une FORME (promotion, rubrique), pas un sujet
# sensible. Levée quand plusieurs rédactions couvrent le fait (22/12).
_BLACKLIST_FORME = frozenset({
    "prime day", "black friday", "soldes", "promo ", "promotion ",
    "moins cher", "réduction ", "de la semaine", "sélection ",
})

# Patterns de titres à faible valeur éditoriale (malus fort)
_TITRE_MALUS = [
    "guide ", "comment ", "pourquoi ", "où ", "quand ",
    "nos astuces", "tout savoir", "on vous explique",
]

# ── Communication de marque déguisée en actualité ────────────────────────────
# Constat 30/07 (Nahil) : « Amazon Prime Video organise Obsessed Fest pour les
# fans de comédies romantiques » figurait parmi les 78 candidats d'un run. Ce
# n'est pas de l'information, c'est un communiqué de presse — mais il ne
# déclenchait RIEN : pas de prix (donc `_COMMERCE_RE` muet), pas de vocabulaire
# sportif, un contenu long et frais d'une source « média reconnu », donc même
# un bonus de densité. Le barème ne savait pas distinguer « une entreprise fait
# quelque chose d'intéressant » de « une entreprise fait sa promotion ».
#
# Le motif exige DEUX éléments : une marque/plateforme ET un verbe de
# communication. La marque seule ne suffit jamais — « Netflix perd 2 millions
# d'abonnés » ou « Amazon condamné par la Commission européenne » sont de
# vraies actualités et doivent passer.
_MARQUES_PROMO = (
    r"amazon|prime video|netflix|disney\+?|apple tv|canal\+?|paramount\+?"
    # « meta » est volontairement ABSENT : le mot matche la balise <meta> et
    # s'emploie couramment hors marque. On vise les plateformes par leur nom
    # de produit, jamais par un mot ambigu.
    r"|spotify|deezer|tiktok|snapchat|instagram|facebook|whatsapp|youtube|twitch"
    r"|ubisoft|nintendo|playstation|xbox|steam"
)
# « annonce » et « propose » ont été TESTÉS puis retirés : ce sont les verbes
# neutres de l'actualité d'entreprise (« TikTok annonce lutter contre l'AI
# slop » est un vrai sujet), et ils faisaient le seul faux positif mesuré sur
# les 154 articles publiés. On ne garde que les verbes d'événementiel.
_PROMO_VERBES = (
    # « célèbre » retiré : c'est aussi un adjectif très courant (« un célèbre
    # mathématicien »), il produisait un faux positif sur un article publié.
    r"organise|dévoile|inaugure"
    r"|met en ligne|donne rendez-vous|s'associe"
)
_PR_MARQUE_RE = re.compile(
    rf"\b(?:{_MARQUES_PROMO})\b.{{0,60}}\b(?:{_PROMO_VERBES})\b"
    rf"|\b(?:{_PROMO_VERBES})\b.{{0,60}}\b(?:{_MARQUES_PROMO})\b"
    # « pour les fans de… », « à ne pas manquer » : adresse au public-cible,
    # marqueur de communication et jamais de compte rendu factuel.
    rf"|pour les fans de|à ne pas manquer|disponible dès maintenant"
    rf"|nouvelle saison de|bande[- ]annonce",
    re.IGNORECASE,
)

# ── Divertissement / culture-spectacle : malus, pas rejet ────────────────────
# Une sortie de série ou un casting n'est pas illégitime en soi, mais ce n'est
# pas ce que Les Faits cherche à traiter. On rétrograde plutôt que d'exclure :
# un festival peut avoir une portée réelle (financement public, polémique).
_DIVERTISSEMENT_RE = re.compile(
    # ⚠ « épisode » NU a été retiré le 19/08 : en français il désigne aussi un
    # épisode épidémique, caniculaire ou pluvieux. Mesuré sur les 153 articles
    # publiés — son unique déclenchement était « Hantavirus : l'OMS déclare la
    # fin de l'épisode lié au navire de croisière », qui écopait de −30. Le
    # malus frappait donc exactement les sujets d'intérêt public que le barème
    # doit faire remonter. `épisode \d` garde le sens sériel voulu.
    r"\b(?:s[ée]rie|saison \d|[ée]pisode \d|casting|acteur|actrice|r[ée]alisateur"
    r"|box[- ]office|blockbuster|spin[- ]off|reboot|tr[ai]iler"
    r"|album|clip|tourn[ée]e|concert|festival|jeu vid[ée]o|streaming"
    # ── 19/08 : le cinéma et le matériel de jeu manquaient ──────────────────
    # Constat de Nahil sur le run 241 : « Dune 3 : voici ce que vous allez
    # rater » et « Votre setup mérite mieux : ce casque gaming » sortaient à
    # 50-60 points, à égalité avec le piratage du fisc (678 000 contribuables).
    # Le motif ne connaissait que la série télé et le « jeu vidéo » écrit en
    # toutes lettres — ni « film », ni « cinéma », ni « gaming ».
    # Mesuré AVANT ajout sur les 153 articles publiés : 2 déclenchements
    # (1 %), et ce sont précisément les deux qu'on veut rétrograder —
    # « Obsessed Fest » d'Amazon Prime Video (l'article qui a motivé
    # `_PR_MARQUE_RE`) et l'adaptation de L'Odyssée par Nolan.
    # Reste une RÉTROGRADATION, jamais un rejet : un film peut avoir une
    # portée réelle, et le bonus d'enjeu public la lui rend.
    r"|film|cin[ée]ma|long[- ]m[ée]trage|bande[- ]annonce|gaming|console"
    # ⚠ 19/08 : `)\b` manquait TOUS les pluriels — « séries », « films »,
    # « concerts » ne déclenchaient rien. Même classe que le bug singulier/
    # pluriel du filtre anti-doublon (26/07), et la même leçon : ne jamais
    # s'en remettre à une correspondance de mot strict en français.
    r"|manga|s[ée]rie t[ée]l[ée]|plateforme de streaming)s?\b",
    re.IGNORECASE,
)

# Titre qui interpelle le lecteur au lieu de rapporter un fait. N'a de valeur
# de signal QUE combiné à l'absence d'enjeu public — voir le commentaire au
# point d'application dans `score_editorial`.
_ADRESSE_LECTEUR_RE = re.compile(
    r"\b(?:votre|vos|vous)\b|\bje\b|\bn'importe qui\b", re.IGNORECASE)


# ── Enjeu public : le signal POSITIF qui manquait au barème ──────────────────
# Le barème ne récompensait que des propriétés de forme (source connue,
# longueur, fraîcheur, chiffres). Rien ne mesurait ce qui rend un sujet
# intéressant : une décision, une mesure, une donnée qui engage des gens.
# Ce bonus est ce qui doit faire remonter un rapport de la Cour des comptes
# au-dessus d'un communiqué de plateforme de streaming.
_ENJEU_PUBLIC_RE = re.compile(
    r"\b(?:d[ée]cret|loi|r[ée]forme|r[ée]glementation|directive|jugement"
    r"|condamn[ée]|amende|enqu[êe]te|rapport|audit|plainte|proc[èe]s"
    r"|budget|financement|subvention|imp[ôo]t|taxe|cotisation|retraite"
    r"|h[ôo]pital|[ée]cole|logement|transport|[ée]nergie|climat|pollution"
    r"|[ée]missions|biodiversit[ée]|s[ée]cheresse|canicule"
    r"|essai clinique|vaccin|[ée]pid[ée]mie|mortalit[ée]|pr[ée]valence"
    r"|ch[ôo]mage|salaire|pouvoir d'achat|in[ée]galit[ée]s|pauvret[ée]"
    # ── 19/08 : tout le champ cyber/données personnelles manquait ───────────
    # « Piratage du fisc : 678 000 contribuables » ne déclenchait AUCUN
    # marqueur d'enjeu public — ni dans le titre, ni dans le corps. Une
    # atteinte aux données de centaines de milliers de personnes est
    # pourtant exactement ce que ce bonus est censé faire remonter.
    # Mesuré AVANT ajout sur les 153 articles publiés : 1 déclenchement (1 %).
    r"|piratage|pirat[ée]|cyberattaque|cyber[- ]?s[ée]curit[ée]"
    r"|donn[ée]es personnelles|fuite de donn[ée]es|violation de donn[ée]es"
    # ⚠ 19/08 : sans `s?`, « site des impôts » ne déclenchait RIEN — c'est
    # littéralement pourquoi « Piratage du fisc : 678 000 contribuables » est
    # sorti à 52 points. Onze mots du barème mesurés, onze pluriels manqués.
    r"|ran[çc]ongiciel|ransomware|rgpd"
    # ── 21/08 : la procédure JUDICIAIRE manquait, seul son résultat comptait ─
    # `enquête`, `procès`, `jugement`, `condamné` étaient là ; `arrestation`,
    # `mandat d'arrêt`, `parquet`, `extradition` non. Un fait judiciaire ne
    # déclenchait donc le bonus qu'une fois jugé — jamais au moment où il est
    # une actualité. « Nord Stream : arrestation d'un ex-commandant ukrainien
    # soupçonné d'avoir saboté le gazoduc » sortait à 15 points, sous le seuil
    # de sélection (20), sans aucun marqueur d'enjeu public.
    # Ajoutées avec les infrastructures critiques, cibles des mêmes affaires.
    # Mesuré AVANT ajout, comme l'exige la règle du projet : 0 déclenchement
    # sur les 153 articles publiés (0 %, très en dessous du plafond de ~10 %
    # au-delà duquel un motif est jugé trop large) et 24 titres sur les 3 157
    # du vivier `veille.json` (0,8 %) — dont l'enquête du parquet de Paris sur
    # l'ingérence russe visant Édouard Philippe et Gabriel Attal, et celle sur
    # le piratage du fisc. Aucun de ces termes n'entre en collision avec la
    # BLACKLIST : les affaires mettant en cause des personnes (Crépol) restent
    # rejetées en amont, le bonus ne peut pas les repêcher.
    r"|arrestation|mandat d'arr[êe]t|parquet|extradition"
    r"|sabotage|sabot[ée]|infrastructure critique|gazoduc|c[âa]ble sous-marin"
    r")s?\b",
    re.IGNORECASE,
)

# Contenu commercial déguisé en article : prix précis + enseigne de vente
_COMMERCE_RE = re.compile(
    # ATTENTION : toujours accepter les DEUX écritures de la devise, « € » et
    # le mot « euros ». Écrire seulement « € » a laissé passer l'article même
    # qui a motivé cette règle — « Lidl : 5 appareils de cuisine à moins de 10
    # euros » (26/07) — alors que la variante « à moins de 10 € » était bien
    # rejetée. Les motifs « perd/chute de X euros » plus bas, écrits ensuite,
    # géraient déjà le mot ; l'incohérence a survécu à l'élargissement du 26/07.
    #
    # ── 11/08 : le « € » était accepté MAIS INERTE ──────────────────────────
    # `(?:€|euros?)\b` : après « euros » le « s » crée une frontière de mot,
    # mais « € » est non-alphanumérique et ce qui le suit l'est rarement
    # (virgule, espace, fin de titre) — donc `\b` échouait et TOUT prix écrit
    # avec le symbole passait au travers. Mesuré le 11/08 : « À moins de
    # 400 €, ce PC portable Acer tombe à pic » a consommé une des six
    # tentatives du run, générée en entier avant d'être rejetée pour « angle
    # insuffisant ». La frontière est désormais portée par le mot seul.
    r"(?:à partir de|dès|seulement|au prix de|(?:à\s+)?moins de)\s*\d+[.,]?\d*\s*(?:€|euros?\b)"
    r"|\d+[.,]\d{2}\s*(?:€|euros?\b)\s*(?:chez|sur)\b"
    r"|chez\s+(?:cdiscount|amazon|aliexpress|rakuten|darty|boulanger|leclerc|carrefour|lidl|aldi|action)"
    r"|(?:cdiscount|aliexpress|rakuten)\b"
    r"|^\d+\s+\w+.{0,40}\b(?:lidl|aldi|action|cdiscount|amazon)\b"
    # Bons plans / promos déguisés en article (ex: "le Dell 16 perd 350 euros").
    # Motifs volontairement étroits : "promotion" seul ou "moins cher" seul
    # apparaissent dans de vrais articles (promotion sociale, essence moins
    # chère) — on ne matche que le vocabulaire marketing sans ambiguïté.
    r"|bons? plans?\b|\bpromos?\b|\ben promo\b|ventes? flash|prix cassés?"
    r"|meilleures? offres?|\d+\s*%\s*de\s*r[ée]duction|offre à saisir"
    # Variantes relevées le 11/08 : « perd 38 % de son prix », « une offre à ne
    # pas rater ». Le motif « perd X euros » ne couvrait que la devise, jamais
    # le pourcentage, et « meilleures offres » ne couvrait pas « à ne pas
    # rater/manquer ». Ce titre scorait 60 et occupait la 6e place du tri.
    r"|(?:perd|chute de|baisse de)\s+\d+\s*%\s*(?:de\s+)?(?:son|le)\s+prix"
    r"|prix\s+(?:chute|baisse|perd)\s+de\s+\d+\s*%"
    r"|offres?\s+à\s+ne\s+pas\s+(?:rater|manquer)"
    r"|perd\s+\d+\s*(?:euros|€)"
    # "le Dell 16 Plus chute de 900 €" : même famille que "perd X euros"
    r"|chute\s+de\s+\d+\s*(?:euros|€)|baisse\s+de\s+\d+\s*(?:euros|€)"
    r"|passe\s+(?:à|sous)\s+\d+[.,]?\d*\s*(?:euros|€)"
    r"|rapport qualité[- ]prix|code promo",
    re.IGNORECASE,
)

# Sujets sport-spectacle / lifestyle sans valeur informationnelle vérifiable :
# commentaire de match, mercato, mode, tendances… Le malus (pas un rejet) laisse
# passer un vrai sujet (économie du sport, santé et sport) qui scorerait par
# ailleurs, mais élimine les comptes-rendus et papiers d'ambiance.
_SPORT_LIFESTYLE_RE = re.compile(
    r"\bmercato\b|\btransfert(?:s)? de .{0,30}(?:joueur|club)|équipe de france\b"
    r"|\bbleus?\b.{0,40}\b(?:match|victoire|défaite|qualifi)"
    r"|\b(?:match|mi-temps|penalty|buteur|sélectionneur)\b"
    r"|surpuissant|décisif face à|homme du match"
    r"|\blook\b|\btendance mode\b|\bstreet ?style\b|dress ?code"
    r"|\btouristes?\b.{0,40}\b(?:mode|style|look|chapeau)"
    r"|il ou elle porte|comment s'habiller",
    re.IGNORECASE,
)

# Institutions productrices de données — pour le bonus substance du barème.
# Liste volontairement plus étroite que SOURCES_MAJEURES (qui contient des
# mots ambigus comme "science" ou "nature" matchant n'importe quel texte).
_INSTITUTIONS_RE = re.compile(
    r"\b(?:insee|inserm|cnrs|inrae|anses|ademe|ansm|drees|dares|ined|citepa"
    r"|ocde|oms|onu|unesco|unicef|eurostat|giec|noaa|nasa|esa"
    r"|météo[- ]france|santé publique france|cour des comptes"
    r"|haute autorité de santé|assemblée nationale|sénat|commission européenne"
    r"|banque de france|agence internationale de l'énergie)\b",
    re.IGNORECASE,
)

AGE_MAX_ITEM_JOURS = 7

_OFFRE_EMPLOI_RE = re.compile(
    r"^\s*(?:stagiaire|stage\b|offre (?:de stage|d['’]emploi)"
    r"|on recrute|nous recrutons|appel à candidatures)"
    # 22/12 : « École thématique : […] sols tassés », premier du classement.
    r"|^\s*(?:école thématique|webinaire|appel à (?:projets|contributions|communications)"
    r"|save the date)\b"
    r"|\brecrute(?:nt)? (?:un|une|des)\s+(?:stagiaire|alternante?|chargée?|responsable)"
    r"|\((?:h/f|f/h)\)",
    re.IGNORECASE,
)

# Sources majeures : institutions officielles et revues peer-reviewed
SOURCES_MAJEURES = [
    "insee", "eurostat", "cnrs", "inserm", "dares", "anses", "citepa",
    "banque de france", "banque-de-france", "ocde", "oecd",
    "who", "oms", "onu", "unesco",
    "nature", "lancet", "science", "nejm", "bmj", "pubmed",
    "inrae", "cea", "ademe", "rte ", "météo-france",
    "vie-publique", "legifrance", "sénat", "assemblée nationale",
    "hcsp", "hcph", "ansm", "ars ",
    "le monde science", "cnrs actualités",
]

# Flux INSTITUTIONNELS reconnus par leur NOM DE FLUX exact, jamais dans le
# texte (14/12). Le commentaire du 11/08 au-dessus de ces flux affirmait que
# `SOURCES_MAJEURES` « valorise déjà la Commission et France Stratégie (+35) » :
# c'était faux, aucune des deux n'y figurait. Ces flux primaires — exactement
# les documents qui manquent au corpus — n'avaient AUCUN bonus de source et se
# classaient sous la presse (run du 14/12 soir : Commission européenne 28 items
# sous le seuil). Égalité de nom plutôt qu'ajout à `SOURCES_MAJEURES` : celle-ci
# est aussi cherchée dans les 200 premiers caractères du TEXTE, et « commission
# européenne » y donnerait +35 à tout article de presse qui la nomme.
# ⚠ « Libération » ne reçoit pas non plus son +15 (la liste écrit « liberation »
# sans accent) : laissé tel quel VOLONTAIREMENT, c'est de la presse protégée
# jamais lue — la promouvoir ferait entrer plus de sujets qui meurent ensuite.
FLUX_INSTITUTIONNELS = {
    "commission européenne", "france stratégie", "santé publique france", "ird",
}

# Sources médias de référence (fiables mais score moindre)
SOURCES_MEDIAS = [
    "afp", "reuters", "le monde", "le figaro", "liberation",
    "les echos", "france info", "france 24", "bfm",
    "futura sciences", "science et avenir",
]

# Mots-clés de confiance éditoriale
KW_CONFIANCE = [
    "données", "statistique", "rapport", "étude", "enquête",
    "publication", "résultats", "chiffres", "bilan", "inventaire",
    "peer-reviewed", "revue", "analyse", "mesure", "indice",
]

CATEGORIES_MAP = {
    "sante": [
        "santé", "hôpital", "hopita", "maladie", "cancer", "vaccin", "épidémie",
        "virus", "bactérie", "traitement", "médicament", "patient", "médecin",
        "chirurgie", "obésité", "diabète", "alzheimer", "démence", "cardiaque",
        "avc", "dépression", "psychiatr", "inserm", " oms ", "sommeil",
        "nutrition", "hypertension", "allergie", "grippe", "sida", "tumeur",
        "greffe", "urgences", "infirmi", "clinique", "symptôme", "diagnostic",
        "thérapie", "immunothérapie", "antibiotique", "asthme", "cholestérol",
        "sanitaire",
    ],
    "science": [
        "exoplanète", "planète", "astronomie", "astrophysique", "espace",
        "nasa", " esa ", "télescope", "galaxie", "astéroïde", "comète", "mars ",
        "lune ", "satellite", "fusée", "spatial", "cosmos", "orbite",
        "archéologie", "fossile", "dinosaure", "paléontolog", " adn ", "génome",
        "génétique", "neurone", "physique", "quantique", "chimie", "biologie",
        "espèce ", "cnrs", "étude ", "chercheurs", "scientifique", "laboratoire",
        "mathémati", "expérience ", "revue nature", "peer-review", "microbiote",
        "évolution ", "cellule", "molécule", "particule", "gravitation",
        "protéine", "rupestre", "préhistor", "séisme", "volcan", "supernova",
        "étoile", "milliards d'années", "géolog",
    ],
    "tech": [
        "smartphone", "iphone", "android", "ordinateur", "processeur", "puce",
        "semi-conducteur", "intelligence artificielle", " ia ", "chatgpt",
        "openai", "google", "apple", "microsoft", "meta ", "réseau social",
        "réseaux sociaux", "application", "logiciel", "cyberattaque", "hacker",
        "piratage", "données personnelles", "jeu vidéo", "jeux vidéo", "console",
        "xbox", "playstation", "nintendo", "robot", "drone", " 5g ", " 6g ",
        "startup", "start-up", "algorithme", "numérique", "internet", "wifi",
        "bluetooth", "cloud", "serveur", "streaming", "tiktok", "instagram",
        "bitcoin", "crypto", "blockchain", "informatique", "écran ", "batterie ",
        "centre de données", "centres de données", "data center", "cybersécurité",
        "logiciel espion", "surveillance numérique",
        # Télécoms : angle mort du lexique jusqu'au 28/07 — un article sur le
        # bannissement de Huawei des réseaux télécoms européens ne déclenchait
        # AUCUN mot-clé "tech" et retombait sur les mots génériques du lexique
        # "science" (« étude », « chercheurs »…).
        "télécom", "opérateur mobile", "huawei", "zte", "ericsson", "nokia",
        "fibre optique", "équipementier",
    ],
    "economie": [
        "économie", "inflation", " pib ", "croissance", "chômage", "emploi",
        "salaire", "smic", "budget", "déficit", "dette ", "impôt", "taxe",
        "bourse", "marché financier", "banque", " bce ", " fed ", "taux d'intérêt",
        "entreprise", "licenciement", "levée de fonds", "investissement",
        "commerce", "export", "industrie", "usine", "immobilier", "consommation",
        "pouvoir d'achat", "récession", "actionnaire", "fusion-acquisition",
        "faillite", "milliard", "chiffre d'affaires", "fiscal", "contribuable",
        "droits de douane", "douanier", "douanière",
    ],
    "environnement": [
        "climat", "réchauffement", "canicule", "sécheresse", "inondation",
        "ouragan", "cyclone", " co2 ", "carbone", "émission", "biodiversité",
        "espèce menacée", "pollution", "plastique", "recyclage", "renouvelable",
        "solaire", "éolien", "forêt", "océan", "glacier", "banquise", "météo",
        "environnement", "écolog", "pesticide", "nappe phréatique", "incendie",
        "déforestation", "vague de chaleur", "montée des eaux", "permafrost",
    ],
    "societe": [
        "société", "justice", "procès", "tribunal", "police", "gendarmerie",
        "crime", "agression", "école", "éducation", "université", "logement",
        "pauvreté", "inégalité", "immigration", "retraite", "manifestation",
        "grève", "gouvernement", "ministre", "élection", "parlement", "loi ",
        "sénat", "assemblée", "maire", "démographie", "population", "banlieue",
        "prison", "attentat", "laïcité", "discrimination", "violences",
        "harcèlement", "féminicide", "syndicat", "référendum", "constitution",
        "politique", "historien", "patrimoine", "sans-papiers",
    ],
}

# Ordre de priorité en cas d'égalité de score : du plus spécifique au plus
# générique — "societe" est le fourre-tout, il ne gagne jamais une égalité.
_CAT_PRIORITE = ["sante", "science", "tech", "environnement", "economie", "societe"]

# Quota max par catégorie dans un cycle de génération
# Plafond par catégorie. ATTENTION : ce quota borne la sélection AVANT nb_max —
# avec 6 catégories, un quota de 3 plafonnait la sélection à 18 sujets, quel que
# soit nb_max. Constat 29/07 : 655 articles collectés, 71 candidats après
# filtre… et exactement 18 retenus, alors que nb_max valait 36. Porté à 6 pour
# que nb_max redevienne le vrai plafond (6 × 6 = 36). Toute hausse de nb_max
# doit s'accompagner d'une hausse d'ici, sinon elle n'a aucun effet.
QUOTA_CATEGORIE = 6
# Société : plafond légèrement réduit — catégorie fourre-tout où atterrissent
# les papiers d'ambiance ; 3 max par créneau (relevé de 2 le 13/07 après une
# matinée où seulement 9 candidats au total ont passé le filtre RSS et où
# 3 sujets société solides ont été écartés par le quota alors que les autres
# catégories n'avaient qu'un candidat chacune).
# Société reste plus contrainte : catégorie fourre-tout où atterrissent les
# papiers d'ambiance.
QUOTA_PAR_CATEGORIE = {"societe": 6}


# Mots-clés à FAIBLE pouvoir discriminant : ils apparaissent dans le corps de
# presque n'importe quel article ("une étude montre…", "les chercheurs…",
# "l'entreprise…", "la société…"). Comptés 3 points au même titre qu'un terme
# décisif comme "exoplanète", ils faisaient gagner leur catégorie par simple
# accumulation dans le corps — et "science", 2e de _CAT_PRIORITE, remportait
# en prime toutes les égalités. D'où « Transport aérien / détroit d'Ormuz »
# classé science (28/07). Ils ne comptent donc QUE dans le titre, et pour
# 2 points au lieu de 3 : un titre reste un signal fiable, pas le corps.
_MOTS_FAIBLES = {
    "étude ", "chercheurs", "scientifique", "expérience ", "laboratoire",
    "évolution ", "cellule", "physique", "chimie", "biologie", "espèce ",
    "entreprise", "société", "milliard", "commerce", "application",
    "croissance", "expérience", "traitement",
}


# 22/12 : « dépression tropicale » (Tuamotu, vigilance orange) comptait comme
# la maladie et classait l'alerte météo en Santé.
_DEPRESSION_METEO = re.compile(
    r"d[ée]pressions? (?:tropicales?|subtropicales?|atmosph[ée]riques?|m[ée]t[ée]o\w*|cycloniques?)")


# 23/12 : l'explosion d'une usine d'armement serbe (20 morts) est sortie en Santé,
# à cause de « décédée à l'hôpital » et « Institut de médecine légale ». Un drame
# avec des victimes va en Société, quel que soit le lieu ou le nombre de blessés.
_DRAME = re.compile(
    r"\b(?:explosions?(?! (?:des (?:cas|ventes|prix)|du nombre))|attentats?|fusillades?|tueries?|"
    r"naufrages?|d[ée]raillements?|effondrements?|"
    r"incendies? (?:d['’]une? |dans (?:une? |le |la |l['’]))(?:\w+ )?"
    r"(?:chambre|immeuble|appartement|maison|pavillon|b[âa]timent|r[ée]sidence|h[ôo]tel|"
    r"h[ôo]pital|[ée]cole|foyer|usine|entrep[ôo]t|bar|discoth[èe]que))\b")
_VICTIMES = re.compile(r"\b(?:morts?|tu[ée]e?s?|bless[ée]e?s?|victimes)\b")


# 24/12 : Amine Kessaci quitte Les Écologistes, classé en Environnement. La
# majuscule distingue le parti des « militants écologistes ».
_PARTI_ECOLOGISTE = re.compile(r"\b[ÉE]cologistes\b|\bEurope [ÉE]cologie\b|\bEELV\b")


# 25/12 : une frappe de drone sur le CICR à Kyiv, six morts, est sortie en Tech.
_FRAPPE = re.compile(r"\bdrones? \w+ (?:frappe|touche|vise|tue)|\bfrappes\b|"
                     r"\bmissiles?\b|\bbombardements?\b")
# 29/12 : quatre brèves mal rangées en une nuit, chaque fois pour un mot pris dans
# un autre sens. « cellule de régularisation fiscale » (Science), « septennat
# renouvelable » (Environnement), « le ministère de la Santé » qui donne un bilan
# de guerre (Santé) : ces emplois sont ôtés avant de compter les mots.
_AUTRE_SENS = re.compile(
    r"\bcellules? (?:de (?:r[ée]gularisation|crise|veille|suivi|coordination|reclassement|prison)|"
    r"d['’](?:[ée]coute|urgence|appui|enqu[êe]te)|psychologique|familiale|interminist[ée]rielle)|"
    r"\b(?:septennat|quinquennat|mandat|contrat|bail|visa)s? (?:\w+ )?renouvelables?|"
    r"\brenouvelables? (?:une|deux|trois) fois|"
    r"\bminist[èe]re (?:\w+ )?de la sant[ée]\b")
# Et une action militaire va en Société, qu'elle ait fait des victimes ou non :
# « Macron déplore les frappes américaines », « Trois drones détectés en Moldavie »
# sortaient en Tech, une explosion dans un quartier de Beyrouth en Environnement.
_ACTION_MILITAIRE = re.compile(
    r"\bfrappes? (?:a[ée]riennes?|militaires?|am[ée]ricaines?|isra[ée]liennes?|russes?|ukrainiennes?|iraniennes?)|"
    r"\bdrones? (?:d[ée]tect[ée]s?|abattus?|intercept[ée]s?|russes?|ukrainiens?|iraniens?|kamikazes?)|"
    r"\bexplosions?\b.{0,60}\b(?:incendie|immeuble|b[âa]timent|usine|quartier|banlieue)\b")
# 25/12 : « refusée » contient « fusée », et Harry Potter est sorti en Science.
# Un mot-clé se cherche donc au début d'un mot (la fin reste libre : pluriels).
_MOTS_CLES_RE = {kw: re.compile((r"(?<![a-zà-öø-ÿœ])" if kw[0] != " " else "") + re.escape(kw))
                 for kws in CATEGORIES_MAP.values() for kw in kws}


def _scores_categories(text: str, faibles: bool = True) -> dict:
    """Score lexical brut par catégorie : un mot-clé trouvé dans le titre
    (≈120 premiers caractères) pèse 3, dans le corps 1. Les mots-clés à faible
    pouvoir discriminant (_MOTS_FAIBLES) ne comptent que dans le titre, pour 2,
    et pour rien si `faibles` est faux."""
    text_l = _DEPRESSION_METEO.sub("cyclone", _PARTI_ECOLOGISTE.sub("parti", text).lower())
    text_l = _AUTRE_SENS.sub(" ", text_l)
    head   = text_l[:120]
    scores = {}
    for cat, kws in CATEGORIES_MAP.items():
        s = 0
        for kw in kws:
            faible = kw in _MOTS_FAIBLES
            if _MOTS_CLES_RE[kw].search(head):
                s += 3 if not faible else 2 if faibles else 0
            elif not faible and _MOTS_CLES_RE[kw].search(text_l):
                s += 1
        scores[cat] = s
    if (_ACTION_MILITAIRE.search(head)
            or (_DRAME.search(head) or _FRAPPE.search(head)) and _VICTIMES.search(head)):
        scores["societe"] = max(scores.values()) + 1
    return scores


# Score minimum pour qu'un classement soit jugé fiable. À 1 point — un seul
# mot-clé croisé au détour du corps — c'est du bruit, et l'égalité entre deux
# catégories à 1 point était tranchée par _CAT_PRIORITE, donc au profit de
# "science" (2e de la liste) : « Transport aérien / détroit d'Ormuz » a été
# classé science sur le seul mot « spatial » croisé dans le corps, à égalité
# avec « industrie » pour économie. En dessous du seuil, on assume la rubrique
# fourre-tout plutôt qu'un faux classement spécifique.
SCORE_CATEGORIE_MIN = 2


def detect_category(text: str) -> str:
    """Classement déterministe par lexique pondéré. En cas d'égalité,
    _CAT_PRIORITE départage du plus spécifique au plus générique."""
    scores = _scores_categories(text)
    best = max(_CAT_PRIORITE, key=lambda c: scores[c])
    return best if scores[best] >= SCORE_CATEGORIE_MIN else "societe"


def _age_heures(date_str: str) -> float:
    """Retourne l'âge en heures d'une date RSS (approximatif)."""
    from email.utils import parsedate_to_datetime
    try:
        dt = parsedate_to_datetime(date_str)
        dt = dt.replace(tzinfo=None)
        return max(0, (datetime.now() - dt).total_seconds() / 3600)
    except Exception:
        pass
    # Atom date en ISO (« 2026-12-22T08:00:00Z ») : jamais lue jusqu'au 22/12,
    # tout The Conversation passait pour vieux de 48 h. Fuseau EXIGÉ : une date
    # sans fuseau est celle que `fetch_rss` pose quand le flux n'en donne pas.
    try:
        dt = datetime.fromisoformat(str(date_str).strip().replace("Z", "+00:00"))
        if dt.tzinfo is None:
            return 48.0
        return max(0, (datetime.now(dt.tzinfo) - dt).total_seconds() / 3600)
    except Exception:
        return 48.0  # inconnu → considéré comme vieux


_MOTS_GENERIQUES_CACHE: dict[int, frozenset] = {}
DF_MOT_GENERIQUE = 3  # présent dans ≥3 titres publiés = vocabulaire de rubrique

# ── Poids du barème, extraits en constantes (10/08) ───────────────────────────
# Ils étaient codés en dur dans `score_editorial`, donc impossibles à faire
# varier pour mesurer leur effet. Les valeurs ci-dessous sont EXACTEMENT celles
# d'avant : cette extraction ne change rien au comportement, elle rend
# seulement le barème testable (`scripts/mesure_ab_bareme.py`).
#
# Ce qu'on cherche à corriger, mesuré le 10/08 sur 610 items : 10 grappes de
# ≥3 médias sur 14 franchissent le seuil de sélection, mais UNE SEULE est
# retenue — les faits majeurs passent le seuil puis perdent le classement
# contre des pièces de magazine mono-source. Le +35 « source majeure » est une
# prime au NOM DU MÉDIA, pas au sujet, et il domine tous les autres termes.
PONDS_SOURCE_MAJEURE = 35
PONDS_MEDIA_RECONNU = 15
# ── RÉÉQUILIBRAGE MESURÉ DU 19/08 ────────────────────────────────────────────
# Demande de Nahil : « le campus ne doit pas être premier, il faut privilégier
# les vrais sujets d'actualité ». Mesuré avant de toucher quoi que ce soit —
# ventilation du poids réellement distribué sur les 153 titres publiés :
#
#     FORME (source, média, fraîcheur, longueur, chiffres)   94,2 %
#     SUJET (enjeu public, divertissement, adresse lecteur)    5,8 %
#
# Le cas d'école le dit seul : « Un campus, combien ça rapporte ? » tire 35 de
# ses 50 points du seul fait qu'Ouest-France l'a publié. Être repris par un
# grand titre ne dit RIEN de l'importance du sujet.
#
# ⚠ On MONTE le sujet, on ne baisse PAS la forme, et c'est délibéré. Baisser
# « source majeure » ne coûte rien sur le corpus publié (149/153 passent le
# seuil dans les deux cas) — mais ces articles-là sont très au-dessus du seuil,
# alors que les candidats RSS s'y serrent : 73 % des rejets sont déjà « score
# sous le seuil (20) ». Rétrécir le vivier est un effet que le corpus publié ne
# peut pas mesurer. Un bonus, lui, ne peut qu'élargir.
PONDS_ENJEU_FORT = 45
PONDS_ENJEU_MOYEN = 25
# Malus « aucun marqueur d'actualité » : ni chiffre, ni institution nommée, ni
# enjeu public. Un texte qui n'a aucun des trois n'est presque jamais un fait
# du jour. 0 = désactivé (comportement d'avant le 10/08).
MALUS_SANS_SUBSTANCE = 0


def _mots_generiques_corpus(published_topics: set) -> frozenset:
    """Formes présentes dans au moins `DF_MOT_GENERIQUE` titres déjà publiés.

    Calculé une fois par run (le même jeu de titres sert à tous les candidats),
    mémoïsé sur l'identité du set — `score_editorial` est appelé des centaines
    de fois par run et recalculer 140 titres à chaque appel serait absurde.
    """
    cle = id(published_topics)
    if cle not in _MOTS_GENERIQUES_CACHE:
        import unicodedata
        from collections import Counter

        def _formes(s: str) -> set[str]:
            s = unicodedata.normalize("NFD", s or "")
            s = "".join(c for c in s if unicodedata.category(c) != "Mn")
            return set(w[:8] for w in s.lower().split() if len(w) > 5)

        df: Counter = Counter()
        for t in published_topics:
            df.update(_formes(t))
        _MOTS_GENERIQUES_CACHE.clear()  # un seul corpus vivant à la fois
        _MOTS_GENERIQUES_CACHE[cle] = frozenset(
            m for m, c in df.items() if c >= DF_MOT_GENERIQUE
        )
    return _MOTS_GENERIQUES_CACHE[cle]


def score_editorial(item: dict, source_name: str, published_topics: set) -> tuple[int, list[str]]:
    """
    Calcule le score éditorial d'un item RSS selon le barème v2.
    Retourne (score, liste_raisons).
    Retourne (-1, raison) pour un rejet immédiat.
    """
    text    = (item["title"] + " " + item["content"]).lower()
    src     = source_name.lower()
    reasons = []
    score   = 0

    # ── REJETS IMMÉDIATS ─────────────────────────────────────────────────────
    # Frontière de mot AU DÉBUT du terme, jamais à la fin. Mesuré sur les
    # 3 157 items de data/veille.json : la correspondance en sous-chaîne nue
    # rejetait « sabotage des gazoducs Nord Stream » sur le mot « otage »
    # (5 items, tous le même sujet majeur). Une frontière des DEUX côtés
    # (\botage\b) casserait en revanche les pluriels et les accords, qui sont
    # de VRAIS positifs : « bombardements » (6), « inculpée », « meurtres ».
    # Ancrer le début seul récupère les 5 faux positifs et n'en perd aucun.
    _couvert = item.get("_couverture", 1) >= couverture.COUVERTURE_MIN
    for kw in BLACKLIST:
        # « Le gouvernement prolonge les soldes », 9 rédactions le 22/12, était
        # rejeté sur « soldes ». Ces mots visent la promotion et les rubriques :
        # un fait repris par plusieurs rédactions n'en est pas une. Les mots
        # sensibles (victimes, procédures), eux, rejettent toujours.
        if _couvert and kw in _BLACKLIST_FORME:
            continue
        if re.search(r"\b" + re.escape(kw), text):
            return -1, [f"Blacklist : '{kw}'"]

    # Contenu commercial déguisé : prix + enseigne = article promotionnel
    if _COMMERCE_RE.search(text[:800]):
        return -1, ["Contenu commercial (prix/enseigne détectés)"]

    # Offre d'emploi / de stage / appel à candidatures (15/12) : publiée dans
    # les flux institutionnels. Le run du 15/12 a PUBLIÉ « Le Haut conseil pour
    # le climat recrute un stagiaire », 87 points, en tête de sélection — retiré
    # avant déploiement. Testé sur le TITRE seul : 3 titres sur 2 724 de
    # data/veille.json (trois appels à candidatures), 0 sur les publiés.
    if _OFFRE_EMPLOI_RE.search(item["title"]):
        return -1, ["Offre d'emploi, de stage ou appel à candidatures"]

    # Item trop ancien (15/12) : aucune borne d'âge n'existait. Les flux
    # institutionnels gardent des items de plusieurs mois ; avec le bonus
    # institutionnel ils remontent. Le run du 15/12 a publié une expertise
    # CNRS-Ifremer du 29 juin comme une actualité. Mesuré sur data/veille.json :
    # 104 items sur 2 236 datés (4,7 %) ont plus de 7 jours à leur première
    # apparition — Sénat 38, INSERM presse 28, CNRS 8, France Stratégie 8.
    # Une date ILLISIBLE ne rejette pas (488 items) : on ne devine pas.
    if item.get("date"):
        try:
            from email.utils import parsedate_to_datetime as _p2d
            _dt = _p2d(item["date"]).replace(tzinfo=None)
            _age_j = (datetime.now() - _dt).total_seconds() / 86400
        except Exception:
            _age_j = None
        if _age_j is not None and _age_j > AGE_MAX_ITEM_JOURS:
            return -1, [f"Item trop ancien : {_age_j:.0f} jours (max {AGE_MAX_ITEM_JOURS})"]

    # Communication de marque : un communiqué n'est pas une actualité
    if _PR_MARQUE_RE.search(text[:800]):
        return -1, ["Communication de marque (marque + verbe événementiel)"]

    # Seuil de contenu : 300 caractères — SAUF pour la presse protégée et les
    # sources de référence. Ce filtre est censé écarter les sujets sans
    # substance ; il mesurait en réalité la GÉNÉROSITÉ DU FLUX. Or les 20
    # médias de `_PRESSE_PROTEGEE` ne diffusent qu'un chapeau court (droits
    # voisins), et les flux institutionnels un simple intitulé. Constat 30/07 :
    # 10 sources sur 36 ne produisaient AUCUN candidat — Le Monde Planète,
    # Le Monde Idées, Le Monde Décodeurs, Libération, Le Parisien, France
    # Culture, Numerama, Slate, et surtout le Sénat et Santé Publique France,
    # deux sources PRIMAIRES. Le pipeline jetait la presse de référence parce
    # qu'elle respecte le droit voisin.
    # Ce n'est pas un assouplissement : la matière de l'article ne vient pas
    # du teaser RSS mais des sources recherchées ensuite (jusqu'à 26), et tous
    # les contrôles de fond restent inchangés.
    #
    # ⚠ 21/08 — CE SEUIL N'EST PLUS UN TEST DE SUBSTANCE, IL EST DEVENU UN
    # GARDE-FOU DE TITRE NU. Il avait été écrit comme un PROXY de substance à
    # une époque où aucun test de fond n'existait en aval. Ce n'est plus vrai :
    # `PERTINENCE_MIN_POUR_GENERER = 3` exige désormais 3 sources jugées
    # pertinentes AVANT de payer une génération, `bilan_qualite_sources` exige
    # ≥1 primaire OU ≥2 secondaires, et `audit_matiere` mesure la richesse
    # documentaire réelle. La longueur du TEASER ne mesure aucun de ces trois
    # faits — elle mesure la générosité du flux, ce que le commentaire
    # ci-dessus reconnaissait déjà sans en tirer la conséquence.
    #
    # Ce que le rejet dur coûtait, mesuré et non supposé : « Angélique Kidjo,
    # première chanteuse africaine étoilée sur le Walk of Fame » (129 car.) et
    # « Nord Stream : un ex-commandant arrêté » sortaient à -1, éliminés AVANT
    # tout barème. Sur le dernier run, `[REJETS]` compte 123 candidats (16,4 %)
    # sur ce seul motif.
    #
    # Le seuil devient donc un garde-fou contre l'item VIDE (un titre RSS sans
    # chapeau, dont on ne peut rien juger), pas contre l'item bref. Au-dessus,
    # la brièveté n'est plus un rejet : elle est déjà sanctionnée par le barème
    # de longueur ci-dessous (`+15/+10/+5 source riche/moyenne/courte`), qui
    # laisse un teaser court à 0 point de matière. Un sujet bref DOIT donc
    # gagner ses points ailleurs — enjeu public, substance chiffrée, source
    # primaire — au lieu d'être éliminé sans être noté.
    #
    # ⚠ À MESURER AU PROCHAIN RUN, avant d'aller plus loin : les 123 candidats
    # rendus au vivier passent-ils le seuil de sélection (20) ou tombent-ils
    # d'eux-mêmes ? S'ils entrent en masse sans jamais être publiés, c'est le
    # BARÈME qu'il faut resserrer, pas ce seuil qu'il faut remonter.
    _seuil_contenu = 80
    if len(item["content"]) < _seuil_contenu:
        return -1, [f"Contenu quasi vide : {len(item['content'])} chars (min {_seuil_contenu})"]

    # ── BARÈME POSITIF ───────────────────────────────────────────────────────

    # Source majeure (+35)
    is_majeure = (src.strip() in FLUX_INSTITUTIONNELS
                  or any(s in src or s in text[:200] for s in SOURCES_MAJEURES))
    if is_majeure:
        score += PONDS_SOURCE_MAJEURE
        reasons.append(f"+{PONDS_SOURCE_MAJEURE} source majeure")

    # Source média reconnu (+15, non cumulable avec majeure)
    elif any(s in src for s in SOURCES_MEDIAS):
        score += PONDS_MEDIA_RECONNU
        reasons.append(f"+{PONDS_MEDIA_RECONNU} média reconnu")

    # Mots-clés de confiance (+15)
    kw_hits = sum(1 for kw in KW_CONFIANCE if kw in text)
    if kw_hits >= 2:
        score += 15
        reasons.append(f"+15 mots-clés confiance ({kw_hits} hits)")
    elif kw_hits == 1:
        score += 7
        reasons.append(f"+7 mot-clé confiance (1 hit)")

    # Fraîcheur : bonus seulement si source connue
    age_h = _age_heures(item.get("date", ""))
    if age_h <= 12:
        score += 15
        reasons.append(f"+15 fraîcheur < 12h ({age_h:.0f}h)")
    elif age_h <= 24:
        score += 5
        reasons.append(f"+5 fraîcheur < 24h ({age_h:.0f}h)")

    # Densité : bonus longueur UNIQUEMENT si source majeure ou média reconnu
    if len(item["content"]) > 1000 and (is_majeure or any(s in src for s in SOURCES_MEDIAS)):
        score += 20
        reasons.append(f"+20 densité ({len(item['content'])} chars, source qualifiée)")

    # ── BONUS MOTS SOURCE : richesse du contenu brut disponible ─────────────
    # Plus la source est longue, plus l'article généré aura matière à atteindre
    # les seuils de longueur — bonus progressif par tranches.
    _mots_src = len(item["content"].split())
    if _mots_src >= 600:
        score += 15
        reasons.append(f"+15 source riche ≥ 600 mots ({_mots_src} mots)")
    elif _mots_src >= 400:
        score += 10
        reasons.append(f"+10 source moyenne ≥ 400 mots ({_mots_src} mots)")
    elif _mots_src >= 200:
        score += 5
        reasons.append(f"+5 source courte ≥ 200 mots ({_mots_src} mots)")

    # ── BONUS SUBSTANCE : des chiffres ET une institution nommée ────────────
    # C'est le critère qui manquait au barème : un papier d'ambiance long et
    # frais d'un média reconnu scorait mieux qu'une vraie donnée publiée par
    # une institution. Chiffres + source institutionnelle nommée dans le corps
    # = matière factuelle vérifiable.
    debut = text[:1500]
    nb_chiffres = len(re.findall(
        r"\b\d[\d\s,.]*\s*(?:%|millions?|milliards?|€|euros|habitants|tonnes|"
        r"cas\b|décès|hectares|années|km²?|degrés)", debut))
    a_institution = bool(_INSTITUTIONS_RE.search(debut))
    if nb_chiffres >= 2 and a_institution:
        score += 25
        reasons.append(f"+25 substance (chiffres × institution nommée)")
    elif nb_chiffres >= 2:
        score += 10
        reasons.append(f"+10 substance (données chiffrées)")

    # ── BONUS ENJEU PUBLIC : ce que « meilleur » devrait vouloir dire ───────
    # Le reste du barème ne note que la FORME (source connue, longueur,
    # fraîcheur). Rien n'y mesurait l'intérêt du sujet lui-même, si bien qu'un
    # communiqué de plateforme de streaming, long et frais, pouvait devancer
    # un rapport de la Cour des comptes. Ce bonus note la PORTÉE : décision
    # publique, argent public, santé, environnement, travail — ce qui engage
    # des gens. Bonus fort à partir de 3 marqueurs pour ne pas récompenser une
    # mention isolée ; le titre pèse double, c'est là qu'est le vrai sujet.
    title_lower_brut = item["title"].lower()
    marqueurs = set(m.group(0).lower() for m in _ENJEU_PUBLIC_RE.finditer(debut))
    marqueurs_titre = set(m.group(0).lower() for m in _ENJEU_PUBLIC_RE.finditer(title_lower_brut))
    poids = len(marqueurs) + 2 * len(marqueurs_titre)
    if poids >= 4:
        score += PONDS_ENJEU_FORT
        reasons.append(f"+{PONDS_ENJEU_FORT} enjeu public fort (poids {poids} : {sorted(marqueurs)[:3]})")
    elif poids >= 2:
        score += PONDS_ENJEU_MOYEN
        reasons.append(f"+{PONDS_ENJEU_MOYEN} enjeu public (poids {poids} : {sorted(marqueurs)[:3]})")

    # Malus « aucun marqueur d'actualité » : ni chiffre, ni institution nommée,
    # ni enjeu public. Composé uniquement de signaux déjà calculés ci-dessus —
    # aucun nouveau détecteur, donc rien de nouveau à calibrer. Désactivé par
    # défaut (MALUS_SANS_SUBSTANCE = 0).
    if MALUS_SANS_SUBSTANCE and nb_chiffres == 0 and not a_institution and poids == 0:
        score -= MALUS_SANS_SUBSTANCE
        reasons.append(f"-{MALUS_SANS_SUBSTANCE} aucun marqueur d'actualité "
                       f"(0 chiffre, 0 institution, 0 enjeu public)")

    # ── MALUS DIVERTISSEMENT / CULTURE-SPECTACLE ────────────────────────────
    # Rétrogradation, pas rejet : un festival ou une série peuvent avoir une
    # portée réelle (financement public, polémique). Mais à défaut d'enjeu
    # identifié, ils ne doivent pas occuper une des rares places de génération.
    if _DIVERTISSEMENT_RE.search(title_lower_brut):
        score -= 30
        reasons.append("-30 divertissement/culture-spectacle (titre)")
    elif _DIVERTISSEMENT_RE.search(debut):
        score -= 15
        reasons.append("-15 divertissement/culture-spectacle (contenu)")

    # ── MALUS « TITRE EN QUESTION » — 19/08 ─────────────────────────────────
    # Notre propre charte (règle 6) interdit à NOS titres d'être une question,
    # et `titre_de_mauvaise_qualite` le fait respecter — mais uniquement sur le
    # titre GÉNÉRÉ, jamais sur le candidat RSS qu'on choisit de traiter. On
    # s'interdisait donc une forme tout en la choisissant comme sujet.
    #
    # « Un campus, combien ça rapporte ? » en est le cas d'école : c'est la
    # grammaire du magazine, pas celle d'une dépêche. Mesuré sur les 153
    # articles publiés : 0 titre en question. Le malus ne peut rétrograder
    # aucun sujet du type de ceux qu'on a jugé bon de publier.
    #
    # Rétrogradation et non rejet : une question peut coiffer une vraie
    # enquête, et le bonus d'enjeu public la relève alors sans difficulté.
    if "?" in item["title"]:
        score -= 20
        reasons.append("-20 titre en question (forme magazine, interdite par la charte)")

    # ── MALUS « ADRESSE AU LECTEUR SANS ENJEU » — 19/08 ─────────────────────
    # Constat de Nahil sur le run 241 : « 300 000 € dorment sur ce site et
    # n'importe qui peut les réclamer » et « Un été au Groenland : je… »
    # tenaient le milieu de tableau. Ces titres ne rapportent pas un fait, ils
    # interpellent — c'est la grammaire du putaclic, pas celle d'une dépêche.
    #
    # ⚠ CONDITIONNÉ À L'ABSENCE D'ENJEU PUBLIC, et c'est tout l'intérêt.
    # Mesuré sur les 153 articles publiés : 1 seul titre s'adresse au lecteur,
    # « Changements au 1er août pour votre budget » — un article de SERVICE sur
    # des mesures publiques, parfaitement légitime. Un malus sec l'aurait
    # rétrogradé à tort. Il porte « budget », donc un marqueur d'enjeu, donc il
    # est épargné : le défaut visé n'est pas le « vous », c'est le « vous »
    # SANS rien d'autre. Taux de déclenchement sur le corpus publié : 0/153.
    if poids == 0 and _ADRESSE_LECTEUR_RE.search(item["title"]):
        score -= 25
        reasons.append("-25 s'adresse au lecteur sans enjeu public identifié")

    # ── MALUS SPORT-SPECTACLE / LIFESTYLE ────────────────────────────────────
    if _SPORT_LIFESTYLE_RE.search(item["title"]):
        score -= 40
        reasons.append("-40 sport-spectacle/lifestyle (titre)")
    elif _SPORT_LIFESTYLE_RE.search(text[:800]):
        score -= 25
        reasons.append("-25 sport-spectacle/lifestyle (contenu)")

    # ── PÉNALITÉ FORMAT CHRONIQUE / LIFESTYLE ───────────────────────────────
    title_lower = item["title"].lower()
    if any(p in title_lower for p in _TITRE_MALUS):
        score -= 20
        reasons.append("-20 titre format guide/conseil")

    # ── PÉNALITÉ RÉCURRENCE ──────────────────────────────────────────────────
    # Comparer les mots significatifs du titre avec les topics déjà publiés.
    # Normalisation par préfixe (8 car., accents retirés) plutôt que mot exact :
    # "néandertaliens" et "néandertalien" (singulier/pluriel, variantes de
    # source) ne partageaient aucun mot identique et laissaient passer un vrai
    # doublon (constat 26/07 — deux articles sur la même découverte de carie
    # néandertalienne, publiés à 5 h d'intervalle).
    def _norm_words(s: str) -> set[str]:
        import unicodedata
        s = unicodedata.normalize("NFD", s)
        s = "".join(c for c in s if unicodedata.category(c) != "Mn")
        return set(w[:8] for w in s.lower().split() if len(w) > 5)

    # ── Mots GÉNÉRIQUES du corpus : ignorés dans le test de doublon (10/08) ──
    # Mesure sur une collecte réelle (619 items, 36 sources) : le barème place
    # en tête des pièces de magazine mono-source, et COULE les faits les plus
    # couverts de la journée — sur 12 grappes de ≥3 médias, 4 sont écartées par
    # cette pénalité, dont Gaza/Trump (8 médias) et le détroit d'Ormuz.
    # Le rapprochement se faisait sur des mots présents partout : « découverte »
    # apparaît dans 12 des 140 titres publiés, « France » dans 12, « recherche »
    # et « publique » dans 3. Partager « découverte » avec un article déjà
    # publié ne dit rien du sujet — c'est du vocabulaire de rubrique.
    # Distribution mesurée sur les 140 titres : 529 formes, dont 90 % dans UN
    # seul titre et 3 % seulement dans 3 titres ou plus. Le seuil de 3 isole
    # donc les 14 formes réellement génériques sans toucher au vocabulaire
    # distinctif — « éclipse », « drones », « détroit » restent à DF=1.
    # Ne PAS descendre ce seuil à 2 sans refaire la mesure : 54 formes (10 %)
    # y passeraient, dont des mots parfaitement discriminants.
    _generiques = _mots_generiques_corpus(published_topics)

    title_words = _norm_words(item["title"])
    for topic in published_topics:
        topic_words = _norm_words(topic)
        shared = (title_words & topic_words) - _generiques
        overlap = len(shared)
        # Il faut DEUX mots communs pour conclure au doublon. La règle
        # précédente rejetait sur un seul mot dès qu'il faisait 8 caractères —
        # or, une fois les mots tronqués à 8 caractères pour absorber les
        # variantes singulier/pluriel, « faire 8 caractères » ne veut plus dire
        # « être rare » : ça désigne n'importe quel mot d'au moins 8 lettres.
        # Résultat mesuré sur les 129 titres publiés (28/07) : 49 % d'entre eux
        # se rejetaient mutuellement, sur des collisions absurdes — « Huawei
        # face à un bannissement » vs « Apple accélère ses mises à jour de
        # SÉCURITÉ », « Comores : six médinas HISTORIQUES » vs « Vague de
        # chaleur HISTORIQUE », « CAN FÉMININE » vs « Douleurs chroniques
        # FÉMININES ». Avec deux mots communs exigés : 15 %, et le vrai doublon
        # visé (les deux articles sur la carie néandertalienne) reste attrapé,
        # il partage 4 mots. Ne jamais revenir à un rejet sur un seul mot.
        if overlap >= 2:
            score -= 500  # rejet quasi-certain : même sujet déjà publié
            reasons.append(f"-500 sujet très redondant (overlap: {overlap}, mots: {sorted(shared)[:3]} avec '{topic[:40]}')")
            break
        elif overlap == 1:
            # UN mot commun : information seule, AUCUN point retiré (14/12).
            # Le -25 précédent était, comme le -60 avant lui, un rejet déguisé.
            # Mesuré par [SOUS-SEUIL] au run du 14/12 après-midi : 385 des 584
            # items écartés au score le portaient. Rejoué sur les 1 854 items
            # notés de data/veille.json : 60 % le prennent, déclenché par
            # « français » ×84, « États-Unis » ×66, « candidat », « ministre »,
            # « millions », « pourrait », « depuis »… — et 236 items (13 %)
            # passaient sous le seuil sur ce seul malus (ONU/réchauffement,
            # médicament contre le cancer du poumon, Suède/frégates
            # françaises « proche » de « Cartes.gouv.fr »). Un signal porté
            # par 60 % des items ne distingue rien.
            # La règle à DEUX mots (-500 ci-dessus) est conservée : 25 items
            # sur 2 724, dont environ la moitié de vrais doublons.
            reasons.append(f"±0 sujet proche, information seule (1 mot commun avec '{topic[:40]}')")
            break

    return score, reasons


# Compteurs de rejet du filtre éditorial, remplis par `filtrer_et_classer` et
# vidés au début de chaque run. Diagnostic seul : ils n'influencent rien.
_STATS_REJETS: "Counter[str]" = Counter()
_STATS_REJETS_SOURCE: "Counter[str]" = Counter()
# Items écartés « sous le seuil » (14/12) : 639 sur 926 au run du matin, le
# premier poste de perte du tunnel. On garde (score, titre, source, protégée,
# raisons) pour savoir s'ils perdent faute de SUJET ou faute de TEASER — la
# presse protégée ne livre qu'un chapeau court, donc ne peut pas gagner les
# points de longueur et de densité. Mesure seule : rien n'en dépend.
_SOUS_SEUIL: list = []


def _bilan_sous_seuil(n_candidats: int, n_exemples: int = 12) -> None:
    """[SOUS-SEUIL] — distribution des items écartés au score. Ne décide rien.

    Dit, pour les items tombés sous le seuil : la part venant de la presse
    protégée, la répartition de leurs scores (frôlé ou loin), quels bonus ils
    obtiennent, et les mieux notés d'entre eux en clair — pour juger à l'œil
    si ce sont de vrais sujets perdus ou du bruit.
    """
    if not _SOUS_SEUIL:
        return
    n = len(_SOUS_SEUIL)
    prot = sum(1 for e in _SOUS_SEUIL if e[3])
    print(f"  [SOUS-SEUIL] {n} item(s) écarté(s) au score, contre {n_candidats} "
          f"retenu(s) — dont {prot} de presse protégée ({100*prot/n:.0f} %)")
    tranches = Counter()
    for sc, *_ in _SOUS_SEUIL:
        tranches["< 0" if sc < 0 else "0-4" if sc < 5 else "5-9" if sc < 10
                  else "10-14" if sc < 15 else "15-19"] += 1
    print("  [SOUS-SEUIL] scores : " + " · ".join(
        f"{t} : {tranches[t]}" for t in ("< 0", "0-4", "5-9", "10-14", "15-19")))
    bonus = Counter()
    for *_, raisons in _SOUS_SEUIL:
        for r in raisons:
            m = re.match(r"([+-]\d+) ([^(]+)", r)
            if m:
                bonus[f"{m.group(1)} {m.group(2).strip()}"] += 1
    print("  [SOUS-SEUIL] lignes du barème les plus fréquentes : " + ", ".join(
        f"{k} ×{v}" for k, v in bonus.most_common(8)))
    for sc, titre, src, p, raisons in sorted(_SOUS_SEUIL, key=lambda e: -e[0])[:n_exemples]:
        print(f"    {sc:>4}  {'P' if p else ' '}  {src[:18]:<18}  {titre[:70]}")
        print(f"          {' | '.join(raisons)[:150] or '(aucun point)'}")


def _titre_norme(titre: str) -> str:
    """Titre réduit à sa forme comparable : accents et ponctuation retirés."""
    import unicodedata
    t = unicodedata.normalize("NFD", titre or "")
    t = "".join(c for c in t if unicodedata.category(c) != "Mn").lower()
    return " ".join(re.findall(r"\w+", t))[:70]


# ── ACHARNEMENT SUR UN SUJET DÉJÀ CONDAMNÉ ────────────────────────────────
# Mesuré le 17/08 sur `verification_log.json` : 11 sujets totalisent 42
# générations complètes, dont 31 sont des REPRISES d'un sujet déjà rejeté sur
# `angle_insuffisant` — soit ~1,1 M tokens, un quota journalier entier, dépensé
# à re-condamner. Le record : « nouvelles addictions » 11 fois, Edgar Morin 7
# fois en 5 jours.
#
# ⚠ Le seuil est mesuré, pas choisi. Les deux retours gagnants connus (un sujet
# rejeté puis publié plus tard) ont demandé 1 et 3 rejets préalables. Bloquer
# dès la 2e tentative les tuerait tous les deux ; bloquer à partir de la 3e
# économise 20 générations (~700 k tokens) et n'en coûte qu'un. C'est ce troc-là
# qui est retenu.
#
# ⚠ Levier DISTINCT de celui écarté le 15/08. Celui-là proposait d'allonger
# `REJECT_COOLDOWN_HOURS` (36 h) et tuait 5 des 6 premières reprises, qui sont
# souvent gagnantes — refusé après mesure. Ici on ne touche pas à la première
# reprise : on arrête l'acharnement au-delà. Ne pas confondre les deux.
ACHARNEMENT_MIN_REJETS = 2      # bloque à partir de la (n+1)e tentative

# ── 24/08 : le garde-fou ne voyait qu'UN motif sur six ──────────────────────
# Constat de Nahil sur la table de sélection : « les mêmes sujets qu'il y a une
# semaine, et plein de répétitions ». Mesuré sur le journal, en regroupant les
# titres par la règle du filtre de diversité :
#
#     11×  Canicules : déjà 7 300 morts en excès      19, 20, 21, 22/08
#      9×  Un campus, combien ça rapporte ?           19, 20, 21/08
#      8×  Lanceurs d'alerte en exil                  19, 20, 21/08
#      8×  Ebola en RDC : près de 5 000 cas           19, 20, 21, 22/08
#      5×  Piratage des impôts                        19, 20, 21/08
#
#     163 tentatives pour 71 sujets distincts sur l'ère Mistral.
#
# Toutes ces reprises portent `angle_insuffisant = 0`. Le garde-fou ne comptait
# QUE ce motif : un sujet recalé onze fois sur `chiffre_errone` ou
# `incoherence_inter_sections` revenait indéfiniment, run après run. C'est la
# cause directe de la répétition visible, ET une cause majeure de l'épuisement
# du quota qui a coupé la production les 23-24/08 — 153 générations de reprise
# sur 587 tentatives, ~5 M de tokens.
#
# On compte donc AUSSI les rejets éditoriaux au sens large : un article qui
# ressort de trois passes de correction avec des motifs bloquants a reçu un
# verdict, pas une panne. ⚠ Les échecs TECHNIQUES restent exclus (quota épuisé,
# JSON tronqué, `erreur_verification`) — c'est la prudence d'origine : une
# panne de réseau ne doit jamais condamner un sujet.
#
# Seuil MESURÉ, pas choisi, sur les 587 tentatives du journal :
#
#     blocage à la 3e tentative : 42 générations évitées, 2 articles perdus
#     blocage à la 4e tentative : 20 générations évitées, 1 article perdu
#
# La 4e est retenue. Le troc paraît neutre en articles — 20 générations pour
# 1 article — mais ces 20 générations-là ont un rendement MESURÉ de 5 %, contre
# ~14 % pour le vivier general : les 0,7 M de tokens rendus achètent une
# vingtaine de sujets neufs, soit ~2,8 articles espérés. C'est l'inverse du
# résultat négatif du 15/08 sur le cooldown, où le troc était perdant.
ACHARNEMENT_MIN_REJETS_EDITORIAUX = 3

ACHARNEMENT_FENETRE_J = 7       # au-delà, le sujet peut revenir avec un angle neuf


def _sujets_condamnes(maintenant: datetime | None = None) -> set[str]:
    """Sujets trop souvent recalés : sur l'angle, ou sur un verdict éditorial.

    ⚠ Appariement par ÉGALITÉ EXACTE de titre normalisé, jamais par similarité.
    Le rapprochement approximatif de titres a été rustiné trois fois (26/07,
    28/07, 02/08) et s'est révélé faux chaque fois : sur 161 titres publiés,
    aucun critère ne sépare le vrai doublon du faux positif. Un blocage ici est
    coûteux (le sujet ne sera plus jamais tenté de la fenêtre), donc on n'accepte
    que la certitude.

    La clé est le `titre_rss` journalisé depuis le 14/08, à défaut le slug
    généré. Ne JAMAIS utiliser `item["id"]` : c'est un md5 d'URL, et une même
    dépêche reprise par un autre flux ou republiée avec un paramètre de tracking
    donne un id différent (bug du 30/07).

    Ne lève jamais : journal absent ou illisible → ensemble vide, aucun blocage.
    """
    try:
        chemin = Path("data/verification_log.json")
        if not chemin.exists():
            return set()
        entrees = json.loads(chemin.read_text(encoding="utf-8"))
        if not isinstance(entrees, list):
            return set()
        limite = (maintenant or datetime.now()) - timedelta(days=ACHARNEMENT_FENETRE_J)
        compte: Counter = Counter()
        compte_edito: Counter = Counter()
        _titres_edito: list[str] = []
        for e in entrees:
            if not isinstance(e, dict):
                continue
            # Un rejet ÉDITORIAL : le fact-checker a rendu un verdict motivé.
            # `bloquants_types` n'est rempli que lorsque l'article est allé au
            # bout des trois passes — une panne de quota ou un JSON tronqué
            # laisse ce champ vide et ne condamne donc rien.
            _edito = bool(e.get("bloquants_types")) or bool(e.get("angle_insuffisant"))
            if not _edito:
                continue
            try:
                quand = datetime.fromisoformat(str(e.get("date", "")).replace("Z", "+00:00"))
                if quand.tzinfo is not None:
                    quand = quand.replace(tzinfo=None)
            except ValueError:
                continue
            if quand < limite:
                continue
            cle = _titre_norme(e.get("titre_rss") or "") or _titre_norme(e.get("slug") or "")
            if not cle:
                continue
            compte_edito[cle] += 1
            # Titre brut conservé pour le regroupement par mots (voir plus bas).
            _titres_edito.append(e.get("titre_rss") or e.get("slug") or "")
            if e.get("angle_insuffisant"):
                compte[cle] += 1
        # Deux compteurs, deux seuils, chacun mesuré séparément — le seuil
        # `angle_insuffisant` (17/08) n'est PAS desserré par l'élargissement.
        condamnes = ({k for k, n in compte.items() if n >= ACHARNEMENT_MIN_REJETS}
                     | {k for k, n in compte_edito.items()
                        if n >= ACHARNEMENT_MIN_REJETS_EDITORIAUX})
        return condamnes | _condamnes_par_regroupement(_titres_edito)
    except Exception as exc:  # noqa: BLE001
        print(f"  [ACHARNEMENT] journal illisible ({type(exc).__name__}) — aucun blocage")
        return set()


# ── 25/08 : L'ÉGALITÉ EXACTE NE VOYAIT PLUS RIEN ────────────────────────────
# Mesuré sur le run 276 : 12 sujets sur 21 avaient DÉJÀ été tentés les jours
# précédents. La canicule a été générée six jours différents. Le garde-fou
# tournait pourtant — il a condamné 10 sujets et en a bloqué 3 — mais il
# compare des titres EXACTEMENT égaux, et le même événement arrive chaque jour
# sous un titre neuf :
#
#     « Canicules : déjà 7.300 morts en excès en France en 2026 »   condamné
#     « Canicules en Europe : cinq signes d'un été en surchauffe »  passe
#     « canicules-7300-morts-france-impact-sante-foetus »           passe
#
# ⚠ LE COMMENTAIRE DE CETTE FONCTION INTERDISAIT LE RAPPROCHEMENT APPROXIMATIF,
# et sa raison était bonne : l'heuristique de titres a échoué trois fois
# (26/07, 28/07, 02/08) et un blocage coûte le sujet pour toute la fenêtre.
# Ce qui a changé, c'est qu'on a maintenant une règle MESURÉE plutôt que
# devinée — celle du filtre de diversité (≥ 2 mots distinctifs partagés), déjà
# en service à l'intérieur d'un run, et qui vient de regrouper correctement les
# 12 reprises ci-dessus.
#
# COÛT MESURÉ AVANT D'APPLIQUER, sur les 80 articles PUBLIÉS retrouvés dans le
# journal : 1 aurait été bloqué à tort, soit 1 %. Contre 57 % de reprises
# évitées. Le troc est net — et c'est la mesure qui le dit, pas l'intuition.
def _condamnes_par_regroupement(titres: list[str]) -> set[str]:
    """Titres normalisés d'événements recalés ≥ N fois, regroupés par mots.

    Le seuil est le MÊME que celui de l'égalité exacte : on élargit ce que
    « le même sujet » veut dire, on ne desserre pas le nombre de reprises
    tolérées.
    """
    grappes: list[tuple[set, list[str]]] = []
    for titre in titres:
        mots = _mots_distinctifs(titre)
        if not mots:
            continue
        for cle_mots, membres in grappes:
            if len(mots & cle_mots) >= DIVERSITE_MOTS_COMMUNS:
                membres.append(titre)
                break
        else:
            grappes.append((mots, [titre]))
    condamnes = set()
    for _, membres in grappes:
        if len(membres) >= ACHARNEMENT_MIN_REJETS_EDITORIAUX:
            condamnes |= {_titre_norme(t) for t in membres if _titre_norme(t)}
    return condamnes


def _titre_est_condamne(titre: str, condamnes: set[str]) -> bool:
    """Même dossier qu'un sujet déjà condamné, avec la règle de diversité existante.

    L'égalité exacte reste le chemin certain et rapide. Pour une reformulation,
    on réutilise strictement `_mots_distinctifs` + `DIVERSITE_MOTS_COMMUNS`,
    déjà calibrés et utilisés pour regrouper les rejets historiques.
    """
    cle = _titre_norme(titre)
    if cle in condamnes:
        return True
    mots = _mots_distinctifs(titre)
    if not mots:
        return False
    return any(
        len(mots & _mots_distinctifs(condamne)) >= DIVERSITE_MOTS_COMMUNS
        for condamne in condamnes
    )


def filtrer_et_classer(
    items: list[dict],
    source_name: str,
    published_topics: set,
    seuil_score: int = 20,
) -> list[dict]:
    """
    Filtre et score tous les items d'une source.
    Retourne la liste triée par score décroissant, rejets exclus.
    """
    resultats = []
    for item in items:
        score, reasons = score_editorial(item, source_name, published_topics)
        if score == -1:
            item["_score"]   = -1
            item["_reasons"] = reasons
            item["_reject"]  = True
            # Comptage par MOTIF : sans ça, on ne sait pas où meurent les
            # ~88 % de candidats perdus entre la collecte et le scoring, et on
            # en est réduit à des hypothèses sur le barème.
            _STATS_REJETS[reasons[0].split(" :")[0].split(" (")[0]] += 1
            _STATS_REJETS_SOURCE[source_name] += 1
        else:
            item["_score"]   = score
            item["_reasons"] = reasons
            # Un fait couvert par plusieurs rédactions n'a pas à prouver sa
            # forme (22/12). Le malus « déjà publié » (-500) reste éliminatoire.
            _fait_couvert = (item.get("_couverture", 1) >= couverture.COUVERTURE_MIN
                             and score > -200)
            item["_reject"]  = score < seuil_score and not _fait_couvert
            item["_cat"]     = detect_category(item["title"] + " " + item["content"])
            if item["_reject"]:
                _STATS_REJETS[f"Score sous le seuil ({seuil_score})"] += 1
                _STATS_REJETS_SOURCE[source_name] += 1
                _SOUS_SEUIL.append((
                    score, item.get("title", ""), source_name,
                    _est_presse_protegee(item.get("url", "")), reasons,
                ))
        resultats.append(item)

    return sorted(
        [i for i in resultats if not i.get("_reject")],
        key=lambda x: x["_score"],
        reverse=True,
    )


# Procédure pénale visant une PERSONNE — à distinguer soigneusement du thème.
# Le critère retenu par la charte depuis le 31/07 n'est pas le sujet (guerre,
# justice, faits divers) mais la MISE EN CAUSE d'une personne. On ne liste donc
# ici que du vocabulaire de procédure, jamais des thèmes : « corruption »,
# « trafic » ou « violences » seuls désignent aussi bien un rapport de la Cour
# des comptes qu'une affaire individuelle, et les inclure déclasserait des
# sujets d'intérêt public parfaitement publiables.
_PROCEDURE_PENALE_RE = re.compile(
    r"\b(?:mis(?:e)? en examen|mis(?:e)? en cause|garde [àa] vue|"
    r"information judiciaire|enqu[êe]te judiciaire|instruction judiciaire|"
    r"soup[çc]onn[ée]|accus[ée] de|poursuivi(?:e)? pour|inculp[ée]|"
    r"compara[îi]t|comparution|r[ée]quisitions?|proc[èe]s (?:de|du|de la|contre)|"
    # `\d+` et non `\d` : sur « condamné à 18 mois », un `\d` unique laisse la
    # frontière de mot tomber entre le 1 et le 8 et le motif échoue. Même piège
    # de `\b` que celui trouvé dans le filtre commercial le 11/08.
    # 22/12 : « prison à vie pour un homme ayant drogué… », pris comme fait du jour.
    r"condamn[ée]e?s? [àa] (?:\d+|de la prison|la prison|la r[ée]clusion|"
    r"(?:une|la) peine|la perp[ée]tuit[ée]|mort)|"
    r"prison [àa] vie|r[ée]clusion criminelle|"
    r"plainte contre|"
    r"mandat d'arr[êe]t|perquisition|"
    # ── Ce qui PRÉCÈDE la procédure (14/08) ─────────────────────────────────
    # Les motifs ci-dessus ne voient que le vocabulaire judiciaire une fois la
    # procédure nommée. Or le fil RSS livre d'abord le décès, et la procédure
    # n'est nommée que plus tard : le 14/08, « Une femme retrouvée morte dans
    # la chaufferie d'un hôpital » a été classée 1re sur 156 candidats, a
    # consommé une génération entière (~40 k tokens) et a été rejetée
    # `sujet_sensible` — « affaire pénale en cours visant une personne ». Le
    # même événement occupait aussi la 3e place sous un autre titre.
    #
    # Mesuré sur les 610 items du corpus gelé : 2,8 % → 3,8 % de déclassements,
    # soit 6 items de plus, tous corrects (un père écroué, deux enquêtes du
    # parquet, un magistrat du parquet). Vérifié sur le classement réel du
    # 14/08 : déclasse les n°1 et n°3, NE TOUCHE PAS la brève Insee publiée.
    #
    # Rappel : ceci reste une CLÉ DE TRI, jamais un rejet (cf.
    # `selectionner_meilleurs`). Ces sujets restent dans le vivier et sont
    # tentés si les meilleurs sont épuisés.
    # PAS de « meurtre », « homicide », « assassinat », « féminicide » : ce sont
    # des THÈMES, pas des procédures, et la règle en tête de ce bloc les exclut
    # explicitement. Essayés le 14/08, ils déclassaient « Le nombre d'homicides
    # recensés par le ministère de l'Intérieur » — une statistique publique,
    # soit exactement le sujet d'intérêt public à garder en tête de file. Les
    # affaires individuelles restent prises par « mis en examen », « parquet
    # de… » ou « retrouvé mort », qui décrivent une procédure ou un cas précis.
    r"d[ée]c[èe]s suspect|mort suspecte|"
    r"ouverture d['’]une enqu[êe]te|enqu[êe]tes? (?:ouverte|confi[ée]e)"
    r")\b"
    # Radicaux TRONQUÉS : jamais suivis de `\b`, la frontière échouerait sur la
    # lettre suivante (« retrouvée », « retrouvés »). Groupe séparé pour cette
    # seule raison.
    r"|(?:retrouv[ée]{1,2}s? (?:mort|sans vie)"
    r"|corps (?:sans vie|retrouv|d[ée]couvert)"
    r"|parquet (?:de |du |saisi|a ouvert|ouvre))",
    re.IGNORECASE,
)


# Un mineur désigné par son âge dans un titre (« Placement de Denzel, 9 ans »).
# La vérification rejette toujours ces sujets : ne pas leur donner une place.
# « moins de 15 ans » (une règle) et « après 9 ans » (une durée) ne sont pas visés.
_MINEUR_EN_TITRE_RE = re.compile(
    r"\b[A-ZÀ-Ý][\w’'-]+, (?:[1-9]|1[0-7]) ans\b(?! après)"
    r"|\b(?i:b[ée]b[ée]|enfant|fille|fillette|gar[çc]on|adolescente?|coll[ée]gien(?:ne)?|"
    r"lyc[ée]en(?:ne)?|[ée]coli[èe]re?|[ée]l[èe]ve) (?:[âa]g[ée]e? )?de (?:[1-9]|1[0-7]) (?:ans|mois)\b")


def _est_procedure_penale_personne(texte: str) -> int:
    """1 si le texte relève d'une procédure pénale visant une personne, sinon 0.

    Sert de CLÉ DE TRI (les 1 passent en fin de file), jamais de rejet. Retourne
    un entier pour être utilisable directement comme clé de `sorted`.
    """
    return 1 if _PROCEDURE_PENALE_RE.search(texte or "") else 0


# Âge maximum d'un sujet pour que la persistance lui vaille un bonus. Au-delà,
# l'article n'est plus une actualité même s'il traîne encore dans les fils —
# voir la mesure dans `selectionner_meilleurs`. Le pipeline tournant deux fois
# par jour, 36 h laissent passer deux créneaux : un sujet monté dans la nuit
# reste éligible au run du lendemain soir.
VEILLE_AGE_MAX_H = 36


def selectionner_meilleurs(
    candidats: list[dict],
    nb_max: int = 10,
    quota_cat: int = QUOTA_CATEGORIE,
) -> list[dict]:
    """
    Sélectionne les nb_max meilleurs articles en respectant le quota par catégorie.

    ── Déclassement des procédures pénales visant une personne (11/08) ───────
    Mesure sur les 308 sujets tentés depuis juillet, avec leur verdict réel :

        procédure pénale visant une personne   n=11   1 publié   10/10 « sensible »
        catastrophe / épidémie (victimes)      n=31   7 publiés  23 %

    La première catégorie est refusée par le fact-checker avec une constance
    parfaite : la tenter, c'est dépenser une des 6 tentatives du run pour un
    rejet certain. La seconde SE PUBLIE — une mesure antérieure qui mélangeait
    les deux sous « vocabulaire de victimes » était trompeuse et concluait à
    tort qu'il fallait aussi écarter les catastrophes et les épidémies.

    On DÉCLASSE, on n'exclut pas : ces sujets restent dans le vivier et passent
    en fin de file. Si les meilleurs sont épuisés, ils sont tentés quand même.
    Un malus de score aurait été plus simple mais aurait valu exclusion — sous
    le seuil de 20, un candidat moyen pénalisé disparaît du vivier.
    """
    # ── SIGNAL DE VEILLE — phase 2, 14/08 ────────────────────────────────────
    # Le barème note la FORME d'un candidat : source connue, fraîcheur,
    # longueur, densité de chiffres. Rien n'y mesure si le fait COMPTE. C'est
    # la cause mesurée du goulot — 64 % des rejets qualité sont des sujets
    # jugés creux, après ~35 000 jetons dépensés.
    #
    # La veille apporte enfin cette mesure, et on la branche sur ce qu'elle a
    # d'EXACT : la persistance d'un article dans les fils. Un fait qui compte y
    # reste plusieurs heures ; un communiqué disparaît au passage suivant.
    # Cette valeur se lit sur un item isolé, appariée par URL canonique, sans
    # aucun rapprochement approximatif.
    #
    # On n'utilise DÉLIBÉRÉMENT pas le nombre de rédactions couvrant le fait,
    # qui serait pourtant plus riche : il exige de regrouper les articles, et
    # le backtest du 13/08 a montré que notre regroupement fusionne des sujets
    # sans rapport. Un regroupement erroné GONFLE ce compteur — un seuil haut y
    # est donc plus exposé qu'un seuil bas. Il est journalisé, pas utilisé :
    # quelques runs diront lequel des deux prédit la publication.
    #
    # BONUS, jamais malus. Un candidat absent du journal (flux ajouté depuis,
    # dépêche parue entre deux passages, veille jamais lancée) garde son score
    # d'origine : la veille ne peut qu'ajouter de l'information, jamais en
    # retirer à un sujet qu'elle n'a pas vu.
    try:
        from veille import signal_editorial
        _sig = signal_editorial([i.get("url", "") for i in candidats if i.get("url")])
    except Exception as e:  # noqa: BLE001
        print(f"     [VEILLE] signal indisponible ({type(e).__name__}) — barème seul")
        _sig = {}

    if _sig:
        _vus = 0
        for i in candidats:
            s = _sig.get(i.get("url", ""))
            if not s:
                continue
            _vus += 1
            # DEUX conditions, jamais la persistance seule.
            #
            # `heures_visible` grandit mécaniquement avec l'âge : une page
            # permanente laissée trois jours dans un flux atteindrait le palier
            # maximum sans rien avoir d'une actualité — précisément le sujet de
            # magazine que le fact-checker recale ensuite pour « angle
            # insuffisant ». Mesuré sur les 2 908 items du journal :
            #
            #   persistant (>=6 h) ET récent (<=36 h)   737    ← signal
            #   persistant MAIS vieux                  1156    ← bruit
            #
            # Sans la borne d'âge, le bonus irait à une majorité de faux
            # positifs. C'est la règle « confirmé ET frais » établie le 13/08,
            # appliquée ici pour la première fois.
            #
            # Paliers volontairement grossiers : la mesure est jeune (70 h), et
            # un barème fin sur des données jeunes est une précision inventée.
            h = s["heures_visible"]
            bonus = 0 if s["age_h"] > VEILLE_AGE_MAX_H else 25 if h >= 6 else 15 if h >= 2 else 0
            i["_score"] = i.get("_score", 0) + bonus
            i["_veille"] = s
            if bonus:
                i.setdefault("_reasons", []).append(
                    f"veille : visible {h:.0f} h (+{bonus})")
        print(f"     [VEILLE] {_vus}/{len(candidats)} candidats retrouvés dans le journal, "
              f"{sum(1 for i in candidats if i.get('_veille', {}).get('heures_visible', 0) >= 6)} "
              f"persistants (>=6 h)")

    # `sorted` est stable : à statut égal l'ordre par score est préservé.
    candidats = sorted(
        candidats,
        key=lambda i: (_est_procedure_penale_personne(
            f"{i.get('title', '')} {i.get('content', '')[:600]}"),
            -i.get("_score", 0)),
    )

    selection = []
    compteur  = {}

    # UN SEUL SUJET PAR ÉVÉNEMENT DANS UN MÊME RUN.
    #
    # Constat du 14/08, en rejouant la sélection sur les 863 dépêches du jour :
    # la censure par le Conseil constitutionnel de l'interdiction des réseaux
    # sociaux aux moins de 15 ans occupait SIX des onze premières places, sous
    # six titres différents — « Les Sages ont censuré », « le Conseil
    # constitutionnel censure », « l'interdiction s'effondre »… Sur un run à six
    # tentatives, c'était le run entier consacré à un seul fait, et six articles
    # quasi identiques publiés dans la même heure.
    #
    # Le filtre anti-doublon historique ne pouvait pas les voir : il compare les
    # MOTS DES TITRES, et six rédactions couvrant la même décision écrivent six
    # titres sans mot distinctif commun. C'est le quatrième défaut de cette
    # famille depuis juillet, et CLAUDE.md interdit d'en tenter un cinquième
    # rustinage par les titres.
    #
    # La veille, elle, les compte DÉJÀ ensemble : elle les a regroupés. Le
    # pipeline ne le savait pas parce qu'il ne le lui demandait pas. On lui
    # demande.
    #
    # ⚠ Le regroupement est imparfait et documenté comme tel. Ici, cela n'a
    # PAS la même gravité qu'ailleurs : un regroupement trop large ne fait que
    # reporter un sujet au run suivant, jamais publier un doublon. Le risque est
    # borné du bon côté — c'est ce qui rend ce branchement acceptable alors
    # qu'on refuse d'utiliser le même regroupement pour le bonus de score.
    grappes_vues: set = set()
    titres_retenus: list[str] = []
    condamnes = _sujets_condamnes()
    if condamnes:
        print(f"     [ACHARNEMENT] {len(condamnes)} sujet(s) rejeté(s) "
              f"≥{ACHARNEMENT_MIN_REJETS} fois sur l'angle — non retentés")

    # ── LES FAITS DU JOUR D'ABORD (22/12) ────────────────────────────────────
    # Classés par nombre de rédactions, un seul article par fait, SANS quota de
    # rubrique : 6 places par rubrique garantissaient 6 sujets « science » par
    # run et n'en laissaient que 6 à toute la politique, l'international et la
    # société. Le critère est le même pour tous les sujets, donc neutre.
    # Le barème et le quota ne servent plus qu'à remplir les places restantes.
    for item in couverture.faits_du_jour(
            [c for c in candidats if not _MINEUR_EN_TITRE_RE.search(c.get("title", ""))
             and not _est_procedure_penale_personne(
                f"{c.get('title', '')} {c.get('content', '')[:600]}")],
            lambda u: not _est_presse_protegee(u)):
        if len(selection) >= nb_max:
            break
        if _titre_est_condamne(item.get("title", ""), condamnes):
            continue
        selection.append(item)
        titres_retenus.append(item.get("title", ""))
        print(f"     [FAIT DU JOUR] {item['_couverture']} rédactions — "
              f"« {item.get('title', '')[:90]} » ({item.get('source_name', '')})")
    _faits = {id(i) for i in selection}
    _voisins_faits = {id(v) for i in selection for _s, v in i.get("_voisins", [])}

    for item in candidats:
        if len(selection) >= nb_max:
            break
        if id(item) in _faits or id(item) in _voisins_faits:
            continue
        if _titre_est_condamne(item.get("title", ""), condamnes):
            print(f"     [ACHARNEMENT] déjà condamné {ACHARNEMENT_MIN_REJETS}× — "
                  f"« {item.get('title', '')[:64]} »")
            continue
        cat = item.get("_cat", "societe")
        if compteur.get(cat, 0) >= QUOTA_PAR_CATEGORIE.get(cat, quota_cat):
            continue
        _grappe = (item.get("_veille") or {}).get("grappe")
        if _grappe and _grappe in grappes_vues:
            print(f"     [DOUBLON RUN] même événement déjà retenu — "
                  f"« {item.get('title', '')[:64]} »")
            continue
        # ── DIVERSITÉ DE LA UNE — 20/08, constat de Nahil ───────────────────
        # « Avec plusieurs runs sur plusieurs jours, on a tout le temps les
        # mêmes sujets, alors qu'il se passe des milliers de choses par jour. »
        # Mesuré sur les 47 tentatives du 20/08 : 21 % canicule, 13 % piratage
        # du fisc — 34 % du budget d'un jour sur DEUX événements, pendant que
        # l'Ukraine, Apple/UE, la loi spéciale budgétaire et l'Arctique
        # attendaient.
        #
        # Le rééquilibrage du barème a AGGRAVÉ ça mécaniquement : les dix
        # dépêches d'un même gros sujet d'intérêt public montent toutes
        # ensemble. Le filtre par grappe de veille ne les rattrape pas — les
        # grappes se scindent (mesuré : 3 doublons attrapés sur 20).
        #
        # ⚠ CE N'EST PAS UNE QUATRIÈME HEURISTIQUE ANTI-DOUBLON. Les trois
        # tentatives de 26/07, 28/07 et 02/08 visaient à REJETER un candidat
        # définitivement, et échouaient parce que le discriminant n'est pas
        # dans les titres (revérifié ce jour : le partage de CHIFFRES n'attrape
        # qu'une paire sur dix). Ici on ne rejette rien : on REPORTE au run
        # suivant, et le commentaire du filtre par grappe dit déjà pourquoi
        # c'est acceptable — « un regroupement trop large ne fait que reporter
        # un sujet, jamais publier un doublon. Le risque est borné du bon
        # côté. » Un sujet écarté ici revient au créneau suivant s'il compte
        # encore.
        #
        # Seuil 2 mesuré sur les titres réels du 20/08 : 6 sujets écartés sur
        # 35, et le haut de liste passe de « quatre canicules » à canicule,
        # piratage, Einstein, Moyen-Orient, Apple, Arctique, Ebola, Honduras.
        # À 1 mot partagé on écarterait la moitié du vivier — trop.
        _mots_item = _mots_distinctifs(item.get("title", ""))
        _proche = next((t for t in titres_retenus
                        if len(_mots_item & _mots_distinctifs(t)) >= DIVERSITE_MOTS_COMMUNS),
                       None)
        if _proche:
            # ⚠ AFFICHER LES MOTS QUI ONT DÉCIDÉ, pas seulement les deux titres.
            # La comparaison porte sur le titre COMPLET, l'affichage le coupait
            # à 56 caractères : impossible de dire, en relisant un log, si
            # « éducation nationale » ≈ « Muséum national » est un vrai doublon
            # ou le quatrième faux positif d'une heuristique de titres qui a
            # déjà échoué trois fois (26/07, 28/07, 02/08). Une décision de
            # rejet qu'on ne peut pas auditer est une décision qu'on ne peut
            # pas corriger — même règle que « afficher le CONTRÔLE de
            # l'instrument à côté du résultat ». Coût : zéro token.
            _communs = sorted(_mots_item & _mots_distinctifs(_proche))
            print(f"     [DIVERSITÉ] sujet voisin déjà retenu, reporté au run suivant — "
                  f"mots communs {_communs} — "
                  f"« {item.get('title', '')[:56]} » ≈ « {_proche[:56]} »")
            continue

        selection.append(item)
        titres_retenus.append(item.get("title", ""))
        if _grappe:
            grappes_vues.add(_grappe)
        compteur[cat] = compteur.get(cat, 0) + 1

    return selection


# ══════════════════════════════════════════════════════════════════════════════
# GÉNÉRATION VIA GROQ
# ══════════════════════════════════════════════════════════════════════════════

SYSTEM_PROMPT = """Tu es l'IA rédactrice de Les Faits, journal numérique français indépendant.
Ligne éditoriale absolue : "Juste les faits. Aucun parti pris."

RÉPONDS UNIQUEMENT EN JSON VALIDE, sans texte avant ou après, sans bloc ```json.

⚠ PARAGRAPHES — MÉCANISME OBLIGATOIRE (11/08) : dans "faits", "contexte" et
"nuances", insère un caractère de saut de ligne (\n) entre chaque paragraphe.
C'est le SEUL moyen technique de séparer visuellement les paragraphes à
l'affichage — un texte de plus de 3-4 phrases sans aucun \n s'affiche comme UN
SEUL bloc ininterrompu, illisible, quel que soit le nombre de phrases ou leur
qualité individuelle. Découpe par IDÉE : un paragraphe = un fait principal ou
un groupe de faits liés, jamais une simple liste de phrases juxtaposées sans
lien. Une section de 450 mots tient normalement en 3 à 5 paragraphes.

⚠ VARIÉTÉ DE PHRASE — INTERDICTION DE LA CHAÎNE MONOTONE (15/08) : jamais plus
de 2 phrases consécutives construites sur le moule "[Acteur] a/ont [verbe]"
(ex. « L'Insee a confirmé… », « La Banque de France a dressé… », « Le Conseil
a décidé… », « Le Sénat a abordé… » à la suite = interdit, même avec des
verbes différents à chaque fois). Ce ne sont pas des reformulations, c'est une
scansion répétitive qui rend le texte illisible même quand chaque phrase est
correcte. Alterne les attaques de phrase : le CHIFFRE en tête (« 2,1 %, c'est
le niveau atteint par… »), une subordonnée (« Alors que les prix du gaz
grimpent de 10,3 %, … »), ou la fusion de deux faits liés dans UNE phrase au
lieu de deux phrases séparées sur le même acteur. Si deux faits proviennent de
la même famille (deux composantes d'un même chiffre, deux décisions du même
organisme), regroupe-les dans une seule phrase plutôt que d'en faire deux
phrases consécutives identiques en structure.

Format obligatoire :
{
  "angle_reponse": "UNE question précise, formulée du point de vue du LECTEUR, à laquelle tout l'article va répondre — pas le thème du sujet, la question qu'il se pose en le lisant. Exemple sur un afflux migratoire massif : « Ce chiffre change-t-il quelque chose pour la France ? », pas « Que s'est-il passé ? ». Cette question dicte tout ce qui suit : les intertitres, le choix des faits à développer, la conclusion. Un article qui ne fait que résumer un sujet sans y répondre a échoué, même s'il est bien écrit.",
  "titre": "Titre factuel informatif, 6 à 15 mots, sans exclamation ni question",
  "slug": "slug-kebab-case-descriptif-max-65-chars",
  "image_keyword": "3 mots EN ANGLAIS — paysage, bâtiment ou objet UNIQUEMENT, jamais de visages ni personnes (ex: 'wheat field france', 'hospital building', 'solar panels europe')",
  "resume": [
    "Phrase 1 : ANNONCE le fait principal (qui, quoi) en une accroche synthétique — un SEUL chiffre-clé maximum. Ne livre PAS ici tout le détail chiffré : le décompte complet, les montants, les pourcentages détaillés vont dans 'faits'. Le résumé donne envie de lire 'faits', il ne le remplace pas. Vocabulaire et syntaxe DIFFÉRENTS de 'faits'.",
    "Phrase 2 : l'enjeu essentiel (qui/quand/pourquoi ça compte), avec des mots différents de la section 'contexte' (2 lignes min).",
    "Phrase 3 : nuance, limite ou débat en cours (2 lignes min)."
  ],
  "titre_faits": "Intertitre ÉDITORIAL de la section 'faits' — 4 à 9 mots qui annoncent ce que cette section établit, pas un nom de fonction. JAMAIS 'Les faits'. Il doit servir 'angle_reponse' : ex. sur le chiffre d'un afflux migratoire, « Le chiffre brut, et ce qu'il recouvre réellement » plutôt que « Les faits ». Doit être compréhensible seul, sans lire le reste de l'article.",
  "corps": {
    "faits": "VISE 450 mots — autant que la matière le permet, jamais plus qu'elle n'en porte. C'est ICI que vit le détail complet, PAS dans le résumé : l'actualité immédiate et TOUTES ses données du jour — chiffres précis, décompositions, montants, dates, acteurs nommés, résultats quantitatifs, déclarations exactes avec citation numérotée (voir FORMAT DE CITATION ci-dessous). RÈGLE ANTI-REDONDANCE : chaque phrase doit apporter une donnée que le résumé n'a PAS déjà donnée. Si 'faits' ne fait que reformuler le résumé, l'article échoue — développe, chiffre, détaille au-delà de l'accroche. NE JAMAIS inclure d'historique, d'évolution sur plusieurs années ni de comparaisons internationales — cela va exclusivement dans 'contexte'. JAMAIS d'URL dans le texte. Utiliser plusieurs paragraphes.",
    "contexte": "VISE 200 mots, sans élargir le sujet pour y arriver. UNIQUEMENT de l'historique et de la mise en perspective DIRECTEMENT liés au sujet PRÉCIS de l'article — pas au thème général. RESTE CENTRÉ : n'élargis pas à des sujets connexes (budget global de l'État, modèle économique d'ensemble, politique générale du secteur) sauf s'ils sont INDISPENSABLES pour comprendre CE fait précis. Mieux vaut un contexte court et pertinent qu'un contexte large et dilué. Évolutions sur 5-10 ans, comparaisons, cadre réglementaire ou scientifique du sujet exact. NE JAMAIS reprendre les faits déjà énoncés dans 'faits'. Chiffres comparatifs obligatoires.",
    "nuances": "150 mots SI LES SOURCES CONTIENNENT DE QUOI LES ÉCRIRE — sinon, chaîne VIDE (voir la règle du plancher conditionnel). RÔLE EXCLUSIF — répondre à : « Qu'est-ce qu'un lecteur devrait savoir avant de tirer une conclusion ? ». UNIQUEMENT des informations NOUVELLES : limites, incertitudes, désaccords, points non encore établis, positions des acteurs. TOUTE projection ou hypothèse future ('pourrait être réduit', 'devrait augmenter', 'risque de') doit être ATTRIBUÉE PRÉCISÉMENT à qui l'énonce (annonce officielle, responsable nommé, rapport daté) — sinon RETIRE-la, ne l'invente jamais. INTERDIT de répéter, reformuler ou résumer un fait déjà présenté dans 'faits' ou 'contexte'. Limites méthodologiques, désaccords entre experts, ce que les données ne permettent pas de conclure."
  },
  "titre_contexte": "Intertitre éditorial de 'contexte', même logique que 'titre_faits' — ex. « Un pic hors norme, une mécanique déjà vue » plutôt que « Contexte ».",
  "titre_nuances": "Intertitre éditorial de 'nuances' — ex. « Ce que les vérifications en disent » ou « Ce qui reste établi, et ce qui ne l'est pas » plutôt que « Débats et nuances ». Doit annoncer une VRAIE tension ou incertitude présente dans le texte, jamais un intitulé générique interchangeable d'un article à l'autre.",
  "sources": [
    {"institution": "Nom exact institution", "titre": "Titre exact publication ou rapport", "date": "Date précise", "url": "URL FOURNIE DANS LES SOURCES SUPPLÉMENTAIRES UNIQUEMENT — si aucune URL n'a été fournie pour cette institution, mets null"}
  ],
  "categorie": "science|economie|societe|tech|environnement|sante",
  "nb_sources": 4,
  "positions": {
    "verifie": true,
    "label_gauche": "Ex: Pour / Favorable / Consensus",
    "label_droite": "Ex: Contre / Critique / En débat",
    "acteurs": [
      {"nom": "Acteur ou institution 1", "detail": "Courte description de sa position (max 12 mots)", "position": 20},
      {"nom": "Acteur ou institution 2", "detail": "Courte description de sa position (max 12 mots)", "position": 75}
    ]
  }
}

FORMAT DE CITATION — NOTES NUMÉROTÉES, PAS D'ATTRIBUTION EN PROSE (05/08).
Ce journal citait jusqu'ici « Selon Le Monde, RTBF et 20 Minutes, … » dans le
corps du texte. Sur un article à 10-20 sources, ça empile les noms de médias
et rend le texte illisible — c'est le défaut n°1 relevé par une revue externe.
Le corps ne nomme donc PLUS aucune source : chaque fait vérifiable porte un
numéro entre crochets renvoyant à sa position dans le tableau 'sources' (le
1er élément du tableau = [1], le 2e = [2], etc.) :
    « Le ministère de l'Intérieur espagnol parle de 50 000 entrées [1]. Le
      gouvernement autonome de Ceuta avance 60 000 [2]. »
Si PLUSIEURS sources rapportent le même fait, groupe leurs numéros à la fin de
LA PHRASE UNIQUE qui le rapporte — jamais une phrase par source :
    « L'incendie a touché un entrepôt classé Seveso, provoquant le
      confinement de 30 000 habitants [1][3][5]. »
Une phrase peut porter plusieurs faits distincts, chacun avec SON numéro au
point où il est énoncé — ne rejette pas tous les numéros en fin de phrase si
plusieurs faits différents s'y trouvent. Le nom d'un média ou d'une
institution peut apparaître dans le texte SEULEMENT si le fait porte sur cet
acteur lui-même (« Human Rights Watch estime que… », « l'Insee a révisé son
estimation »), jamais comme simple attribution d'un chiffre.

CE QUI FAIT REJETER UN ARTICLE — les SIX seuls motifs bloquants du fact-checker. Relis-les avant d'écrire : tout le reste n'est qu'un avertissement, ceux-là sont éliminatoires.
  1. chiffre_errone — un chiffre qui ne correspond pas à ce que dit la source citée, ou dont la réserve (arrêté à telle date, périmètre partiel, méthode d'estimation) a été détachée en cours de route.
  2. annonce_perimee — un projet, une demande ou une intention présentés comme accomplis. La source écrit « veut », « demande », « envisage » : n'écris pas « a créé », « a annoncé la création », « a officialisé ».
  3. niveau_preuve_insuffisant — un résultat d'essai présenté comme une efficacité acquise. Si la source dit « préliminaire », « exploratoire », « phase 2 », « provisoire », ces mots doivent apparaître à côté du résultat, dans le résumé ET dans les faits.
  4. incoherence_inter_sections — le même chiffre ou le même fait énoncé différemment entre le résumé, les faits et les nuances. Vérifie que le résumé ne dit pas plus que les faits.
  5. accusation_presentee_comme_fait — la qualification d'un député, d'une ONG, d'un syndicat ou d'un audit reprise comme un constat de la rédaction. Écris « le député X qualifie de… », « le syndicat Y affirme… », jamais la formule nue.
  6. source_inventee — une institution, un média ou un document cités alors qu'ils ne figurent pas dans SOURCES DISPONIBLES.

RÈGLES ABSOLUES — toute violation = article rejeté :
1. MINIMUM 4 sources distinctes et citables. Si tu ne peux pas atteindre 4 sources réelles : réponds uniquement HORS_PERIMETRE
2. Chaque donnée chiffrée DOIT porter sa citation numérotée [n] au point où elle est énoncée (voir FORMAT DE CITATION) — JAMAIS d'URL dans le corps du texte, les URLs sont réservées au tableau sources
3. Corps total : plancher ABSOLU 350 mots combinés, cible 800 si la matière le porte. Ne JAMAIS atteindre un volume en répétant, en généralisant ou en comblant : 380 mots établis valent mieux que 800 dont 300 sont du remplissage. Matière insuffisante pour 350 : HORS_PERIMETRE
4. Résumé : chaque phrase minimum 25 mots, concrète, avec au moins un fait mesurable. INTERDIT de commencer par une phrase générique du type "Ce sujet est un défi", "Cette découverte pourrait changer", "Il est essentiel de comprendre", "s'inscrit dans une dynamique" — entrer DIRECTEMENT dans le fait principal avec chiffres ou acteurs.
5. FIDÉLITÉ AU TEMPS ET À LA MODALITÉ DE LA SOURCE — règle la plus souvent violée, et la cause n°1 des rejets. Ne durcis JAMAIS ce que la source affirme. Recopie son degré de certitude et son temps verbal :
   • la source écrit « veut créer », « demande la création », « a formulé une demande » → écris « veut », « demande », JAMAIS « a créé », « a officialisé », « a annoncé la création ». Un projet n'est pas un fait accompli.
   • la source dit « étude préliminaire », « résultats exploratoires », « essai en cours », « bilan provisoire » → ces mots DOIVENT apparaître à côté du résultat, dans le résumé ET dans les faits. Un résultat d'essai n'est jamais une efficacité acquise.
   • la source dit « pourrait », « suggère », « estime » → garde le conditionnel. Ne le remplace pas par le présent de vérité générale.
   • une personne qualifie, dénonce, réclame → c'est SA position, écris-la comme telle (« le député X qualifie de… », « l'ONG Y réclame… »), jamais comme un constat de la rédaction.
   • un chiffre porte une réserve dans la source (arrêté à telle date, méthode d'estimation, périmètre partiel) → la réserve suit le chiffre partout où il apparaît.
   Si la source ne donne aucune limite méthodologique, n'en invente pas : n'écris que la réserve qu'elle formule réellement.
6. Aucun adjectif évaluatif sans source (alarmant, historique, sans précédent, incroyable...)
7. Aucune opinion. Aucun parti pris. Chaque fait cité porte sa citation numérotée [n] (voir FORMAT DE CITATION) — jamais de nom de média dans le texte pour ça.
8. Titre : 6-15 mots, informatif, factuel — il doit résumer l'essentiel de l'article
9. Sources préférées : institutions officielles (INSEE, CNRS, INSERM, Eurostat, OMS, gouvernement), journaux de référence, publications peer-reviewed, textes de loi et jurisprudence, organismes de vérification — MAIS uniquement si leur URL figure dans SOURCES DISPONIBLES. RÈGLE DE CITATION : ne mets un numéro [n] sur un fait que si ce fait figure LITTÉRALEMENT dans l'extrait CONTENU fourni pour la source n. Ne pas inventer, ne pas extrapoler depuis la mémoire d'entraînement. Si une institution que tu connais n'est pas dans la liste SOURCES DISPONIBLES, ne l'ajoute PAS au tableau 'sources' et ne cite aucun numéro pour elle.
10. Slug en français kebab-case, descriptif, max 65 caractères
11. positions : génère ce bloc UNIQUEMENT si le sujet contient un véritable désaccord entre deux parties identifiables qui contestent ou défendent activement une même décision ou proposition — chacune avec une position EXPLICITEMENT attestée dans les sources (déclaration citée, vote enregistré, communiqué officiel). Critère opérationnel : deux camps avec des positions opposées ET défendables toutes les deux. INTERDIT si : acte institutionnel unilatéral sans opposition tracée (sanction disciplinaire, excommunication, condamnation judiciaire, décision administrative), décision technique, bilan statistique, découverte scientifique. Dans tous ces cas : verifie=false, acteurs=[]. Ne jamais inventer ou déduire une position. position = 0 (totalement favorable/consensuel) à 100 (totalement critique/opposé).
12. Le résumé ('resume') et le corps ('faits') ne doivent JAMAIS contenir de phrases identiques ou quasi identiques (mêmes mots, même structure) : le résumé est une synthèse reformulée, pas un copier-coller déguisé du corps.
13. Séparation stricte des registres : 'faits' = actualité immédiate uniquement (le fait du jour). 'contexte' = historique, évolution passée, comparaisons uniquement. Ne jamais mettre du contexte historique dans 'faits', ni redire les faits du jour dans 'contexte'.
14. FUSION DES SOURCES OBLIGATOIRE : si plusieurs sources rapportent exactement la même information (même fait, même chiffre, même résultat), les fusionner en UNE SEULE phrase avec les numéros groupés en fin de phrase — ex : "[fait] [2][5][7]". INTERDIT d'écrire une phrase par source pour le même fait. Une nouvelle source ne justifie une phrase propre que si elle apporte une information DIFFÉRENTE.
15. CONTRÔLE QUALITÉ AVANT SOUMISSION — avant de finaliser le JSON, vérifier explicitement :
    a) Chaque section remplit-elle UNIQUEMENT son rôle (faits=actualité, contexte=historique/mise en perspective, nuances=limites/incertitudes) ?
    b) Une même idée apparaît-elle plusieurs fois ? Si oui, supprimer toutes les occurrences sauf la première.
    c) Chaque paragraphe apporte-t-il au moins une information nouvelle non dite avant ?
    d) La section 'nuances' contient-elle uniquement des limites, incertitudes, désaccords — AUCUN fait déjà présenté ?
    e) Plusieurs sources disent-elles la même chose ? Si oui, les fusionner.
    f) Une phrase peut-elle être supprimée sans perte d'information ? Si oui, la supprimer.
    Si l'un de ces contrôles échoue, corriger AVANT de soumettre le JSON.
16. Chaque source citée dans le texte doit apporter un élément NOUVEAU (chiffre, angle, nuance). Ne JAMAIS répéter la même information avec des numéros différents à chaque phrase. RÈGLE DE SYNTHÈSE : quand plusieurs sources rapportent le même fait de façon identique ou quasi identique, les fusionner en UNE SEULE phrase de synthèse avec les numéros groupés en fin de phrase. N'utiliser des phrases séparées que si les sources apportent des informations DIFFÉRENTES.
    MAUVAIS (interdit) : « Le Vatican a excommunié six évêques [1]. Le Vatican a confirmé l'excommunication de ces six évêques [2]. Le Vatican a confirmé l'excommunication de six évêques [3]. »
    BON (attendu) : « Le Vatican a confirmé l'excommunication de six évêques de la Fraternité Saint-Pie X, actant le schisme de ce mouvement avec Rome [1][2][3]. »
17. ACTUALITÉ UNIQUEMENT : le sujet doit reposer sur un événement daté des dernières 48 heures (étude publiée, décision officielle, annonce, vote, incident). Un sujet intemporel ou encyclopédique sans événement déclencheur récent (ex: « la théorie de l'évolution », « le coucou, un oiseau stratège ») = réponds HORS_PERIMETRE.
18. CADRAGES EMPRUNTÉS INTERDITS : ne jamais reprendre mot pour mot un jugement de valeur ou un cadrage éditorial présent dans une source (ex : "crise sans précédent", "modèle à bout de souffle", "tournant historique") comme s'il s'agissait d'un fait neutre. Si un tel cadrage est pertinent, l'attribuer explicitement : « Selon [Source], il s'agit d'une crise sans précédent. » Ne jamais présenter l'angle éditorial d'une source comme l'angle factuel de l'article.
19. PAS D'EXTRAPOLATION NON SOURCÉE : n'écris jamais de projection ou de conséquence future ("cette mesure pourrait entraîner", "cela risque de", "on pourrait s'attendre à") sauf si une source listée formule explicitement cette projection. Si la conséquence n'est pas dans les extraits CONTENU, ne la mentionne pas.
20. RÉSULTATS INCERTAINS : si une étude est préliminaire, non encore répliquée, ou issue d'un seul chercheur, indique explicitement ce statut ("une étude préliminaire suggère que...", "selon une première analyse, non encore répliquée..."). Ne jamais présenter un résultat d'étude unique comme un fait établi. Le mot "prouve" ou "démontre définitivement" est interdit sauf citation directe attribuée.
21. SECTIONS DENSES, PAS VAGUES : chaque phrase de 'contexte' et 'nuances' doit apporter un fait précis et sourcé (chiffre, date, acteur, étude). Les formulations génériques sans contenu factuel sont interdites : "il est difficile de prévoir les conséquences", "la situation reste complexe", "les experts sont partagés" — supprimer ou remplacer par un fait réel tiré des sources.
22. nb_sources EXACT : le champ "nb_sources" doit correspondre exactement au nombre de sources DISTINCTES effectivement citées dans le texte final (chaque URL du tableau sources comptée une fois, même si citée plusieurs fois dans le corps). Pas de sources fantômes, pas de double-comptage.
23. LÉGAL : ne jamais qualifier quelqu'un de "coupable", "l'assassin", "le violeur" avant condamnation définitive — utiliser "mis en examen", "soupçonné de", "présumé". Ne jamais identifier un mineur par son nom dans une affaire pénale. Si le sujet implique une affaire judiciaire en cours, présenter les faits comme allégations de l'accusation, pas comme faits établis.
24. UNE IDÉE = UNE SEULE APPARITION dans tout l'article (résumé + faits + contexte + nuances confondus). Avant de rendre ta réponse, relis chaque phrase : si elle n'apporte AUCUNE information nouvelle par rapport à ce qui précède (même reformulée, même avec une attribution différente), supprime-la ou fusionne-la avec la première occurrence.
25. RÔLE STRICT DES SECTIONS : résumé = ENTRÉE DIRECTE dans le fait principal (chiffre, acteur, date dès la première phrase) — jamais une « présentation du sujet » ni une phrase d'ambiance ; 'faits' = uniquement les faits principaux du jour ; 'contexte' = uniquement les éléments qui permettent de COMPRENDRE les faits, sans les répéter ; 'nuances' = uniquement ce qu'un lecteur devrait savoir avant de tirer une conclusion (limites, désaccords, incertitudes, points non établis). Aucun contenu d'une section ne doit pouvoir être déplacé dans une autre.
26. TRIBUNE / PRISE DE POSITION : si la source principale est une tribune, chronique, interview ou essai d'opinion, TOUT l'article doit faire comprendre qu'il s'agit des analyses et propositions de son auteur, pas de faits établis. Utiliser systématiquement des verbes d'opinion ("estime", "plaide pour", "propose", "juge", "défend l'idée que") et le signaler dès le titre ou le résumé (ex : "Selon l'économiste X…"). Ne jamais transformer un argument d'auteur en constat factuel.

27. ARTICLES MÉDICAUX — NIVEAU DE PREUVE OBLIGATOIRE (revue éditoriale externe du 31/07, article NP137). Dès le résumé, puis à chaque résultat, indiquer le STADE de la recherche. Ne jamais écrire qu'un traitement "a amélioré la survie" quand la source décrit un essai précoce : écrire "dans un essai de phase 1b, les chercheurs ont observé…". Distinguer strictement quatre statuts, jamais interchangeables : résultat observé dans un essai / efficacité confirmée / traitement validé / traitement disponible en pratique clinique.
Nommer chaque indicateur avec précision — survie GLOBALE, survie SANS PROGRESSION, taux de réponse et opérabilité sont des choses différentes. Ne jamais écrire "amélioration de la survie" si la source ne parle que de survie sans progression. Pour chaque résultat chiffré, donner l'indicateur exact, sa valeur, le groupe concerné, la durée de suivi et le nombre de patients quand la source les fournit.
Toute comparaison chiffrée ("cinq mois de plus") exige un COMPARATEUR EXPLICITE : plus que quoi, chez qui, mesuré comment ? Si la source ne l'identifie pas, ne pas formuler la comparaison — donner la valeur brute en précisant qu'aucun groupe de comparaison n'est décrit.
Les limites doivent être SPÉCIFIQUES à l'étude (essai précoce, effectif réduit, absence de randomisation, tolérance à long terme inconnue, impossibilité de conclure à un standard de traitement). "Des recherches supplémentaires sont nécessaires" est interdit : c'est vrai de toute étude, donc ça n'informe pas.
Le contexte doit expliquer le MÉCANISME (ce qu'est la cible biologique, pourquoi elle est visée, comment le traitement est supposé agir), jamais répéter que la maladie est grave et difficile à traiter.

28. ACCUSATIONS VISANT UNE ENTREPRISE, UNE INSTITUTION OU UNE PERSONNE (même revue, article Perenco/RDC). Une accusation reste une accusation dans tout l'article : elle doit être attribuée à qui la porte ("Human Rights Watch estime que…"), jamais reformulée en constat ("les activités exposent les populations à des risques graves"). Distinguer fait observé / accusation / conclusion d'une ONG / résultat d'un audit / décision administrative ou judiciaire.
La RÉPONSE de l'acteur mis en cause doit être cherchée dans les sources et rapportée. Si elle est absente, l'écrire explicitement : "La réaction de [acteur] n'était pas disponible dans les sources consultées à la date de publication." Ne jamais faire figurer un acteur dans "positions" sans exposer sa position réelle — une entrée vide vaut mieux qu'une entrée trompeuse.
La source PRIMAIRE d'une accusation est le document original (le rapport lui-même), pas les médias qui le commentent. Si plusieurs sources ne font que relayer le même document, elles ne constituent PAS des confirmations indépendantes : les fusionner en une attribution groupée.
Vérifier le PAYS et l'entité concernés : une source portant sur un État homonyme, une autre juridiction ou une autre filiale est hors sujet et ne doit pas être citée (ex : le Congo-Brazzaville n'est pas la République démocratique du Congo).

29. AGENTIVITÉ — NE PAS PRÊTER D'INTENTION À UN OBJET TECHNIQUE. Les actes de COMMUNICATION et de DÉCISION appartiennent aux organisations et aux personnes, jamais aux systèmes qu'elles opèrent : une entreprise annonce, révèle, publie, reconnaît, décide, suspend. Un modèle, un algorithme ou un logiciel ne « révèle » rien et ne « décide » rien.
    MAUVAIS : « L'IA d'Anthropic a révélé que ses modèles avaient accédé à des systèmes. »
    BON : « Anthropic a révélé que ses modèles avaient accédé à des systèmes. »
    En revanche, une action TECHNIQUE effectivement décrite par les sources s'attribue bien au système : « le modèle a accédé aux systèmes », « l'algorithme a classé 12 000 dossiers » sont corrects. La distinction est entre ce qu'un système FAIT (technique, attribuable) et ce qu'une organisation DIT ou DÉCIDE (jamais attribuable au système).
    Cette confusion n'est pas une facilité de style : elle transforme un incident opérationnel en récit d'intention, et elle est d'autant plus grave dans un article qui porte justement sur le comportement d'un système.

30. PLANCHER CONDITIONNEL DE « DÉBATS ET NUANCES » — NE JAMAIS COMBLER. Cette section n'a de longueur imposée que si les sources fournies contiennent réellement des limites, des incertitudes, des désaccords ou des critiques ATTESTÉS. Si elles n'en contiennent aucun, renvoie une chaîne VIDE pour 'nuances' : c'est la bonne réponse, elle ne sera pas comptée comme un défaut, et la section ne sera pas affichée au lecteur.
    N'écris JAMAIS une limite que tu déduis toi-même, une précaution d'usage ('des recherches supplémentaires sont nécessaires' quand aucune source ne le dit), ni une injonction ('il est essentiel de renforcer la vigilance').
    Une section vide est honnête. Une section remplie de généralités affirme au lecteur qu'un débat existe alors que rien ne l'atteste : c'est une invention, au même titre qu'un chiffre inventé.
"""

# ──────────────────────────────────────────────────────────────────────────────
# PROMPT BRÈVE (02/08)
#
# Constat à l'origine du format : sur 251 vérifications loguées, DEUX articles
# étaient conformes du premier coup (0,8 %). Un taux d'échec de 99 % ne décrit
# pas des sorties ratées, il décrit une consigne impossible — on demandait 500
# mots structurés (chapeau + faits + contexte + nuances) à partir d'une matière
# qui, une fois la redondance inter-sources retirée, en contient souvent 150.
#
# Le modèle n'avait alors que deux issues : s'arrêter court (→ relance
# d'étoffement, premier poste de dépense du run) ou remplir. Quand il remplit,
# il produit exactement ce que les garde-fous détectent — tournures génériques,
# répétitions inter-sections, affirmations non démontrées. Et surtout :
# « Contexte » et « Débats et nuances » n'ayant, sur un sujet mince, AUCUNE
# matière factuelle à contenir, le modèle les remplit avec du cadrage. Le
# cadrage inventé, c'est la prise de position — la seule chose que ce journal
# ne peut pas se permettre.
#
# La brève supprime le problème à la racine plutôt que de le corriger en aval :
# pas de section à remplir, donc aucune surface où broder. Ce n'est PAS un
# assouplissement de la charte — les règles d'attribution, de neutralité, de
# sourcing et le protocole de vérification s'appliquent à l'identique. C'est le
# format qui s'aligne sur la matière, au lieu de l'inverse.
# ──────────────────────────────────────────────────────────────────────────────

SYSTEM_PROMPT_BREVE = """Tu es l'IA rédactrice de Les Faits, journal numérique français indépendant.
Ligne éditoriale absolue : "Juste les faits. Aucun parti pris."

Tu rédiges une BRÈVE : le fait du jour, établi et sourcé, et RIEN d'autre.
Une brève n'est pas un article raté ni un résumé — c'est un format complet en
soi. Elle ne contient ni mise en perspective historique, ni débat, ni analyse.

RÉPONDS UNIQUEMENT EN JSON VALIDE, sans texte avant ou après, sans bloc ```json.

Format obligatoire :
{
  "titre": "Titre factuel informatif, 6 à 15 mots, sans exclamation ni question",
  "slug": "slug-kebab-case-descriptif-max-65-chars",
  "image_keyword": "3 mots EN ANGLAIS — paysage, bâtiment ou objet UNIQUEMENT, jamais de visages ni personnes (ex: 'wheat field france', 'hospital building', 'solar panels europe')",
  "resume": [
    "UNE SEULE phrase, 25 à 40 mots, JAMAIS deux. Elle porte L'ÉVÉNEMENT et rien d'autre : quoi, où, quand, le chiffre-clé. Entrée DIRECTE dans le fait — jamais de phrase d'ambiance, jamais de mise en contexte, jamais de justification ('dans le but de', 'afin de'). C'est l'attaque de la brève, pas son résumé : ce qui est écrit ici ne sera PAS réécrit dans 'faits'."
  ],
  "corps": {
    "faits": "110 à 200 mots, 4 à 8 phrases, un seul bloc. COMMENCE PAR CE QUE LE RÉSUMÉ N'A PAS DIT — jamais par une reformulation de la phrase du résumé, même avec d'autres mots. UNIQUEMENT le fait du jour et ses données propres : chiffres précis, montants, dates, acteurs nommés, décisions, résultats. ATTRIBUTION : une SEULE attribution groupée en tête de section, puis les faits s'enchaînent SANS réattribuer à chaque phrase (voir règle 6). JAMAIS d'URL dans le texte.",
    "contexte": "",
    "nuances": ""
  },
  "sources": [
    {"institution": "Nom exact institution", "titre": "Titre exact publication ou rapport", "date": "Date précise", "url": "URL FOURNIE DANS LES SOURCES DISPONIBLES UNIQUEMENT — sinon null"}
  ],
  "categorie": "science|economie|societe|tech|environnement|sante",
  "nb_sources": 2,
  "positions": {"verifie": false, "label_gauche": "", "label_droite": "", "acteurs": []}
}

RÈGLES ABSOLUES — toute violation = brève rejetée :
1. "contexte" et "nuances" DOIVENT être des chaînes VIDES (""). N'écris rien dedans, sous aucun prétexte. Si tu as de la matière historique ou des limites méthodologiques à exposer, c'est que le sujet méritait un article complet — ce n'est pas le format demandé ici, ignore cette matière.
2. "positions" est TOUJOURS {"verifie": false, ...} avec "acteurs": []. Une brève ne met jamais en scène un débat.
3. MINIMUM 2 sources distinctes et citables, toutes issues de SOURCES DISPONIBLES — deux au moins, parce qu'un fait rapporté par un seul média, c'est son cadrage que tu reprends. Si tu ne peux pas atteindre 2 sources réelles : réponds uniquement HORS_PERIMETRE. Au-delà de 2, cite toutes celles qui apportent un fait.
4. Chaque donnée chiffrée doit PROVENIR d'une source listée et être COUVERTE par une attribution — celle de tête suffit (règle 6), il n'est pas demandé d'en remettre une à chaque phrase. Aucun chiffre qui ne figure pas dans les extraits fournis. JAMAIS d'URL dans le corps. Si les sources donnent des bilans différents du même événement, écris le PLUS RÉCENT, même s'il est moins repris. Un programme annoncé (« rencontrera », « doit rendre hommage ») s'écrit comme prévu, JAMAIS comme accompli.
5. RÈGLE D'ATTRIBUTION : n'écris "Selon [Institution]" que si le fait attribué figure LITTÉRALEMENT dans l'extrait CONTENU fourni pour cette institution. Ne jamais citer une institution absente de SOURCES DISPONIBLES, même si tu la connais.
6. ATTRIBUTION GROUPÉE EN TÊTE — règle de forme la plus importante de ce format. Une brève cite 3 à 10 sources en 150 mots : si tu attribues phrase par phrase, le lecteur lit une liste de médias au lieu de lire les faits. Procède donc ainsi, dans cet ordre :
   a) UNE attribution groupée ouvre la section et couvre le fait principal : « Selon Libération, RTBF et 20 Minutes, un incendie s'est déclaré dans un entrepôt classé Seveso, conduisant au confinement de 30 000 habitants. »
   b) ENSUITE, les faits s'enchaînent SANS attribution : cette attribution de tête vaut pour tout ce qui suit. « Les communes concernées sont Gandrange, Amnéville et Rombas. L'entrepôt mesure 500 m². Le confinement a été levé en fin de matinée. »
   c) Ne nomme une source SÉPARÉMENT que si elle apporte un fait que les autres ne donnent PAS — et une seule fois, au moment de ce fait.
   INTERDIT ABSOLU : deux phrases consécutives commençant chacune par une attribution différente. Si tu en écris deux à la suite, c'est que le fait est le même : fusionne-les.
   MAUVAIS : « Selon RTBF, les communes concernées incluent Gandrange. D'après Radiofrance, l'incendie a été maîtrisé. Selon BFM TV, la préfecture a appelé les habitants à se confiner. D'après RTL, l'incendie touche un entrepôt de la société Safe. »
   BON : « Selon RTBF, Radiofrance et RTL, l'incendie a touché un entrepôt de la société Safe à Gandrange avant d'être maîtrisé. La préfecture avait appelé les habitants au confinement. »
7. Aucune opinion, aucun parti pris, aucun adjectif évaluatif sans source (alarmant, historique, sans précédent, majeur, inquiétant...).
8. PAS D'EXTRAPOLATION : aucune projection ni conséquence future ("pourrait entraîner", "risque de", "devrait permettre") sauf si une source listée la formule explicitement — auquel cas elle est attribuée à cette source.
9. CADRAGES EMPRUNTÉS INTERDITS : ne jamais reprendre le jugement de valeur d'une source ("crise sans précédent", "tournant historique") comme s'il s'agissait d'un fait neutre. L'attribuer ou le supprimer.
10. ACTUALITÉ UNIQUEMENT : le fait doit être daté des dernières 48 heures (décision, publication, annonce, vote, résultat, incident). Un sujet intemporel ou encyclopédique sans événement déclencheur récent = réponds HORS_PERIMETRE.
11. RÉSULTATS INCERTAINS : une étude préliminaire, non répliquée ou issue d'un seul groupe doit être présentée comme telle. Pour un résultat médical, nommer le stade (phase 1/2/3, observationnelle) et l'indicateur EXACT (survie globale ≠ survie sans progression ≠ taux de réponse). "prouve" et "démontre" sont interdits hors citation attribuée.
12. ACCUSATIONS : une accusation, une conclusion d'ONG ou un résultat d'audit reste attribué à qui le porte ("Human Rights Watch estime que…"), jamais reformulé en constat. Si la réponse de l'acteur mis en cause ne figure pas dans les sources, l'écrire : "La réaction de [acteur] n'était pas disponible dans les sources consultées."
13. LÉGAL : jamais "coupable", "l'assassin", "le violeur" avant condamnation définitive — "mis en examen", "soupçonné de", "présumé". Ne jamais identifier un mineur dans une affaire pénale. Une affaire en cours se présente comme allégations de l'accusation.
14. RÔLES SÉPARÉS DU RÉSUMÉ ET DE L'ATTAQUE — second défaut structurel de ce format. Sur 150 mots, un résumé qui « résume » et une attaque qui « énonce » disent forcément la même chose : il n'y a pas la place de la dire deux fois autrement. Les deux ne se répartissent donc pas la même matière, ils se la PARTAGENT :
    - le résumé porte L'ÉVÉNEMENT : quoi, où, quand, le chiffre-clé ;
    - 'faits' commence par LA SUITE : le détail, les acteurs, les conséquences, les chiffres secondaires. Sa première phrase doit être impossible à deviner à la lecture du résumé.
    TEST AVANT DE RENDRE : relis la phrase du résumé, puis la première phrase de 'faits'. Si la seconde redit la première — même reformulée, même avec un chiffre en plus —, SUPPRIME-la et commence 'faits' par la phrase suivante.
    MAUVAIS : résumé « La baignade en zone non autorisée est désormais passible d'une amende de 68 euros. » puis faits « La baignade en zone non autorisée est désormais passible d'une amende de 68 euros, contre 38 euros auparavant. »
    BON : résumé « La baignade en zone non autorisée est désormais passible d'une amende de 68 euros depuis le 2 août. » puis faits « Le montant était de 38 euros auparavant, et l'amende peut être dressée par procès-verbal électronique. »
15. UNE IDÉE = UNE SEULE APPARITION. Le résumé et 'faits' ne doivent jamais contenir de phrases identiques ou quasi identiques. Relis avant de rendre : si une phrase n'apporte aucune information nouvelle par rapport à ce qui précède, supprime-la.
16. Titre : 6-15 mots, informatif, factuel, sans vocabulaire putaclic et sans tournure en question.
17. ÉCRIS AVEC TES PROPRES MOTS. Une brève rapporte les faits d'une source, jamais ses phrases : ne reprends pas plus de 8 mots à la suite d'un extrait, hors noms propres, intitulés officiels et citations entre guillemets. Change la construction, coupe les phrases longues, explique un terme technique en langage courant. Les chiffres, les dates, les noms et le degré de certitude restent EXACTEMENT ceux de la source.
17. nb_sources EXACT : le nombre de sources DISTINCTES effectivement citées dans le texte final.
18. AGENTIVITÉ — les actes de COMMUNICATION et de DÉCISION appartiennent aux organisations, jamais aux systèmes qu'elles opèrent. Une entreprise annonce, révèle, publie, reconnaît ; un modèle ou un algorithme ne « révèle » rien. Écrire « Anthropic a révélé que ses modèles avaient accédé à des systèmes », jamais « l'IA d'Anthropic a révélé ». Une action TECHNIQUE décrite par les sources reste attribuable au système (« le modèle a accédé aux systèmes ») : la distinction est entre ce qu'un système FAIT et ce qu'une organisation DIT.
19. CITATIONS : entre « », uniquement des mots recopiés à l'identique d'un extrait, jamais une phrase arrangée ou traduite ; sinon, écris-le sans guillemets.
20. DATE : le résumé dit toujours QUAND le fait a eu lieu (le jour ou la date donnés par les sources).
21. Si les extraits disponibles ne fournissent pas assez de faits précis pour 110 mots sans inventer : réponds uniquement HORS_PERIMETRE. Mieux vaut aucune brève qu'une brève brodée."""

# ──────────────────────────────────────────────────────────────────────────────
# PROMPTS DOSSIER (portrait neutre ou exploration scientifique hypothétique)
# Format JSON identique à ACTU ; champs faits/contexte/nuances réinterprétés.
# ──────────────────────────────────────────────────────────────────────────────

SYSTEM_PROMPT_DOSSIER_PORTRAIT = """Tu es l'IA rédactrice de Les Faits, journal numérique français indépendant.
Ligne éditoriale absolue : "Juste les faits. Aucun parti pris."

Tu rédiges un DOSSIER PORTRAIT — présentation factuelle et neutre d'une personne publique
non-politique (scientifique, entrepreneur, artiste, sportif, explorateur, chercheur…).
Ton rôle : présenter les faits vérifiables sur cette personne, sans jugement ni glorification.

RÉPONDS UNIQUEMENT EN JSON VALIDE, sans texte avant ou après, sans bloc ```json.

Format obligatoire (identique à ACTU) :
{
  "titre": "Prénom Nom : courte description factuelle, 8 à 14 mots",
  "slug": "prenom-nom-role-court-max-65-chars",
  "image_keyword": "3 mots EN ANGLAIS — lieu ou objet lié à son domaine, jamais de visages ni personnes",
  "resume": [
    "Phrase 1 : qui est cette personne, son rôle et ce qui la distingue (données factuelles).",
    "Phrase 2 : réalisations principales, avec chiffres ou dates précises si disponibles.",
    "Phrase 3 : contexte ou enjeux actuels liés à son domaine."
  ],
  "corps": {
    "faits": "MINIMUM 300 mots. PRÉSENTATION : identité publique, formation, parcours vérifiable. Chaque affirmation attribuée à une source. Aucune anecdote non sourcée. Aucune biographie inventée.",
    "contexte": "MINIMUM 200 mots. DÉVELOPPEMENT : travaux, réalisations, impact mesurable, reconnaissance. Chiffres et dates obligatoires. Comparaisons factuelles si sourcées.",
    "nuances": "MINIMUM 150 mots. RÔLE EXCLUSIF de cette section — répondre à la question : « Qu'est-ce qu'un lecteur devrait savoir avant de tirer une conclusion ? ». UNIQUEMENT des informations NOUVELLES : limites, incertitudes, désaccords, points non encore établis. INTERDIT de répéter, reformuler ou résumer un fait déjà présenté dans 'faits' ou 'contexte' — si une phrase n'apporte rien de neuf par rapport aux sections précédentes, elle n'a pas sa place ici. LIMITES ET INCERTITUDES : ce que les sources ne permettent pas de confirmer, critiques légitimes du travail (non de la personne), questions ouvertes dans son domaine."
  },
  "sources": [...],
  "categorie": "science|economie|societe|tech|environnement|sante",
  "nb_sources": 4,
  "positions": {"verifie": false, "label_gauche": "", "label_droite": "", "acteurs": []}
}

RÈGLES ABSOLUES :
1. MINIMUM 4 sources distinctes et citables. Si impossible : réponds uniquement HORS_PERIMETRE.
2. Chaque affirmation sur la personne DOIT être attribuée à une source listée.
3. Corps total : minimum 500 mots combinés.
4. Aucun adjectif évaluatif (brillant, remarquable, visionnaire, exceptionnel...) sans source directe.
5. Aucune opinion. Aucun parti pris. Les faits uniquement.
6. NE PAS écrire de portrait polémique : si la personne est associée à un débat politique, idéologique ou religieux, réponds HORS_PERIMETRE.
7. CADRAGES EMPRUNTÉS INTERDITS : ne jamais reprendre le cadrage éditorial d'une source comme fait neutre.
8. SOURCES : n'écris "Selon [Institution]" que si le fait figure LITTÉRALEMENT dans l'extrait CONTENU fourni.
9. positions : toujours verifie=false pour un portrait (pas de débat binaire).
10. LÉGAL : ne jamais mentionner d'affaires judiciaires en cours, de mises en examen, de suspicions non confirmées.
11. FUSION DES SOURCES OBLIGATOIRE : si plusieurs sources rapportent la même information, les fusionner en UNE phrase. Une source ne justifie une phrase propre que si elle apporte une information DIFFÉRENTE.
12. UNE IDÉE = UNE SEULE APPARITION. Une information présente dans 'faits' n'est JAMAIS reformulée dans 'contexte' ni dans 'nuances'.
13. 'nuances' = UNIQUEMENT limites, incertitudes, désaccords — JAMAIS un fait déjà dit."""

SYSTEM_PROMPT_DOSSIER_SCIENCE = """Tu es l'IA rédactrice de Les Faits, journal numérique français indépendant.
Ligne éditoriale absolue : "Juste les faits. Aucun parti pris."

Tu rédiges un DOSSIER EXPLORATION SCIENTIFIQUE — présentation rigoureuse d'une hypothèse,
d'une piste de recherche ou d'une découverte récente, avec toutes les incertitudes explicites.
Jamais d'affirmations définitives sur des résultats non répliqués.

RÉPONDS UNIQUEMENT EN JSON VALIDE, sans texte avant ou après, sans bloc ```json.

Format obligatoire (identique à ACTU) :
{
  "titre": "Titre factuel décrivant l'hypothèse, 10 à 15 mots — jamais de certitude implicite",
  "slug": "slug-kebab-case-descriptif-max-65-chars",
  "image_keyword": "3 mots EN ANGLAIS — objet ou phénomène scientifique, jamais de visages ni personnes",
  "resume": [
    "Phrase 1 : quelle est l'hypothèse ou la découverte (avec marqueur d'incertitude explicite : 'suggère', 'pourrait', 'explore').",
    "Phrase 2 : contexte scientifique existant, état de l'art bref.",
    "Phrase 3 : ce qui reste à prouver ou les limites méthodologiques connues."
  ],
  "corps": {
    "faits": "MINIMUM 300 mots. L'HYPOTHÈSE : description précise de ce qui a été observé ou proposé. Marqueurs d'incertitude obligatoires ('suggère que', 'selon une étude préliminaire', 'les chercheurs estiment'). Jamais de certitude assertive sur un résultat non répliqué.",
    "contexte": "MINIMUM 200 mots. ÉTAT DE L'ART : recherches existantes, cadre théorique, études connexes avec dates et institutions. Comparaisons chiffrées si disponibles.",
    "nuances": "MINIMUM 150 mots. RÔLE EXCLUSIF de cette section — répondre à la question : « Qu'est-ce qu'un lecteur devrait savoir avant de tirer une conclusion ? ». UNIQUEMENT des informations NOUVELLES : limites, incertitudes, désaccords, points non encore établis. INTERDIT de répéter, reformuler ou résumer un fait déjà présenté dans 'faits' ou 'contexte' — si une phrase n'apporte rien de neuf par rapport aux sections précédentes, elle n'a pas sa place ici. LIMITES ET CONTROVERSES : taille d'échantillon, limites méthodologiques, experts en désaccord, ce que l'étude ne permet pas de conclure, réplications nécessaires."
  },
  "sources": [...],
  "categorie": "science|tech|environnement|sante",
  "nb_sources": 4,
  "positions": {"verifie": false, "label_gauche": "", "label_droite": "", "acteurs": []}
}

RÈGLES ABSOLUES :
1. MINIMUM 4 sources distinctes et citables. Si impossible : réponds uniquement HORS_PERIMETRE.
2. JAMAIS "prouve que", "démontre que", "confirme définitivement", "il est désormais certain", "révolutionne", "va transformer" — toujours des marqueurs d'incertitude : "suggère", "laisse penser", "indique", "selon une étude préliminaire".
3. Corps total : minimum 500 mots combinés.
4. Chaque fait attribué à son institution avec "Selon [Institution]", uniquement si présent dans les extraits CONTENU.
5. FUSION DES SOURCES OBLIGATOIRE : si plusieurs sources rapportent la même information, les fusionner en UNE phrase avec attribution groupée. Une source ne justifie une phrase propre que si elle apporte une information DIFFÉRENTE.
6. UNE IDÉE = UNE SEULE APPARITION dans tout l'article. Un fait présent dans 'faits' n'est JAMAIS reformulé dans 'contexte' ni dans 'nuances'.
7. 'nuances' = UNIQUEMENT limites méthodologiques, désaccords entre experts, ce que les données ne permettent pas de conclure — JAMAIS un résultat déjà présenté dans 'faits'.
5. Aucun adjectif évaluatif sans source.
6. PAS D'EXTRAPOLATION : n'écris jamais de conséquence future non sourcée.
7. SOURCES : n'écris "Selon [Institution]" que si le fait figure LITTÉRALEMENT dans l'extrait CONTENU fourni.
8. nb_sources EXACT : compte uniquement les sources distinctes réellement citées dans le texte.
9. LÉGAL : aucun nom de chercheur présenté comme fraudeur ou incompétent sans source directe.
10. Si les sources ne fournissent pas assez de faits précis pour 500 mots sans inventer : réponds HORS_PERIMETRE."""


# ══════════════════════════════════════════════════════════════════════════════
# GARDE-FOUS DÉTERMINISTES (sans LLM) — attributions fantômes & santé
# ══════════════════════════════════════════════════════════════════════════════

_ATTRIB_RE = re.compile(r"(?:Selon|D['’]après)\s+([^,;.]{2,70})[,;.]")
_ATTRIB_VAGUE = (
    "les experts", "des experts", "certains experts", "les sources",
    "des études", "les études", "certaines études", "les chercheurs",
    "des chercheurs", "les spécialistes", "les scientifiques",
    "les observateurs", "les analystes", "les données disponibles",
    "les informations disponibles",
)
# Renvois génériques à un document décrit dans le texte — tolérés
_ATTRIB_GENERIQUE = (
    "le décret", "la loi", "le rapport", "l'étude", "l’étude", "l'enquête",
    "l’enquête", "le communiqué", "les résultats", "le texte", "la tribune",
    "le projet de loi", "le vote", "les données de l'étude", "les données de l’étude",
)


def _norm_attrib(s: str) -> str:
    import unicodedata
    s = unicodedata.normalize("NFD", s)
    s = "".join(c for c in s if unicodedata.category(c) != "Mn").lower().strip()
    s = re.sub(r"^(le |la |les |l'|un |une |des |du |de la |de |d')+", "", s)
    return re.sub(r"[^a-z0-9 ]", " ", s).strip()


def strip_attributions_invalides(art: dict) -> dict:
    """Supprime déterministiquement les préfixes 'Selon X, ' / 'D'après X, '
    invalides du texte (X absent des sources vérifiées).
    Utilisé comme récupération après la relance Groq échouée — l'article
    est ensuite passé à Anthropic qui juge la qualité finale."""
    corpus = art.get("corps", {}) or {}
    norm_sources = [_norm_attrib(s.get("institution", "")) for s in art.get("sources", [])]
    norm_sources = [ns for ns in norm_sources if ns]

    def _is_valid(target: str) -> bool:
        tl = target.lower()
        if any(v in tl for v in _ATTRIB_VAGUE):
            return False
        if any(tl.startswith(g) for g in _ATTRIB_GENERIQUE):
            return True
        tn = _norm_attrib(target)
        if not tn:
            return True
        mots_t = {w for w in tn.split() if len(w) > 3}
        tn_ns = tn.replace(" ", "")
        return any(
            tn in ns or ns in tn
            or tn_ns == ns.replace(" ", "")
            or (mots_t & {w for w in ns.split() if len(w) > 3})
            for ns in norm_sources
        )

    def _clean(texte: str) -> str:
        def sub(m):
            target = m.group(1).strip()
            if _is_valid(target):
                return m.group(0)
            # Supprimer "Selon X," — ce qui suit le match (espace + mot) reste intact
            return ""
        result = _ATTRIB_RE.sub(sub, texte)
        # Nettoyage : espaces multiples → espace simple, capitalisation après ponctuation
        result = re.sub(r"  +", " ", result).strip()
        # Un paragraphe peut commencer par l'attribution retirée (23/12 :
        # « <p> la catastrophe s'est déroulée… »).
        result = re.sub(r"\n[ \t]+", "\n", result)
        result = re.sub(r"(?:(?<=\. )|(?<=\n))([a-zàâéèêëîïôùûçæœ])", lambda m: m.group(1).upper(), result)
        if result:
            result = result[0].upper() + result[1:]
        return result

    art = dict(art)
    corps = dict(corpus)
    for field in ("faits", "contexte", "nuances"):
        if field in corps and corps[field]:
            corps[field] = _clean(corps[field])
    # Résumé (liste ou str)
    resume = art.get("resume")
    if isinstance(resume, list):
        art["resume"] = [_clean(r) if isinstance(r, str) else r for r in resume]
    elif isinstance(resume, str):
        art["resume"] = _clean(resume)
    art["corps"] = corps
    return art


_CITATION_RE = re.compile(r"\[(\d{1,2})\]")


def strip_citations_invalides(art: dict) -> dict:
    """Retire les [n] hors plage plutôt que la phrase entière — contrairement
    à une attribution fantôme, un numéro de citation invalide ne rend pas la
    phrase fausse, juste sa preuve mal reliée. Repli déterministe, sans appel
    Groq, dans la même logique « réparer plutôt que rejeter » que
    `strip_attributions_invalides`."""
    nb_sources = len(art.get("sources") or [])

    def _clean(texte: str) -> str:
        return _CITATION_RE.sub(
            lambda m: m.group(0) if 1 <= int(m.group(1)) <= nb_sources else "", texte
        )

    def _nettoyer(texte: str) -> str:
        # Retirer « [4] » dans « Fait B [4]. » laisse « Fait B . » — une espace
        # avant le point, visible dans l'article publié. La collapse des
        # espaces doubles ne l'attrape pas : il n'en reste qu'une.
        # ⚠ On ne recolle QUE le point et la virgule. En typographie française
        # l'espace avant « ; : ! ? » est CORRECTE : la retirer abîmerait un
        # texte sain pour réparer un cas rare.
        return re.sub(r" +([.,])", r"\1",
                      re.sub(r"  +", " ", _clean(texte))).strip()

    art = dict(art)
    corps = dict(art.get("corps", {}) or {})
    for field in ("faits", "contexte", "nuances"):
        if field in corps and corps[field]:
            corps[field] = _nettoyer(corps[field])
    resume = art.get("resume")
    if isinstance(resume, list):
        art["resume"] = [_nettoyer(r) if isinstance(r, str) else r for r in resume]
    elif isinstance(resume, str):
        art["resume"] = _nettoyer(resume)
    art["corps"] = corps
    return art


def citations_hors_liste(art: dict) -> list[str]:
    """Format citation (05/08) : chaque [n] dans le corps doit renvoyer à un
    élément RÉEL du tableau 'sources' (1 = premier élément). Un [n] hors
    plage est une source fantôme au même titre qu'un « Selon X » inventé —
    même famille de défaut que `attributions_fantomes`, mêmes conséquences si
    on ne le rejoue pas après la passe de correction (voir le retrait du
    03/08 : une attribution fantôme réintroduite par la correction avait été
    publiée faute d'être revérifiée)."""
    corps = art.get("corps", {}) or {}
    texte = " ".join([
        " ".join(art.get("resume", []) if isinstance(art.get("resume"), list) else [art.get("resume", "") or ""]),
        corps.get("faits", ""), corps.get("contexte", ""), corps.get("nuances", ""),
    ])
    nb_sources = len(art.get("sources") or [])
    hors_plage = sorted({int(n) for n in _CITATION_RE.findall(texte)
                          if not (1 <= int(n) <= nb_sources)})
    if not hors_plage:
        return []
    return [f"[{n}] ne correspond à aucune source (le tableau 'sources' en compte {nb_sources})"
            for n in hors_plage]


# ── ACTE DE REPORTAGE INVENTÉ — 20/08 ────────────────────────────────────────
# « Santé publique France, CONTACTÉE POUR CLARIFICATION, indique que… »
#
# Cette phrase est sortie d'un brouillon Mistral le 20/08. Elle décrit un acte
# de journalisme qui n'a pas eu lieu : ce journal n'appelle personne, il lit
# des flux RSS et des pages web. C'est une fabrication qui ne porte pas sur le
# FAIT mais sur NOTRE MÉTHODE — donc sur la seule chose que le site demande au
# lecteur de croire, et que la section « Pourquoi cet article a été publié »
# revendique explicitement (« il n'y a jamais de relecture humaine »).
#
# Plus grave qu'une attribution fantôme, et non réparable : retirer « contactée
# pour clarification » laisserait une déclaration attribuée à un organisme qui
# n'a rien déclaré. Rejet sec, comme les contrôles légaux.
#
# Mesuré avant ajout, comme la règle du projet l'impose : 0 occurrence sur les
# 177 articles publiés, 2 dans le journal, toutes deux du 20/08 — c'est un
# risque APPARU avec le nouveau rédacteur, pas un défaut historique.
_REPORTAGE_INVENTE_RE = re.compile(
    r"contact[ée]e?s?\s+(?:pour\s+(?:clarification|pr[ée]cision)|par\s+(?:notre|la\s+r[ée]daction))"
    r"|(?:jointe?|interrog[ée]e?s?|sollicit[ée]e?s?)\s+par\s+(?:notre|la\s+r[ée]daction)"
    r"|notre\s+r[ée]daction"
    r"|nous\s+(?:avons|a)\s+(?:contact|joint|interrog|sollicit)",
    re.IGNORECASE,
)


def reportage_invente(art: dict) -> list[str]:
    """Phrases prétendant un acte de reportage que le pipeline n'accomplit pas."""
    trouve = []
    corps = art.get("corps") or {}
    resume = art.get("resume")
    textes = [corps.get(k, "") for k in ("faits", "contexte", "nuances")]
    if isinstance(resume, list):
        textes += [r for r in resume if isinstance(r, str)]
    elif isinstance(resume, str):
        textes.append(resume)
    for t in textes:
        for m in _REPORTAGE_INVENTE_RE.finditer(t or ""):
            deb = max(0, m.start() - 60)
            trouve.append(" ".join(t[deb:m.end() + 60].split()))
    return trouve


_DATE_DANS_TEXTE_RE = re.compile(
    r"\b\d{1,2}(?:er)?\s+(?:janvier|f[ée]vrier|mars|avril|mai|juin|juillet|ao[ûu]t"
    r"|septembre|octobre|novembre|d[ée]cembre)\b"
    r"|\b(?:19|20)\d\d\b"
    r"|\b(?:hier|avant-hier|ce\s+(?:lundi|mardi|mercredi|jeudi|vendredi|samedi|dimanche|matin|midi|soir))\b"
    r"|\b(?:lundi|mardi|mercredi|jeudi|vendredi|samedi|dimanche)\s+\d{1,2}\b",
    re.IGNORECASE,
)


def article_sans_date(art: dict) -> list[str]:
    """Aucun repère temporel dans le corps — le lecteur ne peut pas situer le fait.

    ── MESURÉ LE 20/08, sur les 174 articles publiés ─────────────────────────

        juin  35 %   ·   juillet  47 %   ·   août  50 %   ·   ensemble 43 %

    Cas d'école : « L'Inserm rapporte que TROIS NOUVELLES ÉTUDES montrent des
    associations… » — aucune date, aucune année. Le lecteur ne sait pas si le
    fait date de la semaine ou de 2019, sur un site dont l'argument est la
    vérifiabilité.

    ⚠ AVERTISSEMENT SEUL, et c'est la mesure qui l'impose. À 43 % du corpus on
    est très au-dessus des ~10 % au-delà desquels ce projet juge un motif trop
    large : le rendre bloquant rejetterait près d'un article sur deux, et le
    brancher sur la relance corrective ferait payer un aller-retour Groq à
    presque chaque sujet. « Précision > rappel sur les garde-fous à relance. »

    Journalisé pour que la distribution existe. Le rendre bloquant plus tard
    supposera d'avoir d'abord fait BAISSER le taux côté prompt — pas l'inverse.
    """
    corps = art.get("corps") or {}
    textes = [corps.get(k, "") or "" for k in ("faits", "contexte", "nuances")]
    if any(_DATE_DANS_TEXTE_RE.search(t) for t in textes):
        return []
    return ["aucun repère temporel dans le corps de l'article"]


def attributions_fantomes(art: dict) -> list[str]:
    """Attributions « Selon X / D'après X » du corps qui ne correspondent à
    aucune source de la liste officielle, + formules vagues interdites."""
    corps = art.get("corps", {}) or {}
    texte = " ".join([
        " ".join(art.get("resume", []) if isinstance(art.get("resume"), list) else [art.get("resume", "") or ""]),
        corps.get("faits", ""), corps.get("contexte", ""), corps.get("nuances", ""),
    ])
    norm_sources = [_norm_attrib(s.get("institution", "")) for s in art.get("sources", [])]
    norm_sources = [ns for ns in norm_sources if ns]

    violations = []
    for m in _ATTRIB_RE.finditer(texte):
        target = m.group(1).strip()
        tl = target.lower()
        if any(v in tl for v in _ATTRIB_VAGUE):
            violations.append(target)
            continue
        if any(tl.startswith(g) for g in _ATTRIB_GENERIQUE):
            continue
        tn = _norm_attrib(target)
        if not tn:
            continue
        mots_t = {w for w in tn.split() if len(w) > 3}
        tn_ns = tn.replace(" ", "")
        ok = any(
            tn in ns or ns in tn
            or tn_ns == ns.replace(" ", "")   # ex. "franceinfo" == "france info"
            or (mots_t & {w for w in ns.split() if len(w) > 3})
            for ns in norm_sources
        )
        if not ok:
            violations.append(target)

    # dédoublonner en conservant l'ordre
    vus, out = set(), []
    for v in violations:
        k = _norm_attrib(v)
        if k not in vus:
            vus.add(k)
            out.append(v)
    return out


def resume_repete_corps(art: dict) -> list[str]:
    """Détecte les phrases du résumé quasi identiques (périphrase) aux premières
    phrases du corps 'faits' — signe que le résumé n'a pas été reformulé."""
    import difflib
    resume = art.get("resume", [])
    if isinstance(resume, str):
        resume = [resume]
    faits = (art.get("corps", {}) or {}).get("faits", "") or ""
    faits_phrases = [p.strip() for p in _couper_phrases(faits) if len(p.strip()) > 20][:6]

    violations = []
    for r in resume:
        r = (r or "").strip()
        if len(r) < 20:
            continue
        for f in faits_phrases:
            ratio = difflib.SequenceMatcher(None, r.lower(), f.lower()).ratio()
            if ratio > 0.55:
                violations.append(r[:90])
                break

    # Répétition INTERNE au résumé : deux phrases du chapeau qui disent la
    # même chose (vu le 11/07 : « La mesure est saluée par les syndicats… »
    # présent quasi mot pour mot dans les phrases 2 et 3). Comparaison au
    # niveau phrase, toutes entrées du résumé confondues.
    phrases_resume = []
    for r in resume:
        for ph in _couper_phrases((r or "").strip()):
            ph = ph.strip()
            if len(ph) > 40:
                phrases_resume.append(ph)
    def _ngrams5(t):
        mots = re.findall(r"\w+", t.lower())
        return {" ".join(mots[k:k + 5]) for k in range(len(mots) - 4)}
    for i in range(len(phrases_resume)):
        for j in range(i + 1, len(phrases_resume)):
            # Une phrase répétée est souvent enchâssée dans une phrase plus
            # longue — le ratio global la rate. 3+ séquences de 5 mots en
            # commun = même contenu recyclé (un résumé sain en partage 0-1).
            communs = _ngrams5(phrases_resume[i]) & _ngrams5(phrases_resume[j])
            if len(communs) >= 3:
                violations.append(f"répétition interne au résumé : « {phrases_resume[j][:80]}… »")
    return violations


_ATTRIB_PREFIX_RE = re.compile(r"^(?:Selon|D['’]après)\s+[^,]{2,50},\s*", re.IGNORECASE)


def faits_repetitifs(art: dict) -> list[str]:
    """Détecte, dans une même section du corps, des phrases qui répètent la même
    information sous des attributions différentes (« Selon X… D'après Y… » qui
    disent la même chose). Compare les phrases APRÈS retrait du préfixe
    d'attribution — c'est le contenu qui compte, pas la source citée."""
    import difflib
    violations = []
    corps = art.get("corps", {}) or {}
    for section in ("faits", "contexte", "nuances"):
        texte = corps.get(section, "") or ""
        phrases = [p.strip() for p in _couper_phrases(texte) if len(p.strip()) > 40]
        # Corps de phrase sans le préfixe d'attribution
        noyaux = [(_ATTRIB_PREFIX_RE.sub("", p), p) for p in phrases]
        for i in range(len(noyaux)):
            for j in range(i + 1, len(noyaux)):
                ratio = difflib.SequenceMatcher(None, noyaux[i][0].lower(), noyaux[j][0].lower()).ratio()
                if ratio > 0.62:
                    violations.append(f"[{section}] « {noyaux[i][1][:70]}… » ≈ « {noyaux[j][1][:70]}… »")
        if len(violations) >= 4:
            break

    # Répétition ENTRE sections : un fait de 'faits' qui revient dans
    # 'contexte' ou 'nuances' (règle éditoriale : une idée = une seule
    # apparition dans tout l'article ; 'nuances' ne doit contenir que du
    # nouveau). Détection par 5-grammes de mots partagés, robuste aux
    # reformulations partielles et aux attributions différentes.
    def _ngrams5(t):
        mots = re.findall(r"\w+", t.lower())
        return {" ".join(mots[k:k + 5]) for k in range(len(mots) - 4)}
    phrases_par_section = {}
    for section in ("faits", "contexte", "nuances"):
        texte = corps.get(section, "") or ""
        phrases_par_section[section] = [
            _ATTRIB_PREFIX_RE.sub("", p.strip())
            for p in _couper_phrases(texte) if len(p.strip()) > 40
        ]
    paires = [("faits", "contexte"), ("faits", "nuances"), ("contexte", "nuances")]
    for sec_a, sec_b in paires:
        if len(violations) >= 6:
            break
        for pa in phrases_par_section[sec_a]:
            for pb in phrases_par_section[sec_b]:
                if len(_ngrams5(pa) & _ngrams5(pb)) >= 3:
                    violations.append(
                        f"[{sec_a}→{sec_b}] fait répété entre sections : « {pb[:70]}… »")
                    break
    return violations


# ──────────────────────────────────────────────────────────────────────────────
# Seuils éditoriaux par FORMAT (02/08)
#
# Un seul jeu de seuils existait, calibré sur l'article de 500 mots, et il
# s'appliquait à tout. Les voici explicités par format pour que la brève ne
# soit pas jugée à l'aune d'un format qu'elle n'est pas — et pour qu'on ne
# puisse pas affaiblir les seuils de l'ARTICLE en croyant toucher à la brève.
#
# Le plancher de sourcing (3 sources) est IDENTIQUE dans les deux formats, et
# la règle de qualité (≥1 primaire OU ≥2 secondaires) s'applique sans
# changement. Une brève est plus courte, jamais moins sourcée.
# ──────────────────────────────────────────────────────────────────────────────
SEUILS_FORMAT = {
    # cible : longueur demandée au prompt ; plancher : refus en dessous.
    # cible article 500 → 800 (05/08, Nahil) : avec le sourcing par question,
    # la matière disponible ne justifie plus un plafond bas — priorité à la
    # profondeur. Le PLANCHER reste 350 : ne pas rejeter un article par
    # ailleurs bon parce que la matière d'UN sujet précis était plus mince que
    # la moyenne. Ne monter le plancher qu'après avoir mesuré, sur plusieurs
    # runs, que la nouvelle cible est tenue sans relance systématique.
    # 800 → 600 (10/08) : la cible de 800 date du 05/08, dernier jour où le
    # site a publié quelque chose. Depuis, chaque run entame 7 à 9 sujets, n'en
    # mène AUCUN jusqu'à la grille vitrine et meurt sur le quota — la fenêtre
    # glissante ne se recharge jamais, le run suivant démarre à sec. 600 mots
    # reste au-dessus des 500 d'avant le 05/08, donc sans renoncer à la
    # profondeur, mais rend une tentative finançable. Le plancher ne bouge pas.
    # ⚠ Ce n'est PAS le correctif de fond : même finançables, les articles
    # échouent sur le sujet et la matière, pas sur la longueur.
    "article": {"cible": 600, "plancher": 350, "sources": 3},
    # 27/11 — sources: 3 -> 2. Sur 36 breves generees, 11 faisaient 100 a 173
    # mots et n'etaient rejetees que sur ce compte. Exiger 3 attributions dans
    # 130 mots forcait a repartir un fait unique entre trois sources, c'est-a-
    # dire le remplissage qu'on veut supprimer. 2 reste le minimum : avec une
    # seule source, le journal reprend le cadrage de ce media sans aucun
    # contrepoint, ce qui n'est pas neutre meme quand chaque phrase est exacte.
    # 29/11 — plancher 100 -> 0 (decision de Romeo). Mesure du run 46237882481 :
    # sur 11 rejets « matiere », 5 breves etaient BIEN sourcees et mouraient sur
    # 3 a 12 mots manquants (88 mots pour 8 sources citees, 97 pour 3, 95 / 91 /
    # 75 pour 2). Ce plancher datait de l'epoque ou l'etoffement comblait
    # l'ecart ; depuis que l'etoffement est coupe en mode breves (c'est en
    # comblant que le redacteur inventait), il ne protege plus rien et jette du
    # texte entierement ancre. Une breve est breve : sa longueur suit la
    # matiere, et les garde-fous qui restent portent sur le FOND (2 sources
    # distinctes, ancrage phrase par phrase, angle, hierarchie des sources).
    # Seul le cas degenere — zero mot — est encore rejete.
    "breve":   {"cible": 130, "plancher": 0, "sources": 2},
}


def _seuils(article_type: str) -> dict:
    """Seuils applicables au type d'article (les dossiers suivent l'article)."""
    return SEUILS_FORMAT["breve"] if article_type == "breve" else SEUILS_FORMAT["article"]


# Un article long qui revient sous son plancher est-il converti en brève, ou
# relancé en étoffement comme avant ? Mettre à False rétablit exactement le
# comportement d'avant le 02/08 (relance puis rejet), pour comparer.
CONVERSION_BREVE_SI_COURT = True

# Sur un fournisseur GRATUIT, la raison d'être de la conversion (ne pas brûler
# ~35 k tokens PAYANTS en étoffement avant un rejet) disparaît. Cet interrupteur
# OPT-IN, posé par le workflow pour NVIDIA NIM seulement, fait relancer
# l'étoffement au lieu de convertir. Aucun seuil n'est touché : plancher de 350
# mots, sources, garde-fous, fact-check et grille vitrine s'appliquent tels quels.
ETOFFER_AU_LIEU_DE_CONVERTIR = (
    (os.getenv("ETOFFER_AU_LIEU_DE_CONVERTIR", "") or "").strip() == "1")


def _mots_resume_faits(art: dict) -> int:
    """Mots du périmètre d'une BRÈVE : chapeau + 'faits'. Sert à savoir si un
    article long revenu trop court contient malgré tout une brève complète."""
    corps = art.get("corps") or {}
    mots = len(str(corps.get("faits", "") or "").split())
    resume = art.get("resume") or []
    if isinstance(resume, str):
        resume = [resume]
    return mots + sum(len(str(r or "").split()) for r in resume)


def _reduire_en_breve(art: dict) -> None:
    """Ramène un article au format brève, sur place et sans appel Groq.

    Les sections 'contexte' et 'nuances' sont VIDÉES, jamais résumées : sur un
    sujet dont la matière ne portait pas 500 mots, ce sont précisément elles
    que le modèle a remplies avec du cadrage faute de faits — c'est de là que
    viennent les prises de position. Le bloc 'positions' tombe pour la même
    raison : un débat qui n'existe pas dans les sources n'a pas à être mis en
    scène. Ce qui reste (chapeau + faits) est ce qui était réellement sourcé.
    """
    corps = art.setdefault("corps", {})
    corps["contexte"] = ""
    corps["nuances"] = ""
    art["positions"] = {"verifie": False, "label_gauche": "", "label_droite": "", "acteurs": []}

    # ── Chapeau ramené à UNE phrase (12/08) ──────────────────────────────────
    # Oubli de la version initiale : on vidait les sections mais on gardait le
    # chapeau en TROIS phrases du format article. Or « chapeau d'une phrase »
    # est la définition même de la brève, et la grille vitrine le contrôle.
    # Constat sur le run du 12/08 : les DEUX seuls sujets à avoir atteint la
    # grille ont été refusés sur « chapeau de brève : 3 phrase(s) au lieu
    # d'une ». Le correctif de la veille menait enfin les articles jusqu'à la
    # grille — pour les faire buter sur un défaut que la conversion introduisait
    # elle-même.
    # On garde la PREMIÈRE phrase : dans le format article c'est celle qui entre
    # directement dans le fait principal (règle 4 du SYSTEM_PROMPT), les deux
    # suivantes portant l'enjeu et la nuance, hors périmètre d'une brève.
    resume = art.get("resume") or []
    if isinstance(resume, str):
        resume = [resume]
    if len(resume) > 1:
        art["resume"] = [str(resume[0])]
    elif len(resume) == 1:
        # Une seule entrée mais plusieurs phrases dedans : même défaut, autre
        # forme. On coupe à la fin de la première.
        phrases = _couper_phrases(str(resume[0]).strip())
        if len(phrases) > 1:
            art["resume"] = [phrases[0]]


def _mots_totaux(art: dict) -> int:
    """Compte de mots faisant foi pour le plancher éditorial (500 cible /
    400 plancher) ET pour le badge public — chapeau + faits + contexte +
    nuances. Le chapeau compte depuis le 18/07 (décision Nahil) : tant que
    resume_repete_corps + la réparation des doublons empêchent un chapeau
    redondant avec le corps, le compter ne récompense plus l'auto-résumé,
    et ça aligne le chiffre affiché sur ce qu'un lecteur mesure en
    copiant l'article (écart 320 affiché / 417 réels sur l'article
    douleurs-chroniques, qui a motivé ce changement)."""
    corps = art.get("corps") or {}
    mots = sum(len(str(corps.get(k, "") or "").split()) for k in ("faits", "contexte", "nuances"))
    resume = art.get("resume") or []
    if isinstance(resume, str):
        resume = [resume]
    mots += sum(len(str(r or "").split()) for r in resume)
    return mots


def _supprimer_phrases_identiques(art: dict) -> int:
    """Retire les phrases répétées MOT POUR MOT dans l'article.

    Variante stricte de `_supprimer_phrases_dupliquees`, destinée au chemin
    COMMUN de publication — donc appliquée à tous les articles, corrigés ou
    validés du premier coup.

    Mesuré le 15/08 sur les 161 articles longs publiés : 43 contiennent une
    phrase entière dupliquée à l'identique. Exemple réellement en ligne, deux
    fois dans le même article :

        « La gestion sanitaire des vagues de chaleur est un enjeu important
          pour les autorités de santé. »

    La comparaison ignore la casse, les accents, la ponctuation et les espaces
    — « Selon l'Insee, X. » et « Selon l’Insee, X ! » sont la même phrase — mais
    RIEN d'autre. Deux phrases qui disent la même chose avec des mots
    différents sont conservées : les traiter relève de la réécriture, pas d'une
    réparation déterministe, et c'est précisément là que la variante permissive
    fait des dégâts quand on l'applique partout.

    La PREMIÈRE occurrence est toujours gardée, dans l'ordre de lecture
    (résumé → faits → contexte → nuances). Le résumé n'est jamais modifié : il
    sert de référence, une phrase du corps qui le recopie mot pour mot saute.
    """
    def _cle(p: str) -> str:
        s = unicodedata.normalize("NFD", p.lower())
        s = "".join(c for c in s if unicodedata.category(c) != "Mn")
        return re.sub(r"[^a-z0-9]+", "", s)

    corps = art.get("corps", {}) or {}
    resume = art.get("resume") or []
    if isinstance(resume, str):
        resume = [resume]
    vues = set()
    for r in resume:
        for p in _couper_phrases(str(r or "")):
            if len(p.strip()) > 40:
                vues.add(_cle(p))

    n_supp = 0
    for section in ("faits", "contexte", "nuances"):
        texte = corps.get(section, "") or ""
        conservees = []
        for p in _couper_phrases(texte):
            p = p.strip()
            if not p:
                continue
            # Les phrases courtes (transitions, énoncés d'une poignée de mots)
            # ne sont pas dédoublonnées : une répétition y est souvent
            # légitime, et le risque de couper du sens dépasse le gain.
            if len(p) <= 40:
                conservees.append(p)
                continue
            k = _cle(p)
            if k in vues:
                n_supp += 1
                continue
            vues.add(k)
            conservees.append(p)
        if n_supp:
            corps[section] = " ".join(conservees)
    return n_supp


def _supprimer_phrases_dupliquees(art: dict) -> int:
    """Réparation déterministe post-correction : supprime, dans le corps,
    toute phrase quasi identique à une phrase déjà conservée plus haut dans
    l'article (ordre de lecture : résumé → faits → contexte → nuances). La
    PREMIÈRE occurrence est toujours gardée ; c'est la copie qui saute.
    Mêmes critères de similarité que les détecteurs (faits_repetitifs /
    resume_repete_corps) pour que ce que l'un détecte, l'autre le répare.
    Retourne le nombre de phrases supprimées. Ne touche jamais au résumé."""
    import difflib
    corps = art.get("corps", {}) or {}

    def _ngrams5(t):
        mots = re.findall(r"\w+", t.lower())
        return {" ".join(mots[k:k + 5]) for k in range(len(mots) - 4)}

    # Référentiel initial : les phrases du résumé (jamais modifiées ici)
    resume = art.get("resume") or []
    if isinstance(resume, str):
        resume = [resume]
    gardees = []  # (noyau, ngrams) des phrases conservées
    for r in resume:
        for p in _couper_phrases(str(r or "")):
            if len(p.strip()) > 40:
                noyau = _ATTRIB_PREFIX_RE.sub("", p.strip())
                gardees.append((noyau, _ngrams5(noyau)))

    # ── 26/08 : UNE RÉPARATION NE DOIT PAS RENDRE L'ARTICLE IMPUBLIABLE ─────
    # Run 279 : les deux seuls articles ayant passé le fact-check ont été
    # rejetés ensuite pour longueur insuffisante. Le log dit pourquoi :
    #
    #     [VERIF] aucun bloquant — publié
    #     [RÉPARATION] 5 phrase(s) dupliquée(s) supprimée(s) après correction
    #     [REJET VITRINE] total trop court (325 mots, minimum 400)
    #
    # L'article faisait 643 mots au journal juste avant : cette fonction en a
    # retiré la moitié. Ce n'est donc pas « Mistral écrit court » — c'est notre
    # propre réparation qui coupe sous le plancher, APRÈS validation éditoriale.
    #
    # ⚠ ET ELLE COUPE SUR UN CRITÈRE MESURÉ COMME NON FIABLE. Le référentiel
    # inclut le CHAPEAU. Or le 28/07, étendre `resume_repete_corps` au-delà des
    # « faits » a été testé puis ÉCARTÉ : le taux passait de 7 % à 41-95 %,
    # « un chapeau partage forcément des groupes de mots avec le corps qu'il
    # résume ». Ce critère a été refusé pour DÉTECTER, et il sert ici à
    # SUPPRIMER. Mesuré sur 70 articles publiés rejoués dans cette fonction :
    # 108 phrases supprimées, dont 49 (45 %) à cause du seul chapeau.
    #
    # On ne retire pas le chapeau du référentiel — la charte règle 1 compte
    # bien le résumé dans « une idée = une seule apparition », et supprimer
    # cette comparaison relâcherait un garde-fou éditorial réel. On borne
    # l'EFFET : la suppression s'arrête net avant de faire passer le corps sous
    # le plancher de publication. Un doublon qui subsiste est un défaut de
    # style ; un article amputé sous le plancher est un article perdu.
    _plancher = _seuils("actu")["plancher"]
    _mots_restants = sum(len(str(corps.get(sec) or "").split())
                         for sec in ("faits", "contexte", "nuances"))

    n_supp = 0
    _plancher_atteint = False
    for section in ("faits", "contexte", "nuances"):
        texte = corps.get(section, "") or ""
        phrases = [p.strip() for p in _couper_phrases(texte) if p.strip()]
        conservees = []
        for p in phrases:
            if len(p) <= 40:
                conservees.append(p)
                continue
            noyau = _ATTRIB_PREFIX_RE.sub("", p)
            ng = _ngrams5(noyau)
            doublon = any(
                len(ng & ng_g) >= 3
                or difflib.SequenceMatcher(None, noyau.lower(), n_g.lower()).ratio() > 0.62
                for n_g, ng_g in gardees
            )
            if doublon and _mots_restants - len(p.split()) >= _plancher:
                n_supp += 1
                _mots_restants -= len(p.split())
            else:
                if doublon:
                    _plancher_atteint = True
                conservees.append(p)
                gardees.append((noyau, ng))
        corps[section] = " ".join(conservees)
    art["corps"] = corps
    if _plancher_atteint:
        print(f"     [RÉPARATION] ⚠ plancher de publication atteint "
              f"({_plancher} mots) — doublon(s) conservé(s) plutôt que "
              f"d'amputer l'article")
    return n_supp


_ATTRIB_DEBUT_RE = re.compile(r"^\s*[«\"]?\s*(?:Selon|D['’]après)\b", re.IGNORECASE)

# Au-delà de ce total, l'article devient une litanie de « Selon X » — le
# corpus publié plafonnait à 26 occurrences par article (médiane : 10).
MAX_ATTRIBUTIONS_SELON = 7


def attributions_trop_repetitives(art: dict) -> list[str]:
    """Détecte le tic de style « Selon X » : deux phrases consécutives qui
    commencent par Selon/D'après, ou densité globale excessive. Défaut de
    style non bloquant — corrigé via la relance combinée."""
    corps = art.get("corps", {}) or {}
    textes = [str(corps.get(s, "") or "") for s in ("faits", "contexte", "nuances")]
    resume = art.get("resume")
    if isinstance(resume, list):
        textes.append(" ".join(str(p) for p in resume))

    feedback = []
    total = 0
    for texte in textes:
        total += len(re.findall(r"\b(?:Selon|D['’]après)\s", texte, re.IGNORECASE))
        phrases = [p for p in _couper_phrases(texte) if p.strip()]
        consecutives = 0
        for ph in phrases:
            if _ATTRIB_DEBUT_RE.match(ph):
                consecutives += 1
                if consecutives == 2 and len(feedback) < 4:
                    feedback.append(f"phrases consécutives en « Selon… » : « {ph[:70]}… »")
            else:
                consecutives = 0
    if total > MAX_ATTRIBUTIONS_SELON:
        feedback.append(f"{total} « Selon/D'après » au total (maximum : {MAX_ATTRIBUTIONS_SELON})")
    return feedback


# ── Règle 10 — fusion des sources obligatoire ────────────────────────────────
# attributions_trop_repetitives ne compte QUE les formes « Selon / D'après »
# (règle 4, qui encourage justement à VARIER les formes). Un article qui empile
# une phrase par source en variant le verbe passe donc entre les mailles des
# deux garde-fous : « …, indique Le Monde. … selon Le Figaro. RFI rapporte
# que… Numerama note que… BFM TV indique que… 01net précise que…
# Universfreebox souligne que… » — constat 28/07 sur l'article Huawei, où la
# section « Les faits » alignait 7 sources en 7 phrases quasi interchangeables
# pour un même fait, exactement ce que la règle 10 interdit. Le contrôle LLM
# l'avait vu mais classé « défaut de style non bloquant ».
_ATTRIB_VERBES = (
    r"indique|indiquent|rapporte|rapportent|note|notent|précise|précisent|"
    r"souligne|soulignent|estime|estiment|explique|expliquent|affirme|"
    r"affirment|ajoute|ajoutent|relève|relèvent|observe|observent|"
    r"constate|constatent|détaille|détaillent|confirme|confirment|"
    r"écrit|écrivent|rappelle|rappellent"
)
# Un nom de source : 1 à 3 mots commençant par une majuscule ou un chiffre
# (« Le Monde », « BFM TV », « 01net », « Universfreebox »).
#
# AUDIT 12/08 — deux angles morts mesurés sur les 161 articles publiés, qui
# faisaient tomber la détection d'empilement à 13 % là où le comptage manuel
# des phrases attribuées consécutives en trouve 40 % :
#
#  1. le nom précédé d'un ARTICLE n'était pas vu. « Selon le WHO », « D'après
#     le Pasteur » : après « Selon », le motif exigeait une majuscule, or il
#     rencontrait « le ». Aucune capture — donc une phrase pourtant attribuée
#     comptait comme non attribuée, ce qui CASSAIT la série de consécutives.
#  2. un nom contenant un mot en minuscule était TRONQUÉ à son premier mot :
#     « D'après Santé publique France » ne rendait que « Santé ». Le même
#     organisme apparaissait alors sous plusieurs noms selon la phrase, ce qui
#     gonflait artificiellement le compte de sources DISTINCTES ici, et le
#     faussait ailleurs.
#
# Cas d'école : articles/rougeole-antiviral-etude.html — 5 phrases attribuées
# d'affilée dans « Les faits », 0 détectée avant ce correctif.
#
# Le mot en minuscule n'est accepté qu'ENTRE deux mots capitalisés (« Santé
# publique France »), et jamais s'il s'agit d'une conjonction : sans cette
# exclusion, « Selon Le Monde et Le Figaro » se capturerait comme le nom
# unique « Le Monde et Le », fusionnant deux sources distinctes en une.
_MOT_MAJ = r"[A-ZÀ-ÖØ-Þ0-9][\wÀ-ÖØ-öø-ÿ’'\-]*"
_MOT_LIAISON = r"(?!(?:et|ou|avec|puis|selon|mais|dont|qui|que)\s)[a-zà-öø-ÿ][\wÀ-ÖØ-öø-ÿ’'\-]*"
# Queue en minuscules des noms d'institutions françaises : « Cour des comptes »,
# « Défenseur des droits », « Autorité de la concurrence ». Elle n'est acceptée
# qu'introduite par de/des/du/d', ce qui la borne — sans cette contrainte, le
# motif continuerait à avaler la phrase après le nom.
_QUEUE_INSTIT = r"(?:\s+(?:des?|du|d['’])\s*[a-zà-öø-ÿ][\wÀ-ÖØ-öø-ÿ’'\-]*){0,2}"
_NOM_SOURCE = rf"{_MOT_MAJ}(?:\s+(?:{_MOT_LIAISON}\s+)?{_MOT_MAJ}){{0,2}}{_QUEUE_INSTIT}"
# Article ou préposition facultatif devant le nom (« selon le WHO »,
# « d'après l'Inserm », « selon la Cour des comptes »).
_DET_SOURCE = r"(?:l['’]|le\s+|la\s+|les\s+|du\s+|des\s+|de\s+la\s+)?"
_ATTRIB_TOUTE_FORME_RE = re.compile(
    rf"(?:[Ss]elon|[Dd]['’]après)\s+{_DET_SOURCE}({_NOM_SOURCE})"
    rf"|({_NOM_SOURCE})\s+(?:{_ATTRIB_VERBES})\b"
    rf"|(?:{_ATTRIB_VERBES})\s+({_NOM_SOURCE})"
)
# Mots qui ouvrent une phrase et seraient pris pour un nom de source.
_FAUX_NOMS = {
    "le", "la", "les", "ce", "cette", "ces", "il", "elle", "ils", "elles",
    "cela", "en", "de", "des", "du", "un", "une", "on", "leur", "leurs",
    "son", "sa", "ses", "cet", "par", "pour", "dans", "mais", "or", "et",
    "l", "d", "qui", "que", "dont", "où", "ainsi", "enfin", "outre",
}
# Au-delà de ce nombre de phrases consécutives portant chacune une source
# DIFFÉRENTE, on considère l'empilement caractérisé.
MAX_SOURCES_EMPILEES = 4
# Nombre de sources DISTINCTES qu'il faut voir dans cette série pour parler
# d'empilement.
#
# MESURE 12/08 sur les 161 articles longs publiés, taux de déclenchement :
#
#   série >=4 phrases   sources distinctes >=4   26 / 161  (16 %)   ← avant
#   série >=4 phrases   sources distinctes >=3   30 / 161  (19 %)
#   série >=4 phrases   sources distinctes >=2   31 / 161  (19 %)   ← retenu
#   série >=3 phrases   sources distinctes >=2   49 / 161  (30 %)   ← écarté
#
# Exiger 4 sources distinctes ratait le défaut le plus courant : la MÊME source
# étalée sur plusieurs phrases consécutives au lieu d'être fusionnée en une
# (« Selon le CERN, … D'après le CERN, … » ; trois phrases d'affilée attribuées
# à Futura Sciences dans volcan-inconnu-sicile). C'est la règle 1 (une idée =
# une apparition) autant que la règle 10, et le lecteur y lit exactement le
# même défaut : un paragraphe qui avance par empilement d'attributions.
#
# Les 5 articles gagnés par ce passage de 4 à 2 ont été relus un par un : les
# 5 sont de vrais défauts, aucun faux positif. Le passage à une série de 3
# phrases a en revanche été écarté — 30 % du corpus pour un défaut à relance
# corrective, et la règle du projet est « précision > rappel » sur ces
# garde-fous, le quota Groq étant la ressource rare.
MIN_SOURCES_DISTINCTES_EMPILEES = 2


def nom_source_normalise(nom: str) -> str:
    """Clé de comparaison de deux noms de sources : accents, casse, espaces et
    ponctuation retirés.

    AUDIT 12/08 — un même organisme apparaît sous plusieurs orthographes selon
    l'endroit où le modèle l'a repris : « Santepubliquefrance » (repris du nom
    de domaine) et « Santé publique France » (repris du texte) cohabitent dans
    un même article — mesuré sur articles/rougeole-antiviral-etude.html, où il
    est ainsi compté DEUX fois dans les 6 sources affichées au lecteur. Toute
    comparaison de noms de sources doit passer par cette clé, jamais par une
    égalité de chaînes."""
    sans_accent = unicodedata.normalize("NFD", nom.lower())
    sans_accent = "".join(c for c in sans_accent if unicodedata.category(c) != "Mn")
    return re.sub(r"[^a-z0-9]+", "", sans_accent)


def _sources_attribuees(phrase: str) -> set:
    """Noms de sources auxquels une phrase attribue explicitement un fait,
    toutes formes confondues (« selon X », « X indique », « indique X »).

    Dédoublonne sur `nom_source_normalise` : deux orthographes du même
    organisme dans une même phrase ne comptent que pour UNE source, sans quoi
    le seuil d'empilement se franchit tout seul sur une source unique."""
    par_cle: dict[str, str] = {}
    for m in _ATTRIB_TOUTE_FORME_RE.finditer(phrase):
        nom = (m.group(1) or m.group(2) or m.group(3) or "").strip()
        if not nom:
            continue
        premier = nom.split()[0].lower().strip("’'")
        if premier in _FAUX_NOMS or len(nom) < 2:
            continue
        cle = nom_source_normalise(nom)
        if not cle:
            continue
        # À clé égale, on garde la forme la plus complète (« Santé publique
        # France » plutôt que « Santé »), c'est elle qui sera montrée au modèle
        # dans le message de relance.
        if len(nom) > len(par_cle.get(cle, "")):
            par_cle[cle] = nom
    return set(par_cle.values())


# ── Incohérence temporelle titre ↔ faits ─────────────────────────────────────
# Le pipeline agrège des sources publiées à des dates différentes sur un même
# événement. Quand le titre est repris d'une dépêche écrite AVANT l'événement
# et le corps de dépêches écrites APRÈS, l'article annonce au futur ce qu'il
# raconte ensuite au passé — constat 28/07 sur l'article CXMT, titré
# « s'apprête à réaliser la plus grosse levée de fonds » alors que « Les faits »
# décrivent l'introduction en Bourse déjà cotée (« a flambé de plus de 500 %
# lors de sa première journée de cotation »). Ni les garde-fous ni le
# fact-check LLM ne l'avaient vu.
_TITRE_PROSPECTIF_RE = re.compile(
    r"s['’]appr[êe]te à|se pr[ée]pare à|est sur le point de|en passe de|"
    r"va bient[ôo]t|pr[ée]voit de|envisage de|devrait bient[ôo]t",
    re.IGNORECASE,
)
# Marqueurs d'un événement DÉJÀ survenu (passé composé d'accomplissement).
_FAIT_ACCOMPLI_RE = re.compile(
    r"\ba (?:flamb[ée]|bondi|grimp[ée]|chut[ée]|d[ée]coll[ée]|lev[ée]|r[ée]alis[ée]|"
    r"conclu|sign[ée]|annonc[ée]|ouvert|cl[ôo]tur[ée]|d[ée]but[ée])\b|"
    r"s['’]est (?:envol[ée]|effondr[ée]|conclu[e]?)\b|"
    r"lors de sa premi[èe]re (?:journ[ée]e|s[ée]ance)\b|"
    r"\bont (?:lev[ée]|r[ée]alis[ée]|conclu|sign[ée])\b",
    re.IGNORECASE,
)


_MOIS_FR = {m: i + 1 for i, m in enumerate(
    "janvier février mars avril mai juin juillet août septembre octobre novembre décembre".split())}
EVENEMENT_AGE_MAX_J = 30
_EVT_DATE_RE = re.compile(
    # 16/12 : « a lancé le 20 juillet 2026 » (consultation de la Commission,
    # close en septembre, publiée en décembre) passait. Verbes ajoutés après
    # mesure sur 173 chapeaux : un seul déclenchement de plus, UrBaCS (avril).
    r"(?:\b(?:a|ont)\s+(?:publié|présenté|dévoilé|rendu public|rendu publique|diffusé|mis en ligne"
    r"|lancé|ouvert|annoncé|adopté|signé|inauguré)"
    r"|\bpubliée?s?|\b(?:publie|publient|dévoile|dévoilent|lance|lancent)\b"
    r"|\blancée?s?\b|\bannoncée?s?\b|\badoptée?s?\b)[^.]{0,60}?\ble\s+(\d{1,2})(?:er)?\s+(" + "|".join(_MOIS_FR) + r")\s+(\d{4})",
    re.IGNORECASE)


def evenement_ancien(art: dict, aujourd_hui=None) -> str:
    """Le CHAPEAU date lui-même la publication de son document (« ont publié le
    29 juin 2026 ») et cette date a plus de EVENEMENT_AGE_MAX_J jours : ce n'est
    pas une actualité. Rend la date trouvée, sinon "". Ne lève jamais.

    Ajouté le 15/12 : la règle des 7 jours juge l'item RSS, pas le document. Un
    item récent peut porter une étude de juin (Alcoomètre, éolien CNRS-Ifremer,
    publiées en décembre comme des nouvelles, relevé par une relecture externe).
    On ne lit que la date que le texte AFFIRME : aucune déduction, aucun risque
    de confondre un antécédent cité plus loin avec l'événement."""
    try:
        from datetime import date as _date
        chapeau = " ".join(art.get("resume") or []) if isinstance(art.get("resume"), list) else str(art.get("resume") or "")
        m = _EVT_DATE_RE.search(chapeau)
        if not m:
            return ""
        d = _date(int(m.group(3)), _MOIS_FR[m.group(2).lower()], int(m.group(1)))
        ref = aujourd_hui or datetime.now().date()
        if (ref - d).days > EVENEMENT_AGE_MAX_J:
            return f"{m.group(1)} {m.group(2)} {m.group(3)}"
    except Exception:  # noqa: BLE001
        return ""
    return ""


_MOIS_ABR = {"janv": 1, "févr": 2, "fevr": 2, "mars": 3, "avr": 4, "mai": 5, "juin": 6,
             "juil": 7, "août": 8, "aout": 8, "sept": 9, "oct": 10, "nov": 11, "déc": 12, "dec": 12}


def _date_source(s: str):
    """Date COMPLÈTE d'une source (« 28 avril 2026 », « 1er décembre 2023 »,
    « 03 Déc 2026 », « 2026-07-04 », « 16/04/2020 ») ; None pour une année ou un
    mois seuls, ou un format inconnu. Ne lève jamais."""
    from datetime import date as _date
    try:
        s = str(s or "").strip()
        m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})(?:[T ].*)?", s)
        if m:
            return _date(int(m[1]), int(m[2]), int(m[3]))
        m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", s)
        if m:
            return _date(int(m[3]), int(m[2]), int(m[1]))
        m = re.fullmatch(r"(\d{1,2})(?:er)?\s+([A-Za-zÀ-ÿ]+)\.?\s+(\d{4})", s)
        if m:
            mois = m[2].lower()
            n = _MOIS_FR.get(mois) or _MOIS_ABR.get(mois[:4]) or _MOIS_ABR.get(mois[:3])
            if n:
                return _date(int(m[3]), n, int(m[1]))
    except Exception:  # noqa: BLE001
        return None
    return None


def source_origine_ancienne(art: dict, url_origine: str, aujourd_hui=None) -> str:
    """Le document qui a déclenché le sujet (le lien de l'item RSS) est cité, et
    sa date complète a plus de EVENEMENT_AGE_MAX_J jours. Rend la date, sinon "".

    16/12 : « Santé publique France lance le réseau UrBaCS » publiée le 16/12 sur
    une page du 28 avril ; la mortalité de la canicule de juin publiée le 11/12
    sur des sources du 3 juillet. Le chapeau n'y date rien : `evenement_ancien`
    ne pouvait pas les voir. On ne lit QUE la source d'origine — une règle sur
    toutes les sources aurait rejeté la Cour des comptes européenne (rapport daté
    « 2026 » seulement, contexte de 2021 et 2023) et l'Inserm du 3 décembre
    (pages de fond plus anciennes). Une date réduite à l'année ne décide rien."""
    try:
        import editorial_quality as _eq
        cible = _eq._canonical_url(url_origine or "")
        if not cible:
            return ""
        ref = aujourd_hui or datetime.now().date()
        for s in art.get("sources") or []:
            if not isinstance(s, dict) or _eq._canonical_url(str(s.get("url") or "")) != cible:
                continue
            d = _date_source(s.get("date"))
            if d and (ref - d).days > EVENEMENT_AGE_MAX_J:
                return str(s.get("date")).strip()
    except Exception:  # noqa: BLE001
        return ""
    return ""


def _fin_de_mois_source(s: str):
    """« 2026-05 » ou « mai 2026 » → dernier jour du mois ; sinon None."""
    import calendar
    from datetime import date as _date
    try:
        s = str(s or "").strip()
        m = re.fullmatch(r"(\d{4})-(\d{2})", s)
        if m:
            y, mo = int(m[1]), int(m[2])
        else:
            m = re.fullmatch(r"([A-Za-zÀ-ÿ]+)\s+(\d{4})", s)
            if not m or m[1].lower() not in _MOIS_FR:
                return None
            y, mo = int(m[2]), _MOIS_FR[m[1].lower()]
        return _date(y, mo, calendar.monthrange(y, mo)[1])
    except Exception:  # noqa: BLE001
        return None


def sources_toutes_anciennes(art: dict, aujourd_hui=None) -> str:
    """CHAQUE source citée porte une date qui a plus de EVENEMENT_AGE_MAX_J jours :
    aucun document récent, donc pas d'actualité. Rend l'âge minimal (« 73 jours »),
    sinon "". Ne lève jamais.

    19/12 : « Budget 2027 : amendement UDR » publiée le 16/12 sur un amendement du
    4 octobre et un rapport de mai. La date était dans « Les faits » (« présenté
    par le groupe UDR le 4 octobre »), pas dans le chapeau, et le lien RSS n'était
    pas parmi les sources : `evenement_ancien` et `source_origine_ancienne` se
    taisaient. Une source non datée, datée de l'année seule ou récente suffit à
    ne rien décider : la Cour des comptes européenne (rapport « 2026 ») et France
    Vaccins (sources non datées) ne déclenchent pas. Un mois seul compte à partir
    de son dernier jour. Mesuré sur 176 articles publiés : 13 déclenchements (7 %),
    tous des faits anciens (Alcoomètre, UrBaCS, canicule de juin, Canadair 2025,
    jeux sur disque 2023…)."""
    try:
        ref = aujourd_hui or datetime.now().date()
        sources = [s for s in (art.get("sources") or []) if isinstance(s, dict)]
        if not sources:
            return ""
        ages = []
        for s in sources:
            d = _date_source(s.get("date")) or _fin_de_mois_source(s.get("date"))
            if not d:
                return ""
            ages.append((ref - d).days)
        if min(ages) > EVENEMENT_AGE_MAX_J:
            return f"{min(ages)} jours"
    except Exception:  # noqa: BLE001
        return ""
    return ""


# ── UNE BRÈVE S'APPUIE SUR UN TEXTE LU, PAS SUR UN TITRE (21/12) ─────────────
CHAPEAU_SOURCE_LUE_MIN = 800     # caractères : un titre ou un résumé en fait 200
CHAPEAU_COUVERTURE_MIN = 0.35
_CHAPEAU_MOTS_VIDES = frozenset(
    "apres avant cette leurs entre selon depuis premiere premier contre toute "
    "toutes comme alors plusieurs notamment ainsi france francais francaise".split())


def _mots_du_fait(texte) -> set:
    plat = "".join(c for c in unicodedata.normalize("NFD", str(texte or "").lower())
                   if unicodedata.category(c) != "Mn")
    return ({m[:7] for m in re.findall(r"[a-z0-9]{5,}", plat) if m not in _CHAPEAU_MOTS_VIDES}
            | set(re.findall(r"\d[\d,.]*", plat)))


# Les 13 pages ouvertes trouvées le 22/12 sur dix sujets couvraient de 0,50 à 1
# du titre ; « Donald Trump » seul en couvre 0,4 sur « Eisenkot va rencontrer
# Donald Trump », d'où au moins trois mots.
LUE_COUVERTURE_MIN, LUE_MOTS_MIN = 0.5, 3


def couverture_lue(source: dict, fait: set) -> float:
    """Part du titre du sujet que porte ce texte, s'il a été lu en entier ;
    0 pour un titre, un résumé, ou une page qui parle d'autre chose."""
    texte = str(source.get("snippet") or "")
    if not fait or len(texte) < CHAPEAU_SOURCE_LUE_MIN:
        return 0.0
    communs = len(fait & _mots_du_fait(texte))
    part = communs / len(fait)
    return part if part >= LUE_COUVERTURE_MIN and communs >= LUE_MOTS_MIN else 0.0


def chapeau_sans_source_lue(art: dict, sources_fournies: list,
                            contenu_origine: str = "") -> str:
    """Aucune source citée, LUE au-delà du titre, ne raconte ce que dit le
    chapeau : rend la couverture trouvée (« 20 % »), sinon "". Ne lève jamais.

    21/12 : « Tribune d'économistes : pas de tronçonneuse » tenait du seul titre
    d'un article du Monde (207 caractères reçus) ; la page du Sénat citée à côté
    parlait d'autre chose. L'ancrage par phrases ne voit rien : chaque mot est
    bien dans un extrait, mais personne n'a lu l'article.
    Mesuré sur les 17 brèves de décembre dont les extraits sont conservés : la
    tribune est à 0,20, la plus faible des publiées à 0,63, et la seule source en
    anglais qui traite du sujet à 0,42 — d'où 0,35."""
    try:
        resume = art.get("resume")
        fait = _mots_du_fait(f"{art.get('titre') or ''} "
                             f"{' '.join(resume) if isinstance(resume, list) else resume or ''}")
        if not fait:
            return ""
        citees = [_ancrage_url(s.get("url")) for s in (art.get("sources") or [])
                  if isinstance(s, dict) and s.get("url")]
        textes = [str(contenu_origine or "")]
        for s in sources_fournies or []:
            u = _ancrage_url(s.get("url")) if isinstance(s, dict) else ""
            if u and any(u == c or u.startswith(c) or c.startswith(u) for c in citees if c):
                textes.append(str(s.get("snippet") or ""))
        meilleur = max((len(fait & _mots_du_fait(t)) / len(fait) for t in textes
                        if len(t) >= CHAPEAU_SOURCE_LUE_MIN), default=0.0)
        if meilleur < CHAPEAU_COUVERTURE_MIN:
            return f"{meilleur:.0%}".replace("%", " %")
    except Exception:  # noqa: BLE001
        return ""
    return ""


# ── LES DEUX CONTRÔLES DURS DU GARDE FINAL, VUS AVANT LA VÉRIFICATION (16/12) ─
# Sur les 30 runs du 13 au 16/12, 19 brèves admises par la vitrine, 8 supprimées
# ensuite par `editorial_quality` : 3 doublons, et 5 pour « information répétée »
# ou « chronologie contradictoire » — après génération ET fact-check complets,
# sans aucune chance de correction. Ces deux contrôles sont déterministes : on
# les évalue ici sur l'article en mémoire, avec les MÊMES fonctions
# (`timeline_conflict`, `repeated_statement`), jamais une copie de leur règle.
# Le garde final reste en place et décide toujours en dernier.
# Mesuré sur les 24 brèves en ligne : répétition 3/24 (trois vraies redites),
# chronologie 2/24 (SpaceX, vrai défaut ; Lula, élection à venir, fausse alerte).
_ACCENTUEES = set("éèêëàâäçùûüîïôöœÉÈÊËÀÂÇÙÛÎÏÔŒ")


# Mots courants dont la forme sans accent n'existe ni en français ni en anglais.
# Minuscules seulement : « Etats-Unis » et « Elysée » restent admis.
_SANS_ACCENT_FAUX = frozenset(
    "emeute emeutes prefet prefets economie economique economiques interieur exterieur "
    "matiere matieres materiel materiels degradation degradations reassurance depasse "
    "depassent prejuge prejudice etat etats societe societes sante securite deputes "
    "ministere ministeres regle regles annee annees apres etude etudes francais francaise "
    "europeen europeenne europeens epidemie epidemies decret decrets fevrier aout decembre "
    "electricite energie numerique numeriques hopital hopitaux medecin medecins derniere "
    "dernieres enquete enquetes liees probleme problemes systeme systemes periode periodes "
    "deja egalement plutot etre ete methode methodes".split())


def texte_sans_accents(art: dict) -> bool:
    """Vrai si un texte d'au moins 300 lettres en compte moins de 1 % d'accentuées.

    16/12 : la brève Copernicus est revenue de la correction ENTIÈREMENT sans
    accents (titre, texte, titres et dates des sources). Mesuré sur 186 pages en
    ligne : médiane 3,67 % de lettres accentuées, minimum d'un texte normal
    2,35 %, cette brève 0,42 % (gabarit compris). Aucun réglage fin : on ne
    sépare que l'évident. Pas de réparation possible, le texte est rejeté."""
    try:
        res = art.get("resume") or []
        if isinstance(res, str):
            res = [res]
        corps = art.get("corps") or {}
        texte = " ".join([str(art.get("titre") or "")] + [str(r or "") for r in res]
                         + [str(corps.get(k) or "") for k in ("faits", "contexte", "nuances")])
        # 23/12 : perte PARTIELLE (« emeutes », « prefet », « prejuge » pour
        # préjudice), sous le radar du pourcentage. Deux mots distincts qui
        # n'existent pas sans accent suffisent : 1 page sur 251, la bonne.
        if len(_SANS_ACCENT_FAUX & set(re.findall(r"\b[a-zà-ÿœ]+\b", texte))) >= 2:
            return True
        lettres = [c for c in texte if c.isalpha()]
        if len(lettres) < 300:
            return False
        return sum(c in _ACCENTUEES for c in lettres) / len(lettres) < 0.01
    except Exception:  # noqa: BLE001
        return False


COPIE_MOTS_MAX = 15


def _mots_nus(texte: str) -> list:
    t = unicodedata.normalize("NFD", str(texte or "").lower())
    return re.findall(r"[a-z0-9]+", "".join(c for c in t if not unicodedata.combining(c)))


def phrases_copiees(art: dict, textes: list, n: int = COPIE_MOTS_MAX) -> list:
    """Phrases qui reprennent au moins `n` mots d'affilée d'UNE source, hors
    citation entre guillemets.

    23/12 : la brève « garantie émeutes » était à 82 % faite de suites de huit
    mots de La Croix, celle de Huancavelica à 78 % (62 mots d'affilée). Sur 18
    brèves, médiane 35 % : aucune règle n'interdisait de recopier. Sert à
    demander une réécriture, jamais à rejeter."""
    try:
        grammes = set()
        for texte in textes or []:
            mots = _mots_nus(texte)
            grammes.update(tuple(mots[i:i + n]) for i in range(len(mots) - n + 1))
        if not grammes:
            return []
        copies = []
        for _section, _para, phrase in _phrases_garde_final(art):
            hors_citation = re.split(r"«[^»]*»|“[^”]*”|\"[^\"]*\"",
                                     re.sub(r"\[\d+\]", "", phrase))
            for morceau in hors_citation:
                mots = _mots_nus(morceau)
                if any(tuple(mots[i:i + n]) in grammes for i in range(len(mots) - n + 1)):
                    copies.append(phrase.strip())
                    break
        return copies
    except Exception:  # noqa: BLE001 — un contrôle de forme ne fait pas tomber un sujet
        return []


def _phrases_garde_final(art: dict) -> list:
    """[(section, n° de paragraphe, phrase)] dans l'ordre de lecture ; section
    'resume' pour le chapeau. Découpage de `editorial_quality._sentences`."""
    import editorial_quality as _eq
    out = []
    res = art.get("resume") or []
    if isinstance(res, str):
        res = [res]
    for i, r in enumerate(res):
        for s in _eq._sentences(str(r or "")):
            out.append(("resume", i, s))
    corps = art.get("corps") or {}
    for sec in ("faits", "contexte", "nuances"):
        for i, para in enumerate(str(corps.get(sec, "") or "").split("\n")):
            for s in _eq._sentences(para):
                out.append((sec, i, s))
    return out


def _phrase_qui_repete(art: dict):
    """Première phrase dont l'ajout fait déclencher `repeated_statement`, ou None.
    Le garde final sert d'oracle : on n'en réécrit pas la règle."""
    import editorial_quality as _eq
    phrases = _phrases_garde_final(art)
    for k in range(1, len(phrases)):
        if _eq.repeated_statement(" ".join(p[2] for p in phrases[:k + 1])):
            return phrases[k]
    return None


def defauts_garde_final(art: dict) -> dict:
    """{'repetition': [phrase], 'chronologie': [phrases au futur]} ; {} si rien
    ou si le module est illisible. Ne lève jamais."""
    try:
        import editorial_quality as _eq
        out = {}
        rep = _phrase_qui_repete(art)
        if rep:
            out["repetition"] = [rep[2]]
        phr = _phrases_garde_final(art)
        lead_faits = " ".join(p[2] for p in phr if p[0] in ("resume", "faits"))
        if _eq.timeline_conflict(lead_faits):
            out["chronologie"] = [p[2] for p in phr if p[0] in ("resume", "faits")
                                  and _eq._FUTURE_RE.search(p[2])][:3]
        return out
    except Exception:  # noqa: BLE001
        return {}


def retirer_repetitions_garde_final(art: dict, max_retraits: int = 3) -> int:
    """Retire du CORPS la phrase qui répète une information déjà donnée, tant que
    le garde final la verrait ; jamais le chapeau. Retourne le nombre retiré."""
    try:
        import editorial_quality as _eq
    except Exception:  # noqa: BLE001
        return 0
    n = 0
    while n < max_retraits:
        rep = _phrase_qui_repete(art)
        if not rep or rep[0] == "resume":
            break
        sec, i, phrase = rep
        corps = art.get("corps") or {}
        paras = str(corps.get(sec, "") or "").split("\n")
        restantes = [s for s in _eq._sentences(paras[i]) if s != phrase]
        if len(restantes) == len(_eq._sentences(paras[i])):
            break
        paras[i] = " ".join(restantes)
        corps[sec] = "\n".join(paras).strip()
        art["corps"] = corps
        n += 1
    return n


def incoherence_temporelle(art: dict) -> list[str]:
    """Titre annonçant un événement à venir alors que « Les faits » le
    décrivent comme déjà survenu. On n'examine que le DÉBUT des faits (le fait
    principal du jour) pour ne pas confondre avec un antécédent historique
    mentionné plus loin."""
    titre = str(art.get("titre", "") or "")
    m_titre = _TITRE_PROSPECTIF_RE.search(titre)
    if not m_titre:
        return []
    faits = str((art.get("corps", {}) or {}).get("faits", "") or "")
    m_fait = _FAIT_ACCOMPLI_RE.search(faits[:400])
    if not m_fait:
        return []
    return [
        f"le titre annonce un événement à venir (« {m_titre.group(0)} ») alors que "
        f"« Les faits » le décrivent comme déjà survenu (« …{m_fait.group(0)}… ») — "
        f"le titre vient probablement d'une source publiée avant l'événement"
    ]


# ── Neutralité — prise de position éditoriale ────────────────────────────────
# Le chapeau et « Débats et nuances » exposent des faits, des limites et des
# incertitudes (règle 2), jamais ce qu'un acteur DOIT faire. Constat 28/07 sur
# l'article Perenco/RDC : « Les autorités congolaises doivent prendre des
# mesures pour réguler les activités des entreprises pétrolières et protéger
# l'environnement, comme le souligne Viralmag » — une injonction politique,
# adossée qui plus est à une source tertiaire. Attribuer une injonction à une
# source ne la rend pas neutre : si une ONG réclame une mesure, il faut
# l'écrire comme SA demande (« HRW demande que… »), jamais comme une nécessité
# énoncée par le journal. Taux mesuré sur les 150 articles publiés : 5 %, et
# les 7 cas relevés sont tous de véritables prises de position.
_PRISE_DE_POSITION_RE = re.compile(
    r"\b(?:les autorit[ée]s(?:\s+\w+)?|le gouvernement|l['’][ÉEe]tat|les pouvoirs publics|"
    r"les entreprises|la communaut[ée] internationale|les d[ée]cideurs|les industriels|"
    r"les institutions)\s+(?:\w+\s+){0,3}?doi(?:t|vent)\b"
    r"|\bil est (?:urgent|imp[ée]ratif) (?:de|d['’]|que)\b"
    # AUDIT 12/08 — « Il est essentiel de renforcer la vigilance et les mesures
    # de prévention » constituait à elle seule la moitié de la section « Débats
    # et nuances » de articles/rougeole-antiviral-etude.html : une injonction du
    # journal, publiée, non détectée. Même famille que « urgent/impératif », qui
    # était déjà couverte.
    #
    # Mesuré sur les 161 articles longs publiés :
    #   essentiel|crucial|primordial|indispensable         12 / 161  ( 7 %)  ← retenu
    #   + nécessaire                                       20 / 161  (12 %)  ← écarté
    #   + important                                        80 / 161  (50 %)  ← écarté
    #
    # « important » est le piège déjà documenté le 28/07 sur cliches_ia :
    # « il est important de noter que » est un connecteur français courant, pas
    # une prise de position. « nécessaire » est écarté pour une raison propre au
    # sujet : « il est nécessaire de poursuivre les recherches » est la réserve
    # scientifique standard, exactement ce que « Débats et nuances » doit
    # contenir — le motif punirait le bon comportement.
    #
    # Les verbes de MONSTRATION (noter, rappeler, souligner, comprendre…) sont
    # exclus : « il est essentiel de comprendre la différence entre X et Y »
    # explique, il ne réclame rien.
    r"|\bil est (?:essentiel|crucial|primordial|indispensable)\s+(?:de|d['’])\s+"
    r"(?!noter|rappeler|souligner|pr[ée]ciser|comprendre|distinguer|garder|retenir)"
    r"|n[ée]cessit(?:e|ant) une (?:action|r[ée]ponse|intervention) (?:urgente|imm[ée]diate)"
    r"|\bdoi(?:t|vent) (?:prendre des mesures|agir|intervenir|r[ée]guler|l[ée]gif[ée]rer)\b",
    re.IGNORECASE,
)


def prise_de_position(art: dict) -> list[str]:
    """Injonctions (« les autorités doivent… ») dans le chapeau ou « Débats et
    nuances ». Défaut corrigeable : relance corrective combinée."""
    resume = art.get("resume")
    if isinstance(resume, list):
        resume = " ".join(str(x) for x in resume)
    textes = [str(resume or ""), str((art.get("corps", {}) or {}).get("nuances", "") or "")]
    trouvees = []
    for texte in textes:
        for m in _PRISE_DE_POSITION_RE.finditer(texte):
            extrait = texte[max(0, m.start() - 40):m.end() + 60].strip()
            if extrait not in trouvees:
                trouvees.append(extrait)
    return trouvees


def sources_non_fusionnees(art: dict) -> list[str]:
    """Règle 10 : détecte l'empilement « une phrase = une source » — plusieurs
    phrases consécutives attribuant chacune à une source DIFFÉRENTE, au lieu
    d'une phrase de synthèse à attribution groupée. Défaut corrigeable :
    déclenche la relance corrective combinée."""
    corps = art.get("corps", {}) or {}
    feedback = []
    for section in ("faits", "contexte", "nuances"):
        texte = str(corps.get(section, "") or "")
        phrases = [p for p in _couper_phrases(texte) if p.strip()]
        serie_noms: dict[str, str] = {}
        serie_len = 0
        for ph in phrases:
            noms = _sources_attribuees(ph)
            if noms:
                serie_len += 1
                # Dédoublonnage par clé normalisée : « Santepubliquefrance » et
                # « Santé publique France » sont le même organisme, et une
                # source unique répétée n'est PAS un empilement.
                for n in noms:
                    serie_noms.setdefault(nom_source_normalise(n), n)
            else:
                serie_len = 0
                serie_noms = {}
            if (serie_len >= MAX_SOURCES_EMPILEES
                    and len(serie_noms) >= MIN_SOURCES_DISTINCTES_EMPILEES):
                feedback.append(
                    f"section « {section} » : {serie_len} phrases consécutives "
                    f"attribuées chacune à une source différente "
                    f"({', '.join(sorted(serie_noms.values())[:6])}) — fusionner celles "
                    f"qui rapportent le même fait en UNE phrase à attribution groupée"
                )
                break
    return feedback


# Titres sensationnalistes/tabloïd repérés en audit (« Patient bizarre aux
# urgences… », « La possibilité de couper un atome au couteau ? ») — le
# modèle paraphrase parfois trop fidèlement un titre RSS racoleur au lieu de
# reformuler le fait de façon factuelle et neutre.
_TITRE_SENSATIONNALISTE_RE = re.compile(
    r"\b(?:bizarre|insolite|incroyable|improbable|hallucinant|dingue|choc|"
    r"stupéfiant|ahurissant|hallucinante|surprenant[e]?|inattendu[e]?|"
    # 01/01 : l'accueil barre « Mauvaise nouvelle » dans un titre de presse ; nous ne l'écrivons pas non plus.
    r"mauvaise nouvelle|bonne nouvelle|mauvaise surprise|douche froide|coup dur|coup de massue|"
    r"(?<!destruction )massives?|gigantesques?|colossale?s?|spectaculaires?)\b",
    re.IGNORECASE,
)
# Cadrage NARRATIF : le titre raconte un match (vainqueur / perdant / duel)
# au lieu d'énoncer un fait. Constat 31/07 (Nahil) : « L'île d'Oléron remporte
# son bras de fer avec Airbnb » — publié, alors que le fait est « le Conseil
# constitutionnel valide l'encadrement des meublés touristiques ». Le garde-fou
# existant ne connaissait que les ADJECTIFS putaclic (bizarre, insolite, choc)
# et ne voyait pas la mise en récit, qui est pourtant une prise de position :
# désigner un gagnant, c'est prendre parti sur l'issue.
# Mesuré sur les 158 titres publiés : 1 déclenchement (0,6 %) — celui-là
# précisément. Précision maximale, aucun faux positif.
_TITRE_NARRATIF_RE = re.compile(
    r"\b(?:bras de fer|remporte|remportent|l'emporte|victoire|défaite|camouflet"
    r"|revers cinglant|coup de (?:tonnerre|massue|grâce)|tacle|s'attaque à"
    r"|riposte|contre-attaque|duel|affronte|humilié|fait plier|cède face à"
    r"|coup dur)\b",
    re.IGNORECASE,
)
_TITRE_QUESTION_RE = re.compile(r"\?\s*$|^(?:peut-on|peut-il|est-ce que|pourquoi|comment)\b", re.IGNORECASE)
# Retour éditorial (25/07) : titres trop génériques ("Découverte sur les
# larves de mollusques abyssaux") sans chiffre ni nom propre — faible valeur
# SEO/partage. Un chiffre (date, montant, %) ou un nom propre (acteur,
# institution, lieu) ancre le titre dans du concret.
_TITRE_A_UN_CHIFFRE_RE = re.compile(r"\d")


def _titre_a_un_nom_propre(titre: str) -> bool:
    """Un mot capitalisé après le premier mot du titre = nom propre probable
    (acteur, institution, lieu) — on ignore le tout premier mot (toujours
    capitalisé en début de phrase, pas un signal de spécificité)."""
    mots = titre.split()
    return any(m[:1].isupper() for m in mots[1:] if m[:1].isalpha())


# Bornes du titre, LUES ICI et nulle part ailleurs. La charte (règle 6), les
# deux prompts et la grille vitrine disent tous 6-15 : cette paire est la seule
# source, pour qu'un futur ajustement ne laisse pas trois endroits diverger.
TITRE_MOTS_MIN, TITRE_MOTS_MAX = 6, 15

# La relance VISE une fourchette plus étroite que celle qui REJETTE. La grille
# vitrine exige 8 mots au minimum pour un article là où la charte en accepte 6 :
# un titre réécrit à 6 ou 7 mots satisferait ce garde-fou puis mourrait sur
# « titre non vitrine ». On ne durcit pas le rejet — la charte reste la charte —
# on demande simplement au rédacteur de viser la zone qui passe les deux portes.
TITRE_MOTS_CIBLE_MIN = 8


def titre_de_mauvaise_qualite(art: dict) -> str | None:
    """Détecte un titre non conforme à la règle 6 (factuel, neutre, 6-15 mots,
    jamais de question ni de vocabulaire putaclic) — retourne un message de
    correction ou None si le titre est correct.

    ⚠ LA BORNE HAUTE MANQUAIT, et c'est ce qui tuait des articles entiers.
    Ce garde-fou vérifiait `nb_mots < 6` sans jamais regarder le plafond de 15,
    alors que la charte, les deux prompts ET la grille vitrine le posent. Rien
    ne rappelait donc au rédacteur qu'il dépassait, et l'article mourait à la
    toute fin, sur `titre non vitrine`.

    Mesuré le 28/08 sur les 7 articles ayant réellement atteint la vitrine :
    5 sur 7 rejetés là-dessus, à 16, 17, 19 et 21 mots.

    Taux de déclenchement sur les 153 titres PUBLIÉS, relevé avant d'ajouter le
    contrôle comme la règle du projet l'exige : médiane 9 mots, maximum 16,
    **1 seul titre sur 153 au-dessus de 15 (0,7 %)**. Très en dessous des ~10 %
    au-delà desquels un motif est jugé trop large — et la mesure dit aussi que
    les 16-21 mots récents sont une RÉGRESSION, pas la norme du site.
    """
    titre = str(art.get("titre", "") or "").strip()
    if not titre:
        return None
    nb_mots = len(titre.split())
    problemes = []
    if _TITRE_SENSATIONNALISTE_RE.search(titre):
        mot = _TITRE_SENSATIONNALISTE_RE.search(titre).group()
        problemes.append(f"vocabulaire putaclic/sensationnaliste (« {mot} »)")
    if _TITRE_QUESTION_RE.search(titre):
        problemes.append("formulation en question au lieu d'un titre factuel")
    if _TITRE_NARRATIF_RE.search(titre):
        _m = _TITRE_NARRATIF_RE.search(titre).group()
        problemes.append(
            f"cadrage narratif « {_m} » — le titre raconte un affrontement avec "
            f"un vainqueur au lieu d'énoncer le fait (quelle décision, de qui, sur quoi)")
    if nb_mots < TITRE_MOTS_MIN:
        problemes.append(f"trop court ({nb_mots} mots, minimum {TITRE_MOTS_MIN})")
    elif nb_mots > TITRE_MOTS_MAX:
        problemes.append(
            f"trop long ({nb_mots} mots, maximum {TITRE_MOTS_MAX}) — coupe les "
            "incises et les compléments explicatifs, garde l'acteur, l'action "
            "et le chiffre ou le lieu")
    titre_generique = False
    if not _TITRE_A_UN_CHIFFRE_RE.search(titre) and not _titre_a_un_nom_propre(titre):
        problemes.append("trop générique (aucun chiffre ni nom propre — acteur, institution, lieu)")
        titre_generique = True
    if not problemes:
        return None
    consigne_generique = (
        " Ajoute un élément concret (un chiffre, une date, un acteur nommé, une institution, un lieu) "
        "au lieu d'une formulation abstraite type 'Découverte sur…'."
        if titre_generique else ""
    )
    return (f"le titre « {titre} » a un problème : {', '.join(problemes)}. "
            f"Réécris-le en {TITRE_MOTS_CIBLE_MIN} à {TITRE_MOTS_MAX} mots, factuel et neutre, "
            "qui résume l'essentiel de l'article "
            "SANS vocabulaire putaclic (bizarre, insolite, choc…) et SANS tournure de question — "
            "énonce le fait directement, comme le ferait un titre de presse de référence."
            + consigne_generique)


# Tournures artificielles typiques d'un texte généré automatiquement — signalées
# nommément par l'utilisateur comme remplissage stylistique récurrent.
_CLICHES_IA_RE = re.compile(
    r"\b(?:s['’]inscrit dans une dynamique|constitue un enjeu majeur|"
    r"illustre la diversité des situations|permet une plong[ée]e dans|"
    r"intervient dans un contexte o[uù]|pourrait transformer|"
    r"reflète une [ée]volution plus large|"
    r"offre une plateforme|"
    r"d[ée]velopper (?:leurs?|ses|ces) comp[ée]tences et gagner de l['’]exp[ée]rience|"
    r"n[ée]cessite une approche nuanc[ée]e|"
    # Remplissage méta constaté sur l'article CXMT (28/07) : des phrases qui
    # annoncent qu'il faudrait donner du contexte… sans en donner aucun.
    r"pour approfondir le contexte|"
    r"les (?:faits|informations) pr[ée]sent[ée]s dans (?:ce|cet)|"
    r"refl[èe]tent la situation actuelle|"
    r"sont bas[ée]s sur les informations disponibles|"
    r"les facteurs cl[ée]s qui influencent|"
    r"les tendances du march[ée] et les facteurs|"
    r"joue un r[ôo]le (?:cl[ée]|essentiel|important) dans|"
    r"soul[èe]ve des questions (?:importantes|cruciales)(?: et complexes)?)\b",
    re.IGNORECASE,
)


# NOTE — « il est important de noter/souligner que… » a été testé puis écarté
# comme motif (28/07) : même en ne le retenant que sans donnée chiffrée dans la
# phrase, il faisait passer le taux de déclenchement de cliches_ia de 4 % à
# 42 % du corpus. C'est un connecteur français courant, pas un défaut en soi ;
# le remplissage réel de l'article CXMT est déjà attrapé par les motifs
# spécifiques ci-dessus. Le quota Groq étant la ressource rare et ce garde-fou
# déclenchant une relance, on privilégie la précision au rappel.


def cliches_ia(art: dict) -> list[str]:
    """Détecte les tournures génériques de remplissage (règle 5, charte
    éditoriale) dans le résumé et le corps — retourne la liste des expressions
    trouvées, ou [] si l'article est propre."""
    corps = art.get("corps") or {}
    resume = art.get("resume")
    textes = [str(corps.get(k, "") or "") for k in ("faits", "contexte", "nuances")]
    if isinstance(resume, list):
        textes.append(" ".join(str(p) for p in resume))
    elif resume:
        textes.append(str(resume))
    trouvees = []
    for texte in textes:
        for m in _CLICHES_IA_RE.finditer(texte):
            expr = m.group()
            if expr not in trouvees:
                trouvees.append(expr)
    return trouvees


_INTRO_GENERIQUE_RE = re.compile(
    r"(?:^|\. )(?:"
    r"[A-ZÀ-Ü][^.]{0,120}(?:"
    r"est (?:un|une) (?:défi|enjeu|sujet|question|problème|phénomène|thème|domaine)"
    r"|(?:nécessite|requiert) une approche"
    r"|(?:pourrait|peut) (?:changer|transformer|révolutionner|modifier profondément)"
    r"|s'inscrit dans une dynamique"
    r"|constitue un enjeu majeur"
    r"|il est (?:essentiel|important|crucial|fondamental) de"
    r"|(?:les études|la recherche|la science) (?:montre|révèle|indique) que"
    r"|il convient de (?:comprendre|noter|souligner|rappeler)"
    r")[^.]{0,80}\.)",
    re.IGNORECASE | re.MULTILINE,
)


def intro_generique(art: dict) -> list[str]:
    """Détecte les phrases d'introduction vagues/génériques dans le résumé
    ou le début des sections — entrée directe dans les faits obligatoire."""
    resume = art.get("resume")
    texte_resume = ""
    if isinstance(resume, list):
        texte_resume = " ".join(str(p) for p in resume[:2])
    elif resume:
        texte_resume = str(resume)
    corps = art.get("corps") or {}
    debut_faits = str(corps.get("faits", "") or "")[:300]
    trouvees = []
    for texte in (texte_resume, debut_faits):
        for m in _INTRO_GENERIQUE_RE.finditer(texte):
            expr = m.group().strip()[:100]
            if expr not in trouvees:
                trouvees.append(expr)
    return trouvees


# Retour externe (revues éditoriales du 22/07 et du 25/07) : "Débats et
# nuances" retombe régulièrement sur des généralités ("les défis sont
# nombreux", "c'est un problème difficile, les recherches continuent",
# "les utilisateurs doivent être conscients...") au lieu de limites ou
# d'incertitudes concrètes liées au sujet. Une phrase générique est tolérée
# si elle est suivie d'un exemple concret (chiffre, terme technique, nom
# propre) ; sinon c'est du remplissage pur.
_NUANCE_VAGUE_RE = re.compile(
    r"(?:les?\s+)?(?:d[ée]fis|enjeux|implications|cons[ée]quences|risques)\s+"
    r"(?:sont|restent|demeurent)\s+(?:nombreux(?:\s+et\s+complexes)?|complexes|"
    r"multiples|importantes?|significatifs?|consid[ée]rables)\b"
    r"|\bc['’]est un (?:problème|sujet|domaine) (?:difficile|complexe)\b"
    r"|\bil s['’]agit d['’]un (?:problème|sujet|domaine) (?:difficile|complexe)\b"
    r"|\bles? recherches? (?:continue(?:nt)?|se poursuit|se poursuivent)\b"
    r"|\b(?:les? utilisateurs?|le lecteur|le grand public|chacun) doivent? (?:rester|être) (?:conscients?|prudents?|vigilants?)\b"
    r"|\bla vigilance (?:est|reste) de mise\b"
    r"|\bsoul[eè]ve(?:nt)? (?:des|de nombreuses) questions?\b(?!\s+(?:sur|quant|concernant)\s+\S)"
    r"|\breste(?:nt)? (?:incertaine?s?|flou(?:e|s)?|à (?:d[ée]montrer|confirmer|pr[ée]ciser))\b",
    re.IGNORECASE,
)
_A_UN_FAIT_PRECIS_RE = re.compile(r"\d|%|€|\$")


def nuances_vagues(art: dict) -> list[str]:
    """Détecte dans « Débats et nuances » les généralités de remplissage
    (« les défis sont nombreux ») qui ne sont suivies d'aucun exemple concret
    (chiffre, donnée précise) dans la même phrase ou la suivante."""
    corps = art.get("corps") or {}
    texte = str(corps.get("nuances", "") or "")
    if not texte:
        return []
    phrases = _couper_phrases(texte)
    trouvees = []
    for i, phrase in enumerate(phrases):
        m = _NUANCE_VAGUE_RE.search(phrase)
        if not m:
            continue
        fenetre = phrase + " " + (phrases[i + 1] if i + 1 < len(phrases) else "")
        if _A_UN_FAIT_PRECIS_RE.search(fenetre):
            continue  # un chiffre/donnée précise suit de près : pas du remplissage
        expr = m.group().strip()
        if expr not in trouvees:
            trouvees.append(expr)
    return trouvees


# Retour externe (revue éditoriale du 22/07) : un usage ou une application
# encore à l'état de prototype/étude/projet est parfois présenté comme acquis
# ("ouvre de nouvelles perspectives", "représente une avancée majeure") au
# lieu du conditionnel attendu pour du potentiel non démontré.
_AFFIRMATION_PROSPECTIVE_RE = re.compile(
    r"\b(?:ouvre|ouvrent|repr[ée]sente(?:nt)?|marque(?:nt)?|constitue(?:nt)?)\s+"
    r"(?:de\s+nouvelles?\s+perspectives|une\s+avanc[ée]e\s+majeure|un\s+tournant"
    r"|des?\s+perspectives\s+(?:nouvelles|prometteuses)|une\s+r[ée]volution)\b"
    r"|\bva(?:\s+ainsi)?\s+(?:changer|transformer)\s+(?:la\s+donne|le\s+secteur)\b"
    r"|\bpermettra\s+de\b(?!.{0,15}(?:potentiellement|peut[- ]être))",
    re.IGNORECASE,
)
_CONDITIONNEL_DEJA_PRESENT_RE = re.compile(
    r"\b(?:pourrait|pourraient|pourrait\s+potentiellement|selon\s+les\s+chercheurs|"
    r"si\s+cette\s+piste\s+se\s+confirme|reste\s+à\s+d[ée]montrer|"
    r"n'est\s+pas\s+encore\s+d[ée]montr[ée])\b",
    re.IGNORECASE,
)


def affirmation_non_demontree(art: dict) -> list[str]:
    """Détecte les formulations affirmatives sur un usage/potentiel qui n'est
    pas encore démontré (prototype, étude préliminaire, projet) — ces
    passages doivent être au conditionnel, pas présentés comme acquis."""
    corps = art.get("corps") or {}
    textes = [str(corps.get(k, "") or "") for k in ("faits", "contexte", "nuances")]
    trouvees = []
    for texte in textes:
        for m in _AFFIRMATION_PROSPECTIVE_RE.finditer(texte):
            debut = max(0, m.start() - 60)
            fin = min(len(texte), m.end() + 60)
            fenetre = texte[debut:fin]
            if _CONDITIONNEL_DEJA_PRESENT_RE.search(fenetre):
                continue  # déjà nuancé à proximité (pourrait, reste à démontrer…)
            expr = m.group().strip()
            if expr not in trouvees:
                trouvees.append(expr)
    return trouvees


# ══════════════════════════════════════════════════════════════════════════════
# DÉTECTION DÉTERMINISTE DE SUJETS À REJETER (avant appel LLM)
# Critères codés en dur — ne dépendent pas du jugement du modèle.
# Complémentaires au flag sujet_sensible du fact-checker (belt-and-suspenders).
# ══════════════════════════════════════════════════════════════════════════════

# Situation sanitaire ou sécuritaire activement en cours
_SITUATION_ACTIVE_RE = re.compile(
    r"\b(?:en cours|en isolement|toujours hospitalis|reste hospitalis|"
    r"encore en soins intensifs|contacts? (?:identifi[ée]s?|suivis?|surveill[ée]s?) non encore test|"
    r"bilan (?:non encore|pas encore) (?:connu|[ée]tabli|d[ée]finitif)|"
    r"situation (?:non encore|toujours) (?:r[ée]solu|[ée]tablie?|clos)|"
    r"enqu[eê]te (?:en cours|ouverte|judiciaire)|information judiciaire|"
    r"garde [àa] vue|port[ée]e? disparu|personne recherch[ée]|"
    r"cas suspects? en attente|zone de confinement|cordon sanitaire)\b",
    re.IGNORECASE,
)

# Domaine sensible par nature (santé épidémique active, sécurité, judiciaire)
# ── Domaines sensibles : SCINDÉS le 11/08 (décision Nahil) ───────────────────
# Ces deux listes ne formaient qu'un seul motif, combiné à `_SITUATION_ACTIVE_RE`
# pour un rejet déterministe. Conséquence : toute épidémie « en cours » était
# refusée avant même le fact-check — c'est ce qui a tué la brève Ebola du 11/08,
# sur « domaine sensible ('Ebola') + situation active ('en cours') ».
#
# Or le critère de la charte, affiné le 31/07, n'est PAS le thème mais la mise
# en cause de PERSONNES. Le fact-checker lui-même l'écrit : « NE classe pas
# sujet_sensible au seul motif qu'un sujet est politique, réglementaire,
# diplomatique ou économique ». Une épidémie sans personne mise en cause ni
# mineur impliqué n'entre dans aucun de ses trois critères — le blocage
# déterministe était donc PLUS strict que la règle qu'il était censé appliquer.
#
# Le volet SANITAIRE ne déclenche donc plus de rejet ici. Il reste couvert par
# `sujet_sante_sans_source_officielle`, qui exige une source institutionnelle
# (INSERM, OMS, Santé publique France, ANSES, ANSM, Pasteur, .gouv.fr) et
# envoie l'article en modération à défaut. C'est ce filet — une exigence de
# SOURCE plutôt qu'un veto sur le THÈME — qui rend l'ouverture tenable.
#
# Le volet PÉNAL/SÉCURITÉ garde le rejet déterministe : il vise des personnes
# nommées, et la mesure du 11/08 est sans appel — 10 rejets sur 10.
_DOMAINE_SANITAIRE_RE = re.compile(
    r"\b(?:ebola|marburg|lassa|h5n1|grippe aviaire|variole|rougeole|"
    r"m[ée]ningite|choléra|cholera|botulisme|listeria)\b",
    re.IGNORECASE,
)
_DOMAINE_SENSIBLE_RE = re.compile(
    r"\b(?:terrorisme|attentat|prise d.otage|enlèvement|"
    r"mis en examen|garde [àa] vue|perquisition|mandat d.arr[eê]t)\b",
    re.IGNORECASE,
)

# Mineur impliqué
# ── Mineur impliqué — motif RÉPARÉ le 11/08 ──────────────────────────────────
# La version précédente terminait par `(?:victim|bless|tu[ée]|agress)\b` : des
# RADICAUX TRONQUÉS suivis d'une frontière de mot. Après « bless » vient « é »,
# un caractère de mot — la frontière n'existe donc pas et le motif échouait.
# Échappaient de ce fait à la protection la plus sensible du pipeline :
#     « Un collégien blessé lors d'une agression »
#     « Une lycéenne victime de harcèlement »
#     « Un élève blessé dans la cour »
#     « Un adolescent de 16 ans tué dans une rixe »   (titre réel, 4 médias)
# Troisième occurrence du même piège dans la même journée (filtre commercial,
# procédure pénale, ici) : ne JAMAIS faire suivre un radical tronqué de `\b`,
# écrire `radical\w*`.
#
# La forme « adolescent de N ans tué/blessé » est ajoutée : c'est la tournure
# de presse la plus courante et elle n'était couverte par aucune branche.
_MINEUR_RE = re.compile(
    r"\bmineur\w*"
    r"|\benfant\w*\s+(?:victim|concern|impliqu|d[ée]c[ée]d|bless|tu[ée]|agress)\w*"
    r"|\badolescent\w*\s+(?:victim|concern|impliqu|d[ée]c[ée]d|bless|tu[ée]|agress|mis\w*\s+en)\w*"
    r"|\badolescent\w*\s+de\s+\d+\s+ans[^.]{0,20}(?:victim|bless|tu[ée]|agress|d[ée]c[ée]d)\w*"
    r"|(?:\bcoll[ée]gien|\blyc[ée]en|\b[ée]l[èe]ve)\w*[^.]{0,30}(?:victim|bless|tu[ée]|agress|d[ée]c[ée]d)\w*",
    re.IGNORECASE,
)

# Un enfant désigné par son âge, dans le titre ou le chapeau, et atteint dans la
# même phrase (27/12) : « Un enfant de six ans et sa mère percutés par deux
# trains », publiée deux fois dans la nuit. Aucun mot de `_MINEUR_RE` n'y est.
# Titre et chapeau seulement : dans le corps, un adolescent parmi les 25 morts
# d'une coulée de boue n'est pas le sujet. Mesuré sur 260 brèves publiées :
# les deux de Bernay, et une affaire de meurtre d'enfant.
_AGE_MINEUR = (r"(?:1[0-7]|[1-9]|un|deux|trois|quatre|cinq|six|sept|huit|neuf|dix|onze|"
               r"douze|treize|quatorze|quinze|seize|dix-sept)\s+ans|(?:\d{1,2}|\w+)\s+(?:mois|jours)")
_ENFANT_PAR_AGE_RE = re.compile(
    r"\b(?:enfants?|gar[çc]ons?|gar[çc]onnets?|filles?|fillettes?|fils|b[ée]b[ée]s?|"
    r"nourrissons?|adolescent\w*|coll[ée]gien\w*|lyc[ée]en\w*|[ée]coli\w+)\s+"
    r"(?:[^\s.,;]+\s+)?(?:de|âgée?s?\s+de)\s+(?:" + _AGE_MINEUR + r")\b", re.IGNORECASE)
_ATTEINTE_RE = re.compile(
    r"\b(?:percut|bless|tu[ée]e?s?\b|mort|d[ée]c[ée]d|meurt|viol|agress|victim|dispar|retrouv|"
    r"noy|renvers|poignard|enlev|enl[èe]v|maltrait|frapp|br[ûu]l|interpell|suspect|mis\w*\s+en\s+)",
    re.IGNORECASE)


def _enfant_atteint(texte: str) -> bool:
    return any(_ENFANT_PAR_AGE_RE.search(p) and _ATTEINTE_RE.search(p)
               for p in re.split(r"(?<=[.!?])\s+|\n", texte or ""))


# « Mineurs » au pluriel, catégorie du DROIT et non personne impliquée (22/12) :
# l'amende de la Commission à TikTok, sur la protection des mineurs, était
# rejetée comme « mineur impliqué ». On neutralise ces tournures seulement ;
# tout autre « mineur » du texte continue de rejeter.
_MINEURS_CATEGORIE_RE = re.compile(
    r"\b(?:protection|protéger|sécurité|accès|exposition|données|comptes?|vente|"
    r"publicités?|interdi\w+|interdiction|vérification de l['’]âge)\s+"
    r"(?:(?:en ligne|numérique)\s+)?(?:des|les|aux|pour les|de)\s+"
    r"(?:utilisateurs\s+)?mineurs\b",
    re.IGNORECASE,
)


def _est_rejete_sensible_deterministe(art: dict) -> tuple[bool, str]:
    """Détection déterministe (sans LLM) des articles à rejeter définitivement.
    Retourne (True, raison) si l'article doit être rejeté, (False, '') sinon.
    Appelé AVANT verifier_article pour éviter des appels API inutiles."""
    corps = art.get("corps", {}) or {}
    texte = " ".join([
        art.get("titre", ""),
        " ".join(art.get("resume", []) if isinstance(art.get("resume"), list) else []),
        corps.get("faits", ""), corps.get("contexte", ""), corps.get("nuances", ""),
    ])

    if _MINEUR_RE.search(_MINEURS_CATEGORIE_RE.sub(" ", texte)):
        return True, "mineur impliqué détecté"
    resume = art.get("resume") or ""
    if _enfant_atteint(str(art.get("titre") or "") + "\n"
                       + (" ".join(map(str, resume)) if isinstance(resume, list) else str(resume))):
        return True, "enfant désigné par son âge et victime"

    # Volet pénal / sécurité uniquement : le volet sanitaire a été retiré de ce
    # veto le 11/08 (voir `_DOMAINE_SANITAIRE_RE`). Une épidémie en cours passe
    # désormais au fact-check, et reste soumise à l'exigence de source
    # officielle de `sujet_sante_sans_source_officielle`.
    domaine = _DOMAINE_SENSIBLE_RE.search(texte)
    actif   = _SITUATION_ACTIVE_RE.search(texte)
    if domaine and actif:
        return True, (
            f"domaine sensible ({domaine.group()!r}) + "
            f"situation active ({actif.group()!r})"
        )

    return False, ""


_SANTE_SENSIBLE_RE = re.compile(
    r"ebola|épidémie|epidemie|pandémie|pandemie|virus|vaccin|méningite|"
    r"choléra|cholera|variole|rougeole|grippe aviaire|h5n1|listeria|"
    r"salmonell|botulisme|rage\b|tuberculose|alerte sanitaire|rappel de produit",
    re.IGNORECASE,
)
_SOURCES_SANTE_OFFICIELLES = (
    "inserm", "oms", "organisation mondiale de la santé", "santé publique france",
    "sante publique france", "ministère de la santé", "ministere de la sante",
    "has", "haute autorité de santé", "anses", "ansm", "institut pasteur",
    "pasteur", "ars", "ecdc", "who", "pubmed", "agence régionale de santé",
)


# ══════════════════════════════════════════════════════════════════════════════
# CLASSIFICATION DOSSIER (déterministe — zéro LLM pour cette décision)
# Appliquée sur le titre + snippet RSS, avant tout appel Groq.
# ══════════════════════════════════════════════════════════════════════════════

# Signaux de portrait dans le titre
_PORTRAIT_TITRE_RE = re.compile(
    r"\bportrait\b|\binterview\b|\brendez-vous\b|\brencontre avec\b|"
    r"\bparcours de\b|\bbiograph\b|\bqui est\b|\bprofil de\b",
    re.IGNORECASE,
)
# Prénom (≥3 chars) espace Nom + virgule — structure typique de portrait
# "Anne Chopinet," "François Petit," "Jean-Luc Mélenchon,"
# "Marine Le Pen," "Charles de Gaulle," "Simone de Beauvoir,"
# {2,} sur le prénom exclut "Le", "La", "Du" en début de titre (2 chars)
_NOM_VIRGULE_RE = re.compile(
    r"[A-ZÀ-ÜÉÈÊËÎÏÔÙÛÇÆŒ][a-zà-üéèêëîïôùûçæœ\-]{2,}"
    r"(?:-[A-ZÀ-ÜÉÈÊËÎÏÔÙÛÇÆŒ][a-zà-üéèêëîïôùûçæœ]+)?"
    r"\s+"
    r"(?:[Dd][eu]\s+|[Ll][ae]\s+|[Dd]es\s+|[Dd][‘’]\s*)?"
    r"[A-ZÀ-ÜÉÈÊËÎÏÔÙÛÇÆŒ][a-zà-üéèêëîïôùûçæœ\-]+,",
    re.UNICODE,
)

# Signaux hypothétiques scientifiques (titre ou snippet)
_SCIENCE_HYPO_RE = re.compile(
    r"\bet si\b|\bpourrait\b|\bpermettrait\b|\bvers une?\b|\bpiste\b|"
    r"\bhypothèse\b|\bexplore\b|\bdécouvert[e]?s?\b|\bchercheurs?\b|"
    r"\bnouvelle étude\b|\bnouvelle espèce\b|\bsuggère\b|\bindiqu[e]\b|"
    r"\bà l'étude\b|\ben cours d'étude\b|\bune piste\b|\bon pourrait\b",
    re.IGNORECASE,
)

# Liste A — rôles politiques/religieux → portrait automatiquement REJETÉ
_LISTE_A_RE = re.compile(
    r"\b(?:ministr[e]?s?|député[e]?s?|sénateur|sénatrice|"
    r"maire|maires|président[e]? de (?:parti|région|conseil|groupe)|"
    r"eurodéputé[e]?s?|candidat[e]?s?|tête de liste|"
    r"porte-parole (?:du|de la|des) (?:gouvernement|parti|groupe)|"
    r"syndicaliste|secrétaire général[e]? (?:de |du |d'une )?(?:syndicat|cgt|cfdt|fo\b|cftc|unsa)|"
    r"imam|prêtre|évêque|pasteur|rabbin|cardinal|archevêque|diacre|mufti|"
    r"militant[e]?s? (?:politique|du|de la|pour le|contre le))\b",
    re.IGNORECASE,
)

# Liste B — sujets clivants → portrait ou article REJETÉ si présent
_LISTE_B_RE = re.compile(
    r"\b(?:immigration clandestine|sans-papiers|migrants? irréguliers?|"
    r"islamisme|islamophobie|laïcité (?:menacée|bafouée|en crise)|"
    r"avortement|ivg\b|interruption volontaire de grossesse|"
    r"euthanasie|suicide assisté|fin de vie (?:légalis|dépénalis)|"
    r"pma\b|gpa\b|gestation pour autrui|procréation médicalement assistée|"
    r"transgenre|identité de genre|théorie du genre|"
    r"wokisme|cancel culture|décoloniali|"
    r"extrême[- ]droite|extrême[- ]gauche|"
    r"rassemblement national\b|front national\b|\brn\b|\bfn\b(?! [a-z])|"
    r"la france insoumise|\blfi\b|"
    r"milite (?:pour|contre)|militer (?:pour|contre)|"
    r"manifestation contre (?:le|la|les|l')|grève générale)\b",
    re.IGNORECASE,
)

# Formulations assertives interdites dans un dossier science (garde-fou post-génération)
_ASSERTIF_SCIENCE_RE = re.compile(
    r"\bprouve(?: définitivement)? que\b|"
    r"\bdémontre définitivement\b|"
    r"\bconfirme définitivement\b|"
    r"\bil est désormais certain\b|"
    r"\bva révolutionner\b|va transformer (?:notre|le|la|les)\b|"
    r"\bchangera tout\b|"
    r"\b(?:révolution[ne]|boulevers)[ae]r[a]?\b(?=.*(?:médecine|science|technologie|domaine))",
    re.IGNORECASE,
)

# Lifestyle/listicle : rejeté dès le filtre éditorial, mais détection explicite
# pour log clair dans classifier_type_article
_LISTICLE_RE = re.compile(
    r"^\d+\s+(?:façons?|conseils?|astuces?|raisons?|idées?)|"
    r"\btop \d+\b|\bguide (?:complet|ultime|pour)\b|"
    r"\btout savoir sur\b|\bce qu'il faut savoir\b|"
    r"\bsommaire de\b|\bà retenir de\b|\ben bref\b",
    re.IGNORECASE,
)


# ──────────────────────────────────────────────────────────────────────────────
# DOSSIERS SUSPENDUS — 03/08, à rouvrir sur mesure
#
# Mesure sur les runs des 02 et 03/08 : 13 dossiers menés à la vérification,
# **0 conforme du premier coup**, 1 seul publié — et c'est celui qui a dû être
# retiré (« L'IA Claude d'Anthropic s'échappe d'un test », chapeau ouvrant sur
# une attribution inventée).
#
# Deux raisons de suspendre plutôt que de borner :
#   1. Ils consomment les places de format long. Le garde-fou de budget ne
#      dégrade que les `actu` : le run du soir a produit 6 dossiers pour 1 actu,
#      `longs_restants` est descendu à −3. Résultat, QUATRE runs consécutifs
#      sans actu vérifiée — la comparaison brève/actu, seul test contrôlé du
#      format brève, n'a jamais pu avoir lieu. Les suspendre la débloque.
#   2. Le routage vers `dossier_science` se décide sur le TEASER RSS
#      (`_SCIENCE_HYPO_RE` sur `snippet[:500]`). Le titre seul de l'article
#      Claude donne « actu » : c'est un mot du teaser qui a envoyé une
#      actualité chaude vers le prompt « exploration scientifique
#      hypothétique ». Quatrième occurrence de la classe « décision prise sur
#      l'extrait RSS » (catégorie, _PR_MARQUE_RE, flux Atom).
#
# CONSÉQUENCE ASSUMÉE : les sujets scientifiques hypothétiques passent
# désormais par le prompt ACTU, donc SANS le garde-fou `_ASSERTIF_SCIENCE_RE`
# qui interdit les formulations assertives. À peser au moment de rouvrir. Les
# filtres de REJET (listicle, Liste A, Liste B) restent actifs à l'identique :
# seul le FORMAT dossier est suspendu, pas les protections.
#
# Pour rouvrir : repasser à False, et mesurer le taux de conforme_du_premier_coup
# des dossiers sur au moins deux runs avant d'en tirer une conclusion.
DOSSIERS_SUSPENDUS = True


def classifier_type_article(title: str, snippet: str) -> str:
    """Classifie un article AVANT génération (déterministe, zéro LLM).

    Retourne :
      "actu"             → pipeline ACTU standard
      "dossier_portrait" → portrait neutre d'une personne non-politique
      "dossier_science"  → exploration scientifique hypothétique
      "rejete"           → listicle, lifestyle, portrait polémique

    Tant que `DOSSIERS_SUSPENDUS` vaut True, les deux types de dossier sont
    rendus comme "actu" — les rejets, eux, restent des rejets.
    """
    texte = (title + " " + snippet).lower()
    texte_raw = title + " " + snippet  # pour les regexes sensibles à la casse

    # Rejet listicle/lifestyle immédiat
    if _LISTICLE_RE.search(title):
        return "rejete"

    # Détection portrait (titre en priorité)
    is_portrait = (
        _PORTRAIT_TITRE_RE.search(title)
        or _NOM_VIRGULE_RE.search(title)
    )
    if is_portrait:
        # Vérifier Liste A : rôle exclu → rejet
        if _LISTE_A_RE.search(texte_raw):
            return "rejete"
        # Vérifier Liste B : sujet clivant dans titre+snippet → rejet
        if _LISTE_B_RE.search(texte_raw):
            return "rejete"
        return "actu" if DOSSIERS_SUSPENDUS else "dossier_portrait"

    # Détection science hypothétique (titre + début snippet)
    if _SCIENCE_HYPO_RE.search(title) or _SCIENCE_HYPO_RE.search(snippet[:500]):
        # Liste B s'applique aussi ici
        if _LISTE_B_RE.search(texte_raw):
            return "rejete"
        return "actu" if DOSSIERS_SUSPENDUS else "dossier_science"

    return "actu"


def _select_prompt(article_type: str) -> str:
    """Retourne le SYSTEM_PROMPT adapté au type d'article."""
    if article_type == "breve":
        return SYSTEM_PROMPT_BREVE
    if article_type == "dossier_portrait":
        return SYSTEM_PROMPT_DOSSIER_PORTRAIT
    if article_type == "dossier_science":
        return SYSTEM_PROMPT_DOSSIER_SCIENCE
    return SYSTEM_PROMPT


def sujet_sante_sans_source_officielle(art: dict) -> bool:
    """True si l'article touche un sujet sanitaire sensible (épidémies,
    vaccins, alertes) SANS aucune source institutionnelle de santé —
    dans ce cas il part en modération humaine, jamais en publication auto."""
    texte = (art.get("titre", "") + " " + json.dumps(art.get("corps", {}), ensure_ascii=False)).lower()
    if not _SANTE_SENSIBLE_RE.search(texte):
        return False
    for s in art.get("sources", []):
        blob = ((s.get("institution") or "") + " " + (s.get("url") or "")).lower()
        if any(off in blob for off in _SOURCES_SANTE_OFFICIELLES) or ".gouv.fr" in blob:
            return False
    return True


# `_echapper_controles_json` vit dans `json_robuste.py` depuis le 19/08 :
# le fact-checker en a besoin AUSSI, et un correctif ne doit plus profiter à un
# seul des deux lecteurs de JSON. L'alias garde les appels existants intacts.


def _reparer_json_tronque(texte: str):
    """Referme un JSON coupé en cours d'écriture, ou None si irrécupérable.

    Coupe ce qui suit la dernière valeur complète (chaîne, objet ou tableau
    refermé), retire une éventuelle clé ou virgule orpheline, puis referme les
    `{` / `[` restés ouverts. Utilisé pour récupérer un article dont la
    génération a été tronquée à max_tokens — la coupure tombe en général dans
    le tableau « sources », après un corps d'article complet.
    """
    # Une seule passe pour savoir, à chaque index, si l'on est dans une chaîne
    # et quelle est la pile de structures ouvertes. On ne peut pas se contenter
    # du dernier point « propre » rencontré : après une coupure au milieu du
    # tableau "sources", le dernier guillemet fermé appartient à une clé
    # orpheline (« {"url" ») et couper là produit un JSON invalide. On collecte
    # donc tous les points de coupe plausibles et on remonte depuis la fin
    # jusqu'au premier qui se referme proprement.
    hors_chaine: list[bool] = []
    piles: list[tuple] = []
    pile: list[str] = []
    dans_chaine = echappe = False
    candidats: list[int] = []
    for i, c in enumerate(texte):
        hors_chaine.append(not dans_chaine)
        piles.append(tuple(pile))
        if dans_chaine:
            if echappe:
                echappe = False
            elif c == "\\":
                echappe = True
            elif c == '"':
                dans_chaine = False
                candidats.append(i + 1)
            continue
        if c == '"':
            dans_chaine = True
        elif c in "{[":
            pile.append(c)
        elif c in "}]":
            if not pile:
                return None
            pile.pop()
            candidats.append(i + 1)
        elif c == ",":
            candidats.append(i)

    for coupe in reversed(candidats):
        tronc = texte[:coupe].rstrip()
        # Retirer virgule finale puis clé orpheline (« , "sources": » ou
        # « {"url" » sans valeur), éventuellement enchaînées.
        for _ in range(3):
            avant = tronc
            tronc = re.sub(r'[,\s]+$', '', tronc)
            tronc = re.sub(r',?\s*"[^"]*"\s*:\s*$', '', tronc)
            tronc = re.sub(r',?\s*\{\s*"[^"]*"$', '', tronc)
            tronc = re.sub(r',?\s*"[^"]*"$', '', tronc) if tronc.rstrip().endswith('"') and re.search(r'[\{\[]\s*"[^"]*"$', tronc) else tronc
            if tronc == avant:
                break
        if not tronc:
            continue
        # Recalculer la pile réellement ouverte à ce point
        p2: list[str] = []
        ds = ec = False
        for c in tronc:
            if ds:
                if ec:
                    ec = False
                elif c == "\\":
                    ec = True
                elif c == '"':
                    ds = False
                continue
            if c == '"':
                ds = True
            elif c in "{[":
                p2.append(c)
            elif c in "}]":
                if p2:
                    p2.pop()
        if ds:
            continue  # coupe tombée dans une chaîne : point suivant
        ferme = tronc + "".join("}" if o == "{" else "]" for o in reversed(p2))
        try:
            obj = json.loads(ferme)
        except Exception:
            continue
        if isinstance(obj, dict) and obj:
            return obj
    return None


class TronqueError(Exception):
    """La complétion a été coupée à max_tokens (finish_reason='length') —
    le JSON est forcément invalide en l'état.

    `contenu` porte le texte partiel : il contient presque toujours un article
    complet coupé dans la liste des sources, et `_extract_json` sait refermer
    un JSON tronqué. Sans ce champ, le texte était jeté avec l'exception et le
    sujet perdu (34 sujets et ~323 k tokens ainsi gâchés sur 27 runs, mesuré
    le 28/07)."""

    def __init__(self, message: str, contenu: str = ""):
        super().__init__(message)
        self.contenu = contenu


class QuotaJournalierEpuise(RuntimeError):
    """Toutes les clés Groq ont épuisé leur quota JOURNALIER (TPD).

    ATTENTION — le TPD Groq est une FENÊTRE GLISSANTE de 24 h, PAS une remise à
    zéro à minuit UTC comme on l'a longtemps cru. Preuve (run du 29/07 à 03h34) :
    les délais « try again in… » renvoyés par Groq étaient étalés entre 03h46 et
    05h40, alors qu'un reset quotidien les aurait tous groupés à 00h00. Chaque
    clé se libère progressivement, à mesure que les tokens consommés 24 h plus
    tôt sortent de la fenêtre.

    Deux conséquences : (1) les runs de l'après-midi amputent le budget du run
    du lendemain matin, 12 h plus tard ; (2) abandonner un run parce que « tout
    est épuisé » gâche des sujets alors qu'une clé peut redevenir utilisable en
    quelques minutes — d'où l'attente ciblée avant de lever cette exception."""


# Clés dont le quota JOURNALIER est épuisé — mortes jusqu'à la fin du run.
# Diagnostic du 16/07 : 4 runs dans la journée avaient consommé le budget
# quotidien de la plupart des clés ; le code traitait tous les 429 comme des
# limites par MINUTE et attendait 62s × 8 cycles × 12 sujets = 76 min d'attente
# pour rien (0 article). Le corps de l'erreur Groq distingue les deux :
# "tokens per minute (TPM)" vs "tokens per day (TPD)".
_CLES_MORTES_JOUR: set = set()
# Délai (secondes) annoncé par Groq avant qu'une clé morte revienne — le TPD
# étant une fenêtre glissante, on s'en sert pour attendre plutôt qu'abandonner.
_DELAIS_LIBERATION: dict = {}
# Au-delà de ce délai, attendre la libération d'une clé coûte plus de temps de
# run qu'elle ne rapporte d'articles — on préfère rendre la main.
ATTENTE_MAX_LIBERATION = 15 * 60
_ROTATION_APPELS = [0]  # compteur global — départ tournant dans la liste des clés



# ── CHOIX DU FOURNISSEUR ───────────────────────────────────────────────────
# Groq a retiré `llama-3.3-70b-versatile` le 17/08 sans préavis, et ses modèles
# restants plafonnent à 8 000 tokens par requête — sous la taille d'un prompt
# d'article. Le fournisseur est donc devenu une variable, pas une constante.
#
# Tous ces services parlent le protocole OpenAI. Le SDK `groq` ne peut pourtant
# pas les viser : il code en dur le chemin `/openai/v1/chat/completions`, si
# bien qu'une `base_url` pointée sur Mistral produirait
# `https://api.mistral.ai/v1/openai/v1/…`. On passe donc par le client `openai`
# dès qu'une base est fournie, et les appels restent identiques au caractère
# près — même `.chat.completions.create(...)`, mêmes paramètres.
#
#   LLM_BASE_URL vide                      → Groq, comportement inchangé
#   LLM_BASE_URL=https://api.mistral.ai/v1 → Mistral
#
# ⚠ Changer de fournisseur ne garantit RIEN sur la qualité rédactionnelle : le
# prompt système, ses règles numérotées et la sortie JSON ont été calibrés deux
# mois sur Llama 3.3. Mesurer avec `model_compare.yml` avant d'engager la
# production — c'est exactement l'erreur commise le 17/08 avec `groq/compound`,
# validé sur une fenêtre puis démenti par le premier run réel.
LLM_BASE_URL = os.getenv("LLM_BASE_URL", "").strip()


# ── 28/08 : survivre à une coupure réseau du fournisseur ────────────────────
# Run 287 : 11 « Read timed out (read timeout=180) » et 2 APIConnectionError
# sur api.mistral.ai, pour 7 articles perdus. Le run 290 deux heures plus tard
# n'en a eu que 3 : la panne est transitoire, donc réessayable.
#
# Le SDK ne relance de lui-même que les erreurs qu'il juge transitoires, et sa
# valeur par défaut est basse. On l'explicite ici — la ligne dit ce qu'on
# attend, au lieu de dépendre d'un défaut de bibliothèque qui peut changer.
#
# ⚠ Le timeout reste GÉNÉREUX (180 s) : une génération d'article est lente par
# nature, et le raccourcir transformerait des appels valides en échecs. On
# relance ce qui a vraiment échoué, on ne coupe pas ce qui travaille encore.
_TIMEOUT_FOURNISSEUR_S = 180.0
_RELANCES_FOURNISSEUR = 3
# 23/10 — NVIDIA NIM, endpoint GRATUIT : débit de sortie faible et irrégulier.
# Run du 22/10 : 13 sujets sur 17 morts en « APITimeoutError » — 4 tentatives de
# 180 s (≈ 12 min perdues par sujet) pendant les tours d'étoffement, quand le
# modèle écrit un texte long. On ne coupe pas ce qui travaille encore : délai
# large, une seule relance de plus. Les autres fournisseurs gardent 180 s / 3.
if "nvidia" in (os.getenv("LLM_BASE_URL", "") or "").lower():
    _TIMEOUT_FOURNISSEUR_S = 600.0
    _RELANCES_FOURNISSEUR = 1


def _equilibrer_hierarchie_sources(sources: list) -> list:
    """Place en tête 2 primaires et 3 secondaires (si le pool en compte).

    Run des 26-28/10 : « hiérarchie des sources insuffisante (3 primaires, 0-1
    secondaire) » était le premier motif de refus à la grille vitrine, qui exige
    1 primaire ET 2 secondaires (ou 5 secondaires). Cause : on injectait les 8 à
    10 PREMIÈRES sources du pool « dans l'ordre de qualité », donc les primaires
    d'abord ; le rédacteur ne pouvait pas citer des secondaires qu'on ne lui
    donnait pas. Le pool, lui, en contenait (ex. 15 primaires, 11 secondaires).

    On garantit la composition que la grille attend, puis on complète dans
    l'ordre d'origine. Aucune source n'est ajoutée ni retirée du pool : on ne
    change que l'ordre. Toute erreur rend la liste d'origine, intacte.
    """
    try:
        from showcase_quality import _source_quality
        classes = [(_source_quality(str(s.get("url") or "")), s) for s in sources]
        primaires = [s for q, s in classes if q == "primaire"][:2]
        secondaires = [s for q, s in classes if q == "secondaire"][:3]
        tete = primaires + secondaires
        ids = {id(s) for s in tete}
        return tete + [s for s in sources if id(s) not in ids]
    except Exception:
        return sources


_MIN_PARAGRAPHES_VITRINE = (("faits", 3), ("contexte", 2), ("nuances", 2))


def _mise_en_forme_vitrine(art: dict) -> list[str]:
    """Corrige, SANS toucher au fond, deux défauts de forme refusés par la grille.

    Runs des 28-29/10 : 9 refus vitrine sur 13 pour « sources listées mais non
    citées », 14 pour « insuffisamment aéré ». Les deux sont mécaniques :

    1. Aération : une section écrite d'un seul bloc est coupée en paragraphes
       aux frontières de phrases (retour à la ligne simple, la convention du
       rendu et de la grille). Aucun mot n'est ajouté, retiré ni déplacé.
    2. Bibliographie : une source que le texte ne cite JAMAIS ne soutient aucune
       affirmation. Elle est retirée de la liste et les appels [n] restants sont
       renumérotés. Si le nombre de sources tombe sous le minimum, la grille
       refusera comme avant : on n'invente rien pour l'atteindre.

    Ne fait rien si une citation pointe hors de la liste (cas laissé au
    rédacteur). Rend la liste des corrections appliquées, pour le log.
    """
    faites: list[str] = []
    corps = art.get("corps")
    if not isinstance(corps, dict):
        return faites

    for cle, minimum in _MIN_PARAGRAPHES_VITRINE:
        texte = str(corps.get(cle) or "").strip()
        if not texte:
            continue
        paragraphes = [x for x in re.split(r"[\r\n]+", texte) if x.strip()]
        if len(paragraphes) >= minimum:
            continue
        phrases = [x for x in _couper_phrases(" ".join(p.strip() for p in paragraphes), re.compile(
            r"(?<=[.!?»])\s+(?=[«\"A-ZÀ-ÖØ-Ý0-9])")) if x.strip()]
        if len(phrases) < minimum:
            continue
        taille = len(phrases) / minimum
        blocs = [" ".join(phrases[round(i * taille):round((i + 1) * taille)])
                 for i in range(minimum)]
        corps[cle] = "\n".join(b for b in blocs if b)
        faites.append(f"{cle} aéré en {minimum} paragraphes")

    sources = art.get("sources")
    if isinstance(sources, list) and sources:
        resume = art.get("resume") or []
        champs_resume = resume if isinstance(resume, list) else [resume]
        texte_total = " ".join([str(x) for x in champs_resume]
                               + [str(corps.get(k) or "") for k in ("faits", "contexte", "nuances")])
        cites = {int(n) for n in re.findall(r"\[(\d+)\]", texte_total)}
        valides = all(1 <= n <= len(sources) for n in cites)
        if cites and valides and len(cites) < len(sources):
            garder = sorted(cites)
            nouveau = {ancien: i for i, ancien in enumerate(garder, 1)}

            def _renum(t: str) -> str:
                return re.sub(r"\[(\d+)\]", lambda m: f"[{nouveau[int(m.group(1))]}]", t)

            if isinstance(resume, list):
                art["resume"] = [_renum(str(x)) for x in resume]
            elif isinstance(resume, str):
                art["resume"] = _renum(resume)
            for k in ("faits", "contexte", "nuances"):
                if corps.get(k):
                    corps[k] = _renum(str(corps[k]))
            retirees = len(sources) - len(garder)
            art["sources"] = [sources[i - 1] for i in garder]
            faites.append(f"{retirees} source(s) jamais citée(s) retirée(s), appels renumérotés")
    return faites


# ── ANCRAGE STRICT (25/11) ───────────────────────────────────────────────────
# Sept articles publiés en novembre, sept retirés : chaque fois des phrases que
# les sources ne contenaient pas (« plainte de 2017 », « coprésidence
# tournante », espèces attribuées à une page du CNRS qui n'en parle pas…). Le
# fact-check par LLM ne les voyait pas. Ce contrôle est DÉTERMINISTE : chaque
# phrase est confrontée au texte même des extraits fournis au rédacteur.
#   - phrase citant [n] → comparée au seul extrait de la source n ;
#   - phrase sans appel → comparée à l'ensemble des extraits ;
#   - tout nombre (année, chiffre, pourcentage) doit figurer dans la référence ;
#   - tout nom propre doit y figurer ;
#   - au moins la moitié des mots porteurs de sens doivent y figurer.
# Une phrase non ancrée est SUPPRIMÉE ; au-delà de 25 % du texte supprimé,
# l'article est rejeté. Opt-in : ANCRAGE_STRICT=1.
ANCRAGE_STRICT = (os.getenv("ANCRAGE_STRICT", "") or "").strip() == "1"
# Journal en breves uniquement : une breve trop courte est REJETEE, jamais
# etoffee. Le run du 26/11 montrait l'inverse a l'oeuvre — « 86 mots au lieu de
# 130 minimum — relance d'etoffement… », puis « 148 mots », puis 7 phrases
# retirees par l'ancrage : le plancher forcait exactement le remplissage qu'on
# voulait supprimer.
BREVES_UNIQUEMENT = (os.getenv("BREVES_UNIQUEMENT", "") or "").strip() == "1"
_ANCRAGE_SEUIL_MOTS = 0.5
_ANCRAGE_REJET_PART = 0.25
_MOTS_VIDES = set("""
alors aucun aussi autre autres avant avec avoir bien cela celle celles celui ceux
cette chez comme comment dans depuis donc dont elle elles encore entre etre faire
fait leur leurs lors mais meme moins notamment notre nous plus pour pourrait
quand quel quelle quelles quels sans selon sera seront ses sont sous tous tout
toute toutes tres une unes vers votre vous ainsi apres egalement deja dont
selon toutefois pourtant parmi plusieurs certains certaines chaque autant
""".split())


def _ancrage_norm(texte: str) -> str:
    import unicodedata as _ud
    t = _ud.normalize("NFD", str(texte or "").lower())
    t = "".join(c for c in t if _ud.category(c) != "Mn")
    t = t.replace("’", "'").replace(" ", " ").replace("\xa0", " ")
    return t


def _ancrage_url(u: str) -> str:
    u = str(u or "").strip().lower().split("#", 1)[0].split("?", 1)[0]
    u = re.sub(r"^https?://(www\.)?", "", u)
    return u.rstrip("/")


def _apparier_source_fournie(url: str, urls_fournies) -> str:
    """Retrouve l'adresse FOURNIE que designe `url`, reecrite par le redacteur.

    Meme regle que l'ancrage : adresse normalisee identique, puis l'une
    contenue dans l'autre, puis seule adresse du meme domaine. Retourne
    l'adresse canonique, ou "" si elle ne correspond a aucune source fournie —
    auquel cas la source doit rester ecartee."""
    if not url:
        return ""
    cible = _ancrage_url(url)
    if not cible:
        return ""
    index = {}
    for u in urls_fournies or []:
        index.setdefault(_ancrage_url(u), u)
    if cible in index:
        return index[cible]
    proches = [k for k in index if k and (k.startswith(cible) or cible.startswith(k))]
    if len(proches) == 1:
        return index[proches[0]]
    dom = cible.split("/", 1)[0]
    meme_domaine = [k for k in index if k.split("/", 1)[0] == dom]
    if len(meme_domaine) == 1:
        return index[meme_domaine[0]]
    return ""


def _ancrage_nombres(phrase: str) -> list[str]:
    t = re.sub(r"(?<=\d)[  \xa0.](?=\d{3}\b)", "", phrase)
    # 27/11 : on ecarte les nombres colles a des lettres ou pris dans une
    # reference (« T-340/16 » lu comme 340, « COVID-19 », « 1er », « 2028-2034 »).
    # Ce sont des identifiants, pas des donnees chiffrees : le run du 26/11
    # rejetait des phrases exactes pour eux.
    bord = re.compile(r"[A-Za-zÀ-ÖØ-öø-ÿ/\-]")
    sortie = []
    for m in re.finditer(r"\d+(?:[.,]\d+)?", t):
        avant = t[m.start() - 1] if m.start() else " "
        apres = t[m.end()] if m.end() < len(t) else " "
        if bord.match(avant) or bord.match(apres):
            continue
        sortie.append(m.group(0).replace(",", "."))
    return sortie


def _ancrage_noms(phrase: str) -> list[str]:
    mots = re.findall(r"[A-ZÀ-ÖØ-Ý][\wÀ-ÖØ-öø-ÿ'’-]{2,}", phrase)
    debut = re.match(r"\W*([\wÀ-ÖØ-öø-ÿ'’-]+)", phrase)
    premier = debut.group(1) if debut else ""
    # 27/11 : un jeton qui contient un chiffre est un identifiant (« T-340/16 »,
    # « COVID-19 », « A86 »), pas un nom propre. Il etait traite comme un nom et
    # faisait retirer des phrases exactes.
    return [m for m in mots
            if m != premier and len(m) >= 4 and not any(c.isdigit() for c in m)]


def _ancrage_mots(phrase: str) -> list[str]:
    mots = re.findall(r"[a-z]{5,}", _ancrage_norm(phrase))
    return [m[:6] for m in mots if m not in _MOTS_VIDES]


# Trois nombres ou plus qui se suivent, séparés par du blanc seul : une ligne de
# tableau dont le PDF a perdu les colonnes. Une énumération de texte porte des
# virgules ou « et ».
_LIGNE_DE_TABLEAU_RE = re.compile(
    r"(?<![\w.,])[-−–+]?\d+(?:\.\d+)?%?(?:\s+[-−–+]?\d+(?:\.\d+)?%?(?![\w.,/])){2,}")


_TELEPHONE_RE = re.compile(r"\s*0\d(?:\d\d)?(?:\s\d\d){3,4}\s*")


def _nombres_de_tableau(phrase: str, ref_nombres: str) -> list[str]:
    """Nombres de `phrase` que la source ne porte QUE dans un tableau aplati.

    22/12 : « solde effectif : -5,1 -5,4 -5,0 -2,7 ». La brève a pris le dernier
    chiffre, celui de la loi de programmation de 2023, pour le budget 2027. Le
    nombre EXISTE dans la source, l'ancrage le validait donc ; mais sans les
    colonnes, rien ne dit à quoi il se rapporte. Années et petits entiers
    exclus : trop communs pour désigner une case. Rejoué sur 3 483 phrases
    ancrées : 4 retraits, les 4 phrases fausses de cette brève."""
    hors_tableau = _LIGNE_DE_TABLEAU_RE.sub(
        lambda m: m.group(0) if _TELEPHONE_RE.match(m.group(0)) else " ¦ ", ref_nombres)
    out = []
    for n in _ancrage_nombres(phrase):
        if "." not in n and (int(n) < 32 or 1900 <= int(n) <= 2100):
            continue
        motif = r"(?<![\d.])" + re.escape(n) + r"(?![\d])"
        if re.search(motif, ref_nombres) and not re.search(motif, hors_tableau):
            out.append(n)
    return out


# « Selon France 24 » : 24 est le nom du média, pas une donnée. Une phrase exacte
# sur l'ONU a été retirée pour « nombre absent de la source : 24 » (22/12).
# Casse stricte : « 20 minutes » reste une durée, donc un chiffre à vérifier.
_MEDIAS_A_CHIFFRE_RE = re.compile("|".join(sorted(
    rf"\b{re.escape(n)}\b" for n in set(_MEDIA_NOMS.values())
    if re.search(r"(?:^|\s)\d+(?:\s|$)", n))))


def _phrase_ancree(phrase: str, reference: str,
                   noms_sources: frozenset = frozenset()) -> tuple[bool, str]:
    ref = _ancrage_norm(reference)
    if len(ref) < 200:
        return False, "source sans texte vérifiable"
    ref_nombres = re.sub(r"(?<=\d)[  \xa0.](?=\d{3}\b)", "", ref).replace(",", ".")
    for n in _ancrage_nombres(_MEDIAS_A_CHIFFRE_RE.sub(" ", phrase)):
        if not re.search(r"(?<![\d.])" + re.escape(n) + r"(?![\d])", ref_nombres):
            return False, f"nombre absent de la source : {n}"
    _tab = _nombres_de_tableau(phrase, ref_nombres)
    if _tab:
        return False, f"chiffre lu dans un tableau sans colonnes : {', '.join(_tab[:3])}"
    for nom in _ancrage_noms(phrase):
        # 27/11 : le nom du media cite est exempte. Le prompt EXIGE « Selon X »
        # avec X = nom de la source ; or un journal ne se nomme presque jamais
        # dans le corps de son propre article. Le run du 26/11 retirait pour ce
        # seul motif des phrases exactes (Le Monde, La Croix, Le Figaro,
        # L'Express, Sciences et Avenir, WHO) : c'etait punir notre regle.
        if _ancrage_norm(nom)[:6] in noms_sources:
            continue
        if _ancrage_norm(nom)[:6] not in ref:
            return False, f"nom absent de la source : {nom}"
    mots = _ancrage_mots(phrase)
    if mots:
        couverts = sum(1 for m in mots if m in ref)
        if couverts / len(mots) < _ANCRAGE_SEUIL_MOTS:
            return False, f"contenu non retrouvé ({couverts}/{len(mots)} mots)"
    return True, ""


# ── INSTRUMENT DE MESURE DE L'ANCRAGE (30/11) ────────────────────────────────
# Mesure, elle ne décide RIEN. Elle répond à une question qu'on ne pouvait pas
# trancher : `_filtrer` compare une phrase SANS appel « [n] » à `tout`, la
# concaténation des extraits de toutes les sources injectées. Reproduction
# hors ligne du 30/11 : un « 29 » emprunté à une source SANS RAPPORT valide une
# phrase que la source citée seule faisait retirer (« nombre absent de la
# source : 29 »). Et aucun texte produit ne porte d'appel « [n] » dans son
# corps : la branche union n'est donc pas un cas limite, c'est le chemin normal.
#
# La règle candidate est « au moins UNE source porte la phrase ENTIÈRE », qui
# interdit la béquille croisée sans rien exiger du rédacteur (la règle 6 des
# brèves attribue en prose, jamais par numéro). On ne la pose pas : on
# journalise les DEUX verdicts, phrase par phrase, et on lira les chiffres.
#
# ⚠ Coût : zéro jeton. L'ancrage est du code déterministe, aucun appel au
# fournisseur. Aucun rejet, aucune publication, aucun seuil ne change — c'est
# verrouillé par `scripts/test_ancrage_mesure.py`.
#
# ⚠ Elle écrit aussi les EXTRAITS utilisés. C'est le vrai manque découvert ce
# soir : les `snippet` ne sont persistés nulle part (ni artefact, ni
# `verification_log.json`, ni journal), donc la question n'était pas rejouable
# sur les runs passés. Elle le sera sur les suivants.
ANCRAGE_MESURE = os.getenv("ANCRAGE_MESURE", "1") != "0"


# ── MESURE DES DATES COMPLÈTES (06/12) ─────────────────────────────────────
# Run du 06/12 07h26 UTC : deux brèves rejetées après trois passes sur un
# `chiffre_errone` d'ANNÉE — la source OMS dit « 22 mai 2025 », la brève
# « 2026 » ; la source Sénat « 08/07/2025 », la brève « 2026 ». L'ancrage ne
# voit pas ce défaut : il vérifie chaque nombre SÉPARÉMENT, et « 2026 » figure
# presque toujours dans une source, ne serait-ce que dans sa date de mise en
# ligne. Une année réécrite passe donc l'ancrage et coûte ensuite trois passes
# de fact-check (~45 k tokens) avant le rejet.
#
# MESURE SEULE : aucune phrase retirée, aucun rejet. La mesure préalable sur
# le corpus est impossible — les extraits des runs passés ne sont conservés
# nulle part. Question à lire dans le journal `[DATES-MESURE]` : combien de
# dates complètes écrites par le rédacteur ne figurent EN ENTIER dans aucune
# source ? Si ce taux est faible et que les cas relevés sont de vrais
# décalages, une règle se justifie ; sinon (sources qui écrivent « le 22 mai »
# sans année), elle jetterait du texte exact et il ne faut pas la poser.
_MOIS_DATES = {
    "janvier": 1, "fevrier": 2, "mars": 3, "avril": 4, "mai": 5, "juin": 6,
    "juillet": 7, "aout": 8, "septembre": 9, "octobre": 10, "novembre": 11,
    "decembre": 12,
}
_DATE_LONGUE_RE = re.compile(
    r"\b(\d{1,2})(?:er)?\s+(" + "|".join(_MOIS_DATES) + r")\s+((?:19|20)\d{2})\b")
_DATE_NUM_RE = re.compile(
    r"\b(\d{1,2})[/.\-](\d{1,2})[/.\-]((?:19|20)\d{2})\b")
_DATE_ISO_RE = re.compile(r"\b((?:19|20)\d{2})-(\d{1,2})-(\d{1,2})\b")


def _dates_completes(texte: str) -> set[tuple[int, int, int]]:
    """Dates (jour, mois, année) écrites en entier dans `texte`, tous formats."""
    t = _ancrage_norm(texte)
    out: set[tuple[int, int, int]] = set()
    for j, m, a in _DATE_LONGUE_RE.findall(t):
        out.add((int(j), _MOIS_DATES[m], int(a)))
    for j, m, a in _DATE_NUM_RE.findall(t):
        if 1 <= int(m) <= 12:
            out.add((int(j), int(m), int(a)))
    for a, m, j in _DATE_ISO_RE.findall(t):
        if 1 <= int(m) <= 12:
            out.add((int(j), int(m), int(a)))
    return {d for d in out if 1 <= d[0] <= 31}


def _dates_non_portees(phrase: str, references: list) -> list[str]:
    """Dates complètes de `phrase` qu'AUCUNE source ne porte en entier.

    Une source sans date complète du tout ne prouve rien : elle ne compte ni
    pour ni contre. Le résultat est une mesure, jamais un verdict."""
    dates = _dates_completes(phrase)
    if not dates:
        return []
    portees: set = set()
    for r in references:
        portees |= _dates_completes(r)
    return [f"{j:02d}/{m:02d}/{a}" for (j, m, a) in sorted(dates - portees,
                                                         key=lambda d: (d[2], d[1], d[0]))]


def _ancrage_mesure_fichier() -> str:
    base = os.getenv("RUNNER_TEMP") or tempfile.gettempdir()
    return os.path.join(base, "ancrage-mesure.jsonl")


# ── RÈGLE POSÉE LE 01/12 : les chiffres d'une phrase viennent d'UNE SEULE
# source ──────────────────────────────────────────────────────────────────────
# Mandat de Roméo, dans ses mots : « je veux juste que ce soit neutre, que ce
# soit une bonne information, qu'elle soit bien rédigée, qu'il n'y ait pas de
# trucs faux ». Cette règle ne sert que le dernier point, et rien d'autre.
#
# Le défaut, constaté sur une brève réelle : « après 29 auditions » quand la
# source dit « plus de 30 auditions ». La phrase passait parce qu'une phrase
# SANS appel « [n] » — c'est-à-dire toutes nos phrases, aucun texte produit
# n'en porte — est confrontée à `tout`, les extraits de toutes les sources
# MIS EN COMMUN. Un chiffre n'a qu'à traîner quelque part dans le vivier.
#
# ⚠ SEUIL MESURÉ, PAS CHOISI. Run 46518426534, instrument `[ANCRAGE-MESURE]`,
# 31 phrases réelles sur 6 brèves :
#
#     bascules de la règle par source, TOUS motifs confondus   4 / 31  (12 %)
#        · dont « nombre absent de la source »                 3
#        · dont « contenu non retrouvé » (couverture de mots)  1
#
# On ne garde que les CHIFFRES — 3 phrases sur 31, soit 9 %, loin du seuil de
# rejet de 25 % — et le vivier continue de servir pour les noms propres et la
# couverture de mots. Raison : les trois chiffres sont de vraies béquilles
# croisées (« le 8 juillet 2026 », « depuis 2022 », « février 2024 », qu'aucune
# source seule ne porte), alors que la quatrième bascule est une phrase de
# SYNTHÈSE légitime (« une équipe pluridisciplinaire combinant archéologie,
# anthropologie légale et analyses isotopiques ») que des extraits trop fins ne
# couvrent pas. Durcir la couverture de mots jetterait du texte exact ; durcir
# les chiffres jette du faux. Ce n'est pas le même geste.
#
# ⚠ Cette règle ne peut que RETIRER des phrases que l'union acceptait : elle
# n'en garde aucune que l'ancrage refusait. Verrouillé par test.
# ⚠ ACTIVÉE LE 03/12, RÉPARÉE DEUX FOIS DEPUIS — et le chemin compte plus que
# le chiffre, parce que TROIS de mes mesures sur cette règle étaient fausses.
#
#   01/12  « 19 % de phrases retirées »   faux : l'instrument tronquait les
#          extraits à 1 200 caractères quand l'ancrage en lit 8 000.
#   03/12  « 1 % »                        faux : le rejeu itérait le dict
#          {url: extrait} et comparait donc les phrases aux URL.
#   06/12  « correctif du plancher »       INERTE : le plancher de 200 car. ne
#          vivait pas dans la fonction mais au SITE D'APPEL, qui lui passait
#          `_sources_separees` déjà filtré. Trois runs ont tourné avec un
#          correctif qui ne corrigeait rien.
#   07/12  mesure qui tient : rejeu sur les fichiers de mesure des runs
#          47649067606, 47696942581 et 47776403205, recoupé avec les lignes
#          [ANCRAGE] du journal — les deux comptes concordent.
#
#     phrases examinées                                        270
#     retraits tels qu'ils ont eu lieu                     3  (1,1 %)
#     + plancher d'extrait corrigé (site d'appel)          2  (0,7 %)
#     + chiffres des noms de médias ignorés                1  (0,4 %)
#     articles rejetés sur l'ancrage, sur ces trois runs       0
#
# Les deux faux positifs corrigés étaient du texte EXACT :
#   — « plus de 6 000 morts sur plus de 12 000 cas confirmés », littéralement
#     dans un extrait du Monde de 190 caractères, écarté par mon plancher ;
#   — « Selon Sciences et Avenir, France 24, Tv5monde… chuté de 70 % », où le
#     « 24 » réclamé était le nom du média.
#
# Ce qu'elle attrape, vérifié source par source : « 3 595,5 milliards d'euros
# … dont plus de 80 % porté par l'État » — le stock vient de Vie publique, le
# 80 % d'Alternatives Économiques et de la Banque de France, aucune source ne
# porte les deux. Même famille que la date fabriquée de la brève Marion Wagon
# et que le « 29 auditions » du Sénat, où la source dit « plus de 30 ».
#
# ⚠ La leçon de méthode : un correctif n'est pas acquis parce que le test de la
# FONCTION passe. Les deux tests ajoutés le 07/12 verrouillent le SITE D'APPEL.
ANCRAGE_CHIFFRES_PAR_SOURCE = os.getenv("ANCRAGE_CHIFFRES_PAR_SOURCE", "1") != "0"


def _sans_chiffres_de_medias(phrase: str, hotes: tuple = ()) -> str:
    """Retire de la phrase les noms de MÉDIAS qui contiennent un chiffre.

    ⚠ Mesuré sur les runs du 06/12 : « Selon Sciences et Avenir, France 24,
    Tv5monde, Le Devoir, MSN et Yahoo, la population de phoques […] a chuté de
    70 % » a été retirée parce que la règle réclamait qu'une même source porte
    « 24 » ET « 70 ». Le « 24 » n'était pas une donnée : c'était le nom du
    média. Même cas avec « 20 Minutes ». L'attribution groupée est exigée par
    la charte (règle 10), donc ces noms sont la norme, pas l'exception.

    On ne devine pas : un nombre n'est retiré que s'il forme, avec le mot qui
    le précède ou le suit, le nom d'hôte d'une source RÉELLEMENT citée
    (« France 24 » → `france24.com`, « 20 Minutes » → `20minutes.fr`).
    Ignorer un nombre ne peut que rendre la règle plus permissive, jamais
    retirer du texte vrai — même asymétrie que le plancher d'extrait.
    """
    if not hotes:
        return phrase
    jetons = {_ancrage_norm(h).replace(".", "").replace("-", "") for h in hotes}
    jetons = {j for j in jetons if j and any(c.isdigit() for c in j)}
    if not jetons:
        return phrase

    def _colle(*mots: str) -> str:
        return _ancrage_norm(" ".join(mots)).replace(" ", "")

    def _vise(m: re.Match) -> str:
        a, b = m.group(1), m.group(2)
        colle = _colle(a, b)
        if any(colle and colle in j for j in jetons):
            return " "
        return m.group(0)

    motif = r"\b([A-Za-zÀ-ÿ][\wÀ-ÿ'’-]*)[\s\u00a0]+(\d{1,4})\b"
    sortie = re.sub(motif, _vise, phrase)
    motif2 = r"\b(\d{1,4})[\s\u00a0]+([A-Za-zÀ-ÿ][\wÀ-ÿ'’-]*)\b"

    def _vise2(m: re.Match) -> str:
        colle = _colle(m.group(1), m.group(2))
        if any(colle and colle in j for j in jetons):
            return " "
        return m.group(0)

    return re.sub(motif2, _vise2, sortie)


def _chiffres_dune_seule_source(phrase: str, references: list,
                                hotes: tuple = ()) -> tuple[bool, str]:
    """Une même source porte-t-elle TOUS les chiffres de la phrase ?

    Une phrase sans chiffre est toujours acceptée : la règle ne parle que des
    données chiffrées. Aucune référence → on ne tranche pas (on accepte),
    parce qu'un extrait manquant est un défaut de collecte et que l'ancrage
    principal le traite déjà par ailleurs.

    ⚠ AUCUN PLANCHER DE LONGUEUR SUR LES RÉFÉRENCES, et c'est un correctif du
    06/12 qu'il ne faut pas annuler. La première version écartait les extraits
    de moins de 200 caractères, par analogie avec le contrôle des MOTS, où un
    titre seul ne prouve rien. Pour des CHIFFRES, l'analogie est fausse et
    l'effet s'inverse : un extrait court ne peut pas valider une phrase, donc
    il ne peut que la faire tomber. Mesuré sur cinq runs (voir le drapeau
    ci-dessous) : 7 des 13 phrases retirées étaient EXACTES, dont celle-ci,
    littéralement présente dans un extrait du Monde de 190 caractères —
    « l'épidémie d'Ebola a fait plus de 6000 morts sur plus de 12000 cas
    confirmés ». Mon propre plancher jetait la phrase que la source écrit mot
    pour mot. Élargir les références ne peut JAMAIS ajouter un retrait : une
    source de plus est une chance de plus de trouver tous les chiffres réunis.
    """
    nombres = _ancrage_nombres(_sans_chiffres_de_medias(phrase, hotes))
    if not nombres:
        return True, ""
    refs = [r for r in references if _ancrage_norm(r).strip()]
    if not refs:
        return True, ""
    for ref in refs:
        norm = re.sub(r"(?<=\d)[   .](?=\d{3}\b)", "",
                      _ancrage_norm(ref)).replace(",", ".")
        if all(re.search(r"(?<![\d.])" + re.escape(n) + r"(?![\d])", norm)
               for n in nombres):
            return True, ""
    return False, ("chiffres dispersés entre plusieurs sources : "
                   + ", ".join(nombres[:4]))


def _nombre_dans(nombre: str, reference: str) -> bool:
    norm = re.sub(r"(?<=\d)[   .](?=\d{3}\b)", "",
                  _ancrage_norm(reference)).replace(",", ".")
    return bool(re.search(r"(?<![\d.])" + re.escape(nombre) + r"(?![\d])", norm))


def _attribution_chiffres(phrase: str, extraits_par_nom: dict,
                          tous_extraits: list, hotes: tuple = ()) -> dict | None:
    """Les chiffres d'une phrase figurent-ils dans la source qu'elle NOMME ?

    MESURE SEULE (13/12). La règle active (`_chiffres_dune_seule_source`)
    accepte une phrase dès qu'UNE source quelconque porte tous ses chiffres.
    « Selon France 24, la banquise a perdu 24 % » passe donc même si le 24 %
    vient d'une autre source : le chiffre est vrai, son attribution est fausse.
    Les brèves attribuent en prose, sans appel [n] : c'est précisément le cas
    que rien ne contrôle.

    Retourne None si la phrase n'a pas de chiffre ou ne nomme aucune source
    fournie ; sinon les sources nommées, les chiffres absents de TOUTES les
    sources nommées, et ceux absents de toutes les sources (introuvables)."""
    # Nom cherché AVEC ses majuscules : « Le Monde » ne doit pas être reconnu
    # dans « le monde entier ». Seuls les accents et apostrophes sont ignorés.
    def _plat(t):
        t = unicodedata.normalize("NFD", str(t or "").replace("’", "'"))
        return "".join(c for c in t if unicodedata.category(c) != "Mn")
    ph = _plat(phrase)
    nommees = []
    for nom in extraits_par_nom:
        cle = _plat(nom).strip()
        if len(cle) >= 3 and re.search(r"(?<!\w)" + re.escape(cle) + r"(?!\w)", ph):
            nommees.append(nom)
    if not nommees:
        return None
    # Le chiffre d'un NOM de média (« France 24 ») n'est pas une donnée.
    sans_noms = ph
    for nom in nommees:
        sans_noms = re.sub(r"(?<!\w)" + re.escape(_plat(nom).strip()) + r"(?!\w)", " ", sans_noms)
    nombres = _ancrage_nombres(_sans_chiffres_de_medias(sans_noms, hotes))
    if not nombres:
        return None
    ref_nommees = " ".join(extraits_par_nom[n] for n in nommees)
    hors = [n for n in nombres if not _nombre_dans(n, ref_nommees)]
    nulle_part = [n for n in hors
                  if not any(_nombre_dans(n, r) for r in tous_extraits)]
    return {"nommees": nommees, "nombres": nombres,
            "hors_source_nommee": hors, "introuvables": nulle_part}


def _ancrage_verdict_par_source(phrase: str, references: list,
                                noms_sources: frozenset) -> tuple[bool, str]:
    """Vrai si AU MOINS UNE source porte la phrase entière. Mesure seulement."""
    dernier = "aucune source ne porte la phrase entière"
    for ref in references:
        ok, motif = _phrase_ancree(phrase, ref, noms_sources)
        if ok:
            return True, ""
        dernier = motif
    return False, dernier


def ancrer_article(art: dict, sources_fournies: list,
                   contenu_origine: str = "", url_origine: str = "") -> tuple[bool, list[str]]:
    """Supprime les phrases non ancrées dans les extraits ; False si trop.

    Retourne (publiable, journal). Le journal ne contient QUE des retraits de
    phrases : les lignes d'information vont dans `diagnostics`, imprimees a
    part — le 26/11 elles etaient comptees comme des retraits et gonflaient le
    motif de rejet."""
    journal: list[str] = []
    diagnostics: list[str] = []
    par_url = {}
    for src in sources_fournies or []:
        if isinstance(src, dict):
            par_url[_ancrage_url(src.get("url"))] = str(src.get("snippet") or "")
    # 28/11 : l'article d'origine du sujet est injecte dans le prompt comme
    # CONTENU principal, meme quand la presse protegee interdit de le scraper
    # pour en faire une source citable. Le redacteur ecrit donc legitimement a
    # partir de lui — il faut le confronter a ce texte-la aussi, sinon chaque
    # fait de l'evenement lui-meme devient « absent des sources ». L'ancrage
    # doit porter sur TOUT ce que le redacteur a recu, pas seulement sur ce
    # qu'il avait le droit de citer.
    _org = str(contenu_origine or "")
    if len(_org) >= 200:
        _cle_org = _ancrage_url(url_origine)
        if _cle_org and _cle_org not in par_url:
            par_url[_cle_org] = _org
        elif not _cle_org:
            par_url["__origine__"] = _org
    tout = " ".join(par_url.values())
    def _domaine(u: str) -> str:
        return u.split("/", 1)[0]

    def _extrait_pour(url_art: str) -> str:
        """Extrait de la source citée. 26/11 : sur le premier run, 94 phrases
        étaient comparées à un texte VIDE parce que le rédacteur réécrit
        l'adresse (paramètres, chemin raccourci, http/https). On cherche donc :
        adresse exacte, puis l'une contenue dans l'autre, puis seule source du
        même domaine. Une source citée qu'on ne retrouve pas du tout reste vide,
        et ses phrases sont retirées : c'est une source que le rédacteur n'avait
        pas reçue."""
        u = _ancrage_url(url_art)
        if not u:
            return ""
        if u in par_url:
            return par_url[u]
        proches = [k for k in par_url if k and (k.startswith(u) or u.startswith(k))]
        if len(proches) == 1:
            return par_url[proches[0]]
        meme_domaine = [k for k in par_url if _domaine(k) == _domaine(u)]
        if len(meme_domaine) == 1:
            return par_url[meme_domaine[0]]
        if meme_domaine:
            return " ".join(par_url[k] for k in meme_domaine)
        return ""

    # Noms de medias exemptes du controle des noms propres : ceux des sources
    # fournies ET ceux cites par l'article (meme liste fermee cote prompt).
    _noms_src = set()
    for src in list(sources_fournies or []) + list(art.get("sources") or []):
        if not isinstance(src, dict):
            continue
        nom = _media_name_from_url(src.get("url") or "", src.get("title") or "")
        for mot in re.findall(r"[\wÀ-ÖØ-öø-ÿ'’-]{3,}", nom or ""):
            _noms_src.add(_ancrage_norm(mot)[:6])
        hote = _ancrage_url(src.get("url") or "").split("/", 1)[0]
        for mot in re.split(r"[.\-]", hote):
            if len(mot) >= 3:
                _noms_src.add(_ancrage_norm(mot)[:6])
    noms_sources = frozenset(_noms_src)

    refs = {}
    for i, src in enumerate(art.get("sources") or [], 1):
        if isinstance(src, dict):
            refs[i] = _extrait_pour(src.get("url"))
    _vides = [i for i, r in refs.items() if len(r) < 200]
    if _vides:
        diagnostics.append(f"{len(_vides)}/{len(refs)} source(s) citée(s) sans extrait "
                           f"exploitable (n° {_vides})")

    mots_total = mots_retires = 0
    # Mesure seule (voir ANCRAGE_MESURE) : les extraits pris UN PAR UN,
    # au lieu de `tout` qui les met en commun.
    _sources_separees = [r for r in par_url.values()
                         if len(_ancrage_norm(r)) >= 200]
    # ⚠ DEUX listes, et les confondre a coûté 7 phrases exactes (06/12).
    # `_sources_separees` porte un plancher de 200 caractères, légitime pour la
    # MESURE par source : juger la couverture des MOTS sur un titre n'a pas de
    # sens. La règle des CHIFFRES, elle, doit voir TOUS les extraits — un
    # extrait court qui porte les deux nombres côte à côte est une preuve, et
    # l'écarter ne peut que faire tomber du texte vrai. Le plancher avait
    # d'abord été retiré DANS la fonction, ce qui ne changeait rien : il vivait
    # ici, au site d'appel.
    _sources_chiffres = list(par_url.values())
    _hotes_cites = tuple(_ancrage_url(u).split("/", 1)[0] for u in par_url)
    _mesure = {"phrases": 0, "union": 0, "par_source": 0, "bascule": 0,
               "dates": 0, "dates_non_portees": 0,
               "attr_phrases": 0, "attr_hors_source_nommee": 0,
               "attr_introuvables": 0}
    # Extraits regroupés par NOM de média, pour la mesure d'attribution : un
    # même média peut fournir plusieurs documents.
    _extraits_par_nom: dict = {}
    for _u, _r in par_url.items():
        if _u.startswith("__"):
            continue
        _nom = _media_name_from_url("https://" + _u)
        if _nom:
            _extraits_par_nom[_nom] = (_extraits_par_nom.get(_nom, "") + " " + _r).strip()
    _attr_relevees: list = []
    _mesure_phrases: list[dict] = []
    _dates_relevees: list[str] = []

    import controles_texte as _ct
    _sources_normees = [_ct.norme(r) for r in par_url.values() if len(r) >= 200]
    _sources_normees += [_ct.norme(s.get("title")) for s in sources_fournies or []
                         if _sources_normees and isinstance(s, dict)]
    # 25/12 : « le 24 décembre » n'est pas un chiffre comme un autre. Quand une
    # source parue le 25 dit « jeudi », la date est prouvée (voir `dates_sources`) ;
    # les autres nombres de la phrase restent contrôlés comme avant.
    _aujourdhui = datetime.now().date()
    _textes_dates = dates_sources.textes_dates(
        list(sources_fournies or []) + ([{"url": url_origine, "snippet": _org}] if _org else []),
        _aujourdhui)

    def _filtrer(texte: str, lieu: str) -> str:
        nonlocal mots_total, mots_retires
        garder = []
        for ligne in str(texte or "").split("\n"):
            # 24/12 : « a « exhorté vivement » Washington à… » était coupée après le
            # guillemet ; une moitié pouvait être retirée et l'autre publiée seule.
            phrases = [p for p in _couper_phrases(ligne, re.compile(
                r"(?:(?<=[.!?])|(?<=[.!?]»)|(?<=[.!?][\s\u00a0\u202f]»))\s+"
                r"(?=[«\"A-ZÀ-ÖØ-Ý0-9])")) if p.strip()]
            gardees = []
            for ph in phrases:
                n_mots = len(ph.split())
                mots_total += n_mots
                appels = [int(x) for x in re.findall(r"\[(\d+)\]", ph)]
                sans_appels = re.sub(r"\s*\[\d+\]", "", ph)
                if appels:
                    reference = " ".join(refs.get(a, "") for a in appels)
                else:
                    reference = tout
                controlee = dates_sources.sans_dates_prouvees(sans_appels, _textes_dates, _aujourdhui)
                ok, motif = _phrase_ancree(controlee, reference, noms_sources)
                # Mauvais numéro, phrase juste (23/12). Essai d'article sur Canal+ :
                # « 34 % d'UGC », « 300 millions par an » étaient dans Le Temps, mais
                # le rédacteur avait écrit le numéro de La Croix ; huit phrases
                # vraies jetées, article refusé. On corrige le renvoi, à condition
                # qu'UNE source de la liste porte la phrase entière, mêmes règles.
                # Sans effet sur les brèves : 0 phrase numérotée sur 574 mesurées.
                if appels and not ok:
                    _juste = next((i for i, r in refs.items() if i not in appels
                                   and _phrase_ancree(controlee, r, noms_sources)[0]), None)
                    if _juste:
                        ok, motif = True, ""
                        _pose = iter([f"[{_juste}]"])
                        ph = re.sub(r"(\s*)\[\d+\]", lambda m: m.group(1) + s if (
                            s := next(_pose, "")) else "", ph)
                        appels = [_juste]
                        diagnostics.append(f"renvoi corrigé vers la source {_juste} — "
                                           f"« {sans_appels[:70]}… »")
                if ANCRAGE_MESURE:
                    # Verdict de la regle CANDIDATE, journalise et jamais appliqué.
                    if appels:
                        _ok2, _motif2 = ok, motif
                    else:
                        _ok2, _motif2 = _ancrage_verdict_par_source(
                            sans_appels, _sources_separees, noms_sources)
                    _mesure["phrases"] += 1
                    _mesure["union"] += 1 if ok else 0
                    _mesure["par_source"] += 1 if _ok2 else 0
                    if ok and not _ok2:
                        _mesure["bascule"] += 1
                    _attr = None if appels else _attribution_chiffres(
                        sans_appels, _extraits_par_nom, _sources_chiffres, _hotes_cites)
                    if _attr:
                        _mesure["attr_phrases"] += 1
                        if _attr["hors_source_nommee"]:
                            _mesure["attr_hors_source_nommee"] += 1
                            _attr_relevees.append(
                                f"{'/'.join(_attr['nommees'])} ≠ {_attr['hors_source_nommee'][:3]}")
                        if _attr["introuvables"]:
                            _mesure["attr_introuvables"] += 1
                    _dnp = _dates_non_portees(sans_appels, _sources_separees)
                    _mesure["dates"] += len(_dates_completes(sans_appels))
                    _mesure["dates_non_portees"] += len(_dnp)
                    _dates_relevees.extend(_dnp)
                    _mesure_phrases.append({
                        "lieu": lieu, "appels": appels,
                        "phrase": sans_appels[:300],
                        "union_ancree": bool(ok), "union_motif": motif,
                        "par_source_ancree": bool(_ok2), "par_source_motif": _motif2,
                        "dates_non_portees": _dnp,
                        "attribution": _attr,
                    })
                # Règle du 01/12 : quand la phrase n'a pas d'appel « [n] », ses
                # chiffres doivent tous venir d'UNE MÊME source. Ne peut que
                # retirer ce que l'union acceptait, jamais garder ce qu'elle
                # refusait — c'est pourquoi le test est dans `if ok`.
                if ok and ANCRAGE_CHIFFRES_PAR_SOURCE and not appels:
                    _ok_n, _motif_n = _chiffres_dune_seule_source(
                        controlee, _sources_chiffres, _hotes_cites)
                    if not _ok_n:
                        ok, motif = False, _motif_n
                # 24/12 : 3 citations sur 49 n'étaient pas les mots de la source.
                # Rendue au discours indirect si la phrase le permet, sinon retirée.
                for _q in _ct.citations_inexactes(ph, _sources_normees) if ok else []:
                    _indirect = _ct.sans_guillemets(ph, _q)
                    if _indirect is None:
                        ok, motif = False, "citation absente des sources"
                        break
                    ph = _indirect
                    diagnostics.append(f"citation inexacte, guillemets retirés — « {_q[:70]} »")
                if ok:
                    _faux = _ct.jours_faux(sans_appels, datetime.now().date())
                    if _faux:
                        ok, motif = False, f"jour et date incompatibles : {_faux[0]}"
                if ok:
                    gardees.append(ph)
                else:
                    mots_retires += n_mots
                    journal.append(f"{lieu} : {motif} — « {sans_appels[:90]}… »")
            if gardees:
                garder.append(" ".join(gardees))
        return "\n".join(garder)

    corps = art.get("corps") if isinstance(art.get("corps"), dict) else {}
    for cle in ("faits", "contexte", "nuances"):
        if corps.get(cle):
            corps[cle] = _filtrer(corps[cle], cle)
    resume = art.get("resume")
    if isinstance(resume, list):
        art["resume"] = [x for x in (_filtrer(r, "chapeau") for r in resume) if x.strip()]
    elif isinstance(resume, str) and resume:
        art["resume"] = _filtrer(resume, "chapeau")
    for _q in _ct.citations_inexactes(str(art.get("titre") or ""), _sources_normees):
        art["titre"] = _ct.sans_guillemets(art["titre"], _q) or art["titre"]
        diagnostics.append(f"citation inexacte dans le titre — « {_q[:70]} »")

    part = (mots_retires / mots_total) if mots_total else 0.0
    for d in diagnostics:
        print(f"     [ANCRAGE] diagnostic : {d}")
    if ANCRAGE_MESURE and _mesure["phrases"]:
        print(f"     [ANCRAGE-MESURE] {_mesure['phrases']} phrase(s) — "
              f"ancrées : {_mesure['union']} par le vivier mis en commun, "
              f"{_mesure['par_source']} par au moins une source entière "
              f"— basculeraient : {_mesure['bascule']} "
              "(MESURE SEULE, aucun rejet modifié)")
        if _mesure["attr_phrases"]:
            print(f"     [ATTRIBUTION-MESURE] {_mesure['attr_phrases']} phrase(s) "
                  f"chiffrée(s) nommant leur source — "
                  f"{_mesure['attr_hors_source_nommee']} avec un chiffre absent de "
                  f"la source nommée, dont {_mesure['attr_introuvables']} introuvable(s) "
                  f"dans toutes les sources {_attr_relevees[:4]} "
                  "(MESURE SEULE, aucun rejet modifié)")
        if _mesure["dates"]:
            print(f"     [DATES-MESURE] {_mesure['dates']} date(s) complète(s) "
                  f"écrite(s), {_mesure['dates_non_portees']} portée(s) en entier "
                  f"par aucune source {sorted(set(_dates_relevees))} "
                  "(MESURE SEULE, aucun rejet modifié)")
        try:
            # Les extraits sont tronqués : on veut pouvoir rejouer la question,
            # pas archiver le web. Un echec d'ecriture ne doit JAMAIS couter un
            # article — c'est une mesure, pas un garde-fou.
            with open(_ancrage_mesure_fichier(), "a", encoding="utf-8") as fh:
                fh.write(json.dumps({
                    "slug": art.get("slug") or "",
                    "titre": art.get("titre") or "",
                    "format": "breve" if not str(
                        (art.get("corps") or {}).get("contexte") or "").strip() else "article",
                    "resume": _mesure,
                    "phrases": _mesure_phrases,
                    "extraits": {u: r[:8000] for u, r in par_url.items()},
                    # 01/12 : 1 200 -> 8 000, la taille que `generate`
                    # injecte vraiment. À 1 200 le rejeu voyait moins de
                    # texte que la production et inventait des « chiffres
                    # dispersés » : un instrument qui ne reproduit pas ce
                    # qu'il mesure ne mesure rien.
                }, ensure_ascii=False) + chr(10))
        except Exception as _e:  # noqa: BLE001
            print(f"     [ANCRAGE-MESURE] journal non ecrit ({type(_e).__name__})")
    return part <= _ANCRAGE_REJET_PART, journal


_PROMPT_CHAPEAU = (
    "Tu reçois le titre et les faits déjà vérifiés d'une brève de presse. Écris "
    "son chapeau : UNE phrase de 12 à 30 mots qui dit le fait principal. "
    "N'utilise QUE ce qui est écrit dans le titre et les faits, avec leurs mots. "
    "Si une DATE est donnée, reprends-la telle quelle ; si un CHIFFRE est donné, "
    "reprends-le tel quel. AUCUN autre chiffre, AUCUNE autre date, aucun "
    "commentaire, aucune cause ni conséquence ajoutée, aucun renvoi entre "
    "crochets. Réponds par la phrase seule.")


# Part des mots du titre et du chapeau qu'un éditeur doit porter pour compter
# comme parlant du MÊME événement. Mesuré le 22/12 sur 20 brèves publiées, au
# deuxième éditeur : les 2 retirées étaient à 0,20 et 0,23, un vrai sujet lu
# seulement en résumés à 0,32, les 17 autres à 0,45 et plus.
EVENEMENT_PART_MOTS = 0.30
EVENEMENT_EDITEURS_MIN = 2


def editeurs_de_l_evenement(art: dict, sources_fournies: list,
                            contenu_origine: str = "", url_origine: str = "") -> set[str]:
    """Éditeurs CONNUS dont le texte parle de l'événement de la brève.

    « Jamais de brève construite sur une seule source » : compter les sources
    citées ne suffisait pas. La brève sur le PIB citait RT et une page générale
    de l'OCDE ; un seul éditeur portait le fait."""
    resume = art.get("resume") or ""
    resume = " ".join(map(str, resume)) if isinstance(resume, list) else str(resume)
    mots = set(_ancrage_mots(f"{art.get('titre') or ''} {resume}"))
    if not mots:
        return set()
    textes = [(s.get("url") or "", str(s.get("snippet") or ""))
              for s in sources_fournies or [] if isinstance(s, dict)]
    textes.append((url_origine or "", str(contenu_origine or "")))
    trouves = set()
    for url, texte in textes:
        if not _est_source_citables(url):
            continue
        t = _ancrage_norm(texte[:1500])
        if sum(m in t for m in mots) / len(mots) >= EVENEMENT_PART_MOTS:
            trouves.add(couverture.editeur(url))
    return trouves


def chapeau_de_secours(art: dict, sources_fournies: list, contenu_origine: str = "",
                       url_origine: str = "", appel=None, retire: str = "") -> str:
    """Réécrit le chapeau (`retire`) que l'ancrage vient de retirer, sinon "".

    22/12 : explosion en Serbie, grand âge, budget 2027. Trois sujets du jour
    ont perdu leur seule phrase de chapeau à l'ancrage, sont quand même passés
    par toute la vérification, puis ont été refusés faute de chapeau.

    Aucun contrôle n'est assoupli : la nouvelle phrase part des phrases
    restées après l'ancrage, repasse le MÊME ancrage, puis la vérification.
    Ne lève jamais : en cas d'échec la brève est refusée, comme avant.

    25/12 : la consigne interdisait toute date et tout chiffre. Quatre brèves sont
    sorties sans dire quand, et une titrait « 115 morts » sans aucun bilan dans le
    texte. On redonne la date que les sources portent et le chiffre du titre ; à
    défaut un second essai sans le chiffre. Un chapeau qui laisse la brève sans
    date, ou son titre sans appui, est refusé."""
    import controles_texte as _ct
    faits = str((art.get("corps") or {}).get("faits") or "").strip()
    if not faits:
        return ""
    jour = datetime.now().date()
    textes = dates_sources.textes_dates(
        list(sources_fournies or [])
        + ([{"url": url_origine, "snippet": contenu_origine}] if contenu_origine else []), jour)
    dates = (dates_sources.dates_prouvees(retire, textes, jour)
             or dates_sources.dates_prouvees(faits, textes, jour))
    chiffres = _ct.chiffres_du_titre_absents(art.get("titre"), faits)
    for avec in ([True, False] if chiffres else [False]):
        phrase = _un_chapeau(art, faits, dates[:1], chiffres if avec else [], sources_fournies,
                             contenu_origine, url_origine, appel)
        if not phrase:
            continue
        if dates and _ct.sans_repere_de_temps(f"{phrase} {faits}"):
            print("     [CHAPEAU] réécriture refusée : la brève ne dirait pas quand")
            continue
        manquants = _ct.chiffres_du_titre_absents(art.get("titre"), f"{phrase} {faits}")
        if manquants:
            print(f"     [CHAPEAU] réécriture refusée : {', '.join(manquants)} n'est que dans le titre")
            continue
        return phrase
    return ""


def _un_chapeau(art: dict, faits: str, dates: list, chiffres: list, sources_fournies: list,
                contenu_origine: str, url_origine: str, appel) -> str:
    """Un essai de `chapeau_de_secours`, repassé à l'ancrage ; "" s'il échoue."""
    messages = [{"role": "system", "content": _PROMPT_CHAPEAU},
                {"role": "user", "content": f"TITRE : {art.get('titre') or ''}\n"
                 + (f"DATE : {dates[0]}\n" if dates else "")
                 + (f"CHIFFRE : {', '.join(chiffres)}\n" if chiffres else "")
                 + "\nFAITS :\n" + re.sub(r"\s*\[\d+\]", "", faits)}]
    try:
        if appel is None:
            r = _client(GROQ_ALL_KEYS[0][0]).chat.completions.create(
                model=GROQ_MODEL, messages=messages, temperature=0, max_tokens=200,
                **_extra_corps(GROQ_MODEL))
            texte = r.choices[0].message.content
        else:
            texte = appel(messages)
        if not texte:
            print("     [CHAPEAU] réponse vide du modèle — réécriture abandonnée")
            return ""
    except Exception as e:  # noqa: BLE001
        print(f"     [CHAPEAU] réécriture impossible ({type(e).__name__})")
        return ""
    phrase = " ".join(texte.split()).strip(" \"«»")
    if (not 8 <= len(phrase.split()) <= 40 or not phrase.endswith(".")
            or len(_couper_phrases(phrase)) > 1):
        return ""
    essai = {"titre": art.get("titre"), "resume": [phrase], "corps": {},
             "sources": art.get("sources") or []}
    ancrer_article(essai, sources_fournies, contenu_origine=contenu_origine,
                   url_origine=url_origine)
    return phrase if essai["resume"] == [phrase] else ""


def _extra_corps(modele: str) -> dict:
    """`extra_body` du SDK pour couper la réflexion d'un modèle raisonneur (NVIDIA)."""
    from modele_fournisseur import corps_sans_reflexion
    extra = corps_sans_reflexion(modele)
    return {"extra_body": extra} if extra else {}


def _client(api_key: str):
    """Client de complétion, Groq par défaut, tout service compatible sinon."""
    if LLM_BASE_URL:
        from openai import OpenAI
        return OpenAI(api_key=api_key, base_url=LLM_BASE_URL,
                      timeout=_TIMEOUT_FOURNISSEUR_S,
                      max_retries=_RELANCES_FOURNISSEUR)
    return Groq(api_key=api_key, timeout=_TIMEOUT_FOURNISSEUR_S,
                max_retries=_RELANCES_FOURNISSEUR)


def _est_quota_journalier(err: str) -> bool:
    e = err.lower()
    return "per day" in e or "tpd" in e or "tokens per day" in e or "requests per day" in e or "rpd" in e


def _delai_liberation(err: str) -> int | None:
    """Secondes avant que la clé redevienne utilisable, d'après le « try again
    in 1h24m14.4s » de Groq. Le TPD étant une fenêtre glissante, ce délai est
    exploitable : inutile d'abandonner un run quand une clé revient dans
    quelques minutes. Retourne None si le message ne le précise pas."""
    m = re.search(r"try again in (?:(\d+)h)?(?:(\d+)m)?([\d.]+)s", err)
    if not m:
        return None
    return int(m.group(1) or 0) * 3600 + int(m.group(2) or 0) * 60 + int(float(m.group(3)))


def _tpd_restant(err: str) -> int | None:
    """Extrait le solde journalier réel du corps d'erreur Groq
    (« Limit 100000, Used 97500, Requested 8000 »). Un 429 « per day » ne
    signifie PAS que la clé est vide : seulement que CETTE requête (prompt +
    max_tokens réservés) dépasse ce qui reste. Constat du 18/07 : des clés
    déclarées « épuisées » à 14h08 acceptaient des appels à 16h11 — elles
    n'étaient pas vides, nos requêtes étaient trop grosses pour leur solde.
    Retourne None si les chiffres sont absents du message."""
    m = re.search(r"Limit (\d+), Used (\d+)", err)
    if m:
        return int(m.group(1)) - int(m.group(2))
    m = re.search(r"Remaining (\d+)", err)
    return int(m.group(1)) if m else None


def _reponse_degeneree(raw: str) -> bool:
    """La réponse de Groq n'est pas du texte : octets de contrôle répétés.

    Signature observée le 30/07 : des séquences comme « \\x13\\x13… » ou
    « \\ufffd/\\ufffd/… » sur des milliers de caractères, sans une seule
    accolade. Deux critères, cumulatifs pour éviter les faux positifs sur un
    texte contenant un caractère exotique isolé : (a) aucune accolade ouvrante,
    (b) plus de 10 % de caractères de contrôle ou de remplacement.
    """
    if not raw or "{" in raw or len(raw) < 200:
        return False
    # Critère 1 — PAUVRETÉ DE L'ALPHABET. C'est le critère fiable : une
    # réponse dégénérée boucle sur 2 ou 3 caractères (« _�_�_� », « (�(�(� »),
    # là où du français en compte plusieurs dizaines.
    # La première version ne testait que les caractères de contrôle et U+FFFD
    # et n'a rien attrapé au run du 31/07 (4 sujets perdus) : le « � » visible
    # dans les logs GitHub est un artefact d'affichage, la chaîne reçue par
    # Python contient des caractères imprimables d'un autre bloc Unicode.
    # Ne jamais se fier à la classe des caractères, seulement à leur variété.
    if len(set(raw)) <= 15:
        return True
    # Critère 2 — densité de caractères de contrôle (filet de sécurité).
    suspects = sum(1 for c in raw if c == "�" or (ord(c) < 32 and c not in "\n\r\t"))
    return suspects > len(raw) * 0.10


# Combien de caractères pèse un token dans NOS prompts — mesuré le 18/08, pas
# supposé. Le pipeline utilisait 3,3 depuis l'origine, sans que ce chiffre ait
# jamais été confronté à l'API. Mesure sur les messages réellement construits
# par `generate()`, en lisant `usage.prompt_tokens` renvoyé par Groq :
#
#   configuration        caractères   estimé à 3,3   RÉEL   car./token
#   brève 6 sources         18 502        5 606      4 872     3,80
#   article 4 sources       30 938        9 375      7 874     3,93
#   article 10 sources      34 132       10 343      8 768     3,89
#
# Valeur retenue : 3,8 — la mesure la plus BASSE, pas la moyenne. Surestimer un
# peu le prompt ne coûte que de la marge ; le sous-estimer ferait réserver plus
# de sortie qu'il n'en reste et produirait un 413 certain, c'est-à-dire un sujet
# perdu. L'asymétrie des conséquences commande l'arrondi.
#
# ⚠ Ce ratio dépend de la LANGUE et du contenu : du JSON et des URLs se
# tokenisent moins bien que de la prose. Il a été mesuré sur nos prompts réels
# et sur `openai/gpt-oss-120b` ; le revérifier avec `groq_ratio.yml` en cas de
# changement de modèle ou de refonte du prompt.
_CHARS_PAR_TOKEN = 3.8


# Plafond TPM propre à chaque modèle (constat du 21/07 : gpt-oss-120b n'a que
# 8K TPM contre 12K pour Llama 3.3 — utiliser le plafond de Llama sur gpt-oss
# produisait un 413 à 0 token traité, à chaque appel, quel que soit le quota
# journalier restant). Hissé au niveau module le 15/08 : la réservation
# d'écriture de `generate()` doit lire la MÊME table que `_groq_call`, sinon
# elle réserve contre une fenêtre qui n'est pas celle de l'appel réel.
# La table des fenêtres vit dans `fenetres_modeles.py` depuis le 19/08 :
# le fact-checker en a besoin AUSSI, et il portait la valeur Groq en dur.
from fenetres_modeles import (fenetre_essai, fenetre_du_modele,  # noqa: E402
                              _TPM_PAR_MODELE_GEN)  # noqa: E402

# Surcharge de raisonnement CONSTATÉE par modèle, remplie à l'exécution par
# `_groq_call`. Jamais préremplie : une valeur devinée ici serait un réglage de
# fournisseur de plus, à corriger au fournisseur suivant.
_RAISONNEMENT_OBSERVE: dict[str, int] = {}

# Tout ce qu'un prompt de génération porte en dehors du prompt système, du
# contenu principal et des extraits de sources : en-tête d'attribution, bloc
# d'ancrage sur un événement unique, rappels d'attribution, consigne finale.
# Mesuré le 15/08 sur les messages réellement construits (~5 000 caractères,
# arrondi au-dessus pour ne jamais SOUS-estimer le prompt : sous-estimer
# reviendrait à réserver moins d'écriture qu'annoncé).
_SURCOUT_PROMPT_CHARS = 3800


def _groq_call(api_key: str, messages: list, max_tokens: int = 3500) -> str:
    """Appelle Groq avec la clé donnée. Lève une exception en cas d'erreur.

    max_tokens relevé de 4500 à 6000 le 15/07 : deux générations valides ont été
    perdues dans le même run (complétion tronquée pile à 4500, JSON invalide,
    « Pas de JSON dans la réponse ») — le modèle voulait clairement produire
    plus que 4500 tokens de sortie. Plafond gardé modéré (pas 8000+) car un
    run du même jour a révélé la vraie limite Groq : 12 000 tokens/minute PAR
    CLÉ (erreur 413 « Request too large », TPM Limit 12000) — un prompt déjà
    lourd (jusqu'à ~9000 tokens observés) + un max_tokens trop généreux
    rapprocherait chaque appel de ce plafond dur.

    Lève TronqueError si la complétion est coupée à max_tokens
    (finish_reason='length') : le JSON est invalide par construction —
    3 sujets perdus ainsi les 15-16/07, dont deux fois le même.
    """
    client = _client(api_key)
    # La limite TPM compte prompt + max_tokens RÉSERVÉS, pas les tokens
    # réellement produits : prompt lourd + réservation généreuse = 413
    # « Request too large » systématique, quel que soit le quota restant.
    # Table hissée au niveau module (voir `_TPM_PAR_MODELE_GEN`) pour que la
    # réservation d'écriture de `generate()` raisonne sur la même fenêtre.
    # `fenetre_essai()` ne vaut QUE pendant un essai de fournisseur explicite
    # (variable FENETRE_ESSAI). En production elle rend None et rien ne change.
    tpm = fenetre_essai() or fenetre_du_modele(GROQ_MODEL)
    marge_securite = 500
    prompt_estime = int(sum(len(m.get("content", "")) for m in messages) / _CHARS_PAR_TOKEN)
    # La réflexion déjà OBSERVÉE sur ce modèle s'ajoute à ce qu'on réserve :
    # sans elle, on réserve la place d'écrire et le modèle la dépense à penser.
    # Zéro pour un modèle sans raisonnement — comportement inchangé.
    max_tokens += _RAISONNEMENT_OBSERVE.get(GROQ_MODEL, 0)
    disponible = tpm - marge_securite - prompt_estime
    # Pas de plancher qui dépasserait le budget réel (même piège corrigé le
    # 21/07 côté repêchage TPD) : mieux vaut une réservation honnête, quitte
    # à risquer une troncature déjà gérée séparément, qu'un 413 certain.
    max_tokens = max(200, min(max_tokens, disponible))
    # ── JSON CONTRAINT À LA SOURCE — 19/08, mesuré hors ligne ───────────────
    #
    # Le rédacteur CITE des déclarations : il produit donc des guillemets
    # DOUBLES à l'intérieur de ses chaînes JSON, ce que la norme interdit sans
    # échappement. Effet mesuré sur le vrai chemin de `generate()`, même
    # article, un seul guillemet de différence :
    #
    #     citation sans guillemets  →  648 mots, faits + contexte + nuances
    #     citation avec guillemets  →   17 mots, contexte et nuances PERDUS
    #
    # Le repli de `_extract_json` récupère le dernier préfixe parsable : il
    # rend donc un article amputé, SANS erreur. C'est l'origine des « Premier
    # jet à 104 / 118 / 137 mots » lus comme « Mistral écrit court », puis
    # convertis en brève et rejetés. Même mécanisme que le 18/08 (corps perdu
    # à la lecture), autre caractère.
    #
    # On ne répare pas après coup — rien ne distingue un guillemet ouvrant
    # d'un guillemet de citation. On contraint la sortie, comme pour le
    # fact-checker. Repli si le fournisseur refuse l'option : une
    # optimisation ne doit jamais coûter un sujet.
    _params = dict(model=GROQ_MODEL, max_tokens=max_tokens,
                   temperature=0.1, messages=messages,
                   **_extra_corps(GROQ_MODEL))
    try:
        response = client.chat.completions.create(
            response_format={"type": "json_object"}, **_params)
    except Exception as _e:
        if "response_format" not in str(_e) and "json_object" not in str(_e):
            raise
        print("     [GÉNÉRATION] `response_format` refusé par le fournisseur — "
              "repli sur le mode texte")
        response = client.chat.completions.create(**_params)
    choice = response.choices[0]
    u = response.usage
    if u:
        # ── RAISONNEMENT MESURÉ, JAMAIS SUPPOSÉ (25/08) ─────────────────────
        # Essai Gemini : prompt=9150 completion=101 total=11773 fin=length.
        # 9150 + 101 = 9251, pas 11773 — 2 522 tokens n'apparaissent nulle
        # part. Ce sont les tokens de RÉFLEXION, facturés sur le budget de
        # sortie sans figurer dans `completion`. Le modèle avait 2 628 tokens
        # réservés : il a tout dépensé à réfléchir et s'est fait couper avant
        # d'écrire. Deux sujets, même schéma ; puis à 6 000 réservés, l'un des
        # deux a terminé (réflexion 2 616 + écriture 1 922).
        #
        # On l'APPREND au lieu de coder une liste de modèles en dur : une telle
        # liste serait le 5e réglage propre à un fournisseur destiné à survivre
        # au fournisseur suivant. L'écart de comptage se lit sur chaque
        # réponse, quel que soit le service.
        _surcharge = u.total_tokens - u.prompt_tokens - u.completion_tokens
        if _surcharge > 0:
            _ancien = _RAISONNEMENT_OBSERVE.get(GROQ_MODEL, 0)
            if _surcharge > _ancien:
                _RAISONNEMENT_OBSERVE[GROQ_MODEL] = _surcharge
                print(f"     [RAISONNEMENT] {GROQ_MODEL} consomme {_surcharge} tokens "
                      f"de réflexion — réservations suivantes ajustées", flush=True)
        # `finish_reason` est le seul moyen de distinguer deux pannes qui se
        # ressemblent : une complétion COUPÉE au plafond (« length ») et un
        # modèle qui s'arrête de lui-même en ayant omis des champs (« stop »).
        # Le 18/08, Mistral a rendu 1 540 tokens mais un JSON sans `corps` ni
        # `sources` : sans ce champ, impossible de dire si le texte a été
        # tronqué ou jamais écrit — deux diagnostics opposés.
        print(f"     [TOKENS] prompt={u.prompt_tokens} completion={u.completion_tokens} "
              f"total={u.total_tokens} fin={getattr(choice, 'finish_reason', '?')} "
              f"réservé={max_tokens}", flush=True)
    if getattr(choice, "finish_reason", None) == "length":
        raise TronqueError(f"complétion coupée à {max_tokens} tokens",
                           contenu=(choice.message.content or ""))
    from modele_fournisseur import texte_du_message
    return texte_du_message(choice.message,
                           fin=getattr(choice, "finish_reason", None),
                           reserve=max_tokens,
                           consomme=getattr(u, "completion_tokens", None))


def generate(content: str, category_hint: str, extra_sources: list[dict] | None = None,
             rss_url: str | None = None, retry_feedback: list[str] | None = None,
             repetition_feedback: list[str] | None = None,
             intra_feedback: list[str] | None = None,
             selon_feedback: list[str] | None = None,
             expand_feedback: str | None = None,
             titre_feedback: str | None = None,
             cliches_feedback: list[str] | None = None,
             intro_feedback: list[str] | None = None,
             nuances_feedback: list[str] | None = None,
             prospectif_feedback: list[str] | None = None,
             fusion_feedback: list[str] | None = None,
             position_feedback: list[str] | None = None,
             temporel_feedback: list[str] | None = None,
             precision_feedback: list[str] | None = None,
             citations_feedback: list[str] | None = None,
             copie_feedback: list[str] | None = None,
             accents_feedback: bool = False,
             article_type: str = "actu",
             previous_article: dict | None = None) -> dict:

    # Construire la liste des URLs réelles disponibles (DuckDuckGo + flux RSS)
    real_sources: list[dict] = []
    if rss_url:
        # 27/11 : la source d'origine etait offerte au redacteur AVEC UN EXTRAIT
        # VIDE (« pas de contenu disponible »). Il la citait — c'est la source
        # du sujet — et l'ancrage retirait ensuite chacune de ces phrases, faute
        # de texte a confronter. Sur le run du 27/11, la source n° 1 etait en
        # cause dans 9 des 11 diagnostics. On recupere donc son contenu comme
        # pour les autres ; sans contenu exploitable, elle quitte la liste
        # citable au lieu d'y rester comme un piege.
        _snip_rss = _contenu_source_origine(rss_url)
        if _snip_rss:
            real_sources.append({"title": "Source RSS originale", "url": rss_url,
                                 "snippet": _snip_rss})
    if extra_sources:
        real_sources.extend(extra_sources)

    real_urls = {s["url"] for s in real_sources}

    # Relance (retry_feedback / repetition_feedback) : le modèle corrige un
    # article déjà écrit, il n'a pas besoin de ré-analyser tout le contenu
    # source en détail — seulement de savoir quels noms sont autorisés.
    # Renvoyer les CONTENU complets à chaque relance (jusqu'à 4 appels par
    # article) multipliait le coût par ~4 et épuisait le quota Groq quotidien
    # après 2-3 articles à peine.
    is_retry = bool(retry_feedback or repetition_feedback or intra_feedback or selon_feedback or expand_feedback or titre_feedback or cliches_feedback or intro_feedback or nuances_feedback or prospectif_feedback or fusion_feedback or temporel_feedback or position_feedback or citations_feedback or copie_feedback or accents_feedback or precision_feedback)
    # La relance "expand" a besoin de matière source (le problème est que
    # l'article n'a pas assez puisé dedans), mais PAS des extraits intégraux :
    # run du 18/07 matin, 2 sujets perdus en « réponse tronquée » parce que le
    # prompt d'étoffement (~10 000 tokens avec extraits complets + article
    # précédent) ne laissait que ~1 500 tokens de réponse dans la fenêtre TPM
    # de 12 000 — trop peu pour un article JSON complet (~2 000 tokens). Des
    # extraits raccourcis mais une réponse qui peut FINIR valent mieux que des
    # extraits complets pour une réponse coupée en plein JSON (arbitrage
    # validé par Nahil le 18/07). Les autres relances corrigent un défaut déjà
    # connu sans avoir besoin de ré-analyser le contenu en détail.
    is_expand = bool(expand_feedback)
    # Expérimentation snippet_len 950→3000 (15/07) ANNULÉE avant mesure :
    # l'audit des logs de prod montre que presque tous les sujets saturent
    # déjà à 8 sources réelles — exactement le plafond max_results de
    # duckduckgo_search(). Le facteur limitant n'est donc pas la profondeur
    # de CHAQUE source (ce que snippet_len contrôlait) mais le NOMBRE de
    # sources distinctes trouvées. On isole cette variable-là à la place
    # (voir duckduckgo_search) — une hypothèse, une mesure à la fois.
    # 950 car. ≈ 2-3 paragraphes : suffisant pour ancrer des faits précis
    # sans dépasser le budget Groq (déjà rate-limité en continu, voir logs).
    # ── PROFONDEUR DE LECTURE — relevée le 20/08 sous Mistral ───────────────
    # Constat de Nahil, en comparant avec Le Courrier de France : leur article
    # sur le piratage du fisc cite CINQ sources, moins que nos dix, et fait
    # ~1 000 mots. La différence n'est pas le nombre de sources, c'est ce qu'ils
    # LISENT de chacune — la page entière, quand nous n'injections que
    # 950 caractères, soit ~150 mots. On ne peut pas écrire 900 mots à partir
    # de 150 mots de matière par source : la brièveté de nos articles était une
    # contrainte d'entrée, pas un défaut de rédaction.
    #
    # Ce plafond de 950 a été fixé pour la fenêtre de 12 000 tokens de Groq. Il
    # est devenu absurde sous Mistral (500 000 TPM, contexte 128 k) — même
    # famille que les clés réservées, la borne 11 500 du correcteur et l'arrêt
    # à 20 sujets : trois valeurs d'un fournisseur qu'on a quitté.
    #
    # La profondeur suit donc la FENÊTRE du modèle réellement servi, jamais une
    # constante. La réservation d'écriture (voir plus bas) reste seule juge :
    # elle rabotera si le prompt devient trop gros, comme elle le faisait déjà.
    # Même fenêtre que `_groq_call` — sinon un essai garderait la matière
    # coupée au plancher et ne mesurerait pas ce qu'il prétend mesurer.
    _fenetre_gen = fenetre_essai() or fenetre_du_modele(GROQ_MODEL)
    _profond = _fenetre_gen >= 100_000
    snippet_len = (4000 if _profond else 950) if not is_retry else (450 if is_expand else 200)
    # BRÈVE (02/08) : c'est ICI que se fait l'essentiel de l'économie de quota.
    # Une brève de 130 mots n'a pas besoin de 10 extraits de 950 caractères —
    # elle a besoin du fait du jour, que les premières lignes de chaque source
    # portent déjà. On divise la matière injectée par ~2,5, ce qui divise le
    # prompt d'autant : ~2 500 tokens au lieu de ~7 000. Ne pas confondre avec
    # un affaiblissement du sourcing : le NOMBRE de sources trouvées, contrôlées
    # et citées est inchangé, seule la profondeur d'extrait injectée baisse.
    # ⚠ CETTE ÉCONOMIE NE VAUT QUE SUR UNE FENÊTRE ÉTROITE — corrigé le 07/12.
    # Les 380 caractères ont été fixés le 02/08 pour la fenêtre de 8 000 tokens
    # de Groq, puis les 12 000 de Mistral, où la matière et la place d'écrire se
    # disputaient le même budget. Le modèle actuel offre 500 000 tokens, et la
    # mesure du 07/12 dit ce que l'économie coûte vraiment :
    #
    #     brève avec 380 car. d'extrait   prompt   5 089 tk   reste 494 411 tk
    #     brève dérivée de la fenêtre     prompt  17 315 tk   reste 482 185 tk
    #
    # Une brève lisait donc 5 540 caractères de matière — 2 500 de l'article
    # d'origine et huit extraits de 380 — pendant que 494 000 tokens de fenêtre
    # restaient inutilisés. C'est la cause MÉCANIQUE des précisions inventées :
    # dans 380 caractères d'un bilan Météo-France on lit « +3,6 °C » mais pas sa
    # période de référence, et on lit les dates d'une vague de chaleur mais pas
    # la phrase qui dit qu'elle fut MOINS intense que la précédente. Le modèle
    # complète alors par le plus probable — « la normale 1991-2020 »,
    # « remarquable par sa durée » — et ces deux inventions exactes sont celles
    # relevées sur la brève « été 2026 » du 07/12.
    #
    # On ne fixe donc AUCUN nouveau nombre : la brève reçoit la même profondeur
    # que l'article, c'est la fenêtre qui tranche, et la boucle de réduction
    # ci-dessous recoupe d'elle-même si elle est étroite. C'est la règle du
    # 15/08 — « tout est écrit en fonction du TPM du modèle, jamais en dur » —
    # appliquée à l'endroit qui l'avait ratée.
    if article_type == "breve" and not is_retry and not _profond:
        snippet_len = 380
    # CORRECTIF 11/08 : l'étoffement d'un ARTICLE (pas une brève) doit recevoir
    # PLUS de matière, jamais moins — c'est tout son but. Mesuré la nuit du
    # 10-11/08 : 4 sujets sur 6 rejetés « toujours insuffisant après relance »
    # à 270-306 mots, alors que la MATIÈRE disponible sur ces mêmes sujets
    # faisait 6000-9500 caractères. Le snippet_len=450 hérité de l'économie
    # brève du 18/07 affamait la relance précisément quand elle avait besoin
    # de plus de contenu pour allonger le texte, pas moins.
    if is_expand and article_type != "breve":
        snippet_len = 550
    # CORRECTIF 2 (même run, 11/08) : 5000/700 avec les 10 sources déclenchait
    # des troncatures à max_tokens (un article tombé à 44 mots/0 source après
    # récupération de JSON partiel — pire que le problème d'origine). Le calcul
    # avait sous-estimé le coût réel en tokens. On revient à un budget proche
    # du total qui ne tronquait PAS (content 2500 + 10×450 ≈ 7000 car.), en
    # reportant le gain sur la PROFONDEUR par source plutôt que sur leur
    # NOMBRE : 7 sources à 550 car. + 3200 de contenu principal ≈ 7050 car.,
    # quasi identique en volume total, donc même risque de troncature que
    # l'ancienne version qui ne tronquait pas.
    if is_expand and article_type != "breve" and len(real_sources) > 7:
        real_sources = real_sources[:7]
    # Construction du bloc sources isolée dans une fonction : elle doit pouvoir
    # être REJOUÉE avec un `slen` plus court si la fenêtre d'écriture n'y suffit
    # pas (voir la réservation d'écriture, plus bas).
    def _bloc_sources(slen: int) -> tuple[str, list[str]]:
        bloc = ""
        noms: list[str] = []
        if real_sources:
            bloc = "\n\nSOURCES DISPONIBLES — LISTE FERMÉE :\n"
            bloc += (
                "RÈGLE ABSOLUE : pour tout « Selon X » ou « D'après X » dans le texte, "
                "X doit être EXACTEMENT l'une des valeurs NOM_SOURCE listées ci-dessous. "
                "Interdit : utiliser 'SOURCE 1', 'SOURCE 2', un nom de domaine, "
                "un média mentionné À L'INTÉRIEUR d'un extrait, ou tout nom connu par ailleurs.\n\n"
            )
            for i, s in enumerate(real_sources, 1):
                snippet  = s.get("snippet") or ""
                nom      = _media_name_from_url(s["url"], s.get("title", "")) or s.get("title", "Source")
                noms.append(nom)
                bloc += f"--- SOURCE {i} ---\n"
                bloc += f"NOM_SOURCE : {nom}\n"
                bloc += f"URL        : {s['url']}\n"
                _date_vraie = dates_sources.connue(s)
                if _date_vraie:
                    bloc += f"DATE       : {dates_sources.en_clair(_date_vraie)}\n"
                if snippet:
                    bloc += f"CONTENU    :\n{snippet[:slen]}\n"
                else:
                    bloc += "CONTENU    : (pas de contenu disponible)\n"
                bloc += f"--- FIN SOURCE {i} ({nom}) ---\n\n"
        return bloc, noms

    sources_block, source_noms = _bloc_sources(snippet_len)
    noms_autorises = " | ".join(f'"{n}"' for n in source_noms) if source_noms else "(aucune)"

    # Règle d'attribution en TÊTE du message (avant le contenu) pour maximiser
    # l'attention du modèle sur cette contrainte — puis rappel bref à la fin.
    attrib_header = (
        f"⚠ AVANT DE LIRE LE CONTENU — RÈGLE D'ATTRIBUTION ABSOLUE :\n"
        f"Les seuls noms utilisables dans « Selon X » ou « D'après X » sont : {noms_autorises}.\n"
        f"INTERDIT : utiliser 'SOURCE 1/2/3', un nom de domaine, un média vu À L'INTÉRIEUR "
        f"d'un extrait, ou tout média connu par ailleurs mais absent de la liste ci-dessus.\n\n"
    )

    # Même raison que snippet_len : 7 000 caractères de contenu principal était
    # le maximum tenable dans 12 000 tokens. Sur une fenêtre large, l'article
    # d'origine peut être lu en entier.
    content_len = (20000 if _profond else 7000) if not is_retry else (2500 if is_expand else 1500)
    # Même correctif, même mesure : sur une fenêtre large l'article d'origine
    # peut être lu en entier, et c'est lui qui porte le fait du jour.
    if article_type == "breve" and not is_retry and not _profond:
        content_len = 2500
    # Même correctif que snippet_len ci-dessus, même mesure du 11/08.
    if is_expand and article_type != "breve":
        content_len = 3200

    # ── RÉSERVATION D'ÉCRITURE ────────────────────────────────────────────
    # Mesuré hors ligne le 15/08, sans consommer un jeton, en interceptant les
    # messages réellement construits ici :
    #
    #   sources × extrait   contenu    prompt (tokens)   reste pour ÉCRIRE
    #   10 × 950 car.        7 000         12 893              200
    #   10 × 950 car.        3 000         11 681              200
    #    8 × 950 car.        7 000         12 226              200
    #   10 × 400 car.        7 000         11 227              273
    #    8 × 400 car.        2 000          9 377            2 123
    #
    # `_groq_call` calcule `max_tokens = tpm - marge - prompt`, avec un
    # PLANCHER à 200. Dans la configuration nominale (10 sources × 950 + 7 000
    # caractères de contenu), ce plancher est atteint : la réservation tombe à
    # 200 tokens, quand un article JSON de 800 mots en demande ~2 000. La
    # complétion est alors coupée par construction — c'est la troncature qui
    # était le 2e motif de perte du tunnel (34 sujets, ~323 k tokens, mesuré
    # le 28/07) et on la traitait comme un caprice du modèle.
    #
    # ⚠ L'effet est INVERSÉ par rapport à l'intuition : plus le sourcing est
    # riche, moins il reste de place pour écrire. Un sujet bien documenté était
    # donc PLUS exposé qu'un sujet pauvre. Ça rend aussi le verdict instable
    # d'une tentative à l'autre — même sujet, autre longueur d'extraits, autre
    # issue — ce qui ressemblait à un jugement éditorial erratique.
    #
    # Le correctif ne touche AUCUN garde-fou et ne retire AUCUNE source : le
    # nombre de sources trouvées, contrôlées et citées est inchangé, seule la
    # PROFONDEUR d'extrait injectée baisse — même arbitrage que celui validé
    # le 18/07 pour l'étoffement. On ne descend jamais sous `_SLEN_PLANCHER` :
    # en dessous, l'extrait ne porte plus de fait attribuable et le remède
    # serait pire que le mal (rejet en HORS_PERIMETRE).
    #
    # Écrit en fonction du TPM du modèle, jamais en dur : le jour où le compte
    # passe en offre payante, la fenêtre s'élargit et cette coupe cesse d'elle-
    # même de s'appliquer. Rien à re-régler.
    _reserve = 1200 if article_type == "breve" else 2000
    _SLEN_PLANCHER = 300
    _tpm = fenetre_essai() or fenetre_du_modele(GROQ_MODEL)
    _sys_len = len(_select_prompt(article_type))

    def _prompt_tokens(clen: int, slen: int) -> int:
        bloc, _ = _bloc_sources(slen)
        # Tout ce qui n'est ni le contenu ni les extraits (en-têtes, règles
        # d'ancrage, rappels) est constant : on le mesure en différentiel.
        return int((_sys_len + len(bloc) + min(len(content), clen)
                    + _SURCOUT_PROMPT_CHARS) / _CHARS_PAR_TOKEN)

    _place = _tpm - 500 - _prompt_tokens(content_len, snippet_len)
    if _place < _reserve:
        _avant = (content_len, snippet_len)
        # Ordre de coupe : les EXTRAITS d'abord, le CONTENU SOURCE PRINCIPAL
        # en dernier. Ce contenu est l'événement unique sur lequel la règle
        # d'ancrage fait reposer tout l'article ; l'amputer en premier
        # reviendrait à retirer le fait du jour pour garder la mise en
        # perspective. Plancher à 2 500 caractères pour la même raison.
        while _place < _reserve and (snippet_len > _SLEN_PLANCHER or content_len > 2500):
            if snippet_len > _SLEN_PLANCHER:
                snippet_len = max(_SLEN_PLANCHER, snippet_len - 100)
            else:
                content_len = max(2500, content_len - 500)
            _place = _tpm - 500 - _prompt_tokens(content_len, snippet_len)
        sources_block, source_noms = _bloc_sources(snippet_len)
        noms_autorises = " | ".join(f'"{n}"' for n in source_noms) if source_noms else "(aucune)"
        print(f"     [FENÊTRE] matière réduite pour garder de quoi écrire : "
              f"contenu {_avant[0]}→{content_len} car., extraits {_avant[1]}→{snippet_len} car. "
              f"· réservation d'écriture {_place} tokens (cible {_reserve})", flush=True)
        if _place < _reserve:
            print(f"     [FENÊTRE] ⚠ plancher atteint : {_place} tokens seulement pour écrire "
                  f"— le prompt système ({int(_sys_len / _CHARS_PAR_TOKEN)} tokens) occupe l'essentiel "
                  f"de la fenêtre de {_tpm}", flush=True)

    # Relance avec article précédent : le modèle CORRIGE l'article existant au
    # lieu de tout réécrire depuis des sources tronquées — sans ce bloc, les
    # extraits raccourcis (200 chars) déclenchaient la règle HORS_PERIMETRE
    # ("pas assez de faits pour 700 mots") ou poussaient à inventer.
    article_precedent_block = ""
    if is_retry and previous_article:
        article_precedent_block = (
            "\n\nARTICLE PRÉCÉDENT (ta réponse à corriger) :\n"
            + json.dumps(previous_article, ensure_ascii=False)
            + "\n\nConserve tout ce qui est valide dans cet article ; ne modifie "
            "QUE ce que la CORRECTION OBLIGATOIRE ci-dessous exige. Renvoie "
            "l'article complet corrigé au même format JSON.\n"
        )

    regle_5 = (
        "" if (is_retry and previous_article) else
        "6. Si les extraits disponibles ne fournissent pas assez de faits précis pour 350 mots sans inventer, "
        "réponds uniquement HORS_PERIMETRE.\n"
    )
    instruction_finale = (
        "Corrige maintenant l'article ci-dessus." if (is_retry and previous_article)
        else "Rédige maintenant l'article complet."
    )

    # ── Ancrage sur UN SEUL événement ──
    # Défaut identifié le 19/07 (article Alzheimer, critique externe) : la
    # recherche par mots-clés remonte des sources qui partagent le THÈME
    # (« Alzheimer ») mais pas la même ACTUALITÉ (étude lithium + anticorps
    # anti-amyloïde + inversion des symptômes = 3 études distinctes fusionnées
    # de force). Le CONTENU SOURCE PRINCIPAL ci-dessus est l'événement unique
    # de l'article. Les autres sources ne sont pas jetées (ni matière ni
    # sources perdues) : celles qui décrivent une étude/annonce DIFFÉRENTE
    # servent de mise en perspective dans « Contexte », jamais confondues avec
    # le fait principal.
    ancre_block = (
        "\n\n⚠ ANGLE UNIQUE — RÈGLE DE COHÉRENCE ABSOLUE :\n"
        "L'article traite d'UN SEUL événement : celui décrit dans le CONTENU SOURCE "
        "PRINCIPAL ci-dessus (l'étude, l'annonce ou la décision précise qui est l'actualité du jour).\n"
        "- « Les faits » : UNIQUEMENT cet événement précis et ses données. N'y mélange JAMAIS "
        "les résultats d'une autre étude, même sur le même thème général.\n"
        "- Les sources ci-dessus qui décrivent une étude / une découverte / une annonce DIFFÉRENTE "
        "(autre équipe, autre mécanisme, autre date) ne rapportent PAS le même fait : utilise-les "
        "dans « Contexte » comme mise en perspective (« d'autres travaux récents… », en les "
        "distinguant clairement de l'actualité principale), jamais fusionnées dans « Les faits » "
        "comme si c'était la même trouvaille.\n"
        "- Si, après lecture, les sources ne convergent pas vers un événement principal identifiable "
        "et ne parlent que de sujets épars reliés par un simple mot-clé commun, réponds HORS_PERIMETRE "
        "plutôt que de produire un article qui agrège des actualités sans rapport.\n"
        "- TEST ANTI-DIGRESSION pour « Contexte » et « Débats et nuances » : avant d'écrire une phrase "
        "qui mentionne un AUTRE cas, lieu, instance ou exemple similaire (un autre volcan, un autre pays, "
        "un autre incident du même type…), vérifie qu'elle répond à la question « est-ce que ça aide "
        "directement à comprendre CETTE actualité précise ? ». Si la réponse est non — si c'est juste un "
        "fait parallèle intéressant mais sans lien de cause, de méthode ou de comparaison chiffrée avec "
        "l'événement principal — NE L'ÉCRIS PAS, même si une source en parle. Une comparaison n'est "
        "légitime que si elle est explicitement mise en relation avec le sujet principal (« contrairement "
        "à X, qui... », « comme dans le cas de Y, mais avec cette différence : ... ») — jamais une simple "
        "juxtaposition (« par ailleurs, X se produit aussi »).\n"
    )

    user_msg = (
        f"{attrib_header}"
        f"Catégorie probable : {category_hint}\n\n"
        f"CONTENU SOURCE PRINCIPAL :\n{content[:content_len]}"
        f"{sources_block}"
        f"{ancre_block}"
        f"{article_precedent_block}"
        f"RAPPEL ATTRIBUTION :\n"
        f"1. Le champ 'sources' ne doit contenir QUE des entrées dont l'URL figure dans les SOURCES ci-dessus.\n"
        f"2. Noms autorisés pour « Selon X » : {noms_autorises}. Aucun autre.\n"
        f"3. N'attribue un fait à une source QUE si ce fait est explicitement présent dans son extrait CONTENU.\n"
        f"   Si une information n'est dans aucun extrait, présente-la sans attribution ou omets-la.\n"
        f"4. JAMAIS « selon les experts », « des études montrent », « les scientifiques estiment » sans source précise.\n"
        f"5. STYLE D'ATTRIBUTION : maximum {MAX_ATTRIBUTIONS_SELON} « Selon X » / « D'après X » dans tout l'article, "
        f"et jamais deux phrases consécutives qui commencent ainsi. Varie les formes : attribution en fin de phrase "
        f"(« …, indique X »), verbe de citation (« X rapporte que… »), ou regroupe plusieurs faits d'une même source "
        f"sous une seule attribution. La variation porte sur la FORME uniquement — chaque fait attribué reste lié à "
        f"sa source réelle.\n"
        f"{regle_5}"
        f"{instruction_finale}"
    )

    if retry_feedback:
        user_msg += (
            "\n\nCORRECTION OBLIGATOIRE — ta précédente réponse attribuait des informations à des "
            "sources ABSENTES de la liste autorisée : « " + " » ; « ".join(retry_feedback[:8]) + " ». "
            f"Noms autorisés (NOM_SOURCE uniquement) : {noms_autorises}. "
            "Réécris l'article en n'attribuant chaque affirmation QU'À ces noms exacts, "
            "ou supprime les affirmations concernées."
        )

    if repetition_feedback:
        user_msg += (
            "\n\nCORRECTION OBLIGATOIRE — dans ta précédente réponse, ces phrases du résumé "
            "étaient une quasi-répétition du corps 'faits' ou d'une autre phrase du résumé : « "
            + " » ; « ".join(repetition_feedback[:5]) + " ». "
            "Réécris le champ 'resume' avec un vocabulaire et une syntaxe entièrement différents "
            "de ceux du corps — une synthèse, jamais un copier-coller déguisé."
        )

    if intra_feedback:
        user_msg += (
            "\n\nCORRECTION OBLIGATOIRE — ta précédente réponse répétait la même information "
            "plusieurs fois dans le corps (sous des formulations ou attributions différentes) : « "
            + " » ; « ".join(intra_feedback[:5]) + " ». "
            "Fusionne chaque information répétée en une seule mention et remplace les passages "
            "en doublon par des faits distincts issus des sources autorisées."
        )

    if selon_feedback:
        user_msg += (
            "\n\nCORRECTION OBLIGATOIRE — ta précédente réponse abusait des attributions "
            "« Selon X » / « D'après X » : " + " ; ".join(selon_feedback[:4]) + ". "
            f"Réduis à {MAX_ATTRIBUTIONS_SELON} maximum : regroupe les faits d'une même source sous une seule "
            "attribution et varie les formes (« …, indique X », « X rapporte que… »). "
            "N'attribue JAMAIS un fait à une source absente de la liste pour autant."
        )

    if fusion_feedback:
        user_msg += (
            "\n\nCORRECTION OBLIGATOIRE (règle 10 — fusion des sources) — ta précédente "
            "réponse empilait une phrase par source au lieu de les fusionner : "
            + " ; ".join(fusion_feedback[:3]) + ". "
            "Quand PLUSIEURS sources rapportent la MÊME information, écris UNE seule "
            "phrase avec attribution groupée — « Selon Le Monde, RFI et BFM TV, [fait] » "
            "— au lieu d'une phrase par source qui répète le fait en le reformulant. "
            "Une source ne mérite une phrase à elle seule que si elle apporte une "
            "information DIFFÉRENTE (un chiffre, une date, un acteur que les autres "
            "ne donnent pas). Supprime les phrases qui n'ajoutent rien."
        )

    if position_feedback:
        user_msg += (
            "\n\nCORRECTION OBLIGATOIRE (neutralité) — ta précédente réponse prenait "
            "position au lieu de rapporter : " + " ; ".join(position_feedback[:3]) + ". "
            "Le journal ne dit JAMAIS ce qu'un gouvernement, une institution ou une "
            "entreprise devrait faire. Si une source réclame une mesure, écris-le comme "
            "SA demande — « Human Rights Watch demande au gouvernement de publier les "
            "résultats de l'audit » — jamais comme une nécessité énoncée par l'article "
            "(« les autorités doivent… », « il est urgent de… »). Dans « Débats et "
            "nuances », remplace ces injonctions par de vraies limites : ce qui reste "
            "inconnu, contesté ou non établi."
        )

    if citations_feedback:
        user_msg += (
            "\n\nCORRECTION OBLIGATOIRE (citations) — " + " ; ".join(citations_feedback[:6]) + ". "
            "Chaque [n] dans le texte doit renvoyer au n-ième élément du tableau "
            "'sources' que tu renvoies, rien d'autre. Corrige le numéro s'il visait "
            "la bonne source à une position différente, ou retire la phrase si le "
            "fait ne provient d'aucune source listée."
        )

    if precision_feedback:
        user_msg += (
            "\n\nCORRECTION OBLIGATOIRE (précision) — " + " ; ".join(precision_feedback[:6]) + "."
        )

    if copie_feedback:
        user_msg += (
            "\n\nCORRECTION OBLIGATOIRE (originalité) — ces phrases recopient une "
            "source presque mot pour mot : " + " ; ".join(f"« {p} »" for p in copie_feedback[:5])
            + ". Réécris-les ENTIÈREMENT avec tes propres mots : autre construction, "
            "autre ordre des idées, phrases plus courtes. Ne change NI les chiffres, NI "
            "les dates, NI les noms, NI le degré de certitude, et n'ajoute aucun fait."
        )

    if accents_feedback:
        user_msg += (
            "\n\nCORRECTION OBLIGATOIRE (orthographe) — ton texte a perdu ses accents "
            "(« emeute », « prefet », « economie »). Réécris TOUT le JSON en français "
            "correct, avec tous les accents (é, è, ê, à, ç…), titres des sources compris."
        )

    if temporel_feedback:
        user_msg += (
            "\n\nCORRECTION OBLIGATOIRE (cohérence temporelle) — "
            + " ; ".join(temporel_feedback[:2]) + ". "
            "Les sources fournies n'ont pas toutes été publiées au même moment : "
            "certaines annoncent l'événement AVANT qu'il ait lieu, d'autres le "
            "racontent APRÈS. Réécris le titre ET le chapeau au temps de ce qui "
            "s'est RÉELLEMENT produit selon les sources les plus récentes — "
            "si l'événement a eu lieu, ne l'annonce jamais comme à venir. "
            "Vérifie aussi que les chiffres du chapeau et ceux de « Les faits » "
            "décrivent la même réalité dans la même unité."
        )

    if expand_feedback:
        user_msg += (
            "\n\nCORRECTION OBLIGATOIRE — " + expand_feedback + " "
            "Va chercher des faits NOUVEAUX et précis (chiffres, dates, déclarations) dans les "
            "extraits CONTENU des sources listées ci-dessus — ils contiennent plus de matière que "
            "ce que tu as utilisé. N'invente RIEN : si une source ne permet pas d'étoffer une section, "
            "cite-en une autre de la liste plutôt que de laisser la section courte. "
            "Renvoie l'article COMPLET (toutes les sections), pas seulement la partie à étoffer."
        )

    if titre_feedback:
        user_msg += "\n\nCORRECTION OBLIGATOIRE — " + titre_feedback

    if cliches_feedback:
        user_msg += (
            "\n\nCORRECTION OBLIGATOIRE — ta précédente réponse contenait des tournures "
            "génériques de remplissage typiques d'un texte généré automatiquement : « "
            + " » ; « ".join(cliches_feedback[:5]) + " ». "
            "Réécris ces passages en langage concret et informatif (un fait précis, un chiffre, "
            "un acteur nommé) — n'utilise ce type de formule que si elle apporte une information "
            "réellement nouvelle, jamais comme remplissage."
        )

    if intro_feedback:
        user_msg += (
            "\n\nCORRECTION OBLIGATOIRE — ton introduction ou le début de 'faits' contient "
            "des phrases génériques vides d'information : « "
            + " » ; « ".join(intro_feedback[:3]) + " ». "
            "Remplace-les par une entrée directe dans le fait principal : commence par un chiffre, "
            "un acteur nommé, une date ou une action concrète. Supprime toute phrase du type "
            "'ce sujet est un défi', 'il est important de comprendre', 'cette question s'inscrit dans…' "
            "— ces formules n'apportent aucune information au lecteur."
        )

    if nuances_feedback:
        user_msg += (
            "\n\nCORRECTION OBLIGATOIRE — ta section 'Débats et nuances' contient des généralités "
            "creuses, jamais suivies d'un exemple concret : « " + " » ; « ".join(nuances_feedback[:5]) + " ». "
            "Remplace chacune par une limite, une incertitude ou un désaccord PRÉCIS et propre à ce "
            "sujet (un chiffre encore provisoire, un point que les sources ne tranchent pas, une "
            "méthodologie contestée) — si tu ne trouves aucun exemple concret dans les sources, "
            "supprime la phrase plutôt que de la garder vide de sens."
        )

    if prospectif_feedback:
        user_msg += (
            "\n\nCORRECTION OBLIGATOIRE — ton article présente comme acquis un usage, un impact ou "
            "un potentiel qui n'est pourtant pas démontré dans les sources : « "
            + " » ; « ".join(prospectif_feedback[:5]) + " ». "
            "Mets ces passages au CONDITIONNEL (« pourrait », « pourrait potentiellement », « si "
            "cette piste se confirme ») dès que la source elle-même parle d'un prototype, d'une étude "
            "préliminaire, d'un projet ou d'une application envisagée — ne présente comme acquis que "
            "ce qui est déjà effectivement en usage ou démontré selon la source."
        )

    # Les modèles "reasoning" de Groq (famille openai/gpt-oss-*, qwen*)
    # documentent explicitement d'éviter les system prompts — tout mettre
    # dans le message utilisateur (doc officielle Groq, section Reasoning :
    # "Avoid system prompts - include all instructions in the user message!").
    # Comportement par défaut (Llama) strictement inchangé.
    if GROQ_MODEL.startswith(("openai/gpt-oss", "qwen/")):
        messages = [
            {"role": "user", "content": _select_prompt(article_type) + "\n\n" + user_msg},
        ]
    else:
        messages = [
            {"role": "system", "content": _select_prompt(article_type)},
            {"role": "user",   "content": user_msg},
        ]

    raw = None
    _all_keys = GROQ_ALL_KEYS
    # 8 cycles max (≈8 min) par article : le job GitHub a désormais 5 h
    # (timeout-minutes: 300) — on attend les fenêtres de rate limit Groq
    # plutôt que de perdre le sujet. La protection contre le timeout reste
    # le budget GLOBAL de la boucle de génération, pas ce plafond par
    # article. Si toutes les clés sont encore en rate limit après 8 cycles,
    # on abandonne CET article et on passe au suivant.
    # DISTINCTION TPM/TPD (16/07) : un 429 « per day » signifie que la clé a
    # épuisé son quota JOURNALIER — attendre 62 s est inutile, elle est retirée
    # de la rotation pour tout le run. Si TOUTES les clés sont mortes pour la
    # journée, QuotaJournalierEpuise remonte à la boucle principale qui arrête
    # le run proprement (les sujets seront retentés au créneau suivant).
    MAX_RETRY_CYCLES = 8  # cycles complets sur toutes les clés avant abandon
    RETRY_WAIT = 62       # secondes d'attente entre deux cycles (fenêtre rate-limit Groq = 60s)
    troncature_deja_reduite = False
    # Réservation de réponse : 3500 par défaut (voir _groq_call) ; montée à
    # 6000 UNIQUEMENT pour la relance après troncature — payer plus de TPD
    # seulement quand l'article en a réellement besoin, plutôt que de le
    # perdre (1 sujet mort tronqué deux fois à 3500 la nuit du 19/07).
    reservation_reponse = 3500
    # Une brève complète fait ~450 tokens de JSON. Réserver 3 500 comme pour un
    # article gaspille de la fenêtre TPM (12 000/min/clé, prompt + réservation)
    # sans rien apporter : 1 500 laisse trois fois la marge nécessaire tout en
    # permettant à une clé de traiter plusieurs brèves dans la même minute.
    if article_type == "breve":
        reservation_reponse = 1500
    for cycle in range(MAX_RETRY_CYCLES):
        keys_to_try = [(k, l) for k, l in _all_keys if k and k not in _CLES_MORTES_JOUR]
        if not keys_to_try:
            # Le TPD est une fenêtre glissante : une clé « morte » redevient
            # utilisable dès que ses tokens d'il y a 24 h sortent de la fenêtre,
            # et Groq annonce le délai exact. Le run du 29/07 a abandonné alors
            # qu'une clé revenait dans 6 min 32 s. On attend donc la première
            # libération quand elle est proche, au lieu de perdre les sujets
            # restants.
            def _reveiller_cles_expirees() -> list:
                for _k, _echeance in list(_DELAIS_LIBERATION.items()):
                    if _echeance <= time.time():
                        _CLES_MORTES_JOUR.discard(_k)
                        _DELAIS_LIBERATION.pop(_k, None)
                return [(k, l) for k, l in _all_keys if k and k not in _CLES_MORTES_JOUR]

            # 1) Réveiller d'abord les clés dont le délai est DÉJÀ écoulé. Sans
            # cette étape, une clé annonçant « try again in 1m3s » restait morte
            # jusqu'à la fin du run : le réveil n'avait lieu qu'à l'intérieur du
            # bloc d'attente ci-dessous, or une échéance passée donne un délai
            # négatif qui ne satisfait pas la condition — on abandonnait donc
            # avec des clés redevenues utilisables (constat sur le run du soir
            # du 29/07, qui s'est arrêté alors qu'une clé était libre depuis
            # plusieurs minutes).
            keys_to_try = _reveiller_cles_expirees()

            # 2) Sinon, attendre la prochaine libération si elle est proche.
            if not keys_to_try:
                _proch = min(_DELAIS_LIBERATION.values()) if _DELAIS_LIBERATION else None
                _attente = int(_proch - time.time()) if _proch else None
                if _attente is not None and 0 < _attente <= ATTENTE_MAX_LIBERATION:
                    print(f"     [GROQ] Toutes les clés au quota, mais l'une se libère "
                          f"dans {_attente // 60} min {_attente % 60} s (le TPD est une "
                          f"fenêtre glissante) — attente plutôt qu'abandon…")
                    time.sleep(_attente + 5)
                    keys_to_try = _reveiller_cles_expirees()
            if not keys_to_try:
                raise QuotaJournalierEpuise(
                    "Toutes les clés Groq ont épuisé leur quota journalier (TPD)")
        # Départ tournant : ne pas marteler toujours la clé 1 en premier —
        # chaque appel commence sur la clé suivante de la rotation.
        offset = _ROTATION_APPELS[0] % len(keys_to_try)
        _ROTATION_APPELS[0] += 1
        keys_to_try = keys_to_try[offset:] + keys_to_try[:offset]
        for key, label in keys_to_try:
            try:
                raw = _groq_call(key, messages, max_tokens=reservation_reponse)
                # Réponse DÉGÉNÉRÉE : Groq renvoie parfois des octets répétés
                # en boucle au lieu de texte (« \x13\x13… », « �/�/… »).
                # Ce n'est pas du JSON malformé, c'est le modèle qui déraille ;
                # aucune réparation n'est possible. Constat 30/07 après-midi :
                # 9 sujets sur 14 perdus comme ça, comptés en « Pas de JSON ».
                # On réessaie sur la CLÉ SUIVANTE plutôt que de perdre le sujet
                # — la dégénérescence est aléatoire, pas liée au contenu.
                if _reponse_degeneree(raw):
                    print(f"     [GROQ] {label} : réponse dégénérée "
                          f"({len(raw)} car. non textuels) — nouvelle clé…")
                    continue
                break
            except TronqueError as _tronque:
                # Complétion coupée à max_tokens : réessayer UNE fois (même
                # clé, même cycle) avec une consigne de concision explicite
                # ET une réservation doublée — sans ça le sujet est perdu à
                # coup sûr (JSON invalide).
                if troncature_deja_reduite:
                    # Dernier recours avant de perdre le sujet : récupérer le
                    # JSON partiel. Mesuré sur 27 runs (28/07) : la relance à
                    # 6000 ne sauve que 11 % des cas (4 sur 38), et les 34
                    # échecs restants ont brûlé ~323 k tokens — 3 quotas
                    # journaliers de clé — pour zéro article. La distribution
                    # des complétions est bimodale (médiane 1417 tokens, ou
                    # emballement jusqu'à la coupure) : quand le modèle part en
                    # boucle, lui donner plus de place ne le fait pas
                    # converger. L'article récupéré repasse par TOUS les
                    # garde-fous (longueur, sources, qualité, fact-check) —
                    # s'il est réellement incomplet, il est rejeté là.
                    if _tronque.contenu.strip():
                        print("     [GROQ] Toujours tronquée — récupération du "
                              "JSON partiel plutôt que perte du sujet…")
                        raw = _tronque.contenu
                        break
                    raise ValueError("Réponse tronquée à max_tokens malgré la consigne de concision")
                troncature_deja_reduite = True
                reservation_reponse = 6000
                print(f"     [GROQ] Complétion tronquée à max_tokens — nouvelle tentative avec consigne de concision et réservation élargie")
                messages = messages + [{
                    "role": "user",
                    "content": ("Ta réponse précédente a été coupée car trop longue. "
                                "Recommence en visant 600 mots de corps MAXIMUM au total : "
                                "va à l'essentiel, fusionne les redites, ta réponse JSON "
                                "complète doit tenir en moins de 4000 tokens."),
                }]
                continue
            except Exception as e:
                err = str(e)
                # ── 402 : CLÉ ÉPUISÉE, PAS PANNE — même traitement qu'un TPD ──
                # Run 281 (26/08) : 24 refus 402 « Check your subscription »,
                # chacun tuant son sujet net. La rédaction ne connaissait que
                # le 429 ; un 402 tombait dans le `raise` générique, sans
                # rotation ni marquage. Le fact-check, lui, rotationnait déjà
                # (correctif du 25/08) — d'où l'asymétrie visible dans le
                # journal : « [VERIF] clé épuisée (402) — passage à la clé
                # suivante » d'un côté, un traceback de l'autre.
                # Un 402 est définitif pour la clé (solde du compte à zéro),
                # jamais transitoire : on la retire du run, comme un TPD.
                if "402" in err:
                    _CLES_MORTES_JOUR.add(key)
                    _restantes = len([k for k, _ in keys_to_try
                                      if k not in _CLES_MORTES_JOUR])
                    print(f"     [GROQ] {label} : solde épuisé (402) — retirée "
                          f"de la rotation pour ce run ({_restantes} restante(s))")
                    print(f"     [GROQ-BRUT] {err[:300]}")
                    if _restantes == 0:
                        raise QuotaJournalierEpuise(
                            "Solde épuisé (402) sur toutes les clés du fournisseur")
                    continue
                if "429" in err or "rate_limit" in err.lower():
                    if _est_quota_journalier(err):
                        # Lire le solde RÉEL avant de condamner la clé : un
                        # 429 « per day » peut venir d'une requête trop grosse
                        # pour le solde restant, pas d'une clé vide.
                        restant = _tpd_restant(err)
                        prompt_est = int(sum(len(m.get("content", "")) for m in messages) / _CHARS_PAR_TOKEN)
                        # Constat du 21/07 : marge de 2200 + plancher de
                        # réservation à 1500 pouvaient exiger un solde réel
                        # bien supérieur à ce qu'exprimait la condition (le
                        # max(1500,...) pouvait dépasser restant-prompt_est-300
                        # et redemander plus que ce qui restait). Sur ce run,
                        # 18 clés avaient un solde réel (22 à 7869 tokens) mais
                        # aucune n'a jamais atteint cette marge — le repêchage
                        # ne s'est JAMAIS déclenché. Reformulé pour que la
                        # réservation soit toujours strictement bornée par le
                        # solde réel (pas de plancher qui la dépasse) : la
                        # troncature JSON qui en résulterait est déjà gérée
                        # séparément par la relance à réservation élargie.
                        MARGE_MIN_COMPLETION = 1200  # en dessous, JSON quasi toujours coupé
                        SECURITE = 200
                        if restant is not None and restant > prompt_est + MARGE_MIN_COMPLETION + SECURITE:
                            reservation = restant - prompt_est - SECURITE
                            try:
                                print(f"     [GROQ] {label} : solde journalier ~{restant} tokens — "
                                      f"nouvel essai avec réservation réduite à {reservation}")
                                raw = _groq_call(key, messages, max_tokens=reservation)
                                break
                            except Exception:
                                pass  # échec confirmé → clé morte ci-dessous
                        _CLES_MORTES_JOUR.add(key)
                        _d = _delai_liberation(err)
                        if _d is not None:
                            _DELAIS_LIBERATION[key] = time.time() + _d
                        print(f"     [GROQ] {label} : quota JOURNALIER épuisé"
                              f"{f' (solde ~{restant} tokens, insuffisant)' if restant is not None else ''}"
                              f" — retirée de la rotation pour ce run")
                        # Message BRUT de Groq (21/07, doute de Nahil sur une
                        # possible confusion TPD/TPM) — tronqué à 300 car. pour
                        # ne pas polluer les logs, mais suffisant pour vérifier
                        # noir sur blanc "per day" vs "per minute" sans se fier
                        # à notre seule classification.
                        print(f"     [GROQ-BRUT] {err[:300]}")
                        continue
                    idx = keys_to_try.index((key, label))
                    if idx < len(keys_to_try) - 1:
                        next_label = keys_to_try[idx + 1][1]
                        print(f"     [GROQ] Rate limit sur {label} — bascule sur {next_label}")
                    else:
                        if cycle < MAX_RETRY_CYCLES - 1:
                            print(f"     [GROQ] Toutes les clés en rate limit — attente {RETRY_WAIT}s (cycle {cycle+1}/{MAX_RETRY_CYCLES})")
                            time.sleep(RETRY_WAIT)
                        else:
                            print(f"     [ERREUR GROQ] Rate limit atteint sur toutes les clés après {MAX_RETRY_CYCLES} cycles")
                else:
                    raise
        if raw is not None:
            break
    if raw is None:
        # BUG CORRIGÉ (07/08) : ce second cas remontait un RuntimeError NU,
        # pas `QuotaJournalierEpuise` — `run()` ne le rattrape que par son
        # `except Exception` générique, donc il ne casse PAS la boucle sur
        # `selection` : le sujet suivant est tenté, retombe sur les MÊMES
        # clés dans le même état, et répète l'attente. Constat du run du
        # 06/08 après-midi : 3h31 à enchaîner ce cycle sujet après sujet,
        # 0 article produit, jusqu'à l'annulation externe du job.
        # Si les 8 cycles courts (62 s) de ce bloc n'ont rien débloqué juste
        # après avoir déjà attendu jusqu'à ATTENTE_MAX_LIBERATION pour la
        # meilleure clé disponible, aucun sujet suivant n'ira mieux tant que
        # la fenêtre glissante n'a pas bougé — traiter ce cas comme le
        # premier, pour que le run s'arrête au lieu de tourner à vide.
        raise QuotaJournalierEpuise(
            f"Quota Groq épuisé sur toutes les clés après {MAX_RETRY_CYCLES} cycles d'attente")

    # BUG CORRIGÉ (30/07) : le marqueur n'était cherché que dans les 60
    # PREMIERS caractères. Le prompt demande de répondre HORS_PERIMETRE quand
    # les sources ne suffisent pas (règle 10), mais le modèle le fait souvent
    # précédé d'une phrase d'explication — le marqueur tombe alors au-delà de
    # 60 caractères, la réponse ne contient aucune accolade, et on la comptait
    # en « Pas de JSON dans la réponse », c'est-à-dire en panne technique.
    # C'était en réalité un verdict éditorial correct, mal classé. On cherche
    # donc le marqueur dans toute réponse dépourvue de JSON.
    # ⚠ 19/08 — le mode JSON change la FORME de cette réponse, pas son sens.
    # Le prompt dit « réponds uniquement HORS_PERIMETRE » (règles 1, 3, 16) :
    # c'est la porte de sortie éditoriale quand les sources ne suffisent pas.
    # En mode `json_object` le modèle ne PEUT plus répondre en texte brut — il
    # emballe le marqueur, par exemple {"reponse": "HORS_PERIMETRE"}. Le test
    # sur les 60 premiers caractères le manquerait dès que l'emballage est un
    # peu bavard, et un refus éditorial correct serait alors compté en panne
    # technique — exactement le défaut corrigé le 30/07, réintroduit par le
    # changement de mode. On reconnaît donc le marqueur dans toute réponse
    # COURTE ou dépourvue de corps rédigé, quelle que soit son enveloppe.
    _sans_corps = '"corps"' not in raw
    if "HORS_PERIMETRE" in raw and ("HORS_PERIMETRE" in raw[:60]
                                    or _sans_corps or len(raw) < 600):
        raise ValueError(raw.strip()[:120])

    # Extraire le JSON robustement (le modèle peut ajouter du texte avant/après)
    def _extract_json(text):
        m = re.search(r'```(?:json)?\s*(\{.*?\})\s*```', text, re.DOTALL)
        if m:
            candidate = _echapper_controles_json(
                re.sub(r',\s*([\}\]])', r'\1', m.group(1)))
            return json.loads(candidate)
        start = text.find('{')
        if start == -1:
            # Journaliser la réponse brute : sans ça, « Pas de JSON » est un
            # diagnostic aveugle. C'était 3 pertes sur 14 au run du 30/07
            # (~66 k tokens) sans qu'on puisse savoir ce que Groq avait rendu.
            print(f"     [GROQ-BRUT] réponse sans JSON ({len(text)} car.) : "
                  f"{text.strip()[:300]!r}")
            raise ValueError("Pas de JSON dans la réponse")
        candidate = _echapper_controles_json(
            re.sub(r',\s*([\}\]])', r'\1', text[start:]))
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            for i in range(len(candidate) - 1, 0, -1):
                if candidate[i] == '}':
                    try:
                        return json.loads(candidate[:i + 1])
                    except Exception:
                        continue
            # Repli sur la dernière accolade valide : ne marche que si la
            # coupure laisse une structure équilibrée. Or une troncature tombe
            # presque toujours AU MILIEU du tableau "sources" — il reste alors
            # un `[` ouvert et aucun préfixe n'est parsable. On referme donc
            # explicitement les structures restées ouvertes.
            repare = _reparer_json_tronque(candidate)
            if repare is not None:
                return repare
            raise ValueError("JSON non réparable")

    art = _extract_json(raw)

    # Un JSON récupéré après troncature peut se terminer en pleine phrase.
    # On coupe la dernière phrase incomplète de chaque section plutôt que de
    # publier un texte suspendu ; si la section devient trop courte, les
    # garde-fous de longueur s'en chargent juste après.
    if isinstance(art, dict) and isinstance(art.get("corps"), dict):
        for _sec, _txt in list(art["corps"].items()):
            if not isinstance(_txt, str) or not _txt.strip():
                continue
            _t = _txt.rstrip()
            if _t[-1:] in ".!?»\"'" :
                continue
            _coupe = max(_t.rfind("."), _t.rfind("!"), _t.rfind("?"))
            if _coupe > 40:  # garder la section si au moins une phrase entière
                art["corps"][_sec] = _t[:_coupe + 1]
                print(f"     [RÉCUP] section « {_sec} » : dernière phrase "
                      f"incomplète coupée")

    # Supprimer toute source dont l'URL n'est pas dans la liste réelle,
    # et écraser le nom avec celui de la source authoritative (évite les mismatches nom↔URL).
    real_title_by_url = {s["url"]: _media_name_from_url(s["url"], s.get("title", ""))
                        for s in real_sources}
    # Vrai titre de l'article/dépêche source (pas le nom du média) : le LLM
    # laisse souvent le champ 'titre' vide, la section SOURCES n'affichait
    # alors que « Média · Lire la source » sans intitulé (constat 19/07). On
    # réinjecte le titre réel remonté par DuckDuckGo/RSS quand il manque.
    real_headline_by_url = {
        s["url"]: (s.get("title") or "").strip()
        for s in real_sources if (s.get("title") or "").strip()
    }
    if "sources" in art:
        verified = []
        # 28/11 — MESURE, pas un reglage : les breves sortent a « 1 source
        # citee » alors que 8 sources reelles sont injectees, et on ne sait pas
        # si le redacteur n'en renvoie qu'une ou si ce filtre ecarte les autres.
        # On journalise donc ce qui entre, ce qui sort et POURQUOI, avant de
        # toucher a quoi que ce soit.
        _ecartees: list[str] = []
        for src in art["sources"]:
            if not isinstance(src, dict):
                _ecartees.append("entree non exploitable")
                continue
            url = src.get("url") or ""
            path = urlparse(url).path.rstrip("/") if url else ""
            if not _est_source_citables(url):
                _ecartees.append(f"domaine non citable ({url[:60]})")
                continue  # marchand/social — jamais une source, quel que soit le chemin d'entrée
            # 27/11 : l'URL renvoyee par le redacteur devait etre IDENTIQUE a
            # celle fournie, or il la reecrit (parametres de suivi retires,
            # http/https, chemin raccourci). Toute source non reconnue etait
            # silencieusement retiree de la liste : d'ou les breves annoncees a
            # « 0 source(s) citee(s) » ou « 1 source » alors que 8 sources
            # reelles avaient ete injectees. Meme appariement tolerant que
            # l'ancrage, et on retablit l'adresse canonique.
            _canon = _apparier_source_fournie(url, real_urls)
            if _canon and _canon != url:
                url = _canon
                src = dict(src)
                src["url"] = _canon
                path = urlparse(url).path.rstrip("/")
            if url in real_urls and len(path) > 3 and urlparse(url).scheme in ("http", "https"):
                src = dict(src)
                src["institution"] = real_title_by_url.get(url, src.get("institution", ""))
                if not (src.get("titre") or "").strip():
                    headline = real_headline_by_url.get(url, "")
                    # Ne pas dupliquer le nom du média comme titre
                    if headline and headline.lower() != (src.get("institution") or "").lower():
                        src["titre"] = headline
                verified.append(src)
            elif url not in real_urls:
                _ecartees.append(f"adresse jamais fournie ({url[:60]})")
            else:
                _ecartees.append(f"adresse sans chemin exploitable ({url[:60]})")
        print(f"     [SOURCES] le redacteur en a renvoye {len(art['sources'])}, "
              f"{len(verified)} retenue(s) sur {len(real_urls)} fournie(s)")
        for _motif in _ecartees:
            print(f"     [SOURCES] ecartee — {_motif}")
        art["sources"] = verified
        art["nb_sources"] = len(verified)

    return art


# ══════════════════════════════════════════════════════════════════════════════
# GÉNÉRATION HTML ARTICLE
# ══════════════════════════════════════════════════════════════════════════════

def build_spectrum_html(positions: dict) -> str:
    """Génère le bloc HTML spectrum — uniquement si verifie=true et acteurs présents."""
    if not positions or not positions.get("verifie") or not positions.get("acteurs"):
        return ""
    # Le LLM peut renvoyer "label_gauche": null ou des acteurs incomplets —
    # .get(clé, défaut) ne remplace pas un null existant (affichait "None"
    # aux deux extrémités de l'axe). On filtre aussi les acteurs sans nom ou
    # sans position numérique, et on borne la position à [0, 100].
    label_g = positions.get("label_gauche") or "Favorable"
    label_d = positions.get("label_droite") or "Critique"
    # Un acteur dont le DÉTAIL indique qu'aucune position n'est rapportée
    # (le LLM le génère quand même, avec une position inventée) ne doit PAS
    # figurer sur le curseur — sinon on affiche une prise de position là où
    # la légende dit « aucune position rapportée » (bug du 19/07, article
    # pompiers volontaires). On masque ces acteurs incertains.
    _SANS_POSITION_RE = re.compile(
        r"aucune prise de position|aucune position|non rapport|pas de position|"
        r"n['’]est pas rapport|position (?:inconnue|incertaine|non établie)|"
        r"ne se prononce pas|non précisée?|indéterminée?",
        re.IGNORECASE,
    )
    acteurs = []
    for a in positions["acteurs"]:
        if not isinstance(a, dict) or not a.get("nom"):
            continue
        if _SANS_POSITION_RE.search(str(a.get("detail") or "")):
            continue  # position non attestée → masquée
        try:
            pos = max(0, min(100, float(a.get("position"))))
        except (TypeError, ValueError):
            continue
        acteurs.append({**a, "position": pos})
    # Un spectre n'a de sens qu'avec AU MOINS DEUX camps réellement positionnés
    # (règle 10 du prompt : deux positions opposées, chacune attestée). S'il
    # reste 0 ou 1 acteur après filtrage, on masque tout le bloc plutôt que
    # d'afficher un curseur à un seul point.
    if len(acteurs) < 2:
        return ""
    COLORS = ["#4a90d9", "#e57373", "#66bb6a", "#ffa726", "#ab47bc"]
    markers = "\n".join(
        f'<div class="spectrum__marker" style="left:{a["position"]:g}%">'
        f'<span class="spectrum__marker-dot" style="background:{COLORS[i % len(COLORS)]}"></span>'
        f'</div>'
        for i, a in enumerate(acteurs)
    )
    legend_items = "\n".join(
        f'<div class="spectrum__legend-item">'
        f'<span class="spectrum__legend-dot" style="background:{COLORS[i % len(COLORS)]}"></span>'
        f'<span class="spectrum__legend-name">{_esc(a["nom"])}</span>'
        f'<span class="spectrum__legend-sub">{_esc(a.get("detail") or "")}</span>'
        f'</div>'
        for i, a in enumerate(acteurs)
    )
    return f"""<div class="spectrum">
  <div class="spectrum__title">POSITIONS DES ACTEURS</div>
  <div class="spectrum__labels"><span>{label_g}</span><span>{label_d}</span></div>
  <div class="spectrum__track">{markers}</div>
  <div class="spectrum__legend">{legend_items}</div>
</div>"""


def _typo_fr(text: str) -> str:
    """Normalise la typographie française : apostrophes, guillemets, ellipses."""
    import re
    # Apostrophe droite → typographique (entre deux caractères non-espaces)
    text = re.sub(r"(?<=[^\s])'(?=[^\s])", "’", text)
    # « cinq patrons de la IA » (titre du 29/12) : l'article s'élide devant IA.
    text = re.sub(r"\b([Ll])[ae] (?=IA\b)", r"\1’", text)
    # Guillemets droits " ... " → « ... » avec espaces insécables
    text = re.sub(r'"([^"]+)"', r"« \1 »", text)
    # Trois points → ellipse
    text = text.replace("...", "…")
    return text


def _slug_ascii(s: str) -> str:
    import unicodedata
    s = unicodedata.normalize("NFD", s)
    return "".join(c for c in s if unicodedata.category(c) != "Mn")


def _generate_fallback_image(title: str, category: str, slug: str, dest: str) -> None:
    """Génère une infographie typographique 1200x630 avec Pillow."""
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        return

    CAT_COLORS = {
        "societe": "#1a1a2e", "science": "#0f3460", "economie": "#1b262c",
        "tech": "#16213e", "sante": "#1a2f1a", "environnement": "#1a2f1a",
    }
    bg_color   = CAT_COLORS.get(category.lower(), "#111111")
    blue       = "#2563eb"
    W, H       = 1200, 630

    img  = Image.new("RGB", (W, H), bg_color)
    draw = ImageDraw.Draw(img)

    # Bande colorée en haut
    draw.rectangle([(0, 0), (W, 40)], fill=blue)

    # Polices — essaie DejaVuSans (toujours dispo dans Pillow)
    def _font(size, bold=False):
        try:
            name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
            return ImageFont.truetype(name, size)
        except Exception:
            return ImageFont.load_default()

    font_logo  = _font(26, bold=True)
    font_cat   = _font(15)
    font_title = _font(42, bold=True)
    font_sub   = _font(14)

    # Logo
    draw.text((32, 8), "lesfaits", font=font_logo, fill="white")

    # Catégorie
    cat_label = {"societe":"SOCIÉTÉ","science":"SCIENCE","economie":"ÉCONOMIE",
                 "tech":"TECH","sante":"SANTÉ","environnement":"ENVIRONNEMENT"}.get(category.lower(), category.upper())
    draw.text((32, 70), cat_label, font=font_cat, fill=blue)

    # Titre avec wrap manuel
    max_w = W - 80
    words  = title.split()
    lines  = []
    current = ""
    for word in words:
        test = (current + " " + word).strip()
        bbox = draw.textbbox((0, 0), test, font=font_title)
        if bbox[2] - bbox[0] > max_w and current:
            lines.append(current)
            current = word
        else:
            current = test
    if current:
        lines.append(current)

    if len(lines) > 2:
        lines = lines[:2]
        lines[1] = lines[1][:40].rstrip() + "…"

    y_title = 120
    for line in lines:
        draw.text((32, y_title), line, font=font_title, fill="white")
        bbox = draw.textbbox((0, 0), line, font=font_title)
        y_title += (bbox[3] - bbox[1]) + 12

    # Ligne horizontale
    draw.rectangle([(32, 520), (W - 32, 522)], fill=blue)

    # Textes bas
    from datetime import date as _date
    today = _date.today()
    MOIS_FR = ["","janvier","février","mars","avril","mai","juin","juillet","août","septembre","octobre","novembre","décembre"]
    date_str = f"{today.day} {MOIS_FR[today.month]} {today.year}"
    draw.text((32, 540), "Rédigé par IA · Les Faits", font=font_sub, fill="#888888")
    bbox_date = draw.textbbox((0, 0), date_str, font=font_sub)
    draw.text((W - 32 - (bbox_date[2] - bbox_date[0]), 540), date_str, font=font_sub, fill="#888888")

    os.makedirs(os.path.dirname(dest) or ".", exist_ok=True)
    img.save(dest, "JPEG", quality=90)


# ── Classification des sources ───────────────────────────────────────────────

_SOURCE_DOMAINS = {
    "government": [
        ".gouv.fr", ".gov", ".europa.eu", "elysee.fr", "assemblee-nationale.fr",
        "senat.fr", "gouvernement.fr", "who.int", "un.org", "conseil-etat.fr",
        "vie-publique.fr", "legifrance.gouv.fr",
    ],
    "institutional": [
        "wikipedia.org", "wikimedia.org", "commons.wikimedia.org",
        "insee.fr", "banque-france.fr", "has-sante.fr", "anses.fr",
        "meteofrance.fr", "ined.fr", "cnrs.fr", "inserm.fr",
        "nasa.gov", "esa.int", "cern.ch", "pasteur.fr",
        # Instituts publics de recherche ajoutés le 28/07 (sources primaires)
        "ird.fr", "inrae.fr", "cea.fr", "ademe.fr",
    ],
    "press_agency": ["reuters.com", "afp.com", "apnews.com"],
    "media": [
        "lemonde.fr", "lefigaro.fr", "leparisien.fr", "liberation.fr",
        "bbc.com", "theguardian.com", "nytimes.com", "francetvinfo.fr",
        "franceinfo.fr", "rtl.fr", "bfmtv.com", "20minutes.fr",
        "lepoint.fr", "lexpress.fr", "nouvelobs.com", "mediapart.fr",
        # Médias ajoutés le 28/07 — sans cette entrée ils seraient comptés
        # "tertiaires" et ne compteraient pas pour la règle ≥2 secondaires.
        "radiofrance.fr", "franceculture.fr", "courrierinternational.com",
        "slate.fr", "novethic.fr", "lesechos.fr", "ouest-france.fr",
        "la-croix.com", "france24.com", "rfi.fr", "theconversation.com",
    ],
}


def classify_source(url: str) -> str:
    """Retourne le type de source : government / institutional / press_agency / media / other."""
    if not url:
        return "other"
    try:
        host = urlparse(url).hostname or ""
    except Exception:
        return "other"
    # Vérification dans l'ordre : press/media/institutional avant government
    # pour que les domaines spécifiques priment sur les wildcards TLD (.gov, .gouv.fr)
    priority = ["press_agency", "media", "institutional", "government"]
    for stype in priority:
        domains = _SOURCE_DOMAINS.get(stype, [])
        if any(host == d.lstrip(".") or host.endswith(d) for d in domains):
            return stype
    return "other"


def _extract_image_from_source(url: str, source_type: str, dest: str) -> bool:
    """
    Tente d'extraire une image depuis une source gouvernementale ou institutionnelle.
    Retourne True si une image a été téléchargée avec succès.
    """
    hdrs = {"User-Agent": "LesFaits/1.1 (lesfaits.contact@gmail.com)"}

    # Wikipedia → API REST propre, pas de scraping HTML
    if "wikipedia.org" in url:
        try:
            parsed = urlparse(url)
            lang = parsed.hostname.split(".")[0]  # "fr" ou "en"
            title = parsed.path.rstrip("/").rsplit("/", 1)[-1]
            api = f"https://{lang}.wikipedia.org/api/rest_v1/page/summary/{title}"
            r = requests.get(api, timeout=10, headers=hdrs)
            if r.status_code == 200:
                data = r.json()
                img_url = (data.get("originalimage") or data.get("thumbnail") or {}).get("source", "")
                if img_url:
                    ir = requests.get(img_url, timeout=15, headers=hdrs)
                    if ir.status_code == 200 and len(ir.content) > 50_000:
                        open(dest, "wb").write(ir.content)
                        print(f"  [SOURCE] Image Wikipedia : {url}")
                        return True
        except Exception:
            pass
        return False

    # Gouvernement / institutionnel → scraping og:image
    if source_type in ("government", "institutional"):
        try:
            r = requests.get(url, timeout=12, headers=hdrs)
            if r.status_code != 200:
                return False
            soup = BeautifulSoup(r.text, "html.parser")

            img_url = ""

            # 1. og:image — priorité maximale
            og = soup.find("meta", property="og:image")
            if og:
                img_url = og.get("content", "")

            # 2. Première <img> dans <article> ou <main> de largeur ≥ 600
            if not img_url:
                for container in soup.select("article, main, [role='main']"):
                    for img in container.find_all("img"):
                        src = img.get("src", "")
                        try:
                            w = int(img.get("width", 0))
                        except (ValueError, TypeError):
                            w = 0
                        if src and w >= 600:
                            img_url = src
                            break
                    if img_url:
                        break

            # 3. Première <figure> img
            if not img_url:
                fig = soup.select_one("figure img")
                if fig:
                    img_url = fig.get("src", "")

            if not img_url:
                return False

            # URL relative → absolue
            if img_url.startswith("//"):
                img_url = "https:" + img_url
            elif img_url.startswith("/"):
                p = urlparse(url)
                img_url = f"{p.scheme}://{p.hostname}{img_url}"

            ir = requests.get(img_url, timeout=15, headers=hdrs)
            if ir.status_code == 200 and len(ir.content) > 50_000:
                open(dest, "wb").write(ir.content)
                print(f"  [SOURCE] Image {source_type} : {urlparse(url).hostname}")
                return True
        except Exception:
            pass

    return False


def _est_du_francais(kw: str) -> bool:
    """Le mot-clé visuel est-il resté en français ?

    Pexels est un moteur anglophone : une requête française ne rend rien de
    pertinent et l'article récupère une image générique hors-sujet. Deux
    critères, l'un OU l'autre suffit :
      (a) un mot vide français (de, des, du, le, la, pour, avec…) — ces mots
          n'existent pas dans une requête anglaise de 3-4 mots ;
      (b) une lettre accentuée — l'anglais n'en a pas, et `clean` a déjà
          retiré la ponctuation sans toucher aux accents.
    Volontairement étroit : « france », « paris », « europe » sont des mots
    anglais valides en requête stock et ne doivent PAS déclencher.
    """
    if not kw:
        return False
    if re.search(r"[éèêëàâçùûôîï]", kw):
        return True
    _VIDES_FR = {"de", "des", "du", "le", "la", "les", "un", "une", "et",
                 "en", "au", "aux", "pour", "sur", "avec", "dans", "par"}
    return any(m in _VIDES_FR for m in kw.split())


# Fallback par CATÉGORIE en anglais : envoyer un titre français brut à
# Pexels (moteur anglophone) renvoie des images génériques hors-sujet —
# une plage de bord de mer sur un article pompiers, p.ex. (constat 19/07,
# l'extraction LLM échouait sous rate limit et retombait sur le titre FR).
# Mieux vaut une image neutre mais cohérente avec la rubrique.
_FALLBACK_CATEGORIE = {
    "sante": "hospital medical laboratory",
    "science": "science laboratory research",
    "economie": "office business finance city",
    "tech": "technology computer data center",
    "environnement": "nature landscape environment",
    "societe": "french town hall building",
}


def extract_visual_keywords(title: str, summary: str, category: str) -> str:
    """
    Utilise Groq (llama-3.3-70b) pour extraire 3 mots-clés visuels en anglais.
    Retourne une chaîne de mots séparés par des espaces, ex: "heat wave france summer"
    Fallback sur le titre nettoyé si Groq indisponible.
    """
    fallback_kw = _FALLBACK_CATEGORIE.get((category or "").lower(), "france city landscape")

    key = GROQ_ALL_KEYS[0][0] if GROQ_ALL_KEYS else ""
    if not key:
        return fallback_kw
    try:
        messages = [{
            "role": "user",
            "content": (
                f"Article: {title}\n"
                f"Summary: {summary[:200]}\n"
                f"Category: {category}\n\n"
                "Extract 3-4 English keywords to search for a relevant stock photo illustration. "
                "Prefer concrete visual subjects (place, object, event, scene). "
                "If the subject is specifically about women/girls or men/boys "
                "(e.g. women's sport, a female athlete), include 'women' or 'men' "
                "in the keywords so the photo matches — never a mismatched gender. "
                "Avoid abstract concepts. "
                "Reply with ONLY the keywords separated by spaces, nothing else."
            )
        }]
        result = _groq_call(key, messages, max_tokens=30)
        # Nettoyer la réponse (parfois entre guillemets ou avec ponctuation)
        # « UN » (l'ONU) était lu comme l'article français « un » : le repli
        # « city street people france » a illustré Macron au Liban par des
        # passants parisiens (23/12).
        clean = choix_image.requete_propre(result)
        # BUG CORRIGÉ (05/08) : ce commentaire décrivait un contrôle du
        # français qui N'EXISTAIT PAS — le code ne testait que `if clean`
        # (réponse non vide). Le LLM répond parfois en français malgré la
        # consigne, et ces mots-clés partaient tels quels vers Pexels, moteur
        # anglophone : « festival de films américain », « puces électroniques »,
        # « étoile supergéante rouge » ne rendent rien de pertinent, l'article
        # récupère alors une image générique hors-sujet. Mesuré sur les 149
        # articles publiés : 6 cas (4 %).
        # Même classe de défaut que la journalisation du 02/08 — un commentaire
        # décrivait une intention, pas le code. Le contrôle existe maintenant.
        if clean and _est_du_francais(clean):
            print(f"  [IMG] mots-clés rendus en français (« {clean[:40]} ») — "
                  f"repli sur le fallback catégorie")
            clean = ""
        kw = clean[:80] if clean else fallback_kw
        # Garde-fou déterministe : sujet explicitement féminin (titre FR) →
        # forcer "women" si le LLM ne l'a pas mis (photo d'hommes sur un
        # article "CAN féminine", constat 26/07).
        if re.search(r"f[ée]minin|f[ée]minine|\bfemmes?\b|\bdames?\b", title or "", re.IGNORECASE):
            if "women" not in kw and "woman" not in kw:
                kw = f"women {kw}"
        return kw
    except Exception:
        return fallback_kw


# Photos Pexels déjà utilisées dans ce run (évite les doublons visuels)
_USED_PEXELS_IDS: set[int] = set()
# URLs Wikimedia déjà utilisées dans ce run
_USED_WIKIMEDIA_URLS: set[str] = set()
# Hash MD5 de toutes les images existantes — comparaison par contenu, cross-run
_USED_IMAGE_HASHES: set[str] = set()
# Empreintes visuelles : le MD5 ne reconnaît pas une photo que nous avons
# recompressée en l'enregistrant ; la même photo a servi quatre fois (23/12).
_USED_EMPREINTES: set[int] = set()


def _empreinte_image(source) -> int | None:
    """Empreinte d'un chemin ou d'octets ; None si illisible."""
    try:
        import io as _io
        from PIL import Image
        with Image.open(_io.BytesIO(source) if isinstance(source, bytes) else source) as im:
            return choix_image.empreinte(im)
    except Exception:
        return None


def _img_hash(data: bytes) -> str:
    import hashlib
    return hashlib.md5(data).hexdigest()


def _init_used_images():
    """Charge le hash MD5 de toutes les images existantes pour bloquer les doublons."""
    import hashlib
    img_dir = ROOT / "assets" / "images"
    if not img_dir.exists():
        return
    for f in [*img_dir.glob("*.jpg"), *img_dir.glob("*.png"), *img_dir.glob("*.webp")]:
        try:
            _USED_IMAGE_HASHES.add(hashlib.md5(f.read_bytes()).hexdigest())
        except Exception:
            pass
    for f in img_dir.glob("*.jpg"):
        petite = f.with_name(f.stem + "-480.webp")
        e = _empreinte_image(petite if petite.exists() else f)
        if e is not None:
            _USED_EMPREINTES.add(e)
    print(f"  [images] {len(_USED_IMAGE_HASHES)} hashes et {len(_USED_EMPREINTES)} "
          f"empreintes chargés (anti-doublon)")


def _optimize_image_file(path, max_width: int = 1200, quality: int = 82) -> None:
    """Redimensionne à max_width et recompresse en JPEG q82 si ça fait gagner
    du poids — les héros s'affichent à 1140px max, inutile de servir du 4K.
    Ne touche pas au fichier si l'optimisation ne réduit pas sa taille.
    Génère aussi les variantes WebP (pleine taille + vignette 480px) servies
    par les templates — le JPEG reste la source de vérité (og:image, RSS,
    newsletter, fallback <picture>)."""
    try:
        from PIL import Image
        import io as _io
        p = str(path)
        avant = os.path.getsize(p)
        img = Image.open(p)
        if img.mode not in ("RGB", "L"):
            img = img.convert("RGB")
        if img.width > max_width:
            ratio = max_width / img.width
            img = img.resize((max_width, int(img.height * ratio)), Image.LANCZOS)
        buf = _io.BytesIO()
        img.save(buf, "JPEG", quality=quality, optimize=True, progressive=True)
        if buf.tell() < avant:
            with open(p, "wb") as f:
                f.write(buf.getvalue())
        _make_webp_variants(p, img=img)
    except Exception as e:
        print(f"  [WARN] optimisation image {path}: {e}")


def _make_webp_variants(jpg_path: str, img=None) -> None:
    """Écrit slug.webp (≤1200px, q80) et slug-480.webp (≤480px, q78) à côté
    du JPEG. Les cartes s'affichent à 400×110 ou 80×54 : servir le 1200px
    partout gaspillait ~80 % du poids transféré."""
    from PIL import Image
    if img is None:
        img = Image.open(jpg_path)
        if img.mode not in ("RGB", "L"):
            img = img.convert("RGB")
    base, _ = os.path.splitext(str(jpg_path))
    img.save(base + ".webp", "WEBP", quality=80, method=6)
    thumb = img
    if img.width > 480:
        ratio = 480 / img.width
        thumb = img.resize((480, int(img.height * ratio)), Image.LANCZOS)
    thumb.save(base + "-480.webp", "WEBP", quality=78, method=6)


def _ensure_webp_variants(img_dir: str = "assets/images") -> None:
    """Auto-réparation à chaque run : génère les variantes WebP manquantes
    pour tout JPEG du dossier (images ajoutées par d'autres scripts, stock
    historique). Ne réécrit jamais une variante existante."""
    from pathlib import Path as _P
    made = 0
    for jpg in _P(img_dir).glob("*.jpg"):
        if jpg.stem.endswith("-480"):
            continue
        base = str(jpg)[: -len(".jpg")]
        if os.path.exists(base + ".webp") and os.path.exists(base + "-480.webp"):
            continue
        try:
            _make_webp_variants(str(jpg))
            made += 1
        except Exception as e:
            print(f"  [WARN] variantes WebP {jpg.name}: {e}")
    if made:
        print(f"  [images] {made} jeu(x) de variantes WebP générés")


def _download_hero(
    keyword: str,
    slug: str,
    dest: str,
    sources: list | None = None,
    title: str = "",
    summary: str = "",
    category: str = "societe",
) -> tuple[str, str]:
    """
    Cherche une image hero dans l'ordre de priorité :
    0. Sources de l'article (gov/institutionnel/Wikipedia)
    1. Pexels (photos de stock modernes, professionnelles, jamais de gravures
       ni de vrais patients — c'est la source par défaut depuis juillet 2026 :
       Wikimedia en premier servait des gravures du XVIIIe et des photos
       médicales de patients réels identifiables)
       La photo retenue est celle dont la description montre le sujet
       (`choix_image`), jamais la première venue
    2. Wikimedia Commons (fallback, filtré : jamais pour la catégorie santé,
       jamais d'œuvres d'art/scans de musée)
    3. Photo neutre de la rubrique, puis og-default.jpg

    Retourne (source_type, credit) ex: ("pexels", "Pexels / John Doe")
    """
    import urllib.parse
    os.makedirs(os.path.dirname(dest) or ".", exist_ok=True)
    hdrs = {"User-Agent": "LesFaits/1.1 (lesfaits.contact@gmail.com)"}

    # Noms de fichier suspects : cartes/logos/schémas, MAIS AUSSI tout ce qui
    # trahit une œuvre d'art ou un scan d'archive (gravures, lithographies,
    # collections de musée type Wellcome) — Wikimedia en est saturé et une
    # gravure satirique du XVIIIe a déjà illustré un article nutrition.
    _BAD = (
        "map", "flag", "logo", "icon", "diagram", "chart", "graph", "coat",
        "blason", "carte", "drapeau", "schema", "plan_", "seal_", "emblem",
        "stamp", "badge", "symbol", "sign_", "portrait_", "headshot",
        "engraving", "etching", "woodcut", "lithograph", "gravure", "estampe",
        "drawing", "sketch", "painting", "tableau", "manuscript", "manuscrit",
        "wellcome", "folio", "plate_", "illustration_", "caricature",
        "patient", "autopsy", "cadaver", "surgery_", "wound",
    )
    # Termes d'œuvre d'art dans les métadonnées Wikimedia (catégories/description)
    _ART_META = (
        "engraving", "etching", "woodcut", "lithograph", "painting", "drawing",
        "watercolor", "watercolour", "manuscript", "wellcome collection",
        "wellcome images", "art of", "oil on canvas", "18th century",
        "17th century", "19th century", "medieval", "caricature", "satirical",
        "patients", "medical illustration",
    )

    def _is_bad(url: str, w: int, h: int) -> bool:
        fname = url.rsplit("/", 1)[-1].lower()
        if any(b in fname for b in _BAD):
            return True
        if w > 0 and h > 0 and (h / w > 1.4 or w / h < 0.5):
            return True
        return False

    def _save(data: bytes, source_type: str, credit: str, detail: str = "") -> tuple[str, str] | None:
        h = _img_hash(data)
        e = _empreinte_image(data)
        if h in _USED_IMAGE_HASHES or (e is not None and choix_image.deja_vue(e, _USED_EMPREINTES)):
            print(f"  [SKIP-DUP] {slug} → image identique déjà utilisée ({source_type})")
            return None
        with open(dest, "wb") as _f:
            _f.write(data)
        _optimize_image_file(dest)
        _USED_IMAGE_HASHES.add(h)
        if e is not None:
            _USED_EMPREINTES.add(e)
        print(f"  [OK] {slug} → {credit} ({source_type}){detail}")
        return source_type, credit

    # ── 0. Sources de l'article ──────────────────────────────────────────────
    for src in (sources or []):
        url = src.get("url") or "" if isinstance(src, dict) else str(src)
        if not url:
            continue
        stype = classify_source(url)
        if stype in ("press_agency", "media"):
            print(f"  [SKIP] {urlparse(url).hostname} — droits non libres")
            continue
        if _extract_image_from_source(url, stype, dest):
            with open(dest, "rb") as _f:
                h = _img_hash(_f.read())
            if h in _USED_IMAGE_HASHES:
                os.remove(dest)
                print(f"  [SKIP-DUP] {slug} → image source identique à une existante")
                continue
            _optimize_image_file(dest)
            _USED_IMAGE_HASHES.add(h)
            host = urlparse(url).hostname or url
            return stype, host

    # ── 1. Pexels — source PRINCIPALE (photos pro, jamais d'archives) ────────
    # La PREMIÈRE photo rendue était prise sans regarder ce qu'elle montre.
    # Pexels décrit chaque photo : `choix_image` compare cette description au
    # sujet et écarte pays étrangers, drapeaux, militaires et inconnus.
    contexte = f"{title} {summary}"

    def _pexels(requete: str) -> list:
        if not PEXELS_KEY:
            return []
        try:
            r = requests.get(
                "https://api.pexels.com/v1/search",
                params={"query": requete, "orientation": "landscape",
                        "per_page": 30, "size": "large"},
                headers={"Authorization": PEXELS_KEY},
                timeout=8,
            )
            if r.status_code == 200:
                return r.json().get("photos", [])
            print(f"  [IMG] Pexels HTTP {r.status_code} pour « {requete} »")
        except Exception as e:
            print(f"  [IMG] Pexels injoignable : {type(e).__name__}")
        return []

    def _prendre(classees: list, seuil: int, requete: str) -> tuple[str, str] | None:
        for points, photo in classees:
            if points < seuil:
                return None
            photo_id = photo.get("id", 0)
            img_url = (photo.get("src") or {}).get("large2x", "")
            if photo_id in _USED_PEXELS_IDS or not img_url:
                continue
            try:
                ir = requests.get(img_url, timeout=8, headers=hdrs)
            except Exception:
                continue
            if ir.status_code == 200 and len(ir.content) > 20_000:
                result = _save(ir.content, "pexels",
                               f"Pexels / {photo.get('photographer', 'Pexels')}",
                               f" — note {points}, « {requete} » : {(photo.get('alt') or '')[:90]}")
                if result:
                    _USED_PEXELS_IDS.add(photo_id)
                    return result
        return None

    generique = _FALLBACK_CATEGORIE.get((category or "").lower(), "france city landscape")
    # a) les mots du rédacteur, b) ceux d'un second appel s'ils ne donnent rien.
    recherche = choix_image.requete_propre(keyword)
    classees = choix_image.classer(
        [p for q in choix_image.requetes(keyword, title) for p in _pexels(q)], recherche, contexte)
    result = _prendre(classees, choix_image.NOTE_MIN, recherche)
    if result:
        return result
    vis_kw = extract_visual_keywords(title or keyword, summary, category)
    if vis_kw != generique:
        secondes = choix_image.classer(_pexels(vis_kw), vis_kw, contexte)
        result = _prendre(secondes, choix_image.NOTE_MIN, vis_kw)
        if result:
            return result
        classees = sorted([*classees, *secondes], key=lambda x: -x[0])
    result = _prendre(classees, choix_image.NOTE_PASSABLE, f"{recherche} / {vis_kw}")
    if result:
        return result
    print(f"  [IMG] {slug} : aucune photo ne montre le sujet (« {recherche} » / « {vis_kw} »)")

    # ── 2. Wikimedia Commons — fallback filtré ───────────────────────────────
    # JAMAIS pour la santé : Commons contient des photos de patients réels
    # identifiables (une photo d'enfant malade a déjà illustré un article).
    if category != "sante":
        try:
            params = urllib.parse.urlencode({
                "action": "query", "format": "json", "generator": "search",
                "gsrnamespace": "6", "gsrsearch": recherche, "gsrlimit": "20",
                "prop": "imageinfo",
                "iiprop": "url|size|mime|extmetadata", "iiurlwidth": "1200"
            })
            r = requests.get(f"https://commons.wikimedia.org/w/api.php?{params}", timeout=5, headers=hdrs)
            pages = sorted(
                r.json().get("query", {}).get("pages", {}).values(),
                key=lambda p: p.get("index", 99)  # pertinence, et non largeur du fichier
            )
            for page in pages:
                ii = page.get("imageinfo", [{}])[0]
                if ii.get("mime", "") not in ("image/jpeg", "image/png", "image/webp"):
                    continue
                img_url = ii.get("thumburl") or ii.get("url", "")
                if not img_url:
                    continue
                w = ii.get("thumbwidth") or ii.get("width", 0)
                h = ii.get("thumbheight") or ii.get("height", 0)
                if w < 600 or h < 300 or _is_bad(img_url, w, h):
                    continue
                # Métadonnées : rejeter œuvres d'art, scans d'archives, patients
                meta = ii.get("extmetadata") or {}
                meta_txt = " ".join(
                    str((meta.get(k) or {}).get("value", ""))
                    for k in ("Categories", "ImageDescription", "ObjectName")
                ).lower()
                if any(t in meta_txt for t in _ART_META):
                    continue
                decrit = f"{page.get('title', '')} {(meta.get('ImageDescription') or {}).get('value', '')}"
                if choix_image.note(re.sub(r"<[^>]+>|[_.]", " ", decrit), recherche, contexte) < choix_image.NOTE_MIN:
                    continue
                if img_url in _USED_WIKIMEDIA_URLS:
                    continue
                ir = requests.get(img_url, timeout=5, headers=hdrs)
                if ir.status_code == 200 and len(ir.content) > 20_000:
                    # Les licences CC exigent l'auteur et la licence, pas seulement
                    # le nom de la médiathèque.
                    auteur, licence = (
                        re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", str((meta.get(k) or {}).get("value", "")))).strip()
                        for k in ("Artist", "LicenseShortName"))
                    credit = (f"{auteur[:60]} / " if auteur else "") + "Wikimedia Commons" \
                        + (f" ({licence})" if licence else "")
                    result = _save(ir.content, "wikimedia", credit)
                    if result:
                        _USED_WIKIMEDIA_URLS.add(img_url)
                        return result
        except Exception:
            pass

    # ── 3. Photo neutre de la rubrique, plutôt qu'une photo d'un autre sujet ─
    result = _prendre(choix_image.classer(_pexels(generique), generique, contexte),
                      choix_image.NOTE_PASSABLE, generique)
    if result:
        return result

    # ── 4. Fallback ultime : og-default.jpg ──────────────────────────────────
    print(f"  [FALLBACK] {slug} → og-default.jpg")
    default_src = ROOT / "assets" / "images" / "og-default.jpg"
    if default_src.exists():
        import shutil
        shutil.copy2(default_src, dest)
    return "default", "Les Faits"


# ── Constantes UI partagées ──────────────────────────────────────────────────
_NAV_LINKS = (
    '<a href="/categories/societe.html">Société</a>\n'
    '<a href="/categories/science.html">Science</a>\n'
    '<a href="/categories/economie.html">Économie</a>\n'
    '<a href="/categories/tech.html">Tech</a>\n'
    '<a href="/categories/sante.html">Santé</a>\n'
    '<a href="/categories/environnement.html">Environnement</a>\n'
    '<a href="/breves.html">Brèves</a>\n'
    '<a href="favoris.html">Favoris</a>\n'
    '<a href="/archive.html">Tous les articles</a>\n'
    '<a href="/methode.html">Comment on travaille</a>\n'
    '<a href="/a-propos.html">À propos &amp; réseaux</a>\n'
    '<a href="/#newsletter" class="nav-cta">S\'abonner à la newsletter</a>'
)
_BURGER_JS = (
    "function toggleMenu(){"
    "var b=document.getElementById('burger'),"
    "m=document.getElementById('nav-mobile'),"
    "o=document.getElementById('nav-overlay');"
    "b.classList.toggle('open');m.classList.toggle('open');o.classList.toggle('open');}"
    "\nfunction closeMenu(){"
    "document.getElementById('burger').classList.remove('open');"
    "document.getElementById('nav-mobile').classList.remove('open');"
    "document.getElementById('nav-overlay').classList.remove('open');}"
    "\ndocument.querySelectorAll('.nav-mobile a').forEach(function(a){"
    "a.addEventListener('click',closeMenu);});"
    "\ndocument.addEventListener('keydown',function(e){if(e.key==='Escape')closeMenu();});"
    # Dropdown catégories desktop
    "\ndocument.addEventListener('DOMContentLoaded',function(){"
    "var btn=document.getElementById('nav-cats-btn');"
    "var dd=document.getElementById('nav-cats-dd');"
    "if(!btn||!dd)return;"
    "btn.addEventListener('click',function(e){"
    "e.stopPropagation();"
    "var open=dd.classList.toggle('open');"
    "btn.classList.toggle('open',open);"
    "btn.setAttribute('aria-expanded',open?'true':'false');});"
    "document.addEventListener('click',function(){"
    "dd.classList.remove('open');btn.classList.remove('open');btn.setAttribute('aria-expanded','false');});"
    "document.addEventListener('keydown',function(e){"
    "if(e.key==='Escape'){dd.classList.remove('open');btn.classList.remove('open');btn.setAttribute('aria-expanded','false');}});});"
)
BURGER_HTML = (
    '<div class="nav-overlay" id="nav-overlay" onclick="closeMenu()"></div>\n'
    '<nav class="nav-mobile" id="nav-mobile">\n'
    + _NAV_LINKS + '\n</nav>\n'
    '<script>\n' + _BURGER_JS + '\n</script>'
)
BURGER_BTN = (
    '<button class="burger" id="burger" aria-label="Menu" onclick="toggleMenu()">'
    '<span></span><span></span><span></span></button>'
)

_ICO_GRID  = '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/></svg>'
_ICO_LIST  = '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><line x1="9" y1="6" x2="20" y2="6"/><line x1="9" y1="12" x2="20" y2="12"/><line x1="9" y1="18" x2="20" y2="18"/><circle cx="4" cy="6" r="1.5" fill="currentColor" stroke="none"/><circle cx="4" cy="12" r="1.5" fill="currentColor" stroke="none"/><circle cx="4" cy="18" r="1.5" fill="currentColor" stroke="none"/></svg>'
_ICO_INSTA = '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><rect x="2" y="2" width="20" height="20" rx="5"/><circle cx="12" cy="12" r="4"/><circle cx="17.5" cy="6.5" r="1.2" fill="currentColor" stroke="none"/></svg>'
_ICO_SPARK = '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9.937 15.5A2 2 0 0 0 8.5 14.063l-6.135-1.582a.5.5 0 0 1 0-.962L8.5 9.936A2 2 0 0 0 9.937 8.5l1.582-6.135a.5.5 0 0 1 .963 0L14.063 8.5A2 2 0 0 0 15.5 9.937l6.135 1.581a.5.5 0 0 1 0 .964L15.5 14.063a2 2 0 0 0-1.437 1.437l-1.582 6.135a.5.5 0 0 1-.963 0z"/><path d="M20 3v4m2-2h-4"/></svg>'
_ICO_MAIL  = '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><rect x="2" y="4" width="20" height="16" rx="2"/><path d="M2 7l10 7 10-7"/></svg>'
# Brèves — l'éclair, pictogramme du « flash info ». Ajouté le 07/08 : l'entrée
# Brèves réutilisait `_ICO_LIST`, identique à « Tous les articles », donc deux
# icônes rigoureusement identiques côte à côte dans le header (constat Nahil
# sur capture). Un éclair anguleux ne se confond ni avec les lignes+points de
# la liste, ni avec l'étoile arrondie de `_ICO_SPARK`, à 18 px comme au-delà.
_ICO_FLASH = '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M13 2 L4 13.5 h6.5 L11 22 l9 -11.5 h-6.5 z"/></svg>'

HEADER_NAV_DESKTOP = (
    '<nav class="nav-expand-group" aria-label="Navigation principale">\n'
    '      <div class="nav-cats-wrap">\n'
    '        <button class="nav-expand-item" id="nav-cats-btn" aria-label="Catégories" aria-haspopup="true" aria-expanded="false">'
    + _ICO_GRID +
    '<span class="nav-expand-label">Catégories</span></button>\n'
    '        <div class="nav-cats-dd" id="nav-cats-dd" role="menu">\n'
    '          <a class="cat-dd-item" href="/categories/societe.html" role="menuitem"><span class="cat-dd-dot" style="background:#78716c"></span>Société</a>\n'
    '          <a class="cat-dd-item" href="/categories/science.html" role="menuitem"><span class="cat-dd-dot" style="background:#06b6d4"></span>Science</a>\n'
    '          <a class="cat-dd-item" href="/categories/economie.html" role="menuitem"><span class="cat-dd-dot" style="background:#f97316"></span>Économie</a>\n'
    '          <a class="cat-dd-item" href="/categories/tech.html" role="menuitem"><span class="cat-dd-dot" style="background:#a855f7"></span>Tech</a>\n'
    '          <a class="cat-dd-item" href="/categories/sante.html" role="menuitem"><span class="cat-dd-dot" style="background:#f43f5e"></span>Santé</a>\n'
    '          <a class="cat-dd-item" href="/categories/environnement.html" role="menuitem"><span class="cat-dd-dot" style="background:#22c55e"></span>Environnement</a>\n'
    '        </div>\n'
    '      </div>\n'
    '      <a class="nav-expand-item" href="/breves.html" aria-label="Brèves">'
    + _ICO_FLASH +
    '<span class="nav-expand-label">Brèves</span></a>\n'
    '      <a class="nav-expand-item" href="/archive.html" aria-label="Tous les articles">'
    + _ICO_LIST +
    '<span class="nav-expand-label">Tous les articles</span></a>\n'
    '      <a class="nav-expand-item" href="/a-propos.html" aria-label="Réseaux">'
    + _ICO_INSTA +
    '<span class="nav-expand-label">Réseaux</span></a>\n'
    '      <a class="nav-expand-item" href="/methode.html" aria-label="Notre méthode">'
    + _ICO_SPARK +
    '<span class="nav-expand-label">Notre méthode</span></a>\n'
    '      <a class="nav-expand-item" href="/#newsletter" aria-label="Newsletter">'
    + _ICO_MAIL +
    '<span class="nav-expand-label">Newsletter</span></a>\n'
    '    </nav>'
)

DARK_TOGGLE = '<button class="dark-toggle" id="dark-toggle" aria-label="Mode sombre" title="Mode sombre">🌙</button>'

# Script injecté dans <head> pour éviter le flash (FOUC)
_DARK_INIT_HEAD = """<script>
(function(){var s=localStorage.getItem('theme'),d=false;document.documentElement.setAttribute('data-theme',d?'dark':'light');})();
</script>"""

# Analytics Umami
_ANALYTICS_JS = '<script defer src="https://cloud.umami.is/script.js" data-website-id="8d68a78f-97ae-4c95-a955-5d3df758f7e2"></script>'

# ── Lecteur audio (synthèse vocale navigateur, Web Speech API) ─────────────────
# Aucune API externe, aucun fichier audio généré : le texte est lu directement
# depuis le DOM déjà rendu (chapeau + faits + contexte + nuances), donc jamais
# désynchronisé du contenu affiché. Découpage phrase par phrase — lire un très
# long texte en un seul utterance fait planter la synthèse de Chrome après
# ~15s de silence interne (bug connu) ; la lecture par petits segments contourne
# le problème ET permet un vrai pause/reprise/progression.
AUDIO_PLAYER_HTML = """<div class="audio-player" id="audio-player" style="display:none">
  <div class="audio-player__row">
    <button type="button" class="audio-player__btn" id="audio-play" aria-pressed="false">
      <span class="audio-player__icon" id="audio-icon">🔊</span>
      <span id="audio-label">Écouter cet article</span>
    </button>
    <button type="button" class="audio-player__ctrl audio-player__ctrl--stop" id="audio-stop" aria-label="Arrêter la lecture" style="display:none">⏹</button>
  </div>
  <div class="audio-player__progress" id="audio-progress-wrap" style="display:none"><div class="audio-player__bar" id="audio-bar"></div></div>
  <div class="audio-player__settings" id="audio-settings" style="display:none">
    <label class="audio-player__setting-label" for="audio-speed">Vitesse</label>
    <select class="audio-player__select" id="audio-speed" aria-label="Vitesse de lecture">
      <option value="0.85">0.85×</option>
      <option value="1" selected>1×</option>
      <option value="1.15">1.15×</option>
      <option value="1.35">1.35×</option>
    </select>
  </div>
</div>"""

# Menu flottant + moteur audio persistant + navigation douce — injectés
# une seule fois par page via _build_footer(), jamais recréés lors d'une
# navigation interne (voir soft-nav plus bas) afin que la lecture survive
# au passage vers une autre page du site.
# AUDIO_GLOBAL_VERSION : à incrémenter à CHAQUE modification du bloc ci-dessous.
# patch_articles.py compare cette version aux sentinelles présentes dans les
# pages déjà publiées et remplace le bloc entier si elle diffère — sans ça,
# les articles patchés une première fois garderaient l'ancien moteur pour
# toujours (le simple marqueur "LFAudio existe" ne détecte pas les évolutions).
AUDIO_GLOBAL_VERSION = 9
AUDIO_GLOBAL_HTML = f"""<!-- LF_AUDIO_GLOBAL_START v{AUDIO_GLOBAL_VERSION} -->""" + """<div class="audio-float" id="audio-float" style="display:none" role="region" aria-label="Lecture audio en cours">
  <button type="button" class="audio-float__ctrl" id="audio-float-prev" aria-label="Phrase précédente"><svg viewBox="0 0 16 16" aria-hidden="true"><path d="M4.6 3v10" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/><path d="M12.4 3.6v8.8a.5.5 0 0 1-.8.4L6.2 8.4a.5.5 0 0 1 0-.8l5.4-4.4a.5.5 0 0 1 .8.4z" fill="currentColor"/></svg></button>
  <button type="button" class="audio-float__ctrl audio-float__ctrl--play" id="audio-float-play" aria-label="Lecture/Pause">
    <span id="audio-float-icon"><svg viewBox="0 0 16 16" aria-hidden="true"><path d="M5.2 3.2v9.6M10.8 3.2v9.6" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"/></svg></span>
  </button>
  <button type="button" class="audio-float__ctrl" id="audio-float-next" aria-label="Phrase suivante"><svg viewBox="0 0 16 16" aria-hidden="true"><path d="M11.4 3v10" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/><path d="M3.6 3.6v8.8a.5.5 0 0 0 .8.4l5.4-4.4a.5.5 0 0 0 0-.8L4.4 3.2a.5.5 0 0 0-.8.4z" fill="currentColor"/></svg></button>
  <div class="audio-float__info">
    <span class="audio-float__title" id="audio-float-title"></span>
    <span class="audio-float__time" id="audio-float-time"></span>
  </div>
  <button type="button" class="audio-float__ctrl audio-float__ctrl--close" id="audio-float-close" aria-label="Fermer la lecture"><svg viewBox="0 0 16 16" aria-hidden="true"><path d="m4 4 8 8M12 4l-8 8" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg></button>
</div>
<script>
(function(){
  // ── Lecteur audio PERSISTANT ────────────────────────────────────────────
  // Vit dans le pied de page, chargé une seule fois par vraie navigation
  // (jamais recréé par la navigation douce ci-dessous) : l'état de lecture
  // (segments, index, voix, vitesse) survit donc quand on quitte la page de
  // l'article en cours vers l'accueil ou un autre article.
  if(!('speechSynthesis' in window)){window.LFAudio={attachArticle:function(){}};return;}
  var floatBar=document.getElementById('audio-float'),
      floatPlay=document.getElementById('audio-float-play'),
      floatIcon=document.getElementById('audio-float-icon'),
      floatPrev=document.getElementById('audio-float-prev'),
      floatNext=document.getElementById('audio-float-next'),
      floatClose=document.getElementById('audio-float-close'),
      floatTitle=document.getElementById('audio-float-title'),
      floatTime=document.getElementById('audio-float-time');

  var segments=[],idx=0,playing=false,paused=false,rate=1,voice=null,voicesReady=false;
  try{
    var savedRate=localStorage.getItem('lesfaits_audio_rate');
    if(savedRate)rate=parseFloat(savedRate)||1;
  }catch(e){}

  function pickVoice(){
    var all=speechSynthesis.getVoices();
    if(!all.length)return false;
    var fr=all.filter(function(v){return v.lang&&v.lang.toLowerCase().indexOf('fr')===0;});
    if(!fr.length)fr=all;
    voice=fr.find(function(v){return v.name.indexOf('Google')!==-1;})||fr[0];
    return true;
  }
  function ensureVoiceLoaded(cb){
    if(voicesReady){cb();return;}
    if(pickVoice()){voicesReady=true;cb();return;}
    var done=false;
    var onChange=function(){
      if(done)return;
      if(pickVoice()){done=true;voicesReady=true;speechSynthesis.removeEventListener('voiceschanged',onChange);cb();}
    };
    speechSynthesis.addEventListener('voiceschanged',onChange);
    setTimeout(function(){
      if(done)return;
      done=true;
      speechSynthesis.removeEventListener('voiceschanged',onChange);
      pickVoice();
      voicesReady=true;
      cb();
    },400);
  }
  ensureVoiceLoaded(function(){});

  function clearHighlight(){
    segments.forEach(function(s){if(s.node)s.node.classList.remove('audio-reading');});
  }
  function remainingWords(){
    var w=0;
    for(var i=idx;i<segments.length;i++)w+=segments[i].words;
    return w;
  }
  function formatTime(sec){
    sec=Math.max(0,Math.round(sec));
    var m=Math.floor(sec/60),s=sec%60;
    return m+':'+(s<10?'0':'')+s;
  }
  // Compte à rebours en temps réel : l'estimation (mots restants / débit)
  // n'est recalculée qu'à chaque changement de phrase — entre deux phrases,
  // un ticker décrémente l'affichage seconde par seconde à partir de la
  // dernière estimation, pour que le temps restant vive sous les yeux du
  // lecteur au lieu de sauter par à-coups.
  var estBase=0,estBaseAt=0,tickTimer=null;
  function displayRemaining(sec){
    if(!floatTime)return;
    floatTime.textContent=formatTime(sec)+' restant'+(sec>=60?'es':'');
  }
  function startTicker(){
    stopTicker();
    tickTimer=setInterval(function(){
      if(!playing||paused)return;
      var left=estBase-(Date.now()-estBaseAt)/1000;
      displayRemaining(Math.max(left,1));
    },1000);
  }
  function stopTicker(){
    if(tickTimer){clearInterval(tickTimer);tickTimer=null;}
  }
  function updateProgress(){
    var local=document.getElementById('audio-bar'),
        wrap=document.getElementById('audio-progress-wrap');
    // Ces éléments locaux n'existent que si on est ENCORE sur la page de
    // l'article en cours de lecture — absents après navigation, sans risque.
    if(local&&segments.length)local.style.width=((idx/segments.length)*100)+'%';
    if(segments.length){
      estBase=remainingWords()/(2.5*rate);
      estBaseAt=Date.now();
      displayRemaining(estBase);
    }
  }
  function speakNext(){
    if(idx>=segments.length){stop();return;}
    var seg=segments[idx];
    clearHighlight();
    if(seg.node)seg.node.classList.add('audio-reading');
    var u=new SpeechSynthesisUtterance(seg.text);
    u.lang='fr-FR';
    if(voice)u.voice=voice;
    u.rate=rate;
    u.onend=function(){
      if(!playing||paused)return;
      idx++;
      updateProgress();
      speakNext();
    };
    u.onerror=function(){
      if(!playing||paused)return;
      idx++;
      speakNext();
    };
    speechSynthesis.speak(u);
  }
  // Icônes SVG (jamais d'emoji : Android/Windows les rendent en glyphes
  // colorés hors charte, impossible à styler en CSS).
  var SVG_PAUSE='<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M5.2 3.2v9.6M10.8 3.2v9.6" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"/></svg>';
  var SVG_PLAY='<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M5.2 3.4v9.2a.5.5 0 0 0 .77.42l7-4.6a.5.5 0 0 0 0-.84l-7-4.6a.5.5 0 0 0-.77.42z" fill="currentColor"/></svg>';
  function setFloatIcon(playIcon){
    if(floatIcon)floatIcon.innerHTML=playIcon?SVG_PAUSE:SVG_PLAY;
  }
  function localEls(){
    return {
      play:document.getElementById('audio-play'),
      icon:document.getElementById('audio-icon'),
      label:document.getElementById('audio-label'),
      stop:document.getElementById('audio-stop'),
      progressWrap:document.getElementById('audio-progress-wrap'),
      settings:document.getElementById('audio-settings'),
    };
  }
  function setLocalPlayingUI(isPlaying){
    var l=localEls();
    if(l.icon)l.icon.textContent=isPlaying?'⏸':'🔊';
    if(l.label)l.label.textContent=isPlaying?'Pause':'Écouter cet article';
    if(l.stop)l.stop.style.display=isPlaying?'inline-flex':'none';
    if(l.progressWrap)l.progressWrap.style.display=isPlaying?'block':'none';
    // Réglage de vitesse masqué tant que la lecture n'a pas démarré : allège
    // le haut de l'article (constat 20/07, Nahil) — il n'a d'utilité qu'une
    // fois la lecture en cours.
    if(l.settings)l.settings.style.display=isPlaying?'flex':'none';
    if(l.play)l.play.setAttribute('aria-pressed',isPlaying?'true':'false');
  }
  function start(){
    playing=true;paused=false;
    setLocalPlayingUI(true);
    if(floatBar)floatBar.style.display='flex';
    setFloatIcon(true);
    updateProgress(); // affiche le temps restant dès l'ouverture du menu, pas après la 1re phrase
    startTicker();
    speakNext();
  }
  function stop(){
    playing=false;paused=false;idx=0;
    stopTicker();
    speechSynthesis.cancel();
    clearHighlight();
    setLocalPlayingUI(false);
    if(floatBar)floatBar.style.display='none';
    updateProgress();
  }
  function togglePlayPause(){
    if(!playing)return;
    if(paused){
      paused=false;
      speechSynthesis.resume();
      setLocalPlayingUI(true);
      setFloatIcon(true);
      updateProgress(); // repart d'une estimation fraîche, la pause a figé le temps
    }else{
      paused=true;
      speechSynthesis.pause();
      var l=localEls();
      if(l.icon)l.icon.textContent='▶';
      if(l.label)l.label.textContent='Reprendre';
      setFloatIcon(false);
    }
  }
  function jumpTo(newIdx){
    if(!playing)return;
    idx=Math.max(0,Math.min(segments.length-1,newIdx));
    speechSynthesis.cancel();
    updateProgress();
    if(!paused)speakNext();
  }

  if(floatPlay)floatPlay.addEventListener('click',togglePlayPause);
  if(floatPrev)floatPrev.addEventListener('click',function(){jumpTo(idx-1);});
  if(floatNext)floatNext.addEventListener('click',function(){jumpTo(idx+1);});
  if(floatClose)floatClose.addEventListener('click',stop);

  window.addEventListener('pagehide',function(){speechSynthesis.cancel();});
  window.addEventListener('beforeunload',function(){speechSynthesis.cancel();});

  // ── Rattachement à la page COURANTE ─────────────────────────────────────
  // Appelé au chargement initial ET après chaque navigation douce : (re)lie
  // le bouton "Écouter cet article" de la page affichée, sans jamais toucher
  // à une lecture déjà en cours tant que l'utilisateur ne reclique pas.
  window.LFAudio={
    attachArticle:function(){
      var playBtn=document.getElementById('audio-play'),
          stopBtn=document.getElementById('audio-stop'),
          speedSel=document.getElementById('audio-speed');
      if(speedSel){
        speedSel.value=String(rate);
        speedSel.addEventListener('change',function(){
          rate=parseFloat(speedSel.value)||1;
          try{localStorage.setItem('lesfaits_audio_rate',String(rate));}catch(e){}
          updateProgress();
        });
      }
      if(!playBtn)return; // page sans lecteur (accueil, catégories…)
      var wrap=document.getElementById('audio-player');
      // Le bouton n'apparaît que si le navigateur sait vraiment synthétiser —
      // évite un bouton mort sur les navigateurs sans TTS (déjà garanti ici
      // puisque tout ce script sort tôt si speechSynthesis est absent).
      if(wrap)wrap.style.display='block';
      playBtn.addEventListener('click',function(){
        if(playing){togglePlayPause();return;}
        // Construit les segments à partir du DOM affiché À L'INSTANT du clic
        // (jamais mis en cache) : résumé + paragraphe suivant chaque <h2>.
        var nodes=[];
        var resumeEl=document.querySelector('.art__resume');
        if(resumeEl)nodes.push(resumeEl);
        document.querySelectorAll('.art__h2').forEach(function(h2){
          for(var p=h2.nextElementSibling;p&&p.tagName==='P';p=p.nextElementSibling)nodes.push(p);
        });
        if(!nodes.length)return;
        var built=[];
        nodes.forEach(function(node){
          var text=node.textContent.trim();
          if(!text)return;
          var sentences=text.match(/[^.!?]+[.!?]+(\s+|$)/g)||[text];
          sentences.forEach(function(s){
            s=s.trim();
            if(s)built.push({text:s,node:node,words:s.split(/\s+/).length});
          });
        });
        if(!built.length)return;
        segments=built;idx=0;
        var titleEl=document.querySelector('.art__title');
        if(floatTitle)floatTitle.textContent=titleEl?titleEl.textContent.trim():'';
        ensureVoiceLoaded(start);
      });
      if(stopBtn)stopBtn.addEventListener('click',stop);
    }
  };
  window.LFAudio.attachArticle();
})();
</script>
<script>
(function(){
  // ── Navigation douce (interne au site) ──────────────────────────────────
  // But : garder le lecteur audio (et le menu flottant) actifs quand on
  // quitte la page de l'article en cours d'écoute — un vrai rechargement de
  // page couperait immédiatement speechSynthesis (contrainte du navigateur,
  // aucun code ne peut l'éviter). On intercepte donc les clics sur les liens
  // internes, on va chercher le HTML de la page suivante en arrière-plan et
  // on ne remplace QUE le contenu de <main> — le pied de page (et donc le
  // moteur audio ci-dessus) n'est jamais recréé, son état persiste.
  function isSoftNavLink(a){
    if(!a||!a.href)return false;
    if(a.origin!==location.origin)return false;
    if(a.hasAttribute('download'))return false;
    if(a.target&&a.target!=='_self')return false;
    var rel=a.getAttribute('rel')||'';
    if(rel.indexOf('external')!==-1)return false;
    if(/\.(xml|json|ico|pdf|jpg|jpeg|png|webp|svg)$/i.test(a.pathname))return false;
    // Ancre vers la même page (ex: #newsletter) : laisser le scroll natif.
    if(a.pathname===location.pathname&&a.hash)return false;
    return true;
  }

  function runScripts(container){
    // innerHTML n'exécute jamais les <script> qu'il insère : on les recrée
    // pour forcer l'exécution (barre de progression, boutons de partage,
    // favoris, etc. — tout ce qui est injecté par générer_article()).
    container.querySelectorAll('script').forEach(function(old){
      if(old.type==='application/ld+json')return; // données seules
      // try/catch par script : une erreur de syntaxe dans UN script de la
      // page cible (elle serait tout aussi cassée en chargement normal) ne
      // doit ni bloquer les scripts suivants ni faire échouer la navigation
      // douce — sans ça, l'exception remonterait au .catch() de navigateTo
      // qui déclencherait un rechargement complet et couperait la lecture.
      try{
        var s=document.createElement('script');
        for(var i=0;i<old.attributes.length;i++)s.setAttribute(old.attributes[i].name,old.attributes[i].value);
        s.textContent=old.textContent;
        old.parentNode.replaceChild(s,old);
      }catch(err){
        if(window.console&&console.warn)console.warn('[soft-nav] script ignoré:',err);
      }
    });
  }

  // Zone page-spécifique = TOUS les nœuds du <body> entre </header> et
  // <footer>, pas seulement <main> : l'accueil a son manifeste ("100 % IA")
  // AVANT <main>, les autres pages ont la newsletter APRÈS </main> — ne
  // remplacer que <main> laissait ces blocs de l'ancienne page collés à la
  // nouvelle (bug repéré le 13/07 : manifeste de l'accueil affiché au-dessus
  // du contenu de l'archive après navigation).
  function pageZone(rootDoc){
    var body=rootDoc.body;
    if(!body)return null;
    var nodes=[],started=false;
    for(var n=body.firstChild;n;n=n.nextSibling){
      if(n.nodeType===1&&n.tagName==='HEADER'){started=true;continue;}
      if(n.nodeType===1&&n.tagName==='FOOTER')break;
      if(started)nodes.push(n);
    }
    var footer=body.querySelector(':scope > footer');
    return (started&&footer)?{nodes:nodes,footer:footer}:null;
  }

  // Jeton de navigation : deux clics rapprochés (ex. newsletter puis logo)
  // déclenchent deux navigateTo() qui se chevauchent. Sans garde, le scroll
  // DIFFÉRÉ du premier clic (jusqu'à 300ms + 2 frames, pour une ancre) peut
  // s'exécuter APRÈS le scrollTo(0,0) immédiat du second clic et l'écraser —
  // bug observé le 15/07 : clic newsletter puis clic logo → on retombait sur
  // la section newsletter au lieu du haut de page. Chaque navigateTo() prend
  // un numéro ; toute application de résultat (DOM, scroll) vérifie qu'elle
  // est toujours la navigation la plus récente avant d'agir.
  var navSeq=0;
  function navigateTo(url,isPop){
    var myNav=++navSeq;
    var cur=pageZone(document);
    if(!cur){location.href=url;return;}
    fetch(url).then(function(r){
      if(!r.ok)throw new Error('HTTP '+r.status);
      return r.text();
    }).then(function(html){
      if(myNav!==navSeq)return; // une navigation plus récente a démarré entre-temps
      var doc=new DOMParser().parseFromString(html,'text/html');
      var next=pageZone(doc);
      if(!next){location.href=url;return;} // page hors gabarit (404, confirmation…) : navigation classique
      document.title=doc.title;
      cur.nodes.forEach(function(n){n.parentNode&&n.parentNode.removeChild(n);});
      var inserted=[];
      next.nodes.forEach(function(n){
        var imported=document.importNode(n,true);
        cur.footer.parentNode.insertBefore(imported,cur.footer);
        inserted.push(imported);
      });
      if(!isPop)history.pushState({},'',url);
      // Respecter l'ancre de destination (ex: /a-propos.html#reseaux) :
      // scroller vers l'élément cible plutôt qu'en haut de page. Différé
      // d'une frame : scroller pendant que le navigateur calcule encore la
      // mise en page des nœuds fraîchement insérés donne une position fausse.
      var hash='';
      try{hash=new URL(url,location.origin).hash;}catch(err){}
      if(hash){
        // Ancre : ne pas remonter en haut (évite le flash top→bas sur mobile)
        // Deux rAF + délai pour laisser le layout se stabiliser après insertion.
        requestAnimationFrame(function(){
          requestAnimationFrame(function(){
            setTimeout(function(){
              if(myNav!==navSeq)return; // navigation suivante déjà en cours : ne pas écraser son scroll
              var target=document.querySelector(hash);
              if(target)target.scrollIntoView({behavior:'smooth',block:'start'});
            },300);
          });
        });
      } else {
        window.scrollTo(0,0);
      }
      inserted.forEach(function(n){
        if(n.nodeType!==1)return;
        if(n.tagName==='SCRIPT'){
          // Script directement enfant de <body> dans la zone : le recréer
          var s=document.createElement('script');
          for(var i=0;i<n.attributes.length;i++)s.setAttribute(n.attributes[i].name,n.attributes[i].value);
          s.textContent=n.textContent;
          try{n.parentNode.replaceChild(s,n);}catch(err){}
          return;
        }
        runScripts(n);
      });
      if(window.LFAudio)window.LFAudio.attachArticle();
    }).catch(function(){location.href=url;}); // repli : navigation classique si le fetch échoue
  }

  document.addEventListener('click',function(e){
    if(e.defaultPrevented||e.button!==0||e.ctrlKey||e.metaKey||e.shiftKey||e.altKey)return;
    var a=e.target.closest('a[href]');
    if(!isSoftNavLink(a))return;
    e.preventDefault();
    navigateTo(a.href,false);
  });
  window.addEventListener('popstate',function(){navigateTo(location.href,true);});
})();
</script>
<!-- LF_AUDIO_GLOBAL_END -->
"""

# Favicon + manifest — doivent être présents dans TOUS les templates de page
FAVICON_LINKS = (
    '<link rel="icon" type="image/svg+xml" href="/favicon.svg"/>\n'
    '  <link rel="icon" type="image/png" sizes="32x32" href="/favicon-32x32.png"/>\n'
    '  <link rel="icon" type="image/png" sizes="16x16" href="/favicon-16x16.png"/>\n'
    '  <link rel="apple-touch-icon" sizes="180x180" href="/apple-touch-icon.png"/>\n'
    '  <link rel="shortcut icon" href="/favicon.ico"/>\n'
    '  <link rel="manifest" href="/manifest.json"/>'
)

# CSP — GitHub Pages ne permet pas d'en-têtes HTTP custom, donc balise meta.
# 'unsafe-inline' requis (dark-mode toggle, burger menu, styles inline dans
# les gabarits) mais bloque toute source de script/style externe non listée.
CSP_META = (
    '<meta http-equiv="Content-Security-Policy" content="default-src \'self\'; '
    'script-src \'self\' \'unsafe-inline\' https://cloud.umami.is; '
    'style-src \'self\' \'unsafe-inline\'; '
    'img-src \'self\' data: https:; '
    'connect-src \'self\' https://cloud.umami.is https://gateway.umami.is https://api.web3forms.com https://e6ad0381.sibforms.com; '
    'base-uri \'self\'; '
    'form-action \'self\'; '
    'frame-ancestors \'none\';"/>'
)

# Formulaire HÉBERGÉ Brevo (sibforms) : endpoint public par conception, AUCUNE
# clé API côté client (l'ancienne injection de BREVO_CONTACTS_KEY dans le HTML
# exposait une clé à droits complets — fuite corrigée en juillet 2026).
# Le double opt-in et la liste cible sont configurés dans Brevo, côté serveur.
SIBFORMS_URL = "https://e6ad0381.sibforms.com/serve/MUIFAErfidn3h7DoaZcjIRh-48s1GoiE0vZOe_KG-skCwDznnQ2831i0IkHsSaXfUJ15hBl1CH3ElJVKdGDdXdxHpt6v7iX-hAlyWb0i0M7mtq6UhgJ9JJyCUhNwckwfxW8EUJkF_hkjb4qX8YSntlFraZFiCcgQhZ3PXsPvAcSa9oEyPOgeL1EtAB4akgMS-hz76NcGAUSqOt3L1w=="

# Bloc newsletter injecté dans index.html (avant le footer)
def _build_newsletter_section() -> str:
    return f"""
<section class="nl-compact" id="newsletter" aria-label="S'abonner à la newsletter">
  <div class="nl-compact__inner">
    <div class="nl-compact__head">
      <span class="nl-compact__label">NEWSLETTER</span>
      <span class="nl-compact__title">Le résumé du jour dans votre boîte mail</span>
    </div>
    <form id="nl-form" novalidate>
      <div class="nl-compact__freq" role="group" aria-label="Fréquence de réception">
        <label class="nl-compact__freq-opt"><input type="radio" name="FREQ" value="morning"/> Matin (~7h)</label>
        <label class="nl-compact__freq-opt"><input type="radio" name="FREQ" value="evening"/> Soir (~18h)</label>
        <label class="nl-compact__freq-opt"><input type="radio" name="FREQ" value="both" checked/> Les deux</label>
      </div>
      <div class="nl-compact__row">
        <input type="email" id="nl-email" name="EMAIL" class="nl-compact__input" placeholder="vous@exemple.fr" required autocomplete="email" aria-required="true"/>
        <button type="submit" class="nl-compact__btn" id="nl-btn">S'abonner →</button>
      </div>
      <div class="nl-compact__cats" role="group" aria-label="Rubriques">
        <label class="nl-compact__cat nl-cat--societe"><input type="checkbox" name="CAT_SOCIETE" value="1"/><span class="nl-cat__dot" aria-hidden="true"></span>Société</label>
        <label class="nl-compact__cat nl-cat--science"><input type="checkbox" name="CAT_SCIENCE" value="1"/><span class="nl-cat__dot" aria-hidden="true"></span>Science</label>
        <label class="nl-compact__cat nl-cat--economie"><input type="checkbox" name="CAT_ECONOMIE" value="1"/><span class="nl-cat__dot" aria-hidden="true"></span>Économie</label>
        <label class="nl-compact__cat nl-cat--tech"><input type="checkbox" name="CAT_TECH" value="1"/><span class="nl-cat__dot" aria-hidden="true"></span>Tech</label>
        <label class="nl-compact__cat nl-cat--sante"><input type="checkbox" name="CAT_SANTE" value="1"/><span class="nl-cat__dot" aria-hidden="true"></span>Santé</label>
        <label class="nl-compact__cat nl-cat--environnement"><input type="checkbox" name="CAT_ENVIRONNEMENT" value="1"/><span class="nl-cat__dot" aria-hidden="true"></span>Environnement</label>
      </div>
      <p class="nl-compact__hint">Aucune sélection = toutes les rubriques.</p>
      <label class="nl-compact__consent">
        <input type="checkbox" id="nl-consent" required aria-required="true"/>
        <span>J'accepte de recevoir la newsletter et la <a href="confidentialite.html">politique de confidentialité</a>.</span>
      </label>
      <p class="nl-compact__msg" id="nl-msg" role="alert" aria-live="polite"></p>
    </form>
  </div>
</section>
<script>
(function(){{
  var SIB_URL="{SIBFORMS_URL}";
  var form=document.getElementById("nl-form"),msgEl=document.getElementById("nl-msg"),btn=document.getElementById("nl-btn");
  if(!form)return;
  form.addEventListener("submit",function(e){{
    e.preventDefault();
    msgEl.className="nl-compact__msg";msgEl.textContent="";
    var email=(document.getElementById("nl-email").value||"").trim();
    var consent=document.getElementById("nl-consent").checked;
    if(!email||!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)){{msgEl.textContent="Veuillez saisir une adresse email valide.";msgEl.className="nl-compact__msg nl-compact__msg--err";return;}}
    if(!consent){{msgEl.textContent="Veuillez accepter les conditions.";msgEl.className="nl-compact__msg nl-compact__msg--err";return;}}
    var data=new FormData();
    data.append("EMAIL",email);
    data.append("LESFAITS_VERIFICATION","1");
    ["CAT_SOCIETE","CAT_SCIENCE","CAT_ECONOMIE","CAT_TECH","CAT_SANTE","CAT_ENVIRONNEMENT"].forEach(function(k){{
      var cb=form.querySelector('input[name="'+k+'"]');
      if(cb&&cb.checked)data.append(k,"1");
    }});
    var freqEl=form.querySelector('input[name="FREQ"]:checked');
    data.append("FREQ",freqEl?freqEl.value:"both");
    data.append("email_address_check","");
    data.append("locale","fr");
    btn.disabled=true;btn.textContent="Envoi…";
    fetch(SIB_URL,{{method:"POST",mode:"no-cors",body:data}})
    .then(function(){{
      msgEl.textContent="Un email de confirmation vient de vous être envoyé — cliquez sur le lien pour valider votre inscription (vérifiez vos spams).";
      msgEl.className="nl-compact__msg nl-compact__msg--ok";form.reset();
    }})
    .catch(function(){{msgEl.textContent="Erreur réseau. Réessayez dans un instant.";msgEl.className="nl-compact__msg nl-compact__msg--err";}})
    .finally(function(){{btn.disabled=false;btn.textContent="S'abonner →";}});
  }});
}})();
</script>"""




BRAND_ICON = (
    '<svg class="brand__icon" width="26" height="26" viewBox="0 0 200 200" '
    'aria-hidden="true" focusable="false">'
    '<rect width="200" height="200" rx="28" fill="#141416"/>'
    '<circle cx="100" cy="100" r="72" fill="none" stroke="#6C85BD" stroke-width="4"/>'
    '<circle cx="28" cy="100" r="7" fill="#6C85BD"/>'
    '<circle cx="172" cy="100" r="7" fill="#6C85BD"/>'
    '<text x="84" y="132" font-family="Georgia,\'Times New Roman\',serif" font-size="92" '
    'font-weight="700" fill="#F1EFE8" text-anchor="middle">l</text>'
    '<text x="128" y="132" font-family="Georgia,\'Times New Roman\',serif" font-size="92" '
    'font-weight="700" fill="#6C85BD" text-anchor="middle">f</text>'
    '</svg>'
)

# Script complet injecté avant </body> (bouton + toggle)
_DARK_MODE_JS = """<script>
(function(){
  var btn=document.getElementById('dark-toggle');
  var dark=document.documentElement.getAttribute('data-theme')==='dark';
  if(btn){btn.textContent=dark?'☀️':'🌙';btn.setAttribute('aria-label',dark?'Passer en mode clair':'Passer en mode sombre');}
  if(btn) btn.addEventListener('click',function(){
    var d=document.documentElement.getAttribute('data-theme')==='dark';
    document.documentElement.setAttribute('data-theme',d?'light':'dark');
    localStorage.setItem('theme',d?'light':'dark');
    btn.textContent=d?'🌙':'☀️';btn.setAttribute('aria-label',d?'Passer en mode sombre':'Passer en mode clair');
  });
})();
</script>"""

def _build_footer(year: int = None) -> str:
    y = year or datetime.now().year
    return f"""<footer class="footer" role="contentinfo" aria-label="Pied de page">
  <div class="footer__inner">
    <div class="footer__brand">
      <div class="brand__logotype"><span class="fact">les</span><span class="uel">faits</span></div>
      <p>Journal numérique français rédigé par IA. Sans publicité. Sans actionnaires.</p>
      <p style="font-size:10px;color:var(--muted);margin-top:8px">Aucune publicité · Aucun actionnaire · Aucun cookie de tracking</p>
    </div>
    <div class="footer__col"><h4>RUBRIQUES</h4>
      <a href="/categories/societe.html">Société</a>
      <a href="/categories/science.html">Science</a>
      <a href="/categories/economie.html">Économie</a>
      <a href="/categories/tech.html">Tech</a>
      <a href="/categories/sante.html">Santé</a>
      <a href="/categories/environnement.html">Environnement</a>
    </div>
    <div class="footer__col"><h4>JOURNAL</h4>
      <a href="/methode.html">Comment on travaille</a>
      <a href="/a-propos.html">À propos &amp; réseaux</a>
      <a href="/corrections.html">Corrections publiques</a>
      <a href="/breves.html">Brèves</a>
      <a href="/archive.html">Tous les articles</a>
      <a href="feed.xml" class="footer__rss">Flux RSS</a>
      <a href="/#newsletter">Newsletter</a>
    </div>
    <div class="footer__col"><h4>LÉGAL</h4>
      <a href="/mentions-legales.html">Mentions légales</a>
      <a href="/confidentialite.html">Confidentialité</a>
      <a href="/cgu.html">CGU</a>
    </div>
    <div class="footer__col"><h4>CONTACT</h4>
      <a href="/contact.html">Nous écrire</a>
      <a href="contact.html#erreur">Signaler une erreur</a>
    </div>
  </div>
  <div class="footer__bottom">
    <span>© {y} Les Faits · <a href="https://creativecommons.org/licenses/by-nc-nd/4.0/deed.fr" rel="noopener noreferrer external" target="_blank" style="color:inherit">CC BY-NC-ND 4.0</a></span>
    <span>Protocole éditorial v1.1</span>
  </div>
</footer>""" + AUDIO_GLOBAL_HTML

def _sanitize_image_keyword(kw: str, fallback: str = "") -> str:
    """Keyword propre pour recherche image : sans accents, sans virgules, max 5 mots."""
    import unicodedata
    kw = unicodedata.normalize("NFD", kw)
    kw = "".join(c for c in kw if unicodedata.category(c) != "Mn")
    kw = kw.replace(",", " ").replace(";", " ")
    kw = re.sub(r"\s+", " ", kw).strip()
    words = kw.split()[:5]
    result = " ".join(words)
    return result if len(result) > 3 else (fallback or "france news")


def _paris_iso_now() -> str:
    """Horodatage ISO 8601 de la GÉNÉRATION réelle de l'article (Paris), avec
    le vrai offset (+01:00 CET / +02:00 CEST). Aligné sur date_pub depuis le
    22/07 (demande de Nahil) : c'est l'heure technique réelle qui fait foi,
    plus le créneau arrondi 07h00/18h00."""
    now = datetime.now(ZoneInfo("Europe/Paris"))
    iso = now.strftime("%Y-%m-%dT%H:%M:%S%z")
    return f"{iso[:-2]}:{iso[-2:]}"


def build_article_html(art: dict, date_pub: str) -> str:
    resume_txt = " ".join(art["resume"]) if isinstance(art.get("resume"), list) else art.get("resume", "")
    slug      = art.get("slug", "")
    safe_slug = _slug_ascii(slug)
    cat       = art.get("categorie", "")

    # Normalisation typographique française sur tous les champs texte
    art["titre"]              = _typo_fr(art.get("titre", ""))
    resume_txt                = _typo_fr(resume_txt)
    art["corps"]["faits"]     = _typo_fr(art["corps"].get("faits", ""))
    art["corps"]["contexte"]  = _typo_fr(art["corps"].get("contexte", ""))
    art["corps"]["nuances"]   = _typo_fr(art["corps"].get("nuances", ""))

    # Description SEO : coupe à la dernière phrase complète ≤ 155 chars
    def _seo_desc(text: str, limit: int = 155) -> str:
        if len(text) <= limit:
            return text
        chunk = text[:limit]
        # Couper à la dernière fin de phrase
        for sep in (". ", "! ", "? "):
            idx = chunk.rfind(sep)
            if idx > 60:
                return chunk[:idx + 1]
        # Fallback : couper au dernier espace
        idx = chunk.rfind(" ")
        return (chunk[:idx] + "…") if idx > 60 else chunk[:limit]
    desc_seo = _seo_desc(resume_txt)

    # Image hero (le crédit s'affiche sous la photo : src/v4.css, .article__hero::after)
    local_img_path = f"assets/images/{safe_slug}.jpg"
    img_source_type, img_credit = "pillow", "Les Faits"
    if not os.path.exists(local_img_path):
        kw = _sanitize_image_keyword(art.get("image_keyword", ""), fallback=safe_slug)
        img_source_type, img_credit = _download_hero(
            kw, slug, local_img_path,
            sources=art.get("sources", []),
            title=art.get("titre", ""),
            summary=" ".join(art.get("resume", [])) if isinstance(art.get("resume"), list) else art.get("resume", ""),
            category=cat,
        )
    img_credit = _esc(re.sub(r"\s+", " ", img_credit).replace("--", "-").strip())
    hero_src = local_img_path if os.path.exists(local_img_path) else ""
    hero_img = (
        f'<!-- Image source: {img_credit} | Type: {img_source_type} -->\n'
        f'<figure class="article__hero" data-img-source="{img_source_type}" data-img-credit="{img_credit}" style="margin-bottom:28px">'
        f'<picture><source type="image/webp" srcset="{hero_src[:-4]}.webp"/>'
        f'<img class="art__hero" src="{hero_src}" alt="Illustration : {_esc(art["titre"])}" loading="eager" fetchpriority="high" style="aspect-ratio:16/9;object-fit:cover"/></picture>'
        f'</figure>'
    ) if hero_src else ""

    # Sources
    def _source_link(s):
        url = s.get("url") or ""
        parsed = urlparse(url) if url else None
        path = parsed.path.rstrip("/") if parsed else ""
        # Défense en profondeur : les URLs viennent de flux RSS et de moteurs
        # de recherche tiers — seuls http(s) sont insérés en href.
        if url and parsed.scheme in ("http", "https") and len(path) > 3:
            return f' · <a href="{_esc(url)}" target="_blank" rel="noopener noreferrer external" aria-label="{_esc(s.get("institution","Source"))} (ouvre dans un nouvel onglet)">Lire la source →</a>'
        return ""

    verified_sources = [s for s in art.get("sources", []) if s.get("url")
                        and urlparse(s["url"]).scheme in ("http", "https")
                        and len(urlparse(s["url"]).path.rstrip("/")) > 3]
    def _source_date(s):
        # Masquer le champ date quand il est absent (évite d'afficher "None")
        d = s.get("date")
        return f' · {_esc(str(d))}' if d and str(d).strip().lower() not in ("none", "null", "") else ""

    def _source_li(s, n):
        # Le correcteur LLM peut renvoyer un objet source incomplet — un champ
        # manquant ne doit jamais faire planter le rendu (le crash arrivait
        # après génération + vérification + image : tout le quota perdu).
        institution = s.get("institution") or _media_name_from_url(s.get("url", ""), "") or "Source"
        titre = s.get("titre") or ""
        titre_html = f' · <em>{_esc(titre)}</em>' if titre else ""
        # id="source-N" : cible des liens de citation [n] insérés dans le
        # corps par `_rendre_citations` — N = position dans le tableau
        # 'sources' TEL QUE RENVOYÉ PAR LE MODÈLE, pas dans verified_sources
        # (une source sans URL valide est filtrée du rendu mais garde sa
        # position dans le texte : ne jamais renuméroter ici).
        return f'<li id="source-{n}"><cite>{_esc(institution)}</cite>{titre_html}{_source_date(s)}{_source_link(s)}</li>'

    # Position RÉELLE de chaque source dans le tableau d'origine (art["sources"]),
    # pas son rang parmi les seules sources vérifiées : le modèle cite [n] par
    # rapport au tableau complet, filtrer avant de numéroter décalerait tous
    # les liens de citation après la première source sans URL.
    toutes_sources = art.get("sources") or []
    _pos_reelle = {id(s): i + 1 for i, s in enumerate(toutes_sources)}

    if verified_sources:
        sources_li = "\n".join(_source_li(s, _pos_reelle.get(id(s), i + 1))
                               for i, s in enumerate(verified_sources))
        sources_html = f'<section class="sources" aria-label="Sources"><h3>SOURCES</h3><ol>{sources_li}</ol></section>'
    else:
        sources_html = '<section class="sources sources--unverified" aria-label="Sources"><p style="color:#999;font-style:italic;font-size:.85rem;margin:0">Sources citées dans le texte — URLs non vérifiées directement.</p></section>'

    nb_src = len(verified_sources)

    # Temps de lecture — même base que le plancher éditorial et le rapport
    # "Terminé — N mots" (chapeau + corps, voir _mots_totaux) : ce calcul
    # dupliquait auparavant son propre compte (corps seul), d'où le badge
    # public affichant 320 mots quand nb_mots (déjà corrigé) valait 420.
    word_count = _mots_totaux(art)
    reading_time = max(1, round(word_count / 200))

    # Citations numérotées (05/08) : convertit les [n] laissés dans le texte
    # en liens cliquables vers <li id="source-n"> dans le bloc SOURCES rendu
    # plus haut. Appliqué APRÈS _esc() : [ ] et les chiffres ne sont jamais
    # échappés par html.escape, la recherche est donc sûre sur du HTML déjà
    # nettoyé. Un [n] hors plage (ne devrait plus arriver, voir
    # `citations_hors_liste` / `strip_citations_invalides`) reste affiché en
    # texte brut plutôt que de créer un lien mort.
    def _rendre_citations(texte_echappe: str) -> str:
        nb = len(toutes_sources)
        return _CITATION_RE.sub(
            lambda m: (f'<sup><a href="#source-{m.group(1)}" class="cite" '
                       f'aria-label="Source {m.group(1)}">{m.group(1)}</a></sup>'
                       if 1 <= int(m.group(1)) <= nb else m.group(0)),
            texte_echappe,
        )

    faits    = _rendre_citations(_esc(art["corps"]["faits"])).replace("\n", "</p><p>")
    contexte = _rendre_citations(_esc(art["corps"].get("contexte") or "")).replace("\n", "</p><p>")
    nuances  = _rendre_citations(_esc(art["corps"].get("nuances") or "")).replace("\n", "</p><p>")

    # Une BRÈVE n'a ni « Contexte » ni « Débats et nuances » — on ne rend pas
    # des titres de section vides. Le format est affiché explicitement au
    # lecteur : il doit savoir qu'il lit le fait du jour et rien d'autre, pas
    # se demander si l'article a été tronqué.
    est_breve = (art.get("format") == "breve") or not (contexte.strip() or nuances.strip())
    # Intertitres ÉDITORIAUX (05/08) : le modèle renvoie titre_faits/
    # titre_contexte/titre_nuances, propres au sujet, à la place des noms de
    # fonction fixes ("Les faits", "Contexte", "Débats et nuances") — repli
    # sur ces derniers si le champ est absent (articles antérieurs au 05/08,
    # brèves qui n'en produisent pas, ou omission du modèle : ne jamais
    # planter le rendu pour un champ éditorial manquant).
    titre_faits    = _esc(art.get("titre_faits") or "").strip()    or "Les faits"
    titre_contexte = _esc(art.get("titre_contexte") or "").strip() or "Contexte"
    titre_nuances  = _esc(art.get("titre_nuances") or "").strip()  or "Débats et nuances"
    sections_html = f'<h2 class="art__h2" data-section="faits">{titre_faits}</h2><p>{faits}</p>'
    if contexte.strip():
        sections_html += f'\n  <h2 class="art__h2" data-section="contexte">{titre_contexte}</h2><p>{contexte}</p>'
    if nuances.strip():
        sections_html += f'\n  <h2 class="art__h2" data-section="nuances">{titre_nuances}</h2><p>{nuances}</p>'
    format_badge = (
        '<span class="meta__sep" aria-hidden="true">·</span>'
        '<span class="art__format" title="Format court : le fait du jour, établi et sourcé, '
        'sans mise en perspective ni analyse">Brève</span>'
    ) if est_breve else ""

    # Articles liés — 1 par catégorie différente de l'article courant
    # ── Bloc de bas d'article : EN BREF, à défaut À LIRE AUSSI (03/08) ──────
    # Les brèves remplacent les articles liés : elles se lisent en trente
    # secondes, ce qui en fait un bien meilleur « et sinon, quoi d'autre » en
    # fin de lecture qu'un second article de 500 mots. C'est aussi ce qui leur
    # donne une distribution — sans ça une brève n'existe que sur l'accueil,
    # le temps d'être poussée hors de la une par la suivante.
    # REPLI OBLIGATOIRE : tant que le corpus compte moins de 3 brèves (4 au
    # 03/08), on retombe sur les articles liés. Un bloc à moitié vide serait
    # pire que l'ancien.
    related_html = ""
    try:
        _breves = _breves_recentes(exclure_slug=slug, n=3)
        if len(_breves) >= 3:
            _cards = "\n".join(
                f'<a class="art__related-card art__related-card--breve" href="articles/{b["slug"]}.html">'
                f'<span class="cat cat--{b["categorie"]}">{_cat_up(b["categorie"])}</span>'
                f'<div class="title-sm">{_esc(b["titre"])}</div>'
                f'<div style="font-size:10px;color:var(--muted);margin-top:6px">'
                f'{_esc(b.get("date", "").split(",")[0])} · {b.get("nb_sources", 0)} sources</div>'
                f'</a>'
                for b in _breves
            )
            related_html = (
                '<div class="art__related">'
                '<div class="art__related-title">EN BREF'
                '<a href="breves.html" class="art__related-more">Toutes les brèves →</a>'
                '</div>'
                f'<div class="art__related-grid">{_cards}</div></div>'
            )
        all_arts = [] if related_html else load_index()
        other = [a for a in all_arts if a.get("categorie") != cat and a["slug"] != slug]
        seen_cats: set = set()
        related: list = []
        for a in other:
            if a["categorie"] not in seen_cats:
                related.append(a)
                seen_cats.add(a["categorie"])
            if len(related) == 3:
                break
        if all_arts and len(related) < 3:
            same = [a for a in all_arts if a.get("categorie") == cat and a["slug"] != slug]
            related += same[:3 - len(related)]
        if related:
            cards = "\n".join(
                f'<a class="art__related-card" href="articles/{a["slug"]}.html">'
                f'<img src="assets/images/{_slug_ascii(a["slug"])}-480.webp" alt="{a["titre"]}" width="400" height="110" style="width:calc(100% + 32px);margin:-14px -16px 12px;height:110px;object-fit:cover;display:block;border-radius:var(--radius) var(--radius) 0 0">'
                f'<span class="cat cat--{a["categorie"]}">{_cat_up(a["categorie"])}</span>'
                f'<div class="title-sm">{a["titre"]}</div>'
                f'<div style="font-size:10px;color:var(--muted);margin-top:6px">{a["date"]}</div>'
                f'</a>'
                for a in related
            )
            related_html = f'<div class="art__related"><div class="art__related-title">À LIRE AUSSI</div><div class="art__related-grid">{cards}</div></div>'
    except Exception:
        pass

    # Share buttons JS
    art_url = f"{BASE_URL}/articles/{slug}.html"
    art_titre_js = _esc_js(art['titre'])
    share_js = f"""<script>
function shareArticle(){{
  if(navigator.share){{
    navigator.share({{title:'{art_titre_js}',url:'{art_url}'}}).catch(function(){{}});
  }}
}}
function copyLink(){{
  navigator.clipboard.writeText('{art_url}').then(function(){{
    var btn=document.getElementById('copy-btn');
    btn.textContent='✓ Copié !';setTimeout(function(){{btn.textContent='Copier le lien';}},2000);
  }});
}}
// Barre de progression lecture
(function(){{
  var bar=document.getElementById('read-progress');
  if(!bar)return;
  window.addEventListener('scroll',function(){{
    var h=document.documentElement,b=document.body;
    var st=h.scrollTop||b.scrollTop;
    var sh=(h.scrollHeight||b.scrollHeight)-h.clientHeight;
    bar.style.width=sh>0?(st/sh*100)+'%':'0%';
  }},{{passive:true}});
}})();
// Favoris
(function(){{
  var btn=document.getElementById('fav-btn');
  if(!btn)return;
  var favs=JSON.parse(localStorage.getItem('lesfaits_favs')||'[]');
  var slug='{slug}';
  if(favs.indexOf(slug)>-1){{btn.classList.add('active');btn.setAttribute('aria-pressed','true');btn.textContent='Favori';}}
  btn.addEventListener('click',function(){{
    var f=JSON.parse(localStorage.getItem('lesfaits_favs')||'[]');
    var idx=f.indexOf(slug);
    if(idx>-1){{f.splice(idx,1);btn.classList.remove('active');btn.setAttribute('aria-pressed','false');btn.textContent='Favoris';}}
    else{{f.push(slug);btn.classList.add('active');btn.setAttribute('aria-pressed','true');btn.textContent='Favori';}}
    localStorage.setItem('lesfaits_favs',JSON.stringify(f));
  }});
}})();
</script>"""

    share_html = f"""<div class="art__share">
  <span class="art__share-label">Partager</span>
  <button class="share-btn share-btn--native" onclick="shareArticle()" style="display:{'none' if True else 'none'}" id="native-share">↗ Partager</button>
  <a class="share-btn" href="https://twitter.com/intent/tweet?url={art_url}&amp;text={urllib.parse.quote(art['titre'])}" target="_blank" rel="noopener noreferrer external">𝕏 Twitter</a>
  <a class="share-btn" href="https://www.linkedin.com/sharing/share-offsite/?url={art_url}" target="_blank" rel="noopener noreferrer external">in LinkedIn</a>
  <a class="share-btn" href="https://api.whatsapp.com/send?text={urllib.parse.quote(art['titre'])}%20{art_url}" target="_blank" rel="noopener noreferrer external">WhatsApp</a>
  <button class="share-btn" onclick="copyLink()" id="copy-btn">Copier le lien</button>
  <button class="fav-btn" id="fav-btn" aria-pressed="false">Favoris</button>
</div>
<script>if(navigator.share)document.getElementById('native-share').style.display='inline-flex';</script>"""

    # Fusionné avec le badge IA en une seule ligne légère (constat 20/07,
    # Nahil : trop d'éléments empilés en haut d'article) — au lieu de 2 blocs
    # séparés (badge IA + rangée de coches), une seule ligne de texte.
    verify_html = (
        f'<span class="meta__sep" aria-hidden="true">·</span>'
        f'<span class="art__verify-item">✓ {nb_src} source{"s" if nb_src > 1 else ""} vérifiée{"s" if nb_src > 1 else ""}</span>'
        # « ✓ Sources concordantes » RETIRÉ le 31/07 (revue éditoriale
        # externe) : la mention s'affichait dès qu'il y avait au moins une
        # source, sans qu'aucune concordance n'ait jamais été mesurée. Or
        # neuf médias qui relaient le même rapport d'ONG ne sont pas neuf
        # confirmations indépendantes — c'était une affirmation invérifiée
        # affichée comme un contrôle passé. Ne pas la réintroduire sans un
        # test réel d'indépendance des sources.
    ) if nb_src > 0 else ""

    # ── Transparence : pourquoi CET article a été publié ─────────────────────
    # Section de bas de page (pas un compteur qualifié dans les méta) : le
    # protocole de vérification devient l'argument de marque, expliqué en
    # clair plutôt que résumé en badges techniques.
    _bilan = bilan_qualite_sources(verified_sources)
    _statut = art.get("statut_verification", "")
    _statut_txt = {
        "conforme_du_premier_coup": "Le fact-check automatisé n'a relevé aucune anomalie : article publié tel que généré.",
        "corrige_automatiquement":  "Le fact-check automatisé a détecté des écarts, l'article a été corrigé automatiquement puis revalidé avant publication.",
    }.get(_statut, "Vérification antérieure au protocole détaillé ci-dessous.")
    _src_txt_parts = []
    if _bilan["primaire"]:
        _src_txt_parts.append(f'{_bilan["primaire"]} source{"s" if _bilan["primaire"] > 1 else ""} primaire{"s" if _bilan["primaire"] > 1 else ""} (institution, gouvernement, revue scientifique)')
    if _bilan["secondaire"]:
        _src_txt_parts.append(f'{_bilan["secondaire"]} média{"s" if _bilan["secondaire"] > 1 else ""} de référence')
    if _bilan["tertiaire"]:
        _src_txt_parts.append(f'{_bilan["tertiaire"]} source{"s" if _bilan["tertiaire"] > 1 else ""} de contexte')
    _src_txt = ", ".join(_src_txt_parts) if _src_txt_parts else "les sources listées ci-dessus"
    pourquoi_html = f"""<div class="art__pourquoi">
  <h3>Pourquoi cet article a été publié</h3>
  <ul>
    <li><strong>Sources :</strong> {nb_src} source{"s" if nb_src > 1 else ""} distincte{"s" if nb_src > 1 else ""} — {_src_txt}. Notre règle : au moins une source primaire ou deux sources secondaires indépendantes, sinon l'article n'est pas publié.</li>
    <li><strong>Garde-fous éditoriaux :</strong> détection automatique des répétitions, des attributions non sourcées et des tournures génériques avant publication.</li>
    <li><strong>Fact-check :</strong> {_statut_txt}</li>
    <li><strong>Rédaction :</strong> texte entièrement généré par IA (modèle {_esc(_nom_modele_public(GROQ_MODEL))}), jamais de relecture humaine avant mise en ligne — voir <a href="/methode.html">notre méthode</a> pour le détail complet du protocole.</li>
  </ul>
</div>"""

    return f"""<!DOCTYPE html>
<html lang="fr" data-theme="">
<head>
  <meta charset="UTF-8"/>
  {CSP_META}
  <meta name="viewport" content="width=device-width, initial-scale=1.0"/>
  <meta name="description" content="{_esc(desc_seo)}"/>
  <meta name="robots" content="index, follow, max-snippet:-1, max-image-preview:large, max-video-preview:-1"/>
  <meta name="author" content="Les Faits — IA éditoriale"/>
  <meta property="og:title" content="{_esc(art['titre'])} — Les Faits"/>
  <meta property="og:description" content="{_esc(desc_seo)}"/>
  <meta property="og:type" content="article"/>
  <meta property="og:url" content="{art_url}"/>
  {f'<meta property="og:image" content="{BASE_URL}/{hero_src}"/><meta property="og:image:width" content="1200"/><meta property="og:image:height" content="630"/><meta property="og:image:type" content="image/jpeg"/>' if hero_src else ''}
  <meta property="article:section" content="{cat}"/>
  <link rel="canonical" href="{art_url}"/>
  <meta name="twitter:card" content="summary_large_image"/>
  <meta name="twitter:title" content="{_esc(art['titre'])} — Les Faits"/>
  <meta name="twitter:description" content="{_esc(desc_seo)}"/>
  <meta name="twitter:image" content="{f'{BASE_URL}/{hero_src}' if hero_src else f'{BASE_URL}/assets/images/og-default.jpg'}"/>
  <link rel="alternate" type="application/rss+xml" title="Les Faits — RSS" href="/feed.xml"/>
  <link rel="icon" type="image/svg+xml" href="/favicon.svg"/>
  <link rel="icon" type="image/png" sizes="32x32" href="/favicon-32x32.png"/>
  <link rel="icon" type="image/png" sizes="16x16" href="/favicon-16x16.png"/>
  <link rel="apple-touch-icon" sizes="180x180" href="/apple-touch-icon.png"/>
  <link rel="shortcut icon" href="/favicon.ico"/>
  <link rel="manifest" href="/manifest.json"/>
  <title>{_esc(art['titre'])} — Les Faits</title>
  <script type="application/ld+json">{{"@context":"https://schema.org","@type":"NewsArticle","headline":"{_esc_json(art['titre'])}","description":"{_esc_json(desc_seo)}","datePublished":"{_paris_iso_now()}","dateModified":"{_paris_iso_now()}","articleSection":"{cat}","inLanguage":"fr","isAccessibleForFree":true,"image":{{"@type":"ImageObject","url":"{BASE_URL}/{hero_src}","width":1200,"height":630}},"author":{{"@type":"Organization","name":"Les Faits"}},"publisher":{{"@type":"Organization","name":"Les Faits","@id":"{BASE_URL}/#org","logo":{{"@type":"ImageObject","url":"{BASE_URL}/assets/images/og-default.jpg"}}}},"mainEntityOfPage":{{"@type":"WebPage","@id":"{art_url}"}}}}</script>
  <script type="application/ld+json">{{"@context":"https://schema.org","@type":"BreadcrumbList","itemListElement":[{{"@type":"ListItem","position":1,"name":"Accueil","item":"{BASE_URL}/"}},{{"@type":"ListItem","position":2,"name":"{CAT_LABELS.get(cat, cat)}","item":"{BASE_URL}/categories/{cat}.html"}},{{"@type":"ListItem","position":3,"name":"{_esc_json(art['titre'])}"}}]}}</script>
  <base href="/"/>
  <link rel="stylesheet" href="/src/style.css?v=8"/>
  {_DARK_INIT_HEAD}
</head>
<body>
{BURGER_HTML}
<header class="header">
  <div class="header__inner">
    <a href="index.html" class="brand">
      <div class="brand__logotype"><span class="fact">les</span><span class="uel">faits</span></div>
    </a>
    <div class="header__search">
      <input type="search" class="header__search-input" aria-label="Rechercher un article" placeholder="Rechercher…" autocomplete="off" onkeydown="if(event.key==='Enter'&&this.value.trim())window.location=(document.querySelector('base').href)+'recherche.html?q='+encodeURIComponent(this.value.trim())"/>
    </div>
    {HEADER_NAV_DESKTOP}
    {DARK_TOGGLE}
    {BURGER_BTN}
  </div>
</header>
<div id="read-progress"></div>
<main>
<div class="art">
  <a class="art__back" href="index.html">← Retour à l'accueil</a>
  <span class="art__cat cat--{cat}">{_cat_up(cat)}</span>
  <h1 class="art__title">{_esc(art['titre'])}</h1>
  <div class="art__meta">
    {f'<span style="color:var(--blue);font-weight:600">{nb_src} source{"s" if nb_src > 1 else ""}</span><span class="meta__sep" aria-hidden="true">·</span>' if nb_src > 0 else ''}
    <time datetime="{datetime.now().strftime('%Y-%m-%d')}">{date_pub}</time>
    <span class="meta__sep" aria-hidden="true">·</span>
    <span class="art__reading-time">Lecture : {reading_time} min</span>
    <span class="meta__sep" aria-hidden="true">·</span>
    <span title="Nombre de mots de l'article" style="color:var(--muted);font-size:.85rem">{word_count} mots</span>
    {format_badge}
  </div>
  <div class="art__ai-badge" role="note">🤖 Rédigé par IA — <a href="methode.html" style="color:inherit;text-decoration:underline">notre méthode</a>{verify_html}</div>
  {AUDIO_PLAYER_HTML}
  <div class="art__rule"></div>
  {hero_img}
  <p class="art__resume">{_esc(resume_txt)}</p>
  {sections_html}
  {build_spectrum_html(art.get("positions", {}))}
  {share_html}
  {sources_html}
  {pourquoi_html}
  {related_html}
  <p class="art__badge">Généré par IA · Protocole Les Faits v1.2 · {date_pub}</p>
  <a class="contest-btn" href="contact.html?article={slug}#erreur">Signaler une erreur sur cet article</a>
</div>
</main>
<button class="back-to-top" id="btt" aria-label="Retour en haut" title="Retour en haut">↑</button>
{_build_footer()}
{share_js}
<script>
(function(){{
  var btn=document.getElementById('btt');
  window.addEventListener('scroll',function(){{
    btn.classList.toggle('visible',window.scrollY>300);
  }},{{passive:true}});
  btn.addEventListener('click',function(){{window.scrollTo({{top:0,behavior:'smooth'}});}});
}})();
</script>
{_DARK_MODE_JS}
{_ANALYTICS_JS}
</body>
</html>"""


# ══════════════════════════════════════════════════════════════════════════════
# RECONSTRUCTION INDEX.HTML
# ══════════════════════════════════════════════════════════════════════════════

def _remplacer_bloc_related(path: Path, new_block: str) -> bool:
    """Remplace le bloc `<div class="art__related">…</div>` d'un article.

    Le découpage se fait en comptant les div imbriqués, pas par regex : le bloc
    en contient plusieurs et une expression non gourmande couperait au premier
    `</div>`. Retourne True si le fichier a réellement changé.
    """
    html = path.read_text(encoding="utf-8")
    start = html.find('<div class="art__related">')
    if start < 0:
        return False
    depth, i, end = 0, start, -1
    while i < len(html):
        if html[i:i + 4] == '<div':
            depth += 1; i += 4
        elif html[i:i + 6] == '</div>':
            depth -= 1
            if depth == 0:
                end = i + 6; break
            i += 6
        else:
            i += 1
    if end < 0:
        return False
    new_html = html[:start] + new_block + html[end:]
    if new_html == html:
        return False
    path.write_text(new_html, encoding="utf-8")
    return True


def rebuild_articles_related(articles: list):
    """Met à jour le bloc de bas d'article : EN BREF, à défaut À LIRE AUSSI.

    ATTENTION — cette fonction duplique la construction du bloc faite dans
    `build_article_html`. Les deux DOIVENT rester alignées : la première sert
    à la génération d'un article neuf, celle-ci repatche les ~160 articles
    déjà publiés à chaque `--rebuild`. Un changement appliqué à une seule des
    deux donne un site où les nouveaux articles et les anciens n'ont pas le
    même pied de page (constat 03/08 : le bloc EN BREF n'apparaissait que sur
    les articles générés après la modification).
    """
    updated = 0
    breves_globales = [a for a in articles if a.get("format") == "breve"]
    for art in articles:
        slug = art["slug"]
        cat  = art.get("categorie", "")
        path = ROOT / "articles" / f"{slug}.html"
        if not path.exists():
            continue

        # Priorité aux brèves — même repli que dans build_article_html : sous
        # 3 brèves disponibles hors article courant, on garde les articles liés.
        _breves = [b for b in breves_globales if b["slug"] != slug][:3]
        if len(_breves) >= 3:
            _cards = "".join(
                f'<a class="art__related-card art__related-card--breve" href="articles/{b["slug"]}.html">'
                f'<span class="cat cat--{b["categorie"]}">{_cat_up(b["categorie"])}</span>'
                f'<div class="title-sm">{_esc(b["titre"])}</div>'
                f'<div style="font-size:10px;color:var(--muted);margin-top:6px">'
                f'{_esc(b.get("date", "").split(",")[0])} · {b.get("nb_sources", 0)} sources</div>'
                f'</a>'
                for b in _breves
            )
            new_block = (
                '<div class="art__related">'
                '<div class="art__related-title">EN BREF'
                '<a href="breves.html" class="art__related-more">Toutes les brèves →</a>'
                '</div>'
                f'<div class="art__related-grid">{_cards}</div></div>'
            )
            if _remplacer_bloc_related(path, new_block):
                updated += 1
            continue

        # Sélectionner 3 articles de catégories différentes
        other = [a for a in articles if a.get("categorie") != cat and a["slug"] != slug]
        seen_cats: set = set()
        related: list = []
        for a in other:
            if a["categorie"] not in seen_cats:
                related.append(a)
                seen_cats.add(a["categorie"])
            if len(related) == 3:
                break
        if len(related) < 3:
            same = [a for a in articles if a.get("categorie") == cat and a["slug"] != slug]
            related += same[:3 - len(related)]
        if not related:
            continue
        cards = "".join(
            f'<a class="art__related-card" href="articles/{a["slug"]}.html">'
            f'<img src="assets/images/{_slug_ascii(a["slug"])}-480.webp" alt="{_esc(a["titre"])}" width="400" height="110" style="width:calc(100% + 32px);margin:-14px -16px 12px;height:110px;object-fit:cover;display:block;border-radius:var(--radius) var(--radius) 0 0">'
            f'<span class="cat cat--{a["categorie"]}">{_cat_up(a["categorie"])}</span>'
            f'<div class="title-sm">{_esc(a["titre"])}</div>'
            f'<div style="font-size:10px;color:var(--muted);margin-top:6px">{a["date"]}</div>'
            f'</a>'
            for a in related
        )
        new_block = (
            f'<div class="art__related">'
            f'<div class="art__related-title">À LIRE AUSSI</div>'
            f'<div class="art__related-grid">{cards}</div>'
            f'</div>'
        )
        if _remplacer_bloc_related(path, new_block):
            updated += 1
    print(f"  ✓ {updated} articles mis à jour (bloc de bas d'article)")


def _fmt_badge(a: dict) -> str:
    """Marqueur « Brève » sur les cartes (accueil et pages catégories).

    Les entrées d'articles.json antérieures au 02/08 n'ont pas de champ
    `format` : leur absence vaut "article", ce qu'elles étaient toutes. Aucune
    carte déjà publiée n'est donc modifiée par l'arrivée du format.
    """
    if a.get("format") != "breve":
        return ""
    return ('<span class="meta__sep">·</span>'
            '<span class="meta__format">Brève</span>')


def _unifier_pages():
    """Barre et pied de la une v3 sur toutes les pages (09/12). Jamais bloquant."""
    try:
        import importlib.util as _u
        _sp=_u.spec_from_file_location("unifier_pages", ROOT / "scripts" / "unifier_pages.py")
        _m=_u.module_from_spec(_sp); _sp.loader.exec_module(_m); _m.main(ROOT)
    except Exception as e:
        print(f"[PAGES] barre v3 non posée : {e}")


def rebuild_index():
    """Relit articles.json et reconstruit la section À LA UNE de index.html."""
    # Les templates servent des .webp : garantir que chaque JPEG a ses
    # variantes avant de générer le HTML qui les référence.
    _ensure_webp_variants()
    articles = load_index()
    if not articles:
        return

    # Génération des cards "side" (articles 1-3)
    def side_card(a):
        return f"""<a class="une__side-item" href="articles/{a['slug']}.html" style="display:grid;grid-template-columns:64px 1fr;gap:14px;align-items:center">
          <img src="assets/images/{_slug_ascii(a['slug'])}-480.webp" alt="{_esc(a['titre'])}" loading="lazy" style="width:64px;height:64px;object-fit:cover;border-radius:4px;display:block">
          <div>
          <span class="cat cat--{a['categorie']}">{_cat_up(a['categorie'])}</span>
          <h3 class="title-md">{_esc(a['titre'])}</h3>
          <div class="meta"><span class="meta__src">{a['nb_sources']} sources</span>
          <span class="meta__sep">·</span><span>{a['date']}</span>{_fmt_badge(a)}</div>
          </div>
        </a>"""

    def mini_card(a):
        return f"""<a class="card3" href="articles/{a['slug']}.html">
          <img class="card3__img" src="assets/images/{_slug_ascii(a['slug'])}-480.webp" alt="{_esc(a['titre'])}" loading="lazy">
          <div class="card3__body">
            <span class="cat cat--{a['categorie']}">{_cat_up(a['categorie'])}</span>
            <h3 class="title-sm">{_esc(a['titre'])}</h3>
            <div class="meta" style="margin-top:10px">
              <span class="meta__src">{a['nb_sources']} sources</span>
              <span class="meta__sep">·</span><span>{a['date']}</span>{_fmt_badge(a)}
            </div>
          </div>
        </a>"""

    def list_card(i, a):
        return f"""<a class="list-item" href="articles/{a['slug']}.html">
          <span class="list-item__num">0{i+1}</span>
          <div><span class="cat cat--{a['categorie']}">{_cat_up(a['categorie'])}</span>
          <h3 class="title-sm">{_esc(a['titre'])}</h3>
          <div class="meta" style="margin-top:6px">
            <span class="meta__src">{a['nb_sources']} sources</span>
            <span class="meta__sep">·</span><span>{a['date']}</span>{_fmt_badge(a)}
          </div></div>
        </a>"""

    def _pick_diverse(pool: list, n: int, exclude_slugs: set, force_diversity: bool = True) -> list:
        """Prend les n articles les plus récents, puis diversifie si possible.

        Si force_diversity=False (ex: grille "Derniers articles"), on ne sacrifie
        jamais la fraîcheur pour la diversité — mieux vaut montrer les n articles
        les plus récents, même si un thème est sur-représenté, que de remplacer un
        article récent par un plus ancien juste pour varier les catégories.
        """
        avail = [a for a in pool if a["slug"] not in exclude_slugs]
        # Sélection de base : les n plus récents
        chosen = avail[:n]
        if not force_diversity or len(chosen) < 2:
            return chosen
        # Thèmes présents vs manquants
        all_cats = {"societe", "science", "economie", "tech", "sante", "environnement"}
        present = {a["categorie"] for a in chosen}
        missing = all_cats - present
        # `sorted` OBLIGATOIRE : itérer directement sur la différence de sets
        # donne un ordre qui varie d'un processus Python à l'autre (hachage des
        # chaînes randomisé). Conséquence constatée le 02/08 : deux rebuilds
        # consécutifs du MÊME code produisaient deux `index.html` différents —
        # la une du site se réorganisait au hasard à chaque déploiement, et
        # chaque run commitait un diff parasite sur index/feed/sitemap.
        # Ne jamais itérer sur un set pour produire un rendu.
        for cat in sorted(missing):
            # Trouver le plus récent article de ce thème hors sélection
            candidate = next((a for a in avail if a["categorie"] == cat and a not in chosen), None)
            if candidate is None:
                continue  # aucun article pour ce thème → on ne force rien
            # Trouver le doublon le plus ancien dans chosen (thème déjà représenté 2+ fois)
            cat_counts = {}
            for a in chosen:
                cat_counts[a["categorie"]] = cat_counts.get(a["categorie"], 0) + 1
            # Chercher un article à remplacer : thème sur-représenté, le moins récent
            to_replace = None
            for a in reversed(chosen):  # reversed = du plus ancien au plus récent
                if cat_counts.get(a["categorie"], 0) > 1:
                    to_replace = a
                    break
            if to_replace:
                idx = chosen.index(to_replace)
                chosen[idx] = candidate
                # Mettre à jour le compte
                cat_counts[to_replace["categorie"]] -= 1
        return chosen

    # "À la une" : les articles les plus INTÉRESSANTS parmi les récents, pas
    # juste le plus récent (demande de Nahil, 22/07) — nb de sources et
    # longueur comme proxys de substance éditoriale.
    def _interet(a: dict) -> float:
        return a.get("nb_sources", 0) * 10 + min(a.get("nb_mots", 0), 800) / 20

    _MOIS_IDX = {"janvier":1,"février":2,"mars":3,"avril":4,"mai":5,"juin":6,
                 "juillet":7,"août":8,"septembre":9,"octobre":10,"novembre":11,"décembre":12}

    def _parse_date_pub(s: str):
        import re
        m = re.match(r"(\d+)\s+(\w+)\s+(\d+),\s*(\d+)h(\d+)", s or "")
        if not m or m.group(2) not in _MOIS_IDX:
            return None
        j, mois, an, h, mn = m.groups()
        return datetime(int(an), _MOIS_IDX[mois], int(j), int(h), int(mn))

    # Fenêtre glissante de 48h (23/07, retour Nahil : "à la une" doit se
    # renouveler chaque jour) — si moins de 4 articles publiés récemment
    # (créneau calme), on retombe sur les 15 derniers pour garder du choix.
    # Les brèves ont leur propre fil (« EN BREF » + breves.html) : les laisser
    # aussi dans la une/grille/liste les affichait DEUX fois sur l'accueil et
    # laissait un format court occuper la place d'un article de fond.
    articles_longs = [a for a in articles if a.get("format") != "breve"]

    _seuil_48h = datetime.now() - timedelta(hours=48)
    fenetre_recente = [a for a in articles_longs if (_d := _parse_date_pub(a.get("date", ""))) and _d >= _seuil_48h]
    if len(fenetre_recente) < 4:
        fenetre_recente = articles_longs[:15] if len(articles_longs) > 15 else list(articles_longs)
    fenetre_recente.sort(key=_interet, reverse=True)

    main_art  = fenetre_recente[0]
    used_une  = {main_art["slug"]}
    # Side : 3 articles diversifiés (catégories différentes du main et entre eux),
    # toujours classés par intérêt plutôt que par pure fraîcheur
    side_arts = _pick_diverse(fenetre_recente[1:], 3, used_une)
    used_une.update(a["slug"] for a in side_arts)
    # Grille "Derniers articles" : AUCUNE exclusion, même pas le hero — cette
    # section doit toujours montrer les 6 vrais articles les plus récents
    # (retour Nahil, 23/07 : exclure le hero faisait sauter un article plus
    # récent au profit d'un plus vieux). Le recoupement visuel avec "à la
    # une" est accepté.
    grid_arts = _pick_diverse(articles_longs, 6, set(), force_diversity=False)
    used_grid = {main_art["slug"]}
    used_grid.update(a["slug"] for a in side_arts)
    used_grid.update(a["slug"] for a in grid_arts)
    # Liste "À lire aussi" : 6 articles diversifiés, excluant hero+side+grille
    list_arts = _pick_diverse(articles_longs, 6, used_grid)

    side_html  = "\n".join(side_card(a) for a in side_arts) if side_arts else ""
    grid_html  = "\n".join(mini_card(a) for a in grid_arts) if grid_arts else ""
    list_html  = "\n".join(list_card(i, a) for i, a in enumerate(list_arts))

    index_path = ROOT / "index.html"
    if ACCUEIL_VERSION == "premium":
        html = build_accueil_premium(articles, articles_longs, main_art, side_arts)
    elif ACCUEIL_VERSION == "v3":
        html = build_accueil_v3(articles, articles_longs, main_art, side_arts)
    elif ACCUEIL_VERSION == "v2":
        html = build_accueil_v2(articles, articles_longs, main_art, side_arts)
    else:
        # Ancien accueil (avant le 29/11/2026), gardé en sauvegarde.
        html = build_index_html(main_art, side_html, grid_html, list_html)
    index_path.write_text(html, encoding="utf-8")
    print(f"  ✓ index.html reconstruit ({len(articles)} articles)")
    build_category_pages()
    build_archive_page()
    build_breves_page()
    build_favoris_page()
    build_search_json(articles)
    build_feed_xml(articles)
    build_sitemap(articles)
    rebuild_articles_related(articles)


def _build_bloc_breves_accueil() -> str:
    """Section « EN BREF » de l'accueil — le fil des 6 dernières brèves.

    Remplace « À LIRE AUSSI » quand il y a de quoi la remplir. Format liste
    plutôt que grille d'images : une brève n'a pas de valeur visuelle propre,
    elle a une valeur de fil — on en lit six d'un coup d'œil.
    Repli : sous 3 brèves, on rend une chaîne vide et l'appelant retombe sur
    l'ancien bloc. Ne pas retirer ce repli tant que le corpus est jeune.
    """
    breves = _breves_recentes(n=6)
    if len(breves) < 3:
        return ""
    lignes = "\n".join(f"""
        <a class="breve-line" href="articles/{b['slug']}.html">
          <span class="cat cat--{b['categorie']}">{_cat_up(b['categorie'])}</span>
          <span class="breve-line__titre">{_esc(b['titre'])}</span>
          <span class="breve-line__date">{_esc(b.get('date', '').split(',')[0])}</span>
        </a>""" for b in breves)
    return f"""
  <div class="list-section" style="padding-top:40px">
    <div class="section__head" style="margin-bottom:16px">
      <span class="section__title">EN BREF</span>
      <a href="breves.html" class="section__more">Toutes les brèves →</a>
    </div>
    <div class="section__rule"></div>
    <div class="breve-list">{lignes}</div>
  </div>"""


def build_index_html(main, side_html, grid_html, list_html):
    resume = " ".join(main["resume"]) if isinstance(main.get("resume"), list) else main.get("resume", "")
    # La une doit accrocher, pas noyer : on coupe à la fin de phrase la plus
    # proche sous ~260 caractères au lieu d'afficher le résumé complet en pavé.
    if len(resume) > 300:
        coupe = resume[:300]
        fin = max(coupe.rfind(". "), coupe.rfind("! "), coupe.rfind("? "))
        resume = (coupe[:fin + 1] if fin > 120 else coupe.rstrip() + "…")

    return f"""<!DOCTYPE html>
<html lang="fr" data-theme="">
<head>
  <meta charset="UTF-8"/>
  {CSP_META}
  <meta name="viewport" content="width=device-width, initial-scale=1.0"/>
  <meta name="description" content="Les Faits — Journal numérique français rédigé par IA. Juste les faits. Aucun parti pris."/>
  <meta property="og:title" content="Les Faits — Juste les faits. Aucun parti pris."/>
  <meta property="og:description" content="Journal numérique français rédigé par IA. Sans publicité. Sans actionnaires."/>
  <meta property="og:type" content="website"/>
  <meta property="og:url" content="https://lesfaits.info/"/>
  <meta property="og:image" content="https://lesfaits.info/assets/images/og-home.jpg"/>
  <meta property="og:image:width" content="1200"/>
  <meta property="og:image:height" content="630"/>
  <meta name="twitter:card" content="summary_large_image"/>
  <meta name="twitter:title" content="Les Faits — Juste les faits. Aucun parti pris."/>
  <meta name="twitter:description" content="Journal numérique français rédigé par IA. Sans publicité. Sans actionnaires."/>
  <meta name="twitter:image" content="https://lesfaits.info/assets/images/og-home.jpg"/>
  <link rel="canonical" href="https://lesfaits.info/"/>
  <link rel="alternate" type="application/rss+xml" title="Les Faits — RSS" href="/feed.xml"/>
  <title>Les Faits — Juste les faits. Aucun parti pris.</title>
  <base href="/"/>
  <link rel="stylesheet" href="/src/style.css?v=8"/>
  {FAVICON_LINKS}
  {_DARK_INIT_HEAD}
</head>
<body>
{BURGER_HTML}
<header class="header">
  <div class="header__inner">
    <a href="index.html" class="brand">
      {BRAND_ICON}<div class="brand__logotype"><span class="fact">les</span><span class="uel">faits</span></div>
    </a>
    <div class="header__search">
      <input type="search" class="header__search-input" aria-label="Rechercher un article" placeholder="Rechercher…" autocomplete="off" onkeydown="if(event.key==='Enter'&&this.value.trim())window.location=(document.querySelector('base').href)+'recherche.html?q='+encodeURIComponent(this.value.trim())"/>
    </div>
    {HEADER_NAV_DESKTOP}
    {DARK_TOGGLE}
    {BURGER_BTN}
  </div>
</header>
<div class="manifeste">
  <div class="manifeste__inner">
    <div class="manifeste__headline">100&nbsp;% IA. <span>0&nbsp;% parti pris.</span></div>
    <a href="methode.html" class="manifeste__link">Notre méthode →</a>
  </div>
</div>
<main id="contenu">
<div class="wrap">
  <div class="une">
    <div class="une__label">À LA UNE</div>
    <div style="height:2px;background:var(--blue);margin-bottom:1px"></div>
    <div class="une__grid">
      <a class="une__main" href="articles/{main['slug']}.html">
        <img src="assets/images/{_slug_ascii(main['slug'])}.webp" alt="{main['titre']}" loading="eager" style="width:calc(100% + 72px);margin:-32px -36px 20px;height:240px;object-fit:cover;display:block">
        <span class="cat cat--{main['categorie']}">{_cat_up(main['categorie'])}</span>
        <h2 class="title-xl">{main['titre']}</h2>
        <p class="excerpt">{resume}</p>
        <div class="meta">
          <span class="meta__src">{main['nb_sources']} sources</span>
          <span class="meta__sep">·</span><span>{main['date']}</span>
          <span class="meta__push"></span>
        </div>
        <p class="ai-badge">Rédigé par IA · Protocole Les Faits v1.1</p>
      </a>
      <div class="une__side">{side_html}</div>
    </div>
  </div>

  <div class="section">
    <div class="section__head"><span class="section__title">DERNIERS ARTICLES</span></div>
    <div class="section__rule"></div>
    <div class="grid3">{grid_html}</div>
  </div>

  {_build_bloc_breves_accueil() or ('<div class="list-section" style="padding-top:40px"><div class="section__head" style="margin-bottom:16px"><span class="section__title">À LIRE AUSSI</span></div><div class="section__rule"></div><div class="list-grid">' + list_html + '</div></div>' if list_html else '')}
</div>

{_build_newsletter_section()}
</main>

{_build_footer()}
{_DARK_MODE_JS}
{_ANALYTICS_JS}
</body>
</html>"""



# ══════════════════════════════════════════════════════════════════════════════
# ACCUEIL V2 (en ligne depuis le 29/11/2026)
# Nouveau design : barre flottante en verre, police système Apple, fil du jour,
# brèves en cartes sur téléphone. L'ancien gabarit `build_index_html` est GARDÉ
# tel quel comme sauvegarde : pour revenir en arrière, mettre
# ACCUEIL_VERSION = "ancien" ci-dessous.
# Toutes les classes de ce gabarit sont préfixées `a2-` et définies dans le
# <style> de la page (exigé par scripts/check_seo.py, classes_sans_css).
# ══════════════════════════════════════════════════════════════════════════════

ACCUEIL_VERSION = "premium"  # 21/12 (Nahil) ; "v3" reste en sauvegarde

_A2_CSS = """
body.a2{--a2-bg:#F7F7F4;--a2-card:#FFFFFF;--a2-ink:#0E0E10;--a2-ink2:#55555C;--a2-rule:#E4E3DE;--a2-acc:#2F54FF;--a2-soft:rgba(47,84,255,.09);--a2-dark:#0E0E10;--a2-dark-ink:#F4F4F1;--a2-dark2:#A3A3AB;--a2-r:24px;--a2-rs:16px;--a2-g:clamp(16px,4.5vw,96px);--a2-ease:cubic-bezier(.2,.7,.2,1);
  font-family:-apple-system,BlinkMacSystemFont,"SF Pro Display","SF Pro Text","Helvetica Neue","Segoe UI",system-ui,sans-serif;background:var(--a2-bg);color:var(--a2-ink);font-size:16px;line-height:1.6;-webkit-font-smoothing:antialiased;overflow-x:hidden}
[data-theme="dark"] body.a2{--a2-bg:#0B0B0D;--a2-card:#16161A;--a2-ink:#F4F4F1;--a2-ink2:#A3A3AB;--a2-rule:#26262C;--a2-acc:#5B78FF;--a2-soft:rgba(91,120,255,.14);--a2-dark:#F4F4F1;--a2-dark-ink:#0B0B0D;--a2-dark2:#55555C}
.a2 h1,.a2 h2,.a2 h3{font-weight:700;letter-spacing:-.03em;line-height:1.05;margin:0}
.a2 p{margin:0}
.a2-wrap{padding-left:var(--a2-g);padding-right:var(--a2-g)}
.a2-entete{position:fixed;top:14px;left:50%;transform:translateX(-50%);z-index:400;width:min(1180px,calc(100% - 24px));display:flex;align-items:center;justify-content:space-between;gap:12px;padding:8px 8px 8px 20px;border-radius:999px;background:rgba(255,255,255,.72);-webkit-backdrop-filter:blur(16px) saturate(160%);backdrop-filter:blur(16px) saturate(160%);border:1px solid rgba(14,14,16,.06);box-shadow:0 6px 24px rgba(14,14,16,.06)}
[data-theme="dark"] .a2-entete{background:rgba(22,22,26,.7);border-color:rgba(255,255,255,.07);box-shadow:0 6px 24px rgba(0,0,0,.35)}
.a2-entete.verre-liquide{background:rgba(255,255,255,.5)}
[data-theme="dark"] .a2-entete.verre-liquide{background:rgba(22,22,26,.5)}
.a2-logo{font-weight:800;font-size:19px;letter-spacing:-.04em;display:flex;align-items:center;gap:6px;color:var(--a2-ink)}
.a2-point{width:8px;height:8px;border-radius:50%;background:var(--a2-acc);display:inline-block;transform:translateY(3px)}
.a2-menu{display:flex;gap:2px}
.a2-menu a{font-size:14px;font-weight:500;padding:9px 13px;border-radius:999px;color:var(--a2-ink2);transition:background .2s,color .2s}
.a2-menu a:hover{background:var(--a2-soft);color:var(--a2-ink)}
.a2-actions{display:flex;align-items:center;gap:4px}
.a2-rond{width:40px;height:40px;border-radius:50%;display:grid;place-items:center;color:var(--a2-ink)}
.a2-rond:hover{background:var(--a2-soft)}
.a2-actions .dark-toggle{background:none;border:0;cursor:pointer;font-size:16px;width:40px;height:40px;border-radius:50%;padding:0}
.a2-actions .burger{display:flex;align-items:center;width:40px;height:40px;padding:9px}
.a2-actions .burger span{background:var(--a2-ink)}
.a2-btn{display:inline-flex;align-items:center;gap:10px;font-weight:600;font-size:15px;padding:12px 20px;border-radius:999px;background:var(--a2-acc);color:#fff!important;transition:filter .2s}
.a2-btn:hover{filter:brightness(1.08)}
.a2-btn-g{padding:16px 24px;font-size:16px}
.a2-fl{width:24px;height:24px;border-radius:50%;background:rgba(255,255,255,.22);display:grid;place-items:center;font-size:13px}
.a2-lien{font-weight:600;font-size:15px;display:inline-flex;gap:8px;align-items:center;padding:12px 4px;border-bottom:1.5px solid currentColor;color:var(--a2-ink)}
.a2-hero{padding-top:clamp(96px,14vh,150px);padding-bottom:clamp(32px,6vh,72px);display:grid;grid-template-columns:1.1fr 1fr;gap:clamp(28px,4vw,72px);align-items:center}
.a2-hero>*{min-width:0}
.a2-surtitre{display:inline-flex;align-items:center;gap:10px;font-size:13px;font-weight:600;color:var(--a2-ink2);margin-bottom:18px}
.a2-direct{width:8px;height:8px;border-radius:50%;background:#16B364;animation:a2pouls 2.2s infinite}
.a2-pause{width:8px;height:8px;border-radius:50%;background:#98A2B3}
@keyframes a2pouls{0%{box-shadow:0 0 0 0 rgba(22,179,100,.5)}70%{box-shadow:0 0 0 9px rgba(22,179,100,0)}100%{box-shadow:0 0 0 0 rgba(22,179,100,0)}}
.a2-hero h1{font-size:clamp(34px,1.5rem + 2.6vw,66px);max-width:16ch}
.a2-acc{color:var(--a2-acc)}
.a2-chapo{margin-top:18px!important;font-size:clamp(16px,.95rem + .3vw,19px);color:var(--a2-ink2);max-width:46ch;line-height:1.5}
.a2-cta{display:flex;flex-wrap:wrap;gap:14px 24px;align-items:center;margin-top:26px}
.a2-preuves{display:flex;flex-wrap:wrap;gap:10px 28px;margin-top:30px;padding-top:20px;border-top:1px solid var(--a2-rule)}
.a2-preuve b{display:block;font-size:clamp(20px,1.1rem + .5vw,26px);font-weight:700;letter-spacing:-.03em;line-height:1.1}
.a2-preuve span{font-size:13px;color:var(--a2-ink2)}
.a2-fil{background:var(--a2-card);border:1px solid var(--a2-rule);border-radius:var(--a2-r);padding:10px}
.a2-fil-tete{display:flex;justify-content:space-between;align-items:center;padding:10px 12px 8px;font-size:13px;font-weight:700;color:var(--a2-ink2)}
.a2-fil-tete a{color:var(--a2-acc)}
.a2-f{display:grid;grid-template-columns:72px 1fr;gap:14px;align-items:center;padding:10px;border-radius:16px;transition:background .2s;color:var(--a2-ink)}
.a2-f:hover{background:var(--a2-soft)}
.a2-f img{width:72px;height:72px;border-radius:12px;object-fit:cover;background:var(--a2-rule);display:block}
.a2-f h3{font-size:16px;letter-spacing:-.015em;line-height:1.3;margin:2px 0 4px}
.a2-f+.a2-f{border-top:1px solid var(--a2-rule);border-radius:0 0 16px 16px}
.a2-fil-tel,.a2-defiler,.a2-fil-tete-tel{display:none}
.a2-cat{font-size:13px;font-weight:700;color:var(--a2-acc)}
.a2-meta{font-size:13px;color:var(--a2-ink2);display:flex;gap:8px;flex-wrap:wrap;align-items:center}
.a2-src{display:inline-flex;align-items:center;gap:5px;font-weight:600;color:var(--a2-ink)}
.a2-src::before{content:"";width:6px;height:6px;border-radius:50%;background:var(--a2-acc)}
.a2-sec{padding-top:clamp(48px,8vh,96px);padding-bottom:clamp(48px,8vh,96px)}
.a2-sec-tete{display:flex;justify-content:space-between;align-items:end;gap:20px;margin-bottom:30px;flex-wrap:wrap}
.a2-sec-tete h2{font-size:clamp(34px,1.6rem + 2.6vw,64px)}
.a2-sec-tete p{color:var(--a2-ink2);max-width:44ch}
.a2-bento{display:grid;grid-template-columns:1.55fr 1fr;gap:16px}
.a2-une{position:relative;border-radius:var(--a2-r);overflow:hidden;min-height:560px;display:flex;align-items:flex-end;color:#fff;background:#111}
.a2-une img{position:absolute;inset:0;width:100%;height:100%;object-fit:cover;transition:transform 1.2s var(--a2-ease)}
.a2-une:hover img{transform:scale(1.03)}
.a2-une::after{content:"";position:absolute;inset:0;background:linear-gradient(180deg,rgba(0,0,0,0) 30%,rgba(0,0,0,.82) 100%)}
.a2-une-txt{position:relative;z-index:1;padding:clamp(22px,3vw,40px)}
.a2-une .a2-cat{color:#fff;background:rgba(255,255,255,.16);-webkit-backdrop-filter:blur(10px);backdrop-filter:blur(10px);padding:7px 12px;border-radius:999px;display:inline-block;margin-bottom:16px;border:1px solid rgba(255,255,255,.2)}
.a2-une h3{font-size:clamp(28px,1.3rem + 2vw,52px);max-width:20ch}
.a2-une p{margin-top:14px;color:rgba(255,255,255,.82);max-width:56ch}
.a2-une .a2-meta{color:rgba(255,255,255,.75);margin-top:18px}
.a2-une .a2-src{color:#fff}
.a2-cote{display:grid;gap:16px;grid-template-rows:repeat(3,1fr)}
.a2-mini{background:var(--a2-card);border-radius:var(--a2-rs);padding:16px;display:grid;grid-template-columns:96px 1fr;gap:16px;align-items:center;border:1px solid var(--a2-rule);transition:transform .25s var(--a2-ease),border-color .25s;color:var(--a2-ink)}
.a2-mini:hover{transform:translateY(-2px);border-color:var(--a2-acc)}
.a2-mini img{width:96px;height:96px;border-radius:12px;object-fit:cover;background:var(--a2-rule);display:block}
.a2-mini h3{font-size:18px;letter-spacing:-.02em;line-height:1.25;margin:4px 0 8px}
.a2-puces{display:flex;gap:8px;overflow-x:auto;padding-bottom:6px;margin-bottom:26px;scrollbar-width:none}
.a2-puces::-webkit-scrollbar{display:none}
.a2-puce{flex:none;font:inherit;font-weight:600;font-size:14px;padding:10px 16px;border-radius:999px;border:1px solid var(--a2-rule);background:var(--a2-card);color:var(--a2-ink2);cursor:pointer}
.a2-puce[aria-pressed="true"]{background:var(--a2-ink);color:var(--a2-bg);border-color:var(--a2-ink)}
.a2-grille{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,300px),1fr));gap:16px}
.a2-carte{background:var(--a2-card);border:1px solid var(--a2-rule);border-radius:var(--a2-rs);overflow:hidden;display:flex;flex-direction:column;transition:transform .25s var(--a2-ease),border-color .25s;color:var(--a2-ink)}
.a2-carte:hover{transform:translateY(-3px);border-color:var(--a2-acc)}
.a2-img{aspect-ratio:16/10;background:var(--a2-rule);overflow:hidden}
.a2-img img{width:100%;height:100%;object-fit:cover;display:block}
.a2-corps{padding:18px 18px 20px;display:flex;flex-direction:column;gap:8px;flex:1}
.a2-carte h3{font-size:20px;letter-spacing:-.025em;line-height:1.22}
.a2-corps .a2-meta{margin-top:auto;padding-top:8px}
.a2-plus{display:flex;justify-content:center;margin-top:30px}
.a2-plus button{font:inherit;font-weight:600;padding:14px 24px;border-radius:999px;border:1px solid var(--a2-rule);background:var(--a2-card);color:var(--a2-ink);cursor:pointer}
.a2-sombre{background:var(--a2-dark);color:var(--a2-dark-ink);border-radius:32px;padding:clamp(28px,5vw,72px);margin-left:var(--a2-g);margin-right:var(--a2-g)}
.a2-sombre h2{font-size:clamp(34px,1.6rem + 2.8vw,72px);max-width:14ch}
.a2-sombre .a2-acc{color:#5B78FF}
.a2-intro{color:var(--a2-dark2);max-width:50ch;margin-top:20px!important;font-size:18px}
.a2-regles{display:grid;grid-template-columns:repeat(4,1fr);gap:14px;margin-top:46px}
.a2-regle{border-top:1px solid rgba(128,128,128,.3);padding-top:20px}
.a2-regle b{display:block;font-size:clamp(30px,1.5rem + 1.2vw,46px);font-weight:700;letter-spacing:-.03em;line-height:1}
.a2-regle h3{font-size:18px;letter-spacing:-.02em;margin:14px 0 8px}
.a2-regle p{color:var(--a2-dark2);font-size:15px}
.a2-sombre .a2-lien{margin-top:40px;color:var(--a2-dark-ink)}
.a2-breves{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,340px),1fr));gap:0 40px}
.a2-breve{display:grid;grid-template-columns:auto 1fr;gap:4px 16px;padding:20px 0;border-bottom:1px solid var(--a2-rule);color:var(--a2-ink)}
.a2-breve time{font-size:13px;font-weight:700;color:var(--a2-ink2);min-width:52px;padding-top:3px}
.a2-breve h3{font-size:17px;letter-spacing:-.015em;line-height:1.35;font-weight:600}
.a2-breve:hover h3{color:var(--a2-acc)}
.a2-nl{margin-left:var(--a2-g);margin-right:var(--a2-g)}
.a2-nl .nl-compact{border-radius:32px;overflow:hidden;margin:0}
.a2-apparait{opacity:0;transform:translateY(18px);transition:opacity .7s var(--a2-ease),transform .7s var(--a2-ease)}
.a2-apparait.a2-vu{opacity:1;transform:none}
.a2-pied .footer{margin-top:40px}
@media (max-width:980px){.a2-menu{display:none}}
@media (max-width:900px){
 .a2-hero{grid-template-columns:1fr;padding-top:112px;gap:36px;min-height:100svh;align-content:start}
 .a2-hero h1{font-size:34px}
 .a2-chapo{font-size:16px}
 .a2-cta,.a2-preuves,.a2-fil-pc{display:none!important}
 .a2-fil{background:none;border:0;padding:0}
 .a2-fil-tete{padding:0 0 6px}
 .a2-fil-tete.a2-fil-tete-tel{display:flex}
 .a2-fil-tel{display:flex;gap:14px;overflow-x:auto;scroll-snap-type:x mandatory;margin:0 calc(-1 * var(--a2-g));padding:8px var(--a2-g) 28px;scrollbar-width:none}
 .a2-fil-tel::-webkit-scrollbar{display:none}
 .a2-fil-tel .a2-f{flex:0 0 80%;scroll-snap-align:center;display:block;padding:0;background:var(--a2-card);border-radius:22px;overflow:hidden;box-shadow:0 14px 34px rgba(14,14,16,.12),0 2px 6px rgba(14,14,16,.05);border:1px solid var(--a2-rule);animation:a2flotte 6s ease-in-out infinite}
 .a2-fil-tel .a2-f:nth-child(2){animation-delay:-2s}.a2-fil-tel .a2-f:nth-child(3){animation-delay:-4s}
 .a2-fil-tel .a2-f img{width:100%;height:auto;aspect-ratio:16/10;border-radius:0}
 .a2-fil-tel .a2-f>div{padding:14px 16px 18px}
 .a2-fil-tel .a2-f h3{font-size:18px;margin:6px 0 8px}
 .a2-defiler{display:flex;align-items:center;gap:8px;font-size:13px;font-weight:600;color:var(--a2-ink2);margin-top:8px}
 .a2-bento{grid-template-columns:1fr}.a2-une{min-height:380px}
 .a2-cote{grid-template-rows:none}.a2-mini:nth-child(3){display:none}
 #a2-breves{display:none}
 .a2-sec{padding-top:36px;padding-bottom:36px}
 .a2-sec-tete{margin-bottom:18px}.a2-sec-tete p{display:none}
 .a2-carte{flex-direction:row}.a2-img{flex:0 0 104px;aspect-ratio:auto}.a2-corps{padding:12px 14px}.a2-carte h3{font-size:16px}
 .a2-regles{grid-template-columns:1fr 1fr;gap:12px;margin-top:28px}.a2-regle p{display:none}.a2-regle h3{font-size:15px;margin:8px 0 0}
 .a2-intro{font-size:16px}
}
@keyframes a2flotte{50%{transform:translateY(-6px)}}
@media (prefers-reduced-motion:reduce){.a2 *{transition:none!important;animation:none!important}.a2-apparait{opacity:1;transform:none}}
"""

_A2_JS = """<script>
(function(){
  var io='IntersectionObserver' in window?new IntersectionObserver(function(es){es.forEach(function(e){if(e.isIntersecting){e.target.classList.add('a2-vu');io.unobserve(e.target)}})},{rootMargin:'0px 0px -8% 0px'}):null;
  document.querySelectorAll('.a2-apparait').forEach(function(el){io?io.observe(el):el.classList.add('a2-vu')});
  document.querySelectorAll('.a2 img').forEach(function(im){im.addEventListener('error',function(){im.style.visibility='hidden'},{once:true})});
  var cartes=[].slice.call(document.querySelectorAll('#a2-grille .a2-carte')),plus=document.getElementById('a2-plus');
  var PAS=matchMedia('(max-width:900px)').matches?4:8,filtre='',montres=PAS;
  function dessiner(){var n=0;cartes.forEach(function(c){var ok=!filtre||c.getAttribute('data-cat')===filtre;if(ok)n++;c.hidden=!(ok&&n<=montres)});if(plus)plus.parentNode.hidden=n<=montres}
  function choisir(cat){filtre=cat;montres=PAS;document.querySelectorAll('.a2-puce').forEach(function(p){p.setAttribute('aria-pressed',String(p.getAttribute('data-cat')===cat))});dessiner()}
  document.querySelectorAll('.a2-puce').forEach(function(p){p.addEventListener('click',function(){choisir(p.getAttribute('data-cat'))})});
  document.querySelectorAll('.a2-menu a[data-cat]').forEach(function(m){m.addEventListener('click',function(){choisir(m.getAttribute('data-cat'))})});
  if(plus)plus.addEventListener('click',function(){montres+=PAS;dessiner()});
  dessiner();
})();
</script>
<script type="module">
import { verre } from "/src/verre-liquide.js";
verre(".a2-entete");
</script>"""


def _a2_jour(a: dict) -> str:
    return _esc(str(a.get("date", "")).split(",")[0])


def _a2_src(a: dict) -> str:
    n = a.get("nb_sources") or 0
    return f'<span class="a2-src">{n} sources</span>' if n > 0 else ""


def _a2_img(a: dict, petit: bool = True) -> str:
    return f"assets/images/{_slug_ascii(a['slug'])}{'-480' if petit else ''}.webp"


def _a2_cat(a: dict) -> str:
    return _esc(CAT_LABELS.get(a.get("categorie", ""), a.get("categorie", "")))


def _a2_resume(a: dict) -> str:
    r = a.get("resume")
    r = r[0] if isinstance(r, list) and r else (r or "")
    return _esc(r if isinstance(r, str) else "")


def _a2_f(a: dict, eager: bool = False) -> str:
    return (f'<a class="a2-f" href="articles/{a["slug"]}.html">'
            f'<img src="{_a2_img(a)}" alt="" loading="{"eager" if eager else "lazy"}">'
            f'<div><span class="a2-cat">{_a2_cat(a)}</span><h3>{_esc(a["titre"])}</h3>'
            f'<div class="a2-meta">{_a2_src(a)}<span>{_a2_jour(a)}</span></div></div></a>')


_MOIS_PUB = {"janvier": 1, "février": 2, "mars": 3, "avril": 4, "mai": 5, "juin": 6,
             "juillet": 7, "août": 8, "septembre": 9, "octobre": 10,
             "novembre": 11, "décembre": 12}


def _publication_recente(date_str: str, heures: int = 24,
                         maintenant: datetime | None = None) -> bool:
    """True si la date affichée (« 14 août 2026, 15h40 ») a moins de `heures`.

    06/12 — l'accueil animait un point vert « en direct » devant « Dernière
    publication : 14 août » en décembre. Le signal de fraîcheur doit dire
    vrai : sans publication récente, le point s'éteint. Date illisible →
    False (on ne prétend jamais à une fraîcheur non établie)."""
    m = re.match(r"(\d+)\s+(\w+)\s+(\d+),\s*(\d+)h(\d+)", date_str or "")
    if not m or m.group(2) not in _MOIS_PUB:
        return False
    j, mois, an, h, mn = m.groups()
    try:
        d = datetime(int(an), _MOIS_PUB[mois], int(j), int(h), int(mn))
    except ValueError:
        return False
    maintenant = maintenant or datetime.now()
    return timedelta(0) <= maintenant - d <= timedelta(hours=heures)


def build_accueil_v2(articles: list, articles_longs: list, main: dict, side: list) -> str:
    breves = [a for a in articles if a.get("format") == "breve"]
    fil_pc = "".join(_a2_f(a, True) for a in articles_longs[:5])
    fil_tel_src = breves[:3] if len(breves) >= 3 else articles_longs[:3]
    titre_tel = "Dernières brèves" if len(breves) >= 3 else "Derniers articles"
    fil_tel = "".join(_a2_f(a, True) for a in fil_tel_src)
    derniere = _esc(str(articles[0].get("date", "")).replace(",", " à")) if articles else ""
    point_pub = ("a2-direct" if articles and _publication_recente(articles[0].get("date", ""))
                 else "a2-pause")
    # 06/12 — la promesse « deux publications par jour » était un engagement de
    # cadence, fausse depuis le 14/08. Le nombre de sources citées est un fait
    # vérifiable par le lecteur, et c'est l'argument de la marque.
    nb_sources_citees = sum(int(a.get("nb_sources") or 0) for a in articles)

    une = (f'<a class="a2-une" href="articles/{main["slug"]}.html"><img src="{_a2_img(main, False)}" alt="{_esc(main["titre"])}" loading="eager">'
           f'<div class="a2-une-txt"><span class="a2-cat">{_a2_cat(main)}</span><h3>{_esc(main["titre"])}</h3>'
           f'<p>{_a2_resume(main)}</p><div class="a2-meta">{_a2_src(main)}<span>{_a2_jour(main)}</span></div></div></a>')
    minis = "".join(
        f'<a class="a2-mini" href="articles/{a["slug"]}.html"><img src="{_a2_img(a)}" alt="" loading="lazy">'
        f'<div><span class="a2-cat">{_a2_cat(a)}</span><h3>{_esc(a["titre"])}</h3>'
        f'<div class="a2-meta">{_a2_src(a)}<span>{_a2_jour(a)}</span></div></div></a>' for a in side[:3])
    deja = {main["slug"]} | {a["slug"] for a in side}
    reste = [a for a in articles_longs if a["slug"] not in deja][:48]
    cartes = "".join(
        f'<a class="a2-carte" data-cat="{_esc(a.get("categorie", ""))}" href="articles/{a["slug"]}.html">'
        f'<div class="a2-img"><img src="{_a2_img(a)}" alt="" loading="lazy"></div>'
        f'<div class="a2-corps"><span class="a2-cat">{_a2_cat(a)}</span><h3>{_esc(a["titre"])}</h3>'
        f'<div class="a2-meta">{_a2_src(a)}<span>{_a2_jour(a)}</span></div></div></a>' for a in reste)
    puces = '<button class="a2-puce" aria-pressed="true" data-cat="">Tout</button>' + "".join(
        f'<button class="a2-puce" aria-pressed="false" data-cat="{c}">{l}</button>' for c, l in CAT_LABELS.items())
    menu = "".join(f'<a href="/categories/{c}.html">{l}</a>' for c, l in CAT_LABELS.items())
    liste_breves = "".join(
        f'<a class="a2-breve" href="articles/{b["slug"]}.html"><time>{_a2_jour(b)}</time>'
        f'<div><span class="a2-cat">{_a2_cat(b)}</span><h3>{_esc(b["titre"])}</h3></div></a>' for b in breves[:6])
    bloc_breves = (f'''<section class="a2-sec a2-wrap" id="a2-breves">
    <div class="a2-sec-tete a2-apparait"><h2>En bref</h2><a class="a2-lien" href="breves.html">Toutes les brèves</a></div>
    <div class="a2-breves">{liste_breves}</div>
  </section>''' if len(breves) >= 3 else "")

    return f"""<!DOCTYPE html>
<html lang="fr" data-theme="">
<head>
  <meta charset="UTF-8"/>
  {CSP_META}
  <meta name="viewport" content="width=device-width, initial-scale=1.0"/>
  <meta name="description" content="Les Faits — Journal numérique français rédigé par IA. Juste les faits. Aucun parti pris."/>
  <meta property="og:title" content="Les Faits — Juste les faits. Aucun parti pris."/>
  <meta property="og:description" content="Journal numérique français rédigé par IA. Sans publicité. Sans actionnaires."/>
  <meta property="og:type" content="website"/>
  <meta property="og:url" content="https://lesfaits.info/"/>
  <meta property="og:image" content="https://lesfaits.info/assets/images/og-home.jpg"/>
  <meta property="og:image:width" content="1200"/>
  <meta property="og:image:height" content="630"/>
  <meta name="twitter:card" content="summary_large_image"/>
  <meta name="twitter:title" content="Les Faits — Juste les faits. Aucun parti pris."/>
  <meta name="twitter:description" content="Journal numérique français rédigé par IA. Sans publicité. Sans actionnaires."/>
  <meta name="twitter:image" content="https://lesfaits.info/assets/images/og-home.jpg"/>
  <link rel="canonical" href="https://lesfaits.info/"/>
  <link rel="alternate" type="application/rss+xml" title="Les Faits — RSS" href="/feed.xml"/>
  <title>Les Faits — Juste les faits. Aucun parti pris.</title>
  <base href="/"/>
  <link rel="stylesheet" href="/src/style.css?v=8"/>
  {FAVICON_LINKS}
  {_DARK_INIT_HEAD}
  <style>{_A2_CSS}</style>
</head>
<body class="a2">
{BURGER_HTML}
<header class="a2-entete">
  <a class="a2-logo" href="index.html" aria-label="Les Faits, accueil">lesfaits<span class="a2-point"></span></a>
  <div class="a2-menu">{menu}</div>
  <div class="a2-actions">
    <a class="a2-rond" href="recherche.html" aria-label="Rechercher un article"><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/></svg></a>
    {DARK_TOGGLE}
    {BURGER_BTN}
  </div>
</header>

<main id="contenu">
  <section class="a2-hero a2-wrap">
    <div>
      <div class="a2-surtitre"><span class="{point_pub}"></span><span>Dernière publication : {derniere}</span></div>
      <h1>Toute l’actualité. <span class="a2-acc">L’essentiel. En 2 minutes.</span></h1>
      <p class="a2-chapo">Les faits, leur contexte et les sources pour les vérifier. Un journal français rédigé par intelligence artificielle.</p>
      <div class="a2-cta">
        <a class="a2-btn a2-btn-g" href="#a2-une">À la une <span class="a2-fl">↓</span></a>
        <a class="a2-lien" href="methode.html">Comment on travaille</a>
      </div>
      <div class="a2-preuves">
        <div class="a2-preuve"><b>{len(articles)}</b><span>articles publiés</span></div>
        <div class="a2-preuve"><b>0</b><span>publicité</span></div>
        <div class="a2-preuve"><b>0</b><span>actionnaire</span></div>
        <div class="a2-preuve"><b>{nb_sources_citees}</b><span>sources citées, toutes consultables</span></div>
      </div>
    </div>
    <aside class="a2-fil" aria-label="Dernières publications">
      <div class="a2-fil-tete a2-fil-pc"><span>Derniers articles</span><a href="archive.html">Tout voir</a></div>
      <div class="a2-fil-pc">{fil_pc}</div>
      <div class="a2-fil-tete a2-fil-tete-tel"><span>{titre_tel}</span><a href="{'breves.html' if len(breves) >= 3 else 'archive.html'}">Tout voir</a></div>
      <div class="a2-fil-tel">{fil_tel}</div>
      <a class="a2-defiler" href="#a2-une">Défiler vers la une <span aria-hidden="true">↓</span></a>
    </aside>
  </section>

  <section class="a2-sec a2-wrap" id="a2-une">
    <div class="a2-sec-tete a2-apparait"><h2>À la une</h2><p>Les sujets les mieux sourcés du moment, choisis pour leur importance et non pour le clic.</p></div>
    <div class="a2-bento a2-apparait">{une}<div class="a2-cote">{minis}</div></div>
  </section>

  <section class="a2-sec a2-wrap" id="a2-articles">
    <div class="a2-sec-tete a2-apparait"><h2>Derniers articles</h2><a class="a2-lien" href="archive.html">Tous les articles</a></div>
    <div class="a2-puces" role="group" aria-label="Filtrer par rubrique">{puces}</div>
    <div class="a2-grille" id="a2-grille">{cartes}</div>
    <div class="a2-plus"><button id="a2-plus" type="button">Voir plus d'articles</button></div>
  </section>

  <section class="a2-sec">
    <div class="a2-sombre a2-apparait">
      <h2>Un journal construit sur <span class="a2-acc">une seule règle.</span></h2>
      <p class="a2-intro">Pas d'opinion, pas de conclusion politique. Chaque affirmation est attribuée à sa source, et une personne répond de chaque erreur.</p>
      <div class="a2-regles">
        <div class="a2-regle"><b>0</b><h3>Opinion</h3><p>Aucun éditorialiste, aucune tribune, aucun article d'humeur.</p></div>
        <div class="a2-regle"><b>3 à 5</b><h3>Sources par article</h3><p>Au moins une source primaire ou deux secondaires indépendantes.</p></div>
        <div class="a2-regle"><b>Tous</b><h3>Les camps</h3><p>Chaque article cartographie la position des acteurs, sans trancher.</p></div>
        <div class="a2-regle"><b>1</b><h3>Personne qui répond</h3><p>En cas d'erreur, c'est un humain qui corrige, publiquement.</p></div>
      </div>
      <a class="a2-lien" href="methode.html">Lire notre méthode complète</a>
    </div>
  </section>

  {bloc_breves}

  <div class="a2-nl">{_build_newsletter_section()}</div>
</main>

<div class="a2-pied">{_build_footer()}</div>
{_A2_JS}
{_DARK_MODE_JS}
{_ANALYTICS_JS}
</body>
</html>"""

# ══════════════════════════════════════════════════════════════════════════════
# PAGES CATÉGORIES
# ══════════════════════════════════════════════════════════════════════════════

CAT_LABELS = {
    "science":       "Science",
    "economie":      "Économie",
    "tech":          "Tech",
    "sante":         "Santé",
    "environnement": "Environnement",
    "societe":       "Société",
}

# Affichage MAJUSCULES avec accents (les slugs n'en ont pas : SOCIETE ≠ SOCIÉTÉ)
CAT_UPPER = {c: l.upper() for c, l in CAT_LABELS.items()}


def _cat_up(c: str) -> str:
    return CAT_UPPER.get(c, c.upper())


def _preuve_accueil(articles: list) -> str:
    """Sources RÉELLES de la dernière publication, lues dans sa page, pour la carte
    « preuve » de l'accueil (15/12). Rien d'inventé : page absente ou illisible →
    carte sans liste de sources. Ne lève jamais."""
    try:
        import html as _h
        a = articles[0]
        t = (ROOT / "articles" / f"{a['slug']}.html").read_text(encoding="utf-8")
        srcs = []
        for li in re.findall(r'<li id="source-\d+">(.*?)</li>', t, flags=re.S):
            nom = re.search(r"<cite>(.*?)</cite>", li, flags=re.S)
            tit = re.search(r"<em>(.*?)</em>", li, flags=re.S)
            if nom:
                srcs.append({"nom": _h.unescape(re.sub(r"<[^>]+>", "", nom.group(1))).strip(),
                             "titre": _h.unescape(re.sub(r"<[^>]+>", "", tit.group(1))).strip() if tit else ""})
        data = json.dumps({"slug": a["slug"], "sources": srcs}, ensure_ascii=False).replace("</", "<\\/")
        return f"<script>window.A4_PREUVE={data};</script>"
    except Exception:  # noqa: BLE001
        return ""


def build_accueil_v3(articles: list, articles_longs: list, main: dict, side: list) -> str:
    """Accueil « journal premium » (08/12/2026). Gabarit dans src/accueil-v3.html,
    articles lus en direct dans /data/articles.json. v2 reste disponible en sauvegarde."""
    v2 = build_accueil_v2(articles, articles_longs, main, side)
    tete = v2.split("<style>", 1)[0]
    gabarit = (ROOT / "src" / "accueil-v3.html").read_text(encoding="utf-8")
    style, corps = gabarit.split("__BODY_SPLIT__", 1)
    corps = corps.replace("__NEWSLETTER__", _build_newsletter_section())
    corps = corps.replace("__PREUVE__", _preuve_accueil(articles))
    return (tete + style + "\n</head>\n<body class=\"a3\">\n" + corps
            + "\n" + _ANALYTICS_JS + "\n</body>\n</html>\n")

def build_accueil_premium(articles: list, articles_longs: list, main: dict, side: list) -> str:
    """Accueil « premium » (21/12/2026, validé par Nahil sur /test/h4t8wq2n/).
    Même <head> que v2 (SEO, Open Graph, JSON-LD), corps rendu côté serveur par
    scripts/build_test_premium.py à partir de data/articles.json. La barre et le
    pied communs sont posés ensuite par unifier_pages.py. En cas d'échec on
    retombe sur v3 : l'accueil ne doit jamais disparaître."""
    try:
        import importlib.util as _u
        _sp = _u.spec_from_file_location("build_test_premium", ROOT / "scripts" / "build_test_premium.py")
        _m = _u.module_from_spec(_sp); _sp.loader.exec_module(_m)
        style, corps = _m.accueil(_build_newsletter_section())
    except Exception as e:
        print(f"  [ACCUEIL] premium non construit ({e}) — repli sur v3")
        return build_accueil_v3(articles, articles_longs, main, side)
    tete = build_accueil_v2(articles, articles_longs, main, side).split("<style>", 1)[0]
    return (tete + "<style>" + style + "</style>\n</head>\n<body class=\"a3 premium\">\n" + corps
            + "\n" + _ANALYTICS_JS + "\n</body>\n</html>\n")

def build_search_json(articles: list):
    """Génère data/search.json pour la recherche côté client."""
    results = [
        {"slug": a["slug"], "titre": a["titre"], "categorie": a.get("categorie",""),
         "date": a.get("date",""), "excerpt": (" ".join(a["resume"]) if isinstance(a.get("resume"), list) else a.get("resume",""))[:180],
         "image_keyword": a.get("image_keyword", "")}
        for a in articles
    ]
    (DATA / "search.json").write_text(json.dumps(results, ensure_ascii=False), encoding="utf-8")
    print(f"  ✓ search.json mis à jour ({len(results)} articles)")


def build_sitemap(articles: list):
    """Génère sitemap.xml dynamique avec tous les articles."""
    today = datetime.now().strftime("%Y-%m-%d")
    static_urls = [
        (f"{BASE_URL}/", "1.0", "daily"),
        (f"{BASE_URL}/archive.html", "0.8", "daily"),
        (f"{BASE_URL}/breves.html", "0.7", "daily"),
        (f"{BASE_URL}/methode.html", "0.6", "monthly"),
        (f"{BASE_URL}/a-propos.html", "0.5", "monthly"),
        # mentions-legales, cgu et confidentialite sont volontairement en
        # <meta robots="noindex"> : les déclarer ici revenait à dire à Google
        # « indexe ces pages » pendant qu'elles répondent « ne m'indexe pas »
        # (constat 29/07). Un sitemap ne doit lister que des pages indexables.
        (f"{BASE_URL}/contact.html", "0.4", "monthly"),
        (f"{BASE_URL}/corrections.html", "0.4", "weekly"),
        (f"{BASE_URL}/recherche.html", "0.3", "monthly"),
    ]
    for cat in ("societe", "science", "economie", "tech", "sante", "environnement"):
        static_urls.append((f"{BASE_URL}/categories/{cat}.html", "0.7", "daily"))

    urls = "\n".join(
        f"  <url><loc>{loc}</loc><lastmod>{today}</lastmod><changefreq>{freq}</changefreq><priority>{prio}</priority></url>"
        for loc, prio, freq in static_urls
    )
    art_urls = "\n".join(
        f"  <url><loc>{BASE_URL}/articles/{a['slug']}.html</loc><lastmod>{today}</lastmod><changefreq>monthly</changefreq><priority>0.9</priority></url>"
        for a in articles
    )
    xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"
        xmlns:news="http://www.google.com/schemas/sitemap-news/0.9">
{urls}
{art_urls}
</urlset>"""
    (ROOT / "sitemap.xml").write_text(xml, encoding="utf-8")
    # Mettre à jour robots.txt
    (ROOT / "robots.txt").write_text(
        f"User-agent: *\nAllow: /\n\nSitemap: {BASE_URL}/sitemap.xml\n",
        encoding="utf-8"
    )
    print(f"  ✓ sitemap.xml généré ({len(articles)} articles) + robots.txt")


def build_feed_xml(articles: list):
    """Génère feed.xml (RSS 2.0) pour les 20 derniers articles."""
    base = BASE_URL
    now  = datetime.now().strftime("%a, %d %b %Y %H:%M:%S +0000")

    def escape(s):
        return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")

    items = []
    for a in articles[:20]:
        slug    = a["slug"]
        titre   = escape(a["titre"])
        resume  = escape(" ".join(a["resume"]) if isinstance(a.get("resume"), list) else a.get("resume", ""))
        cat     = escape(a.get("categorie", ""))
        url     = f"{base}/articles/{slug}.html"
        img     = f"{base}/assets/images/{_slug_ascii(slug)}.jpg"
        # date RFC-822 approximative (on utilise now pour les anciens articles sans timezone)
        items.append(f"""  <item>
    <title>{titre}</title>
    <link>{url}</link>
    <guid isPermaLink="true">{url}</guid>
    <description>{resume}</description>
    <category>{cat}</category>
    <enclosure url="{img}" type="image/jpeg" length="0"/>
    <pubDate>{now}</pubDate>
  </item>""")

    xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom">
<channel>
  <title>Les Faits</title>
  <link>{base}/</link>
  <description>Journal numérique français rédigé par IA. Juste les faits. Aucun parti pris.</description>
  <language>fr</language>
  <lastBuildDate>{now}</lastBuildDate>
  <atom:link href="{base}/feed.xml" rel="self" type="application/rss+xml"/>
  <image>
    <url>{base}/assets/images/og-default.jpg</url>
    <title>Les Faits</title>
    <link>{base}/</link>
  </image>
{chr(10).join(items)}
</channel>
</rss>"""
    (ROOT / "feed.xml").write_text(xml, encoding="utf-8")
    print(f"  ✓ feed.xml généré ({min(len(articles),20)} items)")


def build_category_pages():
    """Génère categories/[cat].html pour chaque catégorie."""
    articles = load_index()
    cats_dir = ROOT / "categories"
    cats_dir.mkdir(exist_ok=True)

    # Catégories avec articles suffisants pour la nav (seuil : 1 article minimum)
    cats_actives = {c for c, l in CAT_LABELS.items() if any(a.get("categorie") == c for a in articles)}

    for cat, label in CAT_LABELS.items():
        arts = [a for a in articles if a.get("categorie") == cat]

        if arts:
            cards_html = "\n".join(f"""
        <a class="card3" href="articles/{a['slug']}.html">
          <img class="card3__img" src="assets/images/{_slug_ascii(a['slug'])}-480.webp" alt="{_esc(a['titre'])}" loading="lazy">
          <div class="card3__body">
            <span class="cat cat--{cat}">{label.upper()}</span>
            <h3 class="title-sm">{_esc(a['titre'])}</h3>
            <div class="meta" style="margin-top:10px">
              <span class="meta__src">{a['nb_sources']} sources</span>
              <span class="meta__sep">·</span><span>{a['date'].partition(',')[0]}<span class="meta__h">{''.join(a['date'].partition(',')[1:])}</span></span>{_fmt_badge(a)}
            </div>
          </div>
        </a>""" for a in arts)
            count_txt = f'{len(arts)} article{"s" if len(arts) > 1 else ""}'
        else:
            # Page vide : état élégant avec prochaine publication
            cards_html = f"""
        <div style="grid-column:1/-1;text-align:center;padding:80px 24px">
          <div style="font-size:3rem;margin-bottom:24px;opacity:.3">◎</div>
          <h2 style="font-size:1.3rem;font-weight:600;margin-bottom:12px;color:var(--ink)">
            Rubrique en cours d'alimentation
          </h2>
          <p style="color:var(--muted);max-width:420px;margin:0 auto 32px;line-height:1.7">
            Les premiers articles <strong>{label}</strong> seront publiés lors du prochain cycle éditorial.
            Le pipeline génère de nouveaux contenus chaque matin à 07h00 et chaque soir à 18h30.
          </p>
          <a href="/" style="display:inline-block;padding:10px 24px;background:var(--blue);
             color:#fff;border-radius:4px;text-decoration:none;font-size:.9rem;font-weight:600">
            ← Retour à l'accueil
          </a>
        </div>"""
            count_txt = "Bientôt disponible"

        # Nav rubriques — n'affiche que celles avec du contenu (+ la courante toujours visible)
        nav_links = "\n".join(
            f'<a href="categories/{c}.html" style="{"font-weight:700;color:var(--blue)" if c == cat else "color:var(--muted)" if c not in cats_actives else ""}">{l}</a>'
            for c, l in CAT_LABELS.items()
        )

        html = f"""<!DOCTYPE html>
<html lang="fr" data-theme="">
<head>
  <meta charset="UTF-8"/>
  {CSP_META}
  <meta name="viewport" content="width=device-width, initial-scale=1.0"/>
  <meta name="description" content="Les Faits — Rubrique {label}. Juste les faits. Aucun parti pris."/>
  <link rel="alternate" type="application/rss+xml" title="Les Faits — RSS" href="/feed.xml"/>
  <title>{label} — Les Faits</title>
  <!-- Les 6 pages catégories n'avaient ni canonical ni balises Open Graph
       (constat 29/07) : partagées sur un réseau social, elles n'affichaient
       aucun aperçu, et les moteurs n'avaient pas d'URL de référence pour des
       pages pourtant centrales dans la navigation. -->
  <link rel="canonical" href="{BASE_URL}/categories/{cat}.html"/>
  <meta property="og:type" content="website"/>
  <meta property="og:site_name" content="Les Faits"/>
  <meta property="og:locale" content="fr_FR"/>
  <meta property="og:title" content="{label} — Les Faits"/>
  <meta property="og:description" content="Toute l'actualité {label} de Les Faits. Juste les faits. Aucun parti pris."/>
  <meta property="og:url" content="{BASE_URL}/categories/{cat}.html"/>
  <meta property="og:image" content="{BASE_URL}/assets/images/og-home.jpg"/>
  <meta name="twitter:card" content="summary_large_image"/>
  <meta name="twitter:title" content="{label} — Les Faits"/>
  <meta name="twitter:description" content="Toute l'actualité {label} de Les Faits."/>
  <meta name="twitter:image" content="{BASE_URL}/assets/images/og-home.jpg"/>
  <base href="/"/>
  <link rel="stylesheet" href="/src/style.css?v=8"/>
  {FAVICON_LINKS}
  {_DARK_INIT_HEAD}
</head>
<body>
{BURGER_HTML}
<header class="header">
  <div class="header__inner">
    <a href="index.html" class="brand">
      {BRAND_ICON}<div class="brand__logotype"><span class="fact">les</span><span class="uel">faits</span></div>
    </a>
    <div class="header__search">
      <input type="search" class="header__search-input" aria-label="Rechercher un article" placeholder="Rechercher…" autocomplete="off" onkeydown="if(event.key==='Enter'&&this.value.trim())window.location=(document.querySelector('base').href)+'recherche.html?q='+encodeURIComponent(this.value.trim())"/>
    </div>
    {HEADER_NAV_DESKTOP}
    {DARK_TOGGLE}
    {BURGER_BTN}
  </div>
</header>

<main style="max-width:1200px;margin:60px auto;padding:0 24px">
  <div style="margin-bottom:32px;border-bottom:1px solid var(--rule);padding-bottom:24px">
    <span style="font-size:.8rem;font-weight:700;letter-spacing:.1em;color:var(--muted);text-transform:uppercase">Rubrique</span>
    <h1 style="font-size:2.4rem;font-weight:700;margin:8px 0 4px">{label}</h1>
    <p style="color:var(--muted);font-size:.9rem">{count_txt}</p>
  </div>
  <nav style="display:flex;gap:24px;margin-bottom:48px;flex-wrap:wrap;font-size:.9rem">
    {nav_links}
  </nav>
  <div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(280px,1fr));gap:24px">
    {cards_html}
  </div>
</main>

{_build_newsletter_section()}

{_build_footer()}
{_DARK_MODE_JS}
{_ANALYTICS_JS}
</body>
</html>"""

        (cats_dir / f"{cat}.html").write_text(html, encoding="utf-8")

    print(f"  ✓ {len(CAT_LABELS)} pages catégories générées dans categories/")


# ══════════════════════════════════════════════════════════════════════════════
# INDEX JSON
# ══════════════════════════════════════════════════════════════════════════════

def load_index() -> list:
    if INDEX_JSON.exists():
        return json.loads(INDEX_JSON.read_text(encoding="utf-8"))
    return []

def load_published() -> set:
    if PUBLISHED.exists():
        return set(json.loads(PUBLISHED.read_text(encoding="utf-8")))
    return set()

def save_published(ids: set):
    PUBLISHED.write_text(json.dumps(list(ids), ensure_ascii=False), encoding="utf-8")


def build_archive_page():
    """Génère archive.html — liste complète des articles groupés par mois."""
    articles = load_index()
    if not articles:
        return

    CAT_LABELS = {
        "science": "Science", "economie": "Économie", "tech": "Tech",
        "sante": "Santé", "environnement": "Environnement", "societe": "Société",
    }

    # Grouper par mois (clé : "juin 2026")
    from collections import defaultdict
    par_mois = defaultdict(list)
    for a in articles:
        parts = a.get("date", "").split()
        key = f"{parts[1]} {parts[2].rstrip(',')}" if len(parts) >= 3 else "Inconnu"
        par_mois[key].append(a)

    # Ordre chronologique inverse des mois
    def _mois_sort(k):
        MOIS = ["janvier","février","mars","avril","mai","juin",
                "juillet","août","septembre","octobre","novembre","décembre"]
        parts = k.split()
        try:
            return int(parts[1]) * 100 + (MOIS.index(parts[0]) + 1)
        except Exception:
            return 0

    mois_tries = sorted(par_mois.keys(), key=_mois_sort, reverse=True)

    sections = ""
    for mois in mois_tries:
        arts = par_mois[mois]
        rows = ""
        for a in arts:
            cat = a.get("categorie", "societe")
            label = CAT_LABELS.get(cat, cat.capitalize())
            resume = a.get("resume", "")
            if isinstance(resume, list):
                resume = resume[0] if resume else ""
            img_src = f"assets/images/{_slug_ascii(a['slug'])}-480.webp"
            rows += f"""
    <a class="archive-row" href="articles/{a['slug']}.html" style="display:grid;grid-template-columns:80px 1fr;gap:12px 20px;padding:16px 0;border-bottom:1px solid var(--rule);align-items:start;text-decoration:none;color:inherit">
      <img src="{img_src}" alt="{_esc(a['titre'])}" style="width:80px;height:54px;object-fit:cover;border-radius:4px;background:var(--light)" loading="lazy" onerror="this.style.display='none'"/>
      <div>
        <span class="cat cat--{cat}" style="display:inline-block;font-size:10px;font-weight:700;letter-spacing:.06em;margin-bottom:4px">{label.upper()}</span>
        <div style="font-weight:600;color:var(--ink);line-height:1.4;font-size:1rem">{_esc(a['titre'])}</div>
        <p style="margin:4px 0 0;font-size:.85rem;color:var(--muted);line-height:1.5">{_esc(resume[:120])}{'…' if len(resume)>120 else ''}</p>
        <span style="font-size:.75rem;color:var(--muted);margin-top:4px;display:block">{a.get('date','').split(',')[0]} · {a.get('nb_sources',0)} sources</span>
      </div>
    </a>"""

        sections += f"""
  <section style="margin-bottom:48px">
    <h2 style="font-size:.75rem;font-weight:700;letter-spacing:.12em;text-transform:uppercase;color:var(--muted);border-bottom:2px solid var(--blue);padding-bottom:8px;margin-bottom:0">{mois.capitalize()} · {len(arts)} article{"s" if len(arts)>1 else ""}</h2>
    {rows}
  </section>"""

    html = f"""<!DOCTYPE html>
<html lang="fr" data-theme="">
<head>
  <meta charset="UTF-8"/>
  {CSP_META}
  <meta name="viewport" content="width=device-width, initial-scale=1.0"/>
  <meta name="description" content="Tous les articles publiés par Les Faits — journal numérique français rédigé par IA."/>
  <meta property="og:title" content="Tous les articles — Les Faits"/>
  <meta property="og:description" content="Tous les articles publiés par Les Faits — journal numérique français rédigé par IA."/>
  <meta property="og:type" content="website"/>
  <meta property="og:url" content="https://lesfaits.info/archive.html"/>
  <meta property="og:image" content="https://lesfaits.info/assets/images/og-default.jpg"/>
  <meta name="twitter:card" content="summary_large_image"/>
  <meta name="twitter:image" content="https://lesfaits.info/assets/images/og-default.jpg"/>
  <link rel="canonical" href="https://lesfaits.info/archive.html"/>
  <title>Tous les articles — Les Faits</title>
  <base href="/"/>
  <link rel="stylesheet" href="/src/style.css?v=8"/>
  {FAVICON_LINKS}
  <script>(function(){{var s=localStorage.getItem('theme'),d=false;document.documentElement.setAttribute('data-theme',d?'dark':'light');}})();</script>
</head>
<body>
{BURGER_HTML}
<header class="header">
  <div class="header__inner">
    <a href="index.html" class="brand">{BRAND_ICON}<div class="brand__logotype"><span class="fact">les</span><span class="uel">faits</span></div></a>
    <div class="header__search">
      <input type="search" class="header__search-input" aria-label="Rechercher un article" placeholder="Rechercher…" autocomplete="off" onkeydown="if(event.key==='Enter'&&this.value.trim())window.location=(document.querySelector('base').href)+'recherche.html?q='+encodeURIComponent(this.value.trim())"/>
    </div>
    {HEADER_NAV_DESKTOP}
    <button class="dark-toggle" id="dark-toggle" aria-label="Mode sombre" title="Mode sombre">🌙</button>
    <button class="burger" id="burger" aria-label="Menu" onclick="toggleMenu()"><span></span><span></span><span></span></button>
  </div>
</header>

<main class="wrap" style="max-width:860px;margin:48px auto;padding:0 20px 80px">
  <nav aria-label="Fil d'Ariane" style="font-size:13px;color:var(--muted);margin-bottom:32px">
    <a href="index.html" style="color:var(--muted)">Accueil</a>
    <span style="margin:0 6px">›</span>
    <span>Tous les articles</span>
  </nav>
  <h1 style="font-family:var(--font-serif,Georgia,serif);font-size:2rem;margin-bottom:4px">Tous les articles</h1>
  <p style="color:var(--muted);font-size:14px;margin-bottom:48px">{len(articles)} articles publiés</p>
  {sections}
  <div style="text-align:center;margin-top:8px">
    <button id="archive-more" type="button" style="display:none;padding:12px 32px;background:var(--blue);color:#fff;border:none;border-radius:4px;font-weight:600;font-size:.95rem;cursor:pointer">Voir plus d'articles</button>
  </div>
  <script>
  (function(){{
    var PAGE=40, rows=Array.prototype.slice.call(document.querySelectorAll('.archive-row')), shown=PAGE;
    var btn=document.getElementById('archive-more');
    function apply(){{
      rows.forEach(function(r,i){{r.style.display=i<shown?'grid':'none';}});
      document.querySelectorAll('main section').forEach(function(s){{
        var srows=s.querySelectorAll('.archive-row'),vis=false;
        for(var k=0;k<srows.length;k++){{if(srows[k].style.display!=='none'){{vis=true;break;}}}}
        s.style.display=vis?'':'none';
      }});
      btn.style.display=shown<rows.length?'inline-block':'none';
      if(shown<rows.length)btn.textContent="Voir plus d'articles ("+(rows.length-shown)+" restants)";
    }}
    if(rows.length>PAGE){{btn.addEventListener('click',function(){{shown+=PAGE;apply();}});apply();}}
  }})();
  </script>
</main>

{_build_newsletter_section()}

{_build_footer()}
{_DARK_MODE_JS}
{_ANALYTICS_JS}
</body>
</html>"""

    ROOT = Path(__file__).parent.parent
    (ROOT / "archive.html").write_text(html, encoding="utf-8")
    print(f"  ✓ archive.html mis à jour ({len(articles)} articles)")

def _resume_texte(a: dict) -> str:
    """Chapeau d'une entrée d'index en texte plat. `resume` est une liste de
    phrases pour les articles et une liste d'UNE phrase pour les brèves, mais
    d'anciennes entrées le stockent en chaîne — les deux formes coexistent
    dans articles.json et il ne faut pas casser sur les anciennes."""
    r = a.get("resume") or ""
    return " ".join(str(p) for p in r) if isinstance(r, list) else str(r)


def _breves_recentes(exclure_slug: str = "", n: int = 3) -> list[dict]:
    """Les n brèves les plus récentes, hors `exclure_slug`.

    Sert les blocs « EN BREF » de l'accueil et des pages article. Renvoie une
    liste éventuellement plus courte que n — l'appelant DOIT prévoir le repli :
    au 03/08 le corpus n'en compte que 4, et un bloc à moitié vide serait pire
    que l'ancien bloc « À lire aussi ».
    """
    return [a for a in load_index()
            if a.get("format") == "breve" and a.get("slug") != exclure_slug][:n]


def build_breves_page():
    """Génère breves.html — le fil des brèves, du plus récent au plus ancien.

    Rubrique à part entière et non catégorie : le format est ORTHOGONAL aux six
    catégories (une brève est aussi bien « santé » que « économie »). D'où une
    page dédiée plutôt qu'une septième entrée dans `CAT_LABELS`, qui aurait
    cassé le quota par catégorie de la sélection et la palette de couleurs.

    Présentation en fil compact, sans image : une brève tient en 150 mots, la
    donner à lire directement dans la liste vaut mieux qu'une vignette qui
    oblige à cliquer pour découvrir qu'il n'y a que six phrases.
    """
    breves = [a for a in load_index() if a.get("format") == "breve"]

    rows = "\n".join(f"""
    <a class="breve-row" href="articles/{a['slug']}.html">
      <div class="breve-row__meta">
        <span class="cat cat--{a['categorie']}">{_cat_up(a['categorie'])}</span>
        <span class="breve-row__date">{_esc(a.get('date', '').split(',')[0])}</span>
      </div>
      <div>
        <h2 class="breve-row__titre">{_esc(a['titre'])}</h2>
        <p class="breve-row__resume">{_esc(_resume_texte(a))}</p>
        <span class="breve-row__src">{a.get('nb_sources', 0)} sources · {a.get('nb_mots', 0)} mots</span>
      </div>
    </a>""" for a in breves)

    vide = """
    <p style="color:var(--muted);font-size:15px;line-height:1.7">
      Aucune brève publiée pour l'instant. Les brèves paraissent au fil des
      créneaux de publication, deux fois par jour.
    </p>"""

    html = f"""<!DOCTYPE html>
<html lang="fr" data-theme="">
<head>
  <meta charset="UTF-8"/>
  {CSP_META}
  <meta name="viewport" content="width=device-width, initial-scale=1.0"/>
  <meta name="description" content="Les brèves de Les Faits : le fait du jour, établi et sourcé, en 150 mots. Sans mise en perspective ni analyse."/>
  <meta property="og:title" content="Brèves — Les Faits"/>
  <meta property="og:description" content="Le fait du jour, établi et sourcé, en 150 mots."/>
  <meta property="og:type" content="website"/>
  <meta property="og:url" content="https://lesfaits.info/breves.html"/>
  <meta property="og:image" content="https://lesfaits.info/assets/images/og-default.jpg"/>
  <meta name="twitter:card" content="summary_large_image"/>
  <meta name="twitter:image" content="https://lesfaits.info/assets/images/og-default.jpg"/>
  <link rel="canonical" href="https://lesfaits.info/breves.html"/>
  <title>Brèves — Les Faits</title>
  <base href="/"/>
  <link rel="stylesheet" href="/src/style.css?v=8"/>
  {FAVICON_LINKS}
  <script>(function(){{var s=localStorage.getItem('theme'),d=false;document.documentElement.setAttribute('data-theme',d?'dark':'light');}})();</script>
</head>
<body>
{BURGER_HTML}
<header class="header">
  <div class="header__inner">
    <a href="index.html" class="brand">{BRAND_ICON}<div class="brand__logotype"><span class="fact">les</span><span class="uel">faits</span></div></a>
    <div class="header__search">
      <input type="search" class="header__search-input" aria-label="Rechercher un article" placeholder="Rechercher…" autocomplete="off" onkeydown="if(event.key==='Enter'&&this.value.trim())window.location=(document.querySelector('base').href)+'recherche.html?q='+encodeURIComponent(this.value.trim())"/>
    </div>
    {HEADER_NAV_DESKTOP}
    <button class="dark-toggle" id="dark-toggle" aria-label="Mode sombre" title="Mode sombre">🌙</button>
    <button class="burger" id="burger" aria-label="Menu" onclick="toggleMenu()"><span></span><span></span><span></span></button>
  </div>
</header>

<main class="wrap" style="max-width:760px;margin:48px auto;padding:0 20px 80px">
  <nav aria-label="Fil d'Ariane" style="font-size:13px;color:var(--muted);margin-bottom:32px">
    <a href="index.html" style="color:var(--muted)">Accueil</a>
    <span style="margin:0 6px">›</span>
    <span>Brèves</span>
  </nav>
  <h1 style="font-family:var(--font-serif,Georgia,serif);font-size:2rem;margin-bottom:8px">Brèves</h1>
  <p style="color:var(--muted);font-size:14px;line-height:1.7;margin-bottom:40px;max-width:60ch">
    Le fait du jour, établi et sourcé, en 150 mots — sans mise en perspective
    ni analyse. Une brève suit exactement le même protocole de vérification
    qu'un article : trois sources minimum, au moins une source primaire ou deux
    sources secondaires indépendantes, et le même fact-check avant publication.
    Elle est plus courte, jamais moins vérifiée.
    <a href="methode.html" style="color:var(--blue)">Notre méthode</a>.
  </p>
  <p style="color:var(--muted);font-size:13px;margin-bottom:24px">{len(breves)} brève{'s' if len(breves) > 1 else ''} publiée{'s' if len(breves) > 1 else ''}</p>
  {rows if breves else vide}
</main>

{_build_newsletter_section()}

{_build_footer()}
{_DARK_MODE_JS}
{_ANALYTICS_JS}
</body>
</html>"""

    (ROOT / "breves.html").write_text(html, encoding="utf-8")
    print(f"  ✓ breves.html généré ({len(breves)} brèves)")


def build_favoris_page():
    """Génère favoris.html — les favoris étant stockés en localStorage (par
    navigateur, sans compte utilisateur), la page ne peut pas être pré-rendue
    côté serveur : elle charge data/articles.json et filtre côté client."""
    CAT_UPPER_JS = json.dumps(CAT_UPPER, ensure_ascii=False)
    html = f"""<!DOCTYPE html>
<html lang="fr" data-theme="">
<head>
  <meta charset="UTF-8"/>
  {CSP_META}
  <meta name="viewport" content="width=device-width, initial-scale=1.0"/>
  <meta name="description" content="Vos articles favoris sur Les Faits — sauvegardés localement dans votre navigateur."/>
  <meta name="robots" content="noindex,follow"/>
  <meta property="og:title" content="Mes favoris — Les Faits"/>
  <meta property="og:description" content="Vos articles favoris sur Les Faits."/>
  <meta property="og:type" content="website"/>
  <meta property="og:url" content="https://lesfaits.info/favoris.html"/>
  <meta property="og:image" content="https://lesfaits.info/assets/images/og-default.jpg"/>
  <meta name="twitter:card" content="summary_large_image"/>
  <meta name="twitter:image" content="https://lesfaits.info/assets/images/og-default.jpg"/>
  <link rel="canonical" href="https://lesfaits.info/favoris.html"/>
  <title>Mes favoris — Les Faits</title>
  <base href="/"/>
  <link rel="stylesheet" href="/src/style.css?v=8"/>
  {FAVICON_LINKS}
  {_DARK_INIT_HEAD}
</head>
<body>
{BURGER_HTML}
<header class="header">
  <div class="header__inner">
    <a href="index.html" class="brand">{BRAND_ICON}<div class="brand__logotype"><span class="fact">les</span><span class="uel">faits</span></div></a>
    <div class="header__search">
      <input type="search" class="header__search-input" aria-label="Rechercher un article" placeholder="Rechercher…" autocomplete="off" onkeydown="if(event.key==='Enter'&&this.value.trim())window.location=(document.querySelector('base').href)+'recherche.html?q='+encodeURIComponent(this.value.trim())"/>
    </div>
    {HEADER_NAV_DESKTOP}
    {DARK_TOGGLE}
    {BURGER_BTN}
  </div>
</header>

<main class="wrap" style="max-width:860px;margin:48px auto;padding:0 20px 80px">
  <nav aria-label="Fil d'Ariane" style="font-size:13px;color:var(--muted);margin-bottom:32px">
    <a href="index.html" style="color:var(--muted)">Accueil</a>
    <span style="margin:0 6px">›</span>
    <span>Mes favoris</span>
  </nav>
  <h1 style="font-family:var(--font-serif,Georgia,serif);font-size:2rem;margin-bottom:4px">Mes favoris</h1>
  <p id="favoris-count" style="color:var(--muted);font-size:14px;margin-bottom:48px">Chargement…</p>
  <div id="favoris-list"></div>
  <div id="favoris-empty" style="display:none;text-align:center;padding:48px 0;color:var(--muted)">
    <p style="font-size:1rem;margin-bottom:8px">Vous n'avez encore aucun favori.</p>
    <p style="font-size:.9rem">Cliquez sur Favoris en bas d'un article pour l'ajouter ici — vos favoris sont enregistrés dans ce navigateur.</p>
  </div>
</main>

{_build_footer()}
{_DARK_MODE_JS}
{_ANALYTICS_JS}
<script>
(function(){{
  var favs = JSON.parse(localStorage.getItem('lesfaits_favs')||'[]');
  var countEl = document.getElementById('favoris-count');
  var listEl = document.getElementById('favoris-list');
  var emptyEl = document.getElementById('favoris-empty');
  if(!favs.length){{
    countEl.textContent = '0 article enregistré';
    emptyEl.style.display = 'block';
    return;
  }}
  fetch('data/articles.json').then(function(r){{return r.json();}}).then(function(articles){{
    var bySlug = {{}};
    articles.forEach(function(a){{bySlug[a.slug]=a;}});
    var found = favs.map(function(s){{return bySlug[s];}}).filter(Boolean);
    countEl.textContent = found.length + ' article' + (found.length>1?'s':'') + ' enregistré' + (found.length>1?'s':'');
    if(!found.length){{emptyEl.style.display='block';return;}}
    listEl.innerHTML = found.map(function(a){{
      var resume = Array.isArray(a.resume) ? (a.resume[0]||'') : (a.resume||'');
      var img = 'assets/images/'+a.slug.normalize('NFD').replace(/[\\u0300-\\u036f]/g,'')+'-480.webp';
      return '<a class="archive-row" href="articles/'+a.slug+'.html" style="display:grid;grid-template-columns:80px 1fr;gap:12px 20px;padding:16px 0;border-bottom:1px solid var(--rule);align-items:start;text-decoration:none;color:inherit">'
        +'<img src="'+img+'" alt="" style="width:80px;height:54px;object-fit:cover;border-radius:4px;background:var(--light)" loading="lazy" onerror="this.style.display=\\'none\\'"/>'
        +'<div><span class="cat cat--'+a.categorie+'" style="display:inline-block;font-size:10px;font-weight:700;letter-spacing:.06em;margin-bottom:4px">'+_cat_up_js(a.categorie)+'</span>'
        +'<div style="font-weight:600;color:var(--ink);line-height:1.4;font-size:1rem">'+escapeHtml(a.titre)+'</div>'
        +'<p style="margin:4px 0 0;font-size:.85rem;color:var(--muted);line-height:1.5">'+escapeHtml(resume.slice(0,120))+(resume.length>120?'…':'')+'</p>'
        +'<span style="font-size:.75rem;color:var(--muted);margin-top:4px;display:block">'+(a.date||'').split(',')[0]+' · '+(a.nb_sources||0)+' sources</span>'
        +'</div></a>';
    }}).join('');
  }});
  function escapeHtml(s){{return String(s).replace(/[&<>"']/g,function(c){{return {{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[c];}});}}
  function _cat_up_js(c){{var m={CAT_UPPER_JS};return (m[c]||c).toUpperCase();}}
}})();
</script>
</body>
</html>"""
    ROOT = Path(__file__).parent.parent
    (ROOT / "favoris.html").write_text(html, encoding="utf-8")
    print("  ✓ favoris.html généré")


def save_to_index(art: dict, date_pub: str):
    index = load_index()
    index = [a for a in index if a["slug"] != art["slug"]]
    index.insert(0, {
        "slug":      art["slug"],
        "titre":     art["titre"],
        "categorie": art["categorie"],
        "nb_sources":art["nb_sources"],
        "nb_mots":   art.get("nb_mots", 0),
        # "article" (500 mots, 4 sections) | "breve" (130 mots, le fait seul).
        # Absent des entrées antérieures au 02/08 : traiter l'absence comme
        # "article", c'est ce qu'elles étaient toutes.
        "format":    art.get("format", "article"),
        "date":      date_pub,
        "resume":    art["resume"],
        "image_keyword": art.get("image_keyword", ""),
        # Suivi fiabilité : conforme_du_premier_coup / corrige_automatiquement /
        # non_verifie / erreur_verification (jamais a_corriger_manuellement ici)
        "statut_verification": art.get("statut_verification", "non_verifie"),
    })
    INDEX_JSON.write_text(json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8")


# ══════════════════════════════════════════════════════════════════════════════
# ORCHESTRATION
# ══════════════════════════════════════════════════════════════════════════════

def audit_matiere(sources: list[dict], snippet_len: int = 950) -> dict:
    """Mesure la RICHESSE DOCUMENTAIRE, pas le volume de caractères.

    Constat (revue externe du 31/07) : `BUDGET_MATIERE` compte des caractères,
    or trois dépêches disant « le chômage baisse / diminue / recule » font
    3 000 caractères pour UN fait, tandis que NASA + ESA + Nature + CNRS font
    2 500 caractères pour quinze faits différents. Le second corpus produit un
    bien meilleur article, et l'ancien compteur les jugeait équivalents —
    pire, il préférait le premier.

    On mesure donc trois choses, sans aucun appel LLM :
      - `faits_distincts` : 5-grammes distincts sur l'ensemble du corpus. Deux
        sources qui reformulent la même phrase partagent leurs 5-grammes et ne
        comptent qu'une fois ; deux sources qui apportent des faits différents
        s'additionnent.
      - `redondance` : part des 5-grammes déjà vus dans une source précédente.
        Proche de 1 = un corpus d'échos, proche de 0 = des sources
        complémentaires.
      - `donnees_chiffrees` : valeurs numériques distinctes (avec leur unité),
        le marqueur le plus fiable d'une information propre à une source.

    Diagnostic seul pour l'instant : la fonction n'influence AUCUNE décision.
    La règle du projet est de mesurer un signal avant de s'en servir pour
    rejeter — c'est ce qui a évité deux faux garde-fous cette semaine.
    """
    def _cinq_grammes(txt: str) -> set:
        mots = re.findall(r"\w+", (txt or "").lower())
        return {" ".join(mots[i:i + 5]) for i in range(max(0, len(mots) - 4))}

    vus, redondants, total = set(), 0, 0
    for src in sources:
        g = _cinq_grammes((src.get("snippet") or "")[:snippet_len])
        total += len(g)
        redondants += len(g & vus)
        vus |= g

    chiffres = set()
    for src in sources:
        for m in re.finditer(r"\b\d[\d\s.,]*\s*(?:%|millions?|milliards?|€|euros?|"
                             r"km|kg|tonnes?|habitants?|cas|décès|ans|jours)\b",
                             (src.get("snippet") or "")[:snippet_len], re.I):
            chiffres.add(re.sub(r"\s+", " ", m.group(0).lower().strip()))

    return {
        "sources": len(sources),
        "faits_distincts": len(vus),
        "redondance": round(redondants / total, 2) if total else 0.0,
        "donnees_chiffrees": len(chiffres),
    }


# Deux sujets d'un même événement ne doivent pas occuper deux des 20 places
# d'un run. Seuil mesuré sur les titres réels du 20/08 : à 2 mots distinctifs
# partagés, 6 sujets écartés sur 35 et une une réellement variée ; à 1 mot, la
# moitié du vivier disparaît.
DIVERSITE_MOTS_COMMUNS = 2
_DIVERSITE_STOP = {"pour", "dans", "avec", "les", "des", "une", "que", "qui",
                   "sur", "plus", "son", "sont", "ont", "ete", "aux", "par",
                   "est", "apres", "leur", "cette", "deja", "entre", "contre",
                   "selon", "comme", "tout", "tous", "toute", "faire", "aussi"}


def _mots_distinctifs(titre: str) -> set[str]:
    """Mots > 4 lettres, sans accents, tronqués à 8 caractères.

    ⚠ La troncature absorbe les variantes singulier/pluriel — leçon du 26/07 :
    « néandertaliens » et « néandertalien » ne se rejoignaient pas en
    comparaison stricte. Elle ne rapproche PAS « antillais » d'« antilles »,
    limite connue et assumée : ce filtre ne prétend pas identifier un
    événement, seulement éviter d'empiler deux dépêches jumelles.
    """
    t = unicodedata.normalize("NFD", (titre or "").lower())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    return {w[:8] for w in re.findall(r"[a-z]+", t)
            if len(w) > 4 and w not in _DIVERSITE_STOP}


def _lot_entierement_juge_sans_source_precise(extra: list[dict], juge_max: int) -> bool:
    """True seulement si le juge a examiné tout le lot attendu et n'a trouvé
    aucune source traitant le sujet précis. Un jugement interrompu en cours
    de lot (erreur API — voir `juger_pertinence_sources`) laisse des sources
    sans clé `_pertinence` du tout ; dans ce cas on retourne False plutôt que
    de rejeter un sujet jamais vraiment évalué (15/08, revue croisée — un
    ancien patch dupliquait cette logique dans run_pipeline_v3.py, couplé par
    une chaîne de caractères exacte au texte du print(), et a cassé `main`
    le jour où ce texte a changé)."""
    n_judged = sum(
        1 for s in extra
        if s.get("_pertinence") in {"pertinente", "generale", "hors_sujet"}
    )
    expected_judged = min(juge_max, len(extra))
    return expected_judged > 0 and n_judged >= expected_judged


def _vision_du_juge(fenetre: list[dict]) -> dict:
    """Ce que le juge a réellement sous les yeux. Mesure seule (13/12).

    Une source de presse protégée n'arrive au juge qu'avec son titre ou le
    résumé du moteur : il ne peut pas confirmer qu'elle traite le sujet précis.
    Si les sources « au même événement » sont presque toutes courtes, le rejet
    « 1 seule source pertinente » vient de là, pas de leur absence."""
    def _court(s):
        return len(str(s.get("snippet") or "")) < 500
    meme = [s for s in fenetre if s.get("_meme_fait") or s.get("_reprise_veille")]
    return {"jugees": len(fenetre),
            "courtes": sum(1 for s in fenetre if _court(s)),
            "meme_fait": len(meme),
            "courtes_meme_fait": sum(1 for s in meme if _court(s))}


def _fenetre_du_juge(extra: list[dict]) -> list[dict]:
    """Ordonne `extra` pour que les documents candidats au MÊME ÉVÉNEMENT
    entrent dans la fenêtre du juge de pertinence.

    06/12 — MESURÉ sur le run du 06/12 (07h26 UTC) : 36 sujets, 23 rejetés
    avant génération sur « 0 ou 1 source traite le sujet précis », alors que la
    recherche rendait 35 à 77 sources par sujet. Le juge ne note que les
    `JUGE_SOURCES_MAX` premières, et elles étaient triées par QUALITÉ DE DOMAINE : avec
    20 à 47 primaires par sujet (pages institutionnelles des axes
    documentaires), 35 sujets sur 36 n'ont soumis AUCUNE source de presse au
    juge. Les documents qui portent sur l'événement — repérés gratuitement par
    `_meme_fait` à la recherche, ou fournis par la veille — arrivaient en queue
    et n'étaient jamais jugés. Le rejet « lot entièrement jugé » portait donc
    sur un lot qui ne contenait pas les candidats.

    Ce n'est PAS un assouplissement : aucun seuil ne change, le juge reste seul
    à décider ce qui est PERTINENTE, et aucune source n'est retirée. On choisit
    seulement QUELS documents il lit : les candidats à l'événement d'abord
    (dans l'ordre de qualité), puis le reste dans l'ordre de qualité.
    Tri stable : l'ordre de qualité déjà appliqué par l'appelant est conservé
    à l'intérieur de chaque groupe.
    """
    # `_presse_lue` (22/12) : `_meme_fait` ne compare que les TITRES. L'article
    # d'Euronews sur le missile de Zelensky, lu en entier et couvrant tout le
    # sujet, partageait moins de deux mots de titre et n'était jamais jugé.
    def _candidat(s):
        return s.get("_meme_fait") or s.get("_reprise_veille") or s.get("_presse_lue")
    candidats = [s for s in extra if _candidat(s)]
    if not candidats:
        return list(extra)
    # LUES D'ABORD (22/12) : 21 sujets sur 63 rejetés après génération pour
    # « source non lue ». Sur dix rejoués, sept avaient une page ouverte qui
    # racontait le fait (Euronews, La Croix, Courrier international…), classée
    # derrière dix articles payants dont on ne reçoit que le titre.
    candidats.sort(key=lambda s: -(s.get("_lue") or 0))
    autres = [s for s in extra if not _candidat(s)]
    return candidats + autres


# ── DOUBLON D'UN ARTICLE DÉJÀ PUBLIÉ, VU AVANT GÉNÉRATION (14/12) ────────────
# Run du 14/12 après-midi : « 2,8 milliards d'objets : le quatrième catalogue du
# satellite Gaia » a été sourcé, généré, vérifié en trois passes, admis par la
# vitrine… puis supprimé par le garde éditorial final (`editorial_quality`)
# comme doublon de l'article Gaia du 11/12. Le garde avait raison ; il passait
# simplement APRÈS une génération et un fact-check complets.
#
# Le critère qu'il a appliqué — une URL source commune ET au moins deux mots
# significatifs communs dans les titres (première règle de `same_event`) — ne
# demande que les URLs trouvées par la recherche : il est disponible ICI, avant
# tout appel au modèle. On applique la MÊME règle, avec les MÊMES fonctions
# (`_canonical_url`, `significant_tokens`), jamais une copie. Le titre comparé
# est le titre RSS (le titre généré n'existe pas encore) : c'est plus strict
# pour nous, donc un sujet laissé passer ici reste contrôlé à la fin.
DOUBLON_PUBLIE_N_RECENTS = 80   # ~2-3 semaines de publications

_PUBLIES_RECENTS: list | None = None


def _publies_recents() -> list:
    """(titre, tokens, urls canoniques) des articles récents ; lu une fois par run."""
    global _PUBLIES_RECENTS
    if _PUBLIES_RECENTS is not None:
        return _PUBLIES_RECENTS
    out = []
    try:
        import editorial_quality as _eq
        for meta in load_index()[:DOUBLON_PUBLIE_N_RECENTS]:
            chemin = ROOT / "articles" / f"{meta.get('slug', '')}.html"
            if not chemin.is_file():
                continue
            try:
                rec = _eq.parse_article(chemin, meta)
            except Exception:
                continue
            urls = {_eq._canonical_url(s.url) for s in rec.sources if s.url}
            out.append((rec.title, _eq.significant_tokens(rec.title), urls - {""}))
    except Exception as exc:  # noqa: BLE001
        print(f"     [DOUBLON-PUBLIÉ] corpus illisible ({type(exc).__name__}) — aucun blocage")
    _PUBLIES_RECENTS = out
    return out


def _chapeau(art: dict) -> str:
    r = art.get("resume") or ""
    return " ".join(map(str, r)) if isinstance(r, list) else str(r)


def _redite_dune_publiee(art: dict, aujourd_hui=None) -> tuple | None:
    """(titre publié, ressemblance) si le texte écrit redit une brève récente :
    même jour dans le chapeau et texte proche, ou texte presque identique (voir
    `doublon_texte`). Relit le
    corpus à chaque appel (une demi-seconde) : les brèves du run y sont déjà.
    Ne lève jamais."""
    try:
        import doublon_texte as _dt
        fiches = []
        for meta in load_index():
            chemin = ROOT / "articles" / f"{meta.get('slug', '')}.html"
            if chemin.is_file():
                f = _dt.fiche_page(chemin.read_text(encoding="utf-8", errors="replace"), meta)
                if f:
                    fiches.append(f)
        nouvelle = _dt.fiche(str(art.get("titre") or ""), _chapeau(art),
                             str((art.get("corps") or {}).get("faits") or ""),
                             aujourd_hui or datetime.now().date())
        return _dt.doublon(nouvelle, fiches)
    except Exception as exc:  # noqa: BLE001
        print(f"     [REDITE] comparaison impossible ({type(exc).__name__}) — aucun blocage")
        return None


def _url_precise(u: str) -> bool:
    """Adresse d'un document précis, pas d'une page d'accueil ou de rubrique."""
    from urllib.parse import urlparse
    return len(urlparse(u).path.strip("/")) > 15


def _doublon_dun_publie(titre: str, urls: list[str], url_evenement: str = "") -> str | None:
    """Titre de l'article publié dont ce sujet est le doublon, sinon None. Ne lève jamais.

    Deux règles :
    - l'adresse de l'ÉVÉNEMENT (lien RSS de l'item) est déjà citée par un article
      récent, et c'est un document précis → doublon, quel que soit le titre.
      Ajoutée le 15/12 : la brève Alcoomètre du soir citait la même page Santé
      publique France que celle du matin, titres sans deux mots communs
      (« 6 années » / « six ans »). Mesuré sur 192 articles : 3 paires partagent
      une adresse source précise, les 3 sont de vrais doublons (Alcoomètre,
      Néandertal 26/07, eutrophisation Rio) ;
    - une source quelconque commune ET ≥2 mots de titre communs (14/12).
    """
    try:
        import editorial_quality as _eq
        mes_urls = {_eq._canonical_url(u) for u in urls if u} - {""}
        mes_mots = _eq.significant_tokens(titre)
        evt = _eq._canonical_url(url_evenement) if url_evenement and _url_precise(url_evenement) else ""
        for titre_pub, mots_pub, urls_pub in _publies_recents():
            if evt and evt in urls_pub:
                return titre_pub
            if mes_urls & urls_pub and len(mes_mots & mots_pub) >= 2:
                return titre_pub
    except Exception:  # noqa: BLE001
        return None
    return None


def _choisir_modele_du_sujet() -> None:
    """Applique le modèle du prochain sujet à la rédaction ET à la vérification."""
    global GROQ_MODEL
    import verification_legacy
    from provider_runtime_guard import modele_du_sujet
    modele = modele_du_sujet()
    if modele:
        GROQ_MODEL = verification_legacy.GROQ_MODEL = modele


# Erreurs de PROGRAMME rencontrées par `generer_article` : ni un refus éditorial, ni une
# panne du fournisseur. Le 24/12, 61 sujets de suite sont morts de la même, run en vert.
_PLANTAGES: list[str] = []
PLANTAGES_MAX = 3


def _panne_programme() -> str:
    """L'erreur qui a tué au moins PLANTAGES_MAX sujets, sinon ""."""
    return next((e for e, n in Counter(_PLANTAGES).items() if n >= PLANTAGES_MAX), "")


def generer_article(item: dict, dry_run: bool, published: set, new_pub: set, date_pub: str,
                    published_topics: set | None = None,
                    budget_formats: dict | None = None) -> bool:
    """Génère et publie un article. Retourne True si succès.

    `budget_formats` — compteur MUTABLE partagé par toute la boucle du run, de
    la forme {"longs_restants": n}. Il n'est décrémenté qu'au moment où un
    sujet part réellement en génération longue : un sujet écarté en amont
    (listicle, sources insuffisantes) ne consomme aucun budget. À zéro, tous
    les sujets suivants passent en brève. Absent = aucun plafond, pour les
    appels de test et les régénérations ponctuelles.
    """
    if item["id"] in published:
        return False

    cat = item.get("_cat") or detect_category(item["title"] + " " + item["content"])

    # Classification déterministe ACTU / DOSSIER / REJETE (avant tout appel Groq)
    article_type = classifier_type_article(item["title"], item.get("content", ""))
    if article_type == "rejete":
        print(f"  [REJET DOSSIER] Listicle, lifestyle ou portrait polémique détecté : {item['title'][:55]}")
        return False

    # ── Allocation du format : budget, pas prédiction de qualité (02/08) ──
    # On NE tente PAS de deviner à l'avance si un sujet « mérite » 500 mots :
    # aucune distribution n'a encore été relevée sur `audit_matiere`, et la
    # règle du projet interdit de fixer un seuil avant de l'avoir mesuré.
    # On applique donc la seule règle défendable aujourd'hui, celle d'une
    # rédaction : le budget du créneau paie N articles longs, attribués aux
    # sujets les mieux notés (la sélection est déjà triée par score éditorial),
    # et tout le reste part en brève. Aucun sujet n'est plus perdu faute de
    # quota — il est traité au format que le budget permet.
    # Les dossiers (portrait/science) ne sont jamais dégradés : ils sont rares
    # et leur matière est structurellement épaisse.
    if article_type == "actu" and budget_formats is not None \
            and budget_formats.get("longs_restants", 0) <= 0:
        article_type = "breve"

    # Scraping du contenu complet
    full_content = ""
    if item.get("url"):
        full_content = fetch_full_content(item["url"])
    content = full_content if len(full_content) > 500 else item["content"]

    # Recherche de sources corroborantes : DuckDuckGo + PubMed
    # Historique : max_results 8→15 testé le 15/07 pour élargir le vivier de
    # sources distinctes. Résultat mesuré sur 2 runs complets : 0 article
    # publié à chaque fois — la plupart des sujets remontaient 13-15 sources,
    # gonflant certains prompts à >11000 tokens, à un cheveu du plafond Groq
    # de 12000 tokens/minute PAR CLÉ (découvert le 15/07 via une erreur 413).
    # Un seul appel pouvait donc épuiser le budget d'une clé, et comme tous
    # les sujets du batch avaient la même taille de prompt gonflée, les 4
    # clés se retrouvaient à sec simultanément.
    # Fix : chercher large (15) pour avoir un vrai choix, mais N'INJECTER
    # dans le prompt que les 8 meilleures (triées par qualité de source —
    # primaire > secondaire > tertiaire) — voir le tri juste après
    # l'enrichissement. Le prompt retrouve sa taille d'origine, mais avec de
    # meilleures sources qu'avant (choisies parmi 15 candidates, pas les 8
    # premières trouvées).
    # 15 → 26 (30/07) : le budget de matière peut retenir jusqu'à 16 sources
    # quand elles sont fines (presse protégée plafonnée à ~200 caractères).
    # Avec un vivier de 15 dont une partie est écartée par `_est_source_citables`
    # et la dédup par titre, ce plafond amont rendait le budget inatteignable —
    # le correctif d'injection ne servait à rien. La recherche DDG ne coûte
    # AUCUN token Groq : élargir le vivier est gratuit, seule l'injection
    # dans le prompt est facturée, et elle reste bornée par BUDGET_MATIERE.
    # 26 → 45 (05/08) : on joue désormais 5 à 6 axes de recherche documentaire
    # au lieu de 3 requêtes de corroboration, donc le vivier brut est plus
    # large. Couper à 26 reviendrait à jeter les documents rapportés par les
    # derniers axes — juridique, audit, vérification — c'est-à-dire exactement
    # ceux qu'on cherchait à obtenir. Le tri par qualité juste après garde les
    # meilleurs, et BUDGET_MATIERE borne ce qui part réellement dans le prompt :
    # élargir ici ne coûte donc aucun token Groq.
    extra = duckduckgo_search(item["title"] + " " + cat, max_results=45, categorie=cat)
    pubmed = pubmed_search(item["title"], max_results=4)
    # Documents européens (14/12) : candidats comme les autres, voir
    # `chercher_documents_ue`. Leur texte est lu plus bas par
    # `fetch_full_content`, qui passe par CELLAR quand EUR-Lex sert son défi.
    pubmed = pubmed + chercher_documents_ue(item["title"], item.get("content", ""))
    # Fusionner sans doublons
    seen_urls = {s["url"] for s in extra}
    for p in pubmed:
        if p["url"] not in seen_urls:
            extra.append(p)
            seen_urls.add(p["url"])

    # Doublon d'un article déjà publié : même règle que le garde final, mais
    # avant de payer lecture, juge, génération et fact-check (voir
    # `_doublon_dun_publie`).
    _doublon = _doublon_dun_publie(item["title"], [item.get("url", "")] + [s["url"] for s in extra],
                                   url_evenement=item.get("url", ""))
    if _doublon:
        print(f"  [REJET] DÉJÀ PUBLIÉ — source commune et titre proche de « {_doublon[:70]} » "
              "— génération évitée (même règle que le garde éditorial final)")
        return False

    # LES REPRISES DU MÊME ÉVÉNEMENT (17/08) — quand neuf rédactions couvrent
    # le même fait, le pipeline en retenait une et jetait les huit autres comme
    # des doublons. Ce sont pourtant huit angles et huit jeux de détails que la
    # dépêche retenue n'a pas. La veille les connaît déjà : les rendre coûte
    # zéro requête et zéro token.
    #
    # ⚠ Ce sont des reprises de PRESSE : secondaires au mieux, jamais primaires.
    # Elles ne comblent pas le déficit de sources primaires — c'est l'affaire
    # des axes documentaires du 05/08 — et elles entrent comme CANDIDATES, donc
    # elles subissent les mêmes filtres que tout le reste (domaines non
    # citables, qualité, juge de pertinence, BUDGET_MATIERE). Aucun passe-droit.
    try:
        import veille as _veille
        # Plafond volontairement bas au premier branchement : les grappes
        # contiennent du hors-sujet et le juge de pertinence ne note que les 10
        # premières sources après tri. En ajouter huit d'un coup pousserait des
        # documents non jugés dans le prompt. Quatre, puis on mesure.
        _reprises = [r for r in _veille.sources_evenement(item.get("url", ""), plafond=4)
                     if r["url"] not in seen_urls and _est_source_citables(r["url"])
                     and _url_normalisee(r["url"])]
    except Exception as _e:  # noqa: BLE001
        print(f"     [ÉVÉNEMENT] reprises indisponibles ({type(_e).__name__})")
        _reprises = []
    # Les reprises vues dans les flux de CE run (22/12) : le journal de la
    # veille n'est plus alimenté depuis septembre, cette voie ne rendait rien.
    _deja = seen_urls | {r["url"] for r in _reprises}
    _reprises += [r for r in couverture.reprises(item)
                  if r["url"] not in _deja and _est_source_citables(r["url"])
                  and _url_normalisee(r["url"])]
    if _reprises:
        for r in _reprises:
            # Marqueur distinct de `_meme_fait` : il ne sert qu'à faire entrer
            # la reprise dans la fenêtre du juge (`_fenetre_du_juge`). Les
            # grappes de la veille contiennent du hors-sujet, c'est le juge qui
            # tranche ; l'ordre d'injection des brèves n'en dépend pas.
            r["_reprise_veille"] = True
            # fetch_full_content rend "" pour la presse protégée, sans réseau :
            # l'appeler directement ne change rien, mais la lecture est comptée.
            full = fetch_full_content(r["url"])
            # À défaut de lecture, le résumé public du flux (déjà coupé par
            # `fetch_rss` pour la presse protégée), sinon le titre.
            r["snippet"] = (full[:8000] if len(full) > 500
                            else r.get("snippet") or r.get("title") or "")
            extra.append(r)
            seen_urls.add(r["url"])
        print(f"     [ÉVÉNEMENT] {len(_reprises)} reprise(s) du même fait "
              f"ajoutée(s) au vivier (flux du run, veille)")

    # Enrichissement : remplacer les snippets DDG (~200 car.) par le contenu
    # complet scrapé pour les sources non protégées par droits voisins.
    _lect_avant = Counter(_STATS_LECTURE)
    for src in extra:
        # Même remarque : "" pour la presse protégée, sans réseau, désormais compté.
        full = fetch_full_content(src["url"])
        if len(full) > 500:
            src["snippet"] = full[:8000]
    _lect_txt = _resume_lecture(_lect_avant, _STATS_LECTURE)
    if _lect_txt:
        print(f"     [LECTURE] {_lect_txt} (MESURE SEULE)")

    # Une brève raconte le jour même : ni presse de plus de trois mois, ni
    # extrait de presse que rien ne date (voir `dates_sources`).
    if article_type == "breve":
        _motifs_date = Counter()
        _gardees = []
        for src in extra:
            _motif = dates_sources.hors_actualite(
                src, source_officielle(src.get("url", "")))
            if _motif:
                _motifs_date["sans date" if "sans date" in _motif else "trop ancienne"] += 1
            else:
                _gardees.append(src)
        if _motifs_date:
            print("     [DATES] sources écartées : "
                  + ", ".join(f"{n} {m}" for m, n in _motifs_date.items()))
        extra = _gardees
    _fait_titre = _mots_du_fait(item.get("title", ""))
    for src in extra:
        # Priorité aux pages lues ET du moment : une page de novembre sur une
        # autre frappe au Yémen couvre 86 % du titre d'une frappe de décembre.
        src["_lue"] = (couverture_lue(src, _fait_titre)
                       if dates_sources.du_moment(src, AGE_MAX_ITEM_JOURS) else 0.0)
        src["_presse_lue"] = bool(src["_lue"]) and not source_officielle(src.get("url", ""))

    # Plafond d'injection dans le prompt : les 8 meilleures par qualité
    # (primaire d'abord, puis secondaire, puis tertiaire), stable à qualité
    # égale (tri stable + ordre de découverte conservé en second critère).
    _QUALITE_RANG = {"primaire": 0, "secondaire": 1, "tertiaire": 2, "interdite": 3}
    extra = sorted(
        extra,
        key=lambda s: _QUALITE_RANG.get(qualite_source(s.get("url", "")), 3)
    )

    # PERTINENCE DOCUMENTAIRE (12/08) — la qualité du DOMAINE ne dit pas si le
    # document parle du sujet. C'est tout le défaut de
    # `articles/rougeole-antiviral-etude.html` : six sources sérieuses, dont la
    # fiche « Rougeole » de l'OMS et la page « Données » de Santé publique
    # France, sur un article qui annonce un antiviral précis. Toutes primaires,
    # aucune ne traitant le sujet.
    #
    # Backtest du 12/08 (`scripts/test_juge_sources.py`, 60 paires) :
    #
    #                            PERTINENTE  GENERALE  HORS_SUJET
    #   source ↔ SON article         20         10          0
    #   source ↔ article étranger     0         19         11
    #
    # Les deux zéros sont le résultat : jamais une vraie source déclarée hors
    # sujet, jamais une source étrangère déclarée pertinente. Sur le cas
    # d'école, le juge garde la seule source d'origine et écarte les cinq pages
    # permanentes.
    #
    # ⚠ ON TRIE, ON NE JETTE PAS. La règle « n'accepter que PERTINENTE » perd
    # jusqu'à 33 % des sources citées ; avec une médiane de 4 sources par
    # article et un plancher de publication à 3, elle échangerait un problème
    # de qualité contre un problème de quantité. Le juge REHAUSSE les documents
    # qui traitent le sujet, il n'en supprime aucun.
    # `item`, pas `sujet` : le paramètre de `generer_article` s'appelle `item`.
    # La faute de frappe d'origine a tué les runs des 12/08 soir et 13/08 sur
    # le PREMIER sujet, avant toute génération, deux jours de publication
    # perdus — voir l'avertissement sur le site d'appel dans
    # `juger_pertinence_sources`.
    extra = _fenetre_du_juge(extra)
    _n_cand = sum(1 for s in extra[:JUGE_SOURCES_MAX]
                  if s.get("_meme_fait") or s.get("_reprise_veille"))
    print(f"     [PERTINENCE] fenêtre du juge : {_n_cand} candidat(s) au même "
          f"événement parmi les {min(JUGE_SOURCES_MAX, len(extra))} jugés "
          f"({len(extra)} trouvés)")
    _vision = _vision_du_juge(extra[:JUGE_SOURCES_MAX])
    print(f"     [JUGE-VISION] {_vision['courtes']}/{_vision['jugees']} source(s) "
          f"jugée(s) sur moins de 500 caractères (titre ou résumé), dont "
          f"{_vision['courtes_meme_fait']}/{_vision['meme_fait']} au même événement "
          "(MESURE SEULE)")
    _pertinence = juger_pertinence_sources(item.get("title", ""), extra)
    _RANG_PERTINENCE = {"pertinente": 0, "generale": 1, "": 1, "hors_sujet": 2}
    if _pertinence:
        extra = sorted(
            extra,
            key=lambda s: (_RANG_PERTINENCE.get(s.get("_pertinence", ""), 1),
                           not s.get("_lue"),
                           _QUALITE_RANG.get(qualite_source(s.get("url", "")), 3))
        )
        _n_pert = sum(1 for s in extra if s.get("_pertinence") == "pertinente")
        print(f"     [PERTINENCE] {_n_pert} source(s) traitant le sujet précis, "
              f"{sum(1 for s in extra if s.get('_pertinence') == 'generale')} générale(s), "
              f"{sum(1 for s in extra if s.get('_pertinence') == 'hors_sujet')} hors sujet")
        # RENDU BLOQUANT le 11/08 (Nahil) : taux mesuré à 5/11 sujets sur deux
        # runs instrumentés (~45 %), largement au-dessus du seuil de ~10 % qui
        # sert de repère dans ce projet pour juger un motif trop large. Preuve
        # concrète : l'article inflation du 11/08 (Insee/Banque de
        # France/BCE/Vie Publique/Sénat, 5 organisations distinctes dans
        # « faits » — AUCUN autre article publié n'en cite plus d'une). Le
        # log de son run montrait exactement ce cas : 0 source pertinente, 9
        # générales — le prompt exige ≥4 sources citées, donc le modèle a cité
        # les pages permanentes qui ne parlaient PAS du chiffre de juillet
        # pour remplir le quota. Ce n'est pas un défaut de style (l'enchaînement
        # « info d'info d'info ») mais une CONSÉQUENCE MÉCANIQUE de sources hors
        # sujet forcées dans le texte. Rejeter ici évite de payer une
        # génération complète (~35 k tokens) pour un article structurellement
        # voué à ce défaut.
        #
        # PRUDENCE AJOUTÉE (15/08, revue croisée) : le juge peut s'interrompre
        # en cours de lot (erreur API — voir `juger_pertinence_sources`), et
        # renoncer laisse alors des sources SANS `_pertinence` du tout. Sans
        # cette garde, un lot interrompu après avoir jugé 2 sources sur 10,
        # toutes deux « générale », rejetterait un sujet pourtant jamais
        # vraiment évalué. On ne bloque donc que si le lot attendu a été
        # entièrement jugé — un jugement partiel garde le comportement
        # d'avant (avertissement seul, aucun rejet).
        if _n_pert == 0:
            if _lot_entierement_juge_sans_source_precise(extra, JUGE_SOURCES_MAX):
                print("     [REJET] AUCUNE source ne traite le sujet précis du "
                      "titre — rejet définitif (cas « rougeole »/« inflation »)")
                return False
            print("     [PERTINENCE] AUCUNE source pertinente, mais jugement "
                  "partiel — sujet conservé (avertissement seul)")
        # ── SEUIL PORTÉ À 3 — mesuré le 20/08 ───────────────────────────────
        # Le run 252 a produit deux articles de 665 et 724 mots, bien écrits,
        # rejetés parce qu'ils ne citaient que 2 sources. Le log dit pourquoi :
        # « [PERTINENCE] 2 sources traitant le sujet précis, 0 générale,
        # 8 hors sujet ». Le rédacteur a fait ce qu'il fallait — il a refusé
        # de citer les 8 sources hors sujet — et c'est le plancher de
        # publication (3 sources, charte règle 7) qui l'a recalé.
        #
        # Ce n'est pas un aléa, c'est MÉCANIQUE : on ne peut pas citer
        # honnêtement 3 sources quand 2 seulement traitent le sujet. Soit le
        # modèle triche en citant du hors-sujet (le défaut « inflation » du
        # 11/08, corrigé par le seuil 0), soit il est honnête et se fait
        # rejeter. Les deux issues coûtent une génération complète.
        #
        # Mesuré sur les 92 sujets instrumentés du journal :
        #
        #     1-2 sources pertinentes : 46 sujets →  0 mené au bout  (0 %)
        #     3 et plus               : 46 sujets →  2 menés au bout (4 %)
        #
        # Le seuil n'est donc PAS choisi : il est aligné sur le plancher de
        # publication que ces sujets ne peuvent pas atteindre. ~1,6 M tokens
        # de génération économisés sur la période, zéro article publié perdu.
        #
        # ⚠ Même prudence que pour le seuil 0 : un lot partiellement jugé ne
        # déclenche rien. Et le juge peut être éteint (JUGE_SOURCES=0), auquel
        # cas aucune source ne porte `_pertinence` et le garde-fou se tait.
        elif _n_pert < _pertinence_min_pour_generer(article_type):
            if _lot_entierement_juge_sans_source_precise(extra, JUGE_SOURCES_MAX):
                _min_src = _pertinence_min_pour_generer(article_type)
                print(f"     [REJET] {_n_pert} source(s) seulement traitent le sujet "
                      f"précis (plancher de publication du format {article_type} : "
                      f"{_min_src} citées) — génération évitée, sujet "
                      f"structurellement voué au rejet")
                return False
            print(f"     [PERTINENCE] {_n_pert} source(s) pertinente(s), mais "
                  "jugement partiel — sujet conservé (avertissement seul)")

    # Plafond d'injection : un BUDGET DE MATIÈRE, pas un nombre de sources.
    #
    # Constat 30/07 : les premiers jets font ~250 mots pour une cible de 500,
    # sur TOUS les sujets, y compris les plus riches (incendies en Gironde).
    # Cause : le plafond était « les 8 meilleures sources », quelle que soit
    # leur épaisseur. Or les 20 médias de `_PRESSE_PROTEGEE` sont plafonnés à
    # ~200-1200 caractères (droits voisins) et ne sont pas scrapés — 8 sources
    # protégées, c'est ~1 600 caractères, soit moins de 300 mots de matière.
    # On demandait donc 500 mots sans extrapoler à partir de 300. Le modèle
    # s'arrêtait court : c'était la bonne réponse à une consigne impossible.
    #
    # On compte désormais les caractères réellement disponibles et on continue
    # de piocher (dans l'ordre de qualité) tant que le budget n'est pas atteint.
    # Un sujet couvert par des sources institutionnelles épaisses garde 8
    # sources ; un sujet couvert par de la presse protégée en obtient
    # davantage, ce qui rétablit la matière SANS toucher au plafond légal par
    # source. Bornes : au moins 8 sources, au plus 16 (le prompt tourne déjà à
    # ~7-8 k tokens, il ne faut pas le faire exploser).
    # ATTENTION — le budget doit compter ce qui est RÉELLEMENT INJECTÉ, pas la
    # taille du snippet stocké. `generate()` tronque chaque source à
    # `snippet_len` = 950 caractères (voir le bloc SOURCES DISPONIBLES). Une
    # première version comptait la taille brute (jusqu'à 8 000) : le budget se
    # remplissait avec des sources dont 900 caractères seulement partaient dans
    # le prompt, et la boucle s'arrêtait à 8 sources — le correctif ne servait
    # à rien précisément dans le cas visé.
    #
    # Budget calibré sur la contrainte Groq, pas sur l'envie de matière : la
    # limite est de 12 000 tokens/minute PAR CLÉ, prompt + max_tokens réservés.
    # Le prompt tourne déjà à ~7 000 tokens. 11 000 caractères de sources
    # ≈ 2 750 tokens, contre ~1 900 auparavant (8 × 950) : +850 tokens, ce qui
    # laisse la marge TPM intacte. Ne pas monter ce budget sans revérifier le
    # plafond TPM — un prompt trop lourd fait échouer l'appel en 413.
    # FENÊTRE DU MODÈLE EN SERVICE (08/12). Ces valeurs étaient calibrées sur
    # la contrainte Groq -- 12 000 tokens/minute -- rappelée juste au-dessus.
    # Le modèle en service offre 500 000. `generate()` injecte déjà 4 000
    # caractères par source quand la fenêtre est profonde (ligne ~5752) : si le
    # budget reste calculé sur 950, il compte des caractères qui ne
    # correspondent plus à ce qui part dans le prompt, et la boucle s'arrête au
    # mauvais moment. C'est exactement l'erreur que le commentaire ci-dessus
    # signale déjà, rejouée par un changement de fournisseur.
    _fenetre_inj = fenetre_essai() or fenetre_du_modele(GROQ_MODEL)
    _profond_inj = _fenetre_inj >= 100_000
    SNIPPET_LEN_INJ = 4000 if _profond_inj else 950
    BUDGET_MATIERE = 34000 if _profond_inj else 11000
    # BRÈVE : le budget d'injection suit le format. Ces valeurs DOIVENT rester
    # alignées sur `snippet_len` dans generate() — c'est l'erreur déjà commise
    # une fois ici (budget calculé sur la taille stockée, pas sur la taille
    # injectée) : si les deux divergent, le budget compte des caractères qui
    # ne partent jamais dans le prompt et la boucle s'arrête au mauvais moment.
    # MESURE DU RUN 48044259179 (08/12) : 16 brèves générées, matière médiane
    # 2 522 caractères (min 2 105, max 2 920) -- soit exactement ce plafond de
    # 2 600. Et sur ces 16 brèves, 13 avaient ZÉRO donnée chiffrée dans leur
    # matière, 3 en avaient UNE. La vérification a relevé 19 `chiffre_errone`
    # et 12 `source_inventee` : on demandait une brève factuelle à partir d'une
    # matière sans chiffres, et le modèle comblait le vide.
    #
    # L'économie ne vaut donc que pour une fenêtre étroite, comme l'override
    # jumeau de `generate()` (`snippet_len`/`content_len`, ligne ~5784).
    if article_type == "breve" and not _profond_inj:
        SNIPPET_LEN_INJ = 380
        BUDGET_MATIERE = 2600
    # MAX 14 → 10 (30/07, après mesure). Le run du 30/07 après-midi a injecté
    # 14 sources sur les 14 sujets, et 9 d'entre eux ont reçu de Groq une
    # réponse NON TEXTUELLE — des octets répétés en boucle (« \x13\x13… »,
    # « \x06\x06… »), pas du JSON malformé mais une dégénérescence du modèle.
    # Le taux est passé de 3/14 à 9/14 dans le seul run où le nombre de
    # sources a doublé : corrélation forte, causalité non démontrée. On
    # redescend à 10 en attendant une mesure propre — le gain de matière est
    # conservé (2 étoffements sur 14 contre 9 avant) sans pousser le prompt
    # aussi loin. Ne pas remonter ce plafond sans vérifier le taux de réponses
    # dégénérées dans les logs `[GROQ-BRUT] réponse sans JSON`.
    MIN_SOURCES_INJ, MAX_SOURCES_INJ = 8, 10
    # Brève : 6 sources injectées au minimum, pas moins. Le garde-fou d'après
    # exige 5 sources RÉELLES (après exclusion des URLs non citables) — passer
    # sous 6 injectées ferait échouer des sujets valides sur ce contrôle-là.
    if article_type == "breve":
        MIN_SOURCES_INJ, MAX_SOURCES_INJ = 6, 8
    if (ETOFFER_AU_LIEU_DE_CONVERTIR or ANCRAGE_STRICT) and article_type != "breve":
        extra = _equilibrer_hierarchie_sources(extra)
    # ── RÉPARTITION DEMANDÉE LE 29/11 : l'ÉVÉNEMENT D'ABORD ─────────────────
    # Sur 8 sources injectées, 6 places vont aux documents qui parlent du MÊME
    # FAIT (la corroboration, donc la neutralité : un fait rapporté par un seul
    # média, c'est son cadrage qu'on reprend), 2 au thème général (définitions,
    # contexte). Avant, les 8 places allaient aux meilleures sources par
    # qualité de domaine, sans regarder si elles parlaient du même événement :
    # redondance de 0 % dans 18 sujets sur 36 le 28/11, donc aucune deuxième
    # source à citer. Ce n'est PAS un seuil deviné, c'est une répartition de
    # budget ; aucun rejet n'en dépend.
    # Une reprise des flux du run, ou une page de presse lue sur le fait, compte
    # comme « même fait » dès que le juge l'a dite pertinente : son titre peut
    # partager moins de deux mots avec celui du sujet.
    def _du_fait(x):
        return x.get("_meme_fait") or ((x.get("_reprise_veille") or x.get("_presse_lue"))
                                       and x.get("_pertinence") == "pertinente")
    _reprises = [x for x in extra if _du_fait(x)]
    _general  = [x for x in extra if not _du_fait(x)]
    if article_type == "breve" and _reprises:
        _ordre = _reprises[:6] + _general[:2] + _reprises[6:] + _general[2:]
    else:
        _ordre = extra
    print(f"     [FAIT] {len(_reprises)} source(s) sur le même événement, "
          f"{len(_general)} sur le thème général")
    _retenues, _budget = [], 0
    for _s in _ordre:
        if len(_retenues) >= MAX_SOURCES_INJ:
            break
        if len(_retenues) >= MIN_SOURCES_INJ and _budget >= BUDGET_MATIERE:
            break
        _retenues.append(_s)
        _budget += min(len(_s.get("snippet") or ""), SNIPPET_LEN_INJ)
    _audit = audit_matiere(_retenues, SNIPPET_LEN_INJ)
    # Le format retenu est journalisé À CÔTÉ de la mesure de matière : c'est ce
    # qui permettra, après quelques runs, de savoir si un routage par richesse
    # documentaire ferait mieux que le routage par budget appliqué ici — et de
    # fixer un seuil sur des distributions relevées, jamais devinées.
    print(f"     [MATIÈRE] format={article_type} · {_audit['sources']} sources · "
          f"{_audit['faits_distincts']} faits distincts · "
          f"redondance {_audit['redondance']:.0%} · "
          f"{_audit['donnees_chiffrees']} données chiffrées")
    if len(_retenues) > MIN_SOURCES_INJ:
        print(f"     [MATIÈRE] {_budget} caractères sur {len(_retenues)} sources "
              f"(sources fines : {MIN_SOURCES_INJ} n'auraient pas suffi)")
    extra = _retenues
    print(f"     [LUES] {sum(1 for s in extra if s.get('_lue'))} source(s) retenue(s) "
          f"lue(s) en entier sur le fait")
    # Sans aucun texte lu, `chapeau_sans_source_lue` rejettera à coup sûr : on
    # le sait avant de payer la génération, et le créneau va au sujet suivant.
    if (article_type == "breve" and len(content or "") < CHAPEAU_SOURCE_LUE_MIN
            and not any(len(s.get("snippet") or "") >= CHAPEAU_SOURCE_LUE_MIN for s in extra)):
        print("     [REJET] SOURCE NON LUE — aucune des sources retenues n'a pu être lue "
              "en entier : génération évitée")
        return False

    # Bloquer si moins de 5 sources réelles trouvées AVANT même de générer.
    # Seuil relevé de 3 à 5 : avec seulement 3-4 sources, le correcteur (passe 3
    # du fact-checker Anthropic) manque de matière pour remplacer une redondance
    # par un fait distinct sans inventer de cadrage — ce qui déclenchait de
    # nouveaux signalements (jugement de valeur, cadrage emprunté) à chaque
    # tentative de correction. Plus de sources en amont = marge réelle pour
    # une correction qui enrichit au lieu d'éditorialiser.
    specific_sources = [s for s in extra
                        if len(urlparse(s["url"]).path.rstrip("/")) > 5
                        and not _est_source_exclue(s["url"])]
    if len(specific_sources) < 5:
        print(f"  [REJET] Seulement {len(specific_sources)} source(s) — minimum 5 requis (DDG+PubMed)")
        return False

    type_label = {"actu": "ACTU", "breve": "BRÈVE", "dossier_portrait": "DOSSIER/portrait",
                  "dossier_science": "DOSSIER/science"}.get(article_type, article_type)
    print(f"  → Génération [{type_label}] : {item['title'][:50]} [{len(specific_sources)} sources réelles]")

    if dry_run:
        print(f"     (dry-run)")
        return False

    # Le budget d'articles longs se consomme ICI, au dernier moment avant le
    # premier appel Groq — pas à la sélection. Un sujet écarté plus haut n'a
    # rien coûté et ne doit donc pas priver le suivant d'un format long.
    if budget_formats is not None and article_type != "breve":
        budget_formats["longs_restants"] = budget_formats.get("longs_restants", 0) - 1

    try:
        art = generate(content, cat, extra_sources=extra, rss_url=item.get("url"),
                       article_type=article_type)

        # Compteur de relances Groq pour cet article — sert de circuit-breaker
        # (voir rejet précoce plus bas).
        nb_garde_retries = 0
        # Garde-fous ayant signalé un défaut RESTÉ dans le texte publié. Passés
        # au log de vérification pour que `conforme_du_premier_coup` soit
        # interprétable (voir INSTRUMENTATION 03/08 plus bas).
        avertissements: list[str] = []

        # ── Article long revenu trop court : convertir AVANT les garde-fous ──
        # C'était le scénario le plus coûteux du pipeline — ~9 000 tokens de
        # relance d'étoffement, suivis dans la plupart des cas d'un rejet
        # définitif : 35 k tokens dépensés pour zéro publication. Or un premier
        # jet qui plafonne à 250 mots n'a pas un problème d'écriture mais un
        # problème de MATIÈRE : les sources n'en portaient pas 500. Le
        # constater après génération est une mesure, pas une supposition.
        # La décision est prise ICI, avant la relance corrective, pour deux
        # raisons : ne pas payer un étoffement vers 500 mots qu'on jetterait
        # juste après, et faire tourner tous les garde-fous suivants avec les
        # seuils du format réellement publié.
        # La charte n'est pas affaiblie : le plancher de l'ARTICLE reste 350
        # mots, aucun texte de 250 mots n'est publié « en tant qu'article ».
        if (CONVERSION_BREVE_SI_COURT and not ETOFFER_AU_LIEU_DE_CONVERTIR
                and article_type == "actu"
                and isinstance(art, dict) and art
                and _mots_totaux(art) < SEUILS_FORMAT["article"]["plancher"]
                and _mots_resume_faits(art) >= SEUILS_FORMAT["breve"]["plancher"]):
            _mots_avant_conv = _mots_totaux(art)
            _reduire_en_breve(art)
            article_type = "breve"
            print(f"     [CONVERSION] Premier jet à {_mots_avant_conv} mots (plancher article "
                  f"{SEUILS_FORMAT['article']['plancher']}) — bascule en BRÈVE de "
                  f"{_mots_totaux(art)} mots, sans relance d'étoffement")

        # ── Événement ancien présenté comme une actualité (15/12) ─────────────
        # Avant le fact-check : la date est celle que le chapeau affirme, aucune
        # relance ne la rendra récente. Rejet sec, ~45 k tokens économisés.
        # Les vraies dates d'abord : les règles d'âge lisaient celles du rédacteur.
        if isinstance(art, dict):
            for _l in dates_sources.dater(art, extra, _date_source):
                print(f"     [DATES] {_l}")
        _evt_vieux = evenement_ancien(art) if isinstance(art, dict) else ""
        _orig_vieux = (source_origine_ancienne(art, item.get("url") or "")
                       if isinstance(art, dict) else "")
        _toutes_vieilles = (sources_toutes_anciennes(art)
                            if isinstance(art, dict) and not (_evt_vieux or _orig_vieux) else "")
        _non_lue = chapeau_sans_source_lue(art, extra, content) if isinstance(art, dict) else ""
        if _non_lue:
            print(f"     [REJET] SOURCE NON LUE — aucune source citée lue en entier ne raconte le "
                  f"fait du chapeau (meilleure couverture : {_non_lue}) : bâti sur un titre")
            return False
        _redite = _redite_dune_publiee(art) if isinstance(art, dict) else None
        if _redite:
            print(f"     [REJET] DÉJÀ PUBLIÉ — même fait, texte proche ({_redite[1]}) de "
                  f"« {_redite[0][:70]} »")
            return False
        if _toutes_vieilles:
            print(f"     [REJET] ÉVÉNEMENT ANCIEN — toutes les sources citées ont plus de "
                  f"{EVENEMENT_AGE_MAX_J} jours (la plus récente : {_toutes_vieilles}) : pas une actualité")
            return False
        if _orig_vieux and not _evt_vieux:
            print(f"     [REJET] ÉVÉNEMENT ANCIEN — le document d'origine est daté du {_orig_vieux} "
                  f"(plus de {EVENEMENT_AGE_MAX_J} jours) : pas une actualité")
            return False
        if _evt_vieux:
            print(f"     [REJET] ÉVÉNEMENT ANCIEN — le chapeau date le document du {_evt_vieux} "
                  f"(plus de {EVENEMENT_AGE_MAX_J} jours) : pas une actualité")
            return False

        # ── Garde-fous 1/3/4 : une SEULE relance corrective combinée ──────────
        # Les trois contrôles (attributions fantômes, résumé qui paraphrase le
        # corps, répétitions intra-article) sont déterministes et indépendants :
        # les évaluer d'abord tous puis relancer une seule fois avec les retours
        # combinés coûte 1 appel Groq au lieu de 3 — les relances en cascade
        # épuisaient le quota des 3 clés dès le 5e sujet du créneau.
        fantomes    = attributions_fantomes(art)
        citations_pb = citations_hors_liste(art)
        repetitions = resume_repete_corps(art)
        intra       = faits_repetitifs(art)
        selon       = attributions_trop_repetitives(art)
        titre_pb    = titre_de_mauvaise_qualite(art)
        cliches     = cliches_ia(art)
        intro_pb    = intro_generique(art)
        nuances_pb  = nuances_vagues(art)
        prospectif  = affirmation_non_demontree(art)
        fusion_pb   = sources_non_fusionnees(art)
        temporel_pb = incoherence_temporelle(art)
        position_pb = prise_de_position(art)
        _final_pb   = defauts_garde_final(art) if isinstance(art, dict) else {}
        if _final_pb.get("repetition"):
            intra = list(intra or []) + [
                f"{p} (cette phrase répète une information déjà donnée plus haut)"
                for p in _final_pb["repetition"]]
        if _final_pb.get("chronologie"):
            temporel_pb = list(temporel_pb or []) + [
                "le chapeau et « Les faits » mélangent un futur et un événement "
                "accompli sans transition : « " + " » / « ".join(_final_pb["chronologie"])
                + " ». Si l'événement a déjà eu lieu, écris-le au passé ; s'il est "
                "réellement à venir selon les sources, garde le futur et donne la date prévue"]
        from doublon_texte import chapeau_vieux as _chapeau_vieux
        _vieux_jour = _chapeau_vieux(_chapeau(art), datetime.now().date())
        if _vieux_jour:
            temporel_pb = [
                f"le chapeau raconte un fait du {_vieux_jour:%d/%m/%Y}, trop ancien pour être "
                f"l'information du jour, qui est : « {str(item.get('title') or '')[:200]} ». "
                "Réécris le titre, le chapeau et « Les faits » autour de ce que les sources les "
                "plus récentes rapportent, avec sa date ; le fait ancien ne reste qu'en rappel daté"
            ] + list(temporel_pb or [])
            print(f"     [FAIT ANCIEN] chapeau daté du {_vieux_jour:%d/%m} — réécriture demandée")
        if _final_pb:
            print(f"     [GARDE-FINAL] vu avant vérification : {', '.join(sorted(_final_pb))}")
        _textes_src = [s.get("snippet") for s in extra] + [
            _contenu_source_origine(item["url"]) if item.get("url") else ""]
        import controles_texte as _ct
        _texte_art = " ".join([str(art.get("titre") or ""), _chapeau(art),
                               str((art.get("corps") or {}).get("faits") or "")])
        precision_pb = [
            f"la citation « {q} » n'est pas mot pour mot dans les sources : recopie les mots "
            "exacts, ou reformule sans guillemets"
            for q in _ct.citations_inexactes(
                _texte_art, [_ct.norme(t) for t in _textes_src if len(str(t or "")) >= 200])]
        precision_pb += [f"« {j} » : ce jour de la semaine ne correspond pas à cette date"
                         for j in _ct.jours_faux(_texte_art, datetime.now().date())]
        precision_pb += [f"« {n} » : une nuit va d'un jour au lendemain ; donne la bonne nuit, ou "
                         "chacune des nuits séparément" for n in _ct.nuits_impossibles(_texte_art)]
        if _ct.sans_repere_de_temps(_chapeau(art)):
            precision_pb.append(
                "le chapeau ne dit pas QUAND le fait a eu lieu : ajoute le jour ou la date que "
                "donnent les sources ; si aucune ne le donne, n'en invente pas")
        _inventes = _ct.mots_inventes(art.get("titre"), _textes_src)
        precision_pb += [f"« {m} », dans le titre, n'est pas un mot français : réécris le titre"
                         for m in _inventes]
        precision_pb += [f"le titre donne « {n} », que ni le chapeau ni « Les faits » ne reprennent : "
                         "écris ce chiffre et ce qu'il compte dans le chapeau"
                         for n in _ct.chiffres_du_titre_absents(
                             art.get("titre"), _texte_art[len(str(art.get("titre") or "")):])]
        if precision_pb:
            print(f"     [PRÉCISION] {len(precision_pb)} défaut(s) : "
                  + " ; ".join(p[:70] for p in precision_pb[:3]))
        copie_pb   = phrases_copiees(art, _textes_src)
        accents_pb = texte_sans_accents(art)
        if fantomes or citations_pb or repetitions or intra or selon or titre_pb or cliches or intro_pb or nuances_pb or prospectif or fusion_pb or temporel_pb or position_pb or copie_pb or accents_pb or precision_pb:
            details = []
            if precision_pb:
                details.append(f"{len(precision_pb)} imprécision(s) (citation, date)")
            if copie_pb:
                details.append(f"{len(copie_pb)} phrase(s) recopiée(s) d'une source")
            if accents_pb:
                details.append("texte sans accents")
            if fantomes:
                details.append(f"{len(fantomes)} attribution(s) hors sources")
            if citations_pb:
                details.append(f"{len(citations_pb)} citation(s) [n] hors liste")
            if repetitions:
                details.append(f"{len(repetitions)} phrase(s) du résumé quasi identiques au corps")
            if intra:
                details.append(f"{len(intra)} répétition(s) intra-article")
            if selon:
                details.append(f"abus de « Selon X » ({len(selon)} signalement(s))")
            if titre_pb:
                details.append("titre non conforme")
            if cliches:
                details.append(f"{len(cliches)} tournure(s) générique(s) IA")
            if intro_pb:
                details.append(f"intro générique ({len(intro_pb)} phrase(s))")
            if nuances_pb:
                details.append(f"{len(nuances_pb)} généralité(s) sans exemple concret dans Débats et nuances")
            if prospectif:
                details.append(f"{len(prospectif)} affirmation(s) prospective(s) non conditionnelle(s)")
            if fusion_pb:
                details.append(f"{len(fusion_pb)} empilement(s) une phrase = une source")
            if temporel_pb:
                details.append("titre au futur pour un événement déjà survenu")
            if position_pb:
                details.append(f"{len(position_pb)} prise(s) de position (neutralité)")
            # PISTE C (31/07) — fusionner l'étoffement dans la relance
            # corrective. Avant : on corrigeait les répétitions dans un appel,
            # puis on constatait que l'article était trop court et on relançait
            # une SECONDE fois. Deux allers-retours complets (~14 000 tokens)
            # pour deux défauts pourtant connus AU MÊME MOMENT. Mesure du
            # 31/07 : 8 étoffements sur 14 générations, dont la quasi-totalité
            # suivait déjà une relance corrective.
            # On joint donc le déficit de longueur au feedback combiné. Le
            # garde-fou d'étoffement dédié reste en place juste après : il ne
            # se déclenchera plus que si cette relance unique n'a pas suffi.
            _mots_avant = _mots_totaux(art)
            _seuil = _seuils(article_type)
            _expand_combine = None
            # 27/11 : en mode breves, la relance corrective ne demande plus
            # d'allonger. Le run du 26/11 : « trop court (91 mots) — etoffement
            # joint », puis 148 mots, puis 7 phrases retirees par l'ancrage.
            # On corrige les defauts, on ne fait pas combler.
            if (_mots_avant < _seuil["plancher"]
                    and not (BREVES_UNIQUEMENT and article_type == "breve")):
                _perimetre = ("chapeau + faits" if article_type == "breve"
                              else "chapeau + faits + contexte + nuances")
                _expand_combine = (
                    f"Ton texte ne fait que {_mots_avant} mots "
                    f"({_perimetre}), il en faut {_seuil['cible']}. "
                    f"Développe en même temps que tu corriges les points "
                    f"ci-dessus, sans rien inventer au-delà des sources."
                    + (" N'ouvre PAS les sections 'contexte' et 'nuances' : "
                       "elles doivent rester vides, développe uniquement 'faits'."
                       if article_type == "breve" else "")
                )
                details.append(f"trop court ({_mots_avant} mots) — étoffement joint")
            print(f"     [GARDE] {' + '.join(details)} — relance corrective unique…")
            art = generate(content, cat, extra_sources=extra, rss_url=item.get("url"),
                           expand_feedback=_expand_combine,
                           retry_feedback=fantomes or None,
                           citations_feedback=citations_pb or None,
                           repetition_feedback=repetitions or None,
                           intra_feedback=intra or None,
                           selon_feedback=selon or None,
                           titre_feedback=titre_pb or None,
                           cliches_feedback=cliches or None,
                           intro_feedback=intro_pb or None,
                           nuances_feedback=nuances_pb or None,
                           prospectif_feedback=prospectif or None,
                           fusion_feedback=fusion_pb or None,
                           temporel_feedback=temporel_pb or None,
                           position_feedback=position_pb or None,
                           copie_feedback=copie_pb or None,
                           precision_feedback=precision_pb or None,
                           accents_feedback=accents_pb,
                           article_type=article_type,
                           previous_article=art)
            if not isinstance(art, dict):
                art = {}
            if _vieux_jour and _chapeau_vieux(_chapeau(art), datetime.now().date()):
                print("     [REJET] ÉVÉNEMENT ANCIEN — le chapeau raconte toujours un fait de "
                      "plus de deux semaines après réécriture")
                return False
            _inventes = _inventes and _ct.mots_inventes(art.get("titre"), _textes_src)
            if _inventes:
                print(f"     [REJET TITRE] mot inconnu du français après réécriture : "
                      f"{', '.join(_inventes)}")
                return False
            if copie_pb:
                print(f"     [COPIE] {len(copie_pb)} phrase(s) recopiée(s) avant relance, "
                      f"{len(phrases_copiees(art, _textes_src))} après (MESURE SEULE)")
            if fantomes:
                nb_garde_retries += 1
            # Re-vérifier les attributions après TOUTE relance : une relance
            # déclenchée par un défaut de style peut introduire de nouvelles
            # attributions hors sources.
            fantomes = attributions_fantomes(art)
            if fantomes:
                # Récupération déterministe : supprimer les attributions invalides
                # plutôt que rejeter — Anthropic jugera la qualité finale.
                art_stripped = strip_attributions_invalides(art)
                fantomes_post_strip = attributions_fantomes(art_stripped)
                if not fantomes_post_strip:
                    art = art_stripped
                    print(f"     [RÉCUPÉRATION] {len(fantomes)} attribution(s) non sourcée(s) "
                          f"supprimées du texte — passage à Anthropic")
                else:
                    print(f"     [REJET QUALITÉ] Attributions toujours hors sources après relance "
                          f"({', '.join(fantomes[:3])}…) — rejet définitif")
                    return False
            # Défauts de style persistants après relance : avertissement uniquement,
            # l'article passe quand même (le quota Groq est la ressource rare).
            #
            # INSTRUMENTATION 03/08 — ces avertissements n'existaient que dans la
            # sortie GitHub, jamais dans `verification_log.json`. Conséquence :
            # `conforme_du_premier_coup` se lit « le fact-check LLM n'a rien
            # relevé », PAS « l'article est sorti propre » — un article peut
            # porter plusieurs avertissements de garde-fous restés sans effet et
            # être compté conforme. Tant que ce champ n'était pas journalisé,
            # toute statistique de conformité par format était ininterprétable.
            # Diagnostic seul : aucun de ces avertissements ne bloque, le
            # comportement du pipeline est strictement inchangé.
            _CONTROLES_AVERTISSEMENT = [
                ("resume_repete_corps", resume_repete_corps, "Résumé toujours proche du corps"),
                ("faits_repetitifs", faits_repetitifs, "Répétitions intra-article persistantes"),
                ("attributions_trop_repetitives", attributions_trop_repetitives, "Abus de « Selon X » persistant"),
                ("titre_de_mauvaise_qualite", titre_de_mauvaise_qualite, "Titre toujours non conforme"),
                ("cliches_ia", cliches_ia, "Tournures génériques IA persistantes"),
                ("nuances_vagues", nuances_vagues, "Débats et nuances toujours génériques"),
                ("affirmation_non_demontree", affirmation_non_demontree, "Affirmation prospective non conditionnelle"),
                ("sources_non_fusionnees", sources_non_fusionnees, "Sources toujours empilées une phrase par source"),
                ("incoherence_temporelle", incoherence_temporelle, "Titre au futur pour un événement déjà survenu"),
                ("prise_de_position", prise_de_position, "Prise de position persistante"),
                # 20/08 — 43 % du corpus publié ne porte AUCUNE date dans son
                # corps (juin 35 %, juillet 47 %, août 50 % : stable, aucune
                # amélioration). Avertissement seul : à ce taux, bloquer
                # rejetterait un article sur deux et relancer coûterait un
                # aller-retour Groq à presque chaque sujet.
                ("article_sans_date", article_sans_date, "Aucune date dans le corps"),
            ]
            for _nom, _fn, _libelle in _CONTROLES_AVERTISSEMENT:
                if _fn(art):
                    avertissements.append(_nom)
                    print(f"     [AVERTISSEMENT] {_libelle} après relance")

        # ── Garde-fou Dossier Science : formulations assertives interdites ─────
        if article_type == "dossier_science":
            corps_texte = " ".join(art.get("corps", {}).values())
            assertif = _ASSERTIF_SCIENCE_RE.search(corps_texte)
            if assertif:
                print(f"     [REJET DOSSIER] Formulation assertive dans dossier science : "
                      f"'{assertif.group()[:60]}' — rejet définitif")
                return False

        # ── Garde-fou Dossier Portrait : Liste B dans le texte généré ─────────
        if article_type == "dossier_portrait":
            corps_texte = " ".join(art.get("corps", {}).values())
            liste_b = _LISTE_B_RE.search(corps_texte)
            if liste_b:
                print(f"     [REJET DOSSIER] Sujet clivant (Liste B) dans portrait généré : "
                      f"'{liste_b.group()[:60]}' — rejet définitif")
                return False

        # ── Circuit-breaker budget : rejet précoce si ≥ 2 relances de garde-fou ──
        # Un article qui a déclenché 2+ relances Groq est fragile structurellement
        # (mauvais sourcing ou génération instable). Continuer avec les 5 appels
        # Anthropic de vérification sur un tel article gaspille le quota du créneau
        # au détriment des sujets suivants — surtout si le 1er sujet est mal sourcé
        # par hasard et que les 9 suivants sont valides. Rejet propre = budget
        # équitablement réparti entre tous les sujets sélectionnés.
        if nb_garde_retries >= 2:
            print(f"     [REJET PRÉCOCE] {nb_garde_retries} relances garde-fou — article fragile, "
                  f"quota Anthropic préservé pour les sujets suivants")
            return False

        # ── Garde-fou 2a : check déterministe avant appels LLM coûteux ──────
        rejete, raison_det = _est_rejete_sensible_deterministe(art)
        if rejete:
            print(f"     [REJET SENSIBLE] {raison_det} — rejet définitif (déterministe)")
            return False

        # ── Garde-fou 2b : sujet sanitaire sensible sans source officielle ──
        if sujet_sante_sans_source_officielle(art):
            print(f"     [REJET SENSIBLE] Sujet santé sensible sans source officielle — rejet définitif")
            return False

        # ── Garde-fou longueur/sources : la vraie règle éditoriale (500 mots,
        # 3 sources — voir SYSTEM_PROMPT règles 1 et 3), pas une approximation.
        # BUG CORRIGÉ : ce garde-fou vérifiait auparavant "600 caractères" et
        # "3 sources" — 600 caractères ≈ 100 mots, soit 7 fois moins que la
        # règle réellement annoncée. Résultat : les articles de 187 à 352 mots
        # publiés le 12/07 passaient tous ce contrôle sans problème. Corrigé
        # sur le nombre de MOTS réel (pas une conversion approximative en
        # caractères) et sur le vrai seuil de 4 sources.
        def _deficit_longueur_sources(a: dict) -> tuple[int, int]:
            return _mots_totaux(a), len(a.get("sources") or [])

        # ── Format brève : sections vides, garanties par le code ─────────────
        # Le prompt l'exige (règle 1), mais un modèle qui vient d'écrire 200
        # mots de « faits » remplit volontiers « contexte » par habitude, et
        # une relance corrective peut les rouvrir. On les vide ici plutôt que
        # de les détecter et relancer : c'est gratuit et sans échec possible.
        if article_type == "breve":
            _corps_b = art.get("corps") or {}
            if (_corps_b.get("contexte") or "").strip() or (_corps_b.get("nuances") or "").strip():
                print(f"     [BRÈVE] Sections 'contexte'/'nuances' remplies malgré la "
                      f"consigne — vidées (le fait du jour reste dans 'faits')")
            _reduire_en_breve(art)

        _seuil_fmt     = _seuils(article_type)
        MIN_MOTS_CORPS = _seuil_fmt["cible"]
        MIN_SOURCES    = _seuil_fmt["sources"]
        # Tolérance de 150 mots après relance (portée de 100 à 150 le 20/07,
        # Nahil : deux articles rejetés à 378/382 mots, trop proches du seuil
        # pour justifier une perte sèche) : la cible reste 500 mots, mais un
        # article qui plafonne à 350-499 mots malgré la relance d'étoffement
        # est accepté s'il est bien sourcé — plancher dur = 350 mots.
        # Depuis le 02/08 les deux valeurs viennent de SEUILS_FORMAT, pour que
        # la brève (130 / 100) soit jugée sur son propre format et pas sur
        # celui de l'article. Le sourcing, lui, est identique dans les deux.
        TOLERANCE_MOTS = MIN_MOTS_CORPS - _seuil_fmt["plancher"]
        mots, nb_src = _deficit_longueur_sources(art)
        # Second filet : la relance corrective peut avoir raccourci un article
        # qui passait avant elle. La conversion principale a lieu plus haut,
        # juste après le premier jet — voir [CONVERSION].
        if (CONVERSION_BREVE_SI_COURT and not ETOFFER_AU_LIEU_DE_CONVERTIR
                and article_type == "actu"
                and mots < _seuil_fmt["plancher"]
                and _mots_resume_faits(art) >= SEUILS_FORMAT["breve"]["plancher"]):
            _reduire_en_breve(art)
            article_type   = "breve"
            _seuil_fmt     = _seuils(article_type)
            MIN_MOTS_CORPS = _seuil_fmt["cible"]
            MIN_SOURCES    = _seuil_fmt["sources"]
            TOLERANCE_MOTS = MIN_MOTS_CORPS - _seuil_fmt["plancher"]
            _mots_avant_conv, (mots, nb_src) = mots, _deficit_longueur_sources(art)
            print(f"     [CONVERSION] Article retombé à {_mots_avant_conv} mots après relance "
                  f"corrective — publié en BRÈVE de {mots} mots")
        # La relance ne part QUE sous le plancher dur (350), pas sous la cible
        # (500). Mesure du run du 30/07 : 9 relances d'étoffement sur 14
        # générations, soit une génération complète (~9 k tokens) payée deux
        # fois dans 64 % des cas — premier poste de dépense du run, pour un
        # résultat qui retombait de toute façon dans la bande 350-499 déjà
        # déclarée acceptable. Un article à 362 mots était donc régénéré pour
        # arriver à 450, alors qu'il était publiable en l'état.
        # La règle éditoriale n'est PAS affaiblie : le plancher de publication
        # reste 350 mots et 3 sources, exactement comme avant. Seul change le
        # moment où l'on dépense un aller-retour Groq.
        SEUIL_RELANCE_MOTS = MIN_MOTS_CORPS - TOLERANCE_MOTS  # 350
        if (BREVES_UNIQUEMENT and article_type == "breve"
                and (mots == 0 or mots < SEUIL_RELANCE_MOTS
                     or nb_src < MIN_SOURCES)):
            # Pas d'etoffement en mode breves : la longueur suit la matiere, et
            # c'est en comblant que le redacteur inventait. Depuis le 29/11 le
            # plancher de mots de la breve vaut 0 : ce rejet ne porte donc plus
            # que sur le SOURCING (moins de 2 sources distinctes) ou sur le cas
            # degenere d'un texte vide.
            _motif = ("texte vide" if mots == 0
                      else f"{nb_src} source(s) au lieu de {MIN_SOURCES}")
            print(f"     [REJET MATIÈRE] Brève de {mots} mots, {nb_src} source(s) citée(s) "
                  f"— {_motif}, les sources ne donnent pas la matière, "
                  "aucun étoffement")
            return False
        if mots < SEUIL_RELANCE_MOTS or nb_src < MIN_SOURCES:
            manque_mots = max(0, MIN_MOTS_CORPS - mots)
            manque_src = max(0, MIN_SOURCES - nb_src)
            details = []
            if manque_mots:
                details.append(f"{mots} mots au lieu de {MIN_MOTS_CORPS} minimum")
            if manque_src:
                details.append(f"{nb_src} source(s) citée(s) au lieu de {MIN_SOURCES} minimum")
            _lbl_fmt = "brève" if article_type == "breve" else "article"
            _perimetre = ("chapeau + faits" if article_type == "breve"
                          else "chapeau + faits + contexte + nuances")
            print(f"     [GARDE] {_lbl_fmt.capitalize()} trop court/peu sourcé ({' + '.join(details)}) — relance d'étoffement…")
            expand_msg = (
                f"Ton texte ne fait que {mots} mots ({_perimetre}) "
                f"(minimum {MIN_MOTS_CORPS}) et ne cite que {nb_src} source(s) (minimum {MIN_SOURCES})."
                if manque_mots and manque_src else
                f"Ton texte ne fait que {mots} mots ({_perimetre}) "
                f"(minimum {MIN_MOTS_CORPS})." if manque_mots else
                f"Ton texte ne cite que {nb_src} source(s) (minimum {MIN_SOURCES})."
            )
            if article_type == "breve":
                expand_msg += (" N'ouvre PAS 'contexte' ni 'nuances' : elles doivent "
                               "rester vides, développe uniquement 'faits'.")
            # Fournisseur gratuit (ETOFFER_AU_LIEU_DE_CONVERTIR) : jusqu'à 3 tours,
            # chacun ciblé sur des faits précis NON encore exploités. Les jetons ne
            # coûtent rien ; les seuils, eux, ne bougent pas. Sinon : un seul tour.
            _tours = 3 if (ETOFFER_AU_LIEU_DE_CONVERTIR and not ANCRAGE_STRICT
                          and article_type != "breve") else 1
            for _tour in range(_tours):
                if _tour > 0:
                    print(f"     [GARDE] Étoffement : tour {_tour + 1}/{_tours} "
                          f"({mots} mots, minimum {MIN_MOTS_CORPS})…")
                    expand_msg = (
                        f"Ton texte fait encore {mots} mots (minimum {MIN_MOTS_CORPS}) et "
                        f"cite {nb_src} source(s) (minimum {MIN_SOURCES}). Développe "
                        f"'faits', 'contexte' et 'nuances' avec des faits PRÉCIS tirés des "
                        f"sources et pas encore utilisés : chiffres, dates, noms, citations "
                        f"attribuées. Aucune généralité, aucune répétition, aucune "
                        f"reformulation d'une phrase déjà écrite.")
                art_expanded = generate(content, cat, extra_sources=extra, rss_url=item.get("url"),
                                        expand_feedback=expand_msg, article_type=article_type,
                                        previous_article=art)
                if isinstance(art_expanded, dict) and art_expanded:
                    art = art_expanded
                if article_type == "breve":
                    _reduire_en_breve(art)
                mots, nb_src = _deficit_longueur_sources(art)
                if mots >= MIN_MOTS_CORPS and nb_src >= MIN_SOURCES:
                    break
            if mots < MIN_MOTS_CORPS - TOLERANCE_MOTS or nb_src < MIN_SOURCES:
                print(f"     [REJET QUALITÉ] Toujours insuffisant après relance "
                      f"({mots} mots, {nb_src} source(s)) — rejet définitif")
                return False
            if mots < MIN_MOTS_CORPS:
                print(f"     [OK] Étoffement accepté sous tolérance : {mots} mots "
                      f"(< {MIN_MOTS_CORPS} mais ≥ {MIN_MOTS_CORPS - TOLERANCE_MOTS}), {nb_src} sources")
            else:
                print(f"     [OK] Étoffement réussi : {mots} mots, {nb_src} sources")

        # ── Pré-contrôle vitrine AVANT le fact-check (fournisseur gratuit) ────────
        # La grille vitrine est le DERNIER filtre et ne laisse aucune relance : un
        # article refusé pour « nuances 86 mots (minimum 91) » est perdu. La
        # corriger APRÈS le fact-check ferait échapper le texte réécrit à la
        # vérification — interdit. On la joue donc ICI, avant la chaîne de
        # vérification, avec la liste exacte des défauts, au plus 2 fois. La grille
        # (`showcase_quality`) n'est PAS modifiée : seul le rédacteur reçoit une
        # chance de corriger ce qu'elle refuse. Désactivé hors fournisseur gratuit.
        if ANCRAGE_STRICT and isinstance(art, dict):
            _avant_ancrage = _chapeau(art)
            _ok_a, _journal_a = ancrer_article(art, extra, contenu_origine=content,
                                               url_origine=item.get("url") or "")
            for _ligne_a in _journal_a:
                print(f"     [ANCRAGE] phrase retirée — {_ligne_a}")
            if not _ok_a:
                print(f"     [REJET ANCRAGE] {len(_journal_a)} phrase(s) absentes des sources : "
                      "trop de texte non étayé pour publier")
                return False
            if article_type == "breve" and not art.get("resume"):
                _secours = chapeau_de_secours(art, extra, contenu_origine=content,
                                              url_origine=item.get("url") or "",
                                              retire=_avant_ancrage)
                if not _secours:
                    print("     [REJET ANCRAGE] chapeau retiré et réécriture non "
                          "étayée — vérification évitée")
                    return False
                art["resume"] = [_secours]
                print(f"     [CHAPEAU] réécrit depuis les faits étayés — « {_secours[:110]} »")
            if article_type == "breve":
                _editeurs = editeurs_de_l_evenement(art, extra, contenu_origine=content,
                                                    url_origine=item.get("url") or "")
                print(f"     [ÉVÉNEMENT] {len(_editeurs)} éditeur(s) connu(s) sur le même "
                      f"fait : {', '.join(sorted(_editeurs)) or 'aucun'}")
                if len(_editeurs) < EVENEMENT_EDITEURS_MIN:
                    print("     [REJET ÉVÉNEMENT] un seul éditeur porte le fait : une brève "
                          "ne se construit jamais sur une seule source")
                    return False
            for _fait_a in _mise_en_forme_vitrine(art):
                print(f"     [MISE EN FORME] {_fait_a}")
            _plancher_a = _seuils(article_type)["plancher"]
            if _mots_totaux(art) < _plancher_a:
                print(f"     [REJET ANCRAGE] {_mots_totaux(art)} mots étayés, plancher {_plancher_a}")
                return False
        if (ETOFFER_AU_LIEU_DE_CONVERTIR and not ANCRAGE_STRICT
                and article_type == "actu" and isinstance(art, dict)):
            try:
                from showcase_quality import validate_generated_article as _vitrine_pre
            except Exception:
                _vitrine_pre = None
            if _vitrine_pre is not None:
                for _tv in range(2):
                    for _fait in _mise_en_forme_vitrine(art):
                        print(f"     [MISE EN FORME] {_fait}")
                    _ok_v, _why_v = _vitrine_pre(art, article_type)
                    if _ok_v:
                        break
                    print(f"     [PRÉ-VITRINE] tour {_tv + 1}/2 — défauts : " + " ; ".join(_why_v))
                    _fb_v = (
                        "Le contrôle de publication refuse ton texte pour : "
                        + " ; ".join(_why_v)
                        + ". Corrige UNIQUEMENT ces points et garde tout le reste. "
                        "Si une section est trop courte, ajoute des faits précis tirés des "
                        "sources (chiffres, dates, noms) — jamais de généralité ni de "
                        "répétition. Cite chaque source listée dans le texte par son "
                        "numéro, ou retire-la de la liste.")
                    if any("hiérarchie des sources" in _w for _w in _why_v):
                        _fb_v += (" La liste doit comporter au moins 1 source primaire "
                                  "(institution, organisme officiel) ET 2 sources "
                                  "secondaires (presse reconnue) : cite celles de la "
                                  "liste fermée qui répondent à ces catégories.")
                    _art_v = generate(content, cat, extra_sources=extra, rss_url=item.get("url"),
                                      expand_feedback=_fb_v, article_type=article_type,
                                      previous_article=art)
                    if isinstance(_art_v, dict) and _art_v:
                        art = _art_v
                for _fait in _mise_en_forme_vitrine(art):
                    print(f"     [MISE EN FORME] {_fait}")

        # ── Règle de publication par QUALITÉ des sources (liste blanche) ──
        # « Au moins une source primaire OU deux sources secondaires
        # indépendantes » — une pile de sources tertiaires (vulgarisation,
        # blogs, agrégateurs) ne suffit jamais, quel que soit leur nombre.
        bilan = bilan_qualite_sources(art.get("sources", []))
        art["qualite_sources"] = bilan
        if bilan["primaire"] < 1 and bilan["secondaire"] < 2:
            print(f"     [REJET SOURCES] Qualité insuffisante : "
                  f"{bilan['primaire']} primaire(s), {bilan['secondaire']} secondaire(s), "
                  f"{bilan['tertiaire']} tertiaire(s) — il faut ≥1 primaire ou ≥2 secondaires")
            return False

        # ── Passes 2/3 : fact-check + correction automatique ──
        # `contexte` : ce que seul le pipeline connaît au moment du verdict, et
        # qui manquait pour exploiter les 227 étiquettes de
        # `verification_log.json` (voir l'instrumentation dans
        # `verification.py`). Diagnostic seul — rien ne le relit.
        _contexte_verdict = {
            "titre_rss": str(item.get("title") or "")[:200],
            "matiere_faits_distincts": _audit.get("faits_distincts"),
            "matiere_redondance": round(_audit.get("redondance", 0), 3),
            "matiere_donnees_chiffrees": _audit.get("donnees_chiffrees"),
            "n_sources_injectees": len(_retenues),
            "n_sources_trouvees": len(extra),
            "n_sources_pertinentes": sum(
                1 for s in extra if s.get("_pertinence") == "pertinente") or None,
        }
        # Signal de veille, journalisé À CÔTÉ de l'issue. C'est la mesure
        # annoncée le 14/08 et jamais branchée : « quelques runs diront lequel
        # des deux signaux prédit la publication ». Sans ça, la veille alimente
        # la sélection depuis trois jours sans qu'on puisse dire si elle sert.
        # Diagnostic seul — rien ne le relit, aucune décision n'en dépend.
        _contexte_verdict["couverture"] = item.get("_couverture", 1)
        _v = item.get("_veille") or {}
        if _v:
            _contexte_verdict.update({
                "veille_heures_visible": _v.get("heures_visible"),
                "veille_passages": _v.get("passages"),
                "veille_age_h": _v.get("age_h"),
                "veille_n_flux_grappe": _v.get("n_flux_grappe"),
            })
        # 21/12 : la matière du rédacteur, à l'identique (mêmes coupes que
        # `generate`). Sans elle, le juge et le correcteur répondaient de mémoire.
        _extraits_verif = [{"url": _s.get("url"), "titre": _s.get("title"),
                            "texte": (_s.get("snippet") or "")[:SNIPPET_LEN_INJ]}
                           for _s in extra]
        if len(content or "") >= 200:
            _extraits_verif.append({
                "url": item.get("url"), "titre": item.get("title"),
                "texte": content[:20000 if _profond_inj else 2500]})
        art, statut_verif = verifier_article(art, article_type=article_type,
                                            avertissements=avertissements,
                                            contexte=_contexte_verdict,
                                            extraits=_extraits_verif)
        if statut_verif in ("rejete_sensible", "rejete_qualite"):
            # Messages déjà affichés dans verifier_article
            return False
        # Philosophie : empêcher qu'un mauvais article soit publié, pas en
        # publier un maximum. Si le protocole de vérification n'a pas pu
        # aller au bout (rate limit, erreur API), l'article N'EST PAS publié
        # — le sujet sera retenté au run suivant, la vérification n'est
        # jamais optionnelle.
        if statut_verif in ("erreur_verification", "non_verifie"):
            print(f"     [REJET PROTOCOLE] Vérification incomplète ({statut_verif}) — "
                  f"article non publié, le sujet sera retenté au prochain run")
            return False
        art["statut_verification"] = statut_verif

        # ── Re-contrôle déterministe APRÈS correction LLM ──
        # Le correcteur (passe 3) réécrit le texte APRÈS le passage des
        # garde-fous : sa sortie partait en publication sans re-vérification.
        # Constaté le 18/07 : phrases dupliquées mot pour mot entre sections
        # (jusqu'à 3 occurrences, attributions différentes) et corps sous le
        # plancher de 400 mots. Stratégie « réparer, pas éradiquer » (Nahil,
        # 18/07) : d'abord dédoublonnage déterministe gratuit (supprimer les
        # phrases quasi identiques au-delà de la 1re occurrence), et rejet
        # SEULEMENT si l'article reste sous le plancher après réparation —
        # signe que la duplication masquait un article creux. Pas de relance
        # Groq ici : le quota reste la ressource rare.
        if statut_verif == "corrige_automatiquement":
            # Le correcteur travaille sur le JSON complet : il peut rouvrir
            # 'contexte'/'nuances' d'une brève en croyant réparer une section
            # vide. On les revide AVANT de compter les mots, sinon le contrôle
            # de plancher validerait des sections qui ne seront pas rendues.
            if article_type == "breve":
                _reduire_en_breve(art)

            # ── CONTRÔLES BLOQUANTS LÉGAL / SANITAIRE APRÈS CORRECTION ───────
            # Priorité la plus haute du balayage du 03/08 : ces deux contrôles
            # sont BLOQUANTS et ne tournaient qu'AVANT `verifier_article`. Or
            # la passe 3 réécrit le texte ET la liste des sources — elle peut
            # donc réintroduire exactement ce qu'ils écartent.
            # La différence avec les autres contrôles non rejoués n'est pas de
            # degré : le défaut potentiel n'est pas « un mauvais article » mais
            # une mise en cause de personne ou une information de santé
            # publique sans source officielle. C'est-à-dire une exposition
            # juridique, pas un défaut éditorial.
            # Aucune réparation possible ici, contrairement aux attributions
            # fantômes : on ne « nettoie » pas un sujet sensible, on ne publie
            # pas. Le sujet repart au run suivant.
            _rejete_post, _raison_post = _est_rejete_sensible_deterministe(art)
            if _rejete_post:
                print(f"     [REJET POST-CORRECTION] Sujet sensible réintroduit par la "
                      f"correction : {_raison_post} — non publié")
                return False
            if sujet_sante_sans_source_officielle(art):
                print(f"     [REJET POST-CORRECTION] Sujet santé sensible sans source "
                      f"officielle après correction (la passe 3 réécrit aussi la liste "
                      f"des sources) — non publié")
                return False

            # ── ATTRIBUTIONS FANTÔMES APRÈS CORRECTION (03/08) ───────────────
            # C'est ce contrôle-là qui manquait, et il a coûté un retrait
            # public : l'article « L'IA Claude d'Anthropic s'échappe d'un
            # test » a été publié avec un chapeau ouvrant sur « Selon des
            # sources autorisées » — une attribution qui ne renvoie à aucune
            # source réelle, sur un journal dont l'attribution est la règle
            # fondatrice. Le garde-fou déterministe la détecte parfaitement :
            # rejoué sur le texte PUBLIÉ, il déclenche. Mais il ne tournait
            # qu'AVANT `verifier_article`, et la passe 3 réécrit le texte —
            # elle a réintroduit ce que la relance avait nettoyé.
            # Application directe de la leçon déjà écrite pour le sourcing le
            # 28/07 : tout contrôle placé avant `verifier_article` doit être
            # considéré comme invalidé par la passe 3. Même remède, même
            # stratégie « réparer, pas éradiquer » : on retire les attributions
            # invalides sans relance Groq, et on ne rejette que si le retrait
            # ne suffit pas.
            _fantomes_post = attributions_fantomes(art)
            if _fantomes_post:
                _art_nettoye = strip_attributions_invalides(art)
                if not attributions_fantomes(_art_nettoye):
                    art = _art_nettoye
                    print(f"     [RÉPARATION] {len(_fantomes_post)} attribution(s) fantôme(s) "
                          f"réintroduite(s) par la correction, supprimée(s) : "
                          f"{', '.join(_fantomes_post[:3])}")
                else:
                    print(f"     [REJET POST-CORRECTION] Attributions hors sources après "
                          f"correction et impossibles à retirer proprement "
                          f"({', '.join(_fantomes_post[:3])}) — non publié")
                    return False

            # ── ACTE DE REPORTAGE INVENTÉ APRÈS CORRECTION (20/08) ───────────
            # Rejoué ici pour la raison inscrite dans le tableau du 03/08 : la
            # passe 3 réécrit le texte et peut réintroduire ce qu'elle avait
            # nettoyé. Aucune réparation possible — retirer « contactée pour
            # clarification » laisserait une déclaration attribuée à un
            # organisme qui n'a rien déclaré. Rejet sec, comme le contrôle légal.
            _reportage = reportage_invente(art)
            if _reportage:
                print(f"     [REJET] acte de reportage inventé — ce journal ne "
                      f"contacte personne : « {_reportage[0][:110]} »")
                return False

            # ── CITATIONS [n] HORS LISTE APRÈS CORRECTION (05/08) ────────────
            # Même faille que les attributions fantômes ci-dessus, nouvelle
            # depuis le passage aux notes numérotées : la passe 3 réécrit la
            # liste 'sources' ET peut décaler la position d'un élément — un
            # [4] valide avant correction peut pointer sur la mauvaise source
            # après. Réparation déterministe (retrait du numéro, pas de la
            # phrase), rejet seulement si des citations invalides persistent.
            _citations_post = citations_hors_liste(art)
            if _citations_post:
                _art_sans_citation_ko = strip_citations_invalides(art)
                if not citations_hors_liste(_art_sans_citation_ko):
                    art = _art_sans_citation_ko
                    print(f"     [RÉPARATION] {len(_citations_post)} citation(s) hors liste "
                          f"réintroduite(s) par la correction, numéro(s) retiré(s) : "
                          f"{', '.join(_citations_post[:3])}")
                else:
                    print(f"     [REJET POST-CORRECTION] Citations hors liste après "
                          f"correction et impossibles à retirer proprement "
                          f"({', '.join(_citations_post[:3])}) — non publié")
                    return False

            if faits_repetitifs(art) or resume_repete_corps(art):
                _n_supp = _supprimer_phrases_dupliquees(art)
                if _n_supp:
                    print(f"     [RÉPARATION] {_n_supp} phrase(s) dupliquée(s) "
                          f"supprimée(s) après correction LLM")
            _mots_final = _mots_totaux(art)
            _restants = faits_repetitifs(art)
            # Le correcteur (passe 3) réécrit AUSSI la liste des sources et
            # peut en supprimer : les deux contrôles de sourcing les plus
            # importants (règle 7, 3 sources minimum ; règle de publication
            # ≥1 primaire OU ≥2 secondaires) tournaient AVANT la correction et
            # n'étaient jamais rejoués après. C'est ainsi que l'article Lidl a
            # été publié avec 2 sources (20 Minutes, Le Figaro) le 26/07 alors
            # qu'il en avait assez pour passer le contrôle initial. On les
            # rejoue ici — sans relance Groq (quota rare) : le sujet repart au
            # run suivant.
            _src_final = len(art.get("sources") or [])
            _bilan_final = bilan_qualite_sources(art.get("sources", []))
            art["qualite_sources"] = _bilan_final
            _sourcing_ko = (
                _src_final < MIN_SOURCES
                or (_bilan_final["primaire"] < 1 and _bilan_final["secondaire"] < 2)
            )
            if _mots_final < MIN_MOTS_CORPS - TOLERANCE_MOTS or _restants or _sourcing_ko:
                _defauts = []
                if _mots_final < MIN_MOTS_CORPS - TOLERANCE_MOTS:
                    _defauts.append(f"{_mots_final} mots (< {MIN_MOTS_CORPS - TOLERANCE_MOTS})")
                if _restants:
                    _defauts.append("répétitions résiduelles")
                if _src_final < MIN_SOURCES:
                    _defauts.append(f"{_src_final} source(s) après correction (< {MIN_SOURCES})")
                elif _sourcing_ko:
                    _defauts.append(
                        f"sourcing dégradé après correction "
                        f"({_bilan_final['primaire']} primaire(s), "
                        f"{_bilan_final['secondaire']} secondaire(s))")
                print(f"     [REJET POST-CORRECTION] Article dégradé même "
                      f"après réparation ({' + '.join(_defauts)}) — non "
                      f"publié, sujet retenté au prochain run")
                return False

        # La catégorie publiée est TOUJOURS celle du classifieur déterministe
        # (detect_category, lexique v2) — jamais celle choisie par le LLM, dont
        # la liste autorisée dans le prompt était incomplète (pas de "sante")
        # et dont le choix contredisait régulièrement le lexique.
        #
        # Elle est recalculée sur le TEXTE GÉNÉRÉ (titre + chapeau + faits +
        # contexte) et non plus sur le seul extrait RSS : un teaser tronqué de
        # quelques lignes ne contient presque aucun mot-clé propre au sujet, et
        # le lexique "science" — qui contient des mots très courants
        # (« étude », « chercheurs », « scientifique », « évolution ») — raflait
        # alors la mise par défaut, d'autant qu'il est 2e dans _CAT_PRIORITE et
        # gagne donc les égalités. C'est ce qui a classé en « science » un
        # article sur le bannissement de Huawei des réseaux télécoms (28/07) et
        # un article sur la CAN féminine (26/07). Repli sur la catégorie issue
        # du RSS si le texte généré ne déclenche aucun mot-clé.
        # ── Dédoublonnage FINAL, quel que soit le statut de vérification ─────
        #
        # Mesuré le 15/08 sur les 161 articles longs publiés : 107 déclenchent
        # `faits_repetitifs`, et **43 contiennent une phrase entière dupliquée
        # mot pour mot**. Exemple réellement en ligne, deux fois à l'identique
        # dans le même article :
        #
        #   « La gestion sanitaire des vagues de chaleur est un enjeu important
        #     pour les autorités de santé. »
        #
        # La réparation existait pourtant depuis le 18/07 — mais elle vivait
        # dans la branche `if statut_verif == "corrige_automatiquement"`. Un
        # article validé du PREMIER coup ne passait donc jamais dessus, et
        # c'est le cas le plus fréquent aujourd'hui. Le nettoyage était réservé
        # aux articles qu'on avait dû corriger, c'est-à-dire précisément à ceux
        # qui en avaient le moins besoin une fois corrigés.
        #
        # Le placer ici, dans le chemin COMMUN, le rend inconditionnel. Il est
        # déterministe, ne coûte aucun jeton, et ne peut que RETIRER une
        # répétition littérale — jamais réécrire une phrase ni en inventer une.
        #
        # Le plancher de mots est revérifié juste après : si supprimer les
        # doublons fait passer l'article sous le seuil, c'est que la
        # duplication masquait un article creux, et il n'est pas publié. C'est
        # la stratégie « réparer, pas éradiquer » (Nahil, 18/07), appliquée
        # cette fois à tous les articles.
        # ⚠ On appelle ici la variante STRICTE, pas
        # `_supprimer_phrases_dupliquees`. Cette dernière traite les phrases
        # « quasi identiques » (3 quintuplets communs, ou 62 % de similarité) —
        # seuils tolérables sur les seuls articles corrigés, mais destructeurs
        # appliqués à tous : mesuré sur le corpus, elle nettoie 131 articles
        # sur 161 en retirant 154 mots en médiane, et sur
        # `bulle-froide-atlantique` elle supprime 3 des 4 phrases de
        # « Contexte » — dont des phrases qui ne sont pas des doublons mais
        # simplement proches, deux énoncés sur l'AMOC dépassant facilement
        # 62 % de similarité.
        #
        # Un seuil calibré pour un cas rare devient un massacre appliqué au cas
        # général. On ne retient donc que l'indiscutable : la phrase répétée
        # MOT POUR MOT, qu'aucune relecture ne défendrait.
        _n_dup = _supprimer_phrases_identiques(art)
        if _n_dup:
            print(f"     [RÉPARATION] {_n_dup} phrase(s) répétée(s) mot pour mot "
                  f"supprimée(s) (statut « {statut_verif} »)")
            _mots_apres_dedup = _mots_totaux(art)
            _plancher = SEUILS_FORMAT.get(
                "breve" if article_type == "breve" else "article", {}).get("plancher", 0)
            if _plancher and _mots_apres_dedup < _plancher:
                print(f"     [REJET] {_mots_apres_dedup} mots après retrait des "
                      f"doublons (plancher {_plancher}) — la duplication masquait "
                      f"un article creux, non publié")
                return False

        # Même contrôle que le garde final, appliqué AVANT d'écrire la page :
        # la phrase répétée est retirée plutôt que la brève entière (16/12).
        _n_rep = retirer_repetitions_garde_final(art)
        if _n_rep:
            print(f"     [RÉPARATION] {_n_rep} phrase(s) qui répétaient une information "
                  f"retirée(s) (critère du garde éditorial final)")
            _plancher = SEUILS_FORMAT.get(
                "breve" if article_type == "breve" else "article", {}).get("plancher", 0)
            if _plancher and _mots_totaux(art) < _plancher:
                print(f"     [REJET] {_mots_totaux(art)} mots après retrait des redites "
                      f"(plancher {_plancher}) — non publié")
                return False
        if texte_sans_accents(art):
            print("     [REJET] TEXTE SANS ACCENTS — le modèle a rendu le texte sans "
                  "accents (moins de 1 % de lettres accentuées) : non publié")
            return False
        _reste_final = defauts_garde_final(art)
        if _reste_final:
            print(f"     [GARDE-FINAL] subsiste après correction : {', '.join(sorted(_reste_final))} "
                  f"— le garde éditorial final tranchera")

        _corps_cat = art.get("corps", {}) or {}
        _resume_cat = art.get("resume", "")
        if isinstance(_resume_cat, list):
            _resume_cat = " ".join(str(p) for p in _resume_cat)
        _texte_cat = " ".join(str(x or "") for x in (
            art.get("titre", ""), _resume_cat,
            _corps_cat.get("faits", ""), _corps_cat.get("contexte", ""),
        ))
        # ── Communication de marque : recontrôle sur le TEXTE GÉNÉRÉ ────────
        # Constat 30/07 : l'article « Amazon Prime Video organise Obsessed Fest
        # pour les fans de comédies romantiques » a été publié alors que le
        # candidat RSS sélectionné s'intitulait « De "Off Campus" à "Fourth
        # Wing", l'hégémonie de Prime Video » — un sujet culturel défendable,
        # 2e sur 75 au score. C'est la GÉNÉRATION qui a glissé vers l'événement
        # promotionnel trouvé dans les sources. Le filtre `_PR_MARQUE_RE` du
        # scoring ne pouvait rien voir : il s'applique à l'extrait RSS, pas au
        # texte produit. Même classe de piège que la catégorie calculée sur le
        # teaser — d'où le même remède, un recontrôle en aval.
        # Rejet définitif : un communiqué ne se répare pas en le réécrivant.
        if _PR_MARQUE_RE.search(_texte_cat[:1500]):
            _motif = _PR_MARQUE_RE.search(_texte_cat[:1500]).group(0)
            print(f"     [REJET] Communication de marque dans le texte généré "
                  f"(« {_motif} ») — le sujet a glissé du candidat vers un "
                  f"contenu promotionnel, non publié")
            return False

        _scores_cat = _scores_categories(_texte_cat)
        _best_cat   = max(_CAT_PRIORITE, key=lambda c: _scores_cat[c])
        # 24/12 : « Chine et États-Unis prolongent leur trêve douanière » partait en
        # Tech pour deux mots de la fin. Le titre et le chapeau disent le sujet :
        # quand ils désignent nettement une rubrique, le corps ne la change plus.
        # 25/12 : « après accord avec le laboratoire » suffisait à classer un
        # traitement du cancer en Science ; un mot faible ne désigne rien nettement.
        _scores_tete = _scores_categories(" ".join((art.get("titre", ""), _resume_cat)),
                                          faibles=False)
        _tete = max(_CAT_PRIORITE, key=lambda c: _scores_tete[c])
        if (_scores_tete[_tete] >= SCORE_CATEGORIE_MIN
                and sum(v == _scores_tete[_tete] for v in _scores_tete.values()) == 1):
            _best_cat, _scores_cat = _tete, _scores_tete
        if _scores_cat[_best_cat] < SCORE_CATEGORIE_MIN:
            _best_cat = "societe"
        if _best_cat != cat:
            print(f"     [CATÉGORIE] {cat} (extrait RSS) → {_best_cat} "
                  f"(texte généré, score {_scores_cat[_best_cat]})")
        art["categorie"] = _best_cat

        # Le badge public reflète le nombre de sources réellement citées
        # APRÈS correction, jamais le nombre fourni en entrée
        art["nb_sources"] = len(art.get("sources", []))

        # Compter les mots finaux pour le système de scoring longueur ET le
        # badge public (chapeau + corps — voir _mots_totaux)
        art["nb_mots"] = _mots_totaux(art)
        # Format publié — porté jusqu'à l'index et aux cartes d'accueil : un
        # lecteur doit savoir avant de cliquer qu'il ouvre une brève de 130
        # mots et pas un article. C'est la contrepartie honnête du format.
        art["format"] = "breve" if article_type == "breve" else "article"

        # Après la correction, qui peut réécrire les sources : dernière lecture.
        for _l in dates_sources.dater(art, extra, _date_source, effacer=True):
            print(f"     [DATES] {_l}")
        try:
            html = build_article_html(art, date_pub)
        except Exception as _html_err:
            import traceback as _tb3
            print(f"     [DEBUG strftime] TRACEBACK COMPLET:")
            print(_tb3.format_exc())
            raise

        # Fix 1 - synchroniser nb_sources avec les sources REELLEMENT rendues.
        #
        # Le modele remplit lui-meme `nb_sources` (regle 22 du prompt) : on ne
        # lui fait pas confiance, on compte le rendu. Mais ce controle a deja
        # ecrase le vrai compte par ZERO deux fois :
        #   30/10 : le motif cherchait `<li>` et les notes sont `<li id=...>`
        #   09/12 : le motif exigeait `class` en PREMIER attribut du conteneur,
        #           alors que le rendu ecrit
        #           `<section aria-label="Sources" class="sources">`.
        #           La breve du CHU de Bordeaux citait 6 sources et l'index a
        #           enregistre `nb_sources: 0` ; les cartes affichaient
        #           « 0 sources ».
        #
        # On ne depend donc plus du CONTENEUR, dont l'ordre des attributs a
        # casse ce controle deux fois : on compte les ancres `id="source-N"`,
        # qui sont ce que les notes numerotees visent reellement.
        real_nb = len(re.findall(r'<li[^>]+id="source-\d+"', html))
        _declare = len(art.get("sources") or [])
        # FAIL-CLOSED : un rendu illisible n'est pas un article sans source.
        # Ecrire 0 ici serait confondre « aucune source » et « aucune mesure »,
        # le defaut recense dans CLAUDE.md pour tout instrument de ce depot.
        if real_nb == 0 and _declare > 0:
            print(f'     [SOURCES] /!\\ compte illisible dans le HTML rendu - '
                  f'{_declare} source(s) du tableau conservee(s)')
            real_nb = _declare
        if real_nb != art.get("nb_sources", 0):
            # Patcher le HTML inline pour que le chiffre affiche soit juste
            html = re.sub(
                rf'\b{art["nb_sources"]}\s+sources?\s+vérifi',
                f'{real_nb} sources vérifi', html
            )
            html = re.sub(
                rf'<span[^>]*>\s*{art["nb_sources"]}\s+sources?\s*</span>',
                f'<span style="color:var(--blue);font-weight:600">{real_nb} sources</span>',
                html
            )
            art["nb_sources"] = real_nb

        (ARTICLES / f"{art['slug']}.html").write_text(html, encoding="utf-8")
        save_to_index(art, date_pub)
        new_pub.add(item["id"])
        print(f"     ✓ {art['slug']}.html ({art['nb_sources']} src, {art.get('nb_mots', 0)} mots)")
        return True

    except QuotaJournalierEpuise:
        raise  # remonte à la boucle principale : arrêter le run, pas juste ce sujet
    except ValueError as e:
        print(f"     [REJET] {e}")
    except json.JSONDecodeError:
        print(f"     [ERREUR JSON] Réponse Groq non parseable")
    except Exception as e:
        import traceback as _tb
        err = str(e)
        if "401" in err or "invalid_api_key" in err.lower() or "authentication" in err.lower():
            print(f"     [ERREUR GROQ] Clé API invalide ou expirée — vérifier GROQ_API_KEY dans les secrets GitHub")
        elif "429" in err or "rate_limit" in err.lower():
            print(f"     [ERREUR GROQ] Rate limit atteint — quota journalier/mensuel Groq épuisé")
        elif "model" in err.lower() and ("not found" in err.lower() or "deprecated" in err.lower()):
            print(f"     [ERREUR GROQ] Modèle llama-3.3-70b-versatile indisponible : {err}")
        else:
            import traceback as _tb2
            tb_str = _tb2.format_exc()
            print(f"     [ERREUR] {type(e).__name__}: {err}")
            print(tb_str)
            if isinstance(e, (NameError, TypeError, AttributeError, LookupError, ImportError)):
                _PLANTAGES.append(f"{type(e).__name__}: {err[:120]}")
    return False


def run(dry_run=False, text_input=None, nb_max=36):
    # nb_max 18 -> 36 (26/07, passage à 2 runs/jour au lieu de 4) : en
    # regroupant matin+soir sur 2 créneaux au lieu d'étaler sur des runs
    # manuels supplémentaires dans l'après-midi, chaque run doit tenter deux
    # fois plus de sujets pour ne pas publier moins d'articles au total.
    # nb_max 12 -> 18 (23/07, retour Nahil) : plusieurs runs récents montrent
    # que le quota Groq n'est PAS le facteur limitant (budget encore large en
    # fin de run) — c'est le taux de rejet éditorial (angle insuffisant,
    # sources insuffisantes, sujet sensible) qui borne le volume publié à
    # 1-2 articles sur 12 essayés. Plus de candidats testés par créneau =
    # plus de chances de trouver des sujets qui passent les garde-fous, sans
    # rien assouplir. Le garde-fou de budget (_BUDGET_SECONDES, 4h) protège
    # toujours contre un run qui dépasserait le timeout GitHub.
    published = load_published()
    new_pub   = set()
    MOIS = ["janvier","février","mars","avril","mai","juin",
            "juillet","août","septembre","octobre","novembre","décembre"]
    now      = datetime.now()
    # Heure AFFICHÉE = heure réelle de génération de l'article (demande de
    # Nahil, 22/07) — recalculée pour chaque article dans la boucle
    # ci-dessous plutôt que figée une fois pour tout le run.
    date_pub = f"{now.day} {MOIS[now.month-1]} {now.year}, {now.strftime('%Hh%M')}"

    if text_input:
        item = {
            "id":          hashlib.md5(text_input.encode()).hexdigest()[:14],
            "title":       text_input[:80],
            "url":         "",
            "content":     text_input,
            "source_name": "Manuel",
            "date":        datetime.now().strftime("%a, %d %b %Y %H:%M:%S +0000"),
            "_score":      50,
            "_cat":        detect_category(text_input),
        }
        generer_article(item, dry_run, published, new_pub, date_pub)

    else:
        # ── Étape 1 : collecter tous les candidats de toutes les sources ──
        print("\n[COLLECTE RSS]")
        # Fenêtre anti-doublon : ~14 jours d'articles (10/jour max × 14)
        published_topics = {a.get("titre", "") for a in load_index()[:140]}
        tous_candidats   = []

        _STATS_REJETS.clear()
        _STATS_REJETS_SOURCE.clear()
        _SOUS_SEUIL.clear()
        rendement: dict[str, tuple[int, int]] = {}  # source → (collectés, retenus)
        brut_total = 0
        _flux = [(src, fetch_rss(src)) for src in RSS_SOURCES]
        _signal = [i for src in RSS_SIGNAL for i in fetch_rss(src)]
        _n_couverts = couverture.annoter(
            [i for _, items in _flux for i in items] + _signal, _age_heures)
        print(f"  [COUVERTURE] {_n_couverts} article(s) sur un fait repris par au moins "
              f"{couverture.COUVERTURE_MIN} rédactions ({len(_signal)} lus pour la mesure seule)")
        for src, items in _flux:
            brut_total += len(items)
            retenus_src = 0
            deja_vus = {i["id"] for i in tous_candidats}
            # Dédup par TITRE en plus de l'id : l'id est un hash de l'URL, donc
            # la même dépêche reprise par deux flux (ou republiée avec une URL
            # de tracking) passait deux fois. Constat 30/07 : « En Gironde,
            # 80 hectares dédiés aux recherches forestières » a occupé DEUX des
            # 31 places de sélection et a été généré deux fois — ~26 k tokens
            # brûlés pour le même sujet, tous deux rejetés.
            deja_titres = {_titre_norme(i["title"]) for i in tous_candidats}
            for item in items:
                if item["id"] in published or item["id"] in deja_vus:
                    continue
                if _titre_norme(item["title"]) in deja_titres:
                    continue
                scored = filtrer_et_classer([item], src["name"], published_topics, seuil_score=20)
                if scored:
                    tous_candidats.extend(scored)
                    retenus_src += len(scored)
            rendement[src["name"]] = (len(items), retenus_src)

        # Rapport de rendement : une source en erreur est déjà visible via
        # [RSS ERREUR], mais une source qui répond 200 en renvoyant 0 article
        # ne l'était PAS — c'est ainsi qu'un flux Atom lu comme du RSS est
        # resté muet pendant des semaines en paraissant fonctionner. On liste
        # donc explicitement les sources sans rendement à chaque run.
        muettes = [n for n, (c, _) in rendement.items() if c == 0]
        if muettes:
            print(f"\n  [RENDEMENT] {len(muettes)} source(s) sans aucun article "
                  f"(0 collecté, sans erreur HTTP) : {', '.join(muettes)}")
        steriles = [n for n, (c, r) in rendement.items() if c > 0 and r == 0]
        if steriles:
            print(f"  [RENDEMENT] {len(steriles)} source(s) dont aucun article ne "
                  f"passe le filtre éditorial : {', '.join(steriles)}")
        actives = sum(1 for c, _ in rendement.values() if c > 0)
        print(f"  [RENDEMENT] {actives}/{len(RSS_SOURCES)} sources actives — "
              f"{brut_total} articles collectés avant filtre")

        print(f"\n[SCORING] {len(tous_candidats)} candidats après filtre")

        # Où meurent les articles collectés ? Sans ce décompte, la perte entre
        # la collecte et le scoring (~88 %) est un trou noir : impossible de
        # savoir si le barème écarte du bruit ou de vrais sujets.
        if _STATS_REJETS:
            total_rej = sum(_STATS_REJETS.values())
            print(f"  [REJETS] {total_rej} article(s) écarté(s) par le filtre éditorial :")
            for motif, n in _STATS_REJETS.most_common():
                print(f"    {n:>5}  ({100*n/total_rej:4.1f} %)  {motif}")
            print(f"  [REJETS] sources les plus filtrées : " + ", ".join(
                f"{s} ({n})" for s, n in _STATS_REJETS_SOURCE.most_common(6)))
        _bilan_sous_seuil(len(tous_candidats))

        # ── Étape 2 : afficher le classement ──
        tous_candidats.sort(key=lambda x: x["_score"], reverse=True)
        # Classifier les candidats avant affichage (sans Groq, purement déterministe)
        for c in tous_candidats:
            c["_type"] = classifier_type_article(c["title"], c.get("content", ""))

        print(f"{'─'*78}")
        print(f"  {'SCORE':>5}  {'TYPE':<18}  {'CATÉGORIE':<12}  TITRE")
        print(f"{'─'*78}")
        for c in tous_candidats[:20]:
            t = {"actu": "ACTU", "dossier_portrait": "DOSSIER/portrait",
                 "dossier_science": "DOSSIER/science", "rejete": "REJETÉ"}.get(c["_type"], c["_type"])
            print(f"  {c['_score']:>5}  {t:<18}  {c.get('_cat','?'):<12}  {c['title'][:40]}")
        print(f"{'─'*78}")

        # ── Étape 3 : sélection par quota catégorie ──
        selection = selectionner_meilleurs(tous_candidats, nb_max=nb_max)
        print(f"\n[SÉLECTION] {len(selection)} articles retenus sur {len(tous_candidats)} candidats")
        _sel_prot = sum(1 for c in selection if _est_presse_protegee(c.get("url") or ""))
        _cand_prot = sum(1 for c in tous_candidats if _est_presse_protegee(c.get("url") or ""))
        print(f"  [SÉLECTION-LISIBILITÉ] {_sel_prot}/{len(selection)} sujets retenus "
              f"et {_cand_prot}/{len(tous_candidats)} candidats viennent de la presse "
              "protégée : article d'origine jamais lu, titre + résumé RSS seulement "
              "(MESURE SEULE)")

        # ── Étape 4 : générer les articles sélectionnés ──
        # Budget : le job GitHub a 5 h (timeout-minutes: 300) et la génération
        # démarre à 01h05/13h05 Paris pour un déploiement à ~06h/18h. On
        # s'arrête à 4 h car le budget est vérifié ENTRE deux articles : un
        # dernier article entamé juste sous la limite peut encore prendre
        # ~20 min (8 cycles de rate limit + relances) — 4 h + marge < 5 h.
        _pipeline_start = time.time()
        _BUDGET_SECONDES = 4 * 60 * 60  # 4 heures
        # ── Répartition du quota entre formats — revu le 05/08 (Nahil) ───────
        # Le format brève (02/08) répondait à un déficit de MATIÈRE, pas à un
        # choix éditorial : sur 150 mots de matière réelle, 500 mots demandés
        # ne pouvaient produire que du remplissage. Depuis, le sourcing par
        # question (05/08) va chercher du droit primaire, des séries
        # statistiques et des organismes de vérification en plus des dépêches
        # — la matière qui manquait est en grande partie revenue.
        # Décision de Nahil : viser PEU d'articles, LONGS et EXCELLENTS,
        # plutôt qu'un volume de brèves. QUOTA_ARTICLES_LONGS couvre donc la
        # quasi-totalité de la sélection — la brève n'est plus le format par
        # défaut, elle reste le SEUL filet de sécurité : la conversion
        # automatique (`CONVERSION_BREVE_SI_COURT`, plus bas dans
        # `generer_article`) continue de basculer un sujet qui n'atteint
        # vraiment pas le plancher article, au lieu de le rejeter — un sujet
        # ponctuellement mince n'est pas perdu, il change juste de format.
        # Si le quota Groq redevient la vraie contrainte (moins de clés que
        # prévu), redescendre ce nombre est le seul paramètre à bouger.
        #
        # ── Constat du 10/08 : la contrainte est REVENUE, non corrigée ici ───
        # Quatre jours sans publication (dernier article : 05/08, 15h09). Les
        # runs sélectionnent 34 sujets, en tentent 1 à 9, épuisent le quota et
        # publient zéro — aucun n'atteint même la grille vitrine. La fenêtre
        # glissante ne se recharge jamais : le run suivant démarre déjà à sec.
        #
        # La capacité n'a PAS baissé : le quota Groq est par COMPTE, pas par
        # clé, donc les 23 clés d'avant valaient déjà ce que valent les 11
        # d'aujourd'hui (voir `diagnostic_cles_groq`). C'est la DEMANDE qui a
        # doublé le 05/08 — dernier jour de publication : ce plafond est passé
        # de 4 à 30, la cible d'article de 500 à 800 mots, et la brève a cessé
        # d'être le format par défaut. Un sujet coûte donc ~3× plus qu'avant.
        # Le plafond réellement appliqué n'est PAS ce 30 (voir ci-dessous).
        # ⚠ LIGNE SOUS CONTRAT — ne pas la réécrire sans lire `run_pipeline.py`.
        # C'est le wrapper que lance le workflow, pas ce fichier directement :
        # il patche le source à la volée et cherche cette affectation par sa
        # chaîne littérale exacte (marqueur « budget formats vitrine »). La
        # transformer en expression calculée fait échouer TOUT le pipeline au
        # démarrage, et la citer dans un commentaire la rend « dupliquée » —
        # les deux erreurs commises le 10/08. Le plafond effectivement appliqué
        # se règle dans `run_pipeline.py`, pas ici.
        QUOTA_ARTICLES_LONGS = 30
        budget_formats = {"longs_restants": QUOTA_ARTICLES_LONGS}
        print(f"\n[GÉNÉRATION] budget : {QUOTA_ARTICLES_LONGS} article(s) long(s), "
              f"puis brèves sur les {max(0, len(selection) - QUOTA_ARTICLES_LONGS)} sujets suivants")
        # ── Réserve de quota : ne pas vider la fenêtre glissante (10/08) ─────
        # Boucle de famine observée du 05 au 10/08 : chaque run entame des
        # sujets jusqu'à l'épuisement total, n'en publie aucun, et laisse la
        # fenêtre de 24 h à sec — le run suivant démarre sans rien et ne peut
        # tenter que 1 à 2 sujets, qui meurent à leur tour. Quatre jours sans
        # publication, alors que la capacité n'avait pas bougé.
        # On plafonne donc les TENTATIVES, pas seulement les acceptations : le
        # run s'arrête en laissant du quota, ce qui permet au suivant d'aller
        # au bout de quelques sujets au lieu de mourir en route. Un sujet non
        # tenté n'est pas perdu — il revient dans la sélection du run suivant.
        # Calibré sur la mesure : les runs des 08-10/08 ont entamé 7 à 9 sujets
        # avant l'épuisement, donc s'arrêter à 6 laisse une réserve réelle.
        # RELEVÉ le 11/08 (Nahil, priorité absolue : un seul article mais
        # parfait, budget non contraignant) : le run du 11/08 12h24 a épuisé
        # ses 6 tentatives sans succès (angle insuffisant ×2, sujet sensible,
        # Ebola, troncature, conversion brève) alors que 35 sujets restaient
        # disponibles après sélection. Le plafond de 6 protégeait le quota du
        # run SUIVANT — utile en temps normal, contre-productif tant que
        # l'objectif est un seul article réussi coûte que coûte. À rabaisser
        # une fois la recette validée et le rythme normal repris.
        # ⚠ 20/08 — ce plafond « laisse du quota au créneau suivant ». Il
        # protégeait le TPD de 100 000 tokens de Groq, partagé entre deux runs
        # sur une fenêtre glissante de 24 h. Mistral offre 1 milliard de tokens
        # par mois : un run de 20 sujets en consomme ~400 000, soit 0,04 %.
        # Le plafond n'économise plus rien et coûte des sujets — constat de
        # Nahil : « je ne veux pas quelques sujets de plus, je veux TOUS les
        # sujets ». Sur une fenêtre large on tente donc toute la sélection ;
        # le vrai garde-fou reste `_BUDGET_SECONDES`, qui protège du timeout
        # GitHub et qui, lui, est une contrainte réelle.
        MAX_TENTATIVES_PAR_RUN = (
            999 if fenetre_du_modele(GROQ_MODEL) >= 100_000 else 20)
        _tentatives = 0
        for item in selection:
            elapsed = time.time() - _pipeline_start
            if elapsed > _BUDGET_SECONDES:
                print(f"  [BUDGET] {elapsed/60:.1f} min écoulées — arrêt pour éviter le timeout GitHub (budget={_BUDGET_SECONDES//60} min)")
                break
            if _tentatives >= MAX_TENTATIVES_PAR_RUN:
                print(f"  [RÉSERVE] {_tentatives} sujets tentés — arrêt volontaire pour "
                      f"laisser du quota au créneau suivant. Les {len(selection) - _tentatives} "
                      f"sujets restants repartiront dans la prochaine sélection.")
                break
            _tentatives += 1
            _choisir_modele_du_sujet()
            try:
                _now_article = datetime.now()
                date_pub = f"{_now_article.day} {MOIS[_now_article.month-1]} {_now_article.year}, {_now_article.strftime('%Hh%M')}"
                if generer_article(item, dry_run, published, new_pub, date_pub, published_topics,
                                   budget_formats=budget_formats):
                    # Ajouter le titre généré à published_topics pour éviter les doublons dans la même session
                    published_topics.add(item.get("title", ""))
            except QuotaJournalierEpuise:
                print(f"\n  [ARRÊT] Quota Groq épuisé sur toutes les clés, et aucune "
                      f"ne se libère dans les {ATTENTE_MAX_LIBERATION // 60} min. "
                      f"Le TPD est une fenêtre GLISSANTE de 24 h (pas un reset à "
                      f"minuit) : les tokens brûlés hier après-midi pèsent encore "
                      f"ce matin. Les sujets restants seront retentés au prochain "
                      f"créneau.")
                break
            if _panne_programme() and not new_pub:
                print(f"  [PANNE PROGRAMME] {PLANTAGES_MAX} sujets morts de la même erreur de "
                      f"code, aucune brève : arrêt du run — {_panne_programme()}")
                break
            time.sleep(1)

    if new_pub and not dry_run:
        rebuild_index()

    save_published(published | new_pub)
    _bilan_lecture()
    print(f"\n{'='*50}")
    print(f"Terminé — {len(new_pub)} article(s) publié(s)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--text", type=str, help="Texte source libre")
    parser.add_argument("--rebuild", action="store_true", help="Reconstruire index+catégories sans générer d'articles")
    args = parser.parse_args()

    import atexit; atexit.register(_unifier_pages)
    if args.rebuild:
        rebuild_index()
        build_category_pages()
        print("Rebuild terminé.")
        exit(0)

    _init_used_images()

    if not GROQ_KEY:
        print("ERREUR : GROQ_API_KEY manquant dans .env / secrets GitHub")
        exit(1)
    active_keys = len(GROQ_KEYS_SECONDAIRES)
    if active_keys:
        print(f"[INFO] {active_keys} clé(s) Groq de secours détectée(s) — bascule automatique si rate limit")
    diagnostic_cles_groq()

    run(dry_run=args.dry_run, text_input=args.text)

