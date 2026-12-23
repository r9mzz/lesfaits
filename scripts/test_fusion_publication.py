# -*- coding: utf-8 -*-
"""Un run et une correction à la main en même temps : rien ne se perd, et aucun
marqueur de conflit n'arrive dans les pages (23/12, 176 articles abîmés)."""
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE / "scripts"))
import fusion_publication as fp  # noqa: E402

MARQUEUR = re.compile(r"^(?:<{7} |>{7} )", re.M)


def git(d, *a):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t.t",
                           "-c", "core.autocrlf=false", *a],
                          cwd=d, check=True, capture_output=True, text=True, encoding="utf-8").stdout


def ecrire(d, f, contenu):
    p = Path(d) / f
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(contenu if isinstance(contenu, str)
                 else json.dumps(contenu, ensure_ascii=False, indent=2), encoding="utf-8")


def lire(d, f):
    return json.loads((Path(d) / f).read_text(encoding="utf-8"))


with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as t:
    t = Path(t)
    git(t, "init", "-q", "--bare", "-b", "main", "amont.git")
    git(t, "clone", "-q", "amont.git", "robot")
    robot, moi = t / "robot", t / "moi"
    git(robot, "checkout", "-q", "-B", "main")
    for k, v in (("user.name", "bot"), ("user.email", "b@b.b"), ("core.autocrlf", "false")):
        git(robot, "config", k, v)
    e = lambda s, titre: {"slug": s, "titre": titre}  # noqa: E731
    ecrire(robot, "data/articles.json", [e("a", "A"), e("b", "B"), e("c", "C")])
    ecrire(robot, "data/search.json", [e("a", "A"), e("b", "B"), e("c", "C")])
    ecrire(robot, "data/verification_log.json", [{"slug": "a", "n": 1}])
    ecrire(robot, "data/retirements.json", [])
    for s in "abc":
        ecrire(robot, f"articles/{s}.html", f"<p>{s}</p>\nliens : anciens\n")
    git(robot, "add", "-A"); git(robot, "commit", "-qm", "base"); git(robot, "push", "-q", "origin", "main")
    git(t, "clone", "-q", "amont.git", "moi")
    # Le robot travaille sur une copie sans historique (checkout fetch-depth: 1).
    robot = t / "robot1"
    git(t, "clone", "-q", "--depth", "1", (t / "amont.git").as_uri(), "robot1")
    for k, v in (("user.name", "bot"), ("user.email", "b@b.b"), ("core.autocrlf", "false")):
        git(robot, "config", k, v)

    # Pendant le run : je corrige « a », je retire « c », et un autre run publie « d ».
    ecrire(moi, "data/articles.json", [e("d", "D"), e("a", "A corrigé"), e("b", "B")])
    ecrire(moi, "data/search.json", [e("d", "D"), e("a", "A corrigé"), e("b", "B")])
    ecrire(moi, "data/verification_log.json", [{"slug": "a", "n": 1}, {"slug": "d", "n": 1}])
    ecrire(moi, "data/retirements.json", [{"slug": "c"}])
    for s in "abd":
        ecrire(moi, f"articles/{s}.html", f"<p>{s} corrigé</p>\nliens : d\n")
    (moi / "articles/c.html").unlink()
    git(moi, "add", "-A"); git(moi, "commit", "-qm", "corrections"); git(moi, "push", "-q", "origin", "main")

    # Le run publie « e » et touche toutes les pages, « b » compris.
    ecrire(robot, "data/articles.json", [e("e", "E"), e("a", "A"), e("b", "B bis"), e("c", "C")])
    ecrire(robot, "data/search.json", [e("e", "E"), e("a", "A"), e("b", "B bis"), e("c", "C")])
    ecrire(robot, "data/verification_log.json", [{"slug": "a", "n": 1}, {"slug": "e", "n": 2}])
    for s in "abce":
        ecrire(robot, f"articles/{s}.html", f"<p>{s}</p>\nliens : e\n")
    ecrire(robot, "assets/images/e.jpg", "image")
    git(robot, "add", "-A"); git(robot, "commit", "-qm", "✦ draft 1 nouveau(x) article(s)")
    git(robot, "fetch", "-q", "origin", "main")

    assert fp.fusionner(robot, "origin/main", reconstruire=False) == ["e"]
    git(robot, "push", "-q", "origin", "HEAD:main")
    git(moi, "pull", "-q", "--ff-only")

    pour = lire(moi, "data/articles.json")
    assert [x["slug"] for x in pour] == ["e", "d", "a", "b"], pour  # rien de perdu, « c » reste retiré
    titres = {x["slug"]: x["titre"] for x in pour}
    assert titres["a"] == "A corrigé", "la correction à la main doit survivre"
    assert titres["b"] == "B bis"
    assert [x["slug"] for x in lire(moi, "data/search.json")] == ["e", "d", "a", "b"]
    assert [x["slug"] for x in lire(moi, "data/verification_log.json")] == ["a", "d", "e"]
    assert "corrigé" in (moi / "articles/a.html").read_text(encoding="utf-8")
    assert (moi / "articles/e.html").exists() and (moi / "assets/images/e.jpg").exists()
    assert not (moi / "articles/c.html").exists()
    for p in moi.rglob("*.html"):
        assert not MARQUEUR.search(p.read_text(encoding="utf-8")), p
    assert git(moi, "log", "-1", "--format=%s").strip() == "✦ draft 1 nouveau(x) article(s)"

# Le workflow passe par cette fusion, plus par un rebase aux conflits devinés.
wf = (RACINE / ".github/workflows/pipeline.yml").read_text(encoding="utf-8")
assert "python scripts/fusion_publication.py" in wf
assert "checkout --ours" not in wf and "rebase --continue" not in wf
# Aucune page suivie ne contient de marqueur, et le déploiement le refuserait.
abimees = [p.name for p in [*RACINE.glob("*.html"), *RACINE.glob("articles/*.html"),
                            *RACINE.glob("categories/*.html")]
           if MARQUEUR.search(p.read_text(encoding="utf-8", errors="replace"))]
assert not abimees, abimees[:5]
assert "<{7}" in (RACINE / "scripts/check_seo.py").read_text(encoding="utf-8")
print("OK test_fusion_publication")
