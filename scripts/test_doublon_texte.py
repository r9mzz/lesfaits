"""24/12 : grippe et Starship publiés deux jours de suite, Taybeh racontée par un
fait du 2 décembre, Les Écologistes classés en Environnement."""
import ast
import json
import os
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("GROQ_API_KEY", "test")
import doublon_texte as D
import editorial_quality as EQ
import pipeline as P

ROOT = Path(__file__).resolve().parent.parent
FOND = [D.fiche(f"Titre numéro {i} sur un sujet sans rapport", f"Le sujet {i} avance.",
                f"Texte neutre {i} avec quelques mots ordinaires répétés partout.", date(2026, 12, 20))
        for i in range(12)]
TENTE = D.fiche("Une fusée tente un double rattrapage de ses étages",
                "La société a lancé sa fusée géante le 21 décembre pour rattraper ses deux étages.",
                "Le propulseur a été rattrapé par la tour. Le vaisseau doit suivre après vingt-deux heures de vol.",
                date(2026, 12, 22))
REUSSIT = D.fiche("Une fusée réussit un double rattrapage de ses étages",
                  "La société a rattrapé mardi le deuxième étage de sa fusée géante, après le propulseur.",
                  "Le vaisseau a été rattrapé par la tour après vingt-deux heures de vol, comme le propulseur.",
                  date(2026, 12, 23))
REDIT = D.fiche("Les deux étages de la fusée géante récupérés avec succès",
                "La société a rattrapé le 22 décembre le deuxième étage de sa fusée géante, après le propulseur.",
                "Le vaisseau a été rattrapé par la tour après vingt-deux heures de vol. Le propulseur l’avait été la veille.",
                date(2026, 12, 24))


def test_meme_fait_bloque_suite_acceptee():
    assert D.doublon(REUSSIT, FOND + [TENTE]) is None, "tenter puis réussir : une vraie suite"
    assert D.doublon(REDIT, FOND + [TENTE, REUSSIT])[0] == REUSSIT["titre"]
    autre = {**REDIT, "jours": {date(2026, 12, 24)}}
    assert D.doublon(autre, FOND + [REUSSIT]) is None, "texte proche mais autre jour"
    vieux = {**REUSSIT, "publie": date(2026, 12, 1)}
    assert D.doublon(REDIT, FOND + [vieux]) is None, "hors de la fenêtre"


def test_texte_presque_identique_sans_le_meme_jour():
    faits = ("Les pluies ont fait déborder les rivières et effondré des bâtiments dans l'ouest de la ville. "
             "Le gouverneur a décrit deux vagues de pluie, puis annoncé des relogements.")
    un = D.fiche("Au moins 115 morts dans la capitale après des pluies diluviennes",
                 "Les pluies diluviennes ont fait 115 morts et 12 disparus, selon un bilan du 25 décembre.",
                 faits, date(2026, 12, 25))
    deux = D.fiche("Au moins 115 morts après des pluies diluviennes dans la capitale",
                   "Au moins 115 personnes sont mortes et 12 disparues après des pluies diluviennes depuis le 21 décembre.",
                   faits, date(2026, 12, 26))
    assert not un["jours"] & deux["jours"]
    assert D.doublon(deux, FOND + [un])[0] == un["titre"]
    monte = {**deux, "chiffres_titre": {"150"}}
    assert D.doublon(monte, FOND + [un]) is None, "un bilan qui monte est une suite"
    lendemain = {**deux, "jours": {date(2026, 12, 26)}}
    assert D.doublon(lendemain, FOND + [un]) is None, "un fait daté d'après la première brève est une suite"
    assert D.chiffres("34\u202f800 morts le 24 décembre 2026, 2,9 millions") == {"34800", "2.9"}


def test_jours_du_chapeau():
    j = date(2026, 12, 24)  # jeudi
    assert D.jours_du_chapeau("annoncé mardi", j) == {date(2026, 12, 22)}
    assert D.jours_du_chapeau("annoncé jeudi", j) == {j}
    assert D.jours_du_chapeau("mardi 22 décembre", j) == {date(2026, 12, 22)}
    assert D.jours_du_chapeau("le 1er décembre", j) == {date(2026, 12, 1)}
    assert D.jours_du_chapeau("le 28 décembre", date(2027, 1, 2)) == {date(2026, 12, 28)}
    assert D.jours_du_chapeau("en novembre 2026", j) == set()
    assert D.jours_du_chapeau("jusqu’au 10 janvier", j) == {date(2027, 1, 10)}
    assert D.chapeau_vieux("Les soldes commencent le 6 janvier.", j) is None


def test_fait_ancien():
    j = date(2026, 12, 24)
    assert D.chapeau_vieux("L’armée a annoncé le 2 décembre une démolition.", j) == date(2026, 12, 2)
    assert D.chapeau_vieux("Trois semaines après le 1er décembre, dit-on le 24 décembre.", j) is None
    assert D.chapeau_vieux("Les retraits ont dépassé les dépôts en novembre 2026.", j) is None
    assert D.chapeau_vieux("L’accord a été signé mardi.", j) is None


def test_peu_de_rejets_sur_le_corpus():
    """Règle du dépôt : un motif bloquant se mesure sur ce qui est publié."""
    fiches = []
    for meta in json.loads((ROOT / "data" / "articles.json").read_text(encoding="utf-8")):
        page = ROOT / "articles" / f"{meta['slug']}.html"
        f = D.fiche_page(page.read_text(encoding="utf-8"), meta) if page.is_file() else None
        if f:
            fiches.append((meta, f))
    assert len(fiches) > 100
    redites = [f["titre"] for i, (_, f) in enumerate(fiches[:60])
               if D.doublon(f, [g for k, (_, g) in enumerate(fiches) if k != i])]
    assert len(redites) <= 3, redites
    vieux = [m["slug"] for m, f in fiches
             if f["jours"] and (f["publie"] - max(f["jours"])).days >= D.AGE_VIEUX_J]
    assert len(vieux) <= len(fiches) // 10, vieux


def test_meme_page_avec_et_sans_index_php():
    a = "https://www.santepubliquefrance.fr/les-actualites/grippe"
    b = "https://www.santepubliquefrance.fr/index.php/les-actualites/grippe"
    assert EQ._canonical_url(a) == EQ._canonical_url(b) != EQ._canonical_url(a + "-2")


def test_parti_ecologiste_hors_environnement():
    assert P.detect_category("Un élu quitte Les Écologistes et rallie un autre candidat à l’élection") != "environnement"
    assert P.detect_category("Écologie : une forêt protégée contre la déforestation") == "environnement"


def test_branche_avant_la_verification():
    arbre = ast.parse(Path(P.__file__).read_text(encoding="utf-8"))
    g = next(n for n in arbre.body if isinstance(n, ast.FunctionDef) and n.name == "generer_article")
    lignes = {}
    for n in ast.walk(g):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name):
            lignes.setdefault(n.func.id, []).append(n.lineno)
    verif = min(lignes["verifier_article"])
    assert min(lignes["_redite_dune_publiee"]) < verif
    vieux = sorted(lignes["_chapeau_vieux"])
    assert len(vieux) == 2 and vieux[-1] < verif, "avant puis après la réécriture"


def test_le_run_compare_au_corpus_publie():
    meta = P.load_index()[0]
    page = (ROOT / "articles" / f"{meta['slug']}.html").read_text(encoding="utf-8")
    f = D.fiche_page(page, meta)
    if not f["jours"]:
        return
    jour = max(f["jours"])
    art = {"titre": meta["titre"], "resume": meta["resume"],
           "corps": {"faits": " ".join(m for m, n in f["mots"].items() for _ in range(n))}}
    if (f["publie"] - jour).days <= D.JOURS_MAX:
        assert P._redite_dune_publiee(art, f["publie"])[0] == meta["titre"]


if __name__ == "__main__":
    for nom, f in list(globals().items()):
        if nom.startswith("test_") and callable(f):
            f()
            print("OK", nom)
