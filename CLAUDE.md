# Les Faits — lesfaits.info

Journal en français écrit et vérifié par IA, sans relecture humaine. Site statique :
ce dépôt génère, `r9mzz/lesfaits-site` est servi par GitHub Pages. **Les deux
dépôts sont publics** : aucun secret, aucun extrait de presse ne doit y entrer.

Ce fichier ne garde que ce qui sert à chaque session. Le récit daté (mesures,
pannes, pistes écartées) est dans [docs/historique-decisions.md](docs/historique-decisions.md) :
**ne pas le lire en entier** (180 Ko), y chercher un mot avant de rouvrir un sujet.

    grep -n "^## " docs/historique-decisions.md        # sommaire
    grep -n -i "anti-doublon" docs/historique-decisions.md

## Ce qui prime

1. **Des brèves bonnes, neutres, vraies, régulières.** Le reste est secondaire.
2. **Ne jamais assouplir un garde-fou pour publier plus.** Un run à zéro brève
   parce que rien n'a passé les contrôles est un run réussi. Si le rythme manque,
   chercher la cause en amont (sources, sélection, panne), pas dans les seuils.
3. **Mesurer avant de décider.** Pas de seuil sans la distribution qu'il découpe ;
   pas de motif bloquant sans son taux de déclenchement sur le corpus publié
   (au-delà de ~10 %, trop large). Mesure impossible → avertissement d'abord.
4. **Corriger directement un défaut repéré**, sans demander.

## Arbitrages clos — ne pas rouvrir

- `MIN_SOURCES = 4` pour les articles (annulé neuf fois à tort par des sessions
  parallèles ; vérifier aussi les tests qui le figent). Brève : 2 sources, 2 domaines.
- Aucun modèle payant. Aucune relecture humaine. Jamais de brève à une seule source.
- Ne pas lever `_PRESSE_PROTEGEE` sans avis juridique.
- `veille.yml` reste hors cron. La clé Mistral 1 est épuisée.
- Aucune rubrique mise en avant plutôt qu'une autre.
- Filtre anti-doublon par mots de titre : trois rustines, trois échecs. Pas de quatrième.
- La section « Pourquoi cet article a été publié » ne change pas sans l'accord du propriétaire.

## Règles éditoriales intangibles

Codées dans les prompts ET dans les garde-fous ; toute modification les préserve.

- **Brève** (seul format produit, `BREVES_UNIQUEMENT=1`) : un chapeau d'une phrase,
  une section « Les faits » de 110 à 200 mots. Contexte et nuances vides, exprès.
- Le chapeau entre directement dans le fait : acteur, chiffre, **date**. Une
  information ancienne n'est jamais présentée comme une nouvelle.
- Titre factuel, neutre, 6 à 15 mots, ni question, ni accroche, ni verbe de jugement.
- Une idée = une seule apparition. Plusieurs sources pour un même fait = une phrase.
- Chaque fait et chaque chiffre figure dans une source fournie, rattaché au même
  objet, à la même période, à la même population.
- Accusation, opinion, conclusion d'ONG : toujours attribuées. Le journal ne dit
  jamais ce qu'un acteur devrait faire. Conditionnel pour ce qui n'est pas acquis.
- Au moins 1 source primaire ou 2 secondaires indépendantes (liste blanche de
  domaines). Jamais de marchand ni de réseau social. Santé : source officielle.
- **Un site inconnu est refusé** (`sources_connues.py`) ; en ajouter un exige une
  rédaction ou une institution identifiée. Une brève repose sur au moins deux
  éditeurs connus qui parlent du même événement.
- Rejet sec : mineur, affaire pénale en cours, personne nommée mise en cause.
- Vérification impossible (panne, quota) = non publié. Jamais « par défaut ».

## Chaîne d'une brève

`scripts/run_pipeline_v3.py` → `pipeline.py` (12 400 lignes) :

1. Prévol : le modèle répond-il ? (`provider_runtime_guard.py`, bascule sur un
   secours ; le modèle habituel reprend entre deux sujets dès qu'il répond, `[MODÈLE]`)
2. Collecte RSS → sélection → recherche de sources → juge de pertinence.
   **La sélection part du nombre de rédactions qui couvrent le fait**
   (`couverture.py`), sans quota de rubrique ; le barème et le quota ne
   remplissent que les places restantes. `RSS_SIGNAL` : flux de mesure seule.
3. Rédaction → garde-fous déterministes → **ancrage** (`ancrer_article` : chaque
   phrase chiffrée est comparée au texte des sources ; citations mot pour mot et
   jour de semaine, `controles_texte.py`) → redite d'une brève publiée
   (`doublon_texte.py` : même jour ET texte proche)
4. Fact-check et correction (`verification.py` enveloppe `verification_legacy.py`),
   sur le **même texte de sources que le rédacteur**, phrase par phrase ; un second
   lecteur d'une autre famille ne donne que la date du fait ; puis **sens** de chaque
   phrase face à sa source, avec raisonnement (`controle_sens.py`, `[SENS]`) → ancrage rejoué
5. Grille vitrine (`showcase_quality.py`) → HTML → commit

- Modèle, base et fenêtre : variables GitHub `GROQ_MODEL_OVERRIDE`, `LLM_BASE_URL` ;
  table `fenetres_modeles.py`. **Un modèle absent de la table retombe à 12 000
  tokens** et sa matière est coupée. « Groq » dans les noms est historique.
- Modèles raisonneurs sur NVIDIA : `corps_sans_reflexion`, sinon la réponse est
  vide. Une réflexion n'est jamais lue comme un verdict.

## Automatisation

- `pipeline.yml` : cron 00:10 UTC, puis 11:05 (avril-octobre) ou 12:05 (hiver).
  `deploy.yml` : 04:50/05:50 et 15:50/16:50 UTC, à chaque push utile, et dès
  qu'une brève est créée entre 6 h et 21 h (Paris). `newsletter.yml` suit le déploiement.
- cron-job.org (compte du propriétaire) lance aussi pipeline et déploiement : **ne pas
  supprimer ces tâches**. Si elles cessent, vérifier d'abord l'expiration du jeton.
- Un run dure jusqu'à 2 h 40. **Un seul run peut attendre : chaque nouveau
  lancement annule celui qui attend.** Il démarre sur le
  `main` du moment (`ref: main`) ; sans cela il republie les brèves du run précédent.
- Un seul contrôle à la fin d'un run, pas de relevé toutes les 30 minutes.

## Pièges qui ont déjà coûté cher

- Pour juger si l'on peut refaire des **articles longs** : workflow « Essai articles » (liste de slugs de brèves), qui passe toute la chaîne sans rien publier. Lire les textes avant de toucher à `BREVES_UNIQUEMENT`.
- **Compter les publications dans `articles/`**, jamais dans le journal du run.
- Le code dupliqué se corrige des deux côtés (génération et vérification ont chacune
  leur appel, leurs clés, leur modèle).
- Un contrôle placé avant `verifier_article` est annulé par la correction, qui
  réécrit texte et sources : le rejouer après.
- Un contrôle qui refuse se juge sur les textes qu'il a refusés : « chronologie
  contradictoire » en jetait 10 sur 10 à tort (24/12).
- Une phrase se découpe avec `controles_texte.couper_phrases`, jamais avec un `re.split`
  sur le point (« J. K. Rowling »). Une date se prouve avec `dates_sources`, pas comme un chiffre.
- Un test verrouille une **propriété**, pas une valeur ni un libellé.
- Un test unitaire ne voit pas un site d'appel : `scripts/verifier_noms.py` est bloquant
  et `test_generer_article.py` fait passer une brève dans toute la chaîne. Toute branche
  ajoutée à `generer_article` s'y essaie avant de pousser (24/12 : 61 sujets morts d'un
  nom de fonction repris comme variable, trois runs verts sans une brève).
- `--rebuild` ne régénère pas le HTML des articles publiés : il faut un script de
  reprise. En local, il retire newsletter et lecteur audio : **ne committer que les
  sources, jamais les pages générées**.
- CSS modifié → augmenter `v4.css?v=N` dans `scripts/unifier_pages.py`.
- Runner en Python 3.11 : pas d'antislash dans une expression de f-string.
- `.get(clé, défaut)` ne remplace pas un `null` rendu par le modèle : utiliser `or`.
- Toutes les pages ont `<base href="/">` : un chemin relatif part de la racine.
- Un 403 sur `.gouv.fr`, Les Échos ou la Banque de France vise l'adresse du runner,
  pas l'URL. Un flux « 200, 0 article » est le pire cas : il est invisible.
- Un domaine absent de `_DOMAINES_PRIMAIRES`/`_DOMAINES_SECONDAIRES` ne compte pas.
- Images : chaque JPEG a ses variantes `.webp` et `-480.webp`.
- La clé Brevo ne va jamais dans le HTML.
- Un commit poussé pendant un run (il dure jusqu'à 3 h) passe par
  `scripts/fusion_publication.py` : jamais de `git rebase` ni de `checkout --ours`
  dans `pipeline.yml` (23/12 : une brève perdue, 176 pages avec « <<<<<<< HEAD »).

## Interface (demandes de Nahil)

- **Jamais de carré bleu au toucher** : tout élément cliquable garde
  `-webkit-tap-highlight-color:transparent` (posé dans `src/v4.css`, § 14). Une page
  ou un composant nouveau charge cette feuille ou reprend la règle, avec un retour
  discret (`:active`). Le contour `:focus-visible` du clavier, lui, reste.
- L'accueil est `body.a3.premium`, les autres pages `body.pg3` : un style écrit
  pour `.pg3` ne s'y applique pas. Tester une barre, une recherche ou un menu sur
  l'accueil **et** sur une autre page, à 384 × 744.
- **Style du 29/12** (validé en images par Nahil) : la photo, le texte, et la couleur seulement sur le nom de la rubrique (`--r`, défini une seule fois dans `src/v4.css`, de même force : ne pas en rendre une plus vive). Ni icône de rubrique, ni carton pastel, ni paragraphe numéroté : « ça fait trop IA avec les logos ». Des pages pleines : « c'est trop court ». `src/v4.css` § 16 passe après le § 15.
- **Toute refonte se montre d'abord en images**, chaque page, téléphone et ordinateur ; rien en ligne sans son oui (27/12 : une refonte publiée d'un bloc a été retirée le soir même).
- **Page d'une brève** : `unifier_pages.breve()` puis `article()`, donc aussi sur les brèves déjà publiées. Sur ordinateur, la photo et les sources à gauche, tout le texte à droite (`br-col`) ; sur téléphone, un seul fil. « Corrigé le » après les faits ; « Pourquoi cet article » plié, texte inchangé. Aucun mot ne change (`test_format_breve.py`) : `soude()` ne pose que des espaces insécables.
- **Accueil** : `scripts/build_test_premium.py` (le nom est historique). Les trois derniers jours en onglets ; pour chacun la dernière brève en grand, cinq titres avec **le nom des médias**, puis l'encadré « Comment on écrit une info » (`REGLES`, petit : un seul vrai titre de presse, cité avec son média, sa date et son lien, où l'avis est barré et le fait gardé ; qui écrit, nos sources, ce qu'on refuse, une ligne chacun ; un test vérifie tout), puis six brèves en photo, complétées par la veille sous sa date ; sur téléphone elles se glissent du doigt et l'encadré passe avant le sommaire. Pas de « Par sujet » (trop long, 01/01). Partout ailleurs, chaque carte dit « N sources ».
- **Photos** : `scripts/choix_image.py` note la description de chaque photo Pexels face au sujet (autre pays, militaires, inconnus : écartés) ; ne jamais revenir à « la première photo rendue ». Pour changer la photo d'une brève publiée : workflow « Essai images » (`slug=mots anglais | …`), qui propose sans rien publier. Le crédit (`data-img-credit`) s'affiche sous la photo.
- **Listes** : Articles, Brèves et rubriques sortent toutes de `unifier_pages._liste`, rangées par jour (par semaine dans une rubrique) puis par mois ; rien de propre à une seule page. Aucune animation qui fasse attendre (0,2 s environ ; seul le trait rouge de l'accueil dure 0,4 s), pas d'entrée en fondu. Page suivante : `prefetch`, jamais `prerender` (fausserait les visites).
- **Vignette de partage** (27/12) : `deploy.yml` redessine `assets/partage/une.jpg` avec la brève la plus récente (`cartes_partage.py`, modèle `templates/carte-partage.html`). Le fichier du dépôt n'est qu'un secours : ne pas committer celui qu'un essai local produit.

## Corriger une brève publiée

Corriger le texte partout (HTML, méta, JSON-LD, `data/articles.json`,
`data/search.json`), ajouter « Corrigé le … » (`art__correction`) dans la page, et
une ligne dans `corrections.html`. Jamais de correction silencieuse.

## Avant de pousser

    python scripts/verifier_noms.py        # 0 nom indéfini ou lu trop tôt
    python scripts/check_seo.py
    # puis les tests listés dans .github/workflows/tests.yml (20 s en parallèle)
    # jamais `scripts/test_*.py` par motif : test_pipeline_reel.py n'est pas un test

Un commit = un sujet, avec ce qui a été mesuré. `git pull --rebase` avant chaque
push, jamais de force : plusieurs agents travaillent ici (voir [AGENTS.md](AGENTS.md)).
Conflit sur un fichier généré → version de `main`.

Une nouvelle mesure ou une piste écartée s'écrit dans `docs/historique-decisions.md`.
Ici, on n'ajoute une ligne que si elle change ce que fait la prochaine session.
