"""LEDGER : gouvernance du SQL sur l'arbre syntaxique (lecture seule, tables autorisées par rôle, colonnes
sensibles, LIMIT imposé), catalogue décrit pour l'assistant, exécution réelle en démonstration, journalisation."""
import asyncio
import json

import pytest
from fastapi.testclient import TestClient

from app import auth, ledger
from app.main import app

DS = ["data-scientist"]
CONF = ["conformite"]


@pytest.mark.parametrize("sql,motif", [
    ("DELETE FROM iceberg.banque.clients", "seules les lectures"),
    ("SELECT 1; DROP TABLE iceberg.banque.clients", "une seule instruction"),
    ("INSERT INTO iceberg.banque.clients SELECT * FROM iceberg.banque.clients", "seules les lectures"),
    ("SELECT * FROM system.runtime.queries", "table non autorisée"),
    ("SELECT * FROM iceberg.banque.salaires", "table non autorisée"),
    ("SELECT nom FROM banque.clients", "donnée personnelle"),
    ('SELECT "NOM" FROM banque.clients', "donnée personnelle"),
    ("SELECT upper(k.nom) AS x FROM banque.clients k", "donnée personnelle"),
    ("SELECT s.x FROM (SELECT nom AS x FROM banque.clients) s", "donnée personnelle"),
    ("SELECT pays FROM banque.clients UNION SELECT nom FROM banque.clients", "donnée personnelle"),
    ("SELECT * FROM banque.clients", "SELECT \\*"),
    ("SELECT k.* FROM banque.clients k", "SELECT \\*"),
    ("SELEC pays FRM", "illisible|seules les lectures"),
])
def test_refused(sql, motif):
    with pytest.raises(ledger.LedgerError, match=motif):
        ledger.check(sql, DS)


def test_accepted_and_normalised():
    q, tables = ledger.check("select pays, count(*) from banque.clients group by pays", DS)
    assert "iceberg.banque.clients" in q and q.endswith("LIMIT 200") and tables == ["iceberg.banque.clients"]
    q, _ = ledger.check("SELECT client_id FROM iceberg.banque.clients LIMIT 100000", DS)
    assert q.endswith("LIMIT 200")  # plafond imposé
    q, _ = ledger.check("SELECT client_id FROM iceberg.banque.clients LIMIT 5", DS)
    assert q.endswith("LIMIT 5")
    q, _ = ledger.check("WITH t AS (SELECT client_id FROM banque.comptes) SELECT count(*) FROM t", DS)
    assert "iceberg.banque.comptes" in q
    ledger.check("SELECT * FROM banque.comptes", DS)  # table sans donnée personnelle : autorisé
    ledger.check("SELECT nom FROM banque.clients", CONF)  # rôle habilité aux données sensibles
    with pytest.raises(ledger.LedgerError, match="non autorisée pour votre profil"):
        ledger.check("SELECT pays FROM banque.clients", ["conseiller"])


def test_catalog_hides_sensitive_meaning_from_unauthorised_profiles():
    d = ledger.describe(DS)
    clients = next(t for t in d["tables"] if t["table"] == "iceberg.banque.clients")
    nom = next(c for c in clients["colonnes"] if c["nom"] == "nom")
    assert "non accessible" in nom["description"] and len(d["tables"]) == 3
    assert ledger.describe(["conseiller"])["tables"] == []


def test_demo_executes_real_sql():
    q, _ = ledger.check("SELECT k.segment, count(*) AS n, sum(c.solde) AS encours FROM banque.comptes c "
                        "JOIN banque.clients k ON c.client_id = k.client_id GROUP BY k.segment ORDER BY n DESC", DS)
    cols, rows, source = asyncio.run(ledger.execute(q, {"name": "t"}))
    assert cols == ["segment", "n", "encours"] and rows[0][0] == "grand public" and sum(r[1] for r in rows) > 240
    assert "fictive" in source


# ── Bout en bout : assistant « Analyste données » ───────────────────────────
@pytest.fixture(scope="module")
def c():
    with TestClient(app) as client:
        yield client


def as_user(u):
    async def f():
        return u
    app.dependency_overrides[auth.current_user] = f


@pytest.fixture(autouse=True)
def reset():
    yield
    app.dependency_overrides.clear()


def test_data_assistant_describes_then_queries_and_is_verified(c):
    as_user({"sub": "ds1", "name": "Data scientist", "roles": DS})
    with c.stream("POST", "/api/chat", json={"assistant": "data", "messages": [
            {"role": "user", "content": "Quel est l'encours total des comptes par segment de clientèle ?"}]}) as s:
        evs = [json.loads(x[5:]) for x in s.iter_lines() if x.startswith("data:")]
    calls = [e["name"] for e in evs if e["type"] == "tool_call"]
    assert calls == ["decrire_donnees", "requete_sql"]
    res = [e for e in evs if e["type"] == "tool_result"][1]
    assert res["data"]["tables"] == ["iceberg.banque.clients", "iceberg.banque.comptes"] and res["data"]["lignes"]
    text = "".join(e["text"] for e in evs if e["type"] == "token")
    assert "```sql" in text and "grand public" in text
    assert next(e for e in evs if e["type"] == "verification")["statut"] == "verifie"  # chiffres issus du résultat
    as_user({"sub": "a", "name": "Admin", "roles": ["sovra-admin"]})
    j = c.get("/api/audit/journal?type=ledger.requete").json()["entrees"]
    assert j and j[0]["contenu"]["tables"] == ["iceberg.banque.clients", "iceberg.banque.comptes"]


def test_refusals_are_journaled(c):
    from app import tools
    as_user({"sub": "a", "name": "Admin", "roles": ["sovra-admin"]})
    r = c.portal.call(tools.execute, "requete_sql", {"sql": "SELECT nom FROM banque.clients"},
                      {"user": {"name": "DS", "roles": DS}})
    assert "donnée personnelle" in r["erreur"]
    assert c.get("/api/audit/journal?type=ledger.refus").json()["entrees"][0]["contenu"]["motif"].startswith("colonne nom")
