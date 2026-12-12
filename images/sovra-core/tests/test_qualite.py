"""Qualité des réponses : citations réellement étayées, règles posées sans source, montant pris pour une année,
avertissement inscrit dans la réponse, avis du modèle sur les citations (production), vérificateur mesuré sur un
jeu étiqueté et un jeu de contrôle, régressions du banc d'évaluation."""
import asyncio
import json

from app import quality, rag, settings
from app.agents import Runner
from app.demo_seed import seed
from app.llm import DemoLLM
from app.store import MemStore

ADMIN = {"sub": "admin-1", "name": "Admin", "roles": ["sovra-admin"]}


def test_verifier_measured_on_tuning_and_control_sets():
    reg = quality.measure_verifier(quality.corpus("verification"))
    ctl = quality.measure_verifier(quality.corpus("verification_controle"))
    assert reg["exactitude"] == 1.0, reg["erreurs"]
    # Mesure honnête (jeu écrit après les corrections) : la comparaison de mots ne voit ni la négation inversée
    # ni le hors-sujet qui partage le vocabulaire — d'où l'avis du modèle en production.
    assert ctl["exactitude"] >= 0.7 and ctl["fausses_alertes"] <= 1
    assert {e["id"] for e in ctl["erreurs"]} >= {"ko-negation-inversee"}


def test_amount_between_1900_and_2100_is_not_taken_for_a_year():
    assert quality.verify("La mensualité s'élève à 1 900 €.", ['{"m": 1858.51}'], 0)["statut"] == "a_verifier"
    assert quality.verify("Selon la politique 2026, la mensualité est de 1 858,51 €.", ['{"m": 1858.51}'], 0)["statut"] == "verifie"


def test_citation_must_support_its_own_sentence():
    src = {1: "L'hypothèque conventionnelle est requise pour les opérations supérieures à 1 000 000 €.",
           2: "Les dérogations doivent être motivées par écrit et validées par un analyste risques."}
    ok = quality.verify("L'hypothèque conventionnelle est requise au-delà de 1 000 000 € [1].", list(src.values()), 2, src)
    ko = quality.verify("L'hypothèque conventionnelle est requise au-delà de 1 000 000 € [2].", list(src.values()), 2, src)
    assert ok["statut"] == "verifie" and ko["statut"] == "a_verifier" and ko["citations_non_etayees"][0]["citations"] == [2]
    assert "source citée ne traite pas le sujet" in quality.warning(ko)


class Scripted(DemoLLM):
    """Moteur qui répond un texte imposé (et, s'il le faut, juge les citations)."""

    def __init__(self, text, verdicts=None):
        self.text, self.verdicts, self.judged = text, verdicts, 0

    async def stream(self, messages, tools=None, **_):
        yield ("token", self.text)

    async def complete(self, messages, **_):
        self.judged += 1
        return json.dumps(self.verdicts or [])


def run(llm, monkeypatch=None, prod=False):
    async def go():
        st = MemStore()
        if monkeypatch:
            monkeypatch.setattr(settings, "DEMO", True)  # index en mémoire pour le jeu de démonstration
        cx = rag.Codex(st, DemoLLM())
        await seed(st, cx)
        if prod:
            monkeypatch.setattr(settings, "DEMO", False)  # puis comportement de production
        evs = []
        async for ev in Runner(llm, cx, st).run("generaliste", [{"role": "user", "content": "Quel plafond d'endettement ?"}],
                                                ADMIN, mode="rag"):
            evs.append(ev)
        trace = await st.get_object("trace", next(e for e in evs if e["type"] == "done")["interaction_id"])
        return evs, trace
    return asyncio.run(go())


def test_warning_is_part_of_the_answer_and_of_the_trace():
    evs, trace = run(Scripted("Le taux d'endettement ne doit pas dépasser 40 % des revenus nets du foyer [1]."))
    text = "".join(e["text"] for e in evs if e["type"] == "token")
    v = next(e for e in evs if e["type"] == "verification")
    assert v["statut"] == "a_verifier" and "40" in v["chiffres_non_verifies"]
    assert "Contrôle automatique : réponse à vérifier avant usage" in text and "40" in text.split("⚠️")[1]
    assert "Contrôle automatique" in trace["reponse"]  # et donc dans l'historique, les missions, les copies


def test_model_judges_citations_in_production(monkeypatch):
    phrase = "Le taux d'endettement, assurance emprunteur incluse, ne doit pas dépasser 35 % des revenus nets du foyer [1]."
    evs, _ = run(Scripted(phrase), monkeypatch, prod=False)
    assert next(e for e in evs if e["type"] == "verification")["statut"] == "verifie"
    llm = Scripted(phrase.replace("ne doit pas dépasser", "peut dépasser"), verdicts=["contredit"])
    evs, _ = run(llm, monkeypatch, prod=True)
    v = next(e for e in evs if e["type"] == "verification")
    assert llm.judged == 1 and v["statut"] == "a_verifier" and v["citations_non_etayees"][0]["avis"] == "contredit"
    monkeypatch.setattr(settings, "VERIFY_JUDGE", "aucun")
    llm = Scripted(phrase, verdicts=["contredit"])
    run(llm, monkeypatch, prod=True)
    assert llm.judged == 0


def test_bench_flags_regressions_against_previous_run(monkeypatch):
    scores = iter([1.0, 1.0] + [1.0, 0.5])

    async def fake_case(runner, case, user, spec=None):
        return {"id": case["id"], "score": next(scores), "criteres": {}, "outils": [], "sources": []}
    monkeypatch.setattr(quality, "run_case", fake_case)
    monkeypatch.setattr(quality, "load_suite", lambda: ([{"id": "a", "question": "q"}, {"id": "b", "question": "q"}], "x"))

    async def go():
        st = MemStore()
        for rid in ("r1", "r2"):
            await st.create_eval_run({"id": rid, "statut": "en_cours", "progression": 0, "total": 0})
            await quality.run_suite(None, st, rid, ADMIN)
            await asyncio.sleep(0.01)
        return {r["id"]: r for r in await st.list_eval_runs()}
    runs = asyncio.run(go())
    rows = {x["id"]: x for x in runs["r2"]["resultats"]}
    assert rows["b"]["regression"] and rows["b"]["score_precedent"] == 1.0 and not rows["a"]["regression"]
    assert not any(x["regression"] for x in runs["r1"]["resultats"])
