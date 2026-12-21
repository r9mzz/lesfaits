"""Verrouille des PROPRIETES, jamais des valeurs - 21/12.

Deux defauts mesures sur le run 50856853989 (qwen4 sur NVIDIA) :

  1. six articles deja ecrits perdus sur `'NoneType' object has no attribute
     'strip'`, parce que le modele a brule `completion=4000` de reflexion sur
     les 4000 reserves et que la reponse a ete coupee avant le JSON ;
  2. la coupure de reflexion n'etait branchee que sur `nemotron`, alors que
     `enable_thinking` vient du gabarit Qwen.

On ne fige donc AUCUN nom de modele attendu ni aucun message d'erreur : on
verrouille que le repli silencieux n'existe plus et que l'innocuite tient.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from modele_fournisseur import (ReponseVide, corps_sans_reflexion,  # noqa: E402
                                texte_du_message)

NVIDIA = {"LLM_BASE_URL": "https://integrate.api.nvidia.com/v1"}
echecs = []


def verifier(nom, condition, detail=""):
    if condition:
        print(f"  OK   {nom}")
    else:
        print(f"  ECHEC {nom} {detail}")
        echecs.append(nom)


# 1 - LE CHEMIN QUI A PERDU SIX ARTICLES NE RELEVE PLUS D'UN ATTRIBUT PYTHON
try:
    texte_du_message({"content": None}, fin="length", reserve=4000, consomme=4000)
    verifier("content=None leve ReponseVide", False, "rien leve")
except ReponseVide as e:
    msg = str(e)
    verifier("content=None leve ReponseVide", True)
    verifier("le message dit le budget consomme", "4000" in msg, msg)
    verifier("le message oriente vers la reflexion",
             "reflexion" in msg.lower() or "corps_sans_reflexion" in msg, msg)
except AttributeError as e:
    verifier("content=None ne leve plus AttributeError", False, str(e))

# 2 - INNOCUITE : UNE REPONSE NORMALE PASSE INCHANGEE, dict comme objet SDK
verifier("dict : texte rendu nettoye",
         texte_du_message({"content": "  {\"a\": 1}  "}) == '{"a": 1}')


class _Msg:
    content = '{"a": 1}'


verifier("objet SDK : texte rendu", texte_du_message(_Msg()) == '{"a": 1}')

# 3 - UN BROUILLON DE REFLEXION N'EST JAMAIS UN VERDICT (fail-closed)
try:
    texte_du_message({"content": None,
                      "reasoning_content": '{"problemes": []}'})
    verifier("la reflexion n'est jamais lue comme reponse", False)
except ReponseVide:
    verifier("la reflexion n'est jamais lue comme reponse", True)
verifier("content non vide prime sur reasoning_content",
         texte_du_message({"content": "VRAI",
                           "reasoning_content": "REFLEXION"}) == "VRAI")
for vide in ("", "   ", None):
    try:
        texte_du_message({"content": vide, "reasoning_content": vide})
        verifier(f"vide ({vide!r}) leve", False)
    except ReponseVide:
        verifier(f"vide ({vide!r}) leve", True)

# 4 - LA COUPURE DE REFLEXION COUVRE LA FAMILLE QUI EN A BESOIN
for modele in ("qwen/qwen4-35b-a3b", "nvidia/nemotron-3-ultra-550b-a55b"):
    verifier(f"reflexion coupee pour {modele}",
             corps_sans_reflexion(modele, NVIDIA) != {})

# 5 - INNOCUITE : AUCUN PARAMETRE INCONNU ENVOYE AILLEURS
verifier("rien pour un modele sans reflexion sur NVIDIA",
         corps_sans_reflexion("google/gemma-4-31b-it", NVIDIA) == {})
verifier("rien hors NVIDIA, meme pour qwen",
         corps_sans_reflexion("qwen/qwen4-35b-a3b",
                              {"LLM_BASE_URL": "https://api.groq.com/openai/v1"}) == {})
verifier("rien sans base_url", corps_sans_reflexion("qwen/qwen4-35b-a3b", {}) == {})
verifier("rien pour un modele vide", corps_sans_reflexion("", NVIDIA) == {})

# 6 - PLUS AUCUN `.strip()` NU SUR UN content EN PRODUCTION
import re  # noqa: E402

# Deux formes du MEME repli silencieux : le `.strip()` nu (qui leve un
# AttributeError cryptique) et le `or ""` (qui transforme la reponse manquante
# en chaine vide, donc en « Pas de JSON dans la reponse » - le defaut
# `finish_reason` du 18/08 : « coupe » et « jamais ecrit » confondus).
NU = re.compile(r'(?:\["content"\]|message\.content|\.get\("content"\))'
                r'\s*(?:\.\s*strip\s*\(|or\s*"")')
# Deux sites EXEMPTES, verifies un par un le 21/12 - jamais pour faire taire
# l'alerte, comme `CLASSES_HOOK_SANS_CSS` dans check_seo.py :
#
#   pipeline.py  TronqueError(contenu=...)  ne REND pas la reponse, il sauve le
#       texte d'une completion deja diagnostiquee coupee par `finish_reason`.
#   pipeline.py  juge de pertinence         attend UN mot, tourne sur un autre
#       modele, et son renoncement sur reponse vide est la propriete
#       d'innocuite voulue (il laisse le tri par qualite). Verifie sur le run
#       50856853989 : le juge a repondu sur les 28 sujets.
EXEMPTES = ("contenu=(choice.message.content or \"\")",
            'reponse = (r.choices[0].message.content or "").strip().upper()')

for fichier in ("pipeline.py", "verification_legacy.py"):
    chemin = os.path.join(os.path.dirname(os.path.abspath(__file__)), fichier)
    with open(chemin, encoding="utf-8") as fh:
        lignes = fh.read().splitlines()
    restants = [l.strip() for l in lignes
                if NU.search(l) and not any(e in l for e in EXEMPTES)]
    verifier(f"{fichier} ne rend plus un content par repli silencieux",
             not restants, f"{len(restants)} : {restants[:2]}")

print()
if echecs:
    print(f"ECHEC : {len(echecs)} propriete(s) non tenue(s)")
    sys.exit(1)
print("Toutes les proprietes sont tenues.")
