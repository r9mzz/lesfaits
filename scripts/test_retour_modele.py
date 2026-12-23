"""Un run parti sur le modèle de secours revient au modèle habituel dès qu'il répond.

23/12 : deux runs entiers sont restés sur le secours, qui a refusé 23 brèves sur 28."""
import ast
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("GROQ_API_KEY", "test")
import provider_runtime_guard as G

PRINCIPAL, SECOURS = "qwen/principal", G._MODELES_SECOURS_NVIDIA[0]


class Rep:
    def __init__(self, code):
        self.status_code, self.text = code, ""


def monde(**codes):
    """Faux fournisseur : code HTTP par modèle, ou « muet ». Compte les sondes."""
    etat = {"principal": "muet", "secours": 200, "sondes": 0, **codes}

    def post(url, headers=None, json=None, timeout=None):
        etat["sondes"] += 1
        code = etat["principal" if json["model"] == PRINCIPAL else "secours"]
        if code == "muet":
            raise TimeoutError("timed out")
        return Rep(code)
    return etat, post


def run_parti_sur_le_secours():
    G._PROCHAINE_SONDE[0] = 0.0
    env = {"LLM_BASE_URL": "https://integrate.api.nvidia.com/v1", "LLM_API_KEY": "k",
           "GROQ_MODEL_OVERRIDE": PRINCIPAL}
    etat, post = monde()
    assert G.assurer_fournisseur(env, post, lambda s: None) == SECOURS
    etat["sondes"] = 0
    return env, etat, post


def test_retour_et_rechute():
    env, etat, post = run_parti_sur_le_secours()
    assert G.modele_du_sujet(env, post, 1000) == SECOURS, "principal muet : on garde le secours"
    n = etat["sondes"]
    assert G.modele_du_sujet(env, post, 1001) == SECOURS and etat["sondes"] == n, (
        "une sonde muette coûte 30 s : pas à chaque sujet")
    etat["principal"] = 200
    assert G.modele_du_sujet(env, post, 1000 + G._PAUSE_RETOUR_S) == PRINCIPAL
    assert env["GROQ_MODEL_OVERRIDE"] == PRINCIPAL, "les lecteurs de l'environnement suivent"
    etat["principal"] = "muet"
    assert G.modele_du_sujet(env, post, 2000) == SECOURS, "nouvelle panne : retour au secours"
    assert env["GROQ_MODEL_OVERRIDE"] == SECOURS


def test_une_erreur_n_est_pas_une_reponse():
    for code in (429, 500, 503, 403, 404):
        env, etat, post = run_parti_sur_le_secours()
        etat["principal"] = code
        assert G.modele_du_sujet(env, post, 1000) == SECOURS, code


def test_run_normal_inchange():
    etat, post = monde(principal=200)
    env = {"LLM_BASE_URL": "https://integrate.api.nvidia.com/v1", "LLM_API_KEY": "k",
           "GROQ_MODEL_OVERRIDE": PRINCIPAL}
    assert G.assurer_fournisseur(env, post) == PRINCIPAL
    etat["sondes"] = 0
    assert G.modele_du_sujet(env, post, 1000) == "" and etat["sondes"] == 0
    assert env["GROQ_MODEL_OVERRIDE"] == PRINCIPAL


def test_redaction_et_verification_changent_ensemble():
    import pipeline as P
    import verification_legacy as V
    vrai, avant = G.modele_du_sujet, (P.GROQ_MODEL, V.GROQ_MODEL)
    try:
        G.modele_du_sujet = lambda: PRINCIPAL
        P._choisir_modele_du_sujet()
        assert P.GROQ_MODEL == V.GROQ_MODEL == PRINCIPAL
        G.modele_du_sujet = lambda: ""
        P._choisir_modele_du_sujet()
        assert P.GROQ_MODEL == V.GROQ_MODEL == PRINCIPAL, "rien à changer : rien ne bouge"
    finally:
        G.modele_du_sujet = vrai
        P.GROQ_MODEL, V.GROQ_MODEL = avant


def test_le_choix_se_fait_avant_chaque_sujet():
    """Dans la boucle de production, et seulement là : jamais au milieu d'une brève."""
    arbre = ast.parse(Path(__file__).with_name("pipeline.py").read_text(encoding="utf-8"))

    def appels(noeud, nom):
        return [n.lineno for n in ast.walk(noeud) if isinstance(n, ast.Call)
                and isinstance(n.func, ast.Name) and n.func.id == nom]
    boucles = [n for n in ast.walk(arbre) if isinstance(n, ast.For)
               and isinstance(n.iter, ast.Name) and n.iter.id == "selection"
               and appels(n, "generer_article")]
    assert len(boucles) == 1
    choix = appels(boucles[0], "_choisir_modele_du_sujet")
    assert len(choix) == 1 and choix[0] < appels(boucles[0], "generer_article")[0]
    assert appels(arbre, "_choisir_modele_du_sujet") == choix


if __name__ == "__main__":
    for nom, f in list(globals().items()):
        if nom.startswith("test_") and callable(f):
            f()
            print("OK", nom)
