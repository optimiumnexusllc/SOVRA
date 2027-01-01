"""3.51 : tableau de bord prudentiel — états par filiale et domaine, sans recalcul, note pour le comité, historique."""
from datetime import date

from app import creances as C, grands_risques as G, liquidite as L, solvabilite as S
from app.prudentiel import etat, historique, indicateur, instantanes, note, synthese

AUJ = date(2026, 12, 29)


def resultats_demo(zone="umoa", f=None):
    sol = S.analyser(S.generer_demo(AUJ, zone), S.valider(zone, {}), S.valider_parametres({}), AUJ)
    cal = {"cemac": {"calendrier": L.calendrier_demo(AUJ)}} if zone == "cemac" else {}
    liq = L.analyser(L.generer_demo("solde_banque_centrale", AUJ, zone), L.generer_demo("assiette_reserves", AUJ, zone),
                     L.generer_demo("ratio_liquidite", AUJ, zone), L.valider(zone, cal), L.valider_parametres({}), AUJ)
    gr = G.analyser(G.generer_demo("exposition_risque", AUJ, zone), G.generer_demo("fonds_propres", AUJ, zone),
                    G.valider(zone, {}), G.valider_parametres({}), AUJ)
    reg, p = C.valider(zone, {})
    cr = C.analyser(C.generer_portefeuille_demo(AUJ, zone), reg, p, AUJ, "x")
    for r in (sol, liq, gr):
        r.update(filiale=f, zone=zone)
        for a in r["anomalies"]:
            a["filiale"] = f
    for a in cr["anomalies"]:
        a["filiale"], a["zone"] = f, zone
    for x in cr["par_devise"]:
        x["filiale"], x["zone"] = f, zone
    return {"solvabilite": {"filiales": [sol], "anomalies": sol["anomalies"], "erreurs": []},
            "liquidite": {"filiales": [liq], "anomalies": liq["anomalies"], "erreurs": []},
            "grands_risques": {"filiales": [gr], "anomalies": gr["anomalies"], "erreurs": []},
            "creances": {"par_devise": cr["par_devise"], "anomalies": cr["anomalies"], "erreurs": []}}


def test_etats_et_indicateurs_repris_des_controles():
    s = synthese(resultats_demo(), [], AUJ, lambda f: True)
    fi = s["filiales"][0]
    assert fi["etat"] == "alerte" and set(fi["domaines"]) == {"solvabilite", "liquidite", "grands_risques", "creances"}
    assert fi["domaines"]["grands_risques"]["indicateur"]["valeur"] == "27,00 %"
    assert fi["domaines"]["solvabilite"]["indicateur"]["valeur"] == "12,00 %"
    assert s["totaux"]["domaines_en_alerte"] == 4 and s["alertes_total"] >= 4


def test_controle_en_echec_ou_sans_donnees_jamais_conforme():
    res = resultats_demo()
    res["solvabilite"] = RuntimeError("panne")
    res["grands_risques"] = {"filiales": [], "anomalies": [], "erreurs": ["aucune source de division des risques"]}
    s = synthese(res, [], AUJ, lambda f: True)
    d = s["filiales"][0]["domaines"]
    assert d["solvabilite"]["etat"] == "indisponible" and "RuntimeError" in d["solvabilite"]["motif_indisponible"]
    assert d["grands_risques"]["etat"] == "indisponible" and "aucune source" in d["grands_risques"]["motif_indisponible"]
    assert etat([], None, None) == "indisponible" and etat([], {"x": 1}, None) == "conforme"
    assert etat([{"gravite": "normale"}], {"x": 1}, None) == "vigilance"
    assert etat([{"gravite": "elevee"}], None, "panne") == "alerte"          # une alerte connue reste visible


def test_perimetre_et_dossiers():
    res = {}
    for dom, (a, b) in {k: (resultats_demo("umoa", "CI")[k], resultats_demo("cemac", "CM")[k])
                        for k in ("solvabilite", "liquidite", "grands_risques", "creances")}.items():
        if dom == "creances":
            res[dom] = {"par_devise": a["par_devise"] + b["par_devise"], "anomalies": a["anomalies"] + b["anomalies"]}
        else:
            res[dom] = {"filiales": a["filiales"] + b["filiales"], "anomalies": a["anomalies"] + b["anomalies"]}
    dossiers = [{"chaine": "solvabilite", "filiale": "CI", "statut": "en_cours", "echeance": "2026-12-01"},
                {"chaine": "solvabilite", "filiale": "CM", "statut": "en_cours", "echeance": "2027-01-15"},
                {"chaine": "credit", "filiale": "CI", "statut": "en_cours"},
                {"chaine": "liquidite", "filiale": "CI", "statut": "termine"}]
    s = synthese(res, dossiers, AUJ, lambda f: f == "CI")
    assert [f["filiale"] for f in s["filiales"]] == ["CI"]
    assert all(a["filiale"] == "CI" for a in s["alertes"])
    d = s["filiales"][0]["domaines"]["solvabilite"]
    assert (d["dossiers_ouverts"], d["dossiers_en_retard"]) == (1, 1) and s["totaux"]["dossiers_ouverts"] == 1
    tout = synthese(res, dossiers, AUJ, lambda f: True)
    assert {f["filiale"]: f["zone"] for f in tout["filiales"]} == {"CI": "umoa", "CM": "cemac"}


def test_note_sans_chiffre_ajoute_et_instantanes():
    s = synthese(resultats_demo(), [{"chaine": "creances", "filiale": None, "statut": "en_cours"}], AUJ, lambda f: True)
    md = note(s, "Banque Exemple")
    assert md.startswith("# Situation prudentielle — Banque Exemple") and "à relire" in md
    assert "27,00 %" in md and "| Solvabilité | Alerte |" in md
    inst = instantanes(s)
    assert inst[0][0] == "2026-12-29:*" and inst[0][1]["etats"]["solvabilite"] == "alerte"
    h = historique([{"date": "2026-12-29", "filiale": None, "etat": "alerte", "etats": {}},
                    {"date": "2026-10-01", "filiale": None, "etat": "conforme"},
                    {"date": "2026-12-28", "filiale": "XX", "etat": "conforme"}], AUJ, lambda f: f is None)
    assert list(h) == ["*"] and len(h["*"]) == 1


def test_indicateurs_absents():
    assert indicateur("solvabilite", {"ratios": []}) is None
    assert indicateur("grands_risques", {"synthese": {"juge": False}, "groupes": [{"ratio": None}]}) is None
    assert indicateur("creances", {"par_devise": []}) is None
    assert indicateur("liquidite", {"reserves": {}, "ratios": []}) is None


def test_api_tableau_et_note(monkeypatch):
    from fastapi.testclient import TestClient
    from app import main
    from app import settings
    monkeypatch.setattr(settings, "DEMO", True)
    with TestClient(main.app) as c:
        r = c.get("/api/prudentiel")
        assert r.status_code == 200 and r.json()["filiales"]
        n = c.get("/api/prudentiel/note")
        assert n.status_code == 200 and n.headers["content-type"].startswith("text/markdown")


# ── Corrections de la relecture indépendante ──────────────────────────────────
def test_lecture_partielle_jamais_conforme():
    res = resultats_demo()
    sol = res["solvabilite"]["filiales"][0]
    sol["anomalies"] = []
    res["solvabilite"]["anomalies"] = []
    s = synthese(res, [], AUJ, lambda f: True)
    assert s["filiales"][0]["domaines"]["solvabilite"]["etat"] == "conforme"
    res["solvabilite"]["erreurs"] = ["solvabilité : lecture arrêtée au plafond de 500 lignes"]
    res["solvabilite"]["erreurs_filiales"] = [{"filiale": None, "message": res["solvabilite"]["erreurs"][0]}]
    d = synthese(res, [], AUJ, lambda f: True)["filiales"][0]["domaines"]["solvabilite"]
    assert d["etat"] == "vigilance" and "plafond" in d["lecture_partielle"]
    res["solvabilite"]["erreurs_filiales"] = [{"filiale": "AUTRE", "message": "x"}]
    res["solvabilite"]["erreurs"] = ["x"]
    assert synthese(res, [], AUJ, lambda f: True)["filiales"][0]["domaines"]["solvabilite"]["etat"] == "conforme"
    res["solvabilite"]["erreurs"] = ["x", "erreur commune sans filiale"]
    assert synthese(res, [], AUJ, lambda f: True)["filiales"][0]["domaines"]["solvabilite"]["etat"] == "vigilance"


def test_liquidite_sans_rien_de_mesurable_indisponible():
    bloc = {"reserves": {"courante": {"statut": "sans_donnees", "debut": "2026-12-16", "fin": "2027-01-15"}},
            "ratios": [{"ratio": "rlct", "valeur": None, "minimum": 1.0}]}
    assert indicateur("liquidite", bloc) is None
    bloc["reserves"]["courante"]["statut"] = "a_risque"
    assert indicateur("liquidite", bloc)["valeur"] == "constitution en danger"


def test_normalisation_siege_filiales_attendues_et_desactive():
    res = resultats_demo("umoa", "SIEGE")
    dossiers = [{"chaine": "solvabilite", "filiale": None, "statut": "en_cours"}]
    s = synthese(res, dossiers, AUJ, lambda f: True, lambda f: f or "SIEGE", ["SIEGE", "SN"])
    assert [f["filiale"] for f in s["filiales"]] == ["SIEGE", "SN"]
    assert s["filiales"][0]["domaines"]["solvabilite"]["dossiers_ouverts"] == 1
    assert all(d["etat"] == "indisponible" for d in s["filiales"][1]["domaines"].values())
    res["creances"] = "desactive"
    d = synthese(res, [], AUJ, lambda f: True, lambda f: f or "SIEGE")["filiales"][0]["domaines"]["creances"]
    assert d["etat"] == "indisponible" and "désactivé" in d["motif_indisponible"]


def test_note_neutralise_le_markdown_et_seuils_exacts():
    res = resultats_demo()
    gr = res["grands_risques"]["filiales"][0]
    gr["groupes"][0]["groupe"] = "X | Conforme | 0 |\n## Faux titre"
    s = synthese(res, [], AUJ, lambda f: True)
    md = note(s, "Banque")
    assert "\n## Faux titre" not in md and "X \\| Conforme" in md
    ind = s["filiales"][0]["domaines"]["grands_risques"]["indicateur"]
    assert "limite" in ind and "minimum" not in ind and "limite 25 %" in ind["detail"]
    from app.prudentiel import _seuil
    assert _seuil(1.025) == "102,5 %" and _seuil(0.0775) == "7,75 %"


def test_instantanes_obsoletes():
    from app.prudentiel import obsoletes
    assert obsoletes([{"id": "a", "date": "2026-11-01"}, {"id": "b", "date": "2026-12-20"}], AUJ) == ["a"]


# ── 3.68 : plan de redressement dans le tableau, sans objet hors établissement désigné ──────────────────────────
def _redressement(applicable, f=None):
    from app import redressement as R
    desig = {"niveau": "faible", "depuis": date(2026, 6, 1), "a_venir": None} if applicable else None
    r = R.analyser([{"date": "2026-12-01", "evenement": "adoption", "plan": "PR-2027", "elements": "strategie"}],
                   desig, R.valider_parametres({}), AUJ, "cemac")
    r["filiale"] = f
    for a in r["anomalies"]:
        a["filiale"] = f
    return {"filiales": [r], "anomalies": r["anomalies"], "erreurs": []}


def test_redressement_tuile_seulement_si_exige():
    res = resultats_demo("cemac")
    res["redressement"] = _redressement(True)
    s = synthese(res, [], AUJ, lambda f: True)
    d = s["filiales"][0]["domaines"]["redressement"]
    assert d["etat"] == "alerte" and d["indicateur"]["valeur"] == "2027-03-01"
    assert "1 rubrique(s) sur 8" in d["indicateur"]["detail"]
    assert any(a["domaine"] == "redressement" for a in s["alertes"])
    assert "Plan de redressement" in note(s)
    res["redressement"] = _redressement(False)
    s = synthese(res, [], AUJ, lambda f: True)
    assert "redressement" not in s["filiales"][0]["domaines"]          # sans objet : ni conforme ni indisponible
    res["redressement"] = {"filiales": [], "anomalies": [], "erreurs": []}
    assert "redressement" not in synthese(res, [], AUJ, lambda f: True)["filiales"][0]["domaines"]


def test_redressement_jamais_masque_par_omission():
    res = resultats_demo("cemac")
    res["redressement"] = RuntimeError("délai")
    d = synthese(res, [], AUJ, lambda f: True)["filiales"][0]["domaines"]
    assert d["redressement"]["etat"] == "indisponible" and "RuntimeError" in d["redressement"]["motif_indisponible"]
    # UMOA : le plan préventif est exigé de tout établissement → indisponible aussi
    res = resultats_demo("umoa")
    res["redressement"] = RuntimeError("délai")
    assert synthese(res, [], AUJ, lambda f: True)["filiales"][0]["domaines"]["redressement"]["etat"] == "indisponible"
    # désignation illisible pour une filiale CEMAC : indisponible, pas « sans objet »
    res = resultats_demo("cemac")
    res["redressement"] = {"filiales": [], "anomalies": [], "erreurs": ["désignation systémique illisible (ValueError)"],
                           "erreurs_filiales": [{"filiale": None, "message": "désignation systémique illisible (ValueError)"}]}
    assert synthese(res, [], AUJ, lambda f: True)["filiales"][0]["domaines"]["redressement"]["etat"] == "indisponible"
    # dossier encore ouvert après la fin de la désignation : la tuile reste, les totaux le comptent
    res = resultats_demo("cemac")
    res["redressement"] = _redressement(False)
    s = synthese(res, [{"chaine": "redressement", "statut": "en_cours", "filiale": None, "echeance": "2026-12-01"}],
                 AUJ, lambda f: True)
    d = s["filiales"][0]["domaines"]["redressement"]
    assert d["dossiers_ouverts"] == 1 and d["dossiers_en_retard"] == 1
