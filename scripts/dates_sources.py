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
            (r"[/-](20\d\d)([01]\d)([0-3]\d)(?=$|[-/?_.#])", (1, 2, 3)),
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
