# -*- coding: utf-8 -*-
"""Les sites qu'une brève a le droit de citer, en plus des sources primaires et
secondaires déclarées dans `pipeline.py`.

22/12 — une brève sur le PIB a été bâtie sur RT. RT n'était pas une exception :
le code n'écartait qu'une liste noire, donc tout site inconnu passait. Sur 533
brèves rédigées, 706 sites inconnus avaient été remis au rédacteur, dont RT,
Sputnik, Walmart, une loterie américaine et un site pornographique.

La règle est donc inversée : un site absent d'ici est refusé. Être ici ne donne
AUCUN poids : `qualite_source` rend toujours « tertiaire » pour ces sites, et la
règle « 1 primaire ou 2 secondaires » ne change pas.

Critère, le même pour tous : une rédaction ou une institution identifiée, qui
répond de ce qu'elle publie. Restent dehors les agrégateurs, les sites
participatifs, les ONG et partis (parties prenantes, citées par la presse), les
médias d'État de pays sans presse libre, et la presse d'opinion DES DEUX BORDS
(L'Humanité comme Valeurs actuelles) : le site est neutre.
"""
from __future__ import annotations

import re
from urllib.parse import urlparse

# Presse française d'information générale. Droits voisins : comme le reste de la
# presse privée, on n'en lit que le titre et le résumé public (`_PRESSE_PROTEGEE`).
PRESSE_FR = (
    "bfmtv.com", "rtl.fr", "tf1info.fr", "huffingtonpost.fr", "latribune.fr",
    "challenges.fr", "capital.fr", "lopinion.fr", "lavoixdunord.fr",
    "ledauphine.com", "nicematin.com", "varmatin.com", "dna.fr", "ladepeche.fr",
    "laprovence.com", "lalsace.fr", "lanouvellerepublique.fr", "letelegramme.fr",
    "lindependant.fr", "midilibre.fr", "estrepublicain.fr",
    "republicain-lorrain.fr", "vosgesmatin.fr", "leprogres.fr", "bienpublic.com",
    "lejsl.com", "lamontagne.fr", "lepopulaire.fr", "larep.fr", "lunion.fr",
    "courrier-picard.fr", "paris-normandie.fr", "corsematin.com",
    "charentelibre.fr", "larepubliquedespyrenees.fr", "actu.fr",
    "usinenouvelle.com",
)

# Audiovisuel public et parlementaire, presse étrangère de référence.
MEDIAS = (
    "ici.fr", "francebleu.fr", "tv5monde.com", "arte.tv", "lcp.fr",
    "euronews.com", "news.un.org", "publicsenat.fr",
    "lalibre.be", "levif.be", "vrt.be", "tdg.ch", "24heures.ch",
    "radio-canada.ca", "lapresse.ca", "ledevoir.com", "lactualite.com",
    "wsj.com", "cnn.com", "nbcnews.com", "cbsnews.com", "axios.com",
    "politico.com", "spiegel.de", "zeit.de", "faz.net", "sueddeutsche.de",
    "zdf.de", "zdfheute.de", "corriere.it", "repubblica.it", "ansa.it",
    "publico.pt", "irishtimes.com", "nhk.or.jp", "kyodonews.net",
    "japantimes.co.jp", "lorientlejour.com", "timesofisrael.com",
    "kyivindependent.com",
)

# Presse spécialisée : sciences, santé, droit, numérique, territoires.
PRESSE_SPECIALISEE = (
    "futura-sciences.com", "reporterre.net", "science-et-vie.com", "geo.fr",
    "nationalgeographic.fr", "quebecscience.qc.ca", "actu-environnement.com",
    "lesnumeriques.com", "01net.com", "zdnet.fr", "next.ink",
    "lemondeinformatique.fr", "usine-digitale.fr", "vidal.fr", "univadis.fr",
    "jim.fr", "lequotidiendumedecin.fr", "egora.fr", "hospimedia.fr",
    "dalloz-actualite.fr", "leclubdesjuristes.com", "banquedesterritoires.fr",
    "lagazettedescommunes.com", "maire-info.com", "cafepedagogique.net",
    "connaissancedesenergies.org", "terre-net.fr", "lafranceagricole.fr",
    "air-journal.fr", "euractiv.com", "euractiv.fr", "agenceurope.eu",
)

# Organismes publics, de recherche ou internationaux.
INSTITUTIONS = (
    "conseil-constitutionnel.fr", "service-public.fr", "ameli.fr", "sante.fr",
    "arcep.fr", "amf-france.org", "afd.fr", "anr.fr", "ifremer.fr", "mnhn.fr",
    "brgm.fr", "cerema.fr", "onf.fr", "ofdt.fr", "inpi.fr", "cnc.fr", "inrs.fr",
    "ineris.fr", "asnr.fr", "andra.fr", "urssaf.fr", "unedic.org", "msa.fr",
    "caissedesdepots.fr", "bpifrance.fr", "lassuranceretraite.fr",
    "franceagrimer.fr", "agencebio.org", "rte-france.com", "savoir.fr", "aphp.fr",
    "institutducerveau.org", "academie-medecine.fr", "academie-sciences.fr",
    "un.org", "unicef.org", "unhcr.org", "iea.org", "irena.org", "iaea.org",
    "wto.org", "bis.org", "osce.org", "icrc.org", "iucn.org", "copernicus.eu",
    "eso.org", "ons.gov.uk", "gov.uk", "gc.ca", "admin.ch", "destatis.de",
    "bund.de", "belgium.be", "sciensano.be", "public.lu", "olympics.com",
)

# Éditeurs scientifiques et archives ouvertes.
RECHERCHE = (
    "doi.org", "hal.science", "openedition.org", "arxiv.org", "jstor.org",
    "wiley.com", "springer.com", "sciencedirect.com", "oup.com", "plos.org",
    "frontiersin.org", "copernicus.org", "acs.org", "aps.org", "iop.org",
    "royalsocietypublishing.org", "jamanetwork.com", "cochranelibrary.com",
    "acpjournals.org", "cochrane.org", "tandfonline.com", "sagepub.com",
    "elifesciences.org", "annualreviews.org",
)

_UNIVERSITE_RE = re.compile(
    r"(?:^|\.)(?:univ-[a-z0-9-]+\.fr|u-[a-z0-9-]+\.fr|unistra\.fr|sciencespo\.fr|"
    r"sorbonne-universite\.fr|universite-paris-saclay\.fr|ens-lyon\.fr|ens\.psl\.eu|"
    r"polytechnique\.edu|unige\.ch|unil\.ch|epfl\.ch|ethz\.ch|uliege\.be|uclouvain\.be|"
    r"umontreal\.ca|mcgill\.ca|[a-z0-9-]+\.edu|[a-z0-9-]+\.ac\.uk)$")

RECONNUS = frozenset(PRESSE_FR + MEDIAS + PRESSE_SPECIALISEE + INSTITUTIONS + RECHERCHE)


def sous_domaine(hote: str, domaine: str) -> bool:
    """Le domaine lui-même ou l'un de ses sous-domaines, jamais un homonyme.

    `endswith("ined.fr")` acceptait « combined.fr » comme source PRIMAIRE."""
    domaine = domaine.lstrip(".")
    return hote == domaine or hote.endswith("." + domaine)


def reconnu(url: str) -> bool:
    try:
        hote = (urlparse(url).hostname or "").lower()
    except ValueError:
        return False
    morceaux = hote.split(".")
    if any(".".join(morceaux[i:]) in RECONNUS for i in range(len(morceaux) - 1)):
        return True
    return bool(_UNIVERSITE_RE.search(hote))
