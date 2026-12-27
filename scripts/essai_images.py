# -*- coding: utf-8 -*-
"""Proposer des photos pour des brèves déjà publiées, sans rien publier.

Lancé par le workflow « Essai images » (la clé Pexels n'existe que là). Écrit
dans `essai-images/` : une planche ancienne/nouvelles, les photos et un JSON.
    SLUGS="slug-a slug-b", SLUGS="derniers:40", ou, pour imposer les mots-clés :
    SLUGS="slug-a=beirut lebanon coast | slug-b=factory building"
"""
import io
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parent))
import choix_image as ci  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SORTIE = ROOT / "essai-images"
CLE = os.environ["PEXELS_API_KEY"]


def chercher(q: str) -> list:
    r = requests.get("https://api.pexels.com/v1/search", timeout=15, headers={"Authorization": CLE},
                     params={"query": q, "orientation": "landscape", "per_page": 30, "size": "large"})
    r.raise_for_status()
    return r.json().get("photos", [])


def traiter(a: dict) -> dict:
    resume = " ".join(a["resume"]) if isinstance(a.get("resume"), list) else a.get("resume", "")
    qs = ci.requetes(a.get("mots") or a.get("image_keyword", ""), a["titre"])
    q, photos = qs[0], [p for x in qs for p in chercher(x)]
    rangs = ci.classer(photos, q, f"{a['titre']} {resume}")
    return {"slug": a["slug"], "titre": a["titre"], "requete": q, "trouvees": len(photos), "resume": resume,
            # toutes les descriptions : comparer deux réglages sans relancer la banque d'images
            "toutes": [{"id": p["id"], "alt": p.get("alt"), "url": p.get("url")} for p in photos],
            "premiere": {"alt": photos[0].get("alt"), "note": ci.note(photos[0].get("alt", ""), q, a["titre"] + resume)}
            if photos else None,
            "choix": [{"note": n, "id": p["id"], "alt": p.get("alt"), "auteur": p.get("photographer"),
                       "url": p["src"]["large2x"], "vignette": p["src"]["medium"]} for n, p in rangs[:6]]}


def vignette(url: str):
    try:
        return Image.open(io.BytesIO(requests.get(url, timeout=15).content)).convert("RGB")
    except Exception:  # noqa: BLE001
        return Image.new("RGB", (300, 200), "grey")


def main() -> None:
    SORTIE.mkdir(exist_ok=True)
    articles = json.loads((ROOT / "data/articles.json").read_text(encoding="utf-8"))
    demande = os.environ.get("SLUGS", "derniers:10")
    if demande.startswith("derniers:"):
        choisis = articles[:int(demande.split(":")[1])]
    elif "=" in demande:
        mots = {k.strip(): v.strip() for k, v in (x.split("=", 1) for x in demande.split("|") if "=" in x)}
        choisis = [{**a, "mots": mots[a["slug"]]} for a in articles if a["slug"] in mots]
    else:
        choisis = [a for a in articles if a["slug"] in demande.split()]
    with ThreadPoolExecutor(4) as ex:
        res = list(ex.map(traiter, choisis))
    (SORTIE / "essai.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    grand = len(choisis) <= 16  # peu de brèves : on garde aussi les photos pleine taille
    n = 5
    planche = Image.new("RGB", (n * 250, len(res) * 190), "white")
    d = ImageDraw.Draw(planche)
    urls = [c["vignette"] for r in res for c in r["choix"][:n - 1]]
    with ThreadPoolExecutor(12) as ex:
        lues = dict(zip(urls, ex.map(vignette, urls)))
    for i, r in enumerate(res):
        actuelle = ROOT / f"assets/images/{r['slug']}.jpg"
        cases = [Image.open(actuelle).convert("RGB") if actuelle.exists() else None]
        cases += [lues[c["vignette"]] for c in r["choix"][:n - 1]]
        for k, im in enumerate(cases):
            if im is None:
                continue
            im = im.copy()
            im.thumbnail((244, 160))
            planche.paste(im, (k * 250, i * 190 + 14))
            d.text((k * 250, i * 190), r["slug"][:38] if k == 0 else f"note {r['choix'][k - 1]['note']}", fill="black")
        if grand:
            for c in r["choix"][:4]:
                (SORTIE / f"{r['slug']}--{c['id']}.jpg").write_bytes(requests.get(c["url"], timeout=20).content)
    planche.save(SORTIE / "planche.jpg", quality=82)
    print(f"{len(res)} brève(s), {sum(bool(r['choix']) and r['choix'][0]['note'] >= ci.NOTE_MIN for r in res)} "
          f"avec une photo qui montre le sujet")


if __name__ == "__main__":
    main()
