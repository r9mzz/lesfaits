"""Page de test du design « premium » : /test/h4t8wq2n/ (19/12, demande de Nahil).

Reprend la maquette validée (sans l'orbe) et la remplit avec les VRAIES données :
data/articles.json pour la une, le fil et la rubrique, la page HTML de l'article
de une pour l'encadré « Pourquoi cet article a été publié ». Aucun texte
d'exemple de la maquette n'est conservé : pas de chiffre, de source ni de résumé
inventés.

La page est en noindex, n'entre pas dans le sitemap et n'est liée de nulle part.
Elle ne touche à aucune page du site : elle n'écrit que test/h4t8wq2n/index.html.

    python scripts/build_test_premium.py            # écrit la page
    python scripts/build_test_premium.py --check    # vérifie sans écrire
"""
from __future__ import annotations

import html
import json
import re
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
SORTIE = ROOT / "test" / "h4t8wq2n" / "index.html"

RUBRIQUES = [("societe", "Société"), ("science", "Science"), ("economie", "Économie"),
             ("tech", "Tech"), ("sante", "Santé"), ("environnement", "Environnement")]
NOM_RUBRIQUE = dict(RUBRIQUES)
JOURS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
        "septembre", "octobre", "novembre", "décembre"]
NIVEAU = {"primaire": 3, "secondaire": 2, "tertiaire": 1}
# Extraits RÉELS des listes du pipeline (_TITRE_SENSATIONNALISTE_RE, _CLICHES_IA_RE,
# _PRISE_DE_POSITION_RE) : ne rien afficher ici que le code ne retire pas.
MOTS_BARRES = ["incroyable", "choc", "insolite", "stupéfiant",
               "constitue un enjeu majeur", "s’inscrit dans une dynamique",
               "pourrait transformer", "il est essentiel de"]
LIBELLE_NIVEAU = {"primaire": "source primaire", "secondaire": "média de référence",
                  "tertiaire": "source de contexte"}

e = html.escape


def _qualite(url: str) -> str:
    """Même classement que le pipeline (une seule source de vérité). Pas de
    repli silencieux : un import raté afficherait de faux niveaux de fiabilité."""
    sys.path.insert(0, str(ROOT / "scripts"))
    from pipeline import qualite_source
    return qualite_source(url)


def _date_article(s: str) -> datetime | None:
    m = re.match(r"(\d{1,2}) (\w+) (\d{4})(?:, (\d{1,2})h(\d{2}))?", s or "")
    if not m or m.group(2) not in MOIS:
        return None
    return datetime(int(m.group(3)), MOIS.index(m.group(2)) + 1, int(m.group(1)),
                    int(m.group(4) or 0), int(m.group(5) or 0))


def _image(slug: str) -> str | None:
    d = ROOT / "assets" / "images"
    for nom in (f"{slug}.webp", f"{slug}.jpg"):
        if (d / nom).exists():
            return f"/assets/images/{nom}"
    return None


def _minutes(a: dict) -> str:
    if a.get("format") == "breve":
        return "Brève"
    return f"{max(1, round((a.get('nb_mots') or 0) / 220))} min"


def _resume(a: dict) -> str:
    r = a.get("resume") or ""
    return " ".join(r) if isinstance(r, list) else str(r)


def _pourquoi(slug: str) -> dict:
    """Lit les sources et les lignes « Pourquoi » réelles de la page de l'article."""
    p = ROOT / "articles" / f"{slug}.html"
    h = p.read_text(encoding="utf-8") if p.exists() else ""
    sources = []
    for li in re.findall(r'<li id="source-\d+">(.*?)</li>', h, re.S):
        cite = re.search(r"<cite>(.*?)</cite>", li, re.S)
        url = re.search(r'href="(https?://[^"]+)"', li)
        if not cite:
            continue
        q = _qualite(url.group(1) if url else "")
        if q == "interdite":
            continue
        sources.append({"nom": html.unescape(re.sub(r"<[^>]+>", "", cite.group(1))).strip(),
                        "q": q})
    sources_ordre = list(sources)
    sources.sort(key=lambda s: -NIVEAU[s["q"]])
    lignes = {}
    bloc = re.search(r'<div class="art__pourquoi">(.*?)</div>', h, re.S)
    for cle, txt in re.findall(r"<li><strong>(.*?)\s*:</strong>(.*?)</li>", bloc.group(1) if bloc else "", re.S):
        lignes[html.unescape(cle).strip()] = html.unescape(re.sub(r"<[^>]+>", "", txt)).strip()
    return {"sources": sources, "sources_ordre": sources_ordre, "lignes": lignes}


def _lien_lettre() -> str:
    idx = ROOT / "index.html"
    m = re.search(r'https://[a-z0-9]+\.sibforms\.com/serve/[^"\']+', idx.read_text(encoding="utf-8")) if idx.exists() else None
    return m.group(0) if m else "/#newsletter"


def valeurs(maintenant: datetime | None = None) -> dict:
    maintenant = maintenant or datetime.now(ZoneInfo("Europe/Paris"))
    articles = json.loads((ROOT / "data" / "articles.json").read_text(encoding="utf-8"))
    articles = [a for a in articles if a.get("slug") and a.get("titre")]
    articles.sort(key=lambda a: _date_article(a.get("date", "")) or datetime.min, reverse=True)
    illustres = [a for a in articles if _image(a["slug"])]

    une, pile = illustres[0], illustres[1:3]
    pris = {a["slug"] for a in [une, *pile]}
    fil = [a for a in articles if a["slug"] not in pris][:5]
    pris |= {a["slug"] for a in fil}

    # Une carte par rubrique : son article le plus récent pas encore montré.
    # Aucune rubrique n'est mise en avant (demande de Nahil, 21/12).
    restants = [a for a in illustres if a["slug"] not in pris]
    trois = [next(a for a in restants if a.get("categorie") == c)
             for c, _ in RUBRIQUES if any(a.get("categorie") == c for a in restants)]

    def meta(a):
        return (f'<div class="meta"><b class="r--{e(a.get("categorie") or "societe")}">{e(NOM_RUBRIQUE.get(a.get("categorie"), "Société"))}</b>'
                f'<span class="pt"></span><span class="fmt">{e(_minutes(a))}</span>{sources(a)}</div>')

    # Le même repère sur toutes les cartes (Nahil, 23/12) : l'afficher sur la une
    # seule laissait croire que les autres brèves n'avaient pas leurs sources.
    def sources(a):
        n = a.get("nb_sources")
        return f'<span class="verif">{n} sources</span>' if n else ""

    def lien(a):
        return f'/articles/{e(a["slug"])}.html'

    jour = f"{JOURS[maintenant.weekday()]} {maintenant.day} {MOIS[maintenant.month - 1]}"
    pq = _pourquoi(une["slug"])
    # Sources dans l'ordre de l'article : pas de classement de fiabilité affiché
    # (Nahil, 21/12 : classer, c'est déjà prendre parti).
    srcs = "".join(f'<li>{e(s["nom"])}</li>' for s in pq["sources_ordre"])
    verif = pq["lignes"].get("Fact-check", "")
    nb = une.get("nb_sources") or len(pq["sources_ordre"])
    barres = "".join(f"<li><del>{e(m)}</del></li>" for m in MOTS_BARRES)

    pile_html = "".join(
        f'<a class="carte moy" href="{lien(a)}"><div class="img"><img src="{_image(a["slug"])}" alt="" loading="lazy"></div>'
        f'<div>{meta(a)}<h3 class="titre">{e(a["titre"])}</h3></div></a>' for a in pile)
    fil_html = "".join(
        f'<a href="{lien(a)}"><time>{(_date_article(a["date"]) or maintenant):%d/%m}</time>'
        f'<span class="rub r--{e(a.get("categorie") or "societe")}">{e(NOM_RUBRIQUE.get(a.get("categorie"), "Société"))}</span>'
        f'<span class="t">{e(a["titre"])}</span><span class="fl">→</span></a>' for a in fil)
    trois_html = "".join(
        f'<a class="carte" href="{lien(a)}"><div class="img"><img src="{_image(a["slug"])}" alt="" loading="lazy"></div>'
        f'<div class="txt">{meta(a)}<h3 class="titre">{e(a["titre"])}</h3></div></a>' for a in trois)
    nav = "".join(f'<a href="/categories/{c}.html">{n}</a>' for c, n in RUBRIQUES)
    # Le lien mène là où se trouve ce que le fil montre : la page « Articles »
    # exclut les brèves, elle ne contenait donc aucun titre du fil.
    fil_lien = ("/breves.html", "Toutes les brèves") if all(
        a.get("format") == "breve" for a in fil) else ("/archive.html", "Tous les articles")

    v = dict(
        date_entete=e(jour.capitalize() + f" {maintenant.year}"),
        jour=e(jour), total=len(articles), nav=nav,
        une_lien=lien(une), une_img=_image(une["slug"]), une_meta=meta(une),
        une_titre=e(une["titre"]), une_resume=e(_resume(une)),
        pile=pile_html, fil=fil_html, fil_url=fil_lien[0], fil_nom=fil_lien[1],
        trois=trois_html,
        pq_titre=e(une["titre"]), pq_lien=lien(une), srcs=srcs, nb=nb, barres=barres,
        verif=e(verif), lettre=e(_lien_lettre()),
        annee=maintenant.year,
    )
    v["lettre_html"] = LETTRE.format(**v)
    return v


def construire(maintenant: datetime | None = None) -> str:
    """Page de test complète (en-tête et pied propres)."""
    return TEMPLATE.format(**valeurs(maintenant))


def accueil(newsletter_html: str, maintenant: datetime | None = None) -> tuple[str, str]:
    """Pour l'accueil du site (21/12) : la feuille et le <main>, sans en-tête ni
    pied (posés par unifier_pages.py), avec le vrai formulaire de la lettre."""
    v = valeurs(maintenant)
    # Le vrai formulaire hors du <main> : la remise à zéro de la feuille
    # (main.page *) écraserait ses propres marges.
    v["lettre_html"] = ""
    corps = MAIN.format(**v) + '\n<section class="lettre-site" id="lettre">' + newsletter_html + "</section>"
    return _style_accueil(), corps


def _style_accueil() -> str:
    """La feuille de la page de test, sans ce qui viserait la barre et le pied
    communs (posés par unifier_pages.py) : rien de global hors du <main>."""
    hors = ("@font-face", "header{", ".barre{", ".barre ", ".marque", "nav.rubriques", "footer{")
    lignes = []
    for l in STYLE.format().splitlines():
        if l.startswith(hors):
            continue
        if l.startswith("*{box-sizing"):
            l = "main.page *{box-sizing:border-box;margin:0;padding:0}"
        elif l.startswith("html{"):
            l = "body.premium{background:var(--fond)!important}main.page{color:var(--ink);font-size:16px;line-height:1.55}"
        elif l.startswith("a{color:inherit"):
            l = ("main.page a{color:inherit;text-decoration:none}"
                 "main.page img{display:block;width:100%;height:100%;object-fit:cover}")
        lignes.append(l)
    return (_sous_main("\n".join(lignes))
            + "\n.lettre-site{max-width:1680px;margin:112px auto 0;padding:0 clamp(24px,4vw,64px)}")


def _sous_main(css: str) -> str:
    """Préfixe chaque sélecteur par « main.page ». Sur le site, style.css et
    v4.css posent des règles globales (h2, p, a…) ; préfixer TOUT décale la
    spécificité d'un cran uniforme : l'ordre interne de la feuille est
    conservé, et elle l'emporte sur les règles globales sans rien viser hors
    du <main> (21/12 : un seul « main.page * » écrasait marges et boutons)."""
    def pref(m):
        sels = m.group(2)
        if sels.strip().startswith((":root", "main.page", "body.premium", ":where(")):
            return m.group(0)
        tete = sels[: len(sels) - len(sels.lstrip())]
        out = ",".join(("main" if x.strip().startswith(".page") else "main.page ") + x.strip() for x in sels.split(","))
        return m.group(1) + tete + out + "{"
    return re.sub(r"(^|[{}])([^{}@]+)\{", pref, css, flags=re.M)


HEAD = """<!DOCTYPE html>
<html lang="fr"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Les Faits — test du nouveau design</title>
<meta name="robots" content="noindex, nofollow">
<meta http-equiv="Content-Security-Policy" content="default-src 'self'; script-src 'none'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; base-uri 'self'; form-action 'none'">
<link rel="icon" href="/favicon.svg" type="image/svg+xml">
"""

STYLE = """
@font-face{{font-family:"Schibsted";src:url(/src/fonts/schibsted.woff2) format("woff2");font-weight:400 900;font-display:swap}}
:root{{--fond:#fbfbfa;--ink:#111214;--mute:#6e7076;--ligne:#0000000f;--carte:#fff;--blue-ink:#4A66A0;--rayon:28px;--doux:cubic-bezier(.22,1,.36,1)}}
*{{box-sizing:border-box;margin:0;padding:0}}
html{{background:var(--fond);color:var(--ink);font:400 16px/1.55 ui-sans-serif,-apple-system,BlinkMacSystemFont,"SF Pro Text","Segoe UI Variable Text","Segoe UI",system-ui,sans-serif;letter-spacing:0;-webkit-font-smoothing:antialiased}}
a{{color:inherit;text-decoration:none}}img{{display:block;width:100%;height:100%;object-fit:cover}}
.titre{{font-family:ui-sans-serif,-apple-system,"SF Pro Display","Segoe UI Variable Display","Segoe UI",system-ui,sans-serif;font-weight:600;letter-spacing:-.012em}}
.petit{{font-size:12.5px;color:var(--mute)}}.bleu{{color:var(--blue-ink)}}
.page{{max-width:1680px;margin:0 auto;padding:0 clamp(24px,4vw,64px)}}
header{{position:sticky;top:0;z-index:5;background:#fbfbfacc;backdrop-filter:saturate(1.6) blur(18px);-webkit-backdrop-filter:saturate(1.6) blur(18px)}}
.barre{{display:grid;grid-template-columns:1fr auto 1fr;align-items:center;height:84px}}
.marque{{justify-self:center;display:inline-flex;align-items:baseline;font-family:"Schibsted",ui-sans-serif,"Segoe UI",sans-serif;font-weight:800;font-size:clamp(30px,2.8vw,38px);letter-spacing:-.05em;color:var(--ink)}}.marque b{{font-weight:800}}.marque::after{{content:"";width:.3em;height:.3em;border-radius:50%;background:#2F54FF;margin-left:.06em}}
.barre .date{{font-size:13px;color:var(--mute)}}.barre .droite{{justify-self:end;display:flex;gap:8px}}
.pilule{{display:inline-flex;align-items:center;gap:8px;height:36px;padding:0 15px;border-radius:99px;background:#fff;box-shadow:0 0 0 1px var(--ligne),0 1px 2px #0000000a;font-size:13.5px;font-weight:500;transition:transform .2s var(--doux)}}.pilule:hover{{transform:translateY(-1px)}}
.pilule.noire{{background:var(--ink);color:#fff;box-shadow:none}}
nav.rubriques{{display:flex;justify-content:center;gap:4px;padding:0 0 14px;overflow-x:auto;scrollbar-width:none}}
nav.rubriques a{{padding:7px 13px;border-radius:99px;font-size:13.5px;color:var(--mute);white-space:nowrap;transition:background .25s,color .25s}}nav.rubriques a:hover,nav.rubriques a[aria-current]{{background:#fff;color:var(--ink);box-shadow:0 0 0 1px var(--ligne)}}
.ouverture{{display:grid;justify-items:center;text-align:center;padding:44px 0 52px}}.kicker{{flex-wrap:wrap;justify-content:center;display:flex;align-items:center;gap:14px;margin-bottom:28px;font-size:12.5px;font-weight:500;letter-spacing:.08em;text-transform:uppercase;color:var(--blue-ink);font-variant-numeric:tabular-nums}}.kicker .sep{{width:28px;height:1px;background:currentColor;opacity:.5}}
.ouverture h1{{font-size:clamp(34px,5.2vw,64px);line-height:1.1;max-width:14em}}
.ouverture p{{margin-top:16px;color:var(--mute);font-size:17px;max-width:34em}}
.ouverture .actions{{display:flex;gap:8px;margin-top:26px;flex-wrap:wrap;justify-content:center}}
.une{{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:40px;align-items:stretch}}.une .grande{{grid-column:1/-1;display:grid;grid-template-columns:minmax(0,1.5fr) minmax(0,1fr);align-items:center}}
.carte{{background:var(--carte);border-radius:var(--rayon);box-shadow:0 0 0 1px var(--ligne),0 1px 2px #00000008,0 24px 48px -36px #00000026;overflow:hidden;transition:transform .2s var(--doux),box-shadow .2s var(--doux)}}
.carte:hover{{transform:translateY(-3px);box-shadow:0 0 0 1px var(--ligne),0 30px 60px -34px #00000038}}
.grande .img{{aspect-ratio:16/10;overflow:hidden;width:100%;height:100%;min-width:0}}.grande .txt{{padding:clamp(28px,4vw,64px)}}.grande h2{{font-size:clamp(28px,3vw,46px);line-height:1.16;margin:14px 0 14px}}.grande p{{color:var(--mute);max-width:40em}}
.meta{{display:flex;gap:10px;flex-wrap:wrap;align-items:center;font-size:12.5px;color:var(--mute)}}.meta b{{font-weight:600;color:var(--blue-ink)}}.meta .pt{{width:3px;height:3px;border-radius:50%;background:#c4c5c9}}
.verif{{display:inline-flex;align-items:center;gap:6px;font-size:12px;font-weight:500;color:#2f6b45;background:#eaf6ee;padding:4px 9px;border-radius:99px}}.verif:before{{content:"";width:6px;height:6px;border-radius:50%;background:#3aa363}}
.pile{{display:contents}}
.moy{{display:grid;grid-template-columns:42% minmax(0,1fr);align-items:center}}.moy .img{{aspect-ratio:4/3;overflow:hidden;width:100%;height:100%;min-width:0}}@media(max-width:860px){{.moy .img{{height:auto}}}}.moy>div:last-child{{padding:28px 32px}}.moy h3{{font-size:clamp(20px,1.6vw,26px);line-height:1.25;margin-top:12px}}
.bloc{{margin-top:112px}}.bloc-tete{{display:flex;justify-content:space-between;align-items:baseline;margin-bottom:28px}}.bloc-tete h2{{font-size:clamp(24px,2.6vw,32px)}}
.fil{{border-radius:var(--rayon);background:#fff;box-shadow:0 0 0 1px var(--ligne);padding:8px 32px}}
.fil a{{display:grid;grid-template-columns:62px 110px 1fr auto;gap:20px;align-items:center;padding:21px 0;border-bottom:1px solid var(--ligne);transition:padding .2s var(--doux)}}.fil a:last-child{{border:0}}.fil a:hover{{padding-inline-start:6px}}
.fil time{{font-variant-numeric:tabular-nums;font-size:13px;color:var(--mute)}}.fil .rub{{font-size:12.5px;font-weight:600;color:var(--blue-ink)}}.fil .t{{font-weight:500}}.fil .fl{{color:#b5b6ba}}
.trois{{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:36px}}.trois .img{{aspect-ratio:4/3;overflow:hidden}}.trois .txt{{padding:24px 26px 28px}}.trois h3{{font-size:20px;line-height:1.28;margin-top:8px}}
.pourquoi{{display:grid;grid-template-columns:1fr 1.4fr;gap:48px;align-items:center;border-radius:36px;background:linear-gradient(160deg,#fff,#f3f5fb);box-shadow:0 0 0 1px var(--ligne);padding:48px}}
.pourquoi h2{{font-size:clamp(26px,3vw,40px);line-height:1.12}}.pourquoi .intro p{{margin-top:14px;color:var(--mute)}}.pourquoi .intro a{{color:var(--blue-ink)}}
.regles{{display:grid;gap:14px}}.regle{{display:grid;grid-template-columns:72px 1fr;gap:20px;align-items:start;background:#fff;border-radius:22px;box-shadow:0 0 0 1px var(--ligne);padding:22px 26px}}
.regle .num{{font-size:40px;font-weight:700;line-height:1;letter-spacing:-.03em;color:var(--blue-ink);font-variant-numeric:tabular-nums}}.regle h3{{font-size:17px;font-weight:600;margin:4px 0 6px}}.regle p{{color:#34363b;font-size:15px}}
.liste{{list-style:none;display:flex;flex-wrap:wrap;gap:6px;margin-top:10px}}.liste li{{font-size:13.5px;padding:5px 11px;border-radius:99px;background:#f2f3f6}}
.barres{{list-style:none;display:flex;flex-wrap:wrap;gap:6px 14px;margin-top:10px}}.barres del{{font-size:15px;color:#8a1f1f;text-decoration-thickness:2px;text-decoration-color:#c0392b}}
.lettre{{display:grid;justify-items:center;text-align:center;padding:90px 0 70px}}.lettre h2{{font-size:clamp(28px,3.6vw,46px);max-width:14em;line-height:1.12}}.lettre p{{color:var(--mute);margin-top:12px}}.lettre .pilule{{margin-top:26px}}
footer{{border-top:1px solid var(--ligne);padding:28px 0 40px}}footer .page{{display:flex;justify-content:space-between;gap:20px;flex-wrap:wrap;font-size:13px;color:var(--mute)}}footer nav{{display:flex;gap:18px;flex-wrap:wrap}}
@media(max-width:860px){{.une,.pourquoi,.une .grande{{grid-template-columns:1fr}}.moy{{grid-template-columns:1fr}}.moy>div:last-child{{padding:20px 22px 24px}}.pourquoi{{padding:28px;gap:24px}}.trois{{grid-template-columns:1fr}}.fil a{{grid-template-columns:52px 1fr;gap:4px 12px}}.fil .t{{grid-column:1/-1}}.fil .fl{{display:none}}.barre .date,.barre .droite .pilule:not(.noire){{display:none}}.barre{{grid-template-columns:auto 1fr}}.marque{{justify-self:start}}nav.rubriques{{justify-content:flex-start}}}}
@media(max-width:640px){{.page{{padding:0 20px}}.ouverture{{padding:20px 0 36px}}.kicker{{flex-direction:column;gap:2px;margin-bottom:14px}}.kicker .sep{{display:none}}.ouverture h1{{text-wrap:balance}}.ouverture p{{margin-top:12px;text-wrap:pretty}}.ouverture .actions{{margin-top:20px}}.pilule{{height:44px;padding:0 18px;font-size:15px}}.une{{gap:12px}}.grande .img{{height:auto}}.grande .txt{{padding:18px 20px 22px}}.grande h2{{font-size:25px;line-height:1.2;margin:10px 0}}.moy{{grid-template-columns:108px minmax(0,1fr);align-items:stretch;border-radius:20px}}.trois .carte{{display:grid;grid-template-columns:108px minmax(0,1fr);border-radius:20px}}.trois{{gap:12px}}.moy .img{{position:relative;aspect-ratio:auto;height:auto;min-height:112px}}.trois .img{{position:relative;aspect-ratio:auto;min-height:112px}}.moy .img img{{position:absolute;inset:0}}.trois .img img{{position:absolute;inset:0}}.moy>div:last-child{{padding:14px 16px 16px;align-self:center}}.trois .txt{{padding:14px 16px 16px;align-self:center}}.moy h3{{font-size:16px;line-height:1.3;margin-top:4px}}.trois h3{{font-size:16px;line-height:1.3;margin-top:4px}}.meta{{gap:4px 8px;font-size:13px}}:is(.moy,.trois) .meta :is(.pt,.fmt){{display:none}}.verif{{font-size:13px}}.bloc{{margin-top:56px}}.bloc-tete{{margin-bottom:16px}}.bloc-tete .petit{{font-size:14px;padding:12px 0;margin:-12px 0}}.fil{{padding:4px 20px;border-radius:24px}}.fil a{{padding:16px 0}}.fil .rub{{font-size:13px}}.pourquoi{{padding:12px;gap:12px;border-radius:32px}}.pourquoi .intro{{padding:16px 12px 8px}}.regles{{gap:12px}}.regle{{grid-template-columns:auto minmax(0,1fr);gap:10px 12px;align-items:center;padding:18px;border-radius:20px}}.regle>div{{display:contents}}.regle .num{{font-size:30px}}.regle h3{{margin:0}}.regle p{{grid-column:1/-1}}.regle ul{{grid-column:1/-1;margin-top:0}}}}
@media(prefers-reduced-motion:reduce){{*{{animation:none!important;transition:none!important}}}}
"""

HEADER = """<header><div class="page">
 <div class="barre"><span class="date">{date_entete}</span><a class="marque" href="/" aria-label="Les Faits, accueil"><b>les</b>faits</a><div class="droite"><a class="pilule" href="/recherche.html">Rechercher</a><a class="pilule noire" href="#lettre">La lettre</a></div></div>
 <nav class="rubriques" aria-label="Rubriques"><a href="/" aria-current="page">À la une</a>{nav}<a href="/breves.html">Brèves</a></nav>
</div></header>

"""

MAIN = """<main class="page">
 <section class="ouverture">
  <div class="kicker"><span>Édition du {jour}</span><span class="sep"></span><span>{total} articles sourcés</span></div>
  <h1 class="titre">Les faits, sans notre avis.</h1>
  <p>On enlève les mots qui orientent. Chaque article donne ses sources, que vous pouvez ouvrir. Vous vous faites votre opinion.</p>
  <div class="actions"><a class="pilule noire" href="#une">Lire la une</a><a class="pilule" href="#pourquoi">Ce qu’on enlève</a></div>
 </section>

 <section class="une" id="une" aria-label="À la une">
  <a class="carte grande" href="{une_lien}"><div class="img"><img src="{une_img}" alt="" fetchpriority="high"></div>
   <div class="txt">{une_meta}
   <h2 class="titre">{une_titre}</h2><p>{une_resume}</p></div></a>
  <div class="pile">{pile}</div>
 </section>

 <section class="bloc" aria-labelledby="fil-t">
  <div class="bloc-tete"><h2 class="titre" id="fil-t">Le fil</h2><a class="petit bleu" href="{fil_url}">{fil_nom} →</a></div>
  <div class="fil">{fil}</div>
 </section>

 <section class="bloc" aria-labelledby="rub-t">
  <div class="bloc-tete"><h2 class="titre" id="rub-t">Dans chaque rubrique</h2></div>
  <div class="trois">{trois}</div>
 </section>

 <section class="bloc pourquoi" id="pourquoi" aria-labelledby="pq-t">
  <div class="intro"><p class="petit bleu">En bas de chaque article</p><h2 class="titre" id="pq-t">Pourquoi cet article a été publié.</h2><p>Avant d’être publié, chaque texte passe les mêmes contrôles. Exemple réel, l’article de une : <a href="{pq_lien}">{pq_titre}</a>.</p></div>
  <div class="regles">
   <div class="regle"><span class="num">{nb}</span><div><h3>sources distinctes</h3><p>Toutes citées et ouvrables en bas de l’article :</p><ul class="liste">{srcs}</ul></div></div>
   <div class="regle"><span class="num">0</span><div><h3>mot qui oriente</h3><p>Ces mots et tournures sont retirés de chaque texte :</p><ul class="barres">{barres}</ul></div></div>
   <div class="regle"><span class="num">✓</span><div><h3>Vérifié contre les sources</h3><p>{verif} Chaque chiffre et chaque date doivent figurer dans une source.</p></div></div>
  </div>
 </section>

{lettre_html}
</main>"""

LETTRE = """ <section class="lettre" id="lettre">
  <h2 class="titre">Le résumé du jour dans votre boîte mail.</h2><p>Le matin vers 7 h, le soir vers 18 h, ou les deux.</p>
  <a class="pilule noire" href="{lettre}" rel="noopener">S’inscrire</a>
 </section>"""

FOOTER = """<footer><div class="page"><span>© {annee} Les Faits · journal d’actualité</span><nav><a href="/a-propos.html">À propos</a><a href="/methode.html">Méthode</a><a href="/corrections.html">Corrections</a><a href="/contact.html">Contact</a><a href="/confidentialite.html">Confidentialité</a></nav></div></footer>
</body></html>
"""

TEMPLATE = HEAD + "<style>" + STYLE + "</style></head>\n<body>\n" + HEADER + MAIN + "\n" + FOOTER


def main() -> int:
    page = construire()
    if "--check" in sys.argv:
        print(f"OK — {len(page)} octets, rien écrit")
        return 0
    SORTIE.parent.mkdir(parents=True, exist_ok=True)
    SORTIE.write_text(page, encoding="utf-8")
    print(f"Écrit : {SORTIE.relative_to(ROOT)} ({len(page)} octets)")
    return 0




if __name__ == "__main__":
    raise SystemExit(main())
