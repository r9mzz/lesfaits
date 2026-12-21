# -*- coding: utf-8 -*-
"""Le repli sur la fenetre par defaut ne doit JAMAIS etre silencieux.

Deux pannes de ce depot viennent du meme silence :
  - 29/11, le juge de pertinence mort 36 sujets sur 36 (nom de modele Groq
    envoye a l'endpoint NVIDIA) ;
  - 21/12, la bascule de redaction sur `qwen/qwen4-35b-a3b`, absent de la
    table : fenetre retombee a 12 000, `_profond` a faux, budget de matiere
    des breves effondre de ~15 000 a 2 600 caracteres, sans une ligne de
    journal.

Ce test verrouille des PROPRIETES, aucune valeur :
  1. aucune lecture de production ne reprend le `.get(..., defaut)` muet ;
  2. un modele inconnu produit un avertissement lisible ;
  3. un modele connu rend sa valeur, inchangee (innocuite) ;
  4. l'avertissement sort une fois par modele, pas a chaque appel.
"""
import io
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import fenetres_modeles as F  # noqa: E402

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ECHECS = []


def verifie(nom, condition, detail=""):
    if condition:
        print(f"  OK   {nom}")
    else:
        print(f"  ECHEC {nom} {detail}")
        ECHECS.append(nom)


def _capture(fn, *a, **kw):
    """Rend (resultat, sortie imprimee)."""
    vieux, tampon = sys.stdout, io.StringIO()
    sys.stdout = tampon
    try:
        res = fn(*a, **kw)
    finally:
        sys.stdout = vieux
    return res, tampon.getvalue()


print("1. Aucune lecture muette de la table en production")
# Les tests ont le droit de lire la table directement : ils mesurent.
# Le code de production, non : il doit passer par le garde-fou.
PRODUCTION = ["scripts/pipeline.py", "scripts/verification_legacy.py"]
MUET = re.compile(r"_TPM_PAR_MODELE_GEN\s*\.\s*get\s*\(")
for rel in PRODUCTION:
    chemin = os.path.join(RACINE, rel)
    if not os.path.exists(chemin):
        continue
    src = io.open(chemin, encoding="utf-8").read()
    trouve = MUET.findall(src)
    verifie(f"{rel} ne lit plus la table en direct",
            not trouve, f"({len(trouve)} occurrence(s) restante(s))")

print()
print("2. Un modele inconnu avertit")
_, sortie = _capture(F.fenetre_du_modele, "fournisseur/modele-qui-nexiste-pas")
verifie("l'avertissement est imprime", "[FENETRE]" in sortie, repr(sortie[:90]))
verifie("il nomme le modele en cause",
        "modele-qui-nexiste-pas" in sortie, repr(sortie[:90]))
verifie("il dit quoi faire",
        "fenetres_modeles" in sortie, repr(sortie[:90]))

print()
print("3. Innocuite : un modele connu est rendu inchange")
# On ne fige aucune valeur : on compare a la table elle-meme.
connus = [m for m, v in F._TPM_PAR_MODELE_GEN.items() if isinstance(v, int)]
verifie("la table n'est pas vide", len(connus) > 0, f"({len(connus)})")
ecarts = []
for m in connus:
    val, sortie = _capture(F.fenetre_du_modele, m)
    if val != F._TPM_PAR_MODELE_GEN[m] or "[FENETRE]" in sortie:
        ecarts.append(m)
verifie("aucun modele connu n'est altere ni signale",
        not ecarts, f"({ecarts[:3]})")

print()
print("4. L'avertissement ne noie pas le journal")
# Un run fait des centaines d'appels : repeter l'alerte la rendrait illisible,
# donc ignoree — exactement ce qui a rendu les deux pannes invisibles.
F._INCONNUS_SIGNALES.discard("fournisseur/autre-inconnu")
_, premier = _capture(F.fenetre_du_modele, "fournisseur/autre-inconnu")
_, second = _capture(F.fenetre_du_modele, "fournisseur/autre-inconnu")
verifie("le premier appel avertit", "[FENETRE]" in premier)
verifie("le second se tait", "[FENETRE]" not in second, repr(second[:90]))

print()
print("5. Le defaut reste celui que l'appelant demande")
val, _ = _capture(F.fenetre_du_modele, "fournisseur/encore-un-autre", 8_000)
verifie("defaut explicite respecte", val == 8_000, f"({val})")
val, _ = _capture(F.fenetre_du_modele, "fournisseur/et-un-dernier")
verifie("defaut implicite = FENETRE_PAR_DEFAUT",
        val == F.FENETRE_PAR_DEFAUT, f"({val})")

print()
if ECHECS:
    print(f"ECHEC : {len(ECHECS)} propriete(s) non tenue(s) : {ECHECS}")
    sys.exit(1)
print("Toutes les proprietes sont tenues.")
