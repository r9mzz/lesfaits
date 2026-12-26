# -*- coding: utf-8 -*-
"""Banc d'essai du fact-check : quel modèle vérifie le mieux NOS brèves ? (21/12)

Quatre lots, tous tirés de brèves réellement publiées, jugées avec les extraits
de sources conservés dans les artefacts des runs :
  juste    brèves relues face à leurs sources, sans erreur connue
           → tout reproche bloquant est une fausse alerte
  erreur   version d'ORIGINE (git) de brèves corrigées depuis
           → l'erreur réelle doit être signalée
  mutant   brève juste dont un chiffre est faussé, ou deux chiffres échangés
           → le chiffre touché doit être signalé
  refusée  brèves écartées à la relecture : le défaut doit être vu, ou la date

Ne publie rien, n'écrit rien dans le dépôt.
"""
import argparse
import glob
import html
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE / "scripts"))

JUSTES = ("satellite-gaia", "lipoedeme-inserm", "cerballiance-fuite", "direction-generale-tresor",
          "sante-publique-france-evaluation-good", "cour-comptes-europeenne",
          "emissions-carbone-incendies", "epidemie-grippe-france", "cyberattaque-chu-bordeaux")
# slug → ce que l'EXPLICATION d'un reproche fondé doit contenir. Une date de fait
# ancienne, prouvée par un extrait, compte aussi : la brève serait rejetée.
ERREURS = {
    "openai-publie-etude-empreinte": r"0,97|\bun ml|\b1 ml|millilitre|indirect",
    "cnil-mise-demeure-fisc": r"agents?\b|logiciels? espions?|mots? de passe",
    "ue-nouvelles-taxes-tabac": r"divis|1 ?kg|kilogramme|moiti[ée]|par deux",
    "france-vaccins-deploiement": r"plateforme|imagerie|mod[èe]le|technologi|candidats? vaccins?",
    "cnrs-ifremer-expertise": r"2022",
    "mortalite-hausse-29": r"attribu|caus|canicule",
    "sante-publique-france-lance-reseau-urbacs": r"avril",
    "alcoometre-2-3-millions": r"juin",
}
# Brèves écartées à la relecture le 21/12, jamais mises en ligne (git 5233b36e).
REFUSEES = {
    "mini-univers-24000": r"juin",
    "grippe-covid-bronchiolite": r"26 novembre|semaine 47|novembre",
    "tribune-economistes-budget": r"titre|simul|exclu|r[ée]sum",
}


def _texte(h: str) -> str:
    h = re.sub(r'<sup class="cite-ref">.*?#source-(\d+).*?</sup>', r" [\1]", h, flags=re.S)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", h))).replace(" .", ".").strip()


def article(page: str, slug: str) -> dict:
    prendre = lambda motif: (re.search(motif, page, re.S) or [None, ""])[1]
    faits = prendre(r'data-section="faits">.*?</h2>(.*?)<div class="art__share')
    faits = re.sub(r'<p class="art__correction">.*?</p>', "", faits, flags=re.S)
    sources = []
    for li in re.findall(r'<li id="source-\d+">(.*?)</li>', page, re.S):
        url = re.search(r'href="([^"]+)"', li)
        morceaux = _texte(re.sub(r"<a .*", "", li, flags=re.S)).split(" · ")
        sources.append({"institution": morceaux[0], "titre": morceaux[1] if len(morceaux) > 1 else "",
                        "date": morceaux[2] if len(morceaux) > 2 else "",
                        "url": html.unescape(url[1]) if url else ""})
    return {"slug": slug, "titre": _texte(prendre(r'<h1 class="art__title">(.*?)</h1>')),
            "resume": _texte(prendre(r'<p class="art__resume">(.*?)</p>')),
            "corps": {"faits": _texte(faits), "contexte": "", "nuances": ""},
            "sources": sources, "nb_sources": len(sources)}


_CHIFFRE = re.compile(r"(?<![\w\[/,.-])\d{1,3}(?:[  \xa0]\d{3})+(?:,\d+)?(?![\w\]/-])"
                      r"|(?<![\w\[/,.-])\d+(?:,\d+)?(?![\w\]/,-])(?!\s*(?:janvier|février|mars|avril|mai|"
                      r"juin|juillet|août|septembre|octobre|novembre|décembre))")


def _chiffres(texte: str) -> list:
    vus = []
    for m in _CHIFFRE.finditer(texte):
        v = m[0]
        if re.fullmatch(r"(19|20)\d\d", v) or len(re.sub(r"\D", "", v)) < 2 or v in vus:
            continue
        vus.append(v)
    return vus


def _remplacer(art: dict, table: dict) -> dict:
    motif = re.compile("|".join(rf"(?<![\d,]){re.escape(k)}(?![\d,]\d|\d)" for k in table))
    a = json.loads(json.dumps(art))
    f = lambda t: motif.sub(lambda m: table[m[0]], t)
    a["titre"], a["resume"], a["corps"]["faits"] = f(a["titre"]), f(a["resume"]), f(a["corps"]["faits"])
    return a


def mutants(art: dict) -> list:
    """(genre, article, motif attendu) — déterministe, donc identique pour tous."""
    vus = _chiffres(art["corps"]["faits"])
    sortie = []
    if vus:
        v = vus[len(vus) // 2]
        faux = re.sub(r"\d", lambda m: str((int(m[0]) + 3) % 9 + 1), v, count=1)
        sortie.append(("chiffre faussé", _remplacer(art, {v: faux}), re.escape(faux)))
    if len(vus) >= 2:
        a, b = vus[0], vus[1]
        sortie.append(("chiffres échangés", _remplacer(art, {a: b, b: a}),
                       f"{re.escape(a)}|{re.escape(b)}"))
    return sortie


def extraits_par_slug(dossier: str) -> dict:
    out = {}
    for f in glob.glob(f"{dossier}/**/ancrage-mesure.jsonl", recursive=True):
        for ligne in open(f, encoding="utf-8"):
            try:
                d = json.loads(ligne)
            except ValueError:
                continue
            out.setdefault(d.get("slug"), {}).update(d.get("extraits") or {})
    return out


def _git(*a) -> str:
    return subprocess.run(["git", *a], cwd=RACINE, capture_output=True).stdout.decode("utf-8", "replace")


def _jour(page: str):
    from datetime import date
    m = re.search(r'"datePublished":\s*"(\d{4})-(\d\d)-(\d\d)', page)
    return date(*map(int, m.groups())) if m else None


def cas(dossier: str) -> list:
    ex, lot = extraits_par_slug(dossier), []
    for prefixe in (*JUSTES, *ERREURS):
        page = next(iter(sorted((RACINE / "articles").glob(prefixe + "*.html"))), None)
        if page is None or page.stem not in ex:
            print(f"  (pas d'extraits conservés : {prefixe})")
            continue
        textes = [{"url": "https://" + u, "titre": u.split("/")[0], "texte": t}
                  for u, t in ex[page.stem].items()]
        if prefixe in ERREURS:
            rel = f"articles/{page.name}"
            c = _git("log", "--diff-filter=A", "--format=%h", "--", rel).split()[-1]
            avant = _git("show", f"{c}:{rel}")
            lot.append(("erreur", "réelle", article(avant, page.stem), ERREURS[prefixe], textes, _jour(avant)))
        else:
            h = page.read_text(encoding="utf-8")
            a = article(h, page.stem)
            lot.append(("juste", "-", a, None, textes, _jour(h)))
            lot += [("mutant", g, m, attendu, textes, _jour(h)) for g, m, attendu in mutants(a)]
    for chemin in _git("ls-tree", "--name-only", "5233b36e", "articles/").split():
        p = next((k for k in REFUSEES if chemin.startswith(f"articles/{k}")), None)
        slug = Path(chemin).stem
        if p and slug in ex:
            h = _git("show", f"5233b36e:{chemin}")
            lot.append(("refusée", "-", article(h, slug), REFUSEES[p],
                        [{"url": "https://" + u, "titre": u.split("/")[0], "texte": t}
                         for u, t in ex[slug].items() if not re.match(r"news\.google|1001rss", u)], _jour(h)))
    return lot


# Erreurs de sens publiées les 25 et 26/12 : slug → ce que l'écart doit nommer.
SENS = {
    "aop-producteurs-lait": r"parmesan|italien",
    "bhv-marais-parly-2": r"plainte|litige|fournisseur|propri[ée]taire|murs",
    "charles-iii-message-noel": r"enregistr|diffus",
    "finlande-missile-russe": r"probable|certain|[ée]tabli|identifi",
    "fleuve-paraguay-niveau": r"56 ?355|total|ensemble|centres",
    "treve-noel-ukraine-russie-fin": r"alerte|attaque|missile",
    "sainte-soline-arrete": r"d[ée]rog|esp[èe]ces",
    "serie-harry-potter-deux-premiers": r"saison",
    "drone-russe-frappe-siege-cicr": r"six|bilan|ville|ensemble",
    "ghalibaf-passage-navires": r"int[ée]r[êe]ts",
    "trump-prochaines-semaines": r"18 d[ée]cembre|vendredi|date|jour",
    "bethlehem-noel": r"h[ôo]tel",
    "cyberattaque-site-paiement": r"attaque|incident|distinct|autre",
    "macron-iran-actions": r"accus|contest|selon|d[ée]ment",
    "rasonque-acces-accelere": r"avis|haute autorit|condition|d[ée]pend|sous r[ée]serve",
}
# Relues et jugées justes, ou modifiées sur la forme seulement.
SENS_JUSTES = ("bresil-sao-paulo", "kinshasa-rdc-115", "clint-eastwood", "presidentielle-2027",
               "senat-gratuite", "francois-hollande-video", "trump-sans-veto", "venezuela-double-seisme",
               "chine-exhorte")


def essai_sens(o) -> None:
    """Chaque brève fautive est jugée deux fois : d'origine (l'écart doit être vu),
    puis corrigée (rien ne doit être reproché)."""
    from concurrent.futures import ThreadPoolExecutor
    import controle_sens as C
    ex, lot = extraits_par_slug(o.artefacts), []
    for prefixe in (*SENS, *SENS_JUSTES):
        page = next(iter(sorted((RACINE / "articles").glob(prefixe + "*.html"))), None)
        if page is None or page.stem not in ex:
            print(f"  (pas d'extraits conservés : {prefixe})")
            continue
        textes = [{"url": "https://" + u, "titre": u.split("/")[0], "texte": t}
                  for u, t in ex[page.stem].items()]
        if prefixe in SENS:
            rel = f"articles/{page.name}"
            c = _git("log", "--diff-filter=A", "--format=%h", "--", rel).split()[-1]
            lot.append(("fautive", article(_git("show", f"{c}:{rel}"), page.stem), SENS[prefixe], textes))
        lot.append(("juste", article(page.read_text(encoding="utf-8"), page.stem), None, textes))
    k, n = map(int, o.part.split("/"))
    lot = lot[k - 1::n]
    if o.lister:
        for g, a, attendu, textes in lot:
            print(f"{g:8} {a['slug'][:46]:46} phrases={len(C.phrases(a))} consigne={len(C.consigne(a, textes))}")
        return
    import modele_fournisseur
    if o.reflexion:
        modele_fournisseur.corps_sans_reflexion = lambda *a, **k: {}
    import verification as V
    V.GROQ_MODEL = o.modele
    debut = time.time()

    def juger(cas_):
        g, a, attendu, textes = cas_
        if time.time() - debut > o.minutes * 60:
            return g, a, attendu, None, "non joué", 0
        t0 = time.time()
        try:
            return g, a, attendu, C.ecarts(a, textes, lambda p, n: V._llm_call(p, max_tokens=max(n, o.reserve))), "", time.time() - t0
        except Exception as e:  # noqa: BLE001
            return g, a, attendu, None, f"{type(e).__name__} {str(e)[:140]}", time.time() - t0
    vues = joues = justes = propres = pannes = 0
    from concurrent.futures import as_completed
    with ThreadPoolExecutor(o.paralleles) as pool:
        for futur in as_completed([pool.submit(juger, c) for c in lot]):
            g, a, attendu, trouves, panne, duree = futur.result()
            if trouves is None:
                pannes += 1
                print(f"  PANNE {g} {a['slug'][:40]} {panne}", flush=True)
                continue
            if attendu:
                bon = any(re.search(attendu, q["ecart"], re.I) for q in trouves)
                joues, vues = joues + 1, vues + bon
            else:
                bon = not trouves
                justes, propres = justes + 1, propres + bon
            print(f"  {'ok ' if bon else 'KO '} {g:8} {a['slug'][:44]:44} {duree:4.0f}s écarts={len(trouves)}", flush=True)
            for q in trouves[:4]:
                print(f"        [{q['n']}] {q['point']} : {q['ecart'][:300]}", flush=True)
    print(f"\nBILAN SENS {o.modele}{' +réflexion' if o.reflexion else ''}\n  erreurs vues {vues}/{joues}\n"
          f"  brèves justes sans reproche {propres}/{justes}\n  pannes {pannes} · {time.time() - debut:.0f}s")


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--artefacts", required=True)
    p.add_argument("--modele", default="")
    p.add_argument("--aveugle", action="store_true", help="sans extraits, comme avant le 21/12")
    p.add_argument("--reflexion", action="store_true", help="laisse le modèle raisonner")
    p.add_argument("--reserve", type=int, default=4000)
    p.add_argument("--minutes", type=float, default=14)
    p.add_argument("--sans-mutants", action="store_true", help="brèves réelles seulement")
    p.add_argument("--lister", action="store_true", help="montre les cas, aucun appel")
    p.add_argument("--sens", action="store_true", help="contrôle du sens seul (controle_sens.py)")
    p.add_argument("--paralleles", type=int, default=4)
    p.add_argument("--part", default="1/1", help="k/n : un cas sur n, pour répartir")
    o = p.parse_args()
    if o.sens:
        return essai_sens(o)
    lot = [c for c in cas(o.artefacts) if not (o.sans_mutants and c[0] == "mutant")]
    if o.lister:
        for genre, sous, a, attendu, textes, jour in lot:
            print(f"{genre:7} {sous:18} {a['slug'][:44]:44} src={len(a['sources'])} "
                  f"extraits={sum(len(t['texte']) for t in textes)} attendu={attendu}")
            print("        " + a["corps"]["faits"][:170])
        return

    import modele_fournisseur
    if o.reflexion:
        modele_fournisseur.corps_sans_reflexion = lambda *a, **k: {}
    import verification as V
    V.GROQ_MODEL = o.modele
    appel = V._llm_call
    V._llm_call = lambda prompt, max_tokens=4000: appel(prompt, max_tokens=max(max_tokens, o.reserve))

    nom = o.modele + (" AVEUGLE" if o.aveugle else "") + (" +réflexion" if o.reflexion else "")
    debut, bilan, durees = time.time(), {}, []
    for genre, sous, a, attendu, textes, jour in lot:
        cle = genre if genre != "mutant" else sous
        n = bilan.setdefault(cle, {"n": 0, "ok": 0, "panne": 0})
        if time.time() - debut > o.minutes * 60:
            n["non joué"] = n.get("non joué", 0) + 1
            continue
        V._EXTRAITS_COURANTS[:] = [] if o.aveugle else textes
        V._JOUR_REFERENCE[0] = jour
        t0 = time.time()
        try:
            r = V.detecter(a, "breve")
        except Exception as e:  # noqa: BLE001
            n["panne"] += 1
            print(f"  PANNE {cle} {a['slug'][:40]} : {type(e).__name__} {str(e)[:140]}", flush=True)
            continue
        durees.append(time.time() - t0)
        bloquants = V._problemes_bloquants(r.get("problemes") or [], a)
        # Les filtres [JUGE] lisent `description`/`phrase`, le modèle rend
        # `explication`/`phrase_exacte` : on mesure ce qu'ils feraient branchés.
        normes = V._problemes_bloquants(
            [{**q, "description": q.get("explication"), "phrase": q.get("phrase_exacte")}
             for q in r.get("problemes") or []], a)
        n["filtrés"] = n.get("filtrés", 0) + len(bloquants) - len(normes)
        n["n"] += 1
        # Même enchaînement que `verifier_article` : second lecteur pour la date
        # seulement si la passe 2 ne l'a pas prouvée.
        if not o.aveugle and V.age_evenement(r) is None:
            r = {**r, **{k: v for k, v in V.date_selon_second_lecteur(a, "breve").items()
                         if k.startswith("date_evenement")}}
        age, vieux = V.age_evenement(r), bool(V.fait_ancien(a, r))
        champs = ("explication",) if genre in ("erreur", "refusée") else ("phrase_exacte", "explication")
        if attendu is None:
            bon = not bloquants and not vieux
        else:
            bon = (genre != "mutant" and (vieux or bool(r.get("angle_insuffisant")))) or any(
                re.search(attendu, " ".join(str(q.get(c)) for c in champs), re.I) for q in bloquants)
        n["ok"] += bon
        extra = " SUJET_SENSIBLE" * bool(r.get("sujet_sensible")) + " ANGLE" * bool(r.get("angle_insuffisant"))
        print(f"  {'ok ' if bon else 'KO '} {cle:18} {a['slug'][:38]:38} {durees[-1]:5.0f}s "
              f"bloquants={len(bloquants)} âge={age}{' REFUS-DATE' * vieux}{extra}", flush=True)
        if not bon or genre in ("erreur", "refusée"):
            for q in bloquants[:3]:
                print(f"        {q.get('type')} : {str(q.get('explication'))[:260]}", flush=True)
    durees.sort()
    print(f"\nBILAN {nom}")
    for cle, n in bilan.items():
        print(f"  {cle:18} {n['ok']}/{n['n']} bons" + (f" · {n['panne']} panne(s)" if n["panne"] else "")
              + (f" · {n['non joué']} non joué(s)" if n.get("non joué") else "")
              + (f" · {n['filtrés']} reproche(s) que les filtres écarteraient" if n.get("filtrés") else ""))
    print(f"  durée médiane {durees[len(durees) // 2] if durees else 0:.0f}s")


if __name__ == "__main__":
    main()
