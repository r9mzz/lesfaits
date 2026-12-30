# -*- coding: utf-8 -*-
"""Mesures du 13/12 : ce que le pipeline lit vraiment, et à qui il attribue
ses chiffres. MESURES SEULES — ce test verrouille d'abord qu'elles ne changent
aucune valeur renvoyée, puis qu'elles comptent juste.

Importe les fonctions RÉELLES de pipeline.py, jamais une copie.
"""
from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import requests  # noqa: E402

import pipeline as P  # noqa: E402


class _Rep:
    def __init__(self, status=200, text="", ctype="text/html", content=b""):
        self.status_code, self.text, self.content = status, text, content
        self.headers = {"Content-Type": ctype}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.exceptions.HTTPError(str(self.status_code))


LONG = "<html><body><article>" + ("Un fait vérifiable. " * 60) + "</article></body></html>"


def _lire(url, rep=None, exc=None):
    P._STATS_LECTURE.clear()
    with mock.patch.object(P.requests, "get", side_effect=exc, return_value=rep):
        out = P.fetch_full_content(url)
    return out, Counter(P._STATS_LECTURE)


def test_presse_protegee_comptee_sans_reseau():
    with mock.patch.object(P.requests, "get") as get:
        P._STATS_LECTURE.clear()
        assert P.fetch_full_content("https://www.lemonde.fr/x.html") == ""
        get.assert_not_called()
    assert P._STATS_LECTURE["presse_protegee"] == 1


def test_lecture_reussie_inchangee_et_comptee():
    out, c = _lire("https://www.insee.fr/a", rep=_Rep(text=LONG))
    assert out.startswith("Un fait vérifiable.") and len(out) > 500
    assert c == Counter({"lue": 1})


def test_blocage_http_rend_vide_et_garde_le_code():
    out, c = _lire("https://www.example.gouv.fr/a", rep=_Rep(status=403))
    assert out == ""
    assert c == Counter({"http_403": 1})


def test_delai_depasse():
    out, c = _lire("https://lent.fr/a", exc=requests.exceptions.Timeout())
    assert out == "" and c == Counter({"delai_depasse": 1})


def test_autre_erreur():
    out, c = _lire("https://x.fr/a", exc=requests.exceptions.ConnectionError())
    assert out == "" and c == Counter({"erreur_ConnectionError": 1})


def test_page_vide_rendue_telle_quelle():
    out, c = _lire("https://spa.fr/a", rep=_Rep(text="<html><body><div id=app></div></body></html>"))
    assert out == "" and c == Counter({"vide_ou_courte": 1})


def test_resume_lecture():
    av = Counter({"lue": 2})
    ap = Counter({"lue": 5, "presse_protegee": 4, "http_403": 2, "vide_ou_courte": 1})
    txt = P._resume_lecture(av, ap)
    assert txt.startswith("10 lecture(s)")
    assert "3 lue(s)" in txt and "4 presse protégée" in txt
    assert "2 bloquée(s) (http_403×2)" in txt


def test_vision_du_juge():
    fen = [{"snippet": "x" * 900}, {"snippet": "Titre seul", "_meme_fait": True},
           {"snippet": "y" * 900, "_reprise_veille": True}, {"snippet": ""}]
    v = P._vision_du_juge(fen)
    assert v == {"jugees": 4, "courtes": 2, "meme_fait": 2, "courtes_meme_fait": 1}


EXTRAITS = {
    "France 24": "La banquise arctique a atteint 13,8 millions de km2 en mars.",
    "Le Monde": "Le recul atteint 24 % selon les relevés du NSIDC.",
}


def test_chiffre_pris_dans_une_autre_source():
    r = P._attribution_chiffres("Selon France 24, le recul atteint 24 %.",
                                EXTRAITS, list(EXTRAITS.values()))
    assert r["nommees"] == ["France 24"]
    assert r["hors_source_nommee"] == ["24"] and r["introuvables"] == []


def test_chiffre_porte_par_la_source_nommee():
    r = P._attribution_chiffres("Selon France 24, la banquise a atteint 13,8 millions de km2.",
                                EXTRAITS, list(EXTRAITS.values()))
    assert r["hors_source_nommee"] == []


def test_chiffre_introuvable_partout():
    r = P._attribution_chiffres("D'après Le Monde, 31 % des relevés manquent.",
                                EXTRAITS, list(EXTRAITS.values()))
    assert r["hors_source_nommee"] == ["31"] and r["introuvables"] == ["31"]


def test_pas_de_nom_ou_pas_de_chiffre():
    vals = list(EXTRAITS.values())
    assert P._attribution_chiffres("Le recul atteint 24 %.", EXTRAITS, vals) is None
    assert P._attribution_chiffres("Selon Le Monde, la banquise recule.", EXTRAITS, vals) is None


def test_le_monde_entier_n_est_pas_le_monde():
    r = P._attribution_chiffres("Dans le monde entier, 31 % des relevés manquent.",
                                EXTRAITS, list(EXTRAITS.values()))
    assert r is None


def test_ancrage_inchange_avec_la_mesure():
    art = {"slug": "t", "titre": "T", "resume": "Selon France 24, la banquise a atteint 13,8 millions de km2.",
           "corps": {"faits": "Selon France 24, le recul atteint 24 %.", "contexte": "", "nuances": ""},
           "sources": []}
    srcs = [{"url": "https://www.france24.com/a", "snippet": EXTRAITS["France 24"] * 6},
            {"url": "https://www.lemonde.fr/b", "snippet": EXTRAITS["Le Monde"] * 6}]
    import copy
    resultats = []
    for actif in (False, True):
        a = copy.deepcopy(art)
        with mock.patch.object(P, "ANCRAGE_MESURE", actif), \
             mock.patch.object(P, "_ancrage_mesure_fichier", return_value="/dev/null"):
            ok, journal = P.ancrer_article(a, copy.deepcopy(srcs))
        resultats.append((ok, journal, a["resume"], a["corps"]))
    assert resultats[0] == resultats[1]


# ── Correctifs de lecture du 13/12 (soir) ──────────────────────────────────

def test_url_sans_schema_reparee_ou_refusee():
    assert P._url_normalisee("https://a.fr/x") == "https://a.fr/x"
    assert P._url_normalisee("//a.fr/x") == "https://a.fr/x"
    assert P._url_normalisee("www.oecd.org/fr/rapport") == "https://www.oecd.org/fr/rapport"
    assert P._url_normalisee("tag:theconversation.com,2011:article/287822") == ""
    assert P._url_normalisee("") == ""
    assert P._url_normalisee("javascript:void(0)") == ""


def test_url_invalide_sans_reseau_et_comptee():
    with mock.patch.object(P.requests, "get") as get:
        P._STATS_LECTURE.clear()
        assert P.fetch_full_content("tag:theconversation.com,2011:article/1") == ""
        get.assert_not_called()
    assert P._STATS_LECTURE == Counter({"url_invalide": 1})


def test_url_sans_schema_lue_apres_reparation():
    P._STATS_LECTURE.clear()
    with mock.patch.object(P.requests, "get", return_value=_Rep(text=LONG)) as get:
        out = P.fetch_full_content("www.insee.fr/fr/statistiques/1")
    assert get.call_args[0][0] == "https://www.insee.fr/fr/statistiques/1"
    assert len(out) > 500 and P._STATS_LECTURE == Counter({"lue": 1})


def test_en_tetes_de_navigateur_envoyes():
    with mock.patch.object(P.requests, "get", return_value=_Rep(text=LONG)) as get:
        P.fetch_full_content("https://www.insee.fr/a")
    h = get.call_args.kwargs["headers"]
    assert "Accept" in h and h["Accept-Language"].startswith("fr")


def test_eurlex_vide_repli_cellar_une_seule_lecture():
    vide = _Rep(text="<html><title>Challenge</title><body></body></html>")
    P._STATS_LECTURE.clear(); P._STATS_REPLIS.clear()
    with mock.patch.object(P.requests, "get", side_effect=[vide, _Rep(text=LONG)]) as get:
        out = P.fetch_full_content(
            "https://eur-lex.europa.eu/legal-content/FR/TXT/?uri=CELEX:32024R1689")
    assert get.call_args_list[1][0][0].endswith("/resource/celex/32024R1689")
    assert len(out) > 500
    assert P._STATS_LECTURE == Counter({"lue": 1})          # une URL = une lecture
    assert P._STATS_REPLIS == Counter({"eurlex_via_cellar": 1})


def test_eurlex_deja_lisible_pas_de_repli():
    with mock.patch.object(P.requests, "get", return_value=_Rep(text=LONG)) as get:
        P.fetch_full_content("https://eur-lex.europa.eu/legal-content/FR/TXT/?uri=CELEX:32024R1689")
    assert get.call_count == 1


def test_pas_de_repli_hors_eurlex():
    vide = _Rep(text="<html><body>x</body></html>")
    with mock.patch.object(P.requests, "get", return_value=vide) as get:
        P.fetch_full_content("https://www.vie-publique.fr/eclairage/1?CELEX:32024R1689")
    assert get.call_count == 1


def test_echantillon_garde_titre_et_serveur():
    P._ECHANTILLONS_LECTURE.clear()
    r = _Rep(status=403, text="<title>Access Denied</title>")
    r.headers["Server"] = "AkamaiGHost"
    _lire("https://www.oecd.org/x", rep=r)
    ech = P._ECHANTILLONS_LECTURE[("oecd.org", "http_403")]
    assert "AkamaiGHost" in ech and "Access Denied" in ech


def test_atom_prend_le_lien_pas_l_identifiant():
    atom = (b'<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">'
            b'<entry><id>tag:theconversation.com,2011:article/1</id>'
            b'<title>Un titre</title>'
            b'<link rel="alternate" href="https://theconversation.com/un-titre-1"/>'
            b'<summary>Resume</summary><published>2026-12-13T10:00:00Z</published>'
            b'</entry></feed>')
    rep = _Rep(text=atom.decode(), ctype="application/atom+xml", content=atom)
    with mock.patch.object(P.requests, "get", return_value=rep):
        items = P.fetch_rss({"name": "The Conversation", "url": "https://theconversation.com/fr/articles.atom"})
    assert items and items[0]["url"] == "https://theconversation.com/un-titre-1"


# ── Recherche CELLAR (14/12) ───────────────────────────────────────────────

def test_cellar_ignore_sujet_non_europeen():
    with mock.patch.object(P.requests, "get") as get:
        assert P.chercher_documents_ue("Canicule : mortalité en hausse en juin") == []
        get.assert_not_called()


def test_cellar_eteint_par_variable():
    with mock.patch.dict(P.os.environ, {"CELLAR_RECHERCHE": "0"}), \
         mock.patch.object(P.requests, "get") as get:
        assert P.chercher_documents_ue("L'Union européenne taxe le tabac") == []
        get.assert_not_called()


def test_cellar_rend_des_candidats_eurlex():
    rep = _Rep(text="")
    rep.json = lambda: {"results": {"bindings": [
        {"celex": {"value": "32026D1948"}, "titre": {"value": "Décision#sur les emballages"}},
        {"celex": {"value": "bad value; DROP"}, "titre": {"value": "x"}}]}}
    with mock.patch.object(P.requests, "get", return_value=rep):
        out = P.chercher_documents_ue("Le Parlement européen adopte le règlement sur les emballages")
    assert [d["url"] for d in out] == [
        "https://eur-lex.europa.eu/legal-content/FR/TXT/?uri=CELEX:32026D1948"]
    assert out[0]["title"] == "Décision — sur les emballages"
    assert P.qualite_source(out[0]["url"]) == "primaire"


def test_cellar_erreur_ne_leve_jamais():
    for exc in (requests.exceptions.Timeout(), ValueError("json")):
        with mock.patch.object(P.requests, "get", side_effect=exc):
            assert P.chercher_documents_ue("Bruxelles adopte la directive tabac") == []
    with mock.patch.object(P.requests, "get", return_value=_Rep(status=503)):
        assert P.chercher_documents_ue("Bruxelles adopte la directive tabac") == []


def test_cellar_mots_sans_verbes_ni_generiques_accents_gardes():
    mots = P._mots_requete_ue("L'Union européenne adopte la fiscalité du tabac et du vapotage")
    assert mots == ["fiscalité", "tabac", "vapotage"]


def test_sous_seuil_mesure_sans_changer_le_tri(capsys=None):
    """[SOUS-SEUIL] relève les items écartés au score sans changer ce qui passe."""
    item = {"id": "x", "title": "Un titre banal sans rien", "url": "https://www.lemonde.fr/a",
            "content": "Un titre banal sans rien " + "mot " * 30, "date": ""}
    P._SOUS_SEUIL.clear()
    sortie = P.filtrer_et_classer([dict(item)], "Le Monde", set(), seuil_score=10_000)
    assert sortie == []                       # écarté, comme avant
    assert len(P._SOUS_SEUIL) == 1
    sc, titre, src, protegee, raisons = P._SOUS_SEUIL[0]
    assert titre == item["title"] and src == "Le Monde" and protegee is True
    P._SOUS_SEUIL.clear()
    sortie = P.filtrer_et_classer([dict(item)], "Le Monde", set(), seuil_score=-10_000)
    assert len(sortie) == 1 and P._SOUS_SEUIL == []   # retenu : rien relevé
    P._bilan_sous_seuil(0)                    # liste vide : silencieux, ne lève pas


def test_un_mot_commun_ne_retire_plus_de_points_deux_mots_rejettent():
    """14/12 : un seul mot commun avec un titre publié n'est qu'une information
    (60 % des items le prenaient) ; deux mots communs restent un doublon."""
    item = {"title": "Les chercheurs français mesurent la fonte des glaciers alpins",
            "content": "Les chercheurs français mesurent la fonte des glaciers alpins " + "x " * 50,
            "date": "", "url": ""}
    sans, _ = P.score_editorial(dict(item), "", set())
    un, r1 = P.score_editorial(dict(item), "", {"Un satellite français lancé depuis Kourou"})
    assert un == sans and any("sujet proche" in r for r in r1)
    deux, r2 = P.score_editorial(dict(item), "", {"La fonte des glaciers alpins s'accélère"})
    assert deux <= sans - 500 and any("très redondant" in r for r in r2)


def test_doublon_adresse_evenement_deja_citee():
    """15/12 : l'adresse de l'événement déjà citée par un article récent suffit
    (Alcoomètre « 6 années » / « six ans ») ; une page d'accueil ne suffit pas,
    et une adresse seulement présente dans les sources CANDIDATES non plus."""
    import editorial_quality as eq
    sauve = P._PUBLIES_RECENTS
    try:
        pub = "Alcoomètre : 2,3 millions de questionnaires en six ans"
        doc = "https://www.santepubliquefrance.fr/les-actualites/alcoometre-bilan-apres-6-annees"
        P._PUBLIES_RECENTS = [(pub, eq.significant_tokens(pub),
                               {eq._canonical_url(doc), eq._canonical_url("https://www.santepubliquefrance.fr/")})]
        rss = "Alcoomètre : bilan après 6 années d'utilisation par les Français"
        assert P._doublon_dun_publie(rss, [doc], url_evenement=doc) == pub
        # page d'accueil commune : pas un document précis
        assert P._doublon_dun_publie("Rougeole : hausse des cas", ["https://www.santepubliquefrance.fr/"],
                                     url_evenement="https://www.santepubliquefrance.fr/") is None
        # le document n'est qu'une source candidate, l'événement est ailleurs : règle des 2 mots
        assert P._doublon_dun_publie("Tabac : nouvelles hausses de prix", [doc],
                                     url_evenement="https://www.lemonde.fr/sante/article/2026/12/15/tabac-prix") is None
    finally:
        P._PUBLIES_RECENTS = sauve


def test_doublon_dun_publie_meme_regle_que_le_garde_final():
    """14/12 : un sujet déjà publié est arrêté AVANT génération, sur la règle
    du garde final (URL commune ET ≥2 mots communs) — jamais sur une seule."""
    import editorial_quality as eq
    sauve = P._PUBLIES_RECENTS
    try:
        pub = "Le satellite Gaia publie son catalogue de 2,8 milliards d'objets célestes"
        P._PUBLIES_RECENTS = [(pub, eq.significant_tokens(pub),
                               {eq._canonical_url("https://www.unige.ch/medias/2026/gaia")})]
        rss = "2,8 milliards d'objets : le quatrième catalogue du satellite Gaia"
        # même source (avec www., traçage et barre finale) + titre proche → doublon
        assert P._doublon_dun_publie(rss, ["https://unige.ch/medias/2026/gaia/?utm_source=x"]) == pub
        # titre proche SANS source commune → laissé au garde final
        assert P._doublon_dun_publie(rss, ["https://esa.int/gaia"]) is None
        # source commune, sujet différent → pas un doublon
        assert P._doublon_dun_publie("Budget de la Sécurité sociale adopté",
                                     ["https://unige.ch/medias/2026/gaia"]) is None
        P._PUBLIES_RECENTS = [(None, None, None)]          # corpus corrompu
        assert P._doublon_dun_publie(rss, ["https://unige.ch/x"]) is None
    finally:
        P._PUBLIES_RECENTS = sauve


def test_flux_institutionnels_recoivent_le_bonus_par_nom_de_flux_seulement():
    """14/12 : la Commission, France Stratégie, SPF et l'IRD n'avaient aucun
    bonus de source. Reconnus par NOM DE FLUX exact : un article de presse qui
    NOMME la Commission ne doit pas gagner +35 pour autant."""
    item = {"title": "Nouvelles règles sur les emballages adoptées",
            "content": "La Commission européenne a adopté de nouvelles règles " + "x " * 50,
            "date": "", "url": ""}
    for flux in ("Commission européenne", "France Stratégie", "Santé Publique France", "IRD"):
        _, r = P.score_editorial(dict(item), flux, set())
        assert any("source majeure" in x for x in r), flux
    _, r = P.score_editorial(dict(item), "Le Parisien", set())
    assert not any("source majeure" in x for x in r)
    _, r = P.score_editorial(dict(item), "Third Ird Review", set())
    assert not any("source majeure" in x for x in r)


def test_offres_emploi_et_stage_rejetees_au_titre():
    """15/12 : une offre de stage du Haut conseil pour le climat a été publiée."""
    def sc(titre, flux="France Stratégie"):
        return P.score_editorial({"title": titre, "content": titre + " " + "x " * 60,
                                  "date": "", "url": ""}, flux, set())[0]
    for t in ("Stagiaire « Analyse des effets des politiques publiques »",
              "Offre de stage : chargé d'études", "Appel à candidatures pour les experts du CER",
              "Le ministère recrute un stagiaire en économie", "Chargé de mission climat (H/F)"):
        assert sc(t) == -1, t
    for t in ("Le recrutement des enseignants en baisse de 12 %",
              "Recrutement des enseignants : le concours réformé",
              "Les stages de troisième réformés",
              "Le Sénat adopte la réforme des retraites"):
        assert sc(t) != -1, t


def test_item_trop_ancien_rejete_date_illisible_garde():
    """15/12 : une expertise du 29 juin a été publiée en décembre."""
    from email.utils import format_datetime
    from datetime import datetime, timedelta, timezone
    def sc(jours, date=None):
        d = date if date is not None else format_datetime(datetime.now(timezone.utc) - timedelta(days=jours))
        return P.score_editorial({"title": "Le Sénat publie un rapport sur l'eau potable",
                                  "content": "Le Sénat publie un rapport " + "x " * 60,
                                  "date": d, "url": ""}, "Sénat", set())
    assert sc(30)[0] == -1 and "trop ancien" in sc(30)[1][0]
    assert sc(3)[0] != -1
    assert sc(0, date="pas une date")[0] != -1
    assert sc(0, date="")[0] != -1


def test_sites_gouvernementaux_jamais_nommes_gouv():
    """15/12 : « Gouv indique que… » dans 10 articles publiés."""
    f = P._media_name_from_url
    assert f("https://www.data.gouv.fr/datasets/x") == "data.gouv.fr"
    assert f("https://www.ecologie.gouv.fr/x") == "ministère de la Transition écologique"
    assert f("https://www.inconnu-exemple.gouv.fr/x") == "inconnu-exemple.gouv.fr"
    assert f("https://questions.assemblee-nationale.fr/q17/x") == "Assemblée nationale"
    assert f("https://www.senat.fr/x") == "Sénat"
    for u in ("https://www.economie.gouv.fr/", "https://www.info.gouv.fr/", "https://x.y.gouv.fr/"):
        assert f(u) != "Gouv", u
    # sous-domaine d'un site connu : on remonte au parent, jamais jusqu'à gouv.fr
    assert f("https://archeologie.culture.gouv.fr/x") == "ministère de la Culture"
    assert f("https://statistiques.developpement-durable.gouv.fr/x") == "SDES"
    assert f("https://a.b.inconnu.gouv.fr/x") == "a.b.inconnu.gouv.fr"


def test_evenement_ancien_lu_dans_le_chapeau():
    """15/12 : une étude de juin publiée en décembre comme une actualité est
    rejetée sur la date que le chapeau affirme ; un antécédent, une date récente
    ou l'absence de date ne déclenchent rien."""
    from datetime import date
    j = date(2026, 12, 15)
    f = P.evenement_ancien
    assert f({"resume": ["Le CNRS et l'Ifremer ont publié le 29 juin 2026 la synthèse d'une expertise."]}, j) == "29 juin 2026"
    assert f({"resume": ["Santé publique France a publié le 23 juin 2026 une analyse."]}, j) == "23 juin 2026"
    assert f({"resume": ["Une étude publiée le 2 décembre 2026 montre que…"]}, j) == ""
    # présent de narration (brève Good Behavior Game, 15/12)
    assert f({"resume": ["Santé publique France publie le 26 juin 2026 une évaluation."]}, j) == "26 juin 2026"
    assert f({"resume": ["Santé publique France publie le 26 novembre 2026 une évaluation."]}, j) == ""
    assert f({"resume": ["La Commission européenne a lancé le 20 juillet 2026 la seconde phase de consultation."]}, j) == "20 juillet 2026"
    assert f({"resume": ["Le Parlement a adopté le 10 décembre 2026 la directive."]}, j) == ""
    assert P._media_name_from_url("https://www.santepubliquefrance.fr/a") == "Santé publique France"
    assert P._media_name_from_url("https://www.eca.europa.eu/x.pdf") == "Cour des comptes européenne"
    assert P._media_name_from_url("https://www.letemps.ch/sciences/a") == "Le Temps"
    assert P._media_name_from_url("https://inconnu.europa.eu/a") == "inconnu.europa.eu"   # jamais « Europa »
    assert f({"resume": ["L'Inserm a publié le 3 décembre 2026 une analyse."]}, j) == ""
    # antécédent historique, pas la publication du document
    assert f({"resume": ["La loi votée le 12 mars 2019 est appliquée depuis lundi."]}, j) == ""
    assert f({"resume": ["OpenAI a publié une étude inédite."]}, j) == ""
    assert f({"resume": None}, j) == "" and f({}, j) == ""


def test_defauts_du_garde_final_vus_avant_et_redite_retiree():
    """16/12 : 5 brèves sur 19 supprimées APRÈS fact-check par le garde final
    (répétition, chronologie). On les voit avant la vérification, et une redite
    du corps est retirée au lieu de supprimer la brève. Le chapeau n'est jamais
    touché ; un texte propre ne bouge pas."""
    import copy, editorial_quality as EQ
    a = {"resume": ["La baignade en zone non autorisée est désormais passible d’une amende de 68 euros."],
         "corps": {"faits": "D’après La Voix du Nord, les sanctions contre les baignades hors zones autorisées sont renforcées dimanche [1].\n"
                            "La baignade en zone non autorisée est désormais passible d’une amende de 68 euros, contre 38 euros auparavant [2]. "
                            "Le préfet rappelle les consignes de sécurité aux vacanciers.",
                   "contexte": "", "nuances": ""}}
    assert "repetition" in P.defauts_garde_final(a)
    assert P.retirer_repetitions_garde_final(a) == 1
    assert "38 euros" not in a["corps"]["faits"] and "préfet" in a["corps"]["faits"]
    assert P.defauts_garde_final(a) == {}
    texte = " ".join([a["resume"][0], a["corps"]["faits"]])
    assert not EQ.repeated_statement(texte)          # le garde final ne la verrait plus
    # redite DANS le chapeau : jamais réparée ici, le garde final tranche
    b = {"resume": ["L’amende pour baignade en zone non autorisée passe à 68 euros dès dimanche.",
                    "L’amende pour baignade en zone non autorisée passe à 68 euros dès dimanche."],
         "corps": {"faits": "", "contexte": "", "nuances": ""}}
    avant = copy.deepcopy(b)
    assert P.retirer_repetitions_garde_final(b) == 0 and b == avant
    # chronologie : vue, jamais réparée par le code
    c = {"resume": ["L’étage de la fusée SpaceX devait s’écraser sur la Lune."],
         "corps": {"faits": "L’impact s’est produit vendredi selon la Nasa [1].", "contexte": "", "nuances": ""}}
    assert P.defauts_garde_final(c).get("chronologie")
    # texte propre : rien
    d = {"resume": ["Santé publique France a publié une évaluation du programme."],
         "corps": {"faits": "Le programme concerne 453 classes [1].", "contexte": "", "nuances": ""}}
    assert P.defauts_garde_final(d) == {} and P.retirer_repetitions_garde_final(d) == 0
    assert P.defauts_garde_final({}) == {}


def test_l_article_s_elide_devant_ia():
    assert P._typo_fr("Cinq patrons de la IA, le IA Act et la IAE") == "Cinq patrons de l’IA, l’IA Act et la IAE"


def test_source_origine_ancienne_et_texte_sans_accents():
    """16/12 : UrBaCS (page du 28 avril) publiée comme une actualité ; brève
    Copernicus revenue de la correction sans aucun accent."""
    from datetime import date
    j = date(2026, 12, 16)
    u = "https://www.santepubliquefrance.fr/les-actualites/lancement-du-reseau-chaleur"
    f = P.source_origine_ancienne
    assert f({"sources": [{"url": u, "date": "28 avril 2026"}]}, u, j) == "28 avril 2026"
    assert f({"sources": [{"url": u, "date": "03 Déc 2026"}]}, u, j) == ""        # récente
    assert f({"sources": [{"url": u, "date": "2026"}]}, u, j) == ""               # année seule
    assert f({"sources": [{"url": "https://ec.europa.eu/autre-document-ancien", "date": "14 avril 2021"}]}, u, j) == ""  # contexte
    assert f({"sources": [{"url": u, "date": "28 avril 2026"}]}, "", j) == ""
    assert P._date_source("1er décembre 2023") == date(2023, 12, 1)
    assert P._date_source("juillet 2026") is None
    sans = {"titre": "Emissions carbone incendies au plus bas depuis 2003",
            "resume": ["Copernicus annonce un record bas historique des emissions mondiales de carbone liees aux incendies pour l'annee 2026."],
            "corps": {"faits": "Une baisse des feux saisonniers en Afrique et des emissions inferieures a la moyenne en Amerique du Sud ont plus que compense des valeurs elevees ailleurs, notamment en Indonesie. " * 2}}
    assert P.texte_sans_accents(sans)
    avec = {"titre": "Émissions des incendies au plus bas depuis 2003",
            "resume": ["Copernicus annonce un record bas des émissions mondiales liées aux incendies pour l’année 2026."],
            "corps": {"faits": "Une baisse des feux saisonniers en Afrique et des émissions inférieures à la moyenne en Amérique du Sud ont plus que compensé des valeurs élevées ailleurs. " * 2}}
    assert not P.texte_sans_accents(avec)
    assert not P.texte_sans_accents({"titre": "Court"})
    # 23/12 : perte partielle — le pourcentage d'accents restait normal
    partiel = {"titre": "La garantie emeutes entrera en vigueur le 1er janvier",
               "resume": ["Un décret publié au Journal officiel crée une garantie contre les dégâts."],
               "corps": {"faits": "Un prefet pourra saisir la commission, qui se prononcera sous un mois après la demande, déposée par un assureur concerné."}}
    assert P.texte_sans_accents(partiel)
    assert not P.texte_sans_accents({"titre": "Les Etats-Unis et l'Elysée", "resume": ["The President said the state of the economy is good."], "corps": {}})
    import html, re as _re
    for p in (Path(__file__).resolve().parent.parent / "articles").glob("*.html"):
        h = p.read_text(encoding="utf-8")
        m = _re.search(r'<p class="art__resume">.*?<div class="art__share', h, _re.S)
        if m:
            t = html.unescape(_re.sub(r"<[^>]+>", " ", m[0].replace("\u00a0", " ").replace("« prejuge »", "")))
            assert not P._SANS_ACCENT_FAUX & set(_re.findall(r"\b[a-zà-ÿœ]+\b", t)), p


def test_phrases_copiees_et_incendie_de_logement():
    """23/12 : brèves faites à 80 % de phrases de presse ; incendie d'une chambre
    de bonne rangé en Environnement."""
    source = ("Une fois saisie par le ministre de l'intérieur, de l'économie, un préfet ou tout "
              "assureur qui couvre des biens dégradés, la commission doit se prononcer sous un mois.")
    art = lambda faits: {"titre": "T", "resume": ["Un décret paraît au Journal officiel."],
                         "corps": {"faits": faits, "contexte": "", "nuances": ""}}
    assert len(P.phrases_copiees(art(source + " Le texte est court."), [source])) == 1
    # réécrit, ou cité entre guillemets avec attribution : rien à signaler
    assert not P.phrases_copiees(art("Un préfet ou un assureur pourra saisir la commission. Elle aura un mois pour répondre."), [source])
    assert not P.phrases_copiees(art("Le décret précise : « " + source[:-1] + " »."), [source])
    assert P.phrases_copiees(art(source), []) == [] and P.phrases_copiees(None, [source]) == []
    f = P.detect_category
    assert f("Deux morts dans l’incendie d’une chambre de bonne à Paris. Le feu a pris la nuit.") == "societe"
    assert f("Incendie dans un immeuble de Lyon : trois blessés") == "societe"
    assert f("Incendie de forêt dans l'Aude : 300 hectares brûlés, un mort") == "environnement"


def test_un_mot_pris_dans_un_autre_sens_ne_choisit_pas_la_rubrique():
    """29/12 : six brèves mal rangées en deux jours, chacune pour un seul mot."""
    f = P.detect_category
    assert f("Une cellule de régularisation fiscale ouvre le 1er janvier sur impots.gouv.fr") == "economie"
    assert f("David Lisnard propose le retour du septennat renouvelable une fois") == "societe"
    assert f("Le bilan des morts à Gaza atteint 75 000 selon le ministère de la Santé") == "societe"
    assert f("Macron déplore les frappes américaines contre Cuba, un programme de drones visé") == "societe"
    assert f("Trois drones détectés en Moldavie, fragments attribués à des appareils russes") == "societe"
    assert f("Trois explosions provoquées par un incendie dans la banlieue sud de Beyrouth") == "societe"
    # les vrais sujets restent à leur place
    assert f("Des cellules souches réparent un neurone, selon des chercheurs du CNRS") == "science"
    assert f("La part de l'énergie renouvelable et de l'éolien progresse en France") == "environnement"
    assert f("Grippe : le ministère de la Santé ouvre la campagne de vaccination") == "sante"
    assert f("Un nouveau drone de livraison piloté par intelligence artificielle") == "tech"


if __name__ == "__main__":
    for nom, f in list(globals().items()):
        if nom.startswith("test_") and callable(f):
            f()
    print("OK — test_mesures_lecture.py")
