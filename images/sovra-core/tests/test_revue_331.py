"""3.31 : reprise d'une décision interrompue (arrêt brutal entre la dernière signature et la décision), vigie de
l'instance de traitement, documentation de l'API sans CDN."""
import asyncio
import os
from datetime import timedelta

from app import main
from app.decisions import Decisions, now
from app.store import MemStore, new_id


def run(c):
    return asyncio.run(c)


async def demande_signee(st, d, kind="derogation_credit", age_s=1800, decision="approuvee"):
    a = await d.ensure(await st.create_approval({"id": new_id("act_"), "kind": kind, "title": "t", "summary": "",
                                                 "payload": {"montant": 30000, "type": "credit", "version": "7"},
                                                 "risk": "eleve", "requested_by": "x", "requested_by_id": "id-x"}))
    sigs = [dict(s) for s in a["signatures"]]
    sigs[0].update(par="Signataire", par_id="id-s", decision=decision, commentaire="motif suffisamment long ok",
                   le=(now() - timedelta(seconds=age_s)).isoformat())
    # état laissé par un arrêt brutal : signature enregistrée, décision jamais écrite
    return await st.update_approval_if(a["id"], a["signatures"], signatures=sigs)


def test_decision_interrompue_terminee_par_l_instance_de_traitement():
    async def go():
        st = MemStore()
        d = Decisions(st)
        a = await demande_signee(st, d)
        assert a["status"] == "en_attente"
        await d.escalate_due()
        r = await st.get_approval(a["id"])
        assert r["status"] == "approuvee" and r["decided_by"] == "Signataire"
        evts = [(e["type"], e["auteur"]) for e in await st.list_approval_events(a["id"])]
        assert ("decision", "SOVRA (reprise pour Signataire)") in evts and ("signature", "Signataire") in evts
    run(go())


def test_signature_recente_laissee_au_signataire_en_cours():
    async def go():
        st = MemStore()
        d = Decisions(st)
        a = await demande_signee(st, d, age_s=300)   # 5 min : signataire peut-être encore en cours
        await d.escalate_due()
        assert (await st.get_approval(a["id"]))["status"] == "en_attente"
    run(go())


def test_effet_de_bord_en_echec_annule_la_signature():
    async def go():
        st = MemStore()
        d = Decisions(st)
        appels = []

        async def crochet(phase, a):
            appels.append(phase)
            if phase == "avant":
                raise RuntimeError("registre indisponible")
        d.hooks["promotion_modele"] = crochet
        a = await demande_signee(st, d, kind="promotion_modele")
        assert await d.reprendre(a) == "signature_annulee"
        r = await st.get_approval(a["id"])
        assert r["status"] == "en_attente" and r["signatures"][0]["par"] is None and appels == ["avant"]
    run(go())


def test_vigie_arrete_le_traitement_quand_le_verrou_est_perdu(monkeypatch):
    async def go():
        arrets, elections = [], []

        class Store:
            async def toujours_elu(self):
                return False

        async def arreter(dec):
            arrets.append(dec)
            main.STATE["traitement"] = False

        async def election(*a):
            elections.append(a)
        monkeypatch.setattr(main, "_arreter_traitement", arreter)
        monkeypatch.setattr(main, "_election", election)
        main.STATE["traitement"] = True
        await main._vigie_traitement(Store(), None, "decisions", every=0)
        await asyncio.sleep(0)
        assert arrets == ["decisions"] and len(elections) == 1 and main.STATE["traitement"] is False
        main.STATE.pop("election", None)
    run(go())


def test_documentation_api_sans_cdn():
    os.environ["SOVRA_DEMO"] = "1"
    from fastapi.testclient import TestClient
    with TestClient(main.app) as c:
        r = c.get("/api/docs")
        assert r.status_code == 200 and "/api-docs/swagger-ui-bundle.js" in r.text
        assert "cdn.jsdelivr.net" not in r.text + r.headers["content-security-policy"]
        assert "tiangolo" not in r.text


def test_signataire_lent_et_reprise_une_seule_decision():
    """Le signataire a réservé la dernière signature, son effet de bord est lent ; la reprise réserve la demande :
    le signataire ne peut plus décider (409), une seule décision est enregistrée."""
    async def go():
        from app.decisions import DecisionError
        st = MemStore()
        d = Decisions(st)
        a = await demande_signee(st, d)
        assert await d.reprendre(a) == "approuvee"
        r = await st.decide_approval_if(a["id"], a["signatures"], "rejetee", "Lent", "trop tard")
        assert r is None and (await st.get_approval(a["id"]))["status"] == "approuvee"
        assert DecisionError
    run(go())
