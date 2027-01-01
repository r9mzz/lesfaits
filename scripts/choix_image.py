# -*- coding: utf-8 -*-
"""Choisir, parmi les photos proposées par la banque d'images, celle qui montre
le sujet — au lieu de prendre la première (jusqu'au 23/12 : deux passants à Paris
pour la visite de Macron au Liban, des soldats pour une usine serbe).

Pexels décrit chaque photo en anglais (`alt`). On compare cette description aux
mots-clés du rédacteur, et on écarte ce qui induirait en erreur : un autre pays,
un drapeau, des militaires ou des inconnus que personne n'a demandés.
Fonctions pures, sans réseau.
"""
import re

_VIDES = {
    "a", "an", "the", "of", "in", "on", "at", "by", "with", "and", "or", "for", "to",
    "from", "is", "are", "near", "over", "under", "view", "photo", "image", "content",
    "keywords", "keyword", "beautiful", "modern", "s",
}
# Présents sans avoir été demandés, ces éléments changent le sens de la photo.
_INTRUS = {
    "militaire": (3, r"soldiers?|troops|military|army|armed|rifles?|guns?|weapons?|combat|warships?"),
    "drapeau": (3, r"flags?"),
    "violence": (3, r"conflict|war|warfare|riots?|destroyed|destruction|ruins?|burned|burnt|debris|"
                    r"abandoned|derelict|graffiti\S*"),
    # Une plage de vacances sous « canicule : mortalité en hausse » (essai du 23/12).
    "vacances": (3, r"beach\w*|vacations?|holidays?|enjoy\w*|resorts?|paradise|idyllic|turquoise|swimm\w*|"
                    r"adventur\w*|sunbath\w*|smiling|festive|party"),
    "personne": (2, r"man|men|woman|women|people|person|girl|boy|child|children|couple|portrait|"
                    r"businessm[ae]n|businesswom[ae]n|crowd|friends|tourists?|protest\w*|worker|workers"),
    # 01/01 : « car factory assembly line » rendait une chaîne d'embouteillage.
    "boisson": (3, r"bottles?|bottling|beers?|wines?|brewery"),
    "fiction": (3, r"toys?|figurines?|miniature|lego|illustration|render\w*|3d|cartoon"),
}
# Lieu nommé par la photo (anglais) → racines françaises cherchées dans la brève.
_INCONNU = r"\b(?:in|of|near|at) ((?:[A-ZÀ-Ý][\wÀ-ÿ'-]+,? ?)+)"  # « in Baku, Azerbaijan »
# 30/12 : l'Assemblée nationale piratée était illustrée par celle de Hanoï, les Intercités par
# une gare de Melbourne. Un lieu qu'on ne connaît pas détonne même sans virgule : 5 photos
# sur 65 dans les journaux des derniers runs, toutes les cinq prises ailleurs.
_SITUE = r"\b(?:in|near|at) (?:the )?((?:[A-ZÀ-ÝĀ-ſ][\wÀ-ſ'-]+ ?)+)(?!\w|,? ?[A-ZÀ-Ý])"  # « Colmar, France » : la règle de la virgule
_PAS_UN_LIEU = {"january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
                "november", "december", "spring", "summer", "autumn", "winter", "christmas", "victorian", "gothic", "art"}
_FRANCE = (r"france|french|paris|marseille|lyon|normandy|brittany|bordeaux|nice", r"\bfranç|\bfrance|paris")
_LIEUX = [
    (r"german\w*|berlin|munich|hamburg", "allem|berlin"), (r"ital\w+|rome|venice|milan", "itali|rome"),
    (r"spain|spanish|madrid|barcelona", "espagn|madrid"), (r"portug\w+|lisbon|porto", "portug"),
    (r"uk|england|english|brit\w+|london|scot\w+", "royaume-uni|britann|angle|londres|écoss"),
    (r"ireland|irish|dublin", "irland"), (r"luxembourg\w*", "luxemb"), (r"azerbaijan\w*|baku", "azerba|bakou"), (r"swiss|switzerland|geneva|zurich", "suisse|genève"),
    (r"belgi\w+|brussels", "belg|bruxelles|europ"), (r"netherlands|dutch|amsterdam", "pays-bas|néerland"),
    (r"europe\w*|eu", "europ|\\bue\\b"), (r"pol(?:and|ish)|warsaw", "polog|polon"), (r"ukrain\w+|kyiv", "ukrain|kiev"),
    (r"russia\w*|moscow|soviet|vostok|soyuz", "russ|moscou"), (r"serbia\w*|belgrade", "serb|belgrade"),
    (r"croatia\w*|zagreb|hırvatistan", "croat"), (r"hungar\w+|budapest", "hongr|budapest"), (r"greece|greek|athens", "grèce|grec"),
    (r"turk\w+|türkiye|istanbul|ankara|[iİ]\u0307?zmir", "turqu|turc|istanbul"), (r"sweden|swedish|norw\w+|denmark|danish|finland|iceland\w*",
     "suède|suédois|norv|danemark|danois|finland|island"), (r"austria\w*|vienna|czech|prague|romania\w*", "autrich|vienne|tchè|prague|rouman"),
    (r"usa|us|united states|america\w*|washington|new york|manhattan|california\w*|texas|florida|chicago|los angeles|hawaii|san francisco|alcatraz",
     "états-unis|améric|washington|new york|califor|texas|florid|trump"), (r"canad\w+|toronto|quebec", "canad|québec"),
    (r"mexic\w+", "mexi"), (r"brazil\w*|rio de janeiro|são paulo", "brés"), (r"peru\w*|cusco|lima", "pérou|péruv"),
    (r"bolivia\w*|la paz", "boliv"), (r"colombia\w*", "colomb"), (r"argentin\w+|mar del plata", "argentin"), (r"chile\w*", "chili"),
    (r"cuba\w*|havana", "cub"), (r"haiti\w*|congo\w*|monusco|goma", "haït|congo"),
    (r"chin(?:a|ese)|beijing|shanghai|taiwan\w*", "chin|pékin|taïwan"), (r"japan\w*|tokyo", "japon|tokyo"), (r"korea\w*|seoul", "corée|coréen"),
    (r"india\w*|delhi|mumbai", "\\binde|indien"), (r"pakistan\w*|karachi|swat valley", "pakist"), (r"thai\w*|phuket|bangkok", "thaï"),
    (r"vietnam\w*|hanoi", "viet|viêt|hanoï"), (r"indonesia\w*|bali", "indonés"), (r"bangladesh\w*", "bangladesh|bangladais"),
    (r"singapore", "singapour"), (r"hong kong", "hong kong"), (r"australia\w*|sydney", "austral"),
    (r"israel\w*|jerusalem|tel aviv", "israél|israël|jérusalem"), (r"gaza|palestin\w+", "gaza|palestin"),
    (r"leban\w+|beirut", "liban|beyrouth"), (r"iran\w*|tehran", "iran|téhéran"), (r"iraq\w*|syria\w*", "irak|syri"),
    (r"egypt\w*|cairo", "égypt"), (r"dubai|emirates|saudi\w*|qatar\w*", "duba|émirat|saoud|qatar"),
    (r"morocc\w+|algeria\w*|tunisia\w*", "maroc|algér|tunis"), (r"senegal\w*|dakar", "sénégal|dakar"),
    (r"nigeria\w*|kenya\w*|south africa\w*|cape town", "nigéri|kenya|afrique du sud"),
]


def _lieu_etranger(alt: str, req: str, ctx: str) -> bool:
    """La photo nomme-t-elle un pays dont la brève ne parle pas ?"""
    # Les sièges d'institutions sont « à New York » ou « à Strasbourg » sans que
    # la brève parle des États-Unis ou de la France.
    if any(i in alt and i in req for i in ("united nations", "european parliament", "european commission")):
        return False
    for lieu, racines in _LIEUX:
        if (re.search(rf"\b(?:{lieu})\b", alt) and not re.search(rf"\b(?:{lieu})\b", req)
                and not re.search(racines, ctx)):
            return True
    # La France ne détonne que si la brève se passe ailleurs, et nulle part ici.
    lieu, racines = _FRANCE
    if re.search(rf"\b(?:{lieu})\b", alt) and not re.search(rf"\b(?:{lieu})\b", req):
        ailleurs = any(re.search(rac, ctx) for _, rac in _LIEUX)
        return ailleurs and not re.search(racines, ctx)
    return False


# Ces objets portent la marque d'un pays (urne aux couleurs américaines, « UNITED STATES
# NATIONAL BANK » au fronton) que la description passe souvent sous silence (27/12 : trois
# brèves, France, Serbie et Canada, illustrées par les États-Unis).
_NATIONAL = (r"vot(?:e|es|er|ers|ing)|ballots?|polling|elections?|banks?|banknotes?|dollars?|currency|capitol|"
             r"courthouse|parliament|government|city hall|police\w*|embassy")


def _pays_tu(alt: str, req: str, ctx: str) -> bool:
    """La photo montre-t-elle un objet « national » sans dire de quel pays ?"""
    if not re.search(rf"\b(?:{_NATIONAL})\b", alt):
        return False
    tous = [*_LIEUX, _FRANCE]
    if any(re.search(rf"\b(?:{lieu})\b", alt) for lieu, _ in tous) or "united nations" in alt:
        return False  # pays dit : `_lieu_etranger` juge
    # La banque d'images est surtout américaine : sans précision, le doute ne gêne que les autres pays.
    return (any(re.search(rac, ctx) or re.search(rf"\b(?:{lieu})\b", req) for lieu, rac in tous)
            and not re.search("états-unis|américain|trump|washington", ctx))


def _marques(titre: str) -> set[str]:
    """SpaceX, OpenAI, ChatGPT : un nom à majuscule interne se reconnaît tel quel
    dans une description anglaise. Cinq lettres au moins : « CoV » (SARS-CoV-2) se
    retrouvait dans « graffiti-covered » (essai du 23/12)."""
    return {m.lower() for m in re.findall(r"\b[A-Z][a-z]+[A-Z]\w*", titre or "") if len(m) >= 5}


def requete_propre(texte: str) -> str:
    """Mots-clés envoyés à la banque d'images. « un » y désigne l'ONU : pris pour
    l'article français, il faisait partir une recherche de passants."""
    t = re.sub(r"[^\w\s'-]", " ", (texte or "").lower())
    t = re.sub(r"\bun\b", "united nations", t)
    garde = [m for m in t.split() if m not in {"content", "keywords", "keyword", "s"}]
    return " ".join(garde[:7])


def requetes(mots: str, titre: str = "") -> list[str]:
    """Recherches à lancer : les mots du rédacteur, la marque du titre s'il y en a une, et le
    pays seul : une vue de Belgrade vaut mieux qu'une urne américaine."""
    q = requete_propre(mots)
    marques = sorted(m for m in _marques(titre) if m not in q)
    pays = next((m[0] for lieu, _ in [*_LIEUX, _FRANCE]
                 if (m := re.search(rf"\b(?:{lieu})\b", q)) and m[0] not in ("us", "eu", "uk")), None)
    return ([q] + ([f"{' '.join(marques[:2])} {' '.join(q.split()[:2])}"] if marques else [])
            + ([f"{pays} city"] if pays and len(q.split()) > 1 else []))


def _racines(texte: str) -> set[str]:
    return {m[:5] if len(m) > 5 else m.rstrip("s")
            for m in re.findall(r"[a-z0-9]+", (texte or "").lower())
            if m not in _VIDES and len(m) > 1}


# 29/12 : la mort de la doyenne des Français illustrée par une femme souriante qui tient
# un gâteau d'anniversaire. Une photo de fête n'accompagne jamais un décès, même si la
# recherche la demandait (« elderly woman birthday »).
_DEUIL = re.compile(r"\b(?:morte?s?|d[ée]c[èe]s|d[ée]c[ée]d[ée]e?s?|tu[ée]e?s?|obs[èe]ques|deuil|"
                    r"bless[ée]e?s?)\b")  # 01/01 : un feu d'artifice pour une explosion, 23 blessés
_FETE = re.compile(r"\b(?:birthday|cakes?|cupcakes?|part(?:y|ies)|celebrat\w+|balloons?|wedding|bride|"
                   r"smil(?:e|es|ing)|laugh\w*|cheerful\w*|happy|joyful\w*|festive|fireworks?)\b")


def note(alt: str, requete: str, contexte: str = "", adresse: str = "") -> int:
    """Points gagnés par la description `alt`. `contexte` : titre et résumé français.
    `adresse` : page de la photo, qui nomme parfois le lieu que la description tait
    (31/12 : « Moody photo of a prison cell » à l'adresse « grille-in-alcatraz-prison »)."""
    alt_l, req_l, ctx = (alt or "").lower(), (requete or "").lower(), (contexte or "").lower()
    points = 2 * len(_racines(alt_l) & _racines(req_l))
    points += 3 * sum(bool(re.search(rf"\b{re.escape(m)}\b", alt_l)) for m in _marques(contexte) if m not in req_l)
    mots_adresse = re.sub(r"[-/]+", " ", (adresse or "").lower().split("/photo/")[-1])
    etranger = _lieu_etranger(alt_l, req_l, ctx) or _lieu_etranger(mots_adresse, req_l, ctx)
    # Lieu absent de la table (« in Baku, Azerbaijan ») : la virgule le trahit.
    if not etranger:
        longs = [m for m in re.findall(r"[^\W\d_]{4,}", alt or "")]
        titre = sum(m[0].isupper() for m in longs) > len(longs) * .6  # « Man Standing In Front » : tout en capitales
        situes = [] if titre else re.findall(_SITUE, alt or "")
        for lieu in re.findall(_INCONNU, alt or "") + situes:
            mots = [m.lower() for m in re.findall(r"[\wÀ-ÿ'-]+", lieu)]
            if ("," in lieu.strip(" ,") or lieu in situes and mots[0] not in _PAS_UN_LIEU) and not any(m[:4] in ctx or m in req_l for m in mots) \
                    and not any(re.search(rf"\b(?:{x})\b", lieu.lower()) for x, _ in [*_LIEUX, _FRANCE]):
                etranger = True
    for nom, (malus, motif) in _INTRUS.items():
        if re.search(rf"\b(?:{motif})\b", alt_l) and not re.search(rf"\b(?:{motif})\b", req_l):
            # Le drapeau du pays dont on parle est à sa place.
            if nom == "drapeau" and not etranger and re.search(r"french|france|european|united nations", alt_l):
                continue
            points -= malus
    if _DEUIL.search(ctx) and _FETE.search(alt_l):
        points -= 12
    return points - (4 if etranger else 6 if _pays_tu(alt_l, req_l, ctx) else 0)


# Deux mots du sujet dans la description, sans intrus. En dessous, la photo ne
# montre pas le sujet : on essaie la recherche suivante.
NOTE_MIN = 4


# Un seul mot, sans intrus : acceptable quand aucune recherche ne fait mieux.
NOTE_PASSABLE = 2


def classer(photos: list, requete: str, contexte: str = "") -> list[tuple[int, dict]]:
    """Photos de la meilleure à la moins bonne ; à égalité, l'ordre de la banque."""
    uniques = {p.get("id", i): p for i, p in reversed(list(enumerate(photos)))}
    notes = [(note(p.get("alt", ""), requete, contexte, p.get("url", "")), p) for p in reversed(list(uniques.values()))]
    return sorted(notes, key=lambda x: -x[0])


def empreinte(img) -> int:
    """Empreinte visuelle (dHash 256 bits) : la même photo recompressée garde la
    même empreinte, contrairement au MD5 du fichier."""
    g = img.convert("L").resize((17, 16)).tobytes()
    return sum((g[r * 17 + c] > g[r * 17 + c + 1]) << (r * 16 + c)
               for r in range(16) for c in range(16))


def deja_vue(e: int, connues, ecart: int = 36) -> bool:
    """Mesuré le 23/12 sur les 271 images du site : 30 au plus entre une photo et
    sa copie recompressée, 60 au moins entre deux photos différentes."""
    return any(bin(e ^ k).count("1") <= ecart for k in connues)
