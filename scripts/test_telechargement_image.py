# -*- coding: utf-8 -*-
"""`_download_hero` prend la photo qui montre le sujet, réseau simulé."""
import io
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pipeline as p  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402


def photo(n: int) -> bytes:
    im = Image.effect_noise((130, 86), 60).resize((1300, 860)).convert("RGB")
    d = ImageDraw.Draw(im)
    for k in range(6):
        x, y = (n * 197 + k * 311) % 1000, (n * 89 + k * 173) % 600
        d.rectangle((x, y, x + 260, y + 220), fill=((n * 60) % 255, (k * 40) % 255, 128 if k % 2 else 240))
    t = io.BytesIO()
    im.save(t, "JPEG", quality=95)
    return t.getvalue()


def recompresser(octets: bytes) -> bytes:
    t = io.BytesIO()
    Image.open(io.BytesIO(octets)).resize((1210, 800)).save(t, "JPEG", quality=70)
    return t.getvalue()


PHOTOS = {n: photo(n) for n in range(1, 6)}
REPONSES: dict[str, list] = {}
DEMANDES: list[str] = []


class Rep:
    def __init__(self, contenu=b"", js=None):
        self.status_code, self.content, self._js = 200, contenu, js or {}

    def json(self):
        return self._js


def faux_get(url, params=None, **_):
    if "api.pexels.com" in url:
        DEMANDES.append(params["query"])
        return Rep(js={"photos": [
            {"id": i, "alt": alt, "photographer": f"P{i}", "src": {"large2x": f"https://images.pexels.com/{i}"}}
            for i, alt in REPONSES.get(params["query"], [])]})
    if "wikimedia" in url:
        return Rep(js={"query": {"pages": {}}})
    return Rep(PHOTOS[int(url.rsplit("/", 1)[1])])


p.requests = type("R", (), {"get": staticmethod(faux_get)})
p.PEXELS_KEY = "x"
APPELS_IA: list[str] = []
MOTS_IA = {"v": "factory chimney smoke"}
p.extract_visual_keywords = lambda *a: APPELS_IA.append(a[0]) or MOTS_IA["v"]

with tempfile.TemporaryDirectory() as d:
    def lancer(mots, nom, titre, cat="societe"):
        DEMANDES.clear()
        APPELS_IA.clear()
        return p._download_hero(mots, nom, f"{d}/{nom}.jpg", title=titre, category=cat)

    # La première photo montre des soldats : c'est la deuxième qui est prise.
    REPONSES["explosive factory building"] = [
        (1, "Soldiers standing next to a wall during an explosion"),
        (2, "Industrial factory building with chimneys")]
    assert lancer("explosive factory building", "a", "Explosion en Serbie") == ("pexels", "Pexels / P2")
    assert not APPELS_IA, "pas d'appel au modèle quand les mots du rédacteur suffisent"
    assert Path(d, "a.webp").exists() and Path(d, "a-480.webp").exists()

    # La même photo recompressée, sous un autre numéro, n'est pas resservie.
    PHOTOS[3] = recompresser(PHOTOS[2])
    p._USED_PEXELS_IDS.clear()
    REPONSES["explosive factory building"] = [(3, "Industrial factory building"),
                                              (4, "Old factory building")]
    assert lancer("explosive factory building", "b", "Explosion en Serbie") == ("pexels", "Pexels / P4")

    # Rien de convenable avec les mots du rédacteur : second jeu de mots.
    REPONSES["tax paperwork"] = [(1, "Woman portrait outdoors")]
    REPONSES["factory chimney smoke"] = [(5, "Factory chimney releasing smoke")]
    assert lancer("tax paperwork", "c", "Impôts") == ("pexels", "Pexels / P5")
    assert len(APPELS_IA) == 1

    # Rien nulle part : visuel neutre du journal, jamais la photo hors sujet.
    MOTS_IA["v"] = "nothing here"
    assert lancer("tax paperwork", "e", "Impôts") == ("default", "Les Faits")
    assert DEMANDES[-1] == p._FALLBACK_CATEGORIE["societe"]

print("OK test_telechargement_image")
