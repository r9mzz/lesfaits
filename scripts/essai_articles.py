# -*- coding: utf-8 -*-
"""Réécrire en ARTICLE une brève déjà publiée, avec toute la chaîne, sans publier.

Répond à « peut-on refaire des articles ? » (23/12) : même recherche de sources,
même rédacteur, mêmes garde-fous, ancrage, fact-check et grille que la
production ; seul le format change. Lancé par « Essai articles », un sujet par
machine. L'article et le journal partent dans un artefact, rien n'est commité.

    SLUG=budgets-2027-… python scripts/essai_articles.py
"""
import html
import json
import os
import re
import shutil
import sys
from pathlib import Path

os.environ["BREVES_UNIQUEMENT"] = ""
sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_pipeline_v3 as v3  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SORTIE = ROOT / "essai-articles"


def retirer_du_corpus(slug: str) -> dict:
    """La brève d'origine quitte la copie de travail, sinon l'anti-doublon la reconnaît."""
    chemin = ROOT / "data/articles.json"
    articles = json.loads(chemin.read_text(encoding="utf-8"))
    article = next(a for a in articles if a["slug"] == slug)
    page = (ROOT / f"articles/{slug}.html").read_text(encoding="utf-8")
    # Les sources de la brève tiennent lieu de reprises vues dans les flux du run.
    article["_sources"] = [
        {"url": html.unescape(u), "title": re.sub(r"<[^>]+>", "", html.unescape(t)), "content": "",
         "source_name": html.unescape(c)}
        for c, t, u in re.findall(
            r'<li id="source-\d+"><cite>(.*?)</cite>.*?<em>(.*?)</em>.*?href="([^"]+)"', page, re.S)]
    chemin.write_text(json.dumps([a for a in articles if a["slug"] != slug], ensure_ascii=False),
                      encoding="utf-8")
    (ROOT / f"articles/{slug}.html").unlink()
    return article


def main() -> int:
    os.chdir(ROOT)
    a = retirer_du_corpus(os.environ["SLUG"])
    v3._patch_verification_evidence_scope()
    v3._patch_conditional_nuances_runtime()
    v3.legacy._patch_groq_generation_prompt()
    avant = {p.name for p in (ROOT / "articles").glob("*.html")}
    ns = {"__name__": "essai_pipeline", "__file__": str(v3.legacy.PIPELINE)}
    with v3.legacy.reserved_verification_quota():
        exec(compile(v3.legacy._prepared_pipeline_source(), str(v3.legacy.PIPELINE), "exec"), ns)
        ns["_init_used_images"]()
        resume = " ".join(a["resume"]) if isinstance(a["resume"], list) else a["resume"]
        item = {"id": f"essai-{a['slug']}", "title": a["titre"], "content": resume,
                "url": a["_sources"][0]["url"], "_cat": a["categorie"],
                "_couverture": len(a["_sources"]),
                "_voisins": [(1.0, s) for s in a["_sources"][1:]]}
        ok = ns["generer_article"](item, False, set(), set(), a["date"])
    SORTIE.mkdir(exist_ok=True)
    for p in (ROOT / "articles").glob("*.html"):
        if p.name not in avant:
            shutil.copy2(p, SORTIE / p.name)
    print(f"[ESSAI ARTICLE] {a['slug']} → {'ADMIS' if ok else 'REFUSÉ'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
