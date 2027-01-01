"""Accueil du site : les faits du jour (27/12, maquette validée par Nahil).

Tout vient de data/articles.json et des pages d'articles : la dernière brève en grand,
le sommaire du jour avec le nom des médias, notre méthode, puis six brèves en photo.
Aucune rubrique mise en avant.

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
            f'sizes="(max-width:640px) 92vw, {pages.TAILLE_CARTE}" alt="" loading="lazy"><span class="t">{e(pages.soude(a["titre"]))}</span><span class="s">{sous}</span></a>')


def _panneau(k: int, jour, du_jour: list, tous: list) -> tuple[str, str]:
    """La une et son sommaire, puis les brèves en photo : notre méthode passe entre les deux."""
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
    # Par trois, pour ne jamais laisser de trou dans la grille (01/01) : les brèves du jour qui
    # restent sont derrière « Voir les N brèves du jour ».
    par_jour = {}
    for a in tous:
        if a["slug"] not in vus and pages.jour_de(a) and pages.jour_de(a) <= jour and _photo(a):
            par_jour.setdefault(pages.jour_de(a), []).append(a)
    grille, place = "", SUITE
    for j, du_j in par_jour.items():
        n = min(len(du_j), place) // 3 * 3
        if n:
            grille += (f'<h2 class="titre">{"Les autres brèves du jour" if j == jour else pages._nom_jour(j)}</h2><div class="gr">'
                       + "".join(_vignette(a, _sous(a, 2)) for a in du_j[:n]) + "</div>")
            place -= n
    s = e(une["slug"])
    charge = 'fetchpriority="high"' if k == 0 else 'loading="lazy"'
    return (f'<div class="pan p{k}"><a class="une" href="/articles/{s}.html"><span class="ph">'
            f'<img class="halo" src="/assets/images/{s}-480.webp" alt="" loading="lazy">'
            f'<img {charge} src="/assets/images/{s}.webp" alt=""></span>'
            f'<h2 class="titre">{e(pages.soude(une["titre"]))}</h2><p class="ch">{e(pages._chapeau(une))}</p><span class="s">{_sous(une, 3)}</span></a>'
            f'<div class="som"><h2 class="tete-som">{"Au sommaire" if reste else "Juste avant"}</h2>{lignes}'
            f'<a class="li tout" href="/breves.html#j-{jour.isoformat()}">'
            f'{"Voir les " + str(len(du_jour)) + " brèves du jour" if len(du_jour) > 1 else "Voir toutes les brèves"} →</a></div></div>', f'<div class="suite p{k}">{grille}</div>')


# Notre méthode, montrée sur un vrai titre (01/01, Nahil : « le choc pour les Français, par rapport à
# les prix augmentent », « mets la source de la phrase »). Une seule phrase : on barre l'avis, il reste
# l'info. Deux cadres et un mot barré (« massive ») : « pas le meilleur exemple et trop gros ».
# Le titre est cité mot pour mot, avec son média, sa date et son lien ; un test vérifie chaque ligne.
REGLES = """<section class="regles" aria-labelledby="regles-t">
<h2 class="titre" id="regles-t">Comment on écrit une info</h2>
<blockquote>« <del>Mauvaise nouvelle pour des millions de Français :</del> le prix du gaz va augmenter de <mark>3,9 %</mark>… »</blockquote>
<p class="rg-i">On barre l’avis, on garde le fait. <a href="https://www.lindependant.fr/2026/12/10/mauvaise-nouvelle-pour-des-millions-de-francais-le-prix-du-gaz-va-augmenter-de-39-au-1er-janvier-2027-13695638.php" target="_blank" rel="noopener nofollow">Titre de L’Indépendant, 10 décembre 2026 ↗</a></p>
<dl><div><dt>Qui écrit</dt><dd>Une IA, sans publicité ni actionnaire</dd></div><div><dt>Nos sources</dt><dd>Deux au moins : Le Monde, La Croix, RFI…</dd></div><div><dt>Ce qu’on refuse</dt><dd>Les réseaux sociaux, les sites de vente</dd></div></dl>
<a class="rg-m" href="/methode.html">Lire notre méthode →</a></section>"""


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
    pans = [_panneau(k, j, par_jour[j], articles) for k, j in enumerate(jours)]
    return dict(
        choix="".join(f'<input type="radio" name="jour" id="j{k}"{" checked" if k == 0 else ""}>' for k in range(len(jours))),
        dates="".join(f'<span class="d{k}">{pages._nom_jour(j)}</span>' for k, j in enumerate(jours)),
        onglets="".join(f'<label for="j{k}" data-j="{j.isoformat()}">{pages._JOURS[j.weekday()]}</label>' for k, j in enumerate(jours)),
        n=len(jours),
        regles=REGLES,
        panneaux="".join(p[0] for p in pans),
        suites="".join(p[1] for p in pans),
    )


# « Aujourd'hui » et « Hier » dépendent du moment où l'on lit, pas de celui où la page
# est fabriquée : sans script, les onglets portent le nom du jour.
ONGLETS = ('<script>(function(){var a=new Date(),j=function(n){var d=new Date(a.getFullYear(),a.getMonth(),a.getDate()-n);'
           'return d.getFullYear()+"-"+("0"+(d.getMonth()+1)).slice(-2)+"-"+("0"+d.getDate()).slice(-2)},h=j(0),v=j(1);'
           'document.querySelectorAll(".seg label").forEach(function(l){if(l.dataset.j===h)l.textContent="Aujourd’hui";if(l.dataset.j===v)l.textContent="Hier"})})()</script>')

# Le trait rouge de « Comment on écrit une info » se trace quand l'encadré arrive à l'écran (01/01, Sablio).
TRAIT = ('<script>(function(){var r=document.querySelector(".regles"),d=r&&r.querySelector("del");'
         'if(!d||!window.IntersectionObserver||matchMedia("(prefers-reduced-motion:reduce)").matches)return;'
         'var s=document.createElement("span");while(d.firstChild)s.appendChild(d.firstChild);d.appendChild(s);r.classList.add("trait","attend");'
         'new IntersectionObserver(function(e,o){if(!e[0].isIntersecting)return;o.disconnect();r.classList.remove("attend")},'
         '{threshold:.6,rootMargin:"0px 0px -18% 0px"}).observe(r.querySelector("blockquote"))})()</script>')


def accueil(newsletter_html: str) -> tuple[str, str]:
    """La feuille et le corps. La barre et le pied sont posés par unifier_pages.py."""
    corps = MAIN.format(**valeurs()) + ONGLETS + TRAIT + '\n<section class="lettre-site" id="lettre">' + newsletter_html + "</section>"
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
.seg{position:relative;flex:none;display:grid;grid-template-columns:repeat(var(--n),minmax(0,1fr));padding:4px;border-radius:16px;background:#F2F2F3}
.seg::before{content:"";position:absolute;inset:4px auto 4px 4px;width:calc((100% - 8px)/var(--n));border-radius:12px;background:#fff;box-shadow:0 1px 3px #0000001f;transition:translate .28s var(--vif)}
#j1:checked~.tete .seg::before{translate:100%}
#j2:checked~.tete .seg::before{translate:200%}
.seg label{position:relative;display:grid;place-items:center;min-height:44px;padding:0 16px;transition:color .12s;border-radius:12px;font-size:15px;font-weight:500;color:var(--gris);white-space:nowrap;cursor:pointer}
.pan{display:none;grid-template-columns:minmax(0,1fr) 372px;gap:72px}
.jour span{display:none}
#j0:checked~.pan.p0,#j1:checked~.pan.p1,#j2:checked~.pan.p2{display:grid}
#j0:checked~.suite.p0,#j1:checked~.suite.p1,#j2:checked~.suite.p2{display:block}
#j0:checked~.tete .d0,#j1:checked~.tete .d1,#j2:checked~.tete .d2{display:block}
#j0:checked~.tete [for=j0],#j1:checked~.tete [for=j1],#j2:checked~.tete [for=j2]{color:var(--v4-ink)}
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
.suite{display:none;margin-top:64px}
.suite h2{margin:0 0 20px!important;font-size:24px}
.suite h2~h2{margin-top:52px!important}
.gr{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:40px 28px}
.vi{display:block}
.vi img{display:block;width:100%;aspect-ratio:3/2;object-fit:cover;border-radius:16px;background:#F2F2F3}
.vi .t{display:block;margin-top:14px;font-size:18px;font-weight:600;line-height:1.28;letter-spacing:-.025em;text-wrap:pretty}
.som .tete-som,.som .veille{padding-bottom:14px;font-size:15.5px;font-weight:600;letter-spacing:-.02em}
.som .veille{padding-top:22px;border-top:1px solid #EDEDED}
.li{display:block;padding:14px 0 15px;border-top:1px solid #EDEDED}
.li .t{display:block;font-size:16.5px;font-weight:500;line-height:1.3;letter-spacing:-.02em;text-wrap:pretty}
.page .tout{font-size:16px;font-weight:500}
.promesse{margin-top:8px!important;font-size:17.5px;line-height:1.45;color:#3B3C41}
/* Notre méthode (01/01, Nahil : « il faut qu'on comprenne notre plus-value direct ») */
.regles{position:relative;margin-top:56px;padding:26px 32px 24px;border-radius:24px;background:#F4F4F5}
.regles h2{font-size:19px;line-height:1.3}
.regles blockquote{margin:14px 0 0;font-size:20px;font-weight:600;line-height:1.6;letter-spacing:-.022em;text-wrap:pretty}
.regles :is(del,mark){padding:2px 7px;border-radius:7px;-webkit-box-decoration-break:clone;box-decoration-break:clone}
.regles del{margin-right:3px;background:#FBE4E1;color:#B3261E;text-decoration:line-through;text-decoration-thickness:2px}
.regles mark{background:#DDF1E5;color:#14593A}
.rg-i{font-size:15px;color:#3B3C41}
.page .regles a{display:inline-flex;align-items:center;min-height:44px;font-size:15px;color:var(--gris)}
.page .rg-i a{margin-left:6px;text-decoration:none}
.regles dl{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:20px;margin:10px 0 0}
.regles dt{font-size:15px;font-weight:600;letter-spacing:-.015em}
.regles dd{margin:3px 0 0;font-size:15px;line-height:1.45;color:#3B3C41}
.page .regles .rg-m{position:absolute;top:17px;right:32px;font-weight:500;color:var(--v4-ink)}
@media(hover:hover){.li:hover .t,.une:hover h2{color:#55575D}}
@media(hover:none){.li:active,.regles a:active{opacity:.6}}
/* Mouvements vus avec Sablio (01/01). Le trait rouge se trace quand l'encadré arrive, puis le chiffre
   se surligne ; une seule fois. Sans script, à l'impression, en contraste forcé ou en mouvement réduit,
   le mot est barré tout de suite. Les photos se lèvent sous la souris et s'enfoncent sous le doigt. */
@media screen and (forced-colors:none){
.regles.trait del{text-decoration:none}
.regles.trait del span{background:linear-gradient(currentColor,currentColor) 0 56%/100% 2px no-repeat}
.regles.trait mark{background:linear-gradient(#DDF1E5,#DDF1E5) 0 0/100% 100% no-repeat}
.regles.attend del span{background-size:0 2px}
.regles.attend mark{background-size:0 100%}
.regles.trait:not(.attend) del span{transition:background-size .42s cubic-bezier(.5,0,.2,1) .15s}
.regles.trait:not(.attend) mark{transition:background-size .2s var(--vif) .5s}
}
.vi img,.ph img:not(.halo){transition:transform .2s var(--vif),box-shadow .2s}
.halo{transition:opacity .2s}
@media(hover:hover){
.vi:hover img{transform:translateY(-4px);box-shadow:0 20px 28px -22px #0E0F1280}
.une:hover .ph img:not(.halo){transform:translateY(-4px)}
.une:hover .halo{opacity:.48}
}
.vi:active img,.une:active .ph img:not(.halo){transform:scale(.985)}
@media(prefers-reduced-motion:reduce){.seg::before{transition:none}.vi img,.ph img:not(.halo){transform:none!important}}
@media(max-width:1000px){.seg label{padding:0 8px}.pan{grid-template-columns:minmax(0,1fr)}.pan{gap:30px}}
@media(max-width:640px){
main.page{padding:0 20px}
.tete{display:block;margin:4px 0 18px}
.jour{font-size:14.5px}
.tete h1{margin:4px 0 0;font-size:min(28px,7.3vw);white-space:nowrap}
.promesse{margin:6px 0 18px!important;font-size:16px}
.seg label{padding:0 2px;font-size:14.5px}
.pan{gap:26px}
.ch{margin-top:8px!important;font-size:16.5px}
.suite{margin-top:40px}
.suite h2{margin-bottom:14px!important;font-size:21px}
.suite h2~h2{margin-top:36px!important}
/* six photos l'une sous l'autre faisaient quatre écrans : elles se font glisser du doigt */
.gr{display:flex;gap:14px;margin:0 -20px;padding:0 20px;overflow-x:auto;scroll-snap-type:x mandatory;scroll-padding:20px;scrollbar-width:none}
.gr::-webkit-scrollbar{display:none}
.vi{flex:0 0 78%;scroll-snap-align:start}
.vi:only-child{flex-basis:100%}
/* l'encadré arrive dès le deuxième écran, avant le sommaire */
.edition{display:flex;flex-direction:column}
#j0:checked~.pan.p0,#j1:checked~.pan.p1,#j2:checked~.pan.p2{display:contents}
.regles{order:1}
.som{order:2;margin-top:34px}
.suite{order:3}
.regles{margin:28px -8px 0;padding:18px 18px 8px;border-radius:22px}
.regles h2{font-size:18px}
.regles blockquote{margin-top:8px;font-size:17px;line-height:1.62}
.rg-i{margin-top:8px!important}
.page .rg-i a{margin:-6px 0 0}
.regles dl{grid-template-columns:minmax(0,1fr);gap:12px;margin-top:4px}
.regles dd{margin-top:1px}
.page .regles .rg-m{position:static;margin-top:4px}
.vi .t{margin-top:12px}
.ph img{height:min(62vw,320px);border-radius:18px}
.une h2{margin-top:16px;font-size:20.5px;line-height:1.22}
.une .s{margin-top:6px;font-size:14px}
.som .tete-som{padding-bottom:12px}
.li{padding:13px 0 14px}
.li .t{font-size:16px}
}
"""

MAIN = """<main class="page">
 <section class="edition" aria-label="Les faits du jour">{choix}
  <div class="tete"><div><p class="jour">{dates}</p><h1 class="titre">Les faits, sans notre avis.</h1><p class="promesse">Chaque info est comparée dans plusieurs médias, puis écrite sans opinion.</p></div><div class="seg" style="--n:{n}">{onglets}</div></div>
  {panneaux}
  {regles}
  {suites}
 </section>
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
