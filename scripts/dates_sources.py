# -*- coding: utf-8 -*-
"""La date d'une source se LIT, elle ne se demande pas au rédacteur.

22/12 : la brève « dépression aux Tuamotu » annonçait un passage au sud de
Tahiti « dans la nuit de mercredi à jeudi ». La phrase venait d'un article de
février 2024 sur la dépression Nat, remis au rédacteur sans date ; il a écrit
« 23 décembre 2026 », le lendemain de la publication.

Ordre de confiance : la page lue, l'adresse, le flux RSS, le préfixe que le
moteur de recherche colle à l'extrait. Les dates de `ddgs.news` n'en font PAS
partie : vérifiées sur dix sujets, elles se trompent de plusieurs semaines."""
import re
from datetime import date, datetime, timedelta
from email.utils import parsedate_to_datetime

from controles_texte import nuits_impossibles

# Une page de presse plus vieille n'est pas une source de l'événement du jour.
# Sources de presse citées par les brèves de décembre et datées par leur
# adresse : 37 ont 30 jours ou moins, 1 a 38 jours, 2 ont plus de 200 jours.
PRESSE_AGE_MAX_J = 90
LUE_MIN = 800            # même valeur que CHAPEAU_SOURCE_LUE_MIN (pipeline)

_MOIS = ("janvier février mars avril mai juin juillet août septembre octobre "
         "novembre décembre").split()
_ANGLAIS = {m: i for i, m in enumerate(
    "jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}
_META = re.compile(
    r'(?:"datePublished"\s*:\s*"|(?:article:published_time|datePublished)"\s+content="|'
    r'content=")(\d{4})-(\d\d)-(\d\d)[^"]*"(?P<suite>[^>]{0,60})')

_LUES: dict[str, date] = {}


def _d(a, m, j):
    try:
        return date(int(a), int(m), int(j))
    except ValueError:
        return None


def cle(url: str) -> str:
    u = str(url or "").strip().lower().split("#", 1)[0].split("?", 1)[0]
    return re.sub(r"^https?://(www\.)?", "", u).rstrip("/")


def dans_la_page(html: str):
    """Date de publication déclarée par la page elle-même, sinon None."""
    for m in _META.finditer(html or ""):
        direct = not m.group(0).startswith("content=")
        if direct or re.search(r"published_time|datePublished", m["suite"]):
            return _d(m[1], m[2], m[3])
    return None


def noter(url: str, html: str) -> None:
    d = dans_la_page(html)
    if d:
        _LUES[cle(url)] = d


def dans_l_adresse(url: str):
    u = str(url or "")
    for motif, ordre in (
            (r"/(20\d\d)[/-]([01]\d)[/-]([0-3]\d)(?=[/_-]|$)", (1, 2, 3)),
            (r"[/.-](20\d\d)([01]\d)([0-3]\d)(?=$|[-/?_.#])", (1, 2, 3)),
            (r"-([0-3]\d)-([01]\d)-(20\d\d)-", (3, 2, 1))):
        m = re.search(motif, u)
        if m and (d := _d(*(m[i] for i in ordre))):
            return d
    return None


def dans_l_extrait(texte: str, jour: date):
    """« Nov 14, 2026 · … » ou « 2 days ago · … » : préfixe du moteur."""
    t = str(texte or "")
    m = re.match(r"\s*([A-Z][a-z]{2})[a-z]* (\d{1,2}), (20\d\d) ·", t)
    if m and m[1].lower() in _ANGLAIS:
        return _d(m[3], _ANGLAIS[m[1].lower()], m[2])
    m = re.match(r"\s*(\d+) (minute|hour|day|week)s? ago ·", t)
    if m:
        return jour - timedelta(days=int(m[1]) * {"day": 1, "week": 7}.get(m[2], 0))
    return None


def _flux(s):
    s = str(s or "").strip()
    if not s:
        return None
    m = re.match(r"(\d{4})-(\d\d)-(\d\d)", s)
    if m:
        return _d(*m.groups())
    try:
        return parsedate_to_datetime(s).date()
    except (TypeError, ValueError, IndexError):
        return None


def connue(source: dict, jour: date | None = None):
    """Date réelle d'une source fournie, ou None si rien ne l'établit."""
    jour = jour or datetime.now().date()
    d = (_LUES.get(cle(source.get("url"))) or dans_l_adresse(source.get("url"))
         or _flux(source.get("date_flux")) or dans_l_extrait(source.get("snippet"), jour))
    return d if d and d <= jour + timedelta(days=1) else None


def en_clair(d: date) -> str:
    return f"{'1er' if d.day == 1 else d.day} {_MOIS[d.month - 1]} {d.year}"


def hors_actualite(source: dict, primaire: bool, jour: date | None = None) -> str:
    """Pourquoi cette source ne peut pas nourrir une brève du jour, sinon "".

    Les documents officiels restent : une loi ou un rapport ancien éclaire un
    fait du jour. Une page de presse, elle, doit être récente, ou au moins avoir
    été lue, ou venir de l'actualité : un simple extrait sans date peut parler
    d'un autre événement, et personne ne le verra."""
    if primaire:
        return ""
    jour = jour or datetime.now().date()
    d = connue(source, jour)
    if d:
        age = (jour - d).days
        return f"presse de {age} jours" if age > PRESSE_AGE_MAX_J else ""
    if (len(source.get("snippet") or "") >= LUE_MIN or source.get("_reprise_veille")
            or source.get("_axe") == "actualités"):
        return ""
    return "extrait de presse sans date"


def du_moment(source: dict, jours: int, jour: date | None = None) -> bool:
    """Publiée ces derniers jours. Sans date lisible, seul un résultat
    d'actualité est cru : deux frappes sur Sanaa à un mois d'écart se
    ressemblent mot pour mot."""
    jour = jour or datetime.now().date()
    d = connue(source, jour)
    return (jour - d).days <= jours if d else source.get("_axe") == "actualités"


def _portee_par(texte: str, d: date) -> bool:
    t = str(texte or "").lower()
    return any(f in t for f in (en_clair(d), f"{d.day} {_MOIS[d.month - 1]}",
                                d.isoformat(), d.strftime("%d/%m/%Y"),
                                d.strftime("%B %d, %Y").lower()))


def dater(art: dict, fournies: list, lire_date, effacer: bool = False,
          jour: date | None = None) -> list[str]:
    """Remet la vraie date sur chaque source citée. Avec `effacer`, retire celle
    que rien n'établit : ni la page, ni l'adresse, ni le texte fourni."""
    par_url = {cle(s.get("url")): s for s in fournies or [] if isinstance(s, dict)}
    journal = []
    for s in art.get("sources") or []:
        if not isinstance(s, dict) or not s.get("url"):
            continue
        f = par_url.get(cle(s["url"])) or {"url": s["url"]}
        vraie, dite = connue(f, jour), lire_date(s.get("date"))
        if vraie:
            if dite != vraie:
                journal.append(f"{s.get('date') or 'sans date'} → {en_clair(vraie)} — {cle(s['url'])[:70]}")
            s["date"] = en_clair(vraie)
        elif effacer and dite and not _portee_par(f.get("snippet"), dite):
            journal.append(f"{s.get('date')} retirée, rien ne l'établit — {cle(s['url'])[:70]}")
            s["date"] = ""
    return journal


# ── Une date écrite en clair quand la source dit « jeudi » (25/12) ───────────
# L'ancrage exige que tout nombre d'une phrase soit dans une source. « Le 24
# décembre 2026, Donald Trump a annoncé… » tombait donc quand la presse écrit
# « jeudi », et le chapeau de secours, sans aucune date, était publié à la place :
# quatre brèves le 25/12 sans que le lecteur sache quand. Une date se prouve
# autrement qu'un chiffre : par le jour de la semaine et le jour de parution.
# Rejoué sur 1 301 phrases de six runs : 34 retirées pour un nombre, 8 rendues,
# les 8 avec la bonne date.
_JOURS = "lundi mardi mercredi jeudi vendredi samedi dimanche".split()
_J = r"\d{1,2}(?:er)?"
_DATES_ECRITES = re.compile(
    rf"\b(?:(?:{'|'.join(_JOURS)})\s+)?({_J}(?:(?:\s*,\s*|\s+(?:au|et|ou|à)\s+(?:le\s+)?)"
    rf"(?:(?:{'|'.join(_JOURS)})\s+)?{_J})*)\s+({'|'.join(_MOIS)})(?:\s+(20\d\d))?\b", re.I)


def _plus_proche(j: int, m: int, repere: date):
    c = [x for a in (repere.year - 1, repere.year, repere.year + 1) if (x := _d(a, m, j))]
    return min(c, key=lambda x: abs((x - repere).days)) if c else None


def textes_dates(sources: list, jour: date | None = None) -> list:
    """[(texte en minuscules, date de parution ou None)] pour `date_prouvee`."""
    return [(" ".join(str(s.get("snippet") or "").lower().split()), connue(s, jour))
            for s in sources or [] if isinstance(s, dict) and s.get("snippet")]


def date_prouvee(d: date, textes: list) -> bool:
    """Une source porte-t-elle cette date ? Écrite en entier ; écrite sans année
    par une source dont on connaît la parution ; ou désignée par son jour dans un
    texte paru le jour même ou dans les six jours suivants. Une date à venir doit
    être écrite : « jeudi » pourrait être celui d'avant."""
    ecrite = re.compile(rf"(?<!\d){'(?:1er|1)' if d.day == 1 else d.day}\s+{_MOIS[d.month - 1]}"
                        r"(?:\s+(20\d\d))?(?!\d)")
    nomme = re.compile(rf"\b{_JOURS[d.weekday()]}\b(?!\s+(?:prochain|dernier))")
    for texte, parution in textes:
        for m in ecrite.finditer(texte):
            if int(m[1]) == d.year if m[1] else (
                    parution and _plus_proche(d.day, d.month, parution) == d):
                return True
        if parution and 0 <= (parution - d).days <= 6 and nomme.search(texte):
            return True
    return False


def dates_prouvees(phrase: str, textes: list, jour: date) -> list:
    """Dates écrites dans la phrase et portées par une source, telles qu'écrites."""
    vues = []
    sans_dates_prouvees(phrase, textes, jour, vues)
    return vues


def sans_dates_prouvees(phrase: str, textes: list, jour: date, vues: list | None = None) -> str:
    """La phrase sans les dates qu'une source porte, pour contrôler le reste.
    Une date que rien ne porte reste : ses nombres seront exigés comme avant."""
    if nuits_impossibles(phrase):
        return str(phrase or "")

    def _remplace(m):
        mois = _MOIS.index(m[2].lower()) + 1
        reste = False

        def _un(x):
            nonlocal reste
            j = int(re.match(r"\d+", x[0])[0])
            d = _d(m[3], mois, j) if m[3] else _plus_proche(j, mois, jour)
            if d and date_prouvee(d, textes):
                return ""
            reste = True
            return x[0]
        jours = re.sub(_J, _un, m[1])
        if reste:
            return f"{jours} {m[2]} {m[3] or ''}"
        if vues is not None:
            vues.append(m[0])
        return " "
    return _DATES_ECRITES.sub(_remplace, str(phrase or ""))
