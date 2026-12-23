# -*- coding: utf-8 -*-
"""Pages lues dans le bon encodage, et paragraphes qui gardent leur majuscule
quand une attribution est retirée (23/12)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import requests  # noqa: E402

import pipeline as P  # noqa: E402

TEXTE = "Février : l’usine à l’arrêt, a annoncé la direction."


def rep(brut: bytes, ctype: str) -> requests.Response:
    r = requests.Response()
    r.status_code, r._content = 200, brut
    r.headers["Content-Type"] = ctype
    r.encoding = requests.utils.get_encoding_from_headers(r.headers)
    return r


# Radio France, Numerama : pas de charset annoncé, page en UTF-8.
assert TEXTE not in rep(TEXTE.encode(), "text/html").text  # le défaut de requests
assert P._html_decode(rep(TEXTE.encode(), "text/html")) == TEXTE
# charset donné par la page elle-même
vieux = '<meta charset="windows-1252"><p>Février à l’arrêt</p>'
assert P._html_decode(rep(vieux.encode("cp1252"), "text/html")) == vieux
# charset annoncé par le serveur : on le respecte
assert P._html_decode(rep("Février".encode("latin-1"), "text/html; charset=iso-8859-1")) == "Février"
assert P._html_decode(rep(TEXTE.encode(), "text/html; charset=utf-8")) == TEXTE
# octets illisibles, page vide : jamais d'erreur
assert isinstance(P._html_decode(rep(b"\xff\xfe\x00abc", "text/html")), str)
assert P._html_decode(rep(b"", "text/html")) == ""

art = {"titre": "t", "resume": ["Au moins 31 morts."],
       "sources": [{"institution": "Le Monde"}],
       "corps": {"faits": "Une route est coupée.\n\nSelon Reporter Imaginaire, la catastrophe s’est "
                          "déroulée à San Gaban.", "contexte": "", "nuances": ""}}
faits = P.strip_attributions_invalides(art)["corps"]["faits"]
assert "\n\nLa catastrophe" in faits, repr(faits)
# Consignes du rédacteur de brèves : bilan le plus récent, programme ≠ fait accompli.
assert "écris le PLUS RÉCENT" in P.SYSTEM_PROMPT_BREVE and "JAMAIS comme accompli" in P.SYSTEM_PROMPT_BREVE
print("OK test_encodage_pages")
