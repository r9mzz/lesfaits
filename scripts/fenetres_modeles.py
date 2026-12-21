# -*- coding: utf-8 -*-
"""Fenêtre par modèle — partagée entre la génération et la vérification.

Cette table vivait dans `pipeline.py` seul, et `verification_legacy.py` portait
en dur la valeur Groq (11 500). Conséquence mesurée le 19/08 : sur les articles
les plus longs, la réservation du CORRECTEUR tombait à 2 500 tokens alors qu'il
doit réécrire l'article entier plus ses sources. Il tronquait, le JSON devenait
invalide, et ça ressortait en « Erreur API correction ».

Effet inversé, comme la famine de complétion du 15/08 : plus l'article est long
et bien sourcé, plus le correcteur est étranglé. Le jour où le fournisseur
change, les deux côtés doivent apprendre la nouvelle fenêtre ensemble — d'où
ce module, qui ne dépend de rien et ne crée aucun cycle d'import.
"""

FENETRE_PAR_DEFAUT = 12_000

_TPM_PAR_MODELE_GEN = {
    "llama-3.3-70b-versatile": 12_000,
    "openai/gpt-oss-120b": 8_000,
    "openai/gpt-oss-20b": 8_000,
    "qwen/qwen3.6-27b": 8_000,
    "llama-3.1-8b-instant": 6_000,
    # Relevé sur la grille « Free Plan Limits » de Groq le 17/08, après le
    # retrait de llama-3.3-70b : ce sont les DEUX seules entrées de l'offre
    # gratuite dont la fenêtre laisse tourner le format long. 70 000 TPM, et
    # surtout TPD affiché « — » : aucun plafond journalier.
    #
    #   modèle                    TPM     prompt nominal   reste pour ÉCRIRE
    #   llama-3.3-70b (retiré)  12 000       10 021             1 479
    #   gpt-oss-120b / qwen      8 000       10 021               200
    #   groq/compound           70 000       13 355             3 500
    #
    # À 70 000, la matière n'est plus coupée du tout (prompt complet, 10 × 950
    # caractères) et la réservation bute sur NOTRE plafond, plus sur la fenêtre.
    #
    # ⚠ AVANT DE LES CHOISIR — ce ne sont pas des modèles nus mais le système
    # agentique de Groq, qui dispose d'outils côté serveur (recherche web).
    # Un modèle qui peut aller chercher un fait ailleurs peut introduire dans
    # l'article une information ABSENTE des extraits fournis : c'est la règle 5
    # de la charte, celle sur laquelle tout le reste repose. À vérifier sur un
    # run contrôlé avant d'en faire le modèle par défaut, jamais à supposer.
    # ⚠ 8 000, PAS les 70 000 de la grille tarifaire. Mesuré le 17/08 : Groq
    # facture `groq/compound` sur le compteur d'`openai/gpt-oss-120b`, comme
    # le dit son propre refus — « Rate limit reached for model
    # openai/gpt-oss-120b … on tokens per minute (TPM): Limit 8000 ». Compound
    # n'est pas un modèle mais un système bâti dessus : il hérite du plafond
    # et n'y échappe pas. Déclarer 70 000 a fait envoyer des requêtes de
    # 17 000 tokens, refusées 40 fois sur 40 en « 413 Request Entity Too
    # Large ». C'est la cause des zéro article du run de 18h58.
    # ⚠ VALEURS RELAYÉES, DÉMENTIES PAR LA CONSOLE LE 30/08. Relevé sur
    # `admin.mistral.ai/organization` (page Limites), compte de la clé 1 :
    #
    #   mistral-large-2512     250 000 TPM   0,07 requête/seconde
    #   mistral-medium-2505    375 000 TPM   0,42
    #   mistral-medium-latest   25 000 TPM   0,83   ← l'alias est 15× plus bas
    #                                                 que la version datée
    #   mistral-small-2603      50 000 TPM   0,83
    #
    # Les 500 000 ci-dessous sont donc le DOUBLE du réel pour `large`. Sans
    # effet pratique — nos prompts pèsent 9 000 à 14 000 tokens, très en
    # dessous des deux valeurs — mais la table ment, et c'est elle qu'on relit
    # pour décider. Elles ne sont PAS corrigées ici sans mesure par modèle :
    # ces chiffres valent pour le compte de la clé 1, et les clés 2 et 3
    # appartiennent à d'autres comptes dont le palier n'a pas été relevé.
    #
    # ⚠ CE QUE LA TABLE NE MODÉLISE PAS, et qui borne réellement les runs :
    # les REQUÊTES PAR SECONDE. À 0,07/s sur `large`, un run de ~272 appels
    # attend 65 minutes de plancher incompressible. C'est l'explication des
    # runs de 4 h mesurés les 27-28/08, et rien dans le pipeline n'en tient
    # compte.
    #
    # Le « 1 milliard de tokens par mois » qui figurait ici est faux : la clé 1
    # rend 402 après 15,3 M tokens consommés (console, 30/08).
    #
    # Ancien commentaire, conservé pour mémoire de ce qui était supposé :
    # Mistral, palier gratuit : 500 000 tokens/minute et 1 milliard/mois — soit
    # 62 fois la fenêtre de Groq. Nos requêtes d'article (~11 900 tokens) y
    # pèsent 2 % : la réservation d'écriture ne coupe alors plus rien, ce qui
    # est le but. ⚠ Un modèle ABSENT de cette table retombe sur 12 000 par
    # défaut dans le runtime historique. Le banc A/B, lui, refuse désormais de
    # comparer un modèle dont la fenêtre n'a pas été vérifiée : une valeur
    # supposée modifierait la quantité de matière fournie et fausserait le
    # verdict éditorial.
    "mistral-large-latest": 500_000,
    # ⚠ 12/10 — valeurs RELEVÉES sur la console (organisation u1434499021,
    # palier gratuit, page Limites) : `mistral-medium-latest` 20 000 TPM,
    # `ministral-14b-2512` 937 500 TPM. Avec 500 000 supposés, les requêtes
    # d'article (prompt + réservation d'écriture) dépassaient 20 000 : refus 429
    # sur toutes les clés dès le premier article, 8 cycles d'attente, zéro
    # publication (run du 06/10). Absent de la table, `ministral-14b-2512`
    # retombait à 12 000 : réservation d'écriture de 2 098 tokens, brouillons
    # vides ou de quelques dizaines de mots (run du 11/10).
    "mistral-medium-latest": 20_000,
    "ministral-14b-2512": 937_500,
    # Gemini, palier gratuit AI Studio. Valeur SUPPOSÉE, à confirmer sur la
    # console du compte au premier essai : ~1 000 000 TPM annoncés pour les
    # Flash (cf. CLAUDE.md, comparaison du 18/08). 250 000 par prudence — très
    # au-dessus d'un prompt d'article (9 000 à 14 000), donc rien n'est coupé.
    # Le vrai plafond est le débit : 15 requêtes/min et 250 à 1 500/jour.
    # Cerebras, palier gratuit (api.cerebras.ai/v1). Valeurs SUPPOSÉES, à lire sur
    # l'en-tête `x-ratelimit-limit-tokens-minute` au premier essai : ~60 000 TPM,
    # ~1 000 000 tokens/jour. Au-dessus d'un prompt d'article (9 000-14 000).
    "gpt-oss-120b": 60_000,
    "llama-3.3-70b": 60_000,
    "qwen-3-235b-a22b-instruct-2507": 60_000,
    # NVIDIA NIM, endpoints gratuits (integrate.api.nvidia.com/v1). Pas de TPM
    # publié, ~40 requêtes/min : on déclare une grande fenêtre pour que rien ne
    # soit coupé (contextes de 128 000 à 1 000 000). Identifiants SUPPOSÉS, à
    # confirmer avec GET /v1/models au premier essai.
    "nvidia/nemotron-3-ultra-550b-a55b": 500_000,
    "nvidia/nemotron-3-super-120b-a12b": 500_000,
    "deepseek-ai/deepseek-v4.1-flash": 500_000,
    "google/gemma-4-31b-it": 500_000,
    # 21/12 — nemotron-3-ultra hors service chez NVIDIA (« DEGRADED ») depuis le
    # 19/12. Candidats de remplacement relevés par GET /v1/models le 21/12 ;
    # même convention que ci-dessus (pas de TPM publié, grande fenêtre).
    "moonshotai/kimi-k3.1-pro": 500_000,
    "z-ai/glm-5.3-flash": 500_000,
    "minimaxai/minimax-m3.1-flash": 500_000,
    # 21/12 - `qwen/qwen4-35b-a3b`, modele de redaction en service depuis la
    # panne de `nemotron-3-ultra` (400 DEGRADED, 60/60 appels perdus au run
    # 50735826914). MESURE : sans entree ici, `.get(GROQ_MODEL, 12_000)` rend
    # le defaut Groq et `_profond` passe a faux, ce qui ramene le budget de
    # matiere des breves de ~15 000 a 2 600 caracteres - le regime qui avait
    # produit 13 breves sur 16 sans aucun chiffre. SUPPOSE, comme ses voisins
    # NVIDIA : pas de TPM publie sur le palier gratuit. A confirmer par
    # l'en-tete de debit au premier run, pas a deviner une seconde fois.
    "qwen/qwen4-35b-a3b": 500_000,
    "gemini-3.8-flash": 250_000,
    # 21/12 — ids relevés par GET /models le 21/12 (Gemini 3.8 saturé en 503,
    # 2.5 retiré aux nouveaux comptes ; Mistral Large interdit au palier).
    # Valeurs SUPPOSÉES, même convention que les autres paliers gratuits.
    "gemini-3.7-flash": 250_000,
    "gemini-3.5-flash": 250_000,
    "nvidia/nemotron-3.5-super-vl-120b-a12b": 500_000,
    "gemini-3.6-flash": 250_000,
    "mistral-medium-2604": 300_000,
    "gemini-2.5-flash": 250_000,
    "gemini-2.0-flash": 250_000,
    "mistral-small-latest": 500_000,
    "open-mistral-nemo": 500_000,
    "groq/compound": 8_000,
    "groq/compound-mini": 8_000,
}


# ── FENÊTRE D'ESSAI — mesure seulement, jamais la production ────────────────
# `FENETRE_ESSAI` permet de donner à UN essai de fournisseur la fenêtre qu'on
# suppose être la sienne, sans l'écrire dans la table partagée. Pour éviter
# qu'une variable d'environnement résiduelle ne modifie la production, elle
# n'est honorée que si le workflow d'essai pose aussi ESSAI_FOURNISSEUR=1.
def fenetre_essai() -> int | None:
    """Fenêtre imposée pour un essai explicite, sinon None.

    `FENETRE_ESSAI` seule ne doit jamais influencer la production. Le garde
    `ESSAI_FOURNISSEUR=1` rend le canal opt-in et limite sa portée au workflow
    de diagnostic. Une valeur illisible ou non positive est ignorée.
    """
    import os
    if (os.getenv("ESSAI_FOURNISSEUR", "") or "").strip() != "1":
        return None
    brut = (os.getenv("FENETRE_ESSAI", "") or "").strip()
    if not brut:
        return None
    try:
        valeur = int(brut)
    except ValueError:
        print(f"  [ESSAI] FENETRE_ESSAI illisible ({brut!r}) — ignorée")
        return None
    return valeur if valeur > 0 else None


# ── LE REPLI SILENCIEUX A DEJA COUTE DEUX PANNES — 21/12 ────────────────────
_INCONNUS_SIGNALES: set[str] = set()


def fenetre_du_modele(modele: str, defaut: int = FENETRE_PAR_DEFAUT) -> int:
    """Fenêtre du modèle, et un avertissement quand il est INCONNU de la table.

    Le repli `.get(modele, 12_000)` était muet, et ce silence a coûté deux
    pannes dans ce dépôt : le juge de pertinence mort 36 sujets sur 36 le
    29/11 (nom de modèle Groq envoyé à NVIDIA), et le 21/12 la bascule de
    rédaction sur `qwen/qwen4-35b-a3b`, absent de la table — la fenêtre
    retombait à 12 000, `_profond` passait à faux et le budget de matière
    des brèves s'effondrait de ~15 000 à 2 600 caractères, SANS une ligne de
    journal. C'est le régime qui avait produit 13 brèves sur 16 sans aucun
    chiffre.

    On ne change AUCUNE valeur et on ne bloque rien : le défaut reste le
    défaut, le run continue. On rend seulement le repli visible, une fois par
    modèle, pour qu'il cesse d'être indiscernable d'un réglage voulu.
    """
    fenetre = _TPM_PAR_MODELE_GEN.get(modele)
    if fenetre is None:
        if modele and modele not in _INCONNUS_SIGNALES:
            _INCONNUS_SIGNALES.add(modele)
            print(f"  [FENETRE] /!\\ modele {modele!r} ABSENT de la table — "
                  f"repli sur {defaut} tokens. La matiere sera coupee comme "
                  f"sur un petit modele ; ajouter son entree dans "
                  f"fenetres_modeles.py.")
        return defaut
    return fenetre
