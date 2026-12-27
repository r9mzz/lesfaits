"""26/12, Nahil : « c'est plus le même » dans les rubriques, « un peu lent » d'une page
à l'autre, vignette de partage « trop ancienne »."""
import json
import re
import sys
import tempfile
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE / "scripts"))
import cartes_partage
import unifier_pages as U

CSS = (RACINE / "src/v4.css").read_text(encoding="utf-8")
LISTES = ["archive.html", "breves.html", *(f"categories/{c}.html" for c in U._NOMS_RUB)]
ARTICLES = [
    {"slug": "un", "titre": "Un <b> & deux", "categorie": "tech", "format": "breve", "date": "25 décembre 2026, 11h", "nb_sources": 3},
    {"slug": "deux", "titre": "Deux", "categorie": "tech", "format": "actu", "date": "1 août 2026"},
    {"slug": "trois", "titre": "Trois", "categorie": "sante", "format": "breve", "date": "2 août 2026"},
]


def site():
    tmp = Path(tempfile.mkdtemp())
    for d in ("categories", "data"):
        (tmp / d).mkdir()
    for f in LISTES:
        (tmp / f).write_text((RACINE / f).read_text(encoding="utf-8"), encoding="utf-8")
    (tmp / "data/articles.json").write_text(json.dumps(ARTICLES), encoding="utf-8")
    U.main(tmp)
    premier = {f: (tmp / f).read_text(encoding="utf-8") for f in LISTES}
    U.main(tmp)
    assert premier == {f: (tmp / f).read_text(encoding="utf-8") for f in LISTES}, "un second passage ne change rien"
    return premier


PAGES = site()


def test_meme_gabarit_partout():
    for f, t in PAGES.items():
        main = re.search(r"<main[\s>].*?</main>", t, re.S)[0]
        ordre = [main.index(x) for x in ('class="k-page"', 'class="k-tete"><h1>', 'class="k-filtres"', 'class="k-grid"')]
        assert ordre == sorted(ordre), f
        assert "style=" not in main and t.count("<h1") == 1, f"un style propre à {f} le ferait diverger"


def test_les_cartes_sont_dans_la_page():
    """Rien à télécharger avant de lire : la liste n'attend plus data/articles.json."""
    liens = lambda f: re.findall(r'class="k-c[^"]*" data-c="\w+" href="/articles/(\w+)\.html"', PAGES[f])
    assert liens("breves.html") == ["un", "trois"] and liens("archive.html") == ["deux"]
    assert liens("categories/tech.html") == ["un", "deux"] and liens("categories/science.html") == []
    assert "Un &lt;b&gt; &amp; deux" in PAGES["breves.html"]
    assert "1 brève · 1 article<" in PAGES["categories/tech.html"]
    assert not any("pg3Data(function" in re.search(r"<main.*?</main>", t, re.S)[0] for t in PAGES.values())


def test_le_filtre_garde_l_adresse_de_la_liste():
    assert 'replaceState(null,"",P+' in U.FILTRE and "P=location.pathname" in U.FILTRE


def test_aucune_rubrique_mise_en_avant():
    phrases = {re.search(r'class="k-tete"><h1>[^<]+</h1><p>([^<]+)', PAGES[f"categories/{c}.html"])[1] for c in U._NOMS_RUB}
    assert len(phrases) == 1


def test_vignette_de_partage():
    from PIL import Image
    for f, t in PAGES.items():
        images = set(re.findall(r'(?:og:image|twitter:image)" content="([^"]+)"', t))
        assert images == {"https://lesfaits.info/assets/partage/une.jpg"}, (f, images)
    fichiers = {p.stem: p for p in cartes_partage.DOSSIER.glob("*.jpg")}
    assert set(fichiers) == set(cartes_partage.CARTES)
    for p in fichiers.values():
        assert Image.open(p).size == (1200, 630) and p.stat().st_size < 300_000  # WhatsApp n'affiche rien au-delà


def test_une_breve_sans_photo_ne_montre_pas_le_titre_d_une_autre():
    meta = '<meta property="og:image" content="https://lesfaits.info/assets/%s"/>'
    article = Path("articles/une-breve.html")
    assert "partage/logo.jpg" in U.partage(meta % "images/og-default.jpg", article)
    assert U.partage(meta % "images/une-breve.jpg", article) == meta % "images/une-breve.jpg", "une vraie photo reste"


def test_page_suivante_preparee():
    for f, t in PAGES.items():
        regles = re.findall(r'<script type="speculationrules">(.*?)</script>', t)
        assert len(regles) == 1, f
        assert set(json.loads(regles[0])) == {"prefetch"}, "« prerender » exécuterait Umami : visites comptées sans lecteur"
        regle = json.loads(regles[0])["prefetch"][0]
        assert regle["eagerness"] == "moderate", "« eager » chargerait toutes les pages du site"
        assert "#" in json.dumps(regle["where"]), "une ancre de la même page n'est pas une page à préparer"
        assert t.index('as="font"') < t.index("/src/style.css")


def test_pas_d_animation_qui_fait_attendre():
    listes = [l for l in CSS.splitlines() if re.search(r"\.k-c|\.card3|\.k-im|\.pg3-ov|\.br-carte", l) and not l.startswith("/*")]
    assert not any("animation:" in l for l in listes), "une carte qui apparaît en fondu se lit plus tard"
    durees = [float(d) for l in listes for d in re.findall(r"transition[^;}]*?(\.\d+)s", l)]
    assert durees and max(durees) <= .25, durees
    assert int(re.search(r"v4\.css\?v=(\d+)", U.V4)[1]) >= 13


if __name__ == "__main__":
    for nom, fct in list(globals().items()):
        if nom.startswith("test_") and callable(fct):
            fct()
            print("OK", nom)
