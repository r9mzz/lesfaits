# -*- coding: utf-8 -*-
"""Point d'entrée renforcé du pipeline Les Faits.

Il ajoute une consigne rédactionnelle spécialisée aux appels de génération,
consolide les retraits déclarés, exécute le pipeline historique sans le
dupliquer, puis lance les gardes éditoriaux sur les SEULS nouveaux articles.
"""
from __future__ import annotations

import copy
import os
import subprocess
import sys
from contextlib import nullcontext
from pathlib import Path

from reserve_verification_quota import reserved_verification_quota

ROOT = Path(__file__).resolve().parent.parent
PIPELINE = ROOT / "scripts" / "pipeline.py"

# Le pipeline historique n'attend que 15 minutes quand toutes les clés Groq
# sont temporairement au plafond TPD. Or le quota est une fenêtre glissante de
# 24 h et les crons GitHub peuvent être décalés de plusieurs heures d'un jour à
# l'autre : une clé consommée à 15 h la veille peut encore être bloquée lors
# d'un départ à 13 h le lendemain. Le budget global de génération reste borné à
# 4 h dans pipeline.py et le job GitHub à 5 h ; 150 minutes laissent donc encore
# au moins 90 minutes pour produire quelques articles solides plutôt que rendre
# immédiatement un lot vide.
GROQ_WAIT_MAX_MINUTES = int(os.getenv("GROQ_WAIT_MAX_MINUTES", "150"))

# Mode démonstrateur : continuer à tester les candidats jusqu'à obtenir au plus
# N articles qui passent la grille stricte de showcase_quality.py. Ce plafond
# porte sur les articles réellement acceptés, pas sur le nombre de tentatives.
#
# 0 = AUCUN plafond (décision de Nahil, 14/12) : tous les sujets retenus sont
# tentés. À 1, le run du 14/12 s'est arrêté après la première brève publiée et
# 17 des 36 sujets retenus n'ont jamais été essayés — autant de mesures perdues
# pour régler les paramètres. Les garde-fous éditoriaux sont INCHANGÉS : un
# article qui échoue un contrôle n'est toujours pas publié.
MAX_SHOWCASE_PUBLICATIONS = int(os.getenv("MAX_SHOWCASE_PUBLICATIONS", "2"))

EDITORIAL_ADDENDUM = r"""

CONSIGNE PREMIUM DE LISIBILITÉ — PRIORITÉ ABSOLUE :
- Un article intéressant n'est pas un article spectaculaire : il apporte des détails précis,
  une chronologie nette, des comparaisons utiles et des conséquences déjà établies par les sources.
- Chaque paragraphe doit faire avancer la compréhension. Supprime toute phrase générique,
  toute conclusion vide et toute répétition, y compris entre le résumé et le corps.
- Le résumé annonce le fait central une seule fois. « Les faits » établit ce qui s'est passé.
  « Contexte » explique uniquement ce qui permet de comprendre cet événement précis.
  « Nuances » expose uniquement une limite, une incertitude ou un désaccord réellement documenté.
  Une section sans matière distincte doit rester vide plutôt que d'être remplie.
- Chronologie obligatoire : choisis l'état le plus récent établi par les sources. Ne mélange jamais
  « devait/va/sera » et « a eu lieu/s'est produit » pour le même événement sans expliquer la transition.
- Ne qualifie jamais un fait d'« inédit », « historique », « record », « majeur » ou
  « révolutionnaire » si une source autorisée ne l'établit pas explicitement.
- Évite les titres télégraphiques. Écris un français naturel avec les articles et prépositions nécessaires.
- Quand plusieurs sources établissent la même affirmation, fusionne-les dans une attribution unique.
  Ne construis jamais une succession mécanique « Selon X… D'après Y… Selon Z… ».
- La neutralité n'est pas l'abstention : tu peux écrire qu'une affirmation n'est pas étayée si une
  source de vérification ou les données fournies l'établissent explicitement, en attribuant ce constat.
- N'ajoute aucun fait absent de la matière fournie. La précision prime toujours sur la longueur.

MODE VITRINE — LA SORTIE DOIT POUVOIR ÊTRE PUBLIÉE SANS RÉSERVE :
- Utilise AU MOINS 6 sources distinctes, réparties sur AU MOINS 5 domaines.
  Privilégie au moins 1 source primaire et 2 médias de référence ; à défaut,
  utilise au moins 5 médias de référence indépendants. Toutes les sources
  présentes dans le tableau final doivent être réellement appelées par une note [n].
- Le corps doit contenir au minimum 420 mots de faits, 180 mots de contexte et
  130 mots de nuances, en plusieurs paragraphes. Si la matière ne permet pas
  trois sections substantielles et réellement différentes, réponds uniquement
  HORS_PERIMETRE au lieu de remplir ou d'étirer le texte.
- Les trois intertitres éditoriaux sont obligatoires, spécifiques au sujet et
  ancrés dans leur section. « Les faits », « Contexte », « À retenir » ou tout
  autre libellé générique sont interdits.
- L'angle_reponse doit être une vraie question de lecteur, précise et non
  interchangeable. Le résumé doit comporter exactement trois phrases : fait,
  enjeu, puis limite ou incertitude.
- Répartis au moins 10 appels de notes [n] dans l'ensemble du texte. Une note
  ne remplace pas la synthèse : plusieurs sources qui établissent le même fait
  restent groupées sur une seule phrase.
"""

# Formulations qui ont été mesurées dans les logs comme menant presque
# systématiquement au rejet « sujet sensible » après avoir déjà consommé la
# rédaction et le fact-check. Le préfiltre reste volontairement ciblé sur une
# procédure judiciaire / une agression en cours : il ne bloque pas le mot
# générique « enquête » afin de préserver les enquêtes scientifiques, sociales
# ou statistiques parfaitement publiables.
SENSITIVE_PREFILTER_TERMS = (
    "plainte ",
    "porte plainte",
    "dépose plainte",
    "depose plainte",
    "enquête ouverte",
    "enquete ouverte",
    "enquête pénale",
    "enquete penale",
    "enquête judiciaire",
    "enquete judiciaire",
    "mise en examen",
    "mis en examen",
    "agression",
)


def _article_slugs(root: Path = ROOT) -> set[str]:
    articles_dir = root / "articles"
    if not articles_dir.exists():
        return set()
    return {path.stem for path in articles_dir.glob("*.html")}


def _generated_article_paths(before: set[str], root: Path = ROOT) -> set[Path]:
    """Retourne uniquement les fichiers créés pendant CE run.

    ``pipeline.py`` met à jour le bloc « à lire aussi » de nombreux anciens
    articles à chaque reconstruction. Leur présence dans ``git status`` ne doit
    jamais les faire passer pour des articles neufs. Les stubs de consolidation
    sont également créés avant la photographie ``before`` et sont donc exclus.
    """
    after = _article_slugs(root)
    return {
        (root / "articles" / f"{slug}.html").resolve()
        for slug in after - before
    }


def _patch_groq_generation_prompt() -> None:
    """Intercepte uniquement le prompt de rédaction, jamais le fact-checker."""
    try:
        import groq
    except Exception:
        return

    original = groq.Groq

    class _CompletionsProxy:
        def __init__(self, wrapped):
            self._wrapped = wrapped

        def create(self, *args, **kwargs):
            messages = kwargs.get("messages")
            if isinstance(messages, list):
                patched = copy.deepcopy(messages)
                for message in patched:
                    if message.get("role") != "system":
                        continue
                    content = message.get("content")
                    if not isinstance(content, str):
                        continue
                    is_writer = (
                        "IA rédactrice de Les Faits" in content
                        or "journal numérique français indépendant" in content
                    )
                    is_checker = "fact-checker" in content.lower()
                    if is_writer and not is_checker and "CONSIGNE PREMIUM DE LISIBILITÉ" not in content:
                        message["content"] = content + EDITORIAL_ADDENDUM
                kwargs["messages"] = patched
            return self._wrapped.create(*args, **kwargs)

        def __getattr__(self, name):
            return getattr(self._wrapped, name)

    class _ChatProxy:
        def __init__(self, wrapped):
            self._wrapped = wrapped
            self.completions = _CompletionsProxy(wrapped.completions)

        def __getattr__(self, name):
            return getattr(self._wrapped, name)

    class _ClientProxy:
        def __init__(self, wrapped):
            self._wrapped = wrapped
            self.chat = _ChatProxy(wrapped.chat)

        def __getattr__(self, name):
            return getattr(self._wrapped, name)

    def patched_groq(*args, **kwargs):
        return _ClientProxy(original(*args, **kwargs))

    groq.Groq = patched_groq


def _replace_once(source: str, marker: str, replacement: str, label: str) -> str:
    """Remplacement strict : jamais de patch silencieux sur une autre version."""
    if source.count(marker) != 1:
        raise RuntimeError(f"Marqueur {label} introuvable ou dupliqué dans pipeline.py")
    return source.replace(marker, replacement, 1)


def _apply_sensitive_topic_prefilter(source: str) -> str:
    """Rejette avant génération les procédures déjà condamnées par le fact-check.

    Le filtre historique possède déjà une BLACKLIST. On l'enrichit uniquement
    pour le run vitrine avec les formulations observées dans les rejets réels du
    8 août, au lieu de payer rédaction + vérification avant un rejet certain.
    """
    marker = "BLACKLIST = ["
    additions = "".join(f'\n    {term!r},' for term in SENSITIVE_PREFILTER_TERMS)
    return _replace_once(
        source,
        marker,
        marker + additions,
        "préfiltre sujets sensibles",
    )


def _apply_showcase_format_policy(source: str) -> str:
    """Aligne le pipeline historique sur les formats admis par la vitrine.

    ── 10/08 : la conversion en brève est RÉTABLIE ──────────────────────────
    Cette fonction désactivait la conversion parce que la grille vitrine
    refusait les brèves. Mesure sur 24 générations : le modèle rend 271, 278,
    300, 306 mots quand on lui en demande 600 — quatre sur quatre dans la même
    bande, c'est le plafond de matière des sources, pas de la variance. Avec le
    plancher article à 350 et la conversion coupée, ces textes étaient rejetés :
    quatre jours sans publication à partir du 05/08, et zéro article n'a jamais
    atteint la grille vitrine sur la période.

    `showcase_quality.validate_generated_article` accepte désormais le format
    brève avec sa propre grille (140 mots chapeau + faits, chapeau d'une
    phrase, 4 URL et 3 domaines, même hiérarchie de sources). Un texte de
    280 mots n'est pas un article de 600 raté, c'est une brève réussie — et la
    mesure du 03/08 lui donne raison : 0 correction sur 25 brèves contre 2 sur
    5 actus. Le quota d'articles longs reste inchangé : la brève n'est qu'un
    filet, pas le format par défaut.
    """
    # 26/11 — BREVES_UNIQUEMENT=1 : le journal se concentre sur les brèves
    # (chapeau d'une phrase + faits). Format court, donc rédigé à partir de ce
    # que les sources disent réellement, sans matière à combler.
    quota = "0" if os.getenv("BREVES_UNIQUEMENT", "").strip() == "1" else "max(30, nb_max)"
    source = _replace_once(
        source,
        "QUOTA_ARTICLES_LONGS = 30",
        f"QUOTA_ARTICLES_LONGS = {quota}",
        "budget formats vitrine",
    )
    return source


def _prepared_pipeline_source() -> str:
    """Prépare le pipeline historique pour un run qualité-first.

    Cinq adaptations sont appliquées sans modifier le fichier historique :
    préfiltre des procédures sensibles déjà condamnées par la vérification,
    attente du quota glissant, formats compatibles avec la grille vitrine,
    grille vitrine avant écriture HTML, puis arrêt après le nombre demandé
    d'articles réellement acceptés.
    """
    if not 15 <= GROQ_WAIT_MAX_MINUTES <= 180:
        raise ValueError(
            "GROQ_WAIT_MAX_MINUTES doit rester compris entre 15 et 180 minutes"
        )
    if not 0 <= MAX_SHOWCASE_PUBLICATIONS <= 50:
        raise ValueError(
            "MAX_SHOWCASE_PUBLICATIONS doit rester compris entre 0 (sans plafond) et 50"
        )

    source = PIPELINE.read_text(encoding="utf-8")
    source = _apply_sensitive_topic_prefilter(source)
    source = _apply_showcase_format_policy(source)
    source = _replace_once(
        source,
        "ATTENTE_MAX_LIBERATION = 15 * 60",
        f"ATTENTE_MAX_LIBERATION = {GROQ_WAIT_MAX_MINUTES} * 60",
        "ATTENTE_MAX_LIBERATION",
    )

    html_marker = "        try:\n            html = build_article_html(art, date_pub)"
    showcase_guard = """        from showcase_quality import validate_generated_article
        # Après le fact-check, la correction automatique peut recoller une
        # section en un seul bloc : on rejoue la mise en forme (découpage aux
        # frontières de phrases, sources jamais citées) qui ne change aucun mot
        # de fond. Fournisseur gratuit seulement, comme le reste du dispositif.
        if ANCRAGE_STRICT:
            # 22/12 : l'article d'origine manquait ici, alors que le premier
            # ancrage le lit. Depuis le 25/11, 31 des 46 phrases retirées à cette
            # étape (runs rejoués) étaient exactes, et 10 brèves touchées.
            _ok_av, _journal_av = ancrer_article(art, extra, contenu_origine=content,
                                                 url_origine=item.get("url") or "")
            for _ligne_av in _journal_av:
                print(f"     [ANCRAGE] (après vérification) phrase retirée — {_ligne_av}")
            if not _ok_av or _mots_totaux(art) < _seuils(article_type)["plancher"]:
                print("     [REJET ANCRAGE] (après vérification) la correction a introduit "
                      "du texte non étayé")
                return False
        if ETOFFER_AU_LIEU_DE_CONVERTIR or ANCRAGE_STRICT:
            for _fait_mef in _mise_en_forme_vitrine(art):
                print(f"     [MISE EN FORME] (après vérification) {_fait_mef}")
        _showcase_ok, _showcase_reasons = validate_generated_article(art, article_type)
        if not _showcase_ok:
            print("     [REJET VITRINE] " + " ; ".join(_showcase_reasons))
            return False
        print(
            f"     [VITRINE] ✓ article admis : {art.get('nb_mots', 0)} mots, "
            f"{len(art.get('sources') or [])} sources"
        )

        try:
            html = build_article_html(art, date_pub)"""
    source = _replace_once(source, html_marker, showcase_guard, "garde vitrine")

    cap_marker = '                    published_topics.add(item.get("title", ""))'
    cap_replacement = cap_marker + f"""
                    if len(new_pub) >= {MAX_SHOWCASE_PUBLICATIONS}:
                        print(
                            "  [VITRINE] Objectif atteint : "
                            f"{{len(new_pub)}} article(s) premium accepté(s)."
                        )
                        break"""
    if MAX_SHOWCASE_PUBLICATIONS:
        source = _replace_once(source, cap_marker, cap_replacement, "plafond vitrine")

    compile(source, str(PIPELINE), "exec")
    print(
        f"[PRÉVOL] Attente Groq : {GROQ_WAIT_MAX_MINUTES} min ; "
        + (f"objectif vitrine : {MAX_SHOWCASE_PUBLICATIONS} article(s) maximum"
           if MAX_SHOWCASE_PUBLICATIONS else
           "aucun plafond de publication : tous les sujets retenus sont tentés")
    )
    return source


def _run_legacy_pipeline() -> None:
    old_argv0 = sys.argv[0]
    sys.argv[0] = str(PIPELINE)
    namespace = {
        "__name__": "__main__",
        "__file__": str(PIPELINE),
        "__package__": None,
        "__cached__": None,
    }
    # Pour une vraie génération, le module de vérification est chargé avec
    # toutes les clés avant que les clés réservées soient masquées du pipeline
    # de rédaction. Dry-run et rebuild ne consomment aucun quota.
    real_generation = "--dry-run" not in sys.argv[1:] and "--rebuild" not in sys.argv[1:]
    quota_scope = reserved_verification_quota() if real_generation else nullcontext()
    try:
        with quota_scope:
            try:
                source = _prepared_pipeline_source()
                exec(compile(source, str(PIPELINE), "exec"), namespace)
            except SystemExit as exc:
                if exc.code not in (None, 0):
                    raise
    finally:
        sys.argv[0] = old_argv0


def main() -> int:
    os.chdir(ROOT)
    args = set(sys.argv[1:])

    retirement = {"changed": False}
    # Un dry-run doit rester totalement sans effet de bord. Tous les autres
    # modes appliquent les consolidations avant que le pipeline reconstruise
    # ses index ou sélectionne de nouveaux sujets.
    if "--dry-run" not in args:
        from apply_retirements import apply_retirements
        retirement = apply_retirements(ROOT)

    # Photographie APRÈS consolidation et AVANT génération : les gardes ne
    # contrôleront que les nouveaux fichiers, jamais les anciens articles dont
    # le bloc de bas de page a été rafraîchi pendant le rebuild.
    article_slugs_before = _article_slugs(ROOT)

    _patch_groq_generation_prompt()
    _run_legacy_pipeline()

    if "--dry-run" in args or "--rebuild" in args:
        return 0

    generated_paths = _generated_article_paths(article_slugs_before, ROOT)
    print(f"[GARDE ÉDITORIAL] {len(generated_paths)} fichier(s) réellement nouveau(x) à contrôler.")

    import editorial_quality
    import editorial_depth

    # Les deux modules gardent un repli basé sur git status pour leur usage
    # autonome. Dans le vrai pipeline, on impose la liste exacte calculée ici.
    editorial_quality._changed_article_paths = lambda: set(generated_paths)
    quality = editorial_quality.process_generated_articles(ROOT)

    # Un article rejeté par le premier garde n'existe plus : ne pas le reparcourir.
    editorial_depth._changed_article_paths = lambda: {
        path for path in generated_paths if path.exists()
    }
    depth = editorial_depth.process_editorial_depth(ROOT)

    if retirement.get("changed") or quality.get("needs_rebuild") or depth.get("needs_rebuild"):
        print("[GARDE ÉDITORIAL] Reconstruction des pages après consolidation/retrait…")
        subprocess.run(
            [sys.executable, str(PIPELINE), "--rebuild"],
            cwd=ROOT, check=True,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())