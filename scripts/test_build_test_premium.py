"""Accueil (27/12) : vraies données, rien d'inventé, page d'essai en noindex."""
import json, re, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import build_test_premium as b
import unifier_pages as pages

page = b.construire()
publies = [a for a in json.loads((ROOT / "data/articles.json").read_text(encoding="utf-8")) if a.get("slug") and a.get("titre")]
assert 'name="robots" content="noindex' in page
for faux in ("Maison-Blanche", "Washington Post", "Maquette", "votre@adresse"):
    assert faux not in page, f"texte d'exemple de la maquette resté : {faux}"
assert "<script" not in page, "la page d'essai n'a aucun script : les jours s'ouvrent sans lui"
assert not re.search(r'src="https?://|<link[^>]*https?://', page), "aucune ressource tierce"
assert [u.split("/")[2] for u in re.findall(r'href="(https?://[^"]+)', page)] == ["www.lematin.ch"], "un seul lien sortant : le titre de presse cité"
for chemin in re.findall(r'(?:src|href)="/([^"#?]+)', page):
    assert (ROOT / chemin).exists(), f"lien interne cassé : /{chemin}"
assert "plus fiable" not in page, "aucun classement de fiabilité affiché (21/12)"

# Chaque onglet montre son jour, et une brève plus ancienne n'y entre que sous sa date.
par_slug = {a["slug"]: pages.jour_de(a) for a in publies}
v = b.valeurs()
panneaux = re.split(r'<div class="pan p\d">', v["panneaux"])[1:]
suites = re.split(r'(?=<div class="suite p\d">)', v["suites"])[1:]
assert len(suites) == len(panneaux)
assert 1 <= len(panneaux) <= b.JOURS_MONTRES
for p, suite in zip(panneaux, suites):
    p += suite
    jour = pages.date.fromisoformat(re.search(r"#j-([\d-]+)", p)[1])
    vus = re.findall(r'href="/articles/([^"]+)\.html"', p)
    # la grande photo, le sommaire, puis des brèves en photo : jamais deux fois la même
    assert len(vus) == len(set(vus)) and p.count('class="vi"') == b.SUITE, vus
    assert 1 + 3 + b.SUITE <= len(vus) <= 1 + b.LIGNES + b.SUITE, vus
    p = p.removesuffix(suite)
    for bloc in suite.split('<h2 class="titre">')[1:]:
        jours = {par_slug[s] for s in re.findall(r'href="/articles/([^"]+)\.html"', bloc)}
        assert bloc.count('class="vi"') % 3 == 0, "un trou blanc dans la grille"
        assert len(jours) == 1 and bloc.split("<")[0] == ("Les autres brèves du jour" if jours == {jour} else pages._nom_jour(*jours))
    debut = p.split('class="veille"')[0]
    assert all(par_slug[s] == jour for s in re.findall(r'href="/articles/([^"]+)\.html"', debut))
    for bloc in p.split('class="veille">')[1:]:
        assert {pages._nom_jour(par_slug[s]) for s in re.findall(r'href="/articles/([^"]+)\.html"', bloc)} == {bloc.split("<")[0]}

# Ni icône ni carton (28/12 : « ça fait trop IA avec les logos »).
assert "<svg" not in b.MAIN + "".join(panneaux) + "".join(suites) + b.REGLES

# 01/01, Nahil : « il faut qu'on comprenne notre plus-value direct », et « troisième page, c'est trop ».
# L'encadré passe entre la une et les photos ; chaque ligne y est vraie.
assert b.MAIN.index("{panneaux}") < b.MAIN.index("{regles}") < b.MAIN.index("{suites}") < b.MAIN.index("</section>")
assert 'class="promesse"' in b.MAIN and "sujets" not in b.MAIN, "« Par sujet » rallonge l'accueil d'un tiers"
assert "overflow-x:auto" in b.STYLE, "sur téléphone les six photos se glissent, elles ne s'empilent pas"
import collections
import pipeline as pl
gauche, droite = re.findall(r"<blockquote>(.*?)</blockquote>", b.REGLES)
texte = lambda x: re.sub(r"<[^>]+>", "", x).replace("\u00a0", " ").strip("« »").strip()
# Le titre de presse : cité avec son média, sa date et son lien, un seul mot barré, que nos titres évitent aussi.
assert re.search(r'href="https://www\.lematin\.ch/[^"]+"[^>]*>Le Matin, 29 décembre 2026', b.REGLES) and len(texte(gauche).split()) < 20
mot, = re.findall(r"<del>(\w+)</del>", gauche)
assert pl._TITRE_SENSATIONNALISTE_RE.search(mot) and not pl._TITRE_SENSATIONNALISTE_RE.search(texte(droite))
assert not [a["titre"] for a in publies if a.get("format") == "breve" and pl._TITRE_SENSATIONNALISTE_RE.search(a["titre"])]
assert not pl._TITRE_SENSATIONNALISTE_RE.search("Un traité interdit les armes de destruction massive")
# Le nôtre : mot pour mot le titre de la brève liée.
droit = lambda x: x.replace("’", "'")
assert droit(texte(droite)) == droit(next(a["titre"] for a in publies if a["slug"] == b.BREVE_MONTREE)) and f"/articles/{b.BREVE_MONTREE}.html" in b.REGLES
# Deux listes jumelles, même nombre de lignes (« c'est pas aligné »).
sources, refus = (re.findall(r"<li>(.*?)</li>", x) for x in re.findall(r"<ul>(.*?)</ul>", b.REGLES))
assert len(sources) == len(refus) == 3
cites = collections.Counter(m for a in publies if a.get("format") == "breve" for m in b.medias(a["slug"]))
nommes = sources[0].rstrip("…").split(", ")
assert len(nommes) == 4 and all(cites[m] >= 10 for m in nommes), {m: cites[m] for m in nommes}
for site in ("x.com", "facebook.com", "tiktok.com", "amazon.fr", "fnac.com"):
    assert not pl._est_source_citables(f"https://www.{site}/a"), f"source refusée en vitrine mais admise : {site}"

# Une édition qui commence avec une seule brève est complétée, sans la vieillir ni la rajeunir.
un = [{"slug": f"s{i}", "titre": f"T{i}", "categorie": "tech", "nb_sources": 3, "date": f"{d} décembre 2026"} for i, d in enumerate((27, 26, 26, 25))]
p = b._panneau(0, pages.jour_de(un[0]), un[:1], un)[0]
assert p.index("Juste avant") < p.index("Samedi 26 décembre") < p.index("T1") < p.index("Vendredi 25 décembre") < p.index("T3")
assert p.count("Samedi 26 décembre") == 1 and "3 sources" in p

# « Des mots en moins » (page Méthode) : ce que le pipeline retire vraiment.
barres = re.findall(r"<del>([^<]+)</del>", (ROOT / "methode.html").read_text(encoding="utf-8"))
regles = (ROOT / "scripts/pipeline.py").read_text(encoding="utf-8").replace("’", "'").lower()
assert len(barres) >= 8
for m in barres:
    assert m.replace("’", "'").lower() in regles, f"mot barré absent des règles du pipeline : {m}"
print("OK test_build_test_premium")
