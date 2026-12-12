"""SOVRA Core · LEDGER — accès gouverné aux données du lakehouse (Trino) pour les assistants.

Gouvernance (sur l'arbre syntaxique de la requête, pas sur des expressions régulières) :
  • une seule instruction, de LECTURE uniquement (SELECT / WITH / UNION) — aucune écriture, nulle part dans l'arbre ;
  • tables autorisées seulement (catalogue de données, par rôle) ; toute autre table est refusée ;
  • colonnes sensibles (données personnelles) réservées aux rôles habilités ; « SELECT * » refusé sur une table
    qui en contient ;
  • nombre de lignes plafonné (LIMIT imposé), durée bornée côté Trino ;
  • chaque requête — acceptée ou refusée — est journalisée (empreinte, tables, lignes, motif).
Le catalogue (donnees.yaml) décrit aussi les tables et colonnes : l'assistant le consulte avant d'écrire du SQL.
En démonstration, les requêtes s'exécutent réellement sur une base SQLite fictive (traduction Trino → SQLite).
"""
import random
import sqlite3
from datetime import date, timedelta
from pathlib import Path

import httpx
import sqlglot
import yaml
from sqlglot import exp

from . import audit, settings

DEFAULT_CATALOG = Path(__file__).parent / "evals" / "donnees.yaml"
BANK_CATALOG = Path("/config/donnees.yaml")


class LedgerError(Exception):
    pass


def load_catalog():
    p = BANK_CATALOG if BANK_CATALOG.exists() else DEFAULT_CATALOG
    c = yaml.safe_load(p.read_text()) or {}
    c.setdefault("catalogue_par_defaut", "iceberg")
    c.setdefault("limite_lignes", 200)
    c.setdefault("delai_max_s", 60)
    c.setdefault("roles_donnees_sensibles", ["conformite"])
    c["_source"] = str(p)
    return c


CATALOG = None


def catalog():
    global CATALOG
    if CATALOG is None:
        CATALOG = load_catalog()
    return CATALOG


def _full(t: exp.Table, default_catalog):
    parts = [p for p in (t.catalog, t.db, t.name) if p]
    if len(parts) == 2:
        parts = [default_catalog] + parts
    return ".".join(p.lower() for p in parts)


def _allowed(roles, spec):
    r = set(roles or [])
    return "sovra-admin" in r or bool(r & set(spec.get("roles") or []))


def describe(roles):
    """Tables et colonnes que ce profil peut interroger, avec leur signification (pour l'assistant)."""
    c = catalog()
    sens_ok = bool(set(roles or []) & set(c["roles_donnees_sensibles"])) or "sovra-admin" in (roles or [])
    out = []
    for t in c.get("tables", []):
        if not _allowed(roles, t):
            continue
        cols = []
        for name, col in (t.get("colonnes") or {}).items():
            col = col or {}
            if col.get("sensible") and not sens_ok:
                cols.append({"nom": name, "description": "donnée personnelle — non accessible à votre profil"})
            else:
                cols.append({"nom": name, "type": col.get("type"), "description": col.get("description", "")})
        out.append({"table": t["nom"], "description": t.get("description", ""), "colonnes": cols})
    return {"_outil": "decrire_donnees", "tables": out, "limite_lignes": c["limite_lignes"],
            "consigne": "N'utilise QUE ces tables et colonnes, avec leur nom complet (catalogue.schéma.table)."}


def check(sql, roles):
    """Contrôle et normalise une requête. → (sql Trino normalisé, [tables]) ; LedgerError sinon."""
    c = catalog()
    try:
        stmts = [s for s in sqlglot.parse(sql, read="trino") if s is not None]
    except sqlglot.errors.ParseError as e:
        raise LedgerError(f"requête illisible : {str(e).splitlines()[0][:160]}")
    if len(stmts) != 1:
        raise LedgerError("une seule instruction par requête")
    tree = stmts[0]
    if not isinstance(tree, exp.Query):
        raise LedgerError("seules les lectures (SELECT, WITH, UNION) sont autorisées")
    for node in tree.walk():
        if isinstance(node, (exp.Insert, exp.Update, exp.Delete, exp.Create, exp.Drop, exp.Alter, exp.Merge,
                             exp.Command, exp.TruncateTable, exp.Grant)):
            raise LedgerError(f"instruction interdite : {type(node).__name__.upper()}")
    ctes = {cte.alias_or_name.lower() for cte in tree.find_all(exp.CTE)}
    specs = {t["nom"].lower(): t for t in c.get("tables", [])}
    used, alias = {}, {}
    for t in tree.find_all(exp.Table):
        if not t.db and t.name.lower() in ctes:
            continue
        full = _full(t, c["catalogue_par_defaut"])
        spec = specs.get(full)
        if not spec:
            raise LedgerError(f"table non autorisée ou inconnue : {full} (voir decrire_donnees)")
        if not _allowed(roles, spec):
            raise LedgerError(f"table {full} non autorisée pour votre profil")
        used[full] = spec
        alias[(t.alias_or_name or t.name).lower()] = full
        cat, db, name = full.split(".")
        t.set("catalog", exp.to_identifier(cat))  # nom complet imposé : pas de dépendance au catalogue de session
        t.set("db", exp.to_identifier(db))
    sens_ok = "sovra-admin" in (roles or []) or bool(set(roles or []) & set(c["roles_donnees_sensibles"]))
    if not sens_ok:
        sensibles = {(full, n.lower()) for full, s in used.items() for n, col in (s.get("colonnes") or {}).items()
                     if (col or {}).get("sensible")}
        for col in tree.find_all(exp.Column):
            name, q = col.name.lower(), (col.table or "").lower()
            owners = [alias[q]] if q in alias else [f for f in used if any(n == name for (ff, n) in sensibles if ff == f)]
            if any((o, name) in sensibles for o in owners):
                raise LedgerError(f"colonne {name} : donnée personnelle, non accessible à votre profil")
        for star in tree.find_all(exp.Star):
            if isinstance(star.parent, exp.Count):
                continue
            q = (star.parent.table or "").lower() if isinstance(star.parent, exp.Column) else ""
            scope = [alias[q]] if q in alias else list(used)
            if any(ff in scope for (ff, _) in sensibles):
                raise LedgerError("« SELECT * » refusé sur une table contenant des données personnelles : "
                                  "listez les colonnes utiles")
    lim = int(c["limite_lignes"])
    cur = tree.args.get("limit")
    try:
        n = int(cur.expression.this) if cur is not None else None
    except (AttributeError, TypeError, ValueError):
        n = None
    if n is None or n > lim:
        tree = tree.limit(lim)
    return tree.sql(dialect="trino"), sorted(used)


# ── Exécution ────────────────────────────────────────────────────────────────
_DEMO_DB = None


def demo_db():
    """Base SQLite fictive, déterministe : clients, comptes, opérations (aucune donnée réelle)."""
    global _DEMO_DB
    if _DEMO_DB is not None:
        return _DEMO_DB
    r = random.Random(42)
    db = sqlite3.connect(":memory:", check_same_thread=False)
    db.executescript("""
      CREATE TABLE banque_clients (client_id TEXT, nom TEXT, segment TEXT, pays TEXT, agence TEXT, date_entree TEXT,
                                   niveau_risque TEXT);
      CREATE TABLE banque_comptes (compte_id TEXT, client_id TEXT, produit TEXT, devise TEXT, solde REAL,
                                   date_ouverture TEXT);
      CREATE TABLE banque_operations (operation_id TEXT, compte_id TEXT, date TEXT, montant REAL, devise TEXT,
                                      sens TEXT, canal TEXT, contrepartie TEXT);""")
    prenoms = ["Awa", "Kouassi", "Mamadou", "Fatou", "Jean", "Aïcha", "Moussa", "Mariam", "Ibrahim", "Grace"]
    noms = ["Diallo", "Yao", "Traoré", "Ndiaye", "Mbarga", "Ouédraogo", "Coulibaly", "Sow", "Keïta", "Kone"]
    pays = ["CI"] * 5 + ["SN"] * 3 + ["CM"] * 2 + ["BF", "ML", "TG"]
    clients, comptes, ops = [], [], []
    for i in range(240):
        cid = f"CL{100000 + i}"
        clients.append((cid, f"{r.choice(prenoms)} {r.choice(noms)}", r.choice(["grand public"] * 4 + ["premium", "PME", "PME"]),
                        r.choice(pays), r.choice(["Plateau", "Cocody", "Dakar-Centre", "Douala-Akwa", "Yopougon"]),
                        str(date(2012, 1, 1) + timedelta(days=r.randint(0, 4800))),
                        r.choice(["faible"] * 6 + ["moyen"] * 3 + ["élevé"])))
        for _ in range(r.choice([1, 1, 2, 3])):
            kid = f"{len(comptes) + 1:011d}"
            comptes.append((kid, cid, r.choice(["compte courant", "compte courant", "épargne", "compte pro"]), "XOF",
                            round(r.lognormvariate(13, 1.2) * (1 if r.random() > 0.05 else -0.01), 0),
                            str(date(2014, 1, 1) + timedelta(days=r.randint(0, 4000)))))
    today = date(2026, 11, 28)
    for k in range(4000):
        kid = r.choice(comptes)[0]
        ops.append((f"OP{k:06d}", kid, str(today - timedelta(days=r.randint(0, 120))),
                    round(r.lognormvariate(10.5, 1.3), 0), "XOF", r.choice(["debit", "credit"]),
                    r.choice(["agence", "mobile", "web", "dab", "mobile money"]), f"{r.choice(prenoms)} {r.choice(noms)}"))
    db.executemany("INSERT INTO banque_clients VALUES (?,?,?,?,?,?,?)", clients)
    db.executemany("INSERT INTO banque_comptes VALUES (?,?,?,?,?,?)", comptes)
    db.executemany("INSERT INTO banque_operations VALUES (?,?,?,?,?,?,?,?)", ops)
    _DEMO_DB = db
    return db


def _to_sqlite(sql_trino):
    tree = sqlglot.parse_one(sql_trino, read="trino")
    for t in tree.find_all(exp.Table):
        if t.db:  # iceberg.banque.clients → banque_clients
            t.set("this", exp.to_identifier(f"{t.db}_{t.name}"))
            t.set("db", None)
            t.set("catalog", None)
    return tree.sql(dialect="sqlite")


async def execute(sql_trino, user):
    c = catalog()
    if settings.DEMO:
        cur = demo_db().execute(_to_sqlite(sql_trino))
        return [d[0] for d in cur.description], [list(x) for x in cur.fetchall()], "base fictive de démonstration (SQLite)"
    headers = {"X-Trino-User": "sovra-core", "X-Trino-Source": "sovra-ledger",
               "X-Trino-Client-Info": f"utilisateur={user.get('name') or user.get('sub')}",
               "X-Trino-Session": f"query_max_execution_time={int(c['delai_max_s'])}s"}
    cols, rows = [], []
    async with httpx.AsyncClient(timeout=c["delai_max_s"] + 10, headers=headers) as h:
        r = await h.post(settings.TRINO_URL + "/v1/statement", content=sql_trino.encode())
        r.raise_for_status()
        d = r.json()
        while True:
            cols = cols or [x["name"] for x in d.get("columns", [])]
            rows += d.get("data", [])
            if d.get("error"):
                raise LedgerError(d["error"].get("message", "erreur Trino")[:300])
            if not d.get("nextUri") or len(rows) >= int(c["limite_lignes"]):
                break
            d = (await h.get(d["nextUri"])).json()
    return cols, rows[: int(c["limite_lignes"])], "lakehouse (Trino)"


async def run(sql, user):
    """Contrôle, exécute, journalise. Ne lève jamais : renvoie le résultat ou l'erreur au format outil."""
    try:
        q, tables = check(sql, user.get("roles"))
    except LedgerError as e:
        await audit.record("ledger.refus", user.get("name"), None, motif=str(e)[:200], empreinte_sql=audit.fp(sql))
        return {"_outil": "requete_sql", "sql": sql, "erreur": f"requête refusée : {e}"}
    try:
        cols, rows, source = await execute(q, user)
    except Exception as e:
        return {"_outil": "requete_sql", "sql": q, "erreur": f"LEDGER : {str(e)[:200]}"}
    await audit.record("ledger.requete", user.get("name"), None, tables=tables, lignes=len(rows), empreinte_sql=audit.fp(q))
    return {"_outil": "requete_sql", "sql": q, "tables": tables, "colonnes": cols, "lignes": rows, "source": source,
            "tronque": len(rows) >= int(catalog()["limite_lignes"])}
