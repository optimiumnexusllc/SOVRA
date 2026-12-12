"""AUGUR × LEDGER (Trino) — chargement d'un jeu d'apprentissage par requête SQL.

Aucun serveur Trino ne peut s'exécuter dans l'environnement de construction (paquet Maven indisponible).
On vérifie donc :
  1. le vrai client « trino » contre un serveur reproduisant le protocole HTTP de Trino (soumission POST
     /v1/statement, pages de résultats via nextUri, colonnes typées) : la chaîne complète requête → modèle ;
  2. la syntaxe des requêtes types en dialecte Trino (sqlglot) et leur conformité au contrat de données.
"""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from app.augur import features, synth, train

REQ = Path(__file__).resolve().parents[3] / "deploy/augur/requetes"


def coltype(name, rows):
    if name == "date_observation":
        return "date"
    v = next((r[name] for r in rows if r[name] is not None), 0)
    return "boolean" if isinstance(v, bool) else "bigint" if isinstance(v, int) else "double" if isinstance(v, float) else "varchar"


def signature(name, t):
    """Description de colonne telle que Trino la renvoie (varchar non borné : longueur 2147483647)."""
    args = [{"kind": "LONG", "value": 2147483647}] if t == "varchar" else []
    return {"name": name, "type": t, "typeSignature": {"rawType": t, "arguments": args}}


class FakeTrino:
    """Protocole client de Trino (v1/statement) : file d'attente, puis résultats paginés."""

    def __init__(self, rows, page=1500):
        self.rows, self.page, self.queries = rows, page, []

    def serve(self):
        app = self

        class H(BaseHTTPRequestHandler):
            def _json(self, obj):
                data = json.dumps(obj).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):
                sql = self.rfile.read(int(self.headers["Content-Length"])).decode()
                app.queries.append({"sql": sql, "user": self.headers.get("X-Trino-User"),
                                    "catalog": self.headers.get("X-Trino-Catalog")})
                self._json({"id": "q1", "infoUri": f"{base}/ui/q1", "nextUri": f"{base}/v1/statement/q1/0",
                            "stats": {"state": "QUEUED"}})

            def do_GET(self):
                k = int(self.path.rsplit("/", 1)[1])
                names = list(app.rows[0])
                cols = [signature(n, coltype(n, app.rows)) for n in names]
                chunk = app.rows[k * app.page:(k + 1) * app.page]
                more = (k + 1) * app.page < len(app.rows)
                out = {"id": "q1", "infoUri": f"{base}/ui/q1", "columns": cols,
                       "data": [[r[n] for n in names] for r in chunk],
                       "stats": {"state": "RUNNING" if more else "FINISHED"}}
                if more:
                    out["nextUri"] = f"{base}/v1/statement/q1/{k + 1}"
                self._json(out)

            def log_message(self, *a):
                pass

        srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        base = f"http://127.0.0.1:{srv.server_port}"
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        return srv


@pytest.fixture
def credit_rows():
    rows, y, g = synth.credit(n=6000, seed=8)
    dates = train.synthetic_dates(len(rows), seed=4)
    return [{**r, "cible": t, "groupe_sensible": grp, "date_observation": d} for r, t, grp, d in zip(rows, y, g, dates)]


def test_training_from_trino_query_file(credit_rows, tmp_path, monkeypatch):
    fake = FakeTrino(credit_rows)
    srv = fake.serve()
    monkeypatch.setenv("TRINO_HOST", "127.0.0.1")
    monkeypatch.setenv("TRINO_PORT", str(srv.server_port))
    sql_file = REQ / "credit_defaut_12m.sql"
    spec = train.main(["credit", "--donnees", f"sql:@{sql_file}", "--sortie", str(tmp_path)])
    srv.shutdown()
    # la requête type est transmise telle quelle, au nom du compte « augur », catalogue iceberg
    assert fake.queries == [{"sql": sql_file.read_text(), "user": "augur", "catalog": "iceberg"}]
    # 4 pages de résultats lues ; types convertis par le client (dates, entiers, textes, valeurs nulles)
    t = spec["entrainement"]
    assert t["lignes"] == 6000 and not t["synthetique"] and t["donnees"].startswith("sql : @")
    assert t["validation"].startswith("hors période")
    assert t["periodes"]["test"][1] == max(r["date_observation"] for r in credit_rows)        # dates converties
    assert t["periodes"]["apprentissage"][1] <= t["periodes"]["test"][0]                    # aucun recouvrement
    assert spec["equite"]["ratio_impact"] > 0.8 and (tmp_path / "modele.json").exists()


def test_query_returning_no_rows_is_refused():
    with pytest.raises(train.DataError, match="aucune ligne"):
        train.split_columns([])


@pytest.mark.parametrize("fichier,kind", [("credit_defaut_12m.sql", "credit"), ("fraude_confirmee.sql", "fraude")])
def test_query_templates_are_valid_trino_and_match_data_contract(fichier, kind):
    import sqlglot
    tree = sqlglot.parse_one((REQ / fichier).read_text(), read="trino", error_level=sqlglot.ErrorLevel.RAISE)
    cols = [s.alias_or_name for s in tree.selects]
    assert set(features.ENTREES[kind]) <= set(cols), set(features.ENTREES[kind]) - set(cols)
    assert {"cible", "date_observation"} <= set(cols)
    extra = set(cols) - set(features.ENTREES[kind]) - {"cible", "date_observation", "groupe_sensible"}
    assert not extra, f"colonnes inattendues : {extra}"
    # la requête ne retient que des observations dont l'issue est connue (fenêtre de maturité)
    assert "current_date - INTERVAL" in (REQ / fichier).read_text()
