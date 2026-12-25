"""25/12 : trois runs sans une brève. `_chapeau`, nom d'une fonction, servait aussi de
variable plus bas dans `generer_article` : chaque sujet plantait juste après la rédaction.
Aucun test n'exécutait cette fonction. Celui-ci fait passer une brève dans TOUTE la
chaîne, sur la source réellement exécutée par le runtime, avec un faux modèle et sans
réseau : premier jet propre, relance sur défauts, chapeau à réécrire."""
import contextlib
import copy
import io
import json
import os
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace as N

os.environ.update(GROQ_API_KEY="test", LLM_API_KEY="", LLM_BASE_URL="", LLM_SKIP_ACCESS_PROBE="1",
                  ANCRAGE_STRICT="1", BREVES_UNIQUEMENT="1", ETOFFER_AU_LIEU_DE_CONVERTIR="",
                  GROQ_MODEL_OVERRIDE="qwen/qwen4-35b-a3b")
sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_pipeline_v3 as V3

MOIS = ("janvier février mars avril mai juin juillet août septembre octobre novembre décembre").split()
HIER = date.today() - timedelta(days=1)
JOUR = f"{HIER.day if HIER.day > 1 else '1er'} {MOIS[HIER.month - 1]}"

FAITS = [
    f"Le pont de Valmorel a été rouvert à la circulation le {JOUR}, après quatorze mois de travaux.",
    "Le chantier a coûté 38 millions d’euros, financés par le département et la région.",
    "Les ingénieurs ont remplacé 212 câbles et repris les deux piles centrales de l’ouvrage.",
    "Environ 9 400 véhicules empruntaient chaque jour ce passage avant sa fermeture.",
    "La vitesse y reste limitée à 50 kilomètres par heure pendant une période d’observation de trois mois.",
]
ADRESSES = ["https://www.ecologie.gouv.fr/actualites/pont-de-valmorel-reouverture-circulation",
            "https://www.francetvinfo.fr/economie/transports/pont-de-valmorel-rouvert_7000001.html",
            "https://www.rfi.fr/fr/france/pont-de-valmorel-rouvre-apres-quatorze-mois",
            "https://www.insee.fr/fr/statistiques/pont-de-valmorel-trafic-routier",
            "https://www.france24.com/fr/france/pont-de-valmorel-rouvert-a-la-circulation",
            "https://www.vie-publique.fr/en-bref/pont-de-valmorel-reouverture-travaux"]
TITRE = "Le pont de Valmorel rouvre à la circulation après quatorze mois de travaux"
SOURCES = [{"title": f"{TITRE} ({i})", "url": u, "date": HIER.isoformat(), "_meme_fait": True,
            "snippet": " ".join(FAITS)}
           for i, u in enumerate(ADRESSES)]
PROPRE = {
    "titre": TITRE, "slug": "pont-valmorel-rouvre-circulation", "categorie": "societe",
    "image_keyword": "suspension bridge river",
    "resume": [f"Le pont de Valmorel a été rouvert à la circulation le {JOUR}, "
               "après quatorze mois de travaux."],
    "corps": {"faits": " ".join(f"{f[:-1]} [{i % 3 + 1}]." for i, f in enumerate(FAITS[1:])),
              "contexte": "", "nuances": ""},
    "sources": [{"nom": n, "titre": TITRE, "url": u, "date": HIER.isoformat()}
                for n, u in zip(("Ministère de l’Écologie", "Franceinfo", "RFI"), ADRESSES)],
    "nb_sources": 3,
}


def _jet(**modifs) -> dict:
    art = copy.deepcopy(PROPRE)
    art["corps"].update(modifs.pop("corps", {}))
    return {**art, **modifs}


BASE = {"__name__": "pipeline_essai", "__file__": str(V3.legacy.PIPELINE)}
CODE = compile(V3._prepared_pipeline_source_v3(), "pipeline_prepare", "exec")


def _pipeline(jets: list, dossier: Path) -> tuple[dict, list]:
    """La source préparée du runtime, faux modèle et réseau coupé."""
    ns = dict(BASE)
    exec(CODE, ns)
    demandes = []

    def creer(messages, **_):
        systeme, demande = messages[0]["content"], messages[-1]["content"]
        if systeme == ns["_PROMPT_CHAPEAU"]:
            texte = f"{TITRE}."
        elif systeme == ns["_PROMPT_PERTINENCE"]:
            texte = "\n".join(f"{i} PERTINENTE" for i in range(1, 11))
        else:
            demandes.append(demande)
            texte = json.dumps(jets[min(len(demandes), len(jets)) - 1], ensure_ascii=False)
        return N(choices=[N(message=N(content=texte), finish_reason="stop")],
                 usage=N(prompt_tokens=1, completion_tokens=1, total_tokens=2))

    def hors_reseau(*a, **k):
        raise AssertionError("appel réseau pendant le test")

    client = N(chat=N(completions=N(create=creer)))
    ns.update(
        _client=lambda *a, **k: client, Groq=lambda *a, **k: client,
        requests=N(get=hors_reseau, post=hors_reseau, exceptions=ns["requests"].exceptions),
        fetch_full_content=lambda url: " ".join(FAITS) * 2,
        _contenu_source_origine=lambda url: " ".join(FAITS) * 2,
        duckduckgo_search=lambda *a, **k: copy.deepcopy(SOURCES),
        pubmed_search=lambda *a, **k: [], chercher_documents_ue=lambda *a, **k: [],
        verifier_article=lambda art, **k: (art, "corrige_automatiquement"),
        _download_hero=lambda *a, **k: ("pillow", "Les Faits"),
        ARTICLES=dossier, save_to_index=lambda art, d: demandes.append(art["slug"]),
        _redite_dune_publiee=lambda art: None, _doublon_dun_publie=lambda *a, **k: None)
    return ns, demandes


def _passer(*jets) -> tuple[bool, list, str, str]:
    sortie = io.StringIO()
    with tempfile.TemporaryDirectory() as d:
        ns, demandes = _pipeline(list(jets), Path(d))
        with contextlib.redirect_stdout(sortie):
            ok = ns["generer_article"](
                {"id": "essai", "title": TITRE, "content": " ".join(FAITS), "url": ADRESSES[1],
                 "_cat": "societe"}, False, set(), set(), "1 janvier 2026, 10h00")
        pages = [p.read_text(encoding="utf-8") for p in Path(d).glob("*.html")]
    return ok, demandes, sortie.getvalue(), "".join(pages)


def _sans_plantage(journal: str) -> None:
    assert "Traceback" not in journal and "[ERREUR]" not in journal, journal[-3000:]


def test_premier_jet_propre_publie():
    ok, demandes, journal, page = _passer(PROPRE)
    _sans_plantage(journal)
    assert ok and "Valmorel" in page, journal[-3000:]


def test_defauts_relances_puis_publies():
    """Citation inventée et chapeau sans date : une relance, qui reçoit ces deux défauts."""
    mauvais = _jet(resume=["Le pont de Valmorel a été rouvert à la circulation après des travaux."],
                   corps={"faits": PROPRE["corps"]["faits"]
                          + " Le maire a salué « une ouverture attendue par toute la vallée » [2]."})
    ok, demandes, journal, page = _passer(mauvais, PROPRE)
    _sans_plantage(journal)
    assert "[PRÉCISION] 2 défaut(s)" in journal, journal[-3000:]
    assert "une ouverture attendue par toute la vallée" in demandes[1], "la relance ignore le défaut"
    assert ok and "Valmorel" in page and "toute la vallée" not in page, journal[-3000:]


def test_chapeau_retire_puis_reecrit():
    """Un chapeau absent des sources est retiré, puis réécrit depuis les faits."""
    invente = _jet(resume=[f"Le viaduc de Brocéliande a coûté 77 milliards le {JOUR}, selon un audit."])
    ok, demandes, journal, page = _passer(invente)
    _sans_plantage(journal)
    assert "[CHAPEAU] réécrit" in journal and ok, journal[-3000:]
    assert "Brocéliande" not in page


def test_panne_de_programme_arrete_le_run():
    """La même erreur trois fois est une panne ; des erreurs isolées, non."""
    ns = dict(BASE)
    exec(CODE, ns)
    ns["_PLANTAGES"] += ["TypeError: a", "TypeError: b", "KeyError: 'c'", "TypeError: a"]
    assert ns["_panne_programme"]() == ""
    ns["_PLANTAGES"].append("TypeError: a")
    assert ns["_panne_programme"]() == "TypeError: a"


if __name__ == "__main__":
    for nom, f in list(globals().items()):
        if nom.startswith("test_"):
            f()
            print("ok", nom)
