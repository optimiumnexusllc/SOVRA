"""Test d'intégration AEGIS : configuration RÉELLE de l'image Presidio FR + garde-fou LiteLLM RÉEL.

Reproduit l'image sans Docker : moteur Presidio construit depuis nlp.yaml / analyzer.yaml (comme
NLP_CONF_FILE / ANALYZER_CONF_FILE dans l'image), servi par une API HTTP identique à l'API officielle
(/analyze, /anonymize), interrogée par le garde-fou Presidio de LiteLLM avec les paramètres générés par
SOVRA (presidio_language, presidio_ad_hoc_recognizers, pii_entities_config).
Les modèles spaCy « _lg » de l'image sont remplacés par leurs variantes « _sm » si elles seules sont installées.
"""
import asyncio
import json
import socket
import threading
import time
from pathlib import Path

import pytest
import yaml

pytest.importorskip("presidio_analyzer")
pytest.importorskip("litellm")

HERE = Path(__file__).resolve().parent.parent
ROOT = HERE.parent.parent


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


@pytest.fixture(scope="module")
def presidio_api(tmp_path_factory):
    import spacy.util
    import uvicorn
    from fastapi import FastAPI
    from presidio_analyzer import AnalyzerEngineProvider, PatternRecognizer
    from presidio_anonymizer import AnonymizerEngine
    from presidio_anonymizer.entities import OperatorConfig

    nlp = yaml.safe_load((HERE / "nlp.yaml").read_text())
    for m in nlp["models"]:
        if not spacy.util.is_package(m["model_name"]):
            m["model_name"] = m["model_name"].replace("_lg", "_sm")
    tmp = tmp_path_factory.mktemp("conf")
    (tmp / "nlp.yaml").write_text(yaml.safe_dump(nlp))
    analyzer = AnalyzerEngineProvider(analyzer_engine_conf_file=HERE / "analyzer.yaml",
                                      nlp_engine_conf_file=tmp / "nlp.yaml").create_engine()
    anonymizer = AnonymizerEngine()
    app = FastAPI()

    @app.get("/health")
    def health():
        return "ok"

    @app.post("/analyze")
    def analyze(req: dict):  # même contrat que l'API officielle presidio-analyzer
        adhoc = [PatternRecognizer.from_dict(r) for r in req.get("ad_hoc_recognizers") or []]
        res = analyzer.analyze(text=req["text"], language=req["language"], entities=req.get("entities"),
                               ad_hoc_recognizers=adhoc, score_threshold=req.get("score_threshold"))
        return [r.to_dict() for r in res]

    @app.post("/anonymize")
    def anonymize(req: dict):
        from presidio_analyzer import RecognizerResult
        ops = {k: OperatorConfig(v["type"], {x: y for x, y in v.items() if x != "type"})
               for k, v in (req.get("anonymizers") or {}).items()}
        out = anonymizer.anonymize(text=req["text"], operators=ops or None,
                                   analyzer_results=[RecognizerResult.from_json(r) for r in req["analyzer_results"]])
        return {"text": out.text, "items": [i.to_dict() for i in out.items]}

    port = free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.1)
    yield f"http://127.0.0.1:{port}", analyzer
    server.should_exit = True


def guardrail(base):
    from litellm.proxy.guardrails.guardrail_hooks.presidio import _OPTIONAL_PresidioPIIMasking
    aegis = yaml.safe_load((ROOT / "sovra.yaml").read_text())["aegis"]
    return _OPTIONAL_PresidioPIIMasking(
        presidio_analyzer_api_base=base, presidio_anonymizer_api_base=base,
        presidio_language=aegis["langue_pii"],
        presidio_ad_hoc_recognizers=str(ROOT / "templates/aegis/presidio-recognizers.json"),
        pii_entities_config={e: "MASK" for e in aegis["pii_entities"]}, guardrail_name="aegis-pii", default_on=True)


def test_french_names_detected_by_image_config(presidio_api):
    _, analyzer = presidio_api
    res = analyzer.analyze(text="Le client Mamadou Traoré a rencontré Fatou Ndiaye à Dakar.", language="fr")
    persons = {r.entity_type for r in res}
    assert "PERSON" in persons


def test_litellm_guardrail_masks_french_and_african_pii(presidio_api):
    base, _ = presidio_api
    text = ("Bonjour, je suis Awa Diallo. Mon RIB est CI008 01001 012345678901 12, mon IBAN "
            "FR76 3000 6000 0112 3456 7890 189, joignable au +225 07 08 09 10 11 ou awa.diallo@banque.ci.")
    masked = asyncio.run(guardrail(base).check_pii(text=text, output_parse_pii=False, presidio_config=None, request_data={}))
    for secret in ("Awa Diallo", "012345678901", "3456 7890 189", "+225 07 08", "awa.diallo@banque.ci"):
        assert secret not in masked, (secret, masked)
    assert "<RIB_AFRIQUE>" in masked and "<PERSON>" in masked, masked


@pytest.mark.parametrize("registre", ["defaut", "sovra"])
def test_demarrage_comme_dans_l_image_officielle(tmp_path, registre):
    """L'image officielle fournit AUSSI son registre de reconnaisseurs par défaut (anglais seul). Sans section
    « recognizer_registry » dans analyzer.yaml, le moteur refusait de démarrer (langues incohérentes) : constaté
    lors de la recette tout-en-un 3.24. Reproduit ici avec le registre par défaut de la bibliothèque."""
    import presidio_analyzer
    import spacy.util
    from presidio_analyzer import AnalyzerEngineProvider
    nlp = yaml.safe_load((HERE / "nlp.yaml").read_text())
    for m in nlp["models"]:
        if not spacy.util.is_package(m["model_name"]):
            m["model_name"] = m["model_name"].replace("_lg", "_sm")
    (tmp_path / "nlp.yaml").write_text(yaml.safe_dump(nlp))
    defaut = Path(presidio_analyzer.__file__).parent / "conf" / "default_recognizers.yaml"
    fichier = defaut if registre == "defaut" else HERE / "recognizers.yaml"  # l'image fournit le sien (Dockerfile)
    moteur = AnalyzerEngineProvider(analyzer_engine_conf_file=HERE / "analyzer.yaml",
                                    nlp_engine_conf_file=tmp_path / "nlp.yaml",
                                    recognizer_registry_conf_file=fichier).create_engine()
    trouves = {r.entity_type for r in moteur.analyze(
        "Jean Dupont, IBAN FR7630006000011234567890189, jean.dupont@banque.fr, tél +33 6 12 34 56 78", language="fr")}
    assert {"PERSON", "IBAN_CODE", "EMAIL_ADDRESS", "PHONE_NUMBER"} <= trouves
