"""Vignettes affichées quand on partage un lien du site (26/12, Nahil : « trop ancienne »).

Avant : une carte beige à l'ancien logo pour l'accueil, et pour les Brèves une photo de
cérémonie de la Sorbonne. Ici, une carte par page de liste, avec la typographie du site
et le point du logo dans la couleur de la rubrique. À relancer seulement si le dessin
change (Chrome ou Edge requis) : python scripts/cartes_partage.py
"""
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlencode

RACINE = Path(__file__).resolve().parent.parent
DOSSIER = RACINE / "assets" / "partage"
DEVISE = "Les faits, sans notre avis."
NAVIGATEURS = ("chrome", "google-chrome", "chromium", "msedge",
               r"C:\Program Files\Google\Chrome\Application\chrome.exe",
               r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")


def cartes() -> dict:
    """nom → paramètres du gabarit ; les couleurs viennent de src/v4.css, seul endroit où elles sont définies."""
    css = (RACINE / "src/v4.css").read_text(encoding="utf-8")
    teintes = dict(re.findall(r"^\.r--(\w+),[^{]*\{--r:#([0-9A-F]{6})\}", css, re.M))
    noms = {"societe": "Société", "science": "Science", "economie": "Économie", "tech": "Tech",
            "sante": "Santé", "environnement": "Environnement"}
    toutes = {"accueil": {"t": "Les faits,|sans notre avis.", "g": 136,
                          "s": "Un journal écrit par IA, qui donne toutes ses sources."},
              "articles": {"t": "Articles", "g": 184, "s": DEVISE},
              "breves": {"t": "Brèves", "g": 184, "s": DEVISE}}
    for c, n in noms.items():
        toutes[c] = {"t": n, "g": 140 if len(n) > 10 else 184, "s": DEVISE, "c": teintes[c]}
    return toutes


def main() -> int:
    from PIL import Image
    nav = next((n for n in NAVIGATEURS if shutil.which(n) or Path(n).is_file()), None)
    if not nav:
        print("Chrome ou Edge introuvable")
        return 1
    DOSSIER.mkdir(parents=True, exist_ok=True)
    gabarit = (RACINE / "templates/carte-partage.html").as_uri()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        def rendre(item):
            nom, q = item
            png = Path(tmp) / f"{nom}.png"
            subprocess.run([nav, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--allow-file-access-from-files",
                            f"--user-data-dir={tmp}/{nom}", "--window-size=1200,630", "--virtual-time-budget=3000",
                            f"--screenshot={png}", f"{gabarit}?{urlencode(q)}"], capture_output=True, timeout=60)
            Image.open(png).convert("RGB").save(DOSSIER / f"{nom}.jpg", quality=90, optimize=True)
            return nom
        with ThreadPoolExecutor(4) as pool:
            print("cartes :", ", ".join(pool.map(rendre, cartes().items())))
    # Les deux anciens noms servent encore : logo de l'éditeur dans les données des
    # articles, et image d'une brève sans photo.
    accueil = Image.open(DOSSIER / "accueil.jpg")
    for nom in ("og-home", "og-default"):
        base = RACINE / "assets" / "images" / nom
        accueil.save(f"{base}.jpg", quality=90, optimize=True)
        accueil.save(f"{base}.webp", quality=88)
        accueil.resize((480, 252), Image.LANCZOS).save(f"{base}-480.webp", quality=88)
    return 0


if __name__ == "__main__":
    sys.exit(main())
