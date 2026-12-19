"""Page de test du design premium : vraies données, rien d'inventé, noindex."""
import json, re, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import build_test_premium as b

page = b.construire()
n = len([a for a in json.loads((ROOT / "data/articles.json").read_text(encoding="utf-8")) if a.get("slug") and a.get("titre")])
assert 'name="robots" content="noindex' in page
assert f"{n} articles vérifiés" in page, "le compteur doit venir de articles.json"
for faux in ("203 articles", "Maison-Blanche", "Washington Post", "Maquette", "votre@adresse"):
    assert faux not in page, f"texte d'exemple de la maquette resté : {faux}"
assert "<script" not in page, "aucun script"
assert not re.search(r'(?:src|href)="https?://(?!e6ad0381\.sibforms\.com)', page), "aucune ressource tierce hors lettre"
for chemin in re.findall(r'(?:src|href)="/([^"#]+)"', page):
    assert (ROOT / chemin).exists(), f"lien interne cassé : /{chemin}"
assert "source primaire" in page, "les niveaux de fiabilité doivent venir de qualite_source"
print("OK test_build_test_premium")
