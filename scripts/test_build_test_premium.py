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
assert not re.search(r'(?:src|href)="https?://', page), "aucune ressource tierce"
for chemin in re.findall(r'(?:src|href)="/([^"#?]+)', page):
    assert (ROOT / chemin).exists(), f"lien interne cassé : /{chemin}"
assert "plus fiable" not in page, "aucun classement de fiabilité affiché (21/12)"

# Chaque onglet montre son jour, et une brève plus ancienne n'y entre que sous sa date.
par_slug = {a["slug"]: pages.jour_de(a) for a in publies}
panneaux = re.split(r'<div class="pan p\d">', b.valeurs()["panneaux"])[1:]
assert 1 <= len(panneaux) <= b.JOURS_MONTRES
for p in panneaux:
    jour = pages.date.fromisoformat(re.search(r"#j-([\d-]+)", p)[1])
    vus = re.findall(r'href="/articles/([^"]+)\.html"', p)
    assert len(vus) == len(set(vus)) == b.LIGNES + 1, vus
    debut = p.split('class="veille"')[0]
    assert all(par_slug[s] == jour for s in re.findall(r'href="/articles/([^"]+)\.html"', debut))
    for bloc in p.split('class="veille">')[1:]:
        assert {pages._nom_jour(par_slug[s]) for s in re.findall(r'href="/articles/([^"]+)\.html"', bloc)} == {bloc.split("<")[0]}

# Une édition qui commence avec une seule brève est complétée, sans la vieillir ni la rajeunir.
un = [{"slug": f"s{i}", "titre": f"T{i}", "categorie": "tech", "nb_sources": 3, "date": f"{d} décembre 2026"} for i, d in enumerate((27, 26, 26, 25))]
p = b._panneau(0, pages.jour_de(un[0]), un[:1], un)
assert p.index("Juste avant") < p.index("Samedi 26 décembre") < p.index("T1") < p.index("Vendredi 25 décembre") < p.index("T3")
assert p.count("Samedi 26 décembre") == 1 and "3 sources" in p

# « Des mots en moins » (page Méthode) : ce que le pipeline retire vraiment.
barres = re.findall(r"<del>([^<]+)</del>", (ROOT / "methode.html").read_text(encoding="utf-8"))
regles = (ROOT / "scripts/pipeline.py").read_text(encoding="utf-8").replace("’", "'").lower()
assert len(barres) >= 8
for m in barres:
    assert m.replace("’", "'").lower() in regles, f"mot barré absent des règles du pipeline : {m}"
print("OK test_build_test_premium")
