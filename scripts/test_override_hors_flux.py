# -*- coding: utf-8 -*-
"""Régression 18/12 : un article à heure canonique sorti du flux RSS (qui ne garde
que les 20 derniers textes) ne doit pas faire échouer le run.

Le run du 18/12 16h a généré 2 brèves, en a admis une (ANSM / Mounjaro), puis
`repair_publication_time_overrides.apply` a levé « pubDate RSS non canonique » :
l'article du 14/08 venait de sortir du flux. Job en échec, rien commité, brève
perdue. Bord conservé : présent dans le flux avec une MAUVAISE date, il lève.
"""
import re
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import repair_publication_time_overrides as R  # noqa: E402

slug = next(iter(R.OVERRIDES))
with tempfile.TemporaryDirectory() as d:
    d = Path(d)
    for rel in ("articles/%s.html" % slug, "data/articles.json", "data/search.json", "feed.xml"):
        (d / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / rel, d / rel)
    (d / "categories").mkdir()
    R.apply(d)  # remet l'état canonique

    # 1) l'article sort du flux → aucune exception
    feed = (d / "feed.xml").read_text(encoding="utf-8")
    sans = re.sub(r"<item>(?:(?!</item>).)*?/articles/%s\.html.*?</item>" % re.escape(slug), "", feed, flags=re.S)
    assert "/articles/%s.html" % slug not in sans
    (d / "feed.xml").write_text(sans, encoding="utf-8")
    R.apply(d, check=True)
    R.apply(d)

    # 2) présent avec une date fausse en mode contrôle → lève toujours
    # L'article finit par quitter le vrai flux (22/12) : on l'y remet, sinon ce
    # test ne contrôle plus rien et échoue selon l'actualité du jour.
    if "/articles/%s.html" % slug not in feed:
        feed = feed.replace("<item>", "<item><title>x</title><link>https://lesfaits.info/articles/%s.html"
                            "</link><pubDate>x</pubDate></item><item>" % slug, 1)
    faux = re.sub(r"(<item>(?:(?!</item>).)*?/articles/%s\.html.*?<pubDate>).*?(</pubDate>)" % re.escape(slug),
                  r"\1Mon, 01 Jan 2024 00:00:00 GMT\2", feed, flags=re.S)
    (d / "feed.xml").write_text(faux, encoding="utf-8")
    try:
        R.apply(d, check=True)
    except RuntimeError as e:
        assert "pubDate RSS non canonique" in str(e)
    else:
        raise AssertionError("une date RSS fausse doit toujours être refusée")

print("OK — article sorti du flux toléré, date RSS fausse toujours refusée")
