# Passation — Les Faits (lesfaits.info), état au 21/12/2026

À lire par l'IA qui reprend. Le contexte détaillé du projet est dans `CLAUDE.md` : lis-le aussi, il prime sur ce résumé pour tout ce qui est éditorial.

## Le projet en deux lignes
Journal 100 % IA. La génération, le fact-check en 3 passes et les garde-fous déterministes sont dans `scripts/pipeline.py` et `scripts/verification.py`. Le site est statique : `deploy.yml` reconstruit puis copie vers le dépôt `r9mzz/lesfaits-site` (GitHub Pages).
- Dépôt de travail : `r9mzz/lesfaits`.
- On travaille sur `main` et on pousse aussi sur `claude/funny-franklin-tz3etn`.
- Le pipeline et le déploiement tournent sur `main`.

## Règles fixées par l'utilisateur (Nahil), à respecter
- Il écrit en français, de façon brève et directe. Réponds pareil.
- **Corriger directement toute faille ou erreur repérée, sans demander.**
- **Aucun modèle payant**, aucune relecture humaine.
- Jamais de brève construite sur une seule source.
- Ne jamais demander ni afficher de clé API dans le chat. Les secrets GitHub suffisent.
- Un seul contrôle à la fin d'un run, pas de relevé toutes les 30 minutes.
- Relancer un run après une correction si les quotas le permettent.
- Tous les articles seront retirés un jour, « mais pas maintenant ».
- La ligne éditoriale est la **neutralité**. Ne jamais mettre en avant une rubrique plutôt qu'une autre. Une hiérarchie de sources du « plus fiable au moins fiable » affichée au lecteur peut passer pour un choix non neutre.
- Arbitrages déjà tranchés, à ne pas rouvrir :
  - `MIN_SOURCES = 4` ;
  - la clé Mistral 1 est épuisée ;
  - ne pas explorer le palier payant ;
  - `veille.yml` reste retiré du cron ;
  - ne pas lever `_PRESSE_PROTEGEE` sans avis juridique.

## Ce qui a été fait dans cette série de sessions

### 1. Refonte visuelle « premium » de tout le site (FAIT, en ligne)
- Le style vient d'une maquette validée par Nahil sur la page de test `/test/h4t8wq2n/`.
  - Inspiration : sites type Tekio/Pronium, classe et aérée.
  - Pas de « boule » décorative ; l'ancien logo est conservé.
- L'accueil est généré par `build_accueil_premium` (fichier `scripts/build_test_premium.py`, fonction `accueil()`, `ACCUEIL_VERSION="premium"`).
  - Son CSS est préfixé `main.page` par `_sous_main()`, sinon le reset écrasait les styles.
- Le CSS commun est dans `src/v4.css` : sections 9 (en-tête), 10 (newsletter), 11 (pages de service), 12 (contact) et 13 (recherche).
  - La version est fixée dans `scripts/unifier_pages.py` (`v4.css?v=6`). Incrémente-la à chaque changement de CSS.
  - Le body de l'accueil porte `a3 premium`, celui des autres pages `pg3` : les nouvelles règles utilisent `:is(.pg3,.premium)`.
- Corrections demandées par Nahil :
  - l'image de une ne mange plus le texte aux largeurs intermédiaires (colonnes en `minmax(0,…)`, `width:100%`) ;
  - newsletter refaite : carte sombre, pilules, sortie de `<main>` ;
  - logo en haut à gauche sur tout le site, en-tête en grille `brand nav r` ;
  - page contact en deux colonnes (intro collante, formulaire en carte) ;
  - recherche, mentions légales, signaler une erreur, favoris : même style.
- Un guide de design fourni par Nahil a été appliqué : rayons concentriques, `text-wrap:balance`, focus visible, animation d'entrée, tests à plusieurs largeurs.
- Pièges :
  - un `--rebuild` local retire newsletter.js et le lecteur audio (ajoutés seulement au déploiement). Ne committe que les sources, jamais les pages générées ;
  - feed.xml, sitemap.xml et data/search.json sont normalisés au déploiement, donc les tests feed/sitemap échouent en local : c'est attendu ;
  - le runner tourne en Python 3.11 : pas de backslash dans les expressions de f-string.

### 2. Question en attente de réponse de Nahil
Il a demandé « Quel classement ? ». Il s'agit de l'encadré « Pourquoi cet article a été publié », qui affiche « 1 source primaire, 2 médias de référence, 2 sources de contexte ». **Rien n'est décidé** : ne pas modifier cette typologie sans son accord.

### 3. Panne de rédaction depuis le 19/12 (EN COURS)
- Le modèle de production `nvidia/nemotron-3-ultra-550b-a55b` (NVIDIA NIM) renvoie `400 DEGRADED function cannot be invoked`.
- Les runs paraissaient verts avec 0 article. **Dernier article publié : brève grippe du 16/12.**
- Détection corrigée :
  - `provider_runtime_guard.py` traite « DEGRADED » comme une panne permanente au prévol (test dans `test_provider_runtime_guard.py`) ;
  - le résumé de `pipeline.yml` compte désormais les 400.
- `essai_fournisseur.yml` : nouvelle étape « Sonde brute » et clé routée selon le fournisseur (nvidia, cerebras, googleapis, sinon mistral). `modeles_servis.yml` sait lister Gemini.
- Modèles essayés (tous gratuits) :

| modèle | résultat |
|---|---|
| NVIDIA kimi-k3.1-pro | timeouts systématiques |
| NVIDIA glm-5.3-flash | le raisonnement mange le budget, sortie tronquée |
| NVIDIA nemotron-3.5-super-vl-120b | répond, mais 141-149 mots (plancher 350) |
| **NVIDIA qwen/qwen4-35b-a3b** | **répond, tient le format, refuse honnêtement les sujets trop pauvres → retenu** |
| Mistral large-2512 | 403, palier non autorisé |
| Mistral medium-2604 | 402, abonnement payant exigé → exclu |
| Mistral medium-2508 | modèle invalide |
| Cerebras qwen-3-235b | 401, clé invalide |
| Gemini 3.8 / 3.7 / 3.5 flash | 503 « high demand » en continu |
| Gemini 2.5 flash | 404, retiré pour les nouveaux comptes |

- Des entrées de fenêtre ont été ajoutées dans `scripts/fenetres_modeles.py` pour ces modèles. Un modèle absent de la table retombe à 12 000 tokens.
- **Run en cours au moment de la passation** : `pipeline.yml`, run `50856853989`, lancé avec `modele=qwen/qwen4-35b-a3b`, `base_url=https://integrate.api.nvidia.com/v1`, `forcer=true`.
  - À lire : nombre d'articles réellement créés dans `articles/` (pas le journal), motifs de rejet, et fin du journal (un job en échec après « Terminé » signifie des articles perdus).
- Si Qwen4 donne satisfaction, le changement permanent passe par les variables de dépôt `GROQ_MODEL_OVERRIDE` et `LLM_BASE_URL`. **Seul Nahil peut les modifier** dans les réglages GitHub ; la session n'y a pas accès (403).
  - En attendant, chaque run manuel passe les entrées `modele` et `base_url`.
  - Attention : le même modèle sert aussi au fact-check.
- Pas encore testé : `nvidia/nemotron-3.5-lightning-30b-a3b`, `minimaxai/minimax-m3.1-flash`, `stepfun-ai/step-5-preview`.
  - Corriger aussi `corps_sans_reflexion` (dans `modele_fournisseur.py`) : il ne coupe la réflexion que pour les modèles « nemotron » sur NVIDIA.
- **Run 50856853989 (Qwen4), 21/12 : 0 article.** 63 générations ; 6 brèves perdues au fact-check (`content` nul, 4 000 tokens partis en réflexion). Corrigé : `corps_sans_reflexion` coupe aussi la réflexion de Qwen et GLM sur NVIDIA, et `verification_legacy.py` ne plante plus sur un `content` nul. Run relancé après correction. Les autres rejets : sources (0 primaire, 1 secondaire), matière (1 seule source), HORS_PERIMETRE ×8 (refus honnêtes).
- Mise en garde : lancer plusieurs essais en parallèle bride le moteur de recherche (« TOUS les axes documentaires rendent 0 »). Ces rejets ne sont pas des verdicts éditoriaux.

## Outils pratiques
- Essai d'un modèle sans rien publier : `gh workflow run essai_fournisseur.yml -f modele=… -f base_url=… -f nb_sujets=2` (ajouter `-f cle=production` pour Mistral).
- Liste des modèles servis : `modeles_servis.yml`.
- Captures d'écran : `python3 -m http.server 8765` à la racine, puis Playwright (Chromium déjà installé). Teste plusieurs largeurs (390, 900, 1024, 1280, 1440).
- `gh` : seul `gh api` (REST) fonctionne.
