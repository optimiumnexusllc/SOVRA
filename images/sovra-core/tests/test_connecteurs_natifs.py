"""Connecteurs natifs aux systèmes du terrain : kits pré-remplis, reconnaissance, apprentissage, souveraineté,
recette et mise en service à quatre yeux, rapprochement mobile money."""
import asyncio
import os
import sqlite3

import httpx
import pytest
from fastapi.testclient import TestClient

from app.connectors import Registry, load_catalog
from app.connectors.core import ConnectorError, PLACEHOLDER, placeholders
from app.connectors.mise_en_service import MiseEnService
from app.connectors.rapprochement import match
from app.connectors.reconnaissance import learn, mask, recognize_sql
from app.connectors.simulation import miroir_day, wallet_day
from app.connectors.sql import dialect_macros
from app.store import MemStore

ADMIN = {"sub": "a", "name": "Admin DSI", "roles": ["sovra-admin"]}
# Points de contrôle d'exactitude : valeurs relevées dans le progiciel (ici, la base de test au format Amplitude)
CTL_AMPLITUDE = [
    {"operation": "client", "type": "valeur", "champ": "nom", "parametres": {"client_id": "C001"}, "attendu": "Diallo Awa",
     "source": "Fiche client Amplitude du 01/12/2026"},
    {"operation": "comptes", "type": "valeur", "champ": "solde", "parametres": {"compte_id": "0011234"}, "attendu": "125 000",
     "source": "Consultation de compte, arrêté du 30/11/2026"},
    {"operation": "historique", "type": "somme", "champ": "montant", "parametres": {"compte_id": "0011234", "depuis": "2026-11-01"},
     "attendu": 450000, "source": "Relevé de compte de novembre 2026"}]


def run(c):
    return asyncio.run(c)


# ── Kits ─────────────────────────────────────────────────────────────────────────────────────────────────────
def test_core_banking_kits_are_prefilled_and_sourced():
    cat = load_catalog()
    for cid in ("flexcube", "finacle", "amplitude"):
        sql = cat[cid]["modes"]["sql"]
        for oid, op in sql["operations"].items():
            assert PLACEHOLDER not in op["requete"], (cid, oid)  # plus aucune requête à écrire par la banque
            assert op["schema"] and op["fiabilite"] in ("documentee", "usage_courant", "a_verifier"), (cid, oid)
        # seule la connexion propre à la banque reste à fournir
        assert {p.split(".")[-1] for p in placeholders(sql["connexion"])} <= {"hote", "service"}
        assert cat[cid]["kit"]["sources"] and cat[cid]["kit"]["signature"]
    # honnêteté : Amplitude (modèle non publié) n'est jamais présenté comme documenté
    assert {op["fiabilite"] for op in cat["amplitude"]["modes"]["sql"]["operations"].values()} == {"a_verifier"}
    assert {op["fiabilite"] for op in cat["flexcube"]["modes"]["sql"]["operations"].values()} == {"documentee"}
    t24 = cat["t24"]["modes"]["rest"]["operations"]
    assert t24["client"]["requete_http"]["chemin"] == "/api/v1.0.0/party/customers/{client_id}"
    assert all(op.get("apprendre_correspondance") for op in t24.values())
    wave = cat["wave"]["modes"]["rest"]["operations"]["transactions"]
    assert wave["requete_http"]["chemin"] == "/v1/transactions" and wave["correspondance"]["reference"] == "transaction_id"
    for op_ in ("orange_money", "airtel_money", "mtn_momo", "mpesa", "wave"):  # relevé quotidien sans sortie Internet
        assert any(o["capacite"] == "wallet.transactions" for o in cat[op_]["modes"]["fichiers"]["operations"].values()), op_


def test_portable_date_macro():
    assert dialect_macros("d >= @DATE(:depuis)", "oracle") == "d >= TO_DATE(:depuis, 'YYYY-MM-DD')"
    assert dialect_macros("d >= @DATE(:depuis)", "postgresql") == "d >= CAST(:depuis AS DATE)"


# ── Reconnaissance SQL sur des bases au format des progiciels ───────────────────────────────────────────────────
def _amplitude_db(path, drop=None):
    cx = sqlite3.connect(path)
    cols = {"BKCLI": "CLI, NOM, PRE, RSO, TCLI, AGE, DOU", "BKCOM": "NCP, CLI, DEV, SDE, CHA, AGE, IFE, DOU",
            "BKHIS": "NCP, DCO, LIB, MON, SEN, DEV, OPE, EVE"}
    for t, c in cols.items():
        if drop and drop[0] == t:
            c = ", ".join(x for x in c.split(", ") if x != drop[1])
        cx.execute(f"CREATE TABLE {t} ({c})")
    rows = {"BKCLI": {"CLI": "C001", "NOM": "DIALLO", "PRE": "AWA", "RSO": "", "TCLI": "1", "AGE": "00100", "DOU": "2019-03-01"},
            "BKCOM": {"NCP": "0011234", "CLI": "C001", "DEV": "952", "SDE": 125000, "CHA": "251100", "AGE": "00100",
                      "IFE": "N", "DOU": "2019-03-02"},
            "BKHIS": {"NCP": "0011234", "DCO": "2026-11-30", "LIB": "VIR SALAIRE", "MON": 450000, "SEN": "C", "DEV": "952",
                      "OPE": "VIR", "EVE": "E1"}}
    for t, r in rows.items():
        r = {k: v for k, v in r.items() if not (drop and drop == (t, k))}
        cx.execute(f"INSERT INTO {t} ({', '.join(r)}) VALUES ({', '.join('?' * len(r))})", list(r.values()))
    cx.commit()
    cx.close()
    return str(path)


def _kit(cid, db):
    cfg = load_catalog()[cid]
    cfg["modes"]["sql"]["connexion"] = {"dialecte": "sqlite", "base": db}
    return cfg


def test_recognition_identifies_amplitude_and_lists_gaps(tmp_path):
    cat = load_catalog()
    ok = recognize_sql("amplitude", _kit("amplitude", _amplitude_db(tmp_path / "a.db")), cat)
    assert ok["progiciel_detecte"][0] == {"profil": "amplitude", "nom": "SBS Core Amplitude", "score": 1.0}
    assert sorted(ok["pretes"]) == ["client", "comptes", "historique"]
    # une version personnalisée sans colonne SDE : l'opération comptes est exclue et l'écart nommé
    gap = recognize_sql("amplitude", _kit("amplitude", _amplitude_db(tmp_path / "b.db", ("BKCOM", "SDE"))), cat)
    assert gap["operations"]["comptes"]["etat"] == "ecarts"
    assert gap["operations"]["comptes"]["colonnes_manquantes"] == {"BKCOM": ["SDE"]}
    assert gap["proposition"]["operations_exclues"] == ["comptes"]


def test_recognition_handles_schema_qualified_finacle_tables(tmp_path):
    main, tb = tmp_path / "m.db", tmp_path / "tbaadm.db"
    sqlite3.connect(main).close()
    cx = sqlite3.connect(tb)
    cx.execute("CREATE TABLE GAM (ACID, FORACID, CIF_ID, ACCT_NAME, SOL_ID, DEL_FLG, ACCT_CRNCY_CODE, CLR_BAL_AMT, "
               "SCHM_CODE, ACCT_CLS_FLG, ACCT_OPN_DATE)")
    cx.execute("CREATE TABLE HTD (TRAN_ID, TRAN_DATE, TRAN_PARTICULAR, TRAN_AMT, TRAN_CRNCY_CODE, PART_TRAN_TYPE, ACID, "
               "PSTD_FLG, DEL_FLG)")  # pas de DTD : historique non utilisable tel quel
    cx.commit()
    cx.close()
    cfg = _kit("finacle", str(main))
    cfg["modes"]["sql"]["connexion"]["options"] = {}

    import app.connectors.reconnaissance as rc
    orig = rc.SqlDriver._query

    def q(self, sql, params, max_rows):  # attache le schéma TBAADM comme le ferait la base Oracle
        import sqlite3 as s3
        with s3.connect(main) as cx2:
            cx2.execute(f"ATTACH DATABASE '{tb}' AS tbaadm")
            cx2.row_factory = s3.Row
            return [dict(r) for r in cx2.execute(sql, params).fetchmany(max_rows)]
    rc.SqlDriver._query = q
    try:
        res = recognize_sql("finacle", cfg, load_catalog())
    finally:
        rc.SqlDriver._query = orig
    assert res["operations"]["comptes"]["etat"] == "prete" and res["operations"]["client"]["etat"] == "prete"
    assert res["operations"]["historique"]["etat"] == "absente"
    assert "TBAADM.DTD" in res["operations"]["historique"]["tables_absentes"]


def test_recognized_amplitude_kit_reads_real_rows_with_currency_conversion(tmp_path):
    db = _amplitude_db(tmp_path / "a.db")
    reg = Registry(MemStore(), catalog=load_catalog(), bank_cfg={"connecteurs": {"amplitude": {
        "actif": True, "mode": "sql", "modes": {"sql": {"connexion": {"dialecte": "sqlite", "base": db}}}}}})
    rows = run(reg.call("amplitude", "comptes", {"client_id": "C001"}, ADMIN))
    assert rows[0]["devise"] == "XOF" and rows[0]["solde"] == 125000 and rows[0]["statut"] == "actif"
    h = run(reg.call("amplitude", "historique", {"compte_id": "0011234", "depuis": "2026-11-01"}, ADMIN))
    assert h[0]["libelle"] == "VIR SALAIRE" and h[0]["sens"] == "C"
    assert run(reg.call("amplitude", "client", {"nom": "diallo"}, ADMIN))[0]["nom"] == "DIALLO AWA"


# ── Apprentissage de correspondance ───────────────────────────────────────────────────────────────────────────
def test_learning_maps_t24_and_wave_fields_and_masks_values():
    t = learn("compte", [{"accountId": "800467", "customerId": "100336", "workingBalance": "125000.50",
                          "availableBalance": "120000", "currencyId": "XOF", "productId": "CURRENT.ACCOUNT"}])
    assert t["correspondance"] == {"compte_id": "accountId", "client_id": "customerId", "devise": "currencyId",
                                   "solde": "workingBalance", "solde_disponible": "availableBalance", "produit": "productId"}
    w = learn("transaction_wallet", [{"timestamp": "2026-12-01T10:00:00Z", "transaction_id": "T_1", "amount": "15000",
                                      "fee": "150", "currency": "XOF", "counterparty_mobile": "+221770000000",
                                      "counterparty_name": "Awa Diallo"}])
    assert w["correspondance"]["reference"] == "transaction_id" and w["correspondance"]["frais"] == "fee"
    assert w["proposition"]["contrepartie"]["apercu"] == "A••••••••o"  # jamais la valeur en clair
    assert mask("+221770000000") != "+221770000000"


# ── Souveraineté, pagination ─────────────────────────────────────────────────────────────────────────────────
def test_internet_egress_cannot_be_authorized_by_file_and_is_paginated_once_validated(monkeypatch):
    monkeypatch.setenv("WAVE_API_KEY", "k")
    pages = {"": {"page_info": {"has_next_page": True, "end_cursor": "c2"}, "items": [
        {"transaction_id": "T1", "amount": "1000", "fee": "10", "currency": "XOF", "timestamp": "2026-12-01T09:00:00Z"}]},
             "c2": {"page_info": {"has_next_page": False}, "items": [
                 {"transaction_id": "T2", "amount": "2500", "fee": "0", "currency": "XOF", "timestamp": "2026-12-01T10:00:00Z"}]}}
    seen = []

    def handler(req):
        seen.append(dict(req.url.params))
        assert req.headers["Authorization"] == "Bearer k"
        return httpx.Response(200, json=pages[req.url.params.get("after", "")])
    reg = Registry(MemStore(), catalog=load_catalog(), transport=httpx.MockTransport(handler), bank_cfg={"connecteurs": {
        "wave": {"actif": True, "mode": "rest", "sorties_autorisees": ["api.wave.com"]}}})
    c = reg.connectors["wave"]
    assert c.status() == "sortie_a_valider"  # le fichier ne peut pas s'auto-autoriser
    with pytest.raises(ConnectorError, match="souveraineté"):
        run(reg.call("wave", "transactions", {"date": "2026-12-01"}, ADMIN))
    assert not seen
    reg.apply_overlay("wave", {"mode": "rest", "sorties_autorisees": ["api.wave.com"], "version": 1})
    rows = run(reg.call("wave", "transactions", {"date": "2026-12-01"}, ADMIN))
    assert [r["reference"] for r in rows] == ["T1", "T2"] and rows[0]["frais"] == 10 and rows[0]["operateur"] == "Wave"
    assert seen[0]["date"] == "2026-12-01" and seen[1]["after"] == "c2"


# ── Recette et mise en service ──────────────────────────────────────────────────────────────────────────────
def test_activation_requires_successful_recette_of_the_same_draft(tmp_path):
    db = _amplitude_db(tmp_path / "a.db")
    store = MemStore()
    run(store.init())
    reg = Registry(store, catalog=load_catalog(), bank_cfg={"connecteurs": {"amplitude": {
        "actif": True, "modes": {"sql": {"connexion": {"dialecte": "sqlite", "base": db}}}}}})
    assert reg.connectors["amplitude"].mode == "simulation"
    mes = MiseEnService(store, reg)
    run(mes.save_draft("amplitude", {"mode": "sql", "essai": {"client_id": "C001", "compte_id": "0011234"},
                                      "controles": CTL_AMPLITUDE}, ADMIN))
    with pytest.raises(ConnectorError, match="connexion"):
        run(mes.save_draft("amplitude", {"mode": "sql", "modes": {"sql": {"connexion": {"hote": "x"}}}}, ADMIN))
    rec = run(mes.recette("amplitude", ADMIN))
    hist = next(o for o in rec["operations"] if o["operation"] == "historique")
    assert hist["resultat"] == "reussie" and hist["lignes"] == 1  # la valeur par défaut « depuis » du kit s'applique
    assert rec["verdict"] == "reussie", rec
    assert [x["resultat"] for x in rec["controles"]] == ["conforme"] * 3
    a = run(mes.request("amplitude", rec["id"], "Mise en service", ADMIN))
    assert a["kind"] == "activation_connecteur" and "historique (1 ligne(s))" in a["summary"]
    assert "3 point(s) de contrôle conforme(s)" in a["summary"]
    with pytest.raises(ConnectorError, match="figé"):
        run(mes.save_draft("amplitude", {"mode": "sql"}, ADMIN))
    run(mes.on_decision({**a, "status": "approuvee", "decided_by": "Conformité"}))
    c = reg.connectors["amplitude"]
    assert c.mode == "sql" and c.status() == "pret" and c.cfg["_mise_en_service"]["valide_par"] == "Conformité"
    # au redémarrage, la mise en service validée est réappliquée
    reg2 = Registry(store, catalog=load_catalog(), bank_cfg={"connecteurs": {"amplitude": {
        "actif": True, "modes": {"sql": {"connexion": {"dialecte": "sqlite", "base": db}}}}}})
    assert run(MiseEnService(store, reg2).load()) == 1 and reg2.connectors["amplitude"].mode == "sql"


def test_changed_draft_or_failed_recette_blocks_activation(tmp_path):
    db = _amplitude_db(tmp_path / "a.db", ("BKCOM", "SDE"))
    store = MemStore()
    run(store.init())
    reg = Registry(store, catalog=load_catalog(), bank_cfg={"connecteurs": {"amplitude": {
        "actif": True, "modes": {"sql": {"connexion": {"dialecte": "sqlite", "base": db}}}}}})
    mes = MiseEnService(store, reg)
    run(mes.save_draft("amplitude", {"mode": "sql", "essai": {"client_id": "C001", "compte_id": "0011234"}}, ADMIN))
    rec = run(mes.recette("amplitude", ADMIN))
    assert rec["verdict"] == "echec" and "SDE" in next(o for o in rec["operations"] if o["operation"] == "comptes")["motif"]
    with pytest.raises(ConnectorError, match="réussie"):
        run(mes.request("amplitude", rec["id"], "", ADMIN))
    run(mes.save_draft("amplitude", {"mode": "sql", "operations_exclues": ["comptes"],
                                      "essai": {"client_id": "C001", "compte_id": "0011234"}}, ADMIN))
    rec2 = run(mes.recette("amplitude", ADMIN))
    assert rec2["verdict"] == "reussie" and rec2["exactitude"]["sans_controle"] == ["client", "historique"]
    with pytest.raises(ConnectorError, match="exactitude non vérifiée"):
        run(mes.request("amplitude", rec2["id"], "", ADMIN))
    run(mes.save_draft("amplitude", {"mode": "sql", "operations_exclues": ["comptes"],
                                      "essai": {"client_id": "C001", "compte_id": "0011234", "x": 1}}, ADMIN))
    with pytest.raises(ConnectorError, match="changé"):
        run(mes.request("amplitude", rec2["id"], "", ADMIN))


def test_recette_never_calls_internet_without_explicit_traced_trial(monkeypatch):
    monkeypatch.setenv("WAVE_API_KEY", "k")
    calls = []
    store = MemStore()
    run(store.init())
    reg = Registry(store, catalog=load_catalog(), transport=httpx.MockTransport(
        lambda r: calls.append(r) or httpx.Response(200, json={"page_info": {}, "items": [
            {"transaction_id": "T1", "amount": "1", "currency": "XOF", "timestamp": "2026-12-01"}]})),
        bank_cfg={"connecteurs": {"wave": {"actif": True}}})
    mes = MiseEnService(store, reg)
    run(mes.save_draft("wave", {"mode": "rest", "operations_exclues": ["solde"], "controles": [
        {"operation": "transactions", "type": "nombre", "parametres": {"date": "2026-12-01"}, "attendu": 1,
         "source": "Export Wave Business du 01/12/2026"}]}, ADMIN))
    with pytest.raises(ConnectorError, match="hors du réseau"):
        run(mes.recette("wave", ADMIN))
    assert not calls
    rec = run(mes.recette("wave", ADMIN, essai_externe=True))
    assert rec["verdict"] == "reussie" and rec["sorties_externes"] == ["api.wave.com"] and calls
    a = run(mes.request("wave", rec["id"], "", ADMIN))
    assert "SORTIE HORS DU RÉSEAU DE LA BANQUE vers api.wave.com" in a["summary"]
    run(mes.on_decision({**a, "status": "approuvee", "decided_by": "Conformité"}))
    assert reg.connectors["wave"].status() == "pret"


# ── Rapprochement ────────────────────────────────────────────────────────────────────────────────────────────
def test_reconciliation_classifies_every_typical_gap():
    lines, st = match(wallet_day("2026-12-01", "Wave"), miroir_day("2026-12-01", "Wave"), "2026-12-01", 1)
    n = {k: v["nombre"] for k, v in st["categories"].items()}
    assert n == {"rapproche": 31, "decale": 1, "ecart_montant": 1, "doublon_banque": 1, "absent_banque": 2,
                 "absent_operateur": 1, "non_definitif": 0}
    assert lines["ecart_montant"][0]["ecart"] == 5000 and lines["absent_operateur"][0]["libelle"] == "REGULARISATION MANUELLE"
    assert all("•" in x["msisdn"] for x in lines["absent_banque"])  # numéros masqués dans le rapport
    # référence absente du champ référence mais présente dans le libellé : retrouvée
    l2, _ = match([{"reference": "MP240001XYZ", "montant": 1000, "statut": "Completed"}],
                  [{"operation_id": "E1", "date": "2026-12-01", "libelle": "MPESA B2W MP240001XYZ", "montant": -1000}],
                  "2026-12-01")
    assert len(l2["rapproche"]) == 1
    l3, _ = match([{"reference": "R1", "montant": 1000, "statut": "PENDING"}], [], "2026-12-01")
    assert l3["non_definitif"] and not l3.get("absent_banque")


@pytest.fixture(scope="module")
def c():
    os.environ["SOVRA_DEMO_REPLICA"] = "/tmp/sovra-pytest-replica/flexcube.db"
    import shutil
    shutil.rmtree("/tmp/sovra-pytest-replica", ignore_errors=True)
    from app.main import app
    with TestClient(app) as client:
        yield client


def test_demo_end_to_end_flexcube_replica_and_wave_reconciliation(c):
    r = c.post("/api/connectors/flexcube/reconnaissance").json()
    assert r["progiciel_detecte"][0]["profil"] == "flexcube" and len(r["pretes"]) == 3
    import sqlite3 as s3
    db = s3.connect("/tmp/sovra-pytest-replica/flexcube.db")
    nom = db.execute("SELECT CUSTOMER_NAME1 FROM STTM_CUSTOMER WHERE CUSTOMER_NO = '000001'").fetchone()[0]
    solde = db.execute("SELECT ACY_CURR_BALANCE FROM STTM_CUST_ACCOUNT WHERE CUST_AC_NO = '001000000101'").fetchone()[0]
    nb = db.execute("SELECT COUNT(*) FROM ACVW_ALL_AC_ENTRIES WHERE AC_NO = '001000000101'").fetchone()[0]
    ctl = [{"operation": "client", "type": "valeur", "champ": "nom", "parametres": {"client_id": "000001"}, "attendu": nom,
            "source": "Écran client FLEXCUBE"},
           {"operation": "comptes", "type": "valeur", "champ": "solde", "parametres": {"compte_id": "001000000101"},
            "attendu": solde, "source": "Écran compte FLEXCUBE"},
           {"operation": "historique", "type": "nombre", "parametres": {"compte_id": "001000000101"}, "attendu": nb,
            "source": "Relevé FLEXCUBE"}]
    assert c.put("/api/connectors/flexcube/brouillon", json={"mode": "sql", "origine": "reconnaissance",
                                                             "controles": ctl}).status_code == 200
    rec = c.post("/api/connectors/flexcube/recette", json={}).json()
    assert rec["verdict"] == "reussie"
    a = c.post("/api/connectors/flexcube/activation", json={"recette_id": rec["id"], "motif": "Recette DSI"}).json()
    a = c.get(f"/api/approvals/{a['id']}").json()
    assert len(a["signatures"]) == 2
    flex = lambda: next(x for x in c.get("/api/connectors").json()["connecteurs"] if x["id"] == "flexcube")  # noqa: E731
    c.post(f"/api/approvals/{a['id']}/decision", json={"decision": "approuvee", "comment": "Contrôle DSI"})
    assert flex()["mode"] == "simulation"  # une signature ne suffit pas
    c.post(f"/api/approvals/{a['id']}/decision", json={"decision": "approuvee", "comment": "Contrôle conformité"})
    assert flex()["mode"] == "sql" and flex()["statut"] == "pret"
    rows = c.post("/api/connectors/flexcube/operations/comptes", json={"client_id": "000002"}).json()["resultats"]
    assert rows[0]["client_id"] == "000002" and rows[0]["statut"] == "actif"
    rep = c.post("/api/rapprochements/wave/execution", params={"jour": "2026-12-01"}).json()
    assert rep["nb_ecarts"] == 5 and rep["sources"]["simulation"] is True
    lst = c.get("/api/rapprochements").json()
    assert lst["configurations"][0]["id"] == "wave" and "details" not in lst["rapports"][0]
    assert c.get("/api/rapprochements/wave/2026-12-01").json()["details"]["absent_banque"]
