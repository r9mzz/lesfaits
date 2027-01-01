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
        ordre = [main.index(x) for x in ('class="f-page"', 'class="f-tete"><h1>', 'class="f-filtres"', 'class="f-g"' if "f-g" in main else "</main>")]
        assert ordre == sorted(ordre), f
        assert "style=" not in main and t.count("<h1") == 1, f"un style propre à {f} le ferait diverger"


def test_les_cartes_sont_dans_la_page():
    """Rien à télécharger avant de lire : la liste n'attend plus data/articles.json."""
    liens = lambda f: re.findall(r'class="f-c(?: f-1)? r--\w+" data-c="\w+" href="/articles/(\w+)\.html"', PAGES[f])
    assert liens("breves.html") == ["un", "trois"] and liens("archive.html") == ["deux"]
    assert liens("categories/tech.html") == ["un", "deux"] and liens("categories/science.html") == []
    assert "Un &lt;b&gt; &amp; deux" in PAGES["breves.html"]
    # dans une rubrique, un article long le dit ; toute carte annonce ses sources
    tech = PAGES["categories/tech.html"]
    assert tech.count("· Article</span>") == 1 and "3 sources" in tech


def test_rangees_par_date():
    """Le jour pour la dernière semaine, le mois avant : une brève d'août ne passe pas pour récente."""
    t = PAGES["breves.html"]
    assert 'id="j-2026-12-25"' in t and 'id="m-2026-08"' in t
    # une rubrique n'a souvent qu'une brève par jour : la semaine s'y lit d'un bloc
    assert "<h2>Cette semaine</h2>" in PAGES["categories/tech.html"] and "25 décembre" in PAGES["categories/tech.html"]
    assert t.index("Vendredi 25 décembre") < t.index("Un &lt;b&gt;") < t.index("Août") < t.index("Trois")


def test_grandes_images():
    """27/12, Nahil : « petites images, grand texte ». Une carte = une grande photo."""
    assert "/assets/images/un.webp 1200w" in PAGES["breves.html"]
    assert re.search(r"\.f-im\{[^}]*aspect-ratio", CSS), "la photo garde sa place avant d'être chargée"


def test_pas_de_telechargement():
    assert not any("pg3Data(function" in re.search(r"<main.*?</main>", t, re.S)[0] for t in PAGES.values())


def test_le_filtre_garde_l_adresse_de_la_liste():
    assert 'replaceState(null,"",P+' in U.FILTRE and "P=location.pathname" in U.FILTRE


def test_aucune_rubrique_mise_en_avant():
    phrases = {re.search(r'class="f-tete"><h1>[^<]+</h1><p>([^<]+)', PAGES[f"categories/{c}.html"])[1] for c in U._NOMS_RUB}
    assert len(phrases) == 1


def test_vignette_de_partage():
    from PIL import Image
    for f, t in PAGES.items():
        images = set(re.findall(r'(?:og:image|twitter:image)" content="([^"]+)"', t))
        assert len(images) == 1 and re.fullmatch(r"https://lesfaits\.info/assets/partage/une\.jpg\?v=\w{8}", next(iter(images))), (f, images)
    fichiers = {p.stem: p for p in cartes_partage.DOSSIER.glob("*.jpg")}
    assert set(fichiers) == {"une", "logo"}
    for p in fichiers.values():
        assert Image.open(p).size == (1200, 630) and p.stat().st_size < 300_000  # WhatsApp n'affiche rien au-delà


def test_l_adresse_de_la_vignette_suit_la_derniere_breve():
    """Même adresse = même image gardée en mémoire par WhatsApp ou Discord."""
    meta = '<meta property="og:image" content="https://lesfaits.info/assets/images/og-home.jpg"/>'
    garde, vues = dict(U._ARTICLES), []
    for titre in ("Un", "Un", "Un corrigé", "Deux"):
        U._ARTICLES[U.RACINE_COURANTE[0]] = [{"slug": "s", "titre": titre, "nb_sources": 3}, {"slug": "vieille", "titre": "Vieille"}]
        t = U.partage(meta, Path("index.html"))
        assert U.partage(t, Path("index.html")) == t
        vues.append(t)
    U._ARTICLES.clear(); U._ARTICLES.update(garde)
    assert vues[0] == vues[1] and len(set(vues)) == 3


def test_ce_que_montre_la_vignette():
    racine = Path(tempfile.mkdtemp())
    for d in ("articles", "assets/images"):
        (racine / d).mkdir(parents=True)
    a = {"slug": "x", "titre": "Un « titre » & <b>", "categorie": "tech", "nb_sources": 3}
    (racine / "assets/images/x.jpg").write_bytes(b"x")
    def q(source):
        (racine / "articles/x.html").write_text(f"<!-- Image source: {source} -->", encoding="utf-8")
        return cartes_partage.champs(a, racine)
    assert q("Pexels / A | Type: pexels")["i"] == "x.jpg" and "p" not in q("Pexels / A | Type: pexels")
    assert q("A / Wikimedia Commons (CC BY-SA 4.0) | Type: wikimedia")["p"] == "Photo : A / Wikimedia Commons (CC BY-SA 4.0)"
    assert "i" not in q("Les Faits | Type: default"), "l'image de remplacement n'est pas une photo"
    assert q("Pexels / A | Type: pexels")["t"] == a["titre"] and q("Pexels / A | Type: pexels")["r"] == "Tech"
    gabarit = (RACINE / "templates/carte-partage.html").read_text(encoding="utf-8")
    assert "innerHTML" not in gabarit, "un titre est du texte, jamais du HTML"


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
    listes = [l for l in CSS.splitlines() if re.search(r"\.f-c|\.f-im|\.card3|\.pg3-ov|\.rub", l) and not l.startswith("/*")]
    assert not any("animation:" in l for l in listes), "une carte qui apparaît en fondu se lit plus tard"
    durees = [float(d) for l in listes for d in re.findall(r"transition[^;}]*?(\.\d+)s", l)]
    assert durees and max(durees) <= .25, durees
    assert int(re.search(r"v4\.css\?v=(\d+)", U.V4)[1]) >= 17


def test_mouvements_sans_attente():
    # 01/01 : la photo touchée va à sa place dans la brève. La page reste cliquable pendant le
    # mouvement, et rien ne bouge chez qui a demandé moins de mouvement.
    assert "@view-transition{navigation:auto}" in CSS and "::view-transition{pointer-events:none}" in CSS
    assert float(re.search(r"view-transition-group\(photo\)\{animation-duration:(\.\d+)s", CSS)[1]) <= .25
    assert "@view-transition{navigation:none}" in CSS[CSS.rindex("prefers-reduced-motion"):]
    h = '<link rel="stylesheet" href="/src/style.css?v=1"/><img alt="x" class="art__hero" src="a.jpg"/>'
    une = U.vitesse(h, "/articles/x.html")
    assert une == U.vitesse(une, "/articles/x.html") and une.count('id="photo"') == 1
    assert 'rel="expect" href="/articles/x.html#photo"' in une, "« #photo » seul viserait l'accueil (<base href=/>)"
    assert "speculationrules" in U.vitesse('<link href="/src/style.css?v=8" rel="stylesheet"/>'), "218 brèves oubliées"
    assert "expect" not in U.vitesse('<link rel="stylesheet" href="/src/style.css?v=1"/>'), "sans photo, rien à attendre"
    assert U.JS.count("skipTransition") >= 3, "sans photo à l'écran, la page change sans effet"


if __name__ == "__main__":
    for nom, fct in list(globals().items()):
        if nom.startswith("test_") and callable(fct):
            fct()
            print("OK", nom)
