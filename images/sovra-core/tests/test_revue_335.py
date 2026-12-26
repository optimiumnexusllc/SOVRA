"""3.35 : relecture complète du cœur applicatif — principe des quatre yeux restauré sur trois chemins de contournement
(missions reprises, passerelle de conversation, clé de service) et palier de signatures jamais abaissé par l'IA."""
import asyncio

from app import groupe, tools
from app.decisions import Decisions
from app.store import MemStore

LANCEUR = {"sub": "id-lanceur", "name": "Lanceur L", "roles": ["conformite"]}
VALIDEUR = {"sub": "id-valideur", "name": "Valideur V", "roles": ["conformite"]}


def run(c):
    return asyncio.run(c)


async def proposer(st, user, montant=None, kind="declaration_soupcon"):
    args = {"type": kind, "titre": "Déclaration", "justification": "motif", "niveau_risque": "eleve"}
    if montant is not None:
        args["montant"] = montant
    return await tools.execute("proposer_action", args, {"store": st, "user": user, "assistant": "investigation"})


def test_mission_reprise_dans_la_requete_du_valideur_le_lanceur_reste_le_demandeur():
    """Avant 3.35 : la mission reprenait dans la requête du valideur V ; la proposition suivante était enregistrée au
    nom de V (identifiant ambiant), et le lanceur L pouvait la signer seul."""
    async def go():
        st, d = MemStore(), Decisions(MemStore())
        jeton = groupe.IDENTITE.set(VALIDEUR["sub"])        # contexte hérité de la requête du valideur
        try:
            r = await proposer(st, LANCEUR)
        finally:
            groupe.IDENTITE.reset(jeton)
        a = await st.get_approval(r["id"])
        assert a["requested_by_id"] == "id-lanceur"
        a = await Decisions(st).ensure(a)
        peut, _, raison = d.eligibility(a, LANCEUR)
        assert not peut and "quatre yeux" in raison
        assert d.eligibility(a, VALIDEUR)[0]
    run(go())


def test_passerelle_ne_propose_jamais_d_action_engageante():
    async def go():
        st = MemStore()
        r = await proposer(st, {"sub": "passerelle", "name": "Passerelle", "roles": ["sovra-user"], "passerelle": True},
                           kind="geste_commercial")
        assert "passerelle" in r.get("erreur", "") and not await st.list_approvals("en_attente")
    run(go())


def test_compte_technique_ne_signe_jamais():
    async def go():
        st = MemStore()
        r = await proposer(st, LANCEUR)
        a = await Decisions(st).ensure(await st.get_approval(r["id"]))
        service = {"sub": "service", "name": "Service interne", "roles": ["conformite", "sovra-admin"], "service": True}
        peut, _, raison = Decisions(st).eligibility(a, service)
        assert not peut and "compte technique" in raison
    run(go())


def test_montant_choisi_par_l_ia_jamais_vers_un_palier_inferieur():
    async def go():
        st = MemStore()
        d = Decisions(st)
        paliers = d.matrice(None)["regles"]["derogation_credit"]
        assert len(paliers) > 1
        r = await proposer(st, LANCEUR, montant=1000, kind="derogation_credit")   # petit montant « suggéré »
        a = await d.ensure(await st.get_approval(r["id"]))
        assert len(a["signatures"]) == len(paliers[-1]["signatures"]) and "IA" in a["regle"]
    run(go())


# ── Authentification locale : secret de session et champs du jeton ─────────────────────────────────────────────
def test_secret_de_session_par_defaut_refuse_et_champs_du_jeton_filtres(monkeypatch):
    """Avant 3.35, Kubernetes transmettait CORE_SESSION_SECRET (jamais lu) : secret « change-me », jeton
    administrateur forgeable. Un secret absent ou court est désormais un refus franc."""
    import base64
    import hashlib
    import hmac
    import json
    import time

    import pytest
    from fastapi import HTTPException

    from app import auth, settings
    monkeypatch.setattr(settings, "SESSION_SECRET", "change-me")
    with pytest.raises(HTTPException) as e:
        auth._verify_local("x.y")
    assert e.value.status_code == 503
    with pytest.raises(HTTPException):
        auth.issue_local_token()
    cle = "secret-de-session-de-test-0123456789"
    monkeypatch.setattr(settings, "SESSION_SECRET", cle)
    corps = base64.urlsafe_b64encode(json.dumps({"sub": "a", "name": "A", "roles": ["sovra-user"], "exp": time.time() + 60,
                                                 "service": True, "demo": True}).encode()).decode().rstrip("=")
    sig = base64.urlsafe_b64encode(hmac.new(cle.encode(), corps.encode(), hashlib.sha256).digest()).decode().rstrip("=")
    u = auth._verify_local(f"{corps}.{sig}")
    assert u["sub"] == "a" and "service" not in u and "demo" not in u


def test_sftp_sans_empreinte_du_serveur_refuse_avant_toute_connexion():
    import pytest

    from app.connectors.core import ConnectorError
    from app.connectors.files import FilesDriver
    d = FilesDriver.__new__(FilesDriver)
    d.conn = {"hote": "192.0.2.1", "utilisateur": "u", "mot_de_passe": "p"}
    with pytest.raises(ConnectorError, match="empreinte"):
        d._sftp()


def test_jeton_du_coffre_jamais_envoye_hors_de_la_grappe():
    import httpx

    from app.coffre import CoffreTransit
    vus = []

    def gestion(req):
        vus.append((req.url.host, req.headers.get("X-Vault-Token")))
        if req.url.host == "bao-1":
            return httpx.Response(307, headers={"Location": "http://ailleurs.example/v1/transit/x"})
        return httpx.Response(200, json={})

    c = CoffreTransit("http://bao-1:8200", "jeton-secret", [], transport=httpx.MockTransport(gestion))
    c.h.get("/v1/transit/x")
    assert vus == [("bao-1", "jeton-secret"), ("ailleurs.example", None)]


def test_rapprochement_jamais_avec_les_connecteurs_d_une_autre_filiale():
    """Avant 3.35 : une configuration pouvait viser le système bancaire d'une autre filiale ; la tâche quotidienne
    (compte système sans filiale) lisait alors l'historique de ses comptes."""
    import pytest

    from app.connectors.core import ConnectorError
    from app.connectors.rapprochement import Rapprochement

    class Conn:
        def __init__(self, f):
            self.f, self.ops, self.cfg, self.mode = f, {"o": {"capacite": "operations.historique"},
                                                         "w": {"capacite": "wallet.transactions"}}, {"nom": f}, "simulation"

    class Reg:
        connectors = {"wave_ci": Conn("CI"), "banque_ci": Conn("CI"), "banque_sn": Conn("SN")}

        @staticmethod
        def filiale_de(c):
            return c.f

    groupe.configurer({"actif": True, "siege": "CI", "filiales": {"CI": {"nom": "CI"}, "SN": {"nom": "SN"}}})
    try:
        r = Rapprochement(MemStore(), Reg())
        r._ops_for = lambda cid, cap: ["w"]
        corps = {"id": "w", "operateur": "wave_ci", "compte_miroir": "M"}
        with pytest.raises(ConnectorError, match="autre filiale"):
            run(r.save_config({**corps, "banque": "banque_sn"}, {"name": "x", "filiale": "CI"}))
        with pytest.raises(ConnectorError, match="autre filiale"):
            run(r.save_config({**corps, "banque": "banque_ci"}, {"name": "x", "filiale": "SN"}))
        cfg = run(r.save_config({**corps, "banque": "banque_ci"}, {"name": "x", "filiale": "CI"}))
        assert cfg["filiale"] == "CI"
    finally:
        groupe.configurer(None)


def test_montant_imbrique_dans_details_aussi_au_palier_le_plus_eleve():
    async def go():
        st = MemStore()
        d = Decisions(st)
        r = await tools.execute("proposer_action", {"type": "derogation_credit", "titre": "x", "niveau_risque": "eleve",
                                                    "details": {"details": {"montant": 1000}, "montant_source": "humain"}},
                                {"store": st, "user": LANCEUR, "assistant": "a"})
        a = await d.ensure(await st.get_approval(r["id"]))
        assert a["payload"]["montant_source"] == "ia"
        assert len(a["signatures"]) == len(d.matrice(None)["regles"]["derogation_credit"][-1]["signatures"])
    run(go())


def test_compte_technique_ne_cree_jamais_de_demande():
    """La clé de service ne signe plus ; elle ne demande pas non plus (la même personne signerait avec son compte)."""
    import pytest

    async def go():
        st = MemStore()
        j1, j2 = groupe.IDENTITE.set("service"), groupe.TECHNIQUE.set(True)
        try:
            with pytest.raises(PermissionError, match="compte technique"):
                await st.create_approval({"id": "act_t", "kind": "cloture_dossier", "title": "t", "summary": "",
                                          "payload": {}, "risk": "modere", "requested_by": "Service interne"})
            # demande système à identifiant explicite : admise
            await st.create_approval({"id": "act_s", "kind": "declaration_soupcon", "title": "t", "summary": "",
                                      "payload": {}, "risk": "eleve", "requested_by": "Surveillance",
                                      "requested_by_id": "service:surveillance"})
        finally:
            groupe.IDENTITE.reset(j1)
            groupe.TECHNIQUE.reset(j2)
    run(go())


def test_mission_lancee_avec_la_cle_de_service_ne_propose_rien():
    async def go():
        st = MemStore()
        lanceur = {"sub": "service", "name": "Service interne", "roles": ["conformite"], "service": True}
        r = await tools.execute("proposer_action", {"type": "declaration_soupcon", "titre": "x"},
                                {"store": st, "user": lanceur, "assistant": "a", "mission": {"id": "mis_1", "etape": "e"}})
        assert "passerelle" in r["erreur"] and not await st.list_approvals("en_attente")
    run(go())


def test_mission_anterieure_sans_identifiant_comparee_sur_le_nom():
    """Mission lancée avant 3.35 (lanceur sans « id ») : jamais l'identité ambiante (celle du valideur)."""
    async def go():
        st = MemStore()
        ancien = {"sub": "lanceur.login", "name": "Lanceur L", "roles": ["conformite"]}
        jeton = groupe.IDENTITE.set("uuid-valideur")
        try:
            r = await tools.execute("proposer_action", {"type": "declaration_soupcon", "titre": "x"},
                                    {"store": st, "user": ancien, "assistant": "a", "mission": {"id": "mis_1", "etape": "e"}})
        finally:
            groupe.IDENTITE.reset(jeton)
        a = await Decisions(st).ensure(await st.get_approval(r["id"]))
        assert a["requested_by_id"] == "nom:Lanceur L"
        assert not Decisions(st).eligibility(a, {"sub": "uuid-lanceur", "name": "Lanceur L", "roles": ["conformite"]})[0]
        assert Decisions(st).eligibility(a, VALIDEUR)[0]
    run(go())
