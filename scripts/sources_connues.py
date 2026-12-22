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

# Nom affiché au lecteur : sans lui, l'adresse donnait « Ladepeche » ou « UN ».
NOMS = {
    "huffingtonpost.fr": "Le HuffPost",
    "latribune.fr": "La Tribune",
    "challenges.fr": "Challenges",
    "capital.fr": "Capital",
    "ledauphine.com": "Le Dauphiné libéré",
    "varmatin.com": "Var-matin",
    "nicematin.com": "Nice-Matin",
    "dna.fr": "Dernières Nouvelles d'Alsace",
    "ladepeche.fr": "La Dépêche du Midi",
    "laprovence.com": "La Provence",
    "lalsace.fr": "L'Alsace",
    "lanouvellerepublique.fr": "La Nouvelle République",
    "lindependant.fr": "L'Indépendant",
    "midilibre.fr": "Midi libre",
    "estrepublicain.fr": "L'Est républicain",
    "republicain-lorrain.fr": "Le Républicain lorrain",
    "vosgesmatin.fr": "Vosges Matin",
    "leprogres.fr": "Le Progrès",
    "bienpublic.com": "Le Bien public",
    "lejsl.com": "Le Journal de Saône-et-Loire",
    "lamontagne.fr": "La Montagne",
    "lepopulaire.fr": "Le Populaire du Centre",
    "larep.fr": "La République du Centre",
    "lunion.fr": "L'Union",
    "courrier-picard.fr": "Le Courrier picard",
    "paris-normandie.fr": "Paris-Normandie",
    "corsematin.com": "Corse-Matin",
    "charentelibre.fr": "Charente libre",
    "larepubliquedespyrenees.fr": "La République des Pyrénées",
    "usinenouvelle.com": "L'Usine nouvelle",
    "ici.fr": "ICI",
    "francebleu.fr": "ICI",
    "tv5monde.com": "TV5 Monde",
    "arte.tv": "Arte",
    "lcp.fr": "LCP",
    "publicsenat.fr": "Public Sénat",
    "lalibre.be": "La Libre Belgique",
    "levif.be": "Le Vif",
    "tdg.ch": "Tribune de Genève",
    "24heures.ch": "24 Heures",
    "radio-canada.ca": "Radio-Canada",
    "lapresse.ca": "La Presse",
    "lactualite.com": "L'actualité",
    "wsj.com": "The Wall Street Journal",
    "nbcnews.com": "NBC News",
    "cbsnews.com": "CBS News",
    "spiegel.de": "Der Spiegel",
    "zeit.de": "Die Zeit",
    "faz.net": "Frankfurter Allgemeine Zeitung",
    "sueddeutsche.de": "Süddeutsche Zeitung",
    "zdfheute.de": "ZDF",
    "corriere.it": "Corriere della Sera",
    "repubblica.it": "La Repubblica",
    "publico.pt": "Público",
    "irishtimes.com": "The Irish Times",
    "nhk.or.jp": "NHK",
    "kyodonews.net": "Kyodo News",
    "japantimes.co.jp": "The Japan Times",
    "lorientlejour.com": "L'Orient-Le Jour",
    "timesofisrael.com": "The Times of Israel",
    "kyivindependent.com": "The Kyiv Independent",
    "washingtonpost.com": "The Washington Post",
    "lesoir.be": "Le Soir",
    "theconversation.com": "The Conversation",
    "pourlascience.fr": "Pour la science",
    "courrierinternational.com": "Courrier international",
    "europe1.fr": "Europe 1",
    "quebecscience.qc.ca": "Québec Science",
    "actu-environnement.com": "Actu-Environnement",
    "lemondeinformatique.fr": "Le Monde informatique",
    "usine-digitale.fr": "L'Usine digitale",
    "lequotidiendumedecin.fr": "Le Quotidien du médecin",
    "dalloz-actualite.fr": "Dalloz actualité",
    "leclubdesjuristes.com": "Le Club des juristes",
    "banquedesterritoires.fr": "Banque des territoires",
    "lagazettedescommunes.com": "La Gazette des communes",
    "maire-info.com": "Maire-info",
    "cafepedagogique.net": "Café pédagogique",
    "connaissancedesenergies.org": "Connaissance des énergies",
    "terre-net.fr": "Terre-net",
    "lafranceagricole.fr": "La France agricole",
    "air-journal.fr": "Air Journal",
    "agenceurope.eu": "Agence Europe",
    "conseil-constitutionnel.fr": "Conseil constitutionnel",
    "ameli.fr": "Assurance maladie",
    "amf-france.org": "AMF",
    "mnhn.fr": "Muséum national d'histoire naturelle",
    "brgm.fr": "BRGM",
    "ofdt.fr": "OFDT",
    "inpi.fr": "INPI",
    "inrs.fr": "INRS",
    "asnr.fr": "ASNR",
    "unedic.org": "Unédic",
    "caissedesdepots.fr": "Caisse des dépôts",
    "lassuranceretraite.fr": "Assurance retraite",
    "franceagrimer.fr": "FranceAgriMer",
    "agencebio.org": "Agence Bio",
    "rte-france.com": "RTE",
    "aphp.fr": "AP-HP",
    "institutducerveau.org": "Institut du cerveau",
    "academie-medecine.fr": "Académie de médecine",
    "academie-sciences.fr": "Académie des sciences",
    "un.org": "ONU",
    "news.un.org": "ONU Info",
    "unhcr.org": "HCR",
    "iea.org": "Agence internationale de l'énergie",
    "iaea.org": "AIEA",
    "wto.org": "OMC",
    "bis.org": "Banque des règlements internationaux",
    "osce.org": "OSCE",
    "icrc.org": "CICR",
    "iucn.org": "UICN",
    "ons.gov.uk": "Office for National Statistics",
    "gov.uk": "Gouvernement britannique",
    "admin.ch": "Confédération suisse",
    "olympics.com": "CIO",
    "banque-france.fr": "Banque de France",
    "has-sante.fr": "Haute Autorité de santé",
    "meteofrance.fr": "Météo-France",
    "inrae.fr": "INRAE",
    "pasteur.fr": "Institut Pasteur",
    "thelancet.com": "The Lancet",
    "nejm.org": "The New England Journal of Medicine",
    "bmj.com": "The BMJ",
    "pnas.org": "PNAS",
    "courdecassation.fr": "Cour de cassation",
    "conseil-etat.fr": "Conseil d'État",
    "ccomptes.fr": "Cour des comptes",
    "oecd.org": "OCDE",
    "ipcc.ch": "Giec",
    "imf.org": "FMI",
    "worldbank.org": "Banque mondiale",
    "ilo.org": "OIT",
    "echr.coe.int": "Cour européenne des droits de l'homme",
    "coe.int": "Conseil de l'Europe",
    "defenseurdesdroits.fr": "Défenseur des droits",
    "autoritedelaconcurrence.fr": "Autorité de la concurrence",
    "igas.gouv.fr": "Igas",
    "observatoire-des-inegalites.fr": "Observatoire des inégalités",
    "ofce.sciences-po.fr": "OFCE",
}


def sous_domaine(hote: str, domaine: str) -> bool:
    """Le domaine lui-même ou l'un de ses sous-domaines, jamais un homonyme.

    `endswith("ined.fr")` acceptait « combined.fr » comme source PRIMAIRE."""
    domaine = domaine.lstrip(".")
    return hote == domaine or hote.endswith("." + domaine)


def officiel_ou_recherche(url: str) -> bool:
    """Institution, organisme de recherche ou université : un document ancien y
    reste une référence, contrairement à une page de presse."""
    try:
        hote = (urlparse(url).hostname or "").lower()
    except ValueError:
        return False
    return (any(sous_domaine(hote, d) for d in INSTITUTIONS + RECHERCHE)
            or bool(_UNIVERSITE_RE.search(hote)))


def reconnu(url: str) -> bool:
    try:
        hote = (urlparse(url).hostname or "").lower()
    except ValueError:
        return False
    morceaux = hote.split(".")
    if any(".".join(morceaux[i:]) in RECONNUS for i in range(len(morceaux) - 1)):
        return True
    return bool(_UNIVERSITE_RE.search(hote))
