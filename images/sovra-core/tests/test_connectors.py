"""Tests des connecteurs NEXUS : chaque mode de connexion, la sécurité et la résilience."""
import asyncio
import sqlite3

import httpx
import pytest

from app.connectors import Registry, build, load_catalog
from app.connectors.core import ConnectorError, normalize
from app.connectors.swift import parse_mt, parse_mx
from app.store import MemStore

ADMIN = {"sub": "t", "roles": ["sovra-admin"]}
CONSEILLER = {"sub": "c", "roles": ["conseiller", "sovra-user"]}


def run(coro):
    return asyncio.run(coro)


def registry(conf, transport=None, catalog=None):
    return Registry(MemStore(), catalog=catalog or {}, bank_cfg={"connecteurs": conf}, transport=transport)


# ── SQL ──────────────────────────────────────────────────────────────────────
def sql_conf(db):
    return {"cbs": {"nom": "Core test", "actif": True, "mode": "sql", "roles": ["conseiller"], "modes": {"sql": {
        "connexion": {"dialecte": "sqlite", "base": db},
        "operations": {
            "client": {"capacite": "client.rechercher",
                       "parametres": [{"nom": "client_id"}, {"nom": "nom"}],
                       "requete": "SELECT id AS client_id, raison AS nom, seg AS segment FROM clients "
                                  "WHERE (:client_id IS NULL OR id = :client_id) "
                                  "AND (:nom IS NULL OR raison LIKE '%' || :nom || '%')"},
            "pirate": {"capacite": "client.rechercher", "requete": "DELETE FROM clients"}}}}}}


@pytest.fixture
def db(tmp_path):
    p = tmp_path / "cbs.db"
    cx = sqlite3.connect(p)
    cx.execute("CREATE TABLE clients (id TEXT, raison TEXT, seg TEXT)")
    cx.executemany("INSERT INTO clients VALUES (?,?,?)", [("C1", "Awa Diallo", "premium"), ("C2", "Sahel Négoce", "PME")])
    cx.commit()
    cx.close()
    return str(p)


def test_sql_named_query_and_pivot(db):
    r = registry(sql_conf(db))
    rows = run(r.call("cbs", "client", {"nom": "Sahel"}, CONSEILLER))
    assert rows == [{"client_id": "C2", "nom": "Sahel Négoce", "segment": "PME"}]
    assert run(r.query("client.rechercher", {"client_id": "C1"}, CONSEILLER))["resultats"][0]["nom"] == "Awa Diallo"


def test_sql_write_refused(db):
    with pytest.raises(ConnectorError, match="lectures"):
        run(registry(sql_conf(db)).call("cbs", "pirate", {}, ADMIN))


def test_roles_enforced(db):
    with pytest.raises(ConnectorError, match="habilitation"):
        run(registry(sql_conf(db)).call("cbs", "client", {}, {"sub": "x", "roles": ["data-scientist"]}))


# ── REST (jeton type MTN MoMo, cache du jeton, disjoncteur) ──────────────────
def momo_conf():
    return {"momo": {"nom": "MoMo", "actif": True, "mode": "rest", "roles": ["conseiller"],
                     "resilience": {"tentatives": 0, "disjoncteur": {"echecs": 2, "pause_s": 60}},
                     "modes": {"rest": {"connexion": {
                         "url_base": "https://momo.test", "entetes": {"Ocp-Apim-Subscription-Key": "${env:MOMO_KEY}"},
                         "authentification": {"type": "jeton", "url_jeton": "/collection/token/",
                                              "client_id": "${env:MOMO_USER}", "client_secret": "${env:MOMO_PWD}"}},
                         "operations": {"wallet": {
                             "capacite": "wallet.statut", "parametres": [{"nom": "msisdn", "obligatoire": True}],
                             "requete_http": {"chemin": "/collection/v1_0/accountholder/msisdn/{msisdn}/active"},
                             "correspondance": {"actif": "result"}}}}}}}


def test_rest_token_cached_and_mapping(monkeypatch):
    monkeypatch.setenv("MOMO_KEY", "k")
    monkeypatch.setenv("MOMO_USER", "u")
    monkeypatch.setenv("MOMO_PWD", "p")
    calls = []

    def handler(req):
        calls.append(req.url.path)
        assert req.headers["Ocp-Apim-Subscription-Key"] == "k"
        if req.url.path == "/collection/token/":
            assert req.headers["Authorization"].startswith("Basic ")
            return httpx.Response(200, json={"access_token": "T", "expires_in": 3600})
        assert req.headers["Authorization"] == "Bearer T"
        return httpx.Response(200, json={"result": True})

    r = registry(momo_conf(), httpx.MockTransport(handler))
    for _ in range(2):
        assert run(r.call("momo", "wallet", {"msisdn": "22507"}, CONSEILLER))[0]["actif"] is True
    assert calls.count("/collection/token/") == 1


def test_missing_secret_and_circuit_breaker(monkeypatch):
    for k in ("MOMO_KEY", "MOMO_USER", "MOMO_PWD"):
        monkeypatch.delenv(k, raising=False)
    with pytest.raises(ConnectorError, match="secret manquant"):
        run(registry(momo_conf(), httpx.MockTransport(lambda r: httpx.Response(200))).call(
            "momo", "wallet", {"msisdn": "1"}, ADMIN))
    monkeypatch.setenv("MOMO_KEY", "k")
    monkeypatch.setenv("MOMO_USER", "u")
    monkeypatch.setenv("MOMO_PWD", "p")
    r = registry(momo_conf(), httpx.MockTransport(lambda req: (_ for _ in ()).throw(httpx.ConnectError("down"))))
    for _ in range(2):
        with pytest.raises(ConnectorError, match="ConnectError"):
            run(r.call("momo", "wallet", {"msisdn": "1"}, ADMIN))
    with pytest.raises(ConnectorError, match="disjoncteur"):
        run(r.call("momo", "wallet", {"msisdn": "1"}, ADMIN))


def test_soap_xml_response():
    soap = ("<s:Envelope xmlns:s='http://schemas.xmlsoap.org/soap/envelope/'><s:Body><r><Alerte><Id>A1</Id>"
            "<Score>87</Score></Alerte><Alerte><Id>A2</Id><Score>40</Score></Alerte></r></s:Body></s:Envelope>")
    conf = {"aml": {"nom": "AML", "actif": True, "mode": "rest", "modes": {"rest": {
        "connexion": {"url_base": "https://aml.test"},
        "operations": {"alertes": {"capacite": "lcbft.alertes", "lecture_post": True,
                                   "requete_http": {"methode": "POST", "chemin": "/ws",
                                                                                "corps": "<q/>"},
                                   "reponse": {"format": "xml", "balise_enregistrement": "Alerte"},
                                   "correspondance": {"alerte_id": "Id", "score": "Score"}}}}}}}
    r = registry(conf, httpx.MockTransport(lambda req: httpx.Response(200, text=soap)))
    assert run(r.call("aml", "alertes", {}, ADMIN)) == [{"alerte_id": "A1", "score": 87.0}, {"alerte_id": "A2", "score": 40.0}]


# ── SWIFT MT / ISO 20022 ─────────────────────────────────────────────────────
MT103 = """{1:F01BEXACIABAXXX0000000000}{2:I103BNPAFRPPXXXXN}{4:
:20:FT2611270001
:23B:CRED
:32A:261127EUR15250,75
:50K:/CI0080011234567
SAHEL NEGOCE SARL
ABIDJAN
:59:/FR7630004000031234567890143
ETS DUPONT IMPORT
:70:FACTURE 2026-118
:71A:SHA
-}"""
MT940 = """{1:F01BEXACIABAXXX0000000000}{2:O9401200261127BNPAFRPPAXXX00000000002611271200N}{4:
:20:STMT001
:25:CI0080011234567
:28C:1/1
:60F:C261126XOF1000000,
:61:2611271127D250000,NTRFREF1//B1
:61:2611271127C1250000,NTRFREF2//B2
:62F:C261127XOF2000000,
-}"""
PACS008 = """<Document xmlns="urn:iso:std:iso:20022:tech:xsd:pacs.008.001.08"><FIToFICstmrCdtTrf>
<GrpHdr><MsgId>M1</MsgId><CreDtTm>2026-11-27T10:00:00</CreDtTm></GrpHdr>
<CdtTrfTxInf><PmtId><InstrId>I1</InstrId><EndToEndId>E2E-77</EndToEndId></PmtId>
<IntrBkSttlmAmt Ccy="EUR">9800.00</IntrBkSttlmAmt><IntrBkSttlmDt>2026-11-27</IntrBkSttlmDt>
<Dbtr><Nm>Kouassi Yao</Nm></Dbtr><DbtrAgt><FinInstnId><BICFI>BEXACIAB</BICFI></FinInstnId></DbtrAgt>
<CdtrAgt><FinInstnId><BICFI>CITIUS33</BICFI></FinInstnId></CdtrAgt><Cdtr><Nm>Global Trade LLC</Nm></Cdtr>
<CdtrAcct><Id><Othr><Id>998877</Id></Othr></Id></CdtrAcct><RmtInf><Ustrd>CONSULTING</Ustrd></RmtInf>
</CdtTrfTxInf></FIToFICstmrCdtTrf></Document>"""
CAMT053 = """<Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.053.001.08"><BkToCstmrStmt><Stmt>
<Acct><Id><IBAN>CI0080011234567</IBAN></Id></Acct>
<Ntry><NtryRef>N1</NtryRef><Amt Ccy="XOF">50000</Amt><CdtDbtInd>DBIT</CdtDbtInd><BookgDt><Dt>2026-11-27</Dt></BookgDt></Ntry>
</Stmt></BkToCstmrStmt></Document>"""


def test_swift_mt_parsing():
    m = parse_mt(MT103)[0]
    assert (m["type"], m["reference"], m["montant"], m["devise"], m["date"]) == ("MT103", "FT2611270001", 15250.75, "EUR", "2026-11-27")
    assert (m["donneur"], m["beneficiaire"], m["sens"]) == ("SAHEL NEGOCE SARL", "ETS DUPONT IMPORT", "emis")
    assert (m["banque_emettrice"], m["banque_receptrice"]) == ("BEXACIABXXX", "BNPAFRPPXXXX")
    st = parse_mt(MT940)
    assert [(x["sens"], x["montant"]) for x in st] == [("debit", 250000.0), ("credit", 1250000.0)]


def test_iso20022_parsing():
    p = parse_mx(PACS008)[0]
    assert (p["type"], p["reference"], p["montant"], p["devise"], p["beneficiaire"]) == ("pacs.008", "E2E-77", 9800.0, "EUR", "Global Trade LLC")
    c = parse_mx(CAMT053)[0]
    assert (c["type"], c["compte"], c["sens"], c["montant"]) == ("camt.053", "CI0080011234567", "debit", 50000.0)


def test_files_driver_swift_directory(tmp_path):
    (tmp_path / "a.fin").write_text(MT103)
    (tmp_path / "b.xml").write_text(PACS008)
    (tmp_path / "ignore.log").write_text("x")
    conf = {"swift": {"nom": "SWIFT", "actif": True, "mode": "fichiers", "modes": {"fichiers": {
        "connexion": {"type": "local", "chemin": str(tmp_path)},
        "operations": {
            "mt": {"capacite": "swift.messages", "motif": "*.fin", "format": {"type": "swift_mt"},
                   "parametres": [{"nom": "reference"}], "filtres": {"reference": "reference"}},
            "mx": {"capacite": "swift.messages", "motif": "*.xml", "format": {"type": "iso20022"}}}}}}}
    r = registry(conf)
    assert run(r.call("swift", "mt", {"reference": "FT2611270001"}, ADMIN))[0]["fichier"] == "a.fin"
    assert run(r.call("swift", "mt", {"reference": "AUTRE"}, ADMIN)) == []
    assert run(r.call("swift", "mx", {}, ADMIN))[0]["reference"] == "E2E-77"


def test_csv_and_fixed_formats(tmp_path):
    (tmp_path / "tx.csv").write_text("PAN;MONTANT;DATE\n4970****1234;12 500,50;2026-11-27\n")
    (tmp_path / "tx.txt").write_text("4970****9999000125002026-11-26\n")
    conf = {"pc": {"nom": "Monétique", "actif": True, "mode": "fichiers", "modes": {"fichiers": {
        "connexion": {"chemin": str(tmp_path)},
        "operations": {
            "csv": {"capacite": "carte.transactions", "motif": "*.csv", "format": {"type": "csv", "separateur": ";"},
                    "correspondance": {"carte": "PAN", "montant": "MONTANT", "date": "DATE"}},
            "fixe": {"capacite": "carte.transactions", "motif": "*.txt", "format": {"type": "fixe", "colonnes": [
                {"nom": "PAN", "debut": 1, "longueur": 12}, {"nom": "MT", "debut": 13, "longueur": 8}]},
                "correspondance": {"carte": "PAN", "montant": "MT"}}}}}}}
    r = registry(conf)
    assert run(r.call("pc", "csv", {}, ADMIN))[0]["montant"] == 12500.5
    assert run(r.call("pc", "fixe", {}, ADMIN))[0] == {"carte": "4970****9999", "montant": 12500.0}


# ── Catalogue livré ──────────────────────────────────────────────────────────
def test_catalog_profiles_are_consistent():
    cat = load_catalog()
    for name in ("carthago", "spark", "vneuron_reis", "swift"):
        assert name in cat, name
    # chaque profil doit passer en simulation et en configuration « bank » sans erreur de structure
    eff = build(cat, {"connecteurs": {k: {"actif": True, "mode": v["mode_conseille"]} for k, v in cat.items()}})
    reg = Registry(MemStore(), catalog=cat, bank_cfg={"connecteurs": {k: {"actif": True, "mode": v["mode_conseille"]}
                                                                    for k, v in cat.items()}})
    for cid, c in reg.connectors.items():
        assert c.ops, cid
        assert c.status() in ("pret", "incomplet", "sortie_a_valider"), cid
        if c.status() in ("incomplet", "sortie_a_valider"):  # jamais exécuté : valeurs inventées ou sortie non validée
            with pytest.raises(ConnectorError, match="incomplet|sortie"):
                op = next(iter(c.ops))
                run(c.run(op, {p["nom"]: "x" for p in c.ops[op].get("parametres", [])}, ADMIN))
    assert set(eff) == set(cat)


def test_demo_simulation_answers_every_capability():
    reg = Registry(MemStore(), catalog=load_catalog(), demo=True)
    caps = reg.capabilities(["sovra-admin"])
    for cap in ("client.rechercher", "compte.consulter", "operations.historique", "swift.messages",
                "lcbft.alertes", "wallet.statut", "carte.transactions", "credit.rapport"):
        res = run(reg.query(cap, {"client_id": "CL1", "msisdn": "+225", "compte_id": "1"}, ADMIN))
        assert res["mode"] == "simulation" and res["resultats"], cap


def test_normalize_numbers():
    assert normalize("operation", {"m": "1 234,5"}, {"montant": "m"}) == {"montant": 1234.5}


def test_un_sanctions_profile_on_official_format(tmp_path):
    (tmp_path / "consolidated.xml").write_text(
        "<CONSOLIDATED_LIST><INDIVIDUALS><INDIVIDUAL><FIRST_NAME>JOHN</FIRST_NAME><SECOND_NAME>EXAMPLEMAN</SECOND_NAME>"
        "<UN_LIST_TYPE>Al-Qaida</UN_LIST_TYPE><REFERENCE_NUMBER>QDi.999</REFERENCE_NUMBER></INDIVIDUAL></INDIVIDUALS>"
        "<ENTITIES><ENTITY><FIRST_NAME>SAHEL FRONT TRADING</FIRST_NAME><REFERENCE_NUMBER>QDe.123</REFERENCE_NUMBER></ENTITY></ENTITIES>"
        "</CONSOLIDATED_LIST>")
    cat = load_catalog()
    reg = Registry(MemStore(), catalog=cat, bank_cfg={"connecteurs": {"listes_sanctions": {
        "actif": True, "mode": "fichiers", "modes": {"fichiers": {"connexion": {"chemin": str(tmp_path)}}}}}})
    res = run(reg.query("lcbft.filtrage", {"nom": "exampleman"}, CONSEILLER))
    assert res["resultats"][0]["reference"] == "QDi.999"
    assert run(reg.query("lcbft.filtrage", {"nom": "personne"}, CONSEILLER))["resultats"] == []
    assert run(reg.query("lcbft.filtrage", {"nom": "sahel front"}, CONSEILLER))["resultats"][0]["reference"] == "QDe.123"
