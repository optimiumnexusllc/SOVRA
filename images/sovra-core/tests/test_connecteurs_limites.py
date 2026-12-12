"""Limites des connecteurs natifs levées : adaptation d'un kit à la base réelle (substitutions, confirmation locale,
modèle partagé), relevés robustes et réapprentissage sur dérive, rapprochement MTN par référence, Amplitude sur
Informix (ODBC ou extraction UNLOAD), exactitude vérifiée par points de contrôle."""
import asyncio
import io
import sqlite3
import sys
import types
from datetime import date, timedelta

import pytest

from app.connectors import Registry, StructureModifiee, load_catalog, substitute
from app.connectors.core import ConnectorError, normalize
from app.connectors.extraction import script
from app.connectors.files import FichierAbsent, parse
from app.connectors.mise_en_service import MiseEnService
from app.connectors.rapprochement import Rapprochement
from app.connectors.reconnaissance import learn, recognize_sql
from app.store import MemStore

ADMIN = {"sub": "a", "name": "Admin DSI", "roles": ["sovra-admin"]}


def run(c):
    return asyncio.run(c)


def amplitude_db(path, solde_col="SDE"):
    cx = sqlite3.connect(path)
    cx.execute("CREATE TABLE BKCLI (CLI, NOM, PRE, RSO, TCLI, AGE, DOU)")
    cx.execute(f"CREATE TABLE BKCOM (NCP, CLI, DEV, {solde_col}, CHA, AGE, IFE, DOU)")
    cx.execute("CREATE TABLE BKHIS (NCP, DCO, LIB, MON, SEN, DEV, OPE, EVE)")
    cx.execute("INSERT INTO BKCLI VALUES ('C001', 'DIALLO', 'AWA', NULL, '1', '00100', '2019-03-01')")
    cx.execute("INSERT INTO BKCOM VALUES ('0011234', 'C001', '952', 125000, '251100', '00100', 'N', '2019-03-02')")
    cx.execute("INSERT INTO BKHIS VALUES ('0011234', '2026-11-30', 'VIR SALAIRE', 450000, 'C', '952', 'VIR', 'E1')")
    cx.commit()
    cx.close()
    return str(path)


CTL = [{"operation": "client", "type": "valeur", "champ": "nom", "parametres": {"client_id": "C001"}, "attendu": "DIALLO AWA",
        "source": "Fiche client du 01/12/2026"},
       {"operation": "comptes", "type": "valeur", "champ": "solde", "parametres": {"compte_id": "0011234"}, "attendu": 125000,
        "source": "Consultation de compte du 30/11/2026"},
       {"operation": "historique", "type": "nombre", "parametres": {"compte_id": "0011234", "depuis": "2026-11-01"},
        "attendu": 1, "source": "Relevé de novembre 2026"}]


# ── 1. Un kit qui s'adapte à la base réelle ─────────────────────────────────────────────────────────────────────
def test_missing_column_gets_a_suggestion_and_a_validated_substitution(tmp_path):
    db = amplitude_db(tmp_path / "a.db", solde_col="SOLDE")  # version personnalisée : SDE s'appelle SOLDE
    cfg = load_catalog()["amplitude"]
    cfg["modes"]["sql"]["connexion"] = {"dialecte": "sqlite", "base": db}
    r = recognize_sql("amplitude", cfg, load_catalog())
    assert r["operations"]["comptes"]["etat"] == "ecarts"
    assert r["operations"]["comptes"]["suggestions"] == {"BKCOM.SDE": ["SOLDE"]}
    store = MemStore()
    run(store.init())
    reg = Registry(store, catalog=load_catalog(), bank_cfg={"connecteurs": {"amplitude": {
        "actif": True, "modes": {"sql": {"connexion": {"dialecte": "sqlite", "base": db}}}}}})
    mes = MiseEnService(store, reg)
    with pytest.raises(ConnectorError, match="absente du kit"):
        run(mes.save_draft("amplitude", {"mode": "sql", "substitutions": {"comptes": {"BKCOM.XYZ": "SOLDE"}}}, ADMIN))
    with pytest.raises(ConnectorError, match="invalide"):
        run(mes.save_draft("amplitude", {"mode": "sql", "substitutions": {"comptes": {"BKCOM.SDE": "SOLDE; DROP"}}}, ADMIN))
    run(mes.save_draft("amplitude", {"mode": "sql", "substitutions": {"comptes": {"BKCOM.SDE": "SOLDE"}},
                                      "controles": CTL}, ADMIN))
    rec = run(mes.recette("amplitude", ADMIN))
    assert rec["verdict"] == "reussie", rec
    a = run(mes.request("amplitude", rec["id"], "", ADMIN))
    assert "BKCOM.SDE → SOLDE" in a["summary"]
    run(mes.on_decision({**a, "status": "approuvee", "decided_by": "Conformité"}))
    c = reg.connectors["amplitude"]
    assert {o["fiabilite_locale"] for o in c.describe()["operations"]} == {"confirmee"}  # confirmé sur CETTE base
    assert run(reg.call("amplitude", "comptes", {"compte_id": "0011234"}, ADMIN))[0]["solde"] == 125000


def test_substitution_refuses_ambiguous_column():
    op = {"requete": "SELECT CLI FROM BKCOM JOIN BKCLI", "schema": {"BKCOM": ["CLI"], "BKCLI": ["CLI"]}}
    with pytest.raises(ConnectorError, match="ambigu"):
        substitute(op, {"BKCOM.CLI": "CLIENT"})


def test_validated_model_exports_without_data_and_imports_as_draft(tmp_path):
    db = amplitude_db(tmp_path / "a.db", solde_col="SOLDE")
    store = MemStore()
    run(store.init())
    reg = Registry(store, catalog=load_catalog(), bank_cfg={"connecteurs": {"amplitude": {
        "actif": True, "modes": {"sql": {"connexion": {"dialecte": "sqlite", "base": db, "hote": "core.banque.local"}}}}}})
    mes = MiseEnService(store, reg)
    with pytest.raises(ConnectorError, match="aucune configuration"):
        run(mes.export_model("amplitude"))
    run(mes.save_draft("amplitude", {"mode": "sql", "substitutions": {"comptes": {"BKCOM.SDE": "SOLDE"}},
                                      "essai": {"client_id": "C001", "compte_id": "0011234"}, "controles": CTL}, ADMIN))
    rec = run(mes.recette("amplitude", ADMIN))
    a = run(mes.request("amplitude", rec["id"], "", ADMIN))
    run(mes.on_decision({**a, "status": "approuvee", "decided_by": "Conformité"}))
    m = run(mes.export_model("amplitude"))
    txt = str(m)
    assert m["schema_confirme"]["BKCOM"] and "SOLDE" in m["schema_confirme"]["BKCOM"]
    for secret in ("C001", "0011234", "core.banque.local", "DIALLO", "125000", "Fiche client"):
        assert secret not in txt  # ni données, ni hôte, ni paramètres d'essai, ni valeurs de contrôle
    # une filiale du groupe importe le modèle : brouillon, à recetter puis valider chez elle
    store2 = MemStore()
    run(store2.init())
    reg2 = Registry(store2, catalog=load_catalog(), bank_cfg={"connecteurs": {"amplitude": {
        "actif": True, "modes": {"sql": {"connexion": {"dialecte": "sqlite", "base": db}}}}}})
    d = run(MiseEnService(store2, reg2).import_model("amplitude", m, ADMIN))
    assert d["substitutions"] == {"comptes": {"BKCOM.SDE": "SOLDE"}} and "modèle importé" in d["origine"]
    assert reg2.connectors["amplitude"].mode == "simulation"  # rien n'est activé par l'import
    with pytest.raises(ConnectorError, match="adresse ou un secret"):
        run(MiseEnService(store2, reg2).import_model("amplitude", {**m, "note": "https://x"}, ADMIN))


# ── 2. Relevés et API : formats réels, réapprentissage sur dérive ───────────────────────────────────────────────
def test_operator_statements_in_real_world_formats():
    # export Windows-1252 avec lignes de titre, séparateur « ; », montants et dates à la française
    raw = ("Relevé Orange Money Business\nPériode : 01/12/2026\n\n"
           "N° de transaction;Date et heure;Montant (XOF);Frais;Numéro client;Statut\n"
           "MP2612010001;01/12/2026 08:15;15 000;150;77 123 45 67;Succès\n").encode("cp1252")
    rows = parse(raw, {"type": "auto"}, "releve_20261201.csv")
    assert rows[0]["N° de transaction"] == "MP2612010001"
    prop = learn("transaction_wallet", rows)
    n = normalize("transaction_wallet", rows[0], prop["correspondance"])
    assert n == {"reference": "MP2612010001", "msisdn": "77 123 45 67", "date": "2026-12-01T08:15:00",
                 "montant": 15000.0, "statut": "Succès", "frais": 150.0}
    # relevé M-Pesa : colonnes crédit / débit séparées
    mp = [{"Receipt No.": "QK1", "Completion Time": "2026-12-01 09:10:11", "Transaction Status": "Completed",
           "Paid In": "", "Withdrawn": "2,500.00"}]
    m = learn("transaction_wallet", mp)
    assert m["correspondance"]["montant"] == {"premier": ["Paid In", "Withdrawn"]}
    assert normalize("transaction_wallet", mp[0], m["correspondance"])["montant"] == 2500.0
    # export Excel
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.append(["Export Airtel Money"])
    ws.append(["Transaction ID", "Date", "Amount", "MSISDN", "Status"])
    ws.append(["AM1", "01/12/2026", 2500, "2250700000000", "TS"])
    buf = io.BytesIO()
    wb.save(buf)
    x = parse(buf.getvalue(), {"type": "auto"}, "airtel_20261201.xlsx")
    assert x == [{"Transaction ID": "AM1", "Date": "01/12/2026", "Amount": "2500", "MSISDN": "2250700000000", "Status": "TS"}]


def test_structure_change_is_refused_and_a_new_mapping_is_proposed(tmp_path):
    d = tmp_path / "om"
    d.mkdir()
    (d / "releve_20261201.csv").write_text("Ref;Date;Montant\nA1;01/12/2026;100\n")
    store = MemStore()
    run(store.init())
    reg = Registry(store, catalog=load_catalog(), bank_cfg={"connecteurs": {"orange_money": {
        "actif": True, "mode": "fichiers", "modes": {"fichiers": {"connexion": {"type": "local", "chemin": str(d)},
                                                                    "operations": {"releve": {"format": {"type": "auto"},
                                                                    "correspondance": {"reference": "Ref", "date": "Date", "montant": "Montant", "msisdn": "Ref", "statut": "Ref"}},
                                                                    "transaction": {"correspondance": {"reference": "Ref", "date": "Date", "montant": "Montant", "msisdn": "Ref", "statut": "Ref"}}}}}}}})
    rows = run(reg.call("orange_money", "releve", {"date": "2026-12-01"}, ADMIN))
    assert rows[0]["reference"] == "A1"
    # l'opérateur change ses colonnes : SOVRA refuse de renvoyer des lignes vides et prépare un brouillon
    (d / "releve_20261202.csv").write_text("ID transaction;Date et heure;Montant (XOF)\nB7;02/12/2026 10:00;250\n")
    with pytest.raises(StructureModifiee, match="structure source modifiée"):
        run(reg.call("orange_money", "releve", {"date": "2026-12-02"}, ADMIN))
    draft = run(store.get_object("connecteur_brouillon", "orange_money"))
    assert draft["origine"] == "derive"
    assert draft["modes"]["fichiers"]["operations"]["releve"]["correspondance"]["reference"] == "ID transaction"
    assert reg.connectors["orange_money"].mode == "fichiers"  # la production n'est pas modifiée sans validation
    with pytest.raises(FichierAbsent):  # relevé pas encore déposé ≠ relevé vide
        run(reg.call("orange_money", "releve", {"date": "2026-12-03"}, ADMIN))


# ── 3. MTN : rapprochement par référence en attendant le relevé ─────────────────────────────────────────────────
def test_mtn_reconciliation_by_reference_then_completed_by_statement(tmp_path, monkeypatch):
    jour = str(date.today() - timedelta(days=1))
    d = tmp_path / "mtn"
    d.mkdir()
    store = MemStore()
    run(store.init())
    reg = Registry(store, catalog=load_catalog(), bank_cfg={"connecteurs": {
        "mtn_momo": {"actif": True, "mode": "simulation"}, "amplitude": {"actif": True}}})
    # MTN : statut par référence (pas de liste du jour) ; relevé lu dans un dossier local
    reg.connectors["mtn_momo"].cfg["modes"]["fichiers"]["connexion"] = {"type": "local", "chemin": str(d)}
    statuts = {"REF-AAA-0001": {"statut": "SUCCESSFUL", "montant": 10000}, "REF-AAA-0002": {"statut": "FAILED", "montant": 5000}}

    async def call_meta(cid, op, params, user):
        if cid == "amplitude":
            return [{"operation_id": "E1", "date": jour, "libelle": "MTN W2B REF-AAA-0001", "montant": 10000, "reference": ""},
                    {"operation_id": "E2", "date": jour, "libelle": "MTN W2B REF-AAA-0002", "montant": 5000, "reference": ""},
                    {"operation_id": "E3", "date": jour, "libelle": "MTN W2B REF-ZZZ-0009", "montant": 700, "reference": ""}], {"mode": "sql"}
        if op == "releve":
            files = list(d.glob(f"*{jour.replace('-', '')}*.csv"))
            if not files:
                raise FichierAbsent("pas encore déposé")
            rows = parse(files[0].read_bytes(), {"type": "auto"}, files[0].name)
            return [{"reference": r["Ref"], "montant": float(r["Montant"]), "statut": "SUCCESSFUL", "date": jour} for r in rows], {"mode": "fichiers"}
        s = statuts.get(params["reference"])
        return ([{**s, "reference": "x"}] if s else []), {"mode": "rest"}
    monkeypatch.setattr(reg, "call_meta", call_meta)
    reg.connectors["mtn_momo"].ops = {"releve": {"capacite": "wallet.transactions"},
                                       "statut_paiement": {"capacite": "wallet.transaction"}}
    reg.connectors["amplitude"].ops = {"historique": {"capacite": "operations.historique"}}
    rp = Rapprochement(store, reg)
    run(rp.save_config({"id": "mtn", "operateur": "mtn_momo", "banque": "amplitude", "compte_miroir": "MIR-MTN",
                        "motif_reference": r"REF-[A-Z]{3}-\d{4}"}, ADMIN))
    r = run(rp.run("mtn", jour))
    assert r["couverture"] == "partielle" and "vérifiée(s) une à une" in r["note"]
    cats = {k: v["nombre"] for k, v in r["categories"].items()}
    assert cats["rapproche"] == 1 and cats["absent_operateur"] == 2
    st = {x["libelle"]: x.get("statut_operateur") for x in r["details"]["absent_operateur"]}
    assert st == {"MTN W2B REF-AAA-0002": "FAILED", "MTN W2B REF-ZZZ-0009": "INCONNUE"}
    # le relevé arrive : la tâche quotidienne refait le jour, rapport complet (un flux opérateur non comptabilisé)
    (d / f"mtn_{jour.replace('-', '')}.csv").write_text("Ref;Montant\nREF-AAA-0001;10000\nREF-AAA-0003;800\n")
    assert run(rp.daily()) >= 1
    r2 = run(store.get_object("rapprochement", f"mtn:{jour}"))
    assert r2["couverture"] == "complete" and r2["categories"]["absent_banque"]["nombre"] == 1


# ── 4. Amplitude sur Informix : ODBC ou extraction UNLOAD ────────────────────────────────────────────────────────
def test_amplitude_on_informix_through_odbc(tmp_path, monkeypatch):
    db = amplitude_db(tmp_path / "ifx.db")
    seen = []

    class Cur:
        def __init__(self, cx):
            self.cx, self.description = cx, None

        def execute(self, q, args=()):
            seen.append((q, list(args)))
            if q.startswith("SET ISOLATION"):
                return self
            assert ":" not in q.split("'")[0] and "IS NULL" not in q.upper().replace("RSO IS NULL", "")
            c = self.cx.execute(q, args)
            self.description = c.description
            self._c = c
            return self

        def fetchmany(self, n):
            return self._c.fetchmany(n)

    class Cx:
        def __init__(self):
            self.db = sqlite3.connect(db)
            self.db.create_function("TO_DATE", 2, lambda v, f: v)  # comme Informix : chaîne ISO → date

        def cursor(self):
            return Cur(self.db)

        def rollback(self):
            seen.append(("ROLLBACK", []))

        def close(self):
            self.db.close()
    fake = types.SimpleNamespace(connect=lambda cs, autocommit, timeout: (seen.append((cs, [])) or Cx()))
    monkeypatch.setitem(sys.modules, "pyodbc", fake)
    monkeypatch.setenv("AMPLITUDE_DB_USER", "lecture")
    monkeypatch.setenv("AMPLITUDE_DB_PASSWORD", "s3cret")
    reg = Registry(MemStore(), catalog=load_catalog(), bank_cfg={"connecteurs": {"amplitude": {
        "actif": True, "mode": "sql", "modes": {"sql": {"connexion": {
            "dialecte": "informix", "hote": "ifx.banque.local", "port": 9088, "serveur": "ol_amplitude", "base": "amplitude"}}}}}})
    assert reg.connectors["amplitude"].status() == "pret"
    cl = run(reg.call("amplitude", "client", {"nom": "diallo"}, ADMIN))
    assert cl[0]["nom"] == "DIALLO AWA"
    h = run(reg.call("amplitude", "historique", {"compte_id": "0011234", "depuis": "2026-11-01"}, ADMIN))
    assert h[0]["date"] == "2026-11-30" and h[0]["devise"] == "XOF" and h[0]["montant"] == 450000
    cs = next(q for q, _ in seen if q.startswith("DRIVER="))
    assert "SERVER=ol_amplitude" in cs and "PROTOCOL=onsoctcp" in cs and "UID=lecture" in cs
    assert ("ROLLBACK", []) in seen and any("TO_DATE(?, '%Y-%m-%d')" in q for q, _ in seen)


def test_unload_extraction_script_and_file_mode(tmp_path):
    cat = load_catalog()
    sh = script("amplitude", cat["amplitude"], "/echange/sovra", "amplitude", {"comptes": {"BKCOM.SDE": "SOLDE"}})
    assert "UNLOAD TO '$DOSSIER/amplitude_comptes_$J.unl.tmp' DELIMITER '|'" in sh and "SOLDE" in sh and " SDE," not in sh
    assert 'mv "$DOSSIER/amplitude_mouvements_$J.unl.tmp"' in sh
    with pytest.raises(ConnectorError):
        script("amplitude", cat["amplitude"], "/tmp/x; rm -rf /", "amplitude")
    d = tmp_path / "amp"
    d.mkdir()  # ce que produit UNLOAD : séparateur |, | final, sans en-tête
    (d / "amplitude_clients_20261201.unl").write_text("C001|DIALLO AWA|1|00100|2019-03-01|\n")
    (d / "amplitude_comptes_20261201.unl").write_text("0011234|C001|952|125000.00|251100|actif|2019-03-02|\n")
    (d / "amplitude_mouvements_20261201.unl").write_text(
        "E1|0011234|2026-11-30|VIR SALAIRE|450000.00|952|C|VIR|E1|\nE0|0011234|2026-10-02|ANCIEN|1.00|952|D|VIR|E0|\n")
    reg = Registry(MemStore(), catalog=cat, bank_cfg={"connecteurs": {"amplitude": {
        "actif": True, "mode": "fichiers", "modes": {"fichiers": {"connexion": {"type": "local", "chemin": str(d)}}}}}})
    assert run(reg.call("amplitude", "comptes", {"client_id": "C001"}, ADMIN))[0] == {
        "compte_id": "0011234", "client_id": "C001", "devise": "XOF", "solde": 125000.0, "produit": "251100",
        "statut": "actif", "date_ouverture": "2019-03-02"}
    h = run(reg.call("amplitude", "historique", {"compte_id": "0011234", "depuis": "2026-11-01"}, ADMIN))
    assert [x["operation_id"] for x in h] == ["E1"]


# ── 5. Exactitude : points de contrôle, et contrôle quotidien en service ─────────────────────────────────────────
def test_accuracy_controls_detect_wrong_mapping_and_regressions(tmp_path, monkeypatch):
    db = amplitude_db(tmp_path / "a.db")
    store = MemStore()
    run(store.init())
    reg = Registry(store, catalog=load_catalog(), bank_cfg={"connecteurs": {"amplitude": {
        "actif": True, "modes": {"sql": {"connexion": {"dialecte": "sqlite", "base": db}}}}}})
    mes = MiseEnService(store, reg)
    faux = [dict(CTL[0]), dict(CTL[1], attendu=99000), dict(CTL[2])]  # le progiciel affiche un autre solde
    run(mes.save_draft("amplitude", {"mode": "sql", "controles": faux}, ADMIN))
    rec = run(mes.recette("amplitude", ADMIN))
    assert rec["verdict"] == "echec"
    bad = next(x for x in rec["controles"] if x["resultat"] != "conforme")
    assert bad["obtenu"] == 125000 and bad["attendu"] == 99000  # les données remontent, mais sont fausses : bloqué
    with pytest.raises(ConnectorError, match="source"):
        run(mes.save_draft("amplitude", {"mode": "sql", "controles": [dict(CTL[0], source="")]}, ADMIN))
    with pytest.raises(ConnectorError, match="20 caractères"):
        run(mes.save_draft("amplitude", {"mode": "sql", "derogation_controles": {"motif": "pas le temps"}}, ADMIN))
    run(mes.save_draft("amplitude", {"mode": "sql", "controles": CTL}, ADMIN))
    rec = run(mes.recette("amplitude", ADMIN))
    a = run(mes.request("amplitude", rec["id"], "", ADMIN))
    run(mes.on_decision({**a, "status": "approuvee", "decided_by": "Conformité"}))
    notes = []
    from app import notifications

    async def notify(*a, **k):
        notes.append(a[0])
    monkeypatch.setattr(notifications, "notify", notify)
    assert run(mes.periodic_controls()) == 1 and not notes
    cx = sqlite3.connect(db)  # après une montée de version, la colonne n'a plus le même sens
    cx.execute("UPDATE BKCOM SET SDE = 0")
    cx.commit()
    cx.close()
    run(mes.periodic_controls())
    assert notes == ["connecteur.controle"]
    live = run(store.get_object("connecteur_config", "amplitude"))
    assert live["dernier_controle"]["conformes"] == 2 and live["dernier_controle"]["ecarts"][0]["obtenu"] == 0
