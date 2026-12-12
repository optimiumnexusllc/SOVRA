"""Groupe bancaire multi-filiales : cloisonnement par filiale et par régulateur sur une plateforme commune.

Trois filiales : Côte d'Ivoire (siège, UMOA), Sénégal (UMOA), Cameroun (CEMAC). On vérifie qu'aucune donnée d'une
filiale n'est visible, interrogeable, modifiable ni signable depuis une autre ; que les documents du régulateur sont
communs aux seules filiales de sa zone ; que le groupe ne voit que des volumes ; que chaque filiale a sa matrice de
délégation dans sa devise ; que l'audit s'exporte par filiale ou par régulateur."""
import asyncio
import json
import time

import pytest
from fastapi.testclient import TestClient

from app import auth, groupe
from app.main import S, app

GROUPE = {"actif": True, "nom": "Groupe Exemple", "siege": "ci", "filiales": {
    "ci": {"nom": "BE Côte d'Ivoire", "pays": "CI", "zone": "umoa", "regulateur": "Commission bancaire de l'UMOA", "devise": "XOF"},
    "sn": {"nom": "BE Sénégal", "pays": "SN", "zone": "umoa", "regulateur": "Commission bancaire de l'UMOA", "devise": "XOF"},
    "cm": {"nom": "BE Cameroun", "pays": "CM", "zone": "cemac", "regulateur": "COBAC", "devise": "XAF"}}}

CI_CONF = {"sub": "ci-2", "name": "Kofi (CI)", "roles": ["conformite", "sovra-user"], "filiales": ["ci"]}
CI_CONS = {"sub": "ci-1", "name": "Awa (CI)", "roles": ["conseiller", "sovra-user"], "filiales": ["ci"]}
SN_CONF = {"sub": "sn-1", "name": "Moussa (SN)", "roles": ["conformite", "sovra-user"], "filiales": ["sn"]}
CM_CONF = {"sub": "cm-1", "name": "Paul (CM)", "roles": ["conformite", "sovra-user"], "filiales": ["cm"]}
CM_DIR = {"sub": "cm-2", "name": "Direction (CM)", "roles": ["direction", "responsable"], "filiales": ["cm"]}
CI_ADM = {"sub": "ci-9", "name": "Admin (CI)", "roles": ["sovra-admin"], "filiales": ["ci"]}
GRP = {"sub": "g-1", "name": "Conformité groupe", "roles": ["conformite", "sovra-admin", "direction"], "filiales": ["*"]}
UMOA = {"sub": "u-1", "name": "Conformité UMOA", "roles": ["conformite", "sovra-user"], "filiales": ["@umoa"]}


@pytest.fixture(scope="module")
def c():
    groupe.configurer(GROUPE)
    try:
        with TestClient(app) as client:
            yield client
    finally:
        groupe.configurer(None)
        app.dependency_overrides.clear()


def as_user(u, filiale=None):
    async def f():
        return groupe.resoudre(dict(u), filiale)
    app.dependency_overrides[auth.current_user] = f


def put(c, name, text, espace="general", niveau="filiale"):
    r = c.post("/api/documents", files={"files": (name, text.encode(), "text/markdown")},
               data={"espace": espace, "niveau": niveau})
    if r.status_code != 200:
        return r
    jid = r.json()["jobs"][0]
    for _ in range(100):
        j = next((x for x in c.get("/api/jobs").json()["jobs"] if x["id"] == jid), None)
        if j and j["status"] in ("termine", "erreur"):
            return j
        time.sleep(0.05)
    raise AssertionError("ingestion bloquée")


def found(c, q, mot):
    return any(mot in h["texte"] for h in c.post("/api/search", json={"query": q}).json()["resultats"])


def titres(c):
    return {d["titre"] for d in c.get("/api/documents").json()["documents"]}


# ── Périmètre ─────────────────────────────────────────────────────────────
def test_perimetre_depuis_l_annuaire_et_filiale_active():
    assert groupe.jetons_depuis_groupes(["/Filiales/ci", "/Regulateurs/umoa", "/Groupe", "/Conseillers"]) == ["ci", "@umoa", "*"]
    groupe.configurer(GROUPE)
    assert groupe.perimetre(UMOA) == ["ci", "sn"] and groupe.perimetre(GRP) == ["ci", "cm", "sn"]
    assert groupe.active(CM_CONF) == "cm" and groupe.active(UMOA, "sn") == "sn"
    with pytest.raises(Exception) as e:
        groupe.active(CM_CONF, "ci")  # hors périmètre
    assert getattr(e.value, "status_code", None) == 403
    with pytest.raises(Exception):
        groupe.active({"sub": "x", "roles": ["conseiller"], "filiales": []})  # sans rattachement : aucun accès
    assert groupe.valider({"filiales": {"umoa": {"nom": "x", "pays": "CI", "zone": "umoa", "devise": "XOF"}}})


# ── Documents à trois niveaux ─────────────────────────────────────────────
def test_documents_cloisonnes_par_filiale(c):
    as_user(CI_CONF)
    assert put(c, "proc-ci.md", "# Procédure ivoirienne\n## Délais\nLe délai zorbalique de traitement est de 5 jours.")["status"] == "termine"
    as_user(CM_CONF)
    assert put(c, "proc-cm.md", "# Procédure camerounaise\n## Délais\nLe délai quintovique de traitement est de 7 jours.")["status"] == "termine"
    assert found(c, "délai quintovique", "quintovique") and not found(c, "délai zorbalique", "zorbalique")
    assert "proc-ci" not in titres(c)
    as_user(CI_CONF)
    assert found(c, "délai zorbalique", "zorbalique") and not found(c, "délai quintovique", "quintovique")
    d = next(d for d in c.get("/api/documents").json()["documents"] if d["titre"] == "proc-ci")
    assert d["espace"] == "ci/general"
    as_user(CM_CONF)
    assert c.delete(f"/api/documents/{d['id']}").status_code == 404  # n'existe pas pour une autre filiale
    # les documents d'avant l'activation du groupe appartiennent au siège
    as_user(CI_CONF)
    nb_ci = len(c.get("/api/documents").json()["documents"])
    as_user(SN_CONF)
    assert len(c.get("/api/documents").json()["documents"]) < nb_ci


def test_documents_du_regulateur_et_du_groupe(c):
    as_user(CI_CONF)  # conformité d'une seule filiale : ne publie pas pour toute la zone
    r = put(c, "inst-umoa.md", "# Avis UMOA\nTexte", espace="reglementaire", niveau="regulateur")
    assert r.status_code == 403
    as_user(UMOA)  # conformité couvrant toute l'UMOA
    assert put(c, "inst-umoa.md", "# Avis BCEAO\n## Seuil\nLe seuil plombique de déclaration des espèces est publié par la BCEAO.",
               espace="reglementaire", niveau="regulateur")["status"] == "termine"
    as_user(GRP)
    assert put(c, "charte.md", "# Charte éthique du groupe\n## Principe\nLe principe galvanique s'applique à toutes les filiales.",
               espace="general", niveau="groupe")["status"] == "termine"
    for u, umoa_visible in ((CI_CONF, True), (SN_CONF, True), (CM_CONF, False)):
        as_user(u)
        assert found(c, "seuil plombique", "plombique") is umoa_visible, u["name"]
        assert found(c, "principe galvanique", "galvanique"), u["name"]  # politique du groupe : partout
    as_user(CM_CONF)  # lisible, mais non modifiable par une filiale
    d = next(d for d in c.get("/api/documents").json()["documents"] if d["titre"] == "charte")
    assert d["espace"] == "groupe/general"
    assert c.delete(f"/api/documents/{d['id']}").status_code == 403


def test_reponses_en_cache_jamais_partagees_entre_filiales():
    from app import sobriete, tools
    groupe.configurer(GROUPE)
    k = {}
    for u in (CI_CONF, CM_CONF):
        uu = groupe.resoudre(dict(u))
        k[u["sub"]] = sobriete.CacheReponses.cle("generaliste", "Quels délais ?", None,
                                                 tools.espaces_for(uu["roles"], uu), "g")
    assert k["ci-2"] != k["cm-1"]


# ── Connecteurs ───────────────────────────────────────────────────────────
def test_connecteurs_de_la_seule_filiale_active(c):
    from app import tools
    from app.connectors import ConnectorError
    reg = tools.REGISTRY
    ids = list(reg.connectors)[:2]
    reg.connectors[ids[0]].cfg["filiale"] = "cm"
    try:
        as_user(CI_ADM)
        vus = {x["id"] for x in c.get("/api/connectors").json()["connecteurs"]}
        assert ids[0] not in vus and ids[1] in vus
        assert c.post(f"/api/connectors/{ids[0]}/test").status_code == 404
        caps_ci = reg.capabilities(None, "ci")
        assert all(reg.filiale_de(cn) == "ci" for v in caps_ci.values() for cn, _ in v)
        op = next(iter(reg.connectors[ids[0]].ops))
        with pytest.raises(ConnectorError, match="cloisonnement"):
            asyncio.run(reg.call_meta(ids[0], op, {}, groupe.resoudre(dict(CI_CONF))))
    finally:
        reg.connectors[ids[0]].cfg.pop("filiale", None)


# ── Quatre yeux, alertes, dossiers ────────────────────────────────────────
def _demande(filiale, titre="Dérogation"):
    async def go():
        groupe.FILIALE.set(filiale)
        return await S["store"].create_approval({"id": f"act_{filiale}_{time.time_ns()}", "kind": "derogation_credit",
                                                 "title": titre, "risk": "modere", "requested_by": "Quelqu'un",
                                                 "payload": {"montant": 1000}})
    return asyncio.run(go())


def test_demandes_cloisonnees_et_signees_dans_la_filiale(c):
    a_cm = _demande("cm", "Dérogation Douala")
    assert a_cm["filiale"] == "cm"
    as_user(CI_CONF)
    assert a_cm["id"] not in {a["id"] for a in c.get("/api/approvals").json()["approvals"]}
    assert c.get(f"/api/approvals/{a_cm['id']}").status_code == 404
    assert c.post(f"/api/approvals/{a_cm['id']}/decision", json={"decision": "approuvee"}).status_code == 404
    as_user(CM_CONF)
    assert a_cm["id"] in {a["id"] for a in c.get("/api/approvals").json()["approvals"]}
    # hors démonstration : la fonction groupe voit la demande mais ne signe pas à la place de la filiale
    from app.decisions import Decisions
    D = Decisions(S["store"], S["decisions"].cfg, demo=False)
    a = {**a_cm, "signatures": [{"roles": ["conformite"], "par": None}], "status": "en_attente"}
    ok, _, why = D.eligibility(a, groupe.resoudre(dict(GRP), "cm"))
    assert not ok and "réservée aux collaborateurs de la filiale cm" in why
    assert D.eligibility(a, groupe.resoudre(dict(CM_CONF)))[0]
    assert not D.eligibility(a, groupe.resoudre(dict(CI_CONF)))[0]
    groupe.configurer({**GROUPE, "signatures_groupe": True})
    assert D.eligibility(a, groupe.resoudre(dict(GRP), "cm"))[0]
    groupe.configurer(GROUPE)


def test_alertes_et_dossiers_d_un_meme_client_restent_par_filiale(c):
    async def go():
        out = []
        for f in ("ci", "cm"):
            groupe.FILIALE.set(f)
            a = await S["store"].add_alert({"id": f"al_{f}_{time.time_ns()}", "source": f"src-{f}", "reference": f"R-{time.time_ns()}",
                                            "score": 0.9, "niveau": "critique", "motifs": ["fractionnement"], "details": {}})
            case, _, _ = await S["cases"].attach(a, "ACME SARL", 1000)
            out.append((a, case))
        return out
    (a_ci, case_ci), (a_cm, case_cm) = asyncio.run(go())
    assert case_ci["id"] != case_cm["id"]  # même client, deux filiales : deux dossiers
    as_user(CI_CONF)
    ids = {a["id"] for a in c.get("/api/surveillance").json()["alertes"]}
    assert a_ci["id"] in ids and a_cm["id"] not in ids
    assert c.get(f"/api/dossiers/{case_cm['id']}").status_code == 404
    assert c.post(f"/api/surveillance/alertes/{a_cm['id']}", json={"statut": "en_analyse"}).status_code == 404
    assert case_ci["id"] in {d["id"] for d in c.get("/api/dossiers").json()["dossiers"]}


# ── Profil réglementaire et matrice par filiale ───────────────────────────
def test_chaque_filiale_a_sa_matrice_dans_sa_devise(c):
    as_user(CM_CONF)
    mx = c.get("/api/profil/conversion", params={"devise": "XAF"}).json()
    bad = c.post("/api/profil/demande", json={"proposition": {"zone": "umoa", "pays": ["CI"], "matrice": mx}})
    assert bad.status_code == 422
    a = c.post("/api/profil/demande", json={"proposition": {"zone": "cemac", "pays": ["CM"], "matrice": mx},
                                            "motif": "Mise en service filiale"}).json()
    assert a["filiale"] == "cm"
    for u in (CM_CONF, CM_DIR):  # deux signatures, de la filiale camerounaise
        as_user(u)
        r = c.post(f"/api/approvals/{a['id']}/decision", json={"decision": "approuvee", "comment": "Comité conformité CM"})
        assert r.status_code == 200, r.text
    assert c.get("/api/decisions/matrice").json()["devise"] == "XAF"
    assert c.get("/api/profil").json()["version"] == 1
    as_user(CI_CONF)
    assert c.get("/api/decisions/matrice").json()["devise"] != "XAF"  # le siège garde la sienne
    assert c.get("/api/profil").json().get("version", 0) == 0


# ── Vue groupe et audit ───────────────────────────────────────────────────
def test_synthese_groupe_agregee_sur_le_perimetre(c):
    as_user(CI_CONF)
    assert c.get("/api/groupe/synthese").status_code == 200  # conformité : sa seule filiale
    assert [f["id"] for f in c.get("/api/groupe/synthese").json()["filiales"]] == ["ci"]
    as_user(GRP)
    r = c.get("/api/groupe/synthese").json()
    assert [f["id"] for f in r["filiales"]] == ["ci", "cm", "sn"]
    cm = next(f for f in r["filiales"] if f["id"] == "cm")
    assert cm["devise_matrice"] == "XAF" and cm["decisions_en_attente"] >= 0 and cm["documents"] >= 1
    assert r["documents_communs"]["regulateur"]["umoa"] >= 1 and r["documents_communs"]["groupe"] >= 1
    txt = json.dumps(r, ensure_ascii=False)
    assert "proc-cm" not in txt and "quintovique" not in txt and "ACME" not in txt  # des volumes, jamais de contenu


def test_audit_par_filiale_et_par_regulateur(c):
    as_user(UMOA)
    assert c.get("/api/groupe/audit", params={"regulateur": "cemac"}).status_code == 403
    assert c.get("/api/audit/export").status_code == 403  # journal intégral : fonctions du groupe seulement
    lignes = [json.loads(x) for x in c.get("/api/groupe/audit", params={"regulateur": "umoa"}).text.splitlines()]
    assert "extrait" in lignes[0] and "fin_extrait" in lignes[-1]  # sceaux en tête, récapitulatif en fin
    lignes = lignes[1:-1]
    fil = {(json.loads(e["canon"]).get("contenu") or {}).get("filiale") for e in lignes}
    assert lignes and fil <= {"ci", "sn", None} and "cm" not in fil
    import hashlib
    assert all(hashlib.sha256(e["canon"].encode()).hexdigest() == e["hash"] for e in lignes)  # chaque entrée se vérifie
    as_user(GRP)
    assert c.get("/api/audit/export").status_code == 200
    cm = [json.loads(x) for x in c.get("/api/groupe/audit", params={"filiale": "cm"}).text.splitlines()][1:-1]
    assert cm and all((json.loads(e["canon"]).get("contenu") or {}).get("filiale") == "cm" for e in cm)


def test_groupe_inactif_rien_ne_change():
    groupe.configurer({"actif": False})
    from app import tools
    assert tools.espaces_for(["conformite"], {"sub": "x", "roles": ["conformite"]}) == tools.espaces_for(["conformite"])
    assert groupe.espace_ecriture({"roles": []}, "general") == "general"
    groupe.configurer(GROUPE)
