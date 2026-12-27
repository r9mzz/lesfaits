"""Vignettes affichées quand on partage un lien du site (dessin choisi par Nahil le 27/12).

« une » : le nom du journal et la brève la plus récente. Redessinée à chaque mise en
ligne par deploy.yml, jamais committée par le robot : le fichier du dépôt, une brève qui
ne vieillit pas, sert de secours si Chrome manque.
« logo » : le nom seul, pour une brève sans photo. Elle ne doit pas montrer le titre
d'une autre. À relancer seulement si le dessin change, avec Chrome ou Edge :
python scripts/cartes_partage.py --logo
"""
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlencode

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE / "scripts"))
import unifier_pages

DOSSIER = RACINE / "assets" / "partage"
NAVIGATEURS = ("google-chrome", "chrome", "chromium", "msedge",
               r"C:\Program Files\Google\Chrome\Application\chrome.exe",
               r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")


def champs(a: dict, racine: Path = RACINE) -> dict:
    """Une brève → ce que le gabarit affiche. Couleurs lues dans src/v4.css, seul endroit où elles sont définies."""
    css = (RACINE / "src/v4.css").read_text(encoding="utf-8")
    couleur = re.search(rf"^\.r--{a['categorie']},[^{{]*\{{--r:#([0-9A-F]{{6}})\}}", css, re.M)[1]
    q = {"t": a["titre"], "r": unifier_pages._NOMS_RUB[a["categorie"]], "c": couleur, "s": a["nb_sources"]}
    page = racine / f"articles/{a['slug']}.html"
    source = re.search(r"<!-- Image source: (.*?) \| Type: (\w+) -->", page.read_text(encoding="utf-8")) if page.exists() else None
    # « default » et « pillow » sont des images de remplacement, pas des photos
    if (racine / f"assets/images/{a['slug']}.jpg").exists() and not (source and source[2] in ("default", "pillow")):
        q["i"] = f"{a['slug']}.jpg"
        if source and source[2] != "pexels":  # Pexels n'exige pas de crédit, les autres si
            q["p"] = "Photo : " + source[1][:90]
    return q


def rendre(nom: str, q: dict) -> None:
    from PIL import Image
    nav = next((n for n in NAVIGATEURS if shutil.which(n) or Path(n).is_file()), None)
    if not nav:
        raise SystemExit("Chrome ou Edge introuvable")
    gabarit = (RACINE / "templates/carte-partage.html").as_uri()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        png = Path(tmp) / "carte.png"
        subprocess.run([nav, "--headless=new", "--disable-gpu", "--no-sandbox", "--hide-scrollbars",
                        "--allow-file-access-from-files", f"--user-data-dir={tmp}/profil", "--window-size=1200,630",
                        "--virtual-time-budget=3000", f"--screenshot={png}", f"{gabarit}?{urlencode(q)}"],
                       capture_output=True, timeout=60)
        DOSSIER.mkdir(parents=True, exist_ok=True)
        image = Image.open(png).convert("RGB")
        if image.size != (1200, 630) or not png.stat().st_size > 5000:
            raise SystemExit(f"rendu inattendu : {image.size}")
        image.save(DOSSIER / f"{nom}.jpg", quality=90, optimize=True)


def main(logo: bool = False) -> int:
    if logo:
        from PIL import Image
        rendre("logo", {})
        # Les deux anciens noms servent encore : logo de l'éditeur dans les données des
        # articles, et image d'une brève sans photo.
        image = Image.open(DOSSIER / "logo.jpg")
        for nom in ("og-home", "og-default"):
            base = RACINE / "assets" / "images" / nom
            image.save(f"{base}.jpg", quality=90, optimize=True)
            image.save(f"{base}.webp", quality=88)
            image.resize((480, 252), Image.LANCZOS).save(f"{base}-480.webp", quality=88)
        return 0
    derniere = unifier_pages._articles()[0]
    rendre("une", champs(derniere))
    print(f"[PARTAGE] {derniere['titre']}")
    return 0


if __name__ == "__main__":
    sys.exit(main("--logo" in sys.argv))
