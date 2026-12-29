"""Format des brèves (23/12, Nahil : « un format plus moderne, comme c'est court »).

La mise en page change, jamais le texte : unifier_pages.breve() repasse à chaque
rebuild sur des brèves déjà publiées, donc il doit être stable et ne rien perdre."""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import build_test_premium as b
import unifier_pages as u

PAGE = """<body class="pg3">
<main>
<div class="art">
<a class="art__back" href="index.html">← Retour</a>
<h1 class="art__title">Titre</h1>
<div class="art__meta"><span class="art__format">Brève</span></div>
<!-- Image source: Pexels / X | Type: pexels -->
<figure class="article__hero" data-img-credit="Pexels / X"><img src="a.jpg"/></figure>
<p class="art__resume">Le chapeau.</p>
<h2 class="art__h2" data-section="faits">Les faits</h2><p>Un fait<sup class="cite-ref"><a href="#source-1">1</a><a href="#source-2">2</a></sup>. Suite.</p><p>Autre fait.</p>
<p class="art__correction">Corrigé le 23 décembre.</p>
<div class="art__share">Partager</div>
<section aria-label="Sources" class="sources"><ol><li id="source-1"><cite>Ligue &amp; Cie</cite></li><li id="source-2"><cite>AFP</cite></li></ol></section>
<div class="art__pourquoi"><h3>Pourquoi cet article a été publié</h3></div>
<div class="art__related"><div>EN BREF</div><div><a>vieux</a></div></div>
<p class="art__badge">Généré par IA</p>
</div>
</main>"""


def mots(t):
    """Le texte lu, hors bloc « À suivre » qui, lui, change exprès."""
    t = u._remplacer_div(t, '<div class="art__related">', "")
    t = re.sub(r"<!--.*?-->|<[^>]+>", " ", t)
    return sorted(re.findall(r"\w+", t))


une_fois = u.breve(PAGE, "inconnue")
assert u.breve(une_fois, "inconnue") == une_fois, "repasser sur une page la change"
assert mots(une_fois) == mots(PAGE), "du texte a été perdu ou ajouté"
assert 'data-source="Ligue &amp; Cie +1"' in une_fois, "le renvoi ne nomme plus sa source"
assert "Un fait.<sup" in une_fois
# le texte entier dans une colonne, la photo et les sources dans l'autre (28/12)
col = une_fois[une_fois.index('<div class="br-col">'):une_fois.index('</div><!--/br--><section')] if '</div><!--/br--><section' in une_fois else une_fois.split('<div class="br-col">')[1].split('class="sources"')[0]
assert all(x in col for x in ("<h1", "Le chapeau.", "Autre fait.", "Corrigé le", "Partager")) and "<figure" not in col
assert une_fois.index("<figure") < une_fois.index("<h1") < une_fois.index('class="sources"')
faits = re.search(r'<div class="br-faits">(.*?)</div><!--/br-->', une_fois, re.S).group(1)
assert "Autre fait." in faits and "Corrigé" not in faits
assert une_fois.count("<div") == une_fois.count("</div>")
# Les faits passent avant la note de correction : 74 brèves sur 124 en portent une.
assert une_fois.index("Autre fait.") < une_fois.index("Corrigé le") < une_fois.index('class="art__share"')
# Un article long garde sa mise en page.
long_ = PAGE.replace('class="art__format"', 'class="autre"')
assert u.breve(long_, "x") == long_

# Commun à toutes les pages de lecture : couleur, « Pourquoi » plié mais entier, stable.
lu = u.article(une_fois.replace('class="art__meta">', 'class="art__meta"><span class="art__cat cat--tech">Tech</span>'), "x")
assert u.article(lu, "x") == lu and 'class="pg3 breve r--tech"' in lu
pli = re.search(r'<details class="art__pli"><summary>(.*?)</details>', lu, re.S)[1]
assert "Pourquoi cet article a été publié" in pli and mots(lu) == sorted(mots(une_fois) + ["Tech"])

# Rien ne se coupe au mauvais endroit, et aucun script de la page n'est touché.
assert u.soude("« un mot » 7 000 morts, en 2026 200 fois") == "«\u00a0un mot\u00a0» 7\u00a0000 morts, en 2026\u00a0200 fois"
piege = u.article(PAGE.replace("Suite.", 'Suite « nette ».<script>var a="« x »"</script>'), "x")
assert "«\u00a0nette\u00a0»" in piege and 'var a="« x »"' in piege

# Sur les vraies brèves publiées : même texte, et toujours stable.
publiees = [a for a in json.loads((ROOT / "data/articles.json").read_text(encoding="utf-8"))
            if a.get("format") == "breve"]
for a in publiees:
    t = (ROOT / f"articles/{a['slug']}.html").read_text(encoding="utf-8")
    n = u.breve(t, a["slug"])
    assert 'class="br-texte"' in n and n.split("br-rail")[1].count('class="f-c ') >= 3, a["slug"]
    assert mots(n) == mots(t) and u.breve(n, a["slug"]) == n, a["slug"]
    assert f'href="/articles/{a["slug"]}.html"' not in n.split("br-rail")[1].split("art__badge")[0]

# Accueil : chaque titre dit qui le rapporte, ou à défaut combien de sources.
v = b.valeurs()
titres = re.findall(r'<span class="s"><b [^>]*>[^<]+</b>( · [^<]+)?</span>', v["panneaux"])
assert len(titres) == v["panneaux"].count('href="/articles/') and all(titres)
assert "nb_sources" in u.JS
print(f"OK test_format_breve ({len(publiees)} brèves)")
