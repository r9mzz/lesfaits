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


def regles(selecteur, feuille=css):
    """Toutes les déclarations d'un sélecteur, mises bout à bout."""
    return ";".join(re.findall(r"(?:^|[},])\s*" + re.escape(selecteur) + r"(?:,[^{}]*)?\{([^}]*)\}", feuille, re.M))


# Les menus sont des <nav> : ils héritent de « nav a{opacity:.6} » (style.css), sous 3:1.
for menu in (".pg3-nav a", ".pg3-me a", ".pg3-res a"):
    assert re.search(r"opacity:1", regles(menu)), f"{menu} redevient gris pâle"
# Une seule colonne de grandes cartes sur téléphone (27/12 : « petites images, grand texte »).
telephone = "".join(re.findall(r"@media\(max-width:640px\)\{(.*?)\n\}", tel, re.S))
assert re.search(r"\.f-grid\{[^}]*grid-template-columns:(?:minmax\(0,1fr\)|1fr|none)", telephone)
# Rien de cliquable sous 44 px dans la barre, les filtres et les onglets.
assert "min-height:44px" in regles(".f-filtres :is(a,button)") and "min-height:44px" in regles(".seg label", b.STYLE)
# Sur téléphone, la page de lecture garde un retour ; il ne quitte jamais le site.
assert 'id="pg3a"' in u.BARRE and "document.referrer" in u.JS
assert 'setAttribute("aria-current","page")' in u.JS

# Accueil : même règle, avec ses propres sélecteurs (préfixés par main.page).
assert "@media(max-width:640px)" in b.STYLE and ".pan{grid-template-columns:minmax(0,1fr)" in b.STYLE

# Demande de Nahil (22/12) : pas de carré bleu quand on touche un élément.
assert re.search(r"html,a,button[^{]*\{-webkit-tap-highlight-color:transparent\}", tel)
# Recherche : l'accueil n'a pas la classe .pg3, la règle ne doit pas en dépendre. 16 px sur
# téléphone, sinon l'iPhone zoome dans la page dès qu'on touche le champ.
assert re.search(r"^\.pg3-sr input\.pg3-q\{[^}]*font:400 15px", css, re.M) and re.search(r"^ \.pg3-sr input\.pg3-q\{font-size:16px", css, re.M), "le champ de recherche redevient géant sur l'accueil"
assert 'id="pg3q"' in u.BARRE
# 01/01, Nahil : « plus récents, moi j'aime pas du tout » ; les six photos, « dégueulasse » ; plus d'écran plein.
assert "récents" not in u.JS and "recents" not in u.JS and "pg3-ov" not in u.BARRE + u.JS + css
assert "<img" not in u.BARRE.split("<script>")[0], "pas de photo dans le menu"
assert 'class="pg3-im"' in u.JS, "la recherche montre la photo (01/01 : « c'est mieux si on a l'image »)"
# Toucher à côté ferme le menu sans ouvrir la brève qui est dessous ; la recherche lit mot par mot.
assert re.search(r"\.pg3-bar:has\(\.pg3-pn\.o\)::after\{opacity:1;pointer-events:auto\}", css)
assert 'q.split(" ").every' in u.JS and 'replace(/œ/g,"oe")' in u.JS
assert re.search(r"\.pg3-pn\{position:absolute", css) and u.BARRE.count('aria-expanded="false"') == 3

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
assert "r--'+a.categorie+'" in u.JS
# Le fond pâle de chaque rubrique laisse son nom lisible, et aucun n'est plus fort qu'un autre.
fonds = dict(re.findall(r"\.r--(\w+)\{--t:(#[0-9A-F]{6})\}", css))
assert set(fonds) == set(teintes)
sur_fond = [(_lum(fonds[c]) + .05) / (_lum(teintes[c]) + .05) for c in teintes]
assert min(sur_fond) >= 4.5 and max(map(_lum, fonds.values())) - min(map(_lum, fonds.values())) < .08, sur_fond
# Rubriques de l'accueil et du menu : les six, dans l'ordre, sans autre différence.
assert "<svg" not in u.tuiles(), "28/12, Nahil : « ça fait trop IA avec les logos »"
assert len({re.sub(r'r--\w+|/categories/\w+|>[^<]+', "", x) for x in re.findall(r"<a .*?</a>", u.tuiles())}) == 1
assert u.tuiles().count("<a ") == 6 and u.tuiles() in u.BARRE

# Une feuille modifiée sans changer ?v= reste en cache chez le lecteur.
assert int(re.search(r"v4\.css\?v=(\d+)", u.V4).group(1)) >= 15

# Le site est clair partout : aucune page ne suit le mode sombre du téléphone.
sombres = [p.name for p in ROOT.glob("*.html")
           if re.search(r"matchMedia\(\s*['\"]\(prefers-color-scheme:\s*dark", p.read_text(encoding="utf-8"))]
assert not sombres, f"pages qui suivent encore le mode sombre : {sombres}"
print("OK test_affichage_telephone")
