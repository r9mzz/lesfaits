"""Page de test du design premium : vraies données, rien d'inventé, noindex."""
import json, re, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import build_test_premium as b

page = b.construire()
n = len([a for a in json.loads((ROOT / "data/articles.json").read_text(encoding="utf-8")) if a.get("slug") and a.get("titre")])
assert 'name="robots" content="noindex' in page
assert f"{n} articles sourcés" in page, "le compteur doit venir de articles.json"
# « 203 articles » est l'exemple de la maquette… et le vrai compte du 24/12.
for faux in (*(["203 articles"] if n != 203 else []), "Maison-Blanche", "Washington Post", "Maquette", "votre@adresse"):
    assert faux not in page, f"texte d'exemple de la maquette resté : {faux}"
assert "<script" not in page, "aucun script"
assert not re.search(r'(?:src|href)="https?://(?!e6ad0381\.sibforms\.com)', page), "aucune ressource tierce hors lettre"
for chemin in re.findall(r'(?:src|href)="/([^"#]+)"', page):
    assert (ROOT / chemin).exists(), f"lien interne cassé : /{chemin}"
assert 'class="niv"' not in page and "plus fiable" not in page, "aucun classement de fiabilité affiché (21/12)"
assert "<del>" in page, "les mots barrés doivent être affichés"
for m in b.MOTS_BARRES:
    assert re.search(re.escape(m.replace("’", "'")).replace("'", "['’]"), (ROOT / "scripts/pipeline.py").read_text(encoding="utf-8"), re.I), f"mot barré absent des règles du pipeline : {m}"
print("OK test_build_test_premium")
