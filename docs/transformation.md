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

## Priorités suivantes

1. **Production éditoriale.** Rapprocher les derniers runs de génération des journaux de sélection, de vérification et de publication. Mesurer où les sujets sont perdus avant de modifier les consignes rédactionnelles ou les budgets. Le nouvel accueil ne résout pas la rareté des publications.
2. **Briefing.** Construire une édition datée à partir des articles effectivement publiés ce jour-là. Prévoir le cas sans actualité vérifiée et dédupliquer les sujets entre éditions.
3. **Validation humaine.** Vérifier les accès, le parcours de décision des sujets sensibles et la traçabilité des corrections avant toute extension de publication.
4. **Dossiers, droits et mesure.** Relier les mises à jour d’un événement, documenter les droits des visuels et mesurer la vitesse et l’accessibilité des parcours sur appareils réels. Valider les mentions et les traitements de données avec l’éditeur avant les offres commerciales.
