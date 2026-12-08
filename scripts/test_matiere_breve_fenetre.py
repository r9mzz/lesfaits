"""La matière injectée dans une BRÈVE suit la fenêtre du modèle.

Pourquoi ce test existe, et ce qu'il refuse de laisser revenir.

Le 02/08, l'économie de quota a figé la matière d'une brève à 380 caractères
par extrait et 2 500 caractères de contenu source. C'était juste : la fenêtre
valait 8 000 tokens chez Groq, puis 12 000 chez Mistral, et la matière se
disputait le budget avec la place d'écrire.

Le 07/12, sur une fenêtre de 500 000 tokens, cette économie était devenue la
cause MÉCANIQUE des précisions inventées. Mesure :

    brève avec 380 car. d'extrait   prompt   5 089 tk   reste 494 411 tk
    brève dérivée de la fenêtre     prompt  17 315 tk   reste 482 185 tk

Une brève lisait 5 540 caractères de matière pendant que 494 000 tokens
restaient inutilisés. Dans 380 caractères d'un bilan Météo-France, on lit
« +3,6 °C » sans sa période de référence, et les dates d'une vague de chaleur
sans la phrase disant qu'elle fut moins intense que la précédente. Le modèle
complète par le plus probable : « la normale 1991-2020 », « remarquable par sa
durée ». Ce sont les deux erreurs relevées sur la brève « été 2026 ».

Ce test verrouille la PROPRIÉTÉ, jamais une valeur : l'économie reste
conditionnée à une fenêtre étroite, et la fenêtre tranche seule.
"""
import inspect
import io
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pipeline as P  # noqa: E402
from fenetres_modeles import _TPM_PAR_MODELE_GEN  # noqa: E402

echecs: list[str] = []


def verifier(nom: str, condition: bool, detail: str = "") -> None:
    if condition:
        print(f"  OK   {nom}")
    else:
        print(f"  ÉCHEC {nom}  {detail}")
        echecs.append(nom)


SRC = inspect.getsource(P.generate)

print("\n1. L'économie de brève est conditionnée à la fenêtre")
verifier("la profondeur d'extrait d'une brève dépend de la fenêtre",
         'if article_type == "breve" and not is_retry and not _profond:' in SRC,
         "l'économie de 380 car. s'applique de nouveau sans regarder la fenêtre")
verifier("aucune réduction de brève inconditionnelle ne subsiste",
         'if article_type == "breve" and not is_retry:' not in SRC,
         "une surcharge de brève ignore la fenêtre")
verifier("la fenêtre large est reconnue par un seuil lu, non recopié",
         "_profond = _fenetre_gen >=" in SRC,
         "le critère de fenêtre large a disparu")

print("\n2. La fenêtre étroite reste protégée")
verifier("la boucle de réduction de matière existe toujours",
         "_SLEN_PLANCHER" in SRC and "snippet_len - 100" in SRC,
         "plus rien ne recoupe la matière sur une fenêtre étroite")
verifier("les extraits sont coupés AVANT le contenu source principal",
         SRC.index("snippet_len = max(_SLEN_PLANCHER") <
         SRC.index("content_len = max(2500"),
         "l'ordre de coupe est inversé : on ampute le fait du jour d'abord")
verifier("le nombre de sources n'est jamais réduit par ce chemin",
         "sources_block, source_noms = _bloc_sources(snippet_len)" in SRC,
         "la coupe touche le NOMBRE de sources et plus seulement la profondeur")

print("\n3. Le gain est réel sur le modèle réellement en service")
_MODELE = "nvidia/nemotron-3-ultra-550b-a55b"
_tpm = _TPM_PAR_MODELE_GEN.get(_MODELE)
verifier("le modèle en service est connu de la table des fenêtres",
         bool(_tpm), f"{_MODELE} absent de _TPM_PAR_MODELE_GEN")
if _tpm:
    _sys = len(P.SYSTEM_PROMPT_BREVE)

    def _prompt_tk(clen: int, slen: int, n: int = 8) -> int:
        return int((_sys + n * (slen + 120) + clen
                    + P._SURCOUT_PROMPT_CHARS) / P._CHARS_PAR_TOKEN)

    _reserve_breve = 1200
    _riche = _prompt_tk(20000, 4000)
    verifier("la matière profonde laisse très largement de quoi écrire",
             _tpm - 500 - _riche > _reserve_breve * 10,
             f"reste {_tpm - 500 - _riche} tokens pour une réserve de {_reserve_breve}")
    verifier("la fenêtre de ce modèle est bien du côté « profond »",
             _tpm >= 100_000,
             f"{_tpm} tokens : l'économie de brève s'applique encore")

print("\n4. Le prompt de brève n'autorise pas la précision non sourcée")
# Garde-fou de lecture : la règle d'ancrage littéral doit rester écrite dans le
# prompt de brève. Donner plus de matière ne dispense pas de l'exiger.
_bas = P.SYSTEM_PROMPT_BREVE.lower()
verifier("le prompt de brève exige encore le fait littéralement présent",
         ("littéralement" in _bas or "literalement" in _bas
          or "figurer dans les sources" in _bas or "extraits fournis" in _bas),
         "la règle 5 de la charte n'est plus rappelée au format brève")

print("\n5. Le BUDGET D\'INJECTION amont suit aussi la fenêtre")
# Mesure du run 48044259179 (08/12) : 16 brèves générées, matière médiane
# 2 522 caractères, et 13 sur 16 sans AUCUNE donnée chiffrée -- pour
# 19 `chiffre_errone` relevés par la vérification. Le plafond amont
# (`BUDGET_MATIERE`) valait 2 600 : la profondeur corrigée dans `generate()`
# ne servait à rien tant que la matière était coupée EN AMONT.
import inspect as _inspect
import re as _re

_src_gen_art = _inspect.getsource(P.generer_article)

verifier("le budget d'injection de brève est conditionné à la fenêtre",
         'if article_type == \"breve\" and not _profond_inj:' in _src_gen_art,
         "l'override de brève ne regarde pas la fenêtre du modèle")

verifier("aucun override de brève inconditionnel ne subsiste en amont",
         'if article_type == \"breve\":' + chr(10) + '        SNIPPET_LEN_INJ'
         not in _src_gen_art,
         "un override inconditionnel recoupe encore la matière")

# PROPRIÉTÉ CENTRALE, celle que le commentaire du code réclamait déjà : le
# budget doit compter ce qui est RÉELLEMENT INJECTÉ par `generate()`. S'ils
# divergent, le budget compte des caractères qui ne partent jamais dans le
# prompt et la boucle s'arrête au mauvais moment. Déjà cassé une fois ici,
# et rejoué le 08/12 par un changement de fournisseur.


def _profondeur(source, nom):
    m = _re.search(nom + r'\s*=\s*\(?\s*(\d+)\s+if\s+_profond', source)
    return int(m.group(1)) if m else None


_inj = _profondeur(_src_gen_art, 'SNIPPET_LEN_INJ')
_gen = _profondeur(_inspect.getsource(P.generate), 'snippet_len')
verifier("le budget compte la profondeur réellement injectée",
         _inj is not None and _gen is not None and _inj == _gen,
         f'budget amont {_inj} car./source, generate() injecte {_gen}')

# Le nombre de sources ne sert pas de variable d'ajustement : la propriété
# verrouillée depuis le 15/08 est que seule la PROFONDEUR baisse.
verifier("le nombre de sources de brève n'est pas réduit par ce correctif",
         'MIN_SOURCES_INJ, MAX_SOURCES_INJ = 6, 8' in _src_gen_art,
         "les bornes de sources de brève ont changé")

print("\n" + "=" * 70)
if echecs:
    print(f"ÉCHEC — {len(echecs)} test(s) : " + ", ".join(echecs))
    sys.exit(1)
print("Tous les tests passent.")
