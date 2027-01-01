# -*- coding: utf-8 -*-
"""Fusionner le commit d'un run avec `main` quand `main` a bougé pendant le run.

Jusqu'au 23/12, le workflow faisait un `git rebase` et réglait les conflits
avec `checkout --ours` : pendant un rebase, « ours » est la version de MAIN. Le
run y perdait donc ses entrées d'`articles.json` (la brève existait, mais dans
aucune liste), et les pages en conflit étaient enregistrées avec leurs marqueurs
« <<<<<<< HEAD », visibles en ligne sur 176 articles.

Ici, aucune fusion de texte. On repart de `main`, on y pose les fichiers que le
run a AJOUTÉS, on réunit les listes JSON entrée par entrée, puis les pages
dérivées sont reconstruites. En cas de désaccord, `main` gagne : c'est là que
sont les corrections faites à la main.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# Listes d'entrées identifiées par slug : fusion à trois voies.
PAR_SLUG = ("data/articles.json", "data/search.json")
# Journaux : on ajoute les lignes que main n'a pas.
JOURNAUX = ("data/verification_log.json", "data/moderation_queue.json")


def _git(*args: str, racine: Path, verifier: bool = True) -> str:
    r = subprocess.run(["git", *args], cwd=racine, capture_output=True,
                       text=True, encoding="utf-8", errors="replace")
    if verifier and r.returncode:
        raise RuntimeError(f"git {' '.join(args[:3])} : {r.stderr.strip()[:300]}")
    return r.stdout


def _json_a(commit: str, chemin: str, racine: Path):
    try:
        return json.loads(_git("show", f"{commit}:{chemin}", racine=racine))
    except (RuntimeError, json.JSONDecodeError):
        return None


def fusionner_par_slug(base: list, run: list, main: list, retires: set[str]) -> list:
    """Entrées nouvelles du run en tête, puis main. Une entrée modifiée par le
    run seul est reprise ; modifiée par main, c'est main qui gagne."""
    b = {x["slug"]: x for x in base}
    r = {x["slug"]: x for x in run}
    presents = {x["slug"] for x in main}
    neuves = [x for x in run if x["slug"] not in b
              and x["slug"] not in presents and x["slug"] not in retires]
    suite = [r[x["slug"]] if x["slug"] in r and b.get(x["slug"]) == x else x
             for x in main]
    return neuves + suite


def fusionner_journal(run: list, main: list) -> list:
    vus = {json.dumps(x, sort_keys=True, ensure_ascii=False) for x in main}
    return main + [x for x in run
                   if json.dumps(x, sort_keys=True, ensure_ascii=False) not in vus]


def fusionner(racine: Path = ROOT, amont: str = "origin/main",
              reconstruire: bool = True) -> list[str]:
    """Remplace le commit du run par un commit posé sur `amont`. Renvoie les
    slugs ajoutés."""
    if _git("status", "--porcelain", "--untracked-files=no", racine=racine).strip():
        raise RuntimeError("modifications non enregistrées : committer avant de fusionner")
    run = _git("rev-parse", "HEAD", racine=racine).strip()
    base = _git("merge-base", run, amont, racine=racine).strip()
    message = _git("log", "-1", "--format=%B", run, racine=racine).strip()
    ajoutes = [f for f in _git("diff", "--no-renames", "--diff-filter=A", "--name-only",
                               "-z", base, run, racine=racine).split("\0") if f]
    lus = {c: (_json_a(base, c, racine) or [], _json_a(run, c, racine),
               _json_a(amont, c, racine)) for c in PAR_SLUG + JOURNAUX}
    retires = {x.get("slug") for x in _json_a(amont, "data/retirements.json", racine) or []}

    _git("reset", "--hard", amont, racine=racine)
    poses = []
    for f in ajoutes:
        if (racine / f).exists() or Path(f).stem in retires:
            continue  # main l'a déjà, ou l'a retiré : main gagne
        _git("checkout", run, "--", f, racine=racine)
        poses.append(f)
    for c in PAR_SLUG + JOURNAUX:
        b, r, m = lus[c]
        if r is None or m is None:
            continue
        final = (fusionner_par_slug(b, r, m, retires) if c in PAR_SLUG
                 else fusionner_journal(r, m))
        if final != m:
            (racine / c).write_text(json.dumps(final, ensure_ascii=False, indent=2),
                                    encoding="utf-8")
    if reconstruire:
        r = subprocess.run([sys.executable, "scripts/pipeline.py", "--rebuild"], cwd=racine)
        if r.returncode:
            # Les données sont justes ; le déploiement reconstruit de toute façon.
            print("::warning::Reconstruction en échec après fusion, données conservées.")
        # La reconstruction remet des dates artificielles dans le flux et le plan du site. Le run normal les
        # corrige à la fin (run_pipeline_v3) ; la fusion l'oubliait, et deux tests passaient au rouge (01/01).
        for s in ("normalize_sitemap_lastmod.py", "normalize_feed_pubdates.py"):
            if subprocess.run([sys.executable, f"scripts/{s}"], cwd=racine).returncode:
                print(f"::warning::{s} en échec après fusion ; le déploiement le refait.")
    _git("add", "-A", racine=racine)
    if _git("diff", "--cached", "--name-only", racine=racine).strip():
        _git("commit", "-m", message, racine=racine)
    slugs = [Path(f).stem for f in poses if f.startswith("articles/") and f.endswith(".html")]
    print(f"[FUSION] posé sur {amont} : {len(slugs)} brève(s) ajoutée(s) {slugs}")
    return slugs


if __name__ == "__main__":
    # `reset --hard` : réservé au robot, jamais lancé par mégarde sur un poste.
    if os.environ.get("GITHUB_ACTIONS") != "true":
        sys.exit("fusion_publication.py ne se lance que dans GitHub Actions.")
    fusionner()
