"""Affichage sur téléphone (22/12, Nahil : « pas trop adaptée téléphone »).

Verrouille ce qui avait dérivé sans que personne ne le voie : menu illisible,
cartes sur deux colonnes étroites, feuille de style en cache, pages qui
suivaient encore le mode sombre."""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import build_test_premium as b
import unifier_pages as u

css = (ROOT / "src/v4.css").read_text(encoding="utf-8")
tel = css.split("14. TÉLÉPHONE", 1)[1]

# Le menu héritait de « nav a{opacity:.6} » (style.css) : gris sous 3:1.
assert ".pg3-nav a{opacity:1}" in tel
# Listes et rubriques : une seule colonne, vignette + titre.
assert re.search(r"@media\(max-width:640px\)", tel)
for regle in (".k-grid{grid-template-columns:minmax(0,1fr)!important",
              ".k-c:not(.k-g){display:grid;grid-template-columns:108px minmax(0,1fr)",
              "a.card3:not(:first-child){display:grid;grid-template-columns:108px minmax(0,1fr)"):
    assert regle in tel, f"règle téléphone perdue : {regle}"
# La barre se replie quand on descend, jamais sous le doigt du clavier.
assert ".pg3-bar.replie:not(:focus-within)" in tel
assert 'classList.toggle("replie"' in u.JS and 'setAttribute("aria-current","page")' in u.JS

# Accueil : même règle, avec ses propres sélecteurs (préfixés par main.page).
accueil = b._style_accueil()
assert "@media(max-width:640px)" in accueil
assert "main.page .regle>div{display:contents}" in accueil, "les blocs « 0 mot qui oriente » reperdent la moitié de l'écran"

# Demande de Nahil (22/12) : pas de carré bleu quand on touche un élément.
assert re.search(r"html,a,button[^{]*\{-webkit-tap-highlight-color:transparent\}", tel)
# Recherche : l'accueil n'a pas la classe .pg3, la règle ne doit pas en dépendre.
assert re.search(r"^ \.pg3-ov input\.pg3-q\{[^}]*font:400 17px", tel, re.M), "le champ de recherche redevient géant sur l'accueil"
assert 'id="pg3q"' in u.BARRE and "recents()" in u.JS

# Crédit photo lisible sous l'image : obligation des licences libres, et le lecteur
# doit savoir qu'une photo de banque d'images n'est pas une photo de l'événement.
assert "Photo d’illustration : \" attr(data-img-credit)" in css

# Une couleur par rubrique (Nahil, 23/12), toutes de même force et lisibles : une
# teinte plus vive mettrait sa rubrique en avant.
def _lum(h):
    v = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    v = [x / 12.92 if x <= .04045 else ((x + .055) / 1.055) ** 2.4 for x in v]
    return .2126 * v[0] + .7152 * v[1] + .0722 * v[2]


teintes = dict(re.findall(r"^\.r--(\w+),[^{]*\{--r:(#[0-9A-F]{6})\}", css, re.M))
assert set(teintes) == {"societe", "science", "economie", "tech", "sante", "environnement"}
assert len(set(teintes.values())) == 6
contrastes = [1.05 / (_lum(h) + .05) for h in teintes.values()]
assert min(contrastes) >= 4.5 and max(contrastes) - min(contrastes) < 1, contrastes
assert 'class="r--\'+a.categorie+\'"' in u.JS

# Une feuille modifiée sans changer ?v= reste en cache chez le lecteur.
assert int(re.search(r"v4\.css\?v=(\d+)", u.V4).group(1)) >= 11

# Le site est clair partout : aucune page ne suit le mode sombre du téléphone.
sombres = [p.name for p in ROOT.glob("*.html")
           if re.search(r"matchMedia\(\s*['\"]\(prefers-color-scheme:\s*dark", p.read_text(encoding="utf-8"))]
assert not sombres, f"pages qui suivent encore le mode sombre : {sombres}"
print("OK test_affichage_telephone")
