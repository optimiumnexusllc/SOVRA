"""NEXUS — reconnaissance d'un système réel : ce qui évite à chaque déploiement de repartir de zéro.

  • SQL : SOVRA lit le CATALOGUE de la base (ALL_TAB_COLUMNS, information_schema, sqlite_master), en lecture
    seule et limité aux tables attendues par les kits ; il identifie le progiciel (signature de tables),
    vérifie chaque table et colonne de chaque opération du kit et classe l'opération :
      prete         toutes les colonnes existent → requête du kit utilisable telle quelle ;
      ecarts        des colonnes manquent (version, personnalisation) → listées pour la DSI, opération exclue ;
      absente       la table n'existe pas ou n'est pas accessible au compte de lecture.
  • API et relevés : SOVRA APPREND la correspondance sur une réponse réelle (ou l'en-tête d'un relevé) par
    rapprochement des noms de champs (dictionnaire de synonymes des progiciels et opérateurs), avec un indice
    de confiance et un aperçu MASQUÉ de la valeur. Rien n'est appliqué : la proposition passe par la recette,
    puis par la mise en service à quatre yeux.
"""
import copy
import difflib
import re
from collections import defaultdict

from .core import ENTITIES, PLACEHOLDER, ConnectorError, merge, placeholders, relevant
from .sql import SqlDriver

IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_$#]{0,62}(\.[A-Za-z_][A-Za-z0-9_$#]{0,62})?$")

# ── SQL ──────────────────────────────────────────────────────────────────────────────────────────────────────
def expected_tables(cfg, mode="sql"):
    """{TABLE: {COLONNES}} attendues par les opérations d'un kit (et ses tables de signature)."""
    out = defaultdict(set)
    for op in ((cfg.get("modes") or {}).get(mode) or {}).get("operations", {}).values():
        for t, cols in (op.get("schema") or {}).items():
            out[t.upper()] |= {c.upper() for c in cols}
    for t in (cfg.get("kit") or {}).get("signature") or []:
        out[t.upper()]
    for t in out:
        if not IDENT.match(t):
            raise ConnectorError(f"nom de table invalide dans le kit : {t}")
    return out


def catalog_sql(dialect, tables):
    """Requête de lecture du catalogue, limitée aux tables utiles (noms validés, jamais fournis par un utilisateur)."""
    names = sorted({t.split(".")[-1] for t in tables})
    lst = ", ".join(f"'{n}'" for n in names)
    if dialect == "oracle":
        return f"SELECT OWNER AS s, TABLE_NAME AS t, COLUMN_NAME AS c FROM ALL_TAB_COLUMNS WHERE TABLE_NAME IN ({lst})"
    if dialect in ("postgresql", "mysql", "mssql"):
        return ("SELECT table_schema AS s, table_name AS t, column_name AS c FROM information_schema.columns "
                f"WHERE UPPER(table_name) IN ({lst})")
    if dialect == "informix":
        return ("SELECT t.owner AS s, t.tabname AS t, c.colname AS c FROM systables t, syscolumns c "
                f"WHERE c.tabid = t.tabid AND UPPER(t.tabname) IN ({lst})")
    if dialect == "sqlite":
        return None  # voir _sqlite_catalog
    raise ConnectorError(f"reconnaissance non prise en charge pour le dialecte {dialect}")


def _sqlite_catalog(drv, names):
    dbs = [r["name"] for r in drv._query("SELECT name FROM pragma_database_list", {}, 50)]
    rows = []
    for db in dbs:
        if not IDENT.match(db):
            continue
        rows += drv._query(f'SELECT \'{db}\' AS s, m.name AS t, p.name AS c FROM "{db}".sqlite_master m '
                           f"JOIN pragma_table_info(m.name, '{db}') p WHERE m.type IN ('table', 'view')", {}, 200000)
    return [r for r in rows if r["t"].upper() in names]


def read_catalog(conn, tables):
    """{ 'SCHEMA.TABLE' et 'TABLE' : {colonnes} } pour les tables attendues accessibles au compte de lecture."""
    drv = SqlDriver({"connexion": conn})
    d = conn.get("dialecte", "oracle")
    names = {t.split(".")[-1] for t in tables}
    rows = _sqlite_catalog(drv, names) if d == "sqlite" else drv._query(catalog_sql(d, tables), {}, 200000)
    found = defaultdict(set)
    for r in rows:
        r = {k.lower(): v for k, v in r.items()}
        s, t, c = str(r["s"] or "").strip().upper(), str(r["t"]).strip().upper(), str(r["c"]).strip().upper()
        found[t] |= {c}
        if s:
            found[f"{s}.{t}"] |= {c}
    return found


def assess(cfg, found, mode="sql"):
    """Classe chaque opération du kit d'après le catalogue réel."""
    ops = {}
    for oid, op in ((cfg.get("modes") or {}).get(mode) or {}).get("operations", {}).items():
        schema = {t.upper(): {c.upper() for c in cols} for t, cols in (op.get("schema") or {}).items()}
        if not schema:
            ops[oid] = {"etat": "non_verifiable", "fiabilite": op.get("fiabilite"),
                        "motif": "le kit ne décrit pas les tables de cette opération"}
            continue
        absentes = [t for t in schema if t not in found]
        manquantes = {t: sorted(cols - found[t]) for t, cols in schema.items() if t in found and cols - found[t]}
        etat = "absente" if absentes else "ecarts" if manquantes else "prete"
        # colonnes réelles de la table qui ressemblent à la colonne manquante (à confirmer par la DSI)
        sugg = {f"{t}.{c}": difflib.get_close_matches(c, sorted(found[t] - schema[t]), n=3, cutoff=0.5)
                for t, cs in manquantes.items() for c in cs}
        ops[oid] = {"etat": etat, "fiabilite": op.get("fiabilite"), "tables_absentes": absentes,
                    "colonnes_manquantes": manquantes, "capacite": op.get("capacite"),
                    "suggestions": {k: v for k, v in sugg.items() if v}}
    return ops


def identify(catalog, found):
    """Progiciels dont la signature de tables est présente (score = part des tables trouvées)."""
    out = []
    for pid, cfg in catalog.items():
        sig = [t.upper() for t in (cfg.get("kit") or {}).get("signature") or []]
        if sig:
            score = sum(t in found for t in sig) / len(sig)
            if score:
                out.append({"profil": pid, "nom": cfg.get("nom"), "score": round(score, 2)})
    return sorted(out, key=lambda x: -x["score"])


def recognize_sql(cid, cfg, catalog):
    mode = "sql"
    conn = ((cfg.get("modes") or {}).get(mode) or {}).get("connexion") or {}
    if miss := placeholders(relevant(conn), "connexion"):
        raise ConnectorError("connexion à compléter avant la reconnaissance : " + ", ".join(miss[:4]))
    tables = expected_tables(cfg, mode)
    for other in catalog.values():  # on cherche aussi les signatures des autres progiciels
        for t in (other.get("kit") or {}).get("signature") or []:
            if IDENT.match(t):
                tables[t.upper()]
    found = read_catalog(conn, tables)
    ops = assess(cfg, found, mode)
    pretes = [o for o, v in ops.items() if v["etat"] == "prete"]
    proposition = {"mode": mode, "operations_exclues": sorted(o for o, v in ops.items() if v["etat"] != "prete")}
    return {"connecteur": cid, "mode": mode, "progiciel_detecte": identify(catalog, found), "operations": ops,
            "pretes": pretes, "proposition": proposition,
            "conclusion": (f"{len(pretes)} opération(s) sur {len(ops)} utilisables telles quelles"
                           + ("" if len(pretes) == len(ops) else " ; les écarts listés sont à traiter avec la DSI ou l'éditeur"))}


# ── Apprentissage de correspondance (API, relevés) ────────────────────────────────────────────────────────────
SYNONYMES = {
    "client_id": ["customerid", "customerno", "customernumber", "cif", "cifid", "clientid", "partyid", "cli", "customer"],
    "nom": ["customername", "name", "fullname", "displayname", "shortname", "accountname", "nom", "raisonsociale",
            "titulaire", "accountholdername"],
    "compte_id": ["accountid", "accountnumber", "acctno", "accountno", "foracid", "ncp", "custacno", "compte", "numerocompte"],
    "solde": ["balance", "currentbalance", "workingbalance", "onlineactualbalance", "bookedbalance", "ledgerbalance",
              "solde", "clearedbalance", "amount"],
    "solde_disponible": ["availablebalance", "availablebal", "avlbal", "soldedisponible", "available"],
    "devise": ["currency", "currencyid", "ccy", "devise", "acctccy", "currencycode", "monnaie"],
    "date": ["bookingdate", "transactiondate", "valuedate", "timestamp", "date", "trndate", "trandate", "datetime",
             "dateheure", "dateoperation", "datetransaction", "createdat", "completiontime", "dateetheure",
             "transactiontime", "datevaleur", "datecomptable", "initiationtime"],
    "montant": ["amount", "transactionamount", "amountinacccy", "montant", "tranamt", "value", "amountlcy",
                "montanttransaction", "montantxof", "montantfcfa", "montanttotal", "amountxof"],
    "libelle": ["narrative", "description", "transactiondescription", "libelle", "particulars", "remarks", "narration"],
    "operation_id": ["transactionid", "transactionreference", "txnid", "id", "operationid", "reference", "trnrefno"],
    "reference": ["reference", "transactionid", "txnid", "externalid", "financialtransactionid", "ref", "idtransaction",
                  "referencetransaction", "receiptno", "transactionreference", "notransaction", "numerotransaction",
                  "ndetransaction", "transid", "txnref", "receipt", "referenceoperation", "idoperation"],
    "msisdn": ["msisdn", "phone", "mobile", "counterpartymobile", "partyid", "numero", "telephone", "phonenumber",
               "numerotelephone", "payermsisdn", "numeroclient", "numerodetelephone", "compteclient", "wallet",
               "numerowallet", "subscriber", "abonne"],
    "statut": ["status", "statut", "state", "transactionstatus", "etat", "resultdesc", "statuttransaction",
               "etattransaction", "result"],
    "sens": ["debitcreditindicator", "creditdebitindicator", "drcr", "drcrind", "dc", "sens", "direction", "parttrantype"],
    "frais": ["fee", "fees", "frais", "charge", "charges", "commission", "fraisxof", "fraistransaction"],
    "type": ["type", "transactiontype", "typeoperation", "customertype", "nature"],
    "contrepartie": ["counterpartyname", "counterparty", "beneficiaryname", "contrepartie", "payeename", "payername"],
    "produit": ["productid", "product", "productname", "accountclass", "categoryid", "produit", "schmcode"],
    "date_ouverture": ["openingdate", "opendate", "accountopeningdate", "dateouverture", "acopendate"],
    "agence": ["branch", "branchcode", "companycode", "solid", "agence", "localbranch"],
    "segment": ["sector", "sectorid", "segment", "customersegment", "target"],
    "pays": ["nationality", "country", "residence", "pays", "countrycode"],
    "reference_client": ["clientreference", "externalreference", "merchantreference", "referenceclient"],
    "canal": ["channel", "canal", "deliverychannel"],
}


def _norm(k):
    import unicodedata
    k = unicodedata.normalize("NFKD", str(k)).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]", "", k.lower())


def flatten(obj, prefix="", depth=0):
    out = {}
    if isinstance(obj, dict) and depth < 4:
        for k, v in obj.items():
            out.update(flatten(v, f"{prefix}.{k}" if prefix else str(k), depth + 1))
    elif isinstance(obj, list) and obj and depth < 4:
        out.update(flatten(obj[0], f"{prefix}.0", depth + 1))
    else:
        out[prefix] = obj
    return out


def mask(v):
    """Aperçu sans donnée personnelle : forme et longueur, chiffres et dates conservés en partie."""
    if v is None:
        return None
    s = str(v)
    if re.fullmatch(r"-?\d+([.,]\d+)?", s):
        return s if len(s) <= 8 else s[:2] + "…" + s[-2:]
    if re.match(r"^\d{4}-\d{2}-\d{2}", s):
        return s[:10]
    if len(s) <= 3:
        return s
    return s[0] + "•" * min(len(s) - 2, 8) + s[-1]


def learn(entity, sample_records):
    """Propose une correspondance pivot ← champ source à partir d'enregistrements réels."""
    if not sample_records:
        raise ConnectorError("aucun enregistrement d'exemple : vérifiez les paramètres d'essai")
    flat = flatten(sample_records[0])
    keys = {k: _norm(k.split(".")[-1]) for k in flat}
    props, used = {}, set()
    for field in ENTITIES[entity]:
        syn = [_norm(field)] + SYNONYMES.get(field, [])
        best = None
        for path, nk in keys.items():
            if path in used:
                continue
            if nk in syn:
                score = 0.95 - 0.001 * syn.index(nk)  # à égalité, le synonyme le plus spécifique l'emporte
            elif any(len(x) > 3 and (x in nk or nk in x) for x in syn):
                score = 0.6
            else:
                continue
            if field in ("montant", "solde", "frais", "solde_disponible") and \
                    not re.fullmatch(r"-?\d+([.,]\d+)?", str(flat[path] if flat[path] is not None else "").strip()):
                score -= 0.4  # un montant doit être numérique
            if best is None or score > best[1]:
                best = (path, score)
        if best and best[1] >= 0.5:
            used.add(best[0])
            props[field] = {"source": best[0], "confiance": round(best[1], 2), "apercu": mask(flat[best[0]])}
    # Colonnes crédit / débit séparées (ex. M-Pesa « Paid In » / « Withdrawn ») : montant = la première non vide
    cred = [k for k in flat if _norm(k) in ("paidin", "credit", "montantcredit", "entree", "entrees", "creditamount")]
    deb = [k for k in flat if _norm(k) in ("withdrawn", "debit", "montantdebit", "sortie", "sorties", "debitamount")]
    if cred and deb and "montant" in ENTITIES[entity]:
        props["montant"] = {"source": {"premier": [cred[0], deb[0]]}, "confiance": 0.9,
                            "apercu": mask(flat[cred[0]] or flat[deb[0]])}
        used |= {cred[0], deb[0]}
    non_utilises = sorted(k for k in flat if k not in used)[:40]
    corr = {f: p["source"] for f, p in props.items()}
    ordre = date_order([flatten(r) for r in sample_records], [p["source"] for f, p in props.items() if f.startswith("date")])
    if ordre:
        corr["_ordre_date"] = ordre
    return {"entite": entity, "proposition": props, "champs_source_non_utilises": non_utilises,
            "correspondance": corr, "ordre_date": ordre, "cle_trouvee": ENTITIES[entity][0] in props}


def date_order(rows, cols):
    """jma ou maj d'après les valeurs (un jour > 12 tranche) ; None si les dates sont déjà ISO ou indécidables."""
    first = second = False
    for r in rows:
        for c in cols:
            m = re.match(r"^(\d{1,2})[/.-](\d{1,2})[/.-]\d{4}", str(r.get(c) or "").strip())
            if m:
                first |= int(m.group(1)) > 12
                second |= int(m.group(2)) > 12
    return "jma" if first and not second else "maj" if second and not first else ("jma" if any(
        re.match(r"^\d{1,2}[/.-]", str(r.get(c) or "")) for r in rows for c in cols) else None)


async def learn_operation(connector, op_id, params, user=None, essai_externe=False):
    """Appelle l'opération (lecture) avec les paramètres d'essai et apprend sa correspondance sur la réponse BRUTE."""
    from .mise_en_service import guard_external
    await guard_external(connector, user or {}, essai_externe, "apprentissage")
    op = connector.ops.get(op_id)
    if not op:
        raise ConnectorError("opération inconnue")
    if connector.mode == "simulation":
        raise ConnectorError("l'apprentissage se fait sur le système réel (le connecteur est en simulation)")
    if miss := placeholders(relevant((connector.cfg.get("modes") or {}).get(connector.mode, {}).get("connexion") or {})):
        raise ConnectorError("connexion à compléter : " + ", ".join(miss[:4]))
    op2 = {k: v for k, v in op.items() if k != "correspondance"}
    from .core import check_params
    raw = await connector.resilience.run(lambda: connector.driver.fetch(op2, check_params(op, params)))
    res = learn(op["_entite"], raw[:200])
    res.update(connecteur=connector.cfg["id"], operation=op_id, lignes_lues=len(raw))
    return res


def apply_learning(cfg, mode, op_id, correspondance):
    """Configuration proposée (copie) avec la correspondance apprise ; refuse tout PLACEHOLDER restant dans l'opération."""
    out = copy.deepcopy(cfg)
    op = out["modes"][mode]["operations"][op_id]
    op["correspondance"] = merge({k: v for k, v in (op.get("correspondance") or {}).items()
                                  if not (isinstance(v, str) and PLACEHOLDER in v)}, correspondance)
    return out
