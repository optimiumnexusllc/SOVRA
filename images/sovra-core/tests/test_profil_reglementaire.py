"""Limites des packs levées : jours fériés nationaux, profil de l'établissement (devise et paliers de la matrice,
seuils prudentiels, pays), confirmation des textes sur pièce et validation des fiches — toujours à quatre yeux."""
import asyncio
import shutil
from datetime import date
from datetime import datetime as _dt, timezone as _tz

import pytest
import yaml
from fastapi.testclient import TestClient

from app import feries, obligations, packs, profil
from app.decisions import DEFAUT
from app.main import app

_AN = _dt.now(_tz.utc).year      # le profil montre les fériés de l'année en cours et de la suivante


# ── Jours fériés et échéances en jours ouvrés ────────────────────────────────────────────────────────────────
def test_holidays_cover_the_14_states_and_flag_estimated_dates():
    for code in feries.PAYS:
        assert feries.jours(code, 2026), code
    sn = feries.jours("SN", 2026)
    assert sn["2026-04-04"]["estime"] is False  # fête de l'indépendance : date fixe
    assert sn["2026-04-06"]["estime"] is False  # lundi de Pâques : calculé
    assert any(v["estime"] for v in sn.values())  # fêtes musulmanes : estimées, à confirmer par la banque
    with pytest.raises(ValueError):
        feries.jours("FR", 2026)


def test_working_days_skip_national_holidays_and_say_so():
    regle = {"jours_ouvres_apres_fin": 10}
    assert obligations.due("2026-03", "mensuelle", regle) == date(2026, 4, 14)  # week-ends seulement
    cal = feries.Calendrier("SN")
    d, sautes = obligations.due_detail("2026-03", "mensuelle", regle, cal)
    assert d == date(2026, 4, 15) and sautes[0]["date"] == "2026-04-06"  # lundi de Pâques sauté, et tracé
    # fête estimée : l'échéance le signale ; la banque la décale (retrait + ajout) et l'échéance suit
    est = next(k for k, v in feries.jours("SN", 2026).items() if v["estime"] and k.startswith("2026-03"))
    o = {"periodicite": "mensuelle", "regle": {"jours_ouvres_apres_fin": 20}, "suivi_depuis": "2026-01-01"}
    p = next(x for x in obligations.periods(o, date(2026, 3, 5), cal=cal) if x["periode"] == "2026-02")
    assert p["echeance_estimee"] and any(s["date"] == est for s in p["feries_sautes"])
    cal2 = feries.Calendrier("SN", [{"date": est, "libelle": "Korité (confirmée)"}])
    assert cal2.estimes_non_confirmes(2026) != cal.estimes_non_confirmes(2026)
    p2 = next(x for x in obligations.periods(o, date(2026, 3, 5), cal=cal2) if x["periode"] == "2026-02")
    assert not p2["echeance_estimee"] and p2["echeance"] == p["echeance"]


def test_end_of_month_rule_for_semi_annual_reports():
    r = {"fin_de_mois_apres": 2}
    assert obligations.due("2026-S1", "semestrielle", r) == date(2026, 8, 31)
    assert obligations.due("2026-S2", "semestrielle", r) == date(2027, 2, 28)
    assert obligations.due("2027-S2", "semestrielle", r) == date(2028, 2, 29)


# ── Profil réglementaire : devise, paliers, seuils ───────────────────────────────────────────────────────────
def test_fixed_parity_conversion_rounds_down():
    assert profil.arrondi_prudent(50000 * profil.PARITE_EUR) == 32_000_000
    assert profil.arrondi_prudent(300 * profil.PARITE_EUR) == 190_000
    m = profil.convertir({k: DEFAUT[k] for k in ("devise", "taux_conversion", "regles")}, "XOF")
    assert m["taux_conversion"]["EUR"] == pytest.approx(655.957) and m["taux_conversion"]["XOF"] == 1
    assert [p.get("jusqua") for p in m["regles"]["derogation_credit"]] == [32_000_000, 320_000_000, None]
    assert "blocage_carte" not in m["regles"]  # règles sans palier de montant : inchangées


@pytest.fixture(scope="module")
def c():
    with TestClient(app) as client:
        yield client


def _approve(c, aid, n=1):
    for _ in range(n):
        c.post(f"/api/approvals/{aid}/decision", json={"decision": "approuvee", "comment": "Vérifié en comité conformité"})


def test_profile_changes_matrix_only_after_two_signatures(c):
    assert c.get("/api/decisions/matrice").json()["devise"] == "EUR"
    mx = c.get("/api/profil/conversion", params={"devise": "XOF"}).json()
    bad = c.post("/api/profil/demande", json={"proposition": {"zone": "umoa", "pays": ["SN", "CM"], "matrice": mx}})
    assert bad.status_code == 422 and "hors de la zone" in bad.text
    bad = c.post("/api/profil/demande", json={"proposition": {"zone": "cemac", "pays": ["CM"], "matrice": mx}})
    assert bad.status_code == 422 and "XAF" in bad.text
    mx["regles"]["geste_commercial"][0]["jusqua"] = 150_000  # la banque ajuste un palier avant de soumettre
    a = c.post("/api/profil/demande", json={"proposition": {
        "zone": "umoa", "pays": ["SN", "CI"], "matrice": mx, "parametres": {"ratio_solvabilite_total_min": 0.13},
        "feries": {"ajouts": [{"date": f"{_AN}-12-26", "libelle": "Pont de Noël accordé par l'État"}], "retraits": []}},
        "motif": "Mise en service SOVRA"}).json()
    a = c.get(f"/api/approvals/{a['id']}").json()  # planifiée par la matrice : deux signatures distinctes
    assert a["kind"] == "profil_reglementaire" and len(a["signatures"]) == 2
    assert "EUR → XOF" in a["summary"] and "150 000" in a["summary"]
    assert c.post("/api/profil/demande", json={"proposition": {"zone": "umoa", "pays": ["SN"]}}).status_code == 422
    _approve(c, a["id"])  # une seule signature : rien n'est appliqué
    assert c.get("/api/decisions/matrice").json()["devise"] == "EUR"
    _approve(c, a["id"])
    m = c.get("/api/decisions/matrice").json()
    assert m["devise"] == "XOF" and m["regles"]["geste_commercial"][0]["jusqua"] == 150_000
    v = c.get("/api/profil").json()
    assert v["version"] == 1 and v["profil"]["pays"] == ["SN", "CI"] and v["valide_par"]
    assert any(f["date"] == f"{_AN}-12-26" and f["source"] == "banque" for f in v["feries"][str(_AN)])
    # une demande chiffrée en euros est convertie à la parité fixe avant de choisir le palier
    from app.main import S
    plan = S["decisions"].plan({"kind": "derogation_credit", "risk": "modere",
                                "payload": {"montant": 60000, "devise": "EUR"}})  # 39,4 M XOF > 32 M
    assert plan["montant_ref"] == pytest.approx(60000 * 655.957, rel=1e-6) and "XOF" in plan["regle"]
    assert plan["signatures"][0]["roles"] == ["responsable"]


def test_bank_prudential_values_and_countries_reach_the_packs(c):
    v = c.get("/api/packs/umoa").json()
    pp = v["parametres_prudentiels"]["ratio_solvabilite_total_min"]
    assert pp["valeur"] == 0.13 and pp["valeur_pack"] == 0.115 and pp["saisi_par_banque"]
    lst = {p["id"]: p for p in c.get("/api/packs").json()["packs"]}
    # pour une banque au Sénégal et en Côte d'Ivoire, seules leurs transpositions comptent
    assert lst["umoa"]["a_confirmer_vous"] < lst["umoa"]["a_confirmer"]
    md = c.get("/api/packs/umoa/fiches/transpositions").json()["markdown"]
    assert md.index("Sénégal (pays de l'établissement)") < md.index("Bénin")


# ── Confirmation des textes sur pièce, validation des fiches ─────────────────────────────────────────────────
def _upload(c, nom, texte):
    r = c.post("/api/documents", files=[("files", (nom, texte.encode(), "text/plain"))],
               data={"espace": "reglementaire", "collection": "connaissance"})
    assert r.status_code == 200, r.text
    return next(d for d in c.get("/api/packs-textes-officiels").json()["documents"] if d["titre"].startswith(nom.split(".")[0]))


def test_reference_confirmed_only_with_the_official_text(c):
    a = c.post("/api/packs/umoa/installation", json={}).json()
    _approve(c, a["id"])
    before = {p["id"]: p for p in c.get("/api/packs").json()["packs"]}["umoa"]["a_confirmer"]
    r = c.post("/api/packs/umoa/validations", json={"cible": "reference", "ident": "TR-LBC-TG", "statut": "en_vigueur"})
    assert r.status_code == 422 and "texte officiel" in r.text
    fiche = next(d for d in c.get("/api/documents").json()["documents"] if d["titre"].startswith("Pack réglementaire UMOA"))
    r = c.post("/api/packs/umoa/validations", json={"cible": "reference", "ident": "TR-LBC-TG", "statut": "en_vigueur",
                                                    "document_id": fiche["id"], "titre_local": "Loi n°2026-001"})
    assert r.status_code == 422  # une fiche de synthèse n'est pas un texte officiel
    doc = _upload(c, "loi-togo-lbcft.txt", "République togolaise. Loi relative à la lutte contre le blanchiment de "
                                           "capitaux, le financement du terrorisme et de la prolifération. Article premier.")
    r = c.post("/api/packs/umoa/validations", json={"cible": "reference", "ident": "TR-LBC-TG", "statut": "en_vigueur",
                                                    "document_id": doc["id"]})
    assert r.status_code == 422 and "intitulé exact" in r.text
    a = c.post("/api/packs/umoa/validations", json={
        "cible": "reference", "ident": "TR-LBC-TG", "statut": "en_vigueur", "document_id": doc["id"],
        "titre_local": "Loi togolaise relative à la LBC/FT/FP (texte versé le 2 décembre 2026)",
        "commentaire": "Texte obtenu auprès de la CENTIF"}).json()
    assert a["kind"] == "validation_reglementaire" and "empreinte" in a["summary"]
    v = c.get("/api/packs/umoa").json()
    assert next(r for r in v["references"] if r["code"] == "TR-LBC-TG")["statut"] == "a_confirmer"  # pas avant la décision
    _approve(c, a["id"])
    v = c.get("/api/packs/umoa").json()
    ref = next(r for r in v["references"] if r["code"] == "TR-LBC-TG")
    assert ref["statut"] == "en_vigueur" and ref["statut_pack"] == "a_confirmer" and ref["validation"]["document"]["sha256"]
    assert {p["id"]: p for p in c.get("/api/packs").json()["packs"]}["umoa"]["a_confirmer"] == before - 1
    md = c.get("/api/packs/umoa/fiches/transpositions").json()["markdown"]
    assert "Loi togolaise relative à la LBC/FT/FP" in md and "confirmé par la conformité de l'établissement" in md
    # la base de connaissance a reçu la nouvelle version de la fiche (les assistants citent la version validée)
    docs = [d for d in c.get("/api/documents").json()["documents"] if d["titre"].endswith("transpositions nationales")]
    assert max(d["version"] for d in docs) >= 2


def test_fiche_validation_tracks_exact_content(c, tmp_path, monkeypatch):
    r = c.post("/api/packs/umoa/validations", json={"cible": "fiche", "ident": "lbcft", "commentaire": "court"})
    assert r.status_code == 422
    a = c.post("/api/packs/umoa/validations", json={
        "cible": "fiche", "ident": "lbcft",
        "commentaire": "Relue contre l'instruction 001-03-2025 et la loi nationale : synthèse fidèle."}).json()
    _approve(c, a["id"])
    v = c.get("/api/packs/umoa").json()
    f = next(x for x in v["fiches"] if x["domaine"] == "lbcft")
    assert f["validation_a_jour"] and "Fiche relue et validée" in c.get("/api/packs/umoa/fiches/lbcft").json()["markdown"]
    d = tmp_path / "packs"
    shutil.copytree(packs.DIR, d)
    monkeypatch.setattr(packs, "DIR", d)
    p = yaml.safe_load((d / "umoa.yaml").read_text())
    next(x for x in p["domaines"] if x["id"] == "lbcft")["obligations"].append("Exigence ajoutée par une mise à jour.")
    (d / "umoa.yaml").write_text(yaml.safe_dump(p, allow_unicode=True, sort_keys=False))
    f = next(x for x in c.get("/api/packs/umoa").json()["fiches"] if x["domaine"] == "lbcft")
    assert not f["validation_a_jour"] and "à renouveler" in c.get("/api/packs/umoa/fiches/lbcft").json()["markdown"]
