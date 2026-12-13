"""Revue de code 3.30 : un test par défaut corrigé (quatre yeux sur l'identité stable, effet de bord après réservation
de la signature, actions proposables, connecteurs en lecture seule, passerelle de conversation à droits réduits,
besoin d'en connaître, sceaux de filiale, index aveugle après rotation, exports CSV, bornes du simulateur…).
Les tests unitaires tournent HORS mode démonstration (quatre yeux appliqués)."""
import asyncio
import base64
import os

import httpx
import pytest

from app import audit, compliance, groupe, mcp_client, notifications, tools
from app.audit import Journal, Signer
from app.coffre import Coffre, cle_index
from app.connectors import core as conn_core
from app.connectors.core import ConnectorError
from app.connectors.sql import guard
from app.decisions import DecisionError, Decisions
from app.store import MemStore, new_id


def run(c):
    return asyncio.run(c)


async def demande(st, kind="derogation_credit", risk="eleve", par="A. Diallo", par_id=None, **payload):
    return await st.create_approval({"id": new_id("act_"), "kind": kind, "title": "t", "summary": "s",
                                     "payload": payload, "risk": risk, "requested_by": par,
                                     "requested_by_id": par_id, "assistant": "credit"})


# ── Quatre yeux : identité stable, jamais le nom affiché ──────────────────────
def test_quatre_yeux_sur_identifiant_stable_et_non_sur_le_nom():
    async def go():
        st = MemStore()
        d = Decisions(st)
        a = await d.ensure(await demande(st, montant=30000, par="A. Diallo", par_id="u-1"))
        renomme = {"sub": "adiallo", "id": "u-1", "name": "Awa Diallo", "roles": ["analyste-risque"]}
        with pytest.raises(DecisionError, match="quatre yeux"):  # même personne, nom changé : refusé
            await d.sign(a["id"], renomme, "approuvee", "ok")
        homonyme = {"sub": "adiallo2", "id": "u-2", "name": "A. Diallo", "roles": ["analyste-risque"]}
        r = await d.sign(a["id"], homonyme, "approuvee", "ok")  # autre personne, même nom : acceptée
        assert r["status"] == "approuvee" and r["signatures"][0]["par_id"] == "u-2"
    run(go())


def test_signer_deux_fois_refuse_meme_apres_changement_de_nom():
    async def go():
        st = MemStore()
        d = Decisions(st)
        a = await d.ensure(await demande(st, montant=2_000_000, par="Demandeur", par_id="u-0"))
        u = {"sub": "x", "id": "u-5", "name": "Nom 1", "roles": ["responsable", "direction"]}
        await d.sign(a["id"], u, "approuvee", "premier palier")
        with pytest.raises(DecisionError, match="déjà signé"):
            await d.sign(a["id"], {**u, "name": "Nom 2"}, "approuvee", "second palier")
    run(go())


def test_demande_anterieure_sans_identifiant_compare_encore_le_nom():
    async def go():
        st = MemStore()
        d = Decisions(st)
        groupe.IDENTITE.set(None)   # demande créée hors de toute requête authentifiée (antérieure à 3.30)
        a = await d.ensure(await demande(st, montant=30000, par="Ancien"))
        with pytest.raises(DecisionError, match="quatre yeux"):
            await d.sign(a["id"], {"sub": "anc", "name": "Ancien", "roles": ["analyste-risque"]}, "approuvee", "ok")
    run(go())


def test_identifiant_du_demandeur_releve_dans_la_requete():
    async def go():
        st = MemStore()
        jeton = groupe.IDENTITE.set("sub-oidc-42")
        try:
            a = await demande(st)
        finally:
            groupe.IDENTITE.reset(jeton)
        assert a["requested_by_id"] == "sub-oidc-42"
    run(go())


# ── Effet de bord : jamais avant d'avoir RÉSERVÉ la signature ─────────────────
def test_deux_signataires_simultanes_un_seul_effet_de_bord():
    async def go():
        st = MemStore()
        d = Decisions(st)
        appels = []

        async def crochet(phase, a):
            if phase == "avant":
                appels.append(a["status"])
                await asyncio.sleep(0.05)
        d.hooks["promotion_modele"] = crochet
        a = await d.ensure(await demande(st, kind="promotion_modele", risk="modere", type="credit", version="7"))
        r1, r2 = await asyncio.gather(
            d.sign(a["id"], {"sub": "a", "name": "A", "roles": ["analyste-risque"]}, "approuvee", "ok"),
            d.sign(a["id"], {"sub": "b", "name": "B", "roles": ["analyste-risque"]}, "rejetee", "désaccord motivé"),
            return_exceptions=True)
        assert len(appels) == 1                                   # un seul effet de bord
        assert sum(isinstance(r, DecisionError) for r in (r1, r2)) == 1  # le second est refusé (409 ou 403)
        final = await st.get_approval(a["id"])
        assert final["status"] == appels[0]                       # décision enregistrée = effet appliqué
    run(go())


def test_motif_minimal_de_la_matrice_de_la_filiale():
    async def go():
        st = MemStore()
        d = Decisions(st)
        d.m = {**d.m, "motif_min": 30}
        a = await d.ensure(await demande(st, montant=30000))
        with pytest.raises(DecisionError, match="30 caractères"):
            await d.sign(a["id"], {"sub": "r", "name": "R", "roles": ["analyste-risque"]}, "rejetee", "trop court")
    run(go())


# ── Besoin d'en connaître ─────────────────────────────────────────────────────
def test_declaration_de_soupcon_invisible_pour_un_conseiller_non_signataire():
    async def go():
        st = MemStore()
        d = Decisions(st)
        a = await d.ensure(await demande(st, kind="declaration_soupcon", risk="critique", par="Analyste",
                                         par_id="u-a"))
        conseiller = {"sub": "c", "name": "Conseiller", "roles": ["conseiller", "sovra-user"]}
        conformite = {"sub": "k", "name": "Conformité", "roles": ["conformite"]}
        demandeur = {"sub": "an", "id": "u-a", "name": "Analyste", "roles": ["analyste-risque"]}
        assert not d.peut_consulter(a, conseiller)
        assert d.peut_consulter(a, conformite) and d.peut_consulter(a, demandeur)
    run(go())


# ── Actions proposables par un assistant ──────────────────────────────────────
def test_un_assistant_ne_propose_jamais_une_demande_systeme():
    async def go():
        st = MemStore()
        ctx = {"store": st, "user": {"sub": "u", "name": "U", "roles": ["analyste-risque"]}, "assistant": "credit"}
        r = await tools.execute("proposer_action", {"type": "promotion_modele", "titre": "Mise en production",
                                                    "details": {"type": "credit", "version": "7"}}, ctx)
        assert "non autorisé" in r["erreur"] and await st.list_approvals() == []
        ok = await tools.execute("proposer_action", {"type": "geste_commercial", "titre": "Remise"}, ctx)
        assert ok["statut"] == "en_attente"
    run(go())


def test_cloture_de_dossier_liee_a_sa_propre_demande():
    from app.cases import Cases

    async def go():
        st = MemStore()
        cs = Cases(st)
        c = await st.create_case({"id": "dos_1", "titre": "x", "statut": "validation_cloture", "demande_id": "act_vraie"})
        await cs.on_decision({"id": "act_autre", "status": "approuvee", "payload": {
            "dossier_id": c["id"], "qualification": "faux_positif", "motif": "forgé"}})
        assert (await st.get_case("dos_1"))["statut"] == "validation_cloture"   # demande étrangère : ignorée
    run(go())


# ── Outil MCP : une désactivation l'emporte sur une validation en cours ──────
def test_desactivation_pendant_validation_non_annulee(monkeypatch):
    async def go():
        st = MemStore()
        monkeypatch.setattr(mcp_client, "STORE", st)

        async def rien():
            return None
        monkeypatch.setattr(mcp_client, "refresh", rien)
        await st.put_object(mcp_client.KIND, "outil_x", {"statut": "en_validation", "demande_id": "act_1",
                                                         "empreinte_offerte": "e"})
        await mcp_client.deactivate("outil_x", {"name": "Admin"})
        await mcp_client.on_decision({"id": "act_1", "status": "approuvee",
                                      "payload": {"outil": "outil_x", "empreinte": "e"}})
        assert (await st.get_object(mcp_client.KIND, "outil_x"))["statut"] == "desactive"
    run(go())


# ── Connecteurs : lecture seule, secrets jamais développés depuis une valeur ──
def test_parametre_contenant_une_reference_de_secret_refuse():
    op = {"parametres": [{"nom": "nom", "type": "texte"}]}
    with pytest.raises(ConnectorError, match="refusée"):
        conn_core.check_params(op, {"nom": "${env:AUDIT_SIGNING_KEY}"})


def _rest(op):
    from app.connectors.rest import RestDriver
    vus = []

    def h(req):
        vus.append(req)
        return httpx.Response(200, json=[{"id": 1}])
    d = RestDriver({"connexion": {"url_base": "https://api.test"}})
    d.client = httpx.AsyncClient(base_url="https://api.test", transport=httpx.MockTransport(h))
    return d, vus


@pytest.mark.parametrize("methode", ["PUT", "DELETE", "PATCH"])
def test_methode_d_ecriture_refusee(methode):
    d, vus = _rest(None)
    with pytest.raises(ConnectorError, match="lecture seule"):
        run(d.fetch({"requete_http": {"methode": methode, "chemin": "/x"}}, {}))
    assert vus == []


def test_post_seulement_pour_une_consultation_declaree():
    d, vus = _rest(None)
    with pytest.raises(ConnectorError, match="lecture_post"):
        run(d.fetch({"requete_http": {"methode": "POST", "chemin": "/q"}}, {}))
    run(d.fetch({"lecture_post": True, "requete_http": {"methode": "POST", "chemin": "/q"}}, {}))
    assert len(vus) == 1


def test_secret_du_modele_resolu_mais_pas_celui_de_la_valeur(monkeypatch):
    monkeypatch.setenv("SECRET_API", "s3cr3t")
    d, vus = _rest(None)
    run(d.fetch({"requete_http": {"methode": "GET", "chemin": "/c/{id}",
                                  "entetes": {"X-Cle": "${env:SECRET_API}", "X-Nom": "{nom}"}}},
                {"id": "a/admin?x=1#f", "nom": "${env:SECRET_API}"}))
    r = vus[0]
    assert r.headers["x-cle"] == "s3cr3t" and r.headers["x-nom"] == "${env:SECRET_API}"
    assert r.url.raw_path.decode() == "/c/a%2Fadmin%3Fx%3D1%23f"   # une seule ressource, jamais une autre route


def test_chemin_avec_point_point_refuse():
    d, _ = _rest(None)
    with pytest.raises(ConnectorError, match="refusé"):
        run(d.fetch({"requete_http": {"methode": "GET", "chemin": "/c/{id}"}}, {"id": "../admin"}))


@pytest.mark.parametrize("sql", ["SELECT * INTO copie FROM clients", "SELECT nextval('s')",
                                 "SELECT pg_terminate_backend(1)", "SELECT dbms_pipe.send_message('x') FROM dual"])
def test_garde_sql_refuse_les_effets_de_bord(sql):
    with pytest.raises(ConnectorError):
        guard(sql)


# ── Journal d'audit : sceaux de filiale dans la copie externe ─────────────────
def test_sceaux_de_filiale_ne_cassent_pas_la_verification(tmp_path):
    async def go():
        groupe.configurer({"actif": True, "siege": "ci", "filiales": {"ci": {"zone": "umoa"}, "sn": {"zone": "umoa"}}})
        try:
            st = MemStore()
            cle = base64.b64encode(os.urandom(32)).decode()
            j = Journal(st, Signer(cle), seal_file=tmp_path / "sceaux.jsonl")
            for f in ("ci", "sn", "sn"):
                await j.record("interaction", "U", None, filiale=f)
            await j.seal()
            await j.seal_filiales()
            assert any('"filiale"' in l for l in (tmp_path / "sceaux.jsonl").read_text().splitlines())
            r = await j.verify()
            assert r["integre"], r["anomalies"]
            # un sceau de filiale falsifié dans la copie externe est détecté
            lignes = (tmp_path / "sceaux.jsonl").read_text().splitlines()
            lignes = [l.replace('"signature":"', '"signature":"AA') if '"filiale"' in l else l for l in lignes]
            (tmp_path / "sceaux.jsonl").write_text("\n".join(lignes) + "\n")
            r = await j.verify()
            assert any(a["type"] == "sceau_filiale_signature_invalide" for a in r["anomalies"])
        finally:
            groupe.configurer(None)
    run(go())


# ── Coffre : la rotation de clé ne change pas l'index aveugle ─────────────────
def test_index_aveugle_stable_apres_rotation():
    k1, k2 = os.urandom(32), os.urandom(32)
    avant = cle_index(Coffre(cles={"sn": [k1]}), "sn")
    apres = cle_index(Coffre(cles={"sn": [k1, k2]}), "sn")
    assert avant == apres


# ── Notifications : par filiale ───────────────────────────────────────────────
def test_notification_par_role_limitee_a_la_filiale():
    groupe.configurer({"actif": True, "siege": "ci", "filiales": {"ci": {}, "sn": {}}})
    try:
        n = {"roles": ["conformite"], "filiale": "sn"}
        assert not notifications.visible(n, {"sub": "a", "name": "A", "roles": ["conformite"], "filiales": ["ci"]})
        assert notifications.visible(n, {"sub": "b", "name": "B", "roles": ["conformite"], "filiales": ["sn"]})
    finally:
        groupe.configurer(None)


# ── Exports CSV : pas d'injection de formule ──────────────────────────────────
def test_export_csv_neutralise_les_formules():
    out = compliance.to_csv("interactions", [{"created_at": "2026-12-13", "question": '=HYPERLINK("http://x")',
                                              "user_id": "@moi"}])
    assert "'=HYPERLINK" in out and "'@moi" in out


# ── Simulateur de prêt : bornes, seuils internes (pas de verdict réglementaire) ─
@pytest.mark.parametrize("args", [{"montant": 1, "taux_annuel": 1, "duree_annees": 1e8},
                                  {"montant": float("inf"), "taux_annuel": 1, "duree_annees": 10},
                                  {"montant": 1000, "taux_annuel": -2, "duree_annees": 10}])
def test_simulateur_borne(args):
    with pytest.raises(tools.InvalidInput):
        tools.simuler_pret(**args)


def test_simulateur_seuil_interne_parametrable():
    r = tools.simuler_pret(200000, 3.5, 20, revenus_mensuels=4000, seuil=33, duree_max_mois=240)
    assert "conforme_hcsf" not in r and r["seuil_endettement"] == 33 and r["duree_dans_le_seuil"]


def test_audit_record_garde_la_filiale_de_la_demande():
    async def go():
        groupe.configurer({"actif": True, "siege": "ci", "filiales": {"ci": {}, "sn": {}}})
        try:
            st = MemStore()
            j = Journal(st, Signer(base64.b64encode(os.urandom(32)).decode()))
            audit.JOURNAL, ancien = j, audit.JOURNAL
            try:
                d = Decisions(st)
                a = await st.create_approval({"id": "act_sn", "kind": "derogation_credit", "title": "t", "summary": "",
                                              "payload": {"montant": 10}, "risk": "faible", "requested_by": "x",
                                              "filiale": "sn"})
                await d.ensure(a)          # planification hors de toute requête (tâche de fond)
                entrees = [e for e in await st.list_audit(limit=50) if e["objet"] == "act_sn"]
                assert entrees and all(e.get("filiale") == "sn" for e in entrees)
            finally:
                audit.JOURNAL = ancien
        finally:
            groupe.configurer(None)
    run(go())
