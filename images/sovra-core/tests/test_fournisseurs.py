"""Fournisseurs dépendants et significatifs : classement, seuils (abaisser seulement), échéance fixée par la banque."""
import asyncio
from datetime import date

import pytest

from app.fournisseurs import (REGLES, Fournisseurs, analyser, en_csv, echeance_declaration, generer_factures_demo,
                              generer_fiches_demo, valider_parametres, _montant, _pct_haut)

P = valider_parametres({})
AUJ = date(2027, 3, 1)


def fa(code, montant, d="2026-06-15", **kw):
    return {"fournisseur": code, "date": d, "montant": montant, **kw}


def regles(r):
    return {a["regle"] for a in r["anomalies"]}


def par_code(r):
    return {v["code"]: v for v in r["fournisseurs"]}


def test_parametres_plus_stricts_seulement():
    assert P["seuil_dependance_pct"] == 10 and P["echeance"] is None
    assert valider_parametres({"seuil_significatif_pct": 5})["seuil_significatif_pct"] == 5
    for mauvais in ({"seuil_dependance_pct": 15}, {"seuil_significatif_pct": 0}, {"seuil_dependance_pct": True},
                    {"echeance": "02-30"}, {"echeance": "2027-03-31"}, {"devise": "fcfa"}, {"inconnu": 1},
                    {"imminence_jours": 2}):
        with pytest.raises(ValueError):
            valider_parametres(mauvais)
    p = valider_parametres({"echeance": "03-31"})
    assert echeance_declaration(p, 2026) == date(2027, 3, 31)
    assert set(REGLES) >= {"declaration_en_retard", "lien_dirigeant", "donnee_manquante"}


def test_montants_ambigus_rejetes_et_arrondi_vers_le_haut():
    assert _montant("1 250 000,50") == 1250000.5 and _montant(12) == 12.0 and _montant("12.5") == 12.5
    for x in ("1.250.000", "1,250,000", "abc", "", None, True, float("nan")):
        assert _montant(x) is None
    assert _pct_haut(0.10001) == 10.1 and _pct_haut(0.1) == 10.0


def test_classement_dependant_significatif():
    factures = [fa("A", 600), fa("B", 300), fa("C", 100), fa("D", 50, d="2025-12-31")]   # D hors exercice
    fiches = [{"code": "A", "chiffre_affaires": 10_000}, {"code": "B", "chiffre_affaires": 2_000},
              {"code": "C", "chiffre_affaires": 1_000, "prestataire_critique": "oui"}]
    r = analyser(factures, fiches, P, AUJ, 2026)
    v = par_code(r)
    assert r["total_achats"] == 1000 and "D" not in v
    assert v["A"]["significatif"] and not v["A"]["dependant"] and v["A"]["part_achats_pct"] == 60
    assert v["B"]["dependant"] and v["B"]["part_ca_pct"] == 15 and v["B"]["significatif"]
    # exactement 10 % des achats : pas au-delà du seuil, mais prestataire critique ; 10 % de son CA : non dépendant
    assert v["C"]["part_achats_pct"] == 10 and v["C"]["significatif"] and not v["C"]["dependant"]
    assert len(r["a_declarer"]) == 3
    # seuil abaissé par la banque : C devient dépendant
    r2 = analyser(factures, fiches, valider_parametres({"seuil_dependance_pct": 9}), AUJ, 2026)
    assert par_code(r2)["C"]["dependant"]


def test_lien_dirigeant_et_fiches_incompletes():
    factures = [fa("A", 800), fa("X", 150), fa("N", 50)]
    fiches = [{"code": "A", "chiffre_affaires": 5_000, "lien_code": "ADM-01", "lien_nature": "actionnaire"},
              {"code": "N"}, {"code": "Z", "qualifie_commission_bancaire": "oui"}]
    r = analyser(factures, fiches, P, AUJ, 2026)
    assert {"lien_dirigeant", "fiche_absente", "chiffre_affaires_inconnu"} <= regles(r)
    lien = next(a for a in r["anomalies"] if a["regle"] == "lien_dirigeant")
    assert "ADM-01" in lien["explication"]
    assert par_code(r)["Z"]["a_declarer"] and par_code(r)["Z"]["achats"] == 0


def test_lignes_illisibles_et_autre_monnaie():
    r = analyser([fa("A", "1.000.000"), fa("B", 10, devise="EUR"), fa("", 5), fa("C", 10, d="15/06/2026"), fa("D", 10)],
                 [{"code": "D", "chiffre_affaires": "0"}], P, AUJ, 2026)
    a = next(x for x in r["anomalies"] if x["regle"] == "ligne_illisible")
    assert a["explication"].startswith("5 ")
    assert list(par_code(r)) == ["D"]


def test_echeance_retard_imminence_remise():
    p = valider_parametres({"echeance": "03-31"})
    f = [fa("A", 10)]
    assert "echeance_a_parametrer" in regles(analyser(f, [], P, AUJ, 2026))
    assert "declaration_imminente" in regles(analyser(f, [], p, date(2027, 3, 15), 2026))
    r = analyser(f, [], p, date(2027, 4, 2), 2026)
    assert "declaration_en_retard" in regles(r) and r["declaration"]["etat"] == "en_retard"
    r = analyser(f, [], p, date(2027, 4, 2), 2026, remise={"le": "2027-03-30", "reference": "CB-1"})
    assert not regles(r) & {"declaration_en_retard", "declaration_imminente"} and r["declaration"]["etat"] == "remise"
    # exercice en cours : ni imminence ni paramétrage réclamé
    assert not regles(analyser(f, [], P, AUJ, 2027)) & {"echeance_a_parametrer"}


def test_cemac_non_applicable_et_csv_neutralise():
    assert analyser([fa("A", 1)], [], P, AUJ, 2026, zone="cemac")["applicable"] is False
    r = analyser([fa("=CMD", 900), fa("B", 100)], [{"code": "=CMD", "libelle": "+x"}], P, AUJ, 2026)
    csv = en_csv(r)
    assert csv.startswith("\ufeff") and "'=CMD" in csv and "'+x" in csv and ";90,0;" in csv


def test_demo():
    r = analyser(generer_factures_demo(AUJ), generer_fiches_demo(AUJ), P, AUJ, 2026)
    v = par_code(r)
    assert v["F-SECU-03"]["dependant"] and v["F-INFRA-01"]["significatif"] and v["F-SAUVEGARDE-09"]["a_declarer"]
    assert "lien_dirigeant" in regles(r) and "echeance_a_parametrer" in regles(r)
    assert generer_factures_demo(AUJ, "cemac") == [] and generer_fiches_demo(AUJ, "cemac") == []


class _C:
    def __init__(self, cap, plafond=1000):
        self.cfg, self.ops = {"actif": True}, {"o": {"capacite": cap, "max_lignes": plafond}}


def test_executer_source_partielle_ou_absente():
    class Reg:
        connectors = {"f": _C("achats.factures")}

        async def call_meta(self, cid, op, params, user):
            assert params == {"exercice": "2026"}
            return [fa("A", 10)], {}
    res = asyncio.run(Fournisseurs({}).executer(Reg(), auj=AUJ))
    assert res["exercice"] == 2026
    assert any(a["regle"] == "donnee_manquante" and a["lecture_complete"] is False for a in res["anomalies"])
    assert all(a["cle"].startswith("umoa:") for a in res["anomalies"])

    class Reg2:
        connectors = {"f": _C("achats.factures", plafond=1), "g": _C("achats.fournisseurs")}

        async def call_meta(self, cid, op, params, user):
            return ([fa("A", 10)] if cid == "f" else []), {}
    res = asyncio.run(Fournisseurs({}).executer(Reg2(), auj=AUJ))
    assert "achats tronqués au plafond de 1 lignes" in res["erreurs"]
    assert any(a["objet"] == "achats:partiel" for a in res["anomalies"])

    class Reg3:
        connectors = {}
    res = asyncio.run(Fournisseurs({}).executer(Reg3(), auj=AUJ))
    assert any(a["objet"] == "achats:source" for a in res["anomalies"])


def test_api(monkeypatch):
    from fastapi.testclient import TestClient
    from app import main, settings
    monkeypatch.setattr(settings, "DEMO", True)
    monkeypatch.setattr(settings, "AUTH_MODE", "demo")
    main._FOURN_CACHE.clear()
    with TestClient(main.app) as c:
        j = c.get("/api/fournisseurs").json()
        f = j["filiales"][0]
        assert f["applicable"] and f["a_declarer"] >= 5 and any(a["regle"] == "lien_dirigeant" for a in j["anomalies"])
        assert c.get("/api/fournisseurs?exercice=1999").status_code == 422
        csv = c.get("/api/fournisseurs/declaration.csv")
        assert csv.status_code == 200 and "F-INFRA-01" in csv.text and csv.text.count("\ufeff") == 1
        ex = j["exercice"]
        assert c.post("/api/fournisseurs/remise", json={"exercice": ex, "le": "31/03/2027", "reference": "CB-1"}).status_code == 422
        assert c.post("/api/fournisseurs/remise", json={"exercice": ex, "le": "2099-01-01", "reference": "CB-1"}).status_code == 422
        assert c.post("/api/fournisseurs/remise", json={"exercice": ex, "le": f"{ex + 1}-01-01", "reference": ""}).status_code == 422
        # avant la clôture de l'exercice déclaré : refusée
        assert c.post("/api/fournisseurs/remise", json={"exercice": ex, "le": f"{ex}-12-31", "reference": "CB-1"}).status_code == 422
        assert c.post("/api/fournisseurs/remise", json={"exercice": ex, "le": f"{ex + 1}-01-01", "reference": "CB-1"}).status_code == 200
        assert c.post("/api/fournisseurs/remise", json={"exercice": ex, "le": f"{ex + 1}-01-01", "reference": "CB-1"}).status_code == 409
        assert c.get("/api/fournisseurs").json()["filiales"][0]["declaration"]["etat"] == "remise"


def test_relecture_connecteur_garde_montants_et_dates_bruts():
    from app.connectors.core import normalize
    m = {"fournisseur": "F", "date": "D", "montant": "M"}
    r = normalize("facture_fournisseur", {"F": "A", "D": "03/04/2026", "M": "12.500"}, m)
    assert r["montant"] == "12.500" and r["date"] == "03/04/2026"
    res = analyser([r, fa("B", "1 000,00")], [], P, AUJ, 2026)
    assert "ligne_illisible" in regles(res) and list(par_code(res)) == ["B"]
    # date SQL à minuit acceptée, heure quelconque refusée
    res = analyser([fa("A", 10, d="2026-06-15T00:00:00"), fa("B", 10, d="2026-06-15 13:45:00")], [], P, AUJ, 2026)
    assert list(par_code(res)) == ["A"]


def test_relecture_fiche_en_double_et_liste_affichee():
    res = analyser([fa("A", 10)], [{"code": "A", "prestataire_critique": "oui"}, {"code": "A"}], P, AUJ, 2026)
    assert par_code(res)["A"]["significatif"] and any(a["objet"] == "achats:doublon" for a in res["anomalies"])
    # plus de 100 fournisseurs : un petit fournisseur dépendant reste affiché
    factures = [fa(f"G{i:03d}", 1000) for i in range(150)] + [fa("PETIT", 5)]
    res = analyser(factures, [{"code": "PETIT", "chiffre_affaires": 10}, {"code": "Z", "prestataire_critique": "oui"}],
                   P, AUJ, 2026)
    codes = [v["code"] for v in res["fournisseurs"]]
    assert "PETIT" in codes and "Z" in codes and len(codes) == 100


def test_relecture_seuil_fin_compare_la_part_exacte():
    p = valider_parametres({"seuil_dependance_pct": 9.95})
    # 9,91 % : affiché 10,0 % mais sous le seuil de 9,95 % : non dépendant
    res = analyser([fa("A", 991), fa("B", 9009)], [{"code": "A", "chiffre_affaires": 10_000}], p, AUJ, 2026)
    v = par_code(res)["A"]
    assert v["part_ca_pct"] == 10.0 and not v["dependant"]
    # 10,02 % : affiché 10,1 %, au-delà de 10 %
    res = analyser([fa("A", 1002), fa("B", 9000)], [{"code": "A", "chiffre_affaires": 10_000}], P, AUJ, 2026)
    assert par_code(res)["A"]["part_ca_pct"] == 10.1 and par_code(res)["A"]["dependant"]


def test_relecture_plafond_par_defaut_du_pilote():
    class C:
        def __init__(self, cap):
            self.cfg, self.ops, self.mode = {"actif": True, "mode": "sql"}, {"o": {"capacite": cap}}, "sql"

    class Reg:
        connectors = {"f": C("achats.factures"), "g": C("achats.fournisseurs")}

        async def call_meta(self, cid, op, params, user):
            return ([fa(f"A{i}", 1) for i in range(200)] if cid == "f" else []), {}
    res = asyncio.run(Fournisseurs({}).executer(Reg(), auj=AUJ))
    assert any("200 lignes" in e for e in res["erreurs"])
