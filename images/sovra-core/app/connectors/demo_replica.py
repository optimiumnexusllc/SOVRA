"""Réplique de DÉMONSTRATION au format FLEXCUBE (SQLite, données fictives) : permet de montrer en démonstration
la chaîne complète reconnaissance → recette → mise en service à quatre yeux → lecture réelle en SQL.
Jamais utilisée hors du mode démonstration."""
import os
import random
import sqlite3
from datetime import date, timedelta
from pathlib import Path

NOMS = ["AWA DIALLO", "KOUASSI YAO", "MAMADOU TRAORE", "FATOU NDIAYE", "SARL SAHEL NEGOCE", "SA IVOIRE AGRO"]


def build(path):
    path = Path(path)
    if path.exists():
        return str(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    r = random.Random(42)
    # construite à part puis publiée d'un coup : plusieurs processus (uvicorn --workers) démarrent en même temps ;
    # contenu déterministe (graine fixe), donc le dernier remplacement donne la même base
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.unlink(missing_ok=True)
    cx = sqlite3.connect(tmp)
    cx.executescript("""
    CREATE TABLE STTM_CUSTOMER (CUSTOMER_NO TEXT PRIMARY KEY, CUSTOMER_NAME1 TEXT, CUSTOMER_TYPE TEXT,
      CUSTOMER_CATEGORY TEXT, LOCAL_BRANCH TEXT, COUNTRY TEXT, CIF_CREATION_DATE TEXT, RECORD_STAT TEXT);
    CREATE TABLE STTM_CUST_ACCOUNT (BRANCH_CODE TEXT, CUST_AC_NO TEXT PRIMARY KEY, CUST_NO TEXT, CCY TEXT,
      ACY_CURR_BALANCE NUMERIC, ACY_AVL_BAL NUMERIC, ACCOUNT_CLASS TEXT, RECORD_STAT TEXT, AC_OPEN_DATE TEXT);
    CREATE TABLE ACTB_HISTORY (TRN_REF_NO TEXT, AC_NO TEXT, AC_BRANCH TEXT, TRN_DT TEXT, VALUE_DT TEXT, TRN_CODE TEXT,
      LCY_AMOUNT NUMERIC, FCY_AMOUNT NUMERIC, AC_CCY TEXT, DRCR_IND TEXT, AC_ENTRY_SR_NO INTEGER);
    CREATE TABLE ACTB_DAILY_LOG AS SELECT * FROM ACTB_HISTORY WHERE 0;
    CREATE VIEW ACVW_ALL_AC_ENTRIES AS SELECT * FROM ACTB_HISTORY UNION ALL SELECT * FROM ACTB_DAILY_LOG;
    """)
    today = date.today()
    n = 0
    for i, nom in enumerate(NOMS):
        cif = f"00{i + 1:04d}"
        cx.execute("INSERT INTO STTM_CUSTOMER VALUES (?,?,?,?,?,?,?,?)",
                   (cif, nom, "C" if nom.startswith(("SARL", "SA ")) else "I", "RETAIL", "001", "SN",
                    str(today - timedelta(days=400 + 90 * i)), "O"))
        ac = f"0010{i + 1:06d}01"
        cx.execute("INSERT INTO STTM_CUST_ACCOUNT VALUES (?,?,?,?,?,?,?,?,?)",
                   ("001", ac, cif, "XOF", r.randint(50, 9000) * 1000, r.randint(40, 8000) * 1000, "CURACC", "O",
                    str(today - timedelta(days=380 + 90 * i))))
        for k in range(12):
            n += 1
            amt = r.randint(5, 600) * 500
            table = "ACTB_DAILY_LOG" if k == 0 else "ACTB_HISTORY"
            cx.execute(f"INSERT INTO {table} VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                       (f"001FT{today:%y}{n:06d}", ac, "001", str(today - timedelta(days=k * 3)),
                        str(today - timedelta(days=k * 3)), r.choice(["VIR", "RET", "CHQ", "MOMO", "FRAIS"]),
                        amt, 0, "XOF", r.choice(["D", "C"]), n))
    cx.commit()
    cx.close()
    os.replace(tmp, path)
    return str(path)
