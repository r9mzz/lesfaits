"""24/12 : le compteur Umami était bloqué par la CSP du site. L'ouverture se limite
à son adresse d'envoi, dans `connect-src`, sur les pages qui ont déjà le compteur."""
import os
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("GROQ_API_KEY", "test")
import pipeline as P
import unifier_pages as U

RACINE = Path(__file__).resolve().parent.parent
CSP_RE = re.compile(r'<meta(?=[^>]*Content-Security-Policy)[^>]*content="([^"]*)"')


def directives(page):
    return {d.split()[0]: set(d.split()[1:]) for d in CSP_RE.search(page)[1].split(";") if d.strip()}


def verifier(page):
    avant, apres = directives(page), directives(U.compteur(page))
    assert apres.pop("connect-src") - {U.UMAMI_ENVOI} == avant.pop("connect-src") - {U.UMAMI_ENVOI}
    assert avant == apres, "aucune autre règle ne bouge"
    assert U.UMAMI_ENVOI in directives(U.compteur(page))["connect-src"]
    assert U.compteur(U.compteur(page)) == U.compteur(page), "sans effet au second passage"


def test_toutes_les_pages_avec_compteur():
    pages = [*RACINE.glob("*.html"), *RACINE.glob("categories/*.html"), *RACINE.glob("articles/*.html")]
    vues = 0
    for f in pages:
        t = f.read_text(encoding="utf-8")
        if "https://cloud.umami.is/script.js" in t:
            verifier(t)
            vues += 1
    assert vues > 100, vues


def test_nouvelles_pages():
    assert U.compteur(P.CSP_META) == P.CSP_META, "le gabarit l'autorise déjà"
    assert U.UMAMI_ENVOI in directives(P.CSP_META)["connect-src"]


def test_page_sans_compteur_inchangee():
    for t in ("<p>rien</p>", '<meta http-equiv="Content-Security-Policy" content="connect-src \'self\';"/>'):
        assert U.compteur(t) == t


def test_le_passage_sur_le_site_l_applique():
    with tempfile.TemporaryDirectory() as tmp:
        f = Path(tmp) / "contact.html"
        f.write_text((RACINE / "contact.html").read_text(encoding="utf-8"), encoding="utf-8")
        U.main(Path(tmp))
        assert U.UMAMI_ENVOI in directives(f.read_text(encoding="utf-8"))["connect-src"]


if __name__ == "__main__":
    for nom, fct in list(globals().items()):
        if nom.startswith("test_") and callable(fct):
            fct()
            print("OK", nom)
