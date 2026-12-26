"""Relecture du 25/12 : 19 brèves corrigées à la main. Phrase coupée après « J. »,
chapeaux sans date parce que « 24 décembre » comptait comme un chiffre inventé,
« ne pas vetter la loi », un bilan annoncé par le seul titre, trois rubriques fausses."""
import os
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("GROQ_API_KEY", "test")
import controles_texte as C
import dates_sources as D
import pipeline as P

J = date(2026, 12, 25)  # vendredi


def test_une_initiale_ne_finit_pas_la_phrase():
    c = C.couper_phrases
    assert c("Les positions de J. K. Rowling divisent. Des fans hésitent.") == [
        "Les positions de J. K. Rowling divisent.", "Des fans hésitent."]
    assert len(c("Donald J. Trump a signé avec M. Macron et le Dr. House.")) == 1
    assert len(c("Il manque de vitamine D. Le médecin l'a dit.")) == 2
    assert len(c("Elle a contracté l'hépatite B. Elle est guérie.")) == 2
    assert c("Une. Deux ! Trois ?") == ["Une.", "Deux !", "Trois ?"] and c("") == [""] and c(None) == [""]


def test_une_date_se_prouve_par_le_jour_ou_par_ecrit():
    t = [("la loi a été adoptée jeudi par le congrès.", date(2026, 12, 25))]
    assert D.date_prouvee(date(2026, 12, 24), t)
    assert not D.date_prouvee(date(2026, 12, 23), t), "mercredi n'est écrit nulle part"
    assert not D.date_prouvee(date(2026, 12, 31), t), "un jeudi à venir doit être écrit"
    assert not D.date_prouvee(date(2026, 12, 17), t), "le jeudi d'avant"
    assert not D.date_prouvee(date(2026, 12, 24), [("jeudi prochain", date(2026, 12, 25))])
    assert not D.date_prouvee(date(2026, 12, 24), [("adoptée jeudi", None)]), "parution inconnue"
    assert D.date_prouvee(date(2027, 1, 4), [("à partir du 4 janvier", J)])
    assert not D.date_prouvee(date(2026, 12, 24), [("le 24 décembre 2025", J)])
    assert not D.date_prouvee(date(2026, 12, 4), [("le 24 décembre", J)])


def test_seule_la_date_prouvee_echappe_au_controle_des_chiffres():
    t = [("le bilan annoncé jeudi est de 115 morts.", J)]
    s = D.sans_dates_prouvees("Le 24 décembre 2026, 120 morts.", t, J)
    assert "24" not in s and "2026" not in s and "120" in s
    assert "31" in D.sans_dates_prouvees("Le 31 décembre 2026.", t, J)
    s = D.sans_dates_prouvees("Dans la nuit du 23 au 24 décembre 2026.", t, J)
    assert "23" in s, "la moitié non prouvée reste contrôlée"
    assert D.dates_prouvees("Le jeudi 24 décembre et le 31 décembre", t, J) == ["jeudi 24 décembre"]


SRC = [{"url": "https://exemple.fr/monde/2026/12/25/puces", "title": "Exportations de puces",
        "snippet": ("Donald Trump a annoncé jeudi qu'il ne mettrait pas son veto à la loi adoptée par le Congrès "
                    "sur les exportations de puces américaines vers la Chine. ") * 5,
        "date": "2026-12-25"}]
FAITS = "Donald Trump ne mettra pas son veto à la loi adoptée par le Congrès sur les exportations de puces."


def _art(chapeau, faits=FAITS, titre="Trump laisse passer la loi sur les exportations de puces"):
    return {"titre": titre, "resume": [chapeau], "corps": {"faits": faits}, "sources": []}


def _fige(monkey=J):
    class _D(P.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(monkey.year, monkey.month, monkey.day, 12, tzinfo=tz)
    P.datetime = _D


def test_l_ancrage_garde_le_chapeau_date():
    vrai = P.datetime
    try:
        _fige()
        bon = ("Donald Trump a annoncé le 24 décembre 2026 qu'il ne mettrait pas son veto à la loi "
               "adoptée par le Congrès sur les exportations de puces.")
        art = _art(bon)
        P.ancrer_article(art, SRC)
        assert art["resume"], "« jeudi » dans un article du 25 prouve le 24"
        for faux in (bon.replace("24 décembre", "22 décembre"),
                     bon.replace("exportations de puces", "exportations de 37 puces")):
            art = _art(faux)
            P.ancrer_article(art, SRC)
            assert not art["resume"], faux
    finally:
        P.datetime = vrai


def test_le_chapeau_de_secours_dit_quand():
    vrai = P.datetime
    vus = []
    sans = "Donald Trump ne mettra pas son veto à la loi adoptée par le Congrès sur les exportations de puces."
    avec = "Donald Trump a annoncé le 24 décembre 2026 ne pas mettre son veto à la loi sur les exportations de puces."
    try:
        _fige()
        retire = "Le 24 décembre 2026, Donald Trump a affolé 37 marchés."
        r = P.chapeau_de_secours(_art(""), SRC, retire=retire, appel=lambda m: vus.append(m) or avec)
        assert r == avec and "DATE : 24 décembre 2026" in vus[0][1]["content"]
        assert P.chapeau_de_secours(_art(""), SRC, retire=retire, appel=lambda m: sans) == "", "brève sans date"
        titre = "Trump laisse passer 115 exportations de puces"
        vus.clear()
        assert P.chapeau_de_secours(_art("", titre=titre), SRC, retire=retire,
                                    appel=lambda m: vus.append(m) or avec) == "", "115 n'est que dans le titre"
        assert "CHIFFRE : 115" in vus[0][1]["content"] and "CHIFFRE" not in vus[1][1]["content"]
    finally:
        P.datetime = vrai


def test_mots_inventes_dans_le_titre():
    src = ["Le drone a survolé la mégabassine de Sainte-Soline"]
    assert C._lexique(), "pyspellchecker manque : le contrôle ne ferait rien"
    assert C.mots_inventes("Trump annonce ne pas vetter la loi", src) == ["vetter"]
    assert C.mots_inventes("Bethléem celebrate Noël", src) == ["celebrate"]
    for juste in ("Un drone au-dessus de la mégabassine", "L'Iran au cœur des discussions",
                  "Le site amendes.gouv.fr suspendu", "Cessez-le-feu jusqu'à lundi"):
        assert C.mots_inventes(juste, src) == [], juste
    assert C.mots_inventes("Bethléem celebrate Noël", []) == [], "rien à comparer"


def test_chiffre_du_titre_repris_dans_le_texte():
    a = C.chiffres_du_titre_absents
    assert a("Au moins 115 morts à Kinshasa", "Des pluies diluviennes") == ["115"]
    assert a("34 800 morts au Venezuela", "34\u202f800 décès") == []
    assert a("Le site suspendu le 24 décembre 2026", "Le site est suspendu") == []
    assert a("Budget 2027 : 8 mesures", "Le budget") == []


def test_une_nuit_va_d_un_jour_au_lendemain():
    n = C.nuits_impossibles
    assert n("dans la nuit du 21 au 24 décembre 2026") == ["nuit du 21 au 24"]
    assert n("la nuit du mardi 22 au mercredi 23 décembre") == [] == n("la nuit du 31 décembre au 1er janvier")
    t = [("dans la nuit de lundi à mardi puis de mercredi à jeudi", J)]
    assert "21" in D.sans_dates_prouvees("Dans la nuit du 21 au 24 décembre 2026.", t, J)
    assert "21" not in D.sans_dates_prouvees("Dans la nuit du 21 au 22 décembre 2026.", t, J)


def test_un_jeudi_n_est_pas_une_date():
    assert C.sans_repere_de_temps("Des soldats ont été tués lors d'affrontements survenus un jeudi au Tchad.")
    assert not C.sans_repere_de_temps("Des soldats ont été tués jeudi au Tchad.")
    assert not C.sans_repere_de_temps("Un jeudi 24 décembre meurtrier au Tchad.")


def test_rubriques():
    s = P._scores_categories
    assert s("La série Harry Potter diffusée malgré une demande refusée")["science"] == 0
    assert s("Une fusée décolle")["science"] >= 3
    t = s("Un drone russe frappe le siège du CICR à Kyiv, au moins six morts dans la ville")
    assert max(t, key=t.get) == "societe"
    assert s("Un drone livre des colis à Lyon")["tech"] >= 3
    assert s("Accord avec le laboratoire", faibles=False)["science"] == 0


if __name__ == "__main__":
    for nom, f in list(globals().items()):
        if nom.startswith("test_") and callable(f):
            f()
            print("OK", nom)
