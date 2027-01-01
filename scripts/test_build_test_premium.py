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
assert [u.split("/")[2] for u in re.findall(r'href="(https?://[^"]+)', page)] == ["www.lindependant.fr"], "un seul lien sortant : le titre de presse cité"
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
phrase, = re.findall(r"<blockquote>(.*?)</blockquote>", b.REGLES)
texte = lambda x: re.sub(r"<[^>]+>", "", x).replace("\u00a0", " ").strip("« »").strip()
# Le titre de presse : cité avec son média, sa date et son lien ; ce qu'on y barre, nos titres l'évitent aussi.
assert re.search(r'href="https://www\.lindependant\.fr/2026/12/10/[^"]+"[^>]*>Titre de L’Indépendant, 10.décembre 2026', b.REGLES) and len(texte(phrase).split()) < 20
barre, = re.findall(r"<del>(.*?)</del>", phrase)
assert pl._TITRE_SENSATIONNALISTE_RE.search(barre) and not pl._TITRE_SENSATIONNALISTE_RE.search(texte(phrase.split("</del>")[1]))
assert not [a["titre"] for a in publies if a.get("format") == "breve" and pl._TITRE_SENSATIONNALISTE_RE.search(a["titre"])]
assert not pl._TITRE_SENSATIONNALISTE_RE.search("Un traité interdit les armes de destruction massive")
# Trois lignes jumelles, presque de la même longueur (« c'est pas aligné »).
trois = re.findall(r"<dd>(.*?)</dd>", b.REGLES)
assert len(trois) == 3 and max(map(len, trois)) - min(map(len, trois)) <= 6, [len(x) for x in trois]
sources = trois[1].split(":")[1].strip()
cites = collections.Counter(m for a in publies if a.get("format") == "breve" for m in b.medias(a["slug"]))
nommes = sources.rstrip("…").split(", ")
assert len(nommes) == 3 and all(cites[m] >= 10 for m in nommes), {m: cites[m] for m in nommes}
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
# 01/01 : le trait rouge se trace avec un script ; sans lui, ou en mouvement réduit, l'avis est barré.
assert ".regles del{margin-right:3px;background:#FBE4E1;color:#B3261E;text-decoration:line-through" in b.STYLE
assert "attend" not in b.REGLES and "prefers-reduced-motion" in b.TRAIT and "prefers-reduced-motion" in b.STYLE
print("OK test_build_test_premium")
