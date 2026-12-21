"""Régression : configuration fournisseur atomique et modèle runtime cohérent."""
from provider_runtime_guard import validate_provider_access, validate_provider_env


def expect_ok(env):
    validate_provider_env(env)
    return env


def expect_fail(env):
    try:
        validate_provider_env(env)
    except RuntimeError as exc:
        assert "LLM_BASE_URL" in str(exc)
        assert "LLM_API_KEY" in str(exc)
        return
    raise AssertionError("configuration fournisseur partielle acceptée")


# Groq par défaut : aucune configuration fournisseur externe.
expect_ok({})
expect_ok({"LLM_BASE_URL": "", "LLM_API_KEY": ""})
expect_ok({"LLM_BASE_URL": "   ", "LLM_API_KEY": "   "})

# Fournisseur externe correctement configuré.
mistral = expect_ok({
    "LLM_BASE_URL": "https://api.mistral.ai/v1",
    "LLM_API_KEY": "secret",
    # Reproduit exactement le fallback injecté trop tôt par run_pipeline_v3.py.
    "GROQ_MODEL_OVERRIDE": "openai/gpt-oss-120b",
})
assert mistral["GROQ_MODEL_OVERRIDE"] == "mistral-large-latest", (
    "Le prévol doit remplacer le fallback Groq injecté par V3 quand la base est Mistral."
)

# Un override Mistral explicite reste prioritaire.
custom = expect_ok({
    "LLM_BASE_URL": "https://api.mistral.ai/v1",
    "LLM_API_KEY": "secret",
    "GROQ_MODEL_OVERRIDE": "mistral-medium-latest",
})
assert custom["GROQ_MODEL_OVERRIDE"] == "mistral-medium-latest"

# Base externe activée mais secret absent/vide.
expect_fail({"LLM_BASE_URL": "https://api.mistral.ai/v1"})
expect_fail({"LLM_BASE_URL": "https://api.mistral.ai/v1", "LLM_API_KEY": ""})
expect_fail({"LLM_BASE_URL": "https://api.mistral.ai/v1", "LLM_API_KEY": "   "})

# Défaut symétrique : une clé fournisseur seule remplace les clés Groq dans
# pipeline.py alors que l'URL reste Groq. Le prévol doit l'arrêter avant réseau.
expect_fail({"LLM_API_KEY": "secret"})
expect_fail({"LLM_BASE_URL": "", "LLM_API_KEY": "secret"})
expect_fail({"LLM_BASE_URL": "   ", "LLM_API_KEY": "secret"})


class FakeResponse:
    def __init__(self, status_code, text=""):
        self.status_code = status_code
        self.text = text


def fake_post_from(statuses, calls):
    remaining = iter(statuses)

    def post(url, **kwargs):
        calls.append((url, kwargs))
        status = next(remaining)
        return FakeResponse(status, f"status={status}")

    return post


# Régression run #297 : une clé 402 puis des clés 403 tier_not_allowed ne doit
# plus faire tenter des dizaines de sujets. Si TOUTES les clés ont une panne
# permanente, le run échoue avant la collecte.
env_permanent = {
    "LLM_BASE_URL": "https://api.mistral.ai/v1",
    "LLM_API_KEY": "key1",
    "LLM_API_KEY_2": "key2",
    "LLM_API_KEY_3": "key3",
    "GROQ_MODEL_OVERRIDE": "mistral-large-latest",
}
calls = []
try:
    validate_provider_access(env_permanent, post=fake_post_from([402, 403, 403], calls))
except RuntimeError as exc:
    message = str(exc)
    assert "mistral-large-latest" in message
    assert "402" in message and "403" in message
    assert "avant collecte" in message
else:
    raise AssertionError("trois refus permanents fournisseur n'ont pas arrêté le prévol")
assert len(calls) == 3
assert all(call[1]["json"]["model"] == "mistral-large-latest" for call in calls)

# Une clé refusée n'interdit pas le run si une autre clé a réellement accès.
calls = []
validate_provider_access(env_permanent, post=fake_post_from([403, 200], calls))
assert len(calls) == 2

# Un incident transitoire ne doit pas être transformé en panne permanente :
# le pipeline possède déjà ses retries pour 429/5xx/réseau.
calls = []
validate_provider_access(env_permanent, post=fake_post_from([503, 403, 403], calls))
assert len(calls) == 3

# NVIDIA NIM gratuit : si la sonde expire sur TOUTES les clés, on arrête avant la
# collecte (un run entier se perdait en timeouts), mais seulement pour ce
# fournisseur — ailleurs un timeout reste un incident transitoire.
class _Expire(Exception):
    pass


_Expire.__name__ = "APITimeoutError"


def post_qui_expire(*args, **kwargs):
    raise _Expire("Request timed out.")


env_nvidia = {
    **env_permanent,
    "LLM_BASE_URL": "https://integrate.api.nvidia.com/v1",
    "GROQ_MODEL_OVERRIDE": "google/gemma-4-31b-it",
}
try:
    pauses = []
    validate_provider_access(env_nvidia, post=post_qui_expire, dormir=pauses.append)
except RuntimeError as exc:
    assert "injoignable" in str(exc) and "avant collecte" in str(exc)
else:
    raise AssertionError("une sonde NVIDIA expirée sur toutes les clés n'a pas arrêté le prévol")
validate_provider_access(env_permanent, post=post_qui_expire)  # Mistral : transitoire

# 21/12 — un silence PASSAGER ne doit plus coûter le créneau, un silence durable
# arrête toujours le run, et l'attente reste loin du plafond du job (300 min).
assert pauses, "abandon sans nouvelle sonde"
assert sum(pauses) < 3600, pauses
essais = []
def post_muet_puis_ok(*args, **kwargs):
    essais.append(1)
    if len(essais) < 3:
        return post_qui_expire()
    return FakeResponse(200, "{}")
validate_provider_access(env_nvidia, post=post_muet_puis_ok, dormir=lambda s: None)
assert len(essais) == 3, essais

# 21/12 — NVIDIA « 400 DEGRADED function cannot be invoked » : modèle hors
# service. Le prévol doit arrêter le run ; un 400 au corps quelconque, lui,
# reste transitoire (on ne conclut pas à une panne sur un défaut inconnu).
def post_degrade(url, headers=None, json=None, timeout=None):
    return FakeResponse(400, '{"status":400,"title":"Bad Request","detail":"Function id \'x\': DEGRADED function cannot be invoked"}')
try:
    attentes = []
    validate_provider_access(env_nvidia, post=post_degrade, dormir=attentes.append)
except RuntimeError as exc:
    assert "400" in str(exc) and "DEGRADED" in str(exc), exc
    assert not attentes, "un modèle hors service ne doit pas être resondé"
else:
    raise AssertionError("un modèle NVIDIA DEGRADED n'a pas arrêté le prévol")

def post_400_autre(url, headers=None, json=None, timeout=None):
    return FakeResponse(400, '{"error":"max_tokens trop grand"}')
validate_provider_access(env_nvidia, post=post_400_autre)  # transitoire : ne lève pas

# 21/12 — modèle de secours : pris seulement si le principal est en panne, et
# l'erreur d'origine remonte si rien ne répond. Aucun nom de modèle figé ici.
from provider_runtime_guard import _MODELES_SECOURS_NVIDIA, assurer_fournisseur
from fenetres_modeles import _TPM_PAR_MODELE_GEN

def _post_par_modele(vivants):
    def post(url, headers=None, json=None, timeout=None):
        return FakeResponse(200, "{}") if json["model"] in vivants else post_degrade(url)
    return post

principal = env_nvidia["GROQ_MODEL_OVERRIDE"]
e = dict(env_nvidia)
assert assurer_fournisseur(e, _post_par_modele({principal, *_MODELES_SECOURS_NVIDIA})) == principal
assert e["GROQ_MODEL_OVERRIDE"] == principal, "secours pris alors que le principal répond"
e = dict(env_nvidia)
choisi = assurer_fournisseur(e, _post_par_modele(set(_MODELES_SECOURS_NVIDIA)))
assert choisi in _MODELES_SECOURS_NVIDIA and e["GROQ_MODEL_OVERRIDE"] == choisi
e = dict(env_nvidia)
try:
    assurer_fournisseur(e, _post_par_modele(set()))
except RuntimeError as exc:
    assert principal in str(exc), exc
    assert e["GROQ_MODEL_OVERRIDE"] == principal
else:
    raise AssertionError("aucun modèle vivant et le run démarre")
for m in _MODELES_SECOURS_NVIDIA:
    assert m in _TPM_PAR_MODELE_GEN, f"{m} sans fenêtre : la matière serait coupée"

# 21/12 — second lecteur : d'une autre famille que le rédacteur, coupé s'il est
# refusé, sans jamais arrêter le run ni toucher au modèle de rédaction.
from modele_fournisseur import SECOND_LECTEUR_NVIDIA, modele_second_lecteur
from provider_runtime_guard import assurer_second_lecteur
e = {**env_nvidia, "GROQ_MODEL_OVERRIDE": "autre/redacteur"}
assert assurer_second_lecteur(e, _post_par_modele({SECOND_LECTEUR_NVIDIA})) == SECOND_LECTEUR_NVIDIA
assert assurer_second_lecteur(e, _post_par_modele(set())) == "" and modele_second_lecteur(e) == ""
assert e["GROQ_MODEL_OVERRIDE"] == "autre/redacteur"
assert modele_second_lecteur({**env_nvidia, "GROQ_MODEL_OVERRIDE": SECOND_LECTEUR_NVIDIA}) == ""
assert modele_second_lecteur({"GROQ_MODEL_OVERRIDE": "x"}) == "", "hors NVIDIA : rien par défaut"
assert SECOND_LECTEUR_NVIDIA in _TPM_PAR_MODELE_GEN, "sans fenêtre : extraits coupés"

print("OK provider runtime guard")
