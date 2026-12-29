"""Accueil du site : les faits du jour (27/12, maquette validée par Nahil).

Tout vient de data/articles.json et des pages d'articles : la dernière brève en grand,
le sommaire du jour avec le nom des médias, les deux jours d'avant, puis les six
rubriques. Aucun texte d'exemple, aucune rubrique mise en avant.

`pipeline.build_accueil_premium` appelle `accueil()`. Lancé seul, le script écrit la
même page dans test/h4t8wq2n/ (noindex, liée de nulle part), pour l'essayer.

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

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import unifier_pages as pages  # noqa: E402

SORTIE = ROOT / "test" / "h4t8wq2n" / "index.html"
JOURS_MONTRES = 3
SUITE = 6  # brèves en photo sous le sommaire
LIGNES = 5  # titres au sommaire, sous la brève en grand

e = html.escape


def _date_article(s: str) -> datetime:
    j = pages.jour_de({"date": s or ""})
    h = re.search(r", (\d{1,2})h(\d{2})?", s or "")
    return datetime(j.year, j.month, j.day, int(h[1]) if h else 0, int(h[2] or 0) if h else 0) if j else datetime.min


def _photo(a: dict) -> bool:
    return (ROOT / "assets" / "images" / f"{a['slug']}.webp").exists()


def medias(slug: str) -> list[str]:
    """Les médias cités dans la page de l'article, dans l'ordre, une fois chacun."""
    p = ROOT / "articles" / f"{slug}.html"
    h = p.read_text(encoding="utf-8") if p.exists() else ""
    noms = (html.unescape(re.sub(r"<[^>]+>", "", c)).strip()
            for c in re.findall(r'<li id="source-\d+"[^>]*>\s*<cite>(.*?)</cite>', h, re.S))
    return list(dict.fromkeys(n for n in noms if n))


def _sous(a: dict, n: int) -> str:
    """« Société · Le Monde, AP News » : la rubrique dans sa couleur, puis qui le dit."""
    c = a.get("categorie") or "societe"
    noms = medias(a["slug"])[:n]
    qui = ", ".join(noms) or (f"{a['nb_sources']} sources" if a.get("nb_sources") else "")
    return f'<b class="r--{e(c)}">{e(pages._NOMS_RUB.get(c, "Société"))}</b>' + (f" · {e(qui)}" if qui else "")


def _ligne(a: dict) -> str:
    return (f'<a class="li" href="/articles/{e(a["slug"])}.html"><span class="t">{e(pages.soude(a["titre"]))}</span>'
            f'<span class="s">{_sous(a, 2)}</span></a>')


def _vignette(a: dict, sous: str) -> str:
    s = e(a["slug"])
    return (f'<a class="vi" href="/articles/{s}.html"><img src="/assets/images/{s}-480.webp" srcset="/assets/images/{s}-480.webp 480w, /assets/images/{s}.webp 1200w" '
            f'sizes="(max-width:640px) 92vw, 390px" alt="" loading="lazy"><span class="t">{e(pages.soude(a["titre"]))}</span><span class="s">{sous}</span></a>')


def _sujets(articles: list, deja: set) -> str:
    """Les six rubriques, même place et même forme : une photo et deux titres, avec leur date."""
    o = ""
    for c, nom in pages._NOMS_RUB.items():
        l = [a for a in articles if a.get("categorie") == c and a["slug"] not in deja and a.get("format") == "breve" and _photo(a)][:3]
        quand = lambda a: f'{pages._nom_jour(pages.jour_de(a)).split(" ", 1)[1]} · {e(", ".join(medias(a["slug"])[:2]))}'
        o += (f'<section class="su"><h3><a class="r--{c}" href="/categories/{c}.html">{nom}</a></h3>'
              + (_vignette(l[0], quand(l[0])) if l else "")
              + "".join(f'<a class="li" href="/articles/{e(a["slug"])}.html"><span class="t">{e(pages.soude(a["titre"]))}</span><span class="s">{quand(a)}</span></a>' for a in l[1:]) + "</section>")
    return o


def _panneau(k: int, jour, du_jour: list, tous: list) -> str:
    une = next((a for a in du_jour if _photo(a)), du_jour[0])
    reste = [a for a in du_jour if a is not une]
    lignes = "".join(map(_ligne, reste[:LIGNES]))
    # Une édition qui commence n'a qu'une ou deux brèves : on complète avec la veille,
    # sous sa date, pour ne jamais faire passer une ancienne pour une nouvelle.
    manque = 3 - len(reste)
    avant = [a for a in tous if pages.jour_de(a) and pages.jour_de(a) < jour][:manque] if manque > 0 else []
    vu = None
    for a in avant:
        j = pages.jour_de(a)
        if j != vu:
            lignes += f'<h3 class="veille">{pages._nom_jour(j)}</h3>'
            vu = j
        lignes += _ligne(a)
    vus = {a["slug"] for a in [une] + reste[:LIGNES] + avant}
    apres = [a for a in tous if a["slug"] not in vus and pages.jour_de(a) and pages.jour_de(a) <= jour and _photo(a)][:SUITE]
    grille, vu = "", None
    for a in apres:
        j = pages.jour_de(a)
        if j != vu:
            grille += ("</div>" if vu else "") + f'<h2 class="titre">{"Les autres brèves du jour" if j == jour else pages._nom_jour(j)}</h2><div class="gr">'
            vu = j
        grille += _vignette(a, _sous(a, 2))
    grille += "</div>" if vu else ""
    s = e(une["slug"])
    charge = 'fetchpriority="high"' if k == 0 else 'loading="lazy"'
    return (f'<div class="pan p{k}"><a class="une" href="/articles/{s}.html"><span class="ph">'
            f'<img class="halo" src="/assets/images/{s}-480.webp" alt="" loading="lazy">'
            f'<img {charge} src="/assets/images/{s}.webp" alt=""></span>'
            f'<h2 class="titre">{e(pages.soude(une["titre"]))}</h2><p class="ch">{e(pages._chapeau(une))}</p><span class="s">{_sous(une, 3)}</span></a>'
            f'<div class="som"><h2 class="tete-som">{"Au sommaire" if reste else "Juste avant"}</h2>{lignes}'
            f'<a class="li tout" href="/breves.html#j-{jour.isoformat()}">'
            f'{"Voir les " + str(len(du_jour)) + " brèves du jour" if len(du_jour) > 1 else "Voir toutes les brèves"} →</a></div><div class="suite">{grille}</div></div>')


def valeurs() -> dict:
    articles = json.loads((ROOT / "data" / "articles.json").read_text(encoding="utf-8"))
    articles = [a for a in articles if a.get("slug") and a.get("titre")]
    articles.sort(key=lambda a: _date_article(a.get("date", "")), reverse=True)
    par_jour = {}
    for a in articles:
        j = pages.jour_de(a)
        if j:
            par_jour.setdefault(j, []).append(a)
    jours = list(par_jour)[:JOURS_MONTRES]
    return dict(
        choix="".join(f'<input type="radio" name="jour" id="j{k}"{" checked" if k == 0 else ""}>' for k in range(len(jours))),
        dates="".join(f'<span class="d{k}">{pages._nom_jour(j)}</span>' for k, j in enumerate(jours)),
        onglets="".join(f'<label for="j{k}" data-j="{j.isoformat()}">{pages._JOURS[j.weekday()]}</label>' for k, j in enumerate(jours)),
        panneaux="".join(_panneau(k, j, par_jour[j], articles) for k, j in enumerate(jours)),
        tuiles=_sujets(articles, set(re.findall(r'articles/([^"]+)\.html', _panneau(0, jours[0], par_jour[jours[0]], articles)))),
    )


# « Aujourd'hui » et « Hier » dépendent du moment où l'on lit, pas de celui où la page
# est fabriquée : sans script, les onglets portent le nom du jour.
ONGLETS = ('<script>(function(){var a=new Date(),j=function(n){var d=new Date(a.getFullYear(),a.getMonth(),a.getDate()-n);'
           'return d.getFullYear()+"-"+("0"+(d.getMonth()+1)).slice(-2)+"-"+("0"+d.getDate()).slice(-2)},h=j(0),v=j(1);'
           'document.querySelectorAll(".seg label").forEach(function(l){if(l.dataset.j===h)l.textContent="Aujourd’hui";if(l.dataset.j===v)l.textContent="Hier"})})()</script>')


def accueil(newsletter_html: str) -> tuple[str, str]:
    """La feuille et le corps. La barre et le pied sont posés par unifier_pages.py."""
    corps = MAIN.format(**valeurs()) + ONGLETS + '\n<section class="lettre-site" id="lettre">' + newsletter_html + "</section>"
    return STYLE, corps


STYLE = """
main.page{max-width:var(--large);margin:0 auto;padding:0 28px}
main.page *{box-sizing:border-box}
.page a{color:inherit;text-decoration:none}
.page :is(h1,h2,h3,p){margin:0}
.page .titre{font-weight:600;letter-spacing:-.035em;text-wrap:balance}
.edition{position:relative}
.edition>input{position:absolute;top:0;opacity:0;pointer-events:none}
.tete{display:flex;align-items:flex-end;justify-content:space-between;gap:24px;margin:26px 0 32px}
.jour{font-size:15.5px;color:var(--gris)}
.tete h1{margin-top:6px;font-size:46px;line-height:1.1}
.seg{display:flex;padding:4px;border-radius:16px;background:#F2F2F3}
.seg label{display:grid;place-items:center;min-height:44px;padding:0 20px;border-radius:12px;font-size:15px;font-weight:500;color:var(--gris);white-space:nowrap;cursor:pointer}
.pan{display:none;grid-template-columns:minmax(0,1fr) 372px;gap:72px}
.jour span{display:none}
#j0:checked~.p0,#j1:checked~.p1,#j2:checked~.p2{display:grid}
#j0:checked~.tete .d0,#j1:checked~.tete .d1,#j2:checked~.tete .d2{display:block}
#j0:checked~.tete [for=j0],#j1:checked~.tete [for=j1],#j2:checked~.tete [for=j2]{background:#fff;color:var(--v4-ink);box-shadow:0 1px 3px #0000001f}
#j0:focus-visible~.tete [for=j0],#j1:focus-visible~.tete [for=j1],#j2:focus-visible~.tete [for=j2]{outline:2px solid var(--v4-ink)}
.page .une{display:block;padding:0}
.ph{position:relative;display:block}
.ph img{position:relative;display:block;width:100%;height:430px;object-fit:cover;border-radius:20px}
.ph .halo{position:absolute;inset:8% 4% auto;width:92%;height:97%;filter:blur(30px) saturate(1.2);opacity:.3}
.une h2{margin-top:26px;font-size:27px;line-height:1.2}
.s{display:block;margin-top:5px;font-size:14px;line-height:1.4;color:var(--gris)}
.s b{font-weight:500;color:var(--r)}
.une .s{margin-top:9px;font-size:15px}
.ch{margin-top:10px!important;max-width:640px;font-size:17px;line-height:1.5;color:#3B3C41;text-wrap:pretty}
.suite{grid-column:1/-1}
.suite h2,.sujets>h2{margin:0 0 20px!important;font-size:24px}
.suite h2~h2{margin-top:52px!important}
.gr{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:40px 28px}
.vi{display:block}
.vi img{display:block;width:100%;aspect-ratio:3/2;object-fit:cover;border-radius:16px;background:#F2F2F3}
.vi .t{display:block;margin-top:14px;font-size:18px;font-weight:600;line-height:1.28;letter-spacing:-.025em;text-wrap:pretty}
.su h3{margin-bottom:14px!important;font-size:17px;font-weight:600;letter-spacing:-.02em}
.su h3 a{color:var(--r)}
.su .vi{padding-bottom:18px}
.su .li:last-child{padding-bottom:0}
.som .tete-som,.som .veille{padding-bottom:14px;font-size:15.5px;font-weight:600;letter-spacing:-.02em}
.som .veille{padding-top:22px;border-top:1px solid #EDEDED}
.li{display:block;padding:14px 0 15px;border-top:1px solid #EDEDED}
.li .t{display:block;font-size:16.5px;font-weight:500;line-height:1.3;letter-spacing:-.02em;text-wrap:pretty}
.page .tout{font-size:16px;font-weight:500}
.sujets{margin-top:72px}
.sujets h2{margin-bottom:18px;font-size:22px}
.savoir{display:grid;grid-template-columns:repeat(3,1fr);gap:24px;margin-top:56px;padding-top:26px;border-top:1px solid #EDEDED;font-size:15.5px}
.savoir a{display:block;min-height:44px}
.savoir b{display:block;font-weight:600}
.savoir span{display:block;margin-top:3px;font-size:14.5px;color:var(--gris)}
@media(hover:hover){.li:hover .t,.une:hover h2{color:#55575D}}
@media(hover:none){.une:active,.li:active,.savoir a:active{opacity:.6}}
@media(max-width:1000px){.pan{grid-template-columns:minmax(0,1fr);gap:30px}}
@media(max-width:640px){
main.page{padding:0 20px}
.tete{display:block;margin:4px 0 18px}
.jour{font-size:14.5px}
.tete h1{margin:4px 0 18px;font-size:min(28px,7.3vw);white-space:nowrap}
.seg label{flex:1;padding:0 6px;font-size:14.5px}
.pan{gap:26px}
.ch{margin-top:8px!important;font-size:16.5px}
.suite{margin-top:18px}
.suite h2,.sujets>h2{margin-bottom:14px!important;font-size:21px}
.gr{grid-template-columns:minmax(0,1fr);gap:30px}
.sujets .gr{gap:44px}
.vi .t{margin-top:12px}
.ph img{height:min(62vw,320px);border-radius:18px}
.une h2{margin-top:16px;font-size:20.5px;line-height:1.22}
.une .s{margin-top:6px;font-size:14px}
.som .tete-som{padding-bottom:12px}
.li{padding:13px 0 14px}
.li .t{font-size:16px}
.sujets{margin-top:44px}
.sujets h2{margin-bottom:14px;font-size:19px}
.savoir{grid-template-columns:1fr;gap:0;margin-top:36px;padding-top:0;border:0}
.savoir a{padding:15px 0;border-top:1px solid #EDEDED}
}
"""

MAIN = """<main class="page">
 <section class="edition" aria-label="Les faits du jour">{choix}
  <div class="tete"><div><p class="jour">{dates}</p><h1 class="titre">Les faits, sans notre avis.</h1></div><div class="seg">{onglets}</div></div>
  {panneaux}
 </section>
 <section class="sujets" aria-labelledby="sujets-t"><h2 class="titre" id="sujets-t">Par sujet</h2><div class="gr">{tuiles}</div></section>
 <section class="savoir" aria-label="Le journal"><a href="/methode.html"><b>Notre méthode</b><span>Chaque chiffre comparé à sa source</span></a><a href="/corrections.html"><b>Corrections</b><span>Publiées et datées</span></a><a href="/#newsletter"><b>Newsletter</b><span>Le matin, le soir, ou les deux</span></a></section>
</main>"""


def construire() -> str:
    """La page d'essai : le même corps, sans formulaire ni script."""
    return ('<!DOCTYPE html>\n<html lang="fr"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>Les Faits — essai de l’accueil</title><meta name="robots" content="noindex, nofollow">'
            '<link rel="stylesheet" href="/src/style.css"><link rel="stylesheet" href="/src/v4.css">'
            f'<style>{STYLE}</style></head>\n<body class="a3 premium">\n{MAIN.format(**valeurs())}\n</body></html>\n')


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
