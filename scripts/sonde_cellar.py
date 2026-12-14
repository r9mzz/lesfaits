# -*- coding: utf-8 -*-
"""Sonde CELLAR — mesurer AVANT de brancher (14/12).

Le run du 14/12 a montré que les pages officielles européennes ne se lisent pas
depuis le runner (EUR-Lex et Parlement : défi JavaScript ; Conseil : Cloudflare).
CELLAR, le dépôt de l'Office des publications de l'UE, est l'accès prévu pour les
machines : un point SPARQL pour CHERCHER un texte, et une négociation de contenu
pour le LIRE par son numéro CELEX. Deux lectures ont réussi par ce chemin le
14/12 ; la recherche n'a jamais été essayée.

Cette sonde n'écrit rien. Elle répond à trois questions, chiffres à l'appui :
  1. le point SPARQL répond-il depuis le runner, et en combien de temps ?
  2. une recherche par mots du titre ramène-t-elle des textes récents pertinents ?
  3. ces textes se lisent-ils en entier (CELEX → texte) ?

Usage : python scripts/sonde_cellar.py "tabac vapotage" "intelligence artificielle"
"""
from __future__ import annotations

import json
import sys
import time
import unicodedata

import requests

SPARQL = "https://publications.europa.eu/webapi/rdf/sparql"
CELEX_URL = "https://publications.europa.eu/resource/celex/{}"
UA = {"User-Agent": "LesFaits-sonde/1.0 (+https://lesfaits.info)"}


def _sans_accent(s: str) -> str:
    s = unicodedata.normalize("NFD", s.lower())
    return "".join(c for c in s if unicodedata.category(c) != "Mn")


def requete_sparql(mots: list[str], depuis: str = "2025-01-01", limite: int = 10) -> str:
    """Textes dont le titre FRANÇAIS contient tous les mots, les plus récents d'abord."""
    filtres = "\n".join(
        f'  FILTER(CONTAINS(LCASE(STR(?titre)), "{m.lower().replace(chr(34), "")}"))'
        for m in mots)
    return f"""PREFIX cdm: <http://publications.europa.eu/ontology/cdm#>
PREFIX xsd: <http://www.w3.org/2001/XMLSchema#>
SELECT DISTINCT ?celex ?titre ?date WHERE {{
  ?work cdm:resource_legal_id_celex ?celex ;
        cdm:work_date_document ?date .
  FILTER(?date >= "{depuis}"^^xsd:date)
  ?expr cdm:expression_belongs_to_work ?work ;
        cdm:expression_uses_language <http://publications.europa.eu/resource/authority/language/FRA> ;
        cdm:expression_title ?titre .
{filtres}
}} ORDER BY DESC(?date) LIMIT {limite}"""


def chercher(mots: list[str]) -> tuple[list[dict], float, str]:
    t0 = time.time()
    try:
        r = requests.get(SPARQL, params={"query": requete_sparql(mots),
                                         "format": "application/sparql-results+json"},
                         headers=UA, timeout=60)
        dt = time.time() - t0
        if r.status_code != 200:
            return [], dt, f"http_{r.status_code} {r.text[:200]!r}"
        lignes = r.json().get("results", {}).get("bindings", [])
        return ([{k: v["value"] for k, v in l.items()} for l in lignes], dt, "ok")
    except Exception as e:  # noqa: BLE001
        return [], time.time() - t0, f"{type(e).__name__}: {str(e)[:200]}"


def lire(celex: str) -> tuple[int, str, str]:
    """(statut, type de contenu, début du texte) en suivant les redirections."""
    try:
        r = requests.get(CELEX_URL.format(celex), timeout=30, headers={
            **UA, "Accept": "application/xhtml+xml,text/html;q=0.9",
            "Accept-Language": "fra"})
        ctype = r.headers.get("Content-Type", "")
        if "html" in ctype or "xml" in ctype:
            from bs4 import BeautifulSoup
            txt = " ".join(BeautifulSoup(r.text, "html.parser").get_text(" ").split())
        else:
            txt = r.text[:300]
        return r.status_code, ctype, txt
    except Exception as e:  # noqa: BLE001
        return -1, type(e).__name__, str(e)[:200]


def main(sujets: list[str]) -> int:
    reussites = 0
    for sujet in sujets:
        mots = [m for m in sujet.lower().split() if len(m) >= 4] or sujet.lower().split()
        print(f"\n=== « {sujet} » — mots {mots}")
        res, dt, etat = chercher(mots)
        print(f"  SPARQL : {etat} · {dt:.1f} s · {len(res)} résultat(s)")
        for r in res[:5]:
            print(f"   - {r.get('date', '?')[:10]}  {r.get('celex')}  {r.get('titre', '')[:110]}")
        for r in res[:2]:
            st, ct, txt = lire(r["celex"])
            print(f"  LECTURE {r['celex']} : statut={st} · {ct[:40]} · {len(txt)} car. · {txt[:120]!r}")
            reussites += len(txt) > 500
    print(f"\nBILAN : {reussites} texte(s) lu(s) en entier (> 500 car.)")
    return 0 if reussites else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:] or ["tabac", "intelligence artificielle", "vapotage"]))
