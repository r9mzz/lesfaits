"""26/12 : la phrase reprend les mots de la source et dit autre chose (« son double de
2017 lui dit », alors que c'est lui qui parle à son double). Dernière porte avant publication."""
import json
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).parent))
os.environ.setdefault("GROQ_API_KEY", "test")
import verification_legacy as V

SOURCE = "Le seul moyen de s'en sortir, le voit-on dire à son double de 2017 dans la vidéo."
FAUX = "Son double de 2017 lui parle."
JUSTE = "Il parle à son double de 2017."
PASSAGE = "le voit-on dire à son double de 2017"
ART = {"slug": "x", "titre": "Une vidéo de Noël", "resume": "Il a publié une vidéo.",
       "corps": {"faits": FAUX + " " + "mot " * 60 + "."},
       "sources": [{"institution": "A", "titre": "a", "url": "https://a.fr/un"}]}
EXTRAITS = [{"url": "https://a.fr/un", "titre": "a", "texte": SOURCE}]
corps, consignes, journal = [], [], []


def reponse(texte, statut=200):
    return SimpleNamespace(status_code=statut, text=texte, json=lambda: {
        "choices": [{"message": {"content": texte}, "finish_reason": "stop"}]})


def poste(url, json=None, **k):
    import json as J
    corps.append(json)
    fautif = FAUX in json["messages"][0]["content"]
    return reponse(J.dumps({"phrases": [{"n": 2, "passage": PASSAGE, "point": "qui",
                                         "ecart": "les rôles sont inversés", "meme_sens": not fautif}]}))


def jouer(corrige, post=poste, modele="qwen/qwen4-35b-a3b", reste=1800.0):
    corps.clear(), consignes.clear(), journal.clear()
    V.GROQ_MODEL, V.GROQ_KEYS, V._SENS_RESTE_S[0] = modele, ["test"], reste
    V.requests = SimpleNamespace(post=post, exceptions=V_EXC)
    V.time.sleep = lambda s: None
    V.detecter = lambda a, t="actu": {"conforme": True, "problemes": []}
    V.date_selon_second_lecteur = lambda *a, **k: {}
    V._log = lambda slug, statut, detail=None: journal.append((statut, detail or {}))

    def corriger(a, rapport, t="actu"):
        consignes.append(rapport)
        return {**a, "corps": {"faits": a["corps"]["faits"].replace(FAUX, corrige)}}
    V.corriger = corriger
    return V.verifier_article(json.loads(json.dumps(ART)), "breve", extraits=EXTRAITS)


V_EXC = V.requests.exceptions
_vrai_append = V._append_json


def test_une_phrase_inversee_est_corrigee_puis_relue():
    art, statut = jouer(JUSTE)
    assert statut == "corrige_automatiquement" and JUSTE in art["corps"]["faits"]
    p = consignes[0]["problemes"][-1]
    assert p["phrase_exacte"] == FAUX and p["passage"] == PASSAGE, "le correcteur doit voir la phrase et sa source"
    assert len(corps) == 2, "le texte corrigé est relu"
    assert journal[-1][1]["sens"] == [1, 0]


def test_une_phrase_qui_reste_fausse_n_est_pas_publiee():
    assert jouer(FAUX)[1] == "rejete_qualite"


def test_une_panne_ne_bloque_rien():
    def panne(*a, **k):
        raise V_EXC.ReadTimeout("lent")
    assert jouer(JUSTE, post=panne)[1] == "conforme_du_premier_coup" and not consignes
    assert jouer(JUSTE, post=lambda *a, **k: reponse("", 429))[1] == "conforme_du_premier_coup"
    assert jouer(JUSTE, post=lambda *a, **k: reponse("pas du JSON"))[1] == "conforme_du_premier_coup"
    assert journal[-1][1]["sens"] == ["non joué"], "une réponse illisible n'est pas un feu vert"


def test_temps_borne_et_modele_mesure_seulement():
    jouer(JUSTE, reste=0)
    assert not corps, "temps du run épuisé"
    assert journal[-1][1]["sens"] == ["temps épuisé"], "une brève non relue doit se voir au journal"
    assert len(V._SENS_DELAI_S) == 2, "un délai par essai"
    jouer(JUSTE, modele="nvidia/nemotron-3-super")
    assert not corps, "ce modèle accuse une brève juste sur deux"


def test_seul_ce_controle_raisonne():
    avant = os.environ.get("LLM_BASE_URL")
    os.environ["LLM_BASE_URL"] = "https://integrate.api.nvidia.com/v1"
    try:
        jouer(JUSTE)
        assert "chat_template_kwargs" not in corps[0], "sans raisonnement : 2 erreurs vues sur 15"
        assert V._corps_requete("p", 100)["chat_template_kwargs"] == {"enable_thinking": False}
    finally:
        os.environ.pop("LLM_BASE_URL") if avant is None else os.environ.update(LLM_BASE_URL=avant)


def test_aucune_phrase_de_presse_dans_le_journal_public():
    f = Path(tempfile.mkdtemp()) / "j.json"
    f.write_text(json.dumps([{"rapport_initial": {"controle": [{"passage": "VIEUX", "ecart": ""}]}}]), encoding="utf-8")
    _vrai_append(f, {"slug": "x", "rapport_initial": {"date_evenement_extrait": "NEUF", "problemes": [
        {"type": "sens_different", "passage": "NEUF", "explication": "rôles inversés"}]}})
    t = f.read_text(encoding="utf-8")
    assert "VIEUX" not in t and "NEUF" not in t and "rôles inversés" in t


if __name__ == "__main__":
    for nom, fct in list(globals().items()):
        if nom.startswith("test_") and callable(fct):
            fct()
            print("OK", nom)
