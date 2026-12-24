"""Relecture du 24/12 : citation déformée, « vendredi 26 décembre » un samedi,
chapeaux sans date, trêve commerciale classée en Tech, deux brèves justes refusées
pour « chronologie contradictoire »."""
import ast
import json
import os
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("GROQ_API_KEY", "test")
import controles_texte as C
import editorial_quality as EQ
import pipeline as P

J = date(2026, 12, 24)  # jeudi
TEXTE = ("Le maire a déclaré que la ville « prendra les mesures nécessaires » pour ses habitants. "
         "« Je reste fidèle à mes convictions », a-t-il ajouté mercredi devant la presse locale. "
         "Le conseil municipal doit se réunir en janvier pour voter le budget de la commune. ") * 2


def test_citation_exacte_ou_non():
    s = [C.norme(TEXTE)]
    assert C.citations_inexactes("Elle « prendra les mesures nécessaires ».", s) == []
    assert C.citations_inexactes("Elle « prendra […] nécessaires ».", s) == []
    assert C.citations_inexactes("Elle « prendra des mesures fortes ».", s) == ["prendra des mesures fortes"]
    assert C.citations_inexactes("Le « budget ».", s) == [], "un mot seul : un terme, pas une citation"
    assert C.citations_inexactes("Elle « prendra des mesures fortes ».", []) == [], "rien à comparer"


def test_discours_indirect():
    assert C.sans_guillemets("Il reste fidèle « à ses convictions ».", "à ses convictions") == \
        "Il reste fidèle à ses convictions."
    assert C.sans_guillemets("Il a dit : « la ville paiera tout ».", "la ville paiera tout") is None
    assert C.sans_guillemets("« Je paierai tout », dit-il.", "Je paierai tout") is None


def test_l_ancrage_applique_les_deux_regles():
    src = [{"url": "https://exemple.fr/a", "title": "Conseil municipal", "snippet": TEXTE}]

    def ancre(faits):
        art = {"titre": "Le maire et la ville", "resume": ["La ville prendra les mesures nécessaires pour ses habitants."],
               "corps": {"faits": faits}, "sources": [{"url": "https://exemple.fr/a"}]}
        P.ancrer_article(art, src)
        return art["corps"]["faits"]
    assert "« prendra les mesures nécessaires »" in ancre("Le maire a déclaré que la ville « prendra les mesures nécessaires » pour ses habitants.")
    r = ancre("Le maire a déclaré que la ville « prendra les mesures pour ses habitants ».")
    assert "prendra les mesures" in r and "«" not in r
    # La phrase coupée après un guillemet, avant une majuscule, restait à moitié.
    r = ancre("Le maire a dit que « prendra les mesures nécessaires » Conseil municipal en janvier.")
    assert r.count("Conseil") == r.count("maire")


def test_jour_et_date():
    assert C.jours_faux("jusqu’au vendredi 26 décembre", J) == ["vendredi 26 décembre"]
    assert C.jours_faux("jeudi 24 décembre et vendredi 1er janvier", J) == []
    assert C.jours_faux("mardi 22 décembre 2026", J) == []
    assert C.jours_faux("le 26 décembre", J) == []


def test_repere_de_temps():
    assert C.sans_repere_de_temps("La Chine a notifié trois cas à l’OMS.")
    for ok in ("annoncé mardi", "le 2 décembre", "en novembre", "ce matin", "depuis 2026"):
        assert not C.sans_repere_de_temps(f"La Chine a notifié trois cas, {ok}."), ok


def test_chronologie_seulement_le_vrai_defaut():
    f = EQ.fait_attendu_puis_accompli
    assert f("La fusée devait s’écraser mercredi. Elle a percuté la Lune à 8 heures.", J)
    assert not f("La fusée devait s’écraser mercredi, puis elle a percuté la Lune.", J)
    # Les deux brèves refusées à tort le 24/12.
    assert not f("L’annonce a été faite mercredi. La précédente prolongation devait expirer le 10 janvier. "
                 "Elle a été signée à Pékin.", J)
    assert not f("Des centaines de marines doivent être déployés dans les prochains jours. Le Pentagone a "
                 "par ailleurs multiplié les vols. Le président a dénoncé une agression.", J)
    assert not f("Trois magistrats devaient arriver lundi. La présidente a annoncé un soutien.", J)


def test_chronologie_mesuree_sur_le_corpus():
    racine = Path(__file__).resolve().parent.parent
    touches, n = [], 0
    for meta in json.loads((racine / "data" / "articles.json").read_text(encoding="utf-8")):
        page = racine / "articles" / f"{meta['slug']}.html"
        if page.is_file():
            n += 1
            a = EQ.parse_article(page)
            if a and EQ.fait_attendu_puis_accompli(a.lead + " " + a.facts, J):
                touches.append(meta["slug"])
    assert n > 100 and len(touches) <= n // 50, touches


def test_rubrique_donnee_par_le_titre():
    tete = P._scores_categories("États-Unis et Chine prolongent leur trêve douanière Les droits de douane "
                                "restent suspendus, a annoncé le Trésor américain")
    assert max(tete, key=tete.get) == "economie" and tete["economie"] >= P.SCORE_CATEGORIE_MIN, tete


def test_branche_dans_la_generation():
    src = Path(P.__file__).read_text(encoding="utf-8")
    g = next(n for n in ast.parse(src).body if isinstance(n, ast.FunctionDef) and n.name == "generer_article")
    appels = [k.arg for n in ast.walk(g) if isinstance(n, ast.Call) for k in n.keywords]
    assert "precision_feedback" in appels
    assert "20. DATE :" in P.SYSTEM_PROMPT_BREVE and "19. CITATIONS :" in P.SYSTEM_PROMPT_BREVE


if __name__ == "__main__":
    for nom, f in list(globals().items()):
        if nom.startswith("test_") and callable(f):
            f()
            print("OK", nom)
