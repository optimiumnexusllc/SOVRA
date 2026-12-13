"""Mode « sql » : lecture directe d'une base (réplique de préférence) via SQLAlchemy.

Dialectes : oracle (python-oracledb, mode « thin », sans client Oracle), mssql, postgresql, mysql, sqlite,
informix (ODBC : pyodbc + pilote IBM Informix de la banque — voir README ; ou extraction UNLOAD en mode fichiers).
Sécurité : requêtes nommées uniquement (pas de SQL libre), SELECT/WITH seulement, variables liées,
transaction en lecture seule quand le dialecte le permet, plafond de lignes. Utilisez un compte en lecture seule.
"""
import asyncio
import re

from .core import ConnectorError, Driver, resolve_env

URL_SCHEMES = {"oracle": "oracle+oracledb", "mssql": "mssql+pymssql", "postgresql": "postgresql+psycopg",
               "mysql": "mysql+pymysql", "sqlite": "sqlite"}
DEFAULT_PORTS = {"oracle": 1521, "mssql": 1433, "postgresql": 5432, "mysql": 3306}
READ_ONLY = {"oracle": "SET TRANSACTION READ ONLY", "postgresql": "SET TRANSACTION READ ONLY",
             "mysql": "SET TRANSACTION READ ONLY"}
FORBIDDEN = re.compile(r"\b(insert|update|delete|merge|drop|create|alter|grant|revoke|truncate|execute|exec|call|"
                       r"begin|commit|rollback|lock|into|nextval|setval|"
                       r"pg_terminate_backend|pg_cancel_backend|pg_reload_conf|lo_import|lo_export|dblink\w*|"
                       r"dbms_\w+|utl_\w+|xp_\w+|sp_\w+|load_file|outfile|dumpfile)\b", re.I)


def build_url(c):
    from sqlalchemy.engine import URL
    d = c.get("dialecte", "oracle")
    if d not in URL_SCHEMES:
        raise ConnectorError(f"dialecte inconnu : {d} ({', '.join(URL_SCHEMES)})")
    if d == "sqlite":
        return f"sqlite:///{c['base']}"
    query = dict(c.get("options") or {})
    if d == "oracle" and c.get("service"):
        query["service_name"] = c["service"]
    return URL.create(URL_SCHEMES[d], username=resolve_env(c.get("utilisateur")),
                      password=resolve_env(c.get("mot_de_passe", "")) or None,
                      host=c.get("hote"), port=int(c.get("port") or DEFAULT_PORTS[d]),
                      database=c.get("base") if d != "oracle" else None, query=query)


DATE_SQL = {"oracle": "TO_DATE({}, 'YYYY-MM-DD')", "informix": "TO_DATE({}, '%Y-%m-%d')",
            "postgresql": "CAST({} AS DATE)", "mssql": "CAST({} AS DATE)",
            "mysql": "CAST({} AS DATE)", "sqlite": "DATE({})"}


def dialect_macros(sql, dialect):
    """Macros portables des kits : @DATE(:param) → conversion d'une date ISO selon le SGBD."""
    return re.sub(r"@DATE\((:[A-Za-z_]\w*)\)", lambda m: DATE_SQL.get(dialect, "{}").format(m.group(1)), sql)


def _outside_quotes(sql, fn):
    """Applique fn aux portions de la requête hors littéraux '...' (les deux-points d'un littéral restent intacts)."""
    parts = re.split(r"('(?:[^']|'')*')", sql)
    return "".join(p if i % 2 else fn(p) for i, p in enumerate(parts))


def informix_sql(sql, params):
    """Informix refuse souvent un paramètre non typé dans « ? IS NULL » : les filtres facultatifs deviennent des
    conditions fixes (1=1 / 1=0), puis les paramètres nommés passent au format ODBC « ? », dans l'ordre."""
    neutral = set()

    def repl(m):
        if params.get(m.group(1)) is None:
            neutral.add(m.group(1))
            return "1=1"
        return "1=0"

    def nulls(seg):
        return re.sub(r":([A-Za-z_]\w*)\s+IS\s+NULL", repl, seg, flags=re.I)
    sql = _outside_quotes(sql, nulls)
    order = []

    def qmark(seg):
        return re.sub(r"(?<!:):([A-Za-z_]\w*)", lambda m: order.append(m.group(1)) or "?", seg)
    sql = _outside_quotes(sql, qmark)
    # filtre neutralisé (1=1) : on lie une chaîne vide, typée, au lieu d'un NULL non typé
    return sql, ["" if params.get(k) is None and k in neutral else params.get(k) for k in order]


def informix_connect(c):
    try:
        import pyodbc
    except ImportError as e:
        raise ConnectorError("pilote ODBC absent : construisez l'image dérivée avec unixODBC et le pilote IBM Informix "
                             "(CSDK fourni par la banque), ou utilisez le mode fichiers (extraction UNLOAD)") from e
    if c.get("dsn"):
        cs = f"DSN={c['dsn']}"
    else:
        cs = ";".join(f"{k}={v}" for k, v in {
            "DRIVER": c.get("pilote_odbc", "{IBM INFORMIX ODBC DRIVER}"), "HOST": c.get("hote"),
            "SERVICE": c.get("port") or c.get("service"), "SERVER": c.get("serveur"), "DATABASE": c.get("base"),
            "PROTOCOL": c.get("protocole", "onsoctcp"), **(c.get("options") or {})}.items() if v not in (None, ""))
    cs += f";UID={resolve_env(c.get('utilisateur', ''))};PWD={resolve_env(c.get('mot_de_passe', ''))}"
    return pyodbc.connect(cs, autocommit=False, timeout=int(c.get("delai_connexion_s", 10)))


def guard(sql):
    s = sql.strip().rstrip(";")
    if ";" in s or not re.match(r"(?is)^\s*(select|with)\b", s) or FORBIDDEN.search(s):
        raise ConnectorError("requête refusée : seules les lectures SELECT/WITH sont autorisées")
    return s


class SqlDriver(Driver):
    _engine = None

    def engine(self):
        if self._engine is None:
            from sqlalchemy import create_engine
            pool = self.conn.get("pool") or {}
            kw = {} if self.conn.get("dialecte") == "sqlite" else {
                "pool_size": int(pool.get("taille", 3)), "max_overflow": int(pool.get("debordement", 2)),
                "pool_recycle": int(pool.get("recyclage_s", 1800)), "pool_pre_ping": True}
            self._engine = create_engine(build_url(self.conn), **kw)
        return self._engine

    def _query(self, sql, params, max_rows):
        dialect = self.conn.get("dialecte", "oracle")
        if dialect == "informix":
            q, args = informix_sql(sql, params)
            cx = informix_connect(self.conn)
            try:
                cur = cx.cursor()
                cur.execute("SET ISOLATION TO COMMITTED READ")
                cur.execute(q, args)
                cols = [d[0].lower() for d in cur.description]
                rows = cur.fetchmany(max_rows)
                cx.rollback()  # jamais de validation : lecture seule
            finally:
                cx.close()
            return [dict(zip(cols, r)) for r in rows]
        from sqlalchemy import text
        with self.engine().connect() as cx:
            if dialect in READ_ONLY:
                cx.exec_driver_sql(READ_ONLY[dialect])
            res = cx.execute(text(sql), params)
            cols = list(res.keys())
            rows = res.fetchmany(max_rows)
            cx.rollback()
        return [dict(zip(cols, r)) for r in rows]

    async def fetch(self, op, params):
        sql = guard(dialect_macros(op["requete"], self.conn.get("dialecte", "oracle")))
        binds = {k: params.get(k) for k in set(re.findall(r"(?<!:):([A-Za-z_]\w*)", sql))}
        return await asyncio.to_thread(self._query, sql, binds, int(op.get("max_lignes", 200)))

    async def ping(self):
        probe = self.conn.get("requete_test") or {"oracle": "SELECT 1 FROM dual",
                                                  "informix": "SELECT 1 FROM systables WHERE tabid = 1"}.get(
            self.conn.get("dialecte"), "SELECT 1")
        await asyncio.to_thread(self._query, guard(probe), {}, 1)
        return f"base {self.conn.get('dialecte')} joignable"
