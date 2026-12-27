"""Vignettes affichées quand on partage un lien du site (27/12, choisie par Nahil).

Deux images : « une » (le nom du journal et une vraie brève) pour toutes les pages du
site, « logo » (le nom seul) pour une brève sans photo, qui ne doit pas montrer le
titre d'une autre. À relancer seulement si le dessin change (Chrome ou Edge requis) :
python scripts/cartes_partage.py. Donner alors un nouveau nom aux fichiers : les
réseaux gardent en mémoire l'image d'une adresse déjà vue.
"""
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
DOSSIER = RACINE / "assets" / "partage"
CARTES = {"une": "", "logo": "?seul=1"}  # nom du fichier → paramètre du gabarit
NAVIGATEURS = ("chrome", "google-chrome", "chromium", "msedge",
               r"C:\Program Files\Google\Chrome\Application\chrome.exe",
               r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")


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
                            f"--screenshot={png}", f"{gabarit}{q}"], capture_output=True, timeout=60)
            Image.open(png).convert("RGB").save(DOSSIER / f"{nom}.jpg", quality=90, optimize=True)
            return nom
        with ThreadPoolExecutor(4) as pool:
            print("cartes :", ", ".join(pool.map(rendre, CARTES.items())))
    # Les deux anciens noms servent encore : logo de l'éditeur dans les données des
    # articles, et image d'une brève sans photo.
    logo = Image.open(DOSSIER / "logo.jpg")
    for nom in ("og-home", "og-default"):
        base = RACINE / "assets" / "images" / nom
        logo.save(f"{base}.jpg", quality=90, optimize=True)
        logo.save(f"{base}.webp", quality=88)
        logo.resize((480, 252), Image.LANCZOS).save(f"{base}-480.webp", quality=88)
    return 0


if __name__ == "__main__":
    sys.exit(main())
