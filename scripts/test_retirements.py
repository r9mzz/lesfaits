# -*- coding: utf-8 -*-
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from apply_retirements import apply_retirements  # noqa: E402


class RetirementTests(unittest.TestCase):
    def test_retrait_pour_erreur_sans_redirection(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "data").mkdir()
            (root / "articles").mkdir()
            articles = [{"slug": "faux", "titre": "Faux"}, {"slug": "bon", "titre": "Bon"}]
            for name in ("articles.json", "search.json"):
                (root / "data" / name).write_text(json.dumps(articles), encoding="utf-8")
            (root / "data" / "retirements.json").write_text(json.dumps([{
                "slug": "faux", "type": "erreur", "date": "2026-11-10",
                "reason": "Date et vaisseau du retour inexacts.",
            }]), encoding="utf-8")
            (root / "articles" / "faux.html").write_text("texte faux", encoding="utf-8")
            apply_retirements(root)
            kept = json.loads((root / "data" / "articles.json").read_text(encoding="utf-8"))
            self.assertEqual(["bon"], [a["slug"] for a in kept])
            stub = (root / "articles" / "faux.html").read_text(encoding="utf-8")
            self.assertIn("Cet article a été retiré", stub)
            self.assertIn("Date et vaisseau du retour inexacts.", stub)
            self.assertIn('content="noindex, follow"', stub)
            self.assertNotIn("http-equiv=\"refresh\"", stub)
            self.assertNotIn("texte faux", stub)

    def test_retrait_hors_charte_ne_dit_pas_inexact(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "data").mkdir()
            (root / "articles").mkdir()
            articles = [{"slug": "pub", "titre": "Pub"}, {"slug": "bon", "titre": "Bon"}]
            for name in ("articles.json", "search.json"):
                (root / "data" / name).write_text(json.dumps(articles), encoding="utf-8")
            (root / "data" / "retirements.json").write_text(json.dumps([{
                "slug": "pub", "type": "hors_charte", "date": "2026-12-06",
                "reason": "Communication de marque.",
            }]), encoding="utf-8")
            (root / "articles" / "pub.html").write_text("texte pub", encoding="utf-8")
            apply_retirements(root)
            kept = json.loads((root / "data" / "articles.json").read_text(encoding="utf-8"))
            self.assertEqual(["bon"], [a["slug"] for a in kept])
            stub = (root / "articles" / "pub.html").read_text(encoding="utf-8")
            self.assertIn("Cet article a été retiré", stub)
            self.assertIn("charte éditoriale", stub)
            self.assertNotIn("inexactes", stub)
            self.assertIn("Communication de marque.", stub)
            self.assertNotIn("http-equiv=\"refresh\"", stub)
            self.assertNotIn("texte pub", stub)

    def test_consolidation_filters_indexes_and_writes_redirect(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "data").mkdir()
            (root / "articles").mkdir()
            articles = [
                {"slug": "old", "titre": "Ancienne version"},
                {"slug": "best", "titre": "Version complète"},
                {"slug": "other", "titre": "Autre sujet"},
            ]
            (root / "data" / "articles.json").write_text(
                json.dumps(articles, ensure_ascii=False), encoding="utf-8"
            )
            (root / "data" / "search.json").write_text(
                json.dumps(articles, ensure_ascii=False), encoding="utf-8"
            )
            (root / "data" / "pending_x_posts.txt").write_text("old\nother\n", encoding="utf-8")
            (root / "data" / "retirements.json").write_text(json.dumps([{
                "slug": "old", "redirect_to": "best", "date": "2026-08-06",
                "reason": "Doublon consolidé.",
            }]), encoding="utf-8")
            (root / "articles" / "old.html").write_text("ancien", encoding="utf-8")
            (root / "articles" / "best.html").write_text("cible", encoding="utf-8")

            result = apply_retirements(root)
            self.assertTrue(result["changed"])
            kept = json.loads((root / "data" / "articles.json").read_text(encoding="utf-8"))
            self.assertEqual(["best", "other"], [a["slug"] for a in kept])
            search = json.loads((root / "data" / "search.json").read_text(encoding="utf-8"))
            self.assertNotIn("old", [a["slug"] for a in search])
            self.assertEqual("other\n", (root / "data" / "pending_x_posts.txt").read_text(encoding="utf-8"))

            stub = (root / "articles" / "old.html").read_text(encoding="utf-8")
            self.assertIn('content="noindex, follow"', stub)
            self.assertIn('/articles/best.html', stub)
            self.assertIn("Version complète", stub)
            self.assertEqual("cible", (root / "articles" / "best.html").read_text(encoding="utf-8"))

            second = apply_retirements(root)
            self.assertFalse(second["changed"])

    def test_target_must_exist(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "data").mkdir()
            (root / "articles").mkdir()
            (root / "data" / "articles.json").write_text("[]", encoding="utf-8")
            (root / "data" / "retirements.json").write_text(json.dumps([{
                "slug": "old", "redirect_to": "missing"
            }]), encoding="utf-8")
            with self.assertRaises(ValueError):
                apply_retirements(root)

    def test_retirement_cycle_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "data").mkdir()
            (root / "articles").mkdir()
            (root / "data" / "articles.json").write_text(json.dumps([
                {"slug": "a", "titre": "A"}, {"slug": "b", "titre": "B"}
            ]), encoding="utf-8")
            (root / "data" / "retirements.json").write_text(json.dumps([
                {"slug": "a", "redirect_to": "b"},
                {"slug": "b", "redirect_to": "a"},
            ]), encoding="utf-8")
            with self.assertRaises(ValueError):
                apply_retirements(root)

    def test_le_robot_remet_les_vraies_dates(self):
        """24/12 : son rebuild datait tout du jour dans feed.xml et sitemap.xml."""
        robot = (Path(__file__).resolve().parent.parent / ".github" / "workflows"
                 / "retirements-sync.yml").read_text(encoding="utf-8")
        for script in ("normalize_sitemap_lastmod.py", "normalize_feed_pubdates.py"):
            self.assertLess(robot.index("--rebuild"), robot.index(f"python scripts/{script}"))
            self.assertLess(robot.index(f"python scripts/{script}"), robot.index("git commit"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
