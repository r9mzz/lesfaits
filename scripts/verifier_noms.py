"""Bloque un nom qui n'existe pas, ou lu avant d'avoir une valeur : le run planterait.

Vérifie les scripts ET la source préparée que `run_pipeline_v3.py` exécute vraiment.
25/12 : pyflakes signalait la panne (« referenced before assignment »), mais le filtre
ne gardait que « undefined name ». Trois runs sans une brève. Les autres avertissements
(import inutilisé…) sont sans effet à l'exécution.

    python scripts/verifier_noms.py        # sort en erreur s'il trouve quelque chose
"""
import contextlib
import io
import os
import sys
from pathlib import Path

from pyflakes import checker, messages as M
import ast

DOSSIER = Path(__file__).resolve().parent
GRAVES = (M.UndefinedName, M.UndefinedLocal, M.UndefinedExport)


def defauts(source: str, nom: str) -> list[str]:
    arbre = ast.parse(source, filename=nom)
    return [str(m) for m in checker.Checker(arbre, filename=nom).messages if isinstance(m, GRAVES)]


def source_preparee() -> str:
    os.environ.setdefault("GROQ_API_KEY", "test")
    os.environ.setdefault("LLM_SKIP_ACCESS_PROBE", "1")
    sys.path.insert(0, str(DOSSIER))
    import run_pipeline_v3
    with contextlib.redirect_stdout(io.StringIO()):
        return run_pipeline_v3._prepared_pipeline_source_v3()


def main() -> int:
    trouves = []
    for chemin in sorted(DOSSIER.glob("*.py")):
        trouves += defauts(chemin.read_text(encoding="utf-8-sig"), f"scripts/{chemin.name}")
    trouves += defauts(source_preparee(), "source préparée du runtime")
    for t in trouves:
        print(f"::error::{t}")
    print(f"{len(trouves)} nom(s) indéfini(s) ou lu(s) trop tôt")
    return 1 if trouves else 0


if __name__ == "__main__":
    sys.exit(main())
