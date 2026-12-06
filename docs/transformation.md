# Transformation de LESFAITS.INFO

## Lot du 6 décembre 2026

Le [cahier des charges](prompt-maitre-lesfaits.txt) fixe la direction produit et éditoriale. Le dépôt source génère les pages statiques. Le workflow de déploiement reconstruit puis copie les pages dans le dépôt du site.

| Parcours examiné | Constat | Changement |
| --- | --- | --- |
| Accueil | Le bandeau utilisait uniquement les articles longs. Il indiquait le 4 août alors que l’index comporte une publication du 14 août. | Le générateur utilise la première entrée de l’index de publication, tous formats compris. Le titre présente la promesse des deux minutes. Les rubriques de dernières publications restent valables lorsque le journal traverse une période sans nouvel article. |
| Recherche | Les 153 entrées couvrent six rubriques. Une seule possède une date ISO. Le double décodage du paramètre de recherche pouvait interrompre le chargement. | Filtres combinables, liens partageables, prise en charge des dates françaises historiques et rendu des textes via le DOM. |
| Vérification | Le vérificateur distinguait deux accords, deux rejets et deux échecs techniques. Un état supplémentaire pouvait traverser la chaîne sans décision explicite. | Seuls les deux accords reconnus passent le contrôle. Les rejets existants gardent leur sens. Tout état inattendu est refusé et sa valeur est consignée. |
| Méthode | La signature et les horaires pouvaient être lus comme des garanties. | La page explique le risque de biais, la reprise des dépêches, les créneaux de publication et le parcours de signalement. |

### Vérifications locales

Reconstruction sur une copie de travail, application des traitements de déploiement aux gabarits et contrôle SEO des huit pages échantillonnées. Les 153 slugs de recherche correspondent à des fichiers d’articles. Essais sous Chromium à 390 pixels de large, depuis un lien direct et depuis l’accueil. Vérification du pourcentage dans la requête, du filtrage combiné, de la restauration des filtres après rechargement, du tri sélectionné, de l’absence de résultat et du message en cas de réseau indisponible. Le test du vérificateur couvre aussi un état inconnu, une valeur vide et un renvoi pour correction manuelle.

Le lot utilise le moteur et l’index existants. Aucun nouveau service payant. Pour revenir en arrière, rétablir les versions précédentes dans le dépôt source, puis utiliser le même workflow de reconstruction.

## Résultats en exploitation

Le [workflow de tests](https://github.com/r9mzz/lesfaits/actions/runs/47585949884) et le [déploiement vers le dépôt du site](https://github.com/r9mzz/lesfaits/actions/runs/47585949824) ont réussi pour le commit `8781b1a`.

Le [run éditorial du 5 décembre](https://github.com/r9mzz/lesfaits/actions/runs/47564627455) a retenu 36 sujets parmi 199 candidats et terminé avec 0 article publié. Plusieurs sujets ne réunissaient qu’une source traitant précisément l’événement. Pour un autre sujet, une date et son attribution restaient contestées après trois passes. Ces constats portent sur ce run.

La variable de dépôt `PUBLICATION_SUSPENDUE` était active lors de ce run. Les brouillons ont suivi le parcours de conservation pour relecture, et l’étape d’enregistrement des articles sur la branche principale a été ignorée. La levée de la suspension relève d’une décision éditoriale distincte. Un briefing du jour doit pouvoir rester vide lorsque ces contrôles ne laissent passer aucun article.

## Lot du 6 décembre 2026 (après-midi) — production éditoriale

Première priorité du lot précédent : mesurer où les sujets se perdent.

| Étape du run du 6/12, 07h26 UTC | Sujets |
| --- | --- |
| Retenus à la sélection | 36 sur 187 candidats |
| Rejetés avant rédaction : 0 source jugée sur le fait précis | 7 |
| Rejetés avant rédaction : 1 seule source jugée sur le fait précis | 16 |
| Rédigés puis rejetés (chiffres contestés, ancrage, angle, matière, sources) | 13 |
| Publiés | 0 |

**Diagnostic.** La recherche trouve 35 à 77 documents par sujet. Le juge de pertinence n'en lit que 10. Ces 10 places allaient aux documents les mieux classés par domaine, c'est-à-dire aux pages institutionnelles générales. Dans 35 sujets sur 36, aucun article de presse traitant l'événement n'a été lu par le juge. Les rejets portaient donc sur un échantillon qui ne contenait pas les bons documents.

**Correction (réalisée).** Les documents déjà repérés comme portant sur le même événement passent en tête des 10 documents jugés. Le juge, les seuils et le nombre d'appels ne changent pas. Fichiers : `scripts/pipeline.py` (`_fenetre_du_juge`), `scripts/test_fenetre_juge.py`, `.github/workflows/tests.yml`.

**Tests (réalisés en local).** Nouveau test, suite autonome de `tests.yml` sans échec, tests pytest du workflow (11 réussis), aucun nom indéfini signalé par pyflakes.

**À mesurer au prochain run.** La ligne `[PERTINENCE] fenêtre du juge` donne le nombre de candidats jugés. Ce correctif ne garantit aucun article : les 13 sujets rédigés ont échoué sur d’autres critères, qu’il ne touche pas.

**Deuxième correction (réalisée, mesure seule).** Sur les 13 sujets rédigés puis rejetés, deux sont morts après trois passes de vérification à cause d’une année décalée (source datée de 2025, brève écrivant 2026). Le contrôle d’ancrage vérifie chaque nombre séparément et ne voyait pas ce défaut. Le run relève désormais chaque date complète qu’aucune source ne contient en entier (`[DATES-MESURE]`). Rien n’est retiré ni rejeté tant que les cas relevés n’ont pas été relus. Fichiers : `scripts/pipeline.py` (`_dates_non_portees`), `scripts/test_dates_mesure.py`.

### Points qui demandent une décision humaine

- **Format.** Le cahier des charges vise l’article de deux minutes (200 à 350 mots). Les décisions du 5/08 visent des articles longs (cible 800 mots). Le run actuel ne produit déjà que des brèves (« 0 article long »). Il faut choisir le format de référence avant de retoucher les prompts.
- **Validation humaine des sujets sensibles.** Le cahier des charges la demande. La charte actuelle affiche « jamais de relecture humaine » et rejette ces sujets à la collecte. Il faut désigner une personne et une procédure avant de changer quoi que ce soit.
- **Suspension de publication.** La variable `PUBLICATION_SUSPENDUE` n’est pas lisible depuis cette session. Son état actuel reste à confirmer.

## Lot du 6 décembre 2026 (soir) — confiance et plan d’ensemble

### Diagnostic du site reconstruit

| Domaine | Ce qui fonctionne | Défaut constaté |
| --- | --- | --- |
| SEO technique | `lang`, un h1 par page, description, canonical, Open Graph, `NewsArticle` sur 174 articles, aucune image sans `alt`, aucun secret dans les pages. | Rien de bloquant. |
| Confiance | Section « Pourquoi cet article a été publié », page Corrections, registre des retraits. | 156 pages affichaient « ✓ Sources concordantes », retiré du gabarit le 31/07 car jamais mesuré. **Corrigé.** |
| Fraîcheur | Date de dernière publication exacte. | Point vert « en direct » et promesse de deux publications par jour, alors que rien n’est publié depuis le 14 août. **Corrigé.** |
| Corpus publié | 153 articles indexés. | 17 articles `non_verifie` et 2 `erreur_verification` (2-12 juillet) sont en ligne alors que la charte interdit d’en publier aujourd’hui. 71 autres, de juin et juillet, sont antérieurs au protocole. Plusieurs articles que le dépôt juge non conformes restent visibles : Lidl (2 sources, publicité déguisée), Obsessed Fest (communication de marque), Rougeole (sources hors sujet). **Retirés le 6 décembre** ; retrait de l’ensemble du corpus décidé, à une date ultérieure. |
| Marque | Logo typographique, mode sombre, palette cohérente. | L’en-tête de l’accueil n’a pas le pictogramme « lf » de l’en-tête des articles. |
| Accessibilité | `main id="contenu"` présent. | Aucun lien d’évitement vers ce contenu. |
| Juridique | Hébergeur identifié, responsable de publication non professionnel au sens de la LCEN. | Ce statut ne couvre pas une activité commerciale : toute monétisation suppose d’abord un éditeur identifié. **Décision humaine.** |

### Réalisé dans ce lot

- Retrait rétroactif de « Sources concordantes » (`scripts/patch_retirer_concordance.py`, test `test_concordance_retiree.py`).
- Point de fraîcheur conditionné à une publication de moins de 24 h et preuve « 720 sources citées, toutes consultables » (`_publication_recente`, test `test_fraicheur_accueil.py`).
- Reconstruction complète dans une copie de travail, `check_seo.py` sans erreur, rendu vérifié sous Chromium (iPhone 13, clair et sombre), suite de `tests.yml` sans échec.

### Plan par chapitre du cahier des charges

| Chapitre | Statut | Prochaine action |
| --- | --- | --- |
| 5-7 Rédaction et vérification | En cours | Lire les mesures `[PERTINENCE] fenêtre du juge` et `[DATES-MESURE]` au prochain run (lots du 6/12). |
| 4 Accueil | Fait en partie | Uniformiser l’en-tête et ajouter le lien d’évitement. |
| 11 Briefing | Bloqué | Sans article publié depuis le 14 août, un briefing daté serait vide ou trompeur. À construire dès que la production reprend. |
| 3.1 Navigation (France, International, Politique, Culture, Sport) | Écarté pour l’instant | Aucune de ces rubriques n’a de contenu. Le chapitre 13 interdit les pages sans valeur éditoriale, et la politique est filtrée à la collecte. À ouvrir rubrique par rubrique quand le corpus le justifie. |
| 8 Suivi d’événements | À faire | La veille regroupe déjà les reprises d’un même fait. Elle peut servir à relier les mises à jour d’un événement. |
| 19 Tableau de bord | À faire | Le site est statique et sans compte. Proposer d’abord un résumé de run dans GitHub Actions (sujets, rejets par motif, coûts), sans exposer de données. |
| 12, 15 Croissance et monétisation | Bloqué | Aucune audience à convertir tant que la production est à l’arrêt, et prérequis juridique ci-dessus. |
| 17 Sécurité | Fait en partie | Aucun secret exposé dans les pages. Reste un audit des jetons utilisés par les workflows et par cron-job.org. |

### Décisions prises le 6 décembre

1. **Corpus publié : tous les articles seront retirés du site, plus tard.** Décision de l’éditeur. Rien n’est retiré en bloc pour l’instant ; ma recommandation sur les 19 articles non vérifiés et les 71 antérieurs au protocole devient sans objet. Le retrait en bloc passera par le même mécanisme (`data/retirements.json`) ou par une remise à zéro de l’index, à décider au moment de le faire.
2. **Lidl, Obsessed Fest, Rougeole : retirés.** Nouveau motif `hors_charte` dans `apply_retirements.py` : la page de retrait dit « ne respectait pas notre charte » et non « informations inexactes », qui aurait été faux pour un communiqué de marque. Motif propre à chaque article, vérifié dans le HTML publié (Lidl : 2 sources ; Rougeole : l’antiviral apparaît en une phrase, sans nom). Verrouillé par `test_retirements.py`.
3. **Branche fusionnée dans `main`.**

## Priorités suivantes

1. **Production éditoriale.** Rapprocher les derniers runs de génération des journaux de sélection, de vérification et de publication. Mesurer où les sujets sont perdus avant de modifier les consignes rédactionnelles ou les budgets. Le nouvel accueil ne résout pas la rareté des publications.
2. **Briefing.** Construire une édition datée à partir des articles effectivement publiés ce jour-là. Prévoir le cas sans actualité vérifiée et dédupliquer les sujets entre éditions.
3. **Validation humaine.** Vérifier les accès, le parcours de décision des sujets sensibles et la traçabilité des corrections avant toute extension de publication.
4. **Dossiers, droits et mesure.** Relier les mises à jour d’un événement, documenter les droits des visuels et mesurer la vitesse et l’accessibilité des parcours sur appareils réels. Valider les mentions et les traitements de données avec l’éditeur avant les offres commerciales.
