"""Packs réglementaires UMOA et CEMAC : contenu valide, installation à quatre yeux, fiches versionnées dans la base
de connaissance, missions et assistants en BROUILLON (jamais en service sans validation), calendrier des
obligations (échéances, rappels, preuve de réalisation, paramétrage)."""
import asyncio
import shutil
from datetime import date

import pytest
import yaml
from fastapi.testclient import TestClient

from app import obligations, packs
from app.main import S, app
from app.store import MemStore


@pytest.mark.parametrize("pid", ["umoa", "cemac"])
def test_pack_content_is_valid_and_sourced(pid):
    p = packs.load(pid)
    assert packs.check(p) == []
    codes = {r["code"] for r in p["references"]}
    assert all(r.get("titre") and r.get("autorite") for r in p["references"])
    assert all(d["references"] and set(d["references"]) <= codes for d in p["domaines"])
    md = packs.index(p)
    assert "à confirmer" in md and "abrogé" in md and "Remplacé par" in md  # statut toujours visible
    assert "ne remplacent ni les textes" in packs.fiche(p, p["domaines"][0])


def test_umoa_prudential_figures_match_public_norms():
    pp = {k: v["valeur"] for k, v in packs.load("umoa")["parametres_prudentiels"].items()}
    assert pp["ratio_solvabilite_total_min"] == 0.115 and pp["ratio_levier_min"] == 0.03
    assert pp["division_risques_max_fp_base"] == 0.25
    cm = packs.load("cemac")["parametres_prudentiels"]
    assert cm["ratio_couverture_risques_min"]["valeur"] == 0.08 and cm["division_risques_max_fpn"]["valeur"] == 0.25
    assert cm["capital_social_minimum_banque"]["valeur"] == 25_000_000_000
    # ce qui n'a pas été vérifié n'est pas inventé : sans valeur, ou valeur « à confirmer » et sourcée
    assert cm["coefficient_liquidite_min"]["valeur"] is None and cm["coefficient_liquidite_min"]["statut"] == "a_confirmer"
    assert all(v.get("source") for v in cm.values())


def test_due_dates():
    assert obligations.due("2026-11", "mensuelle", {"jours_ouvres_apres_fin": 10}) == date(2026, 12, 14)
    assert obligations.due("2026-11", "mensuelle", {"jours_calendaires_apres_fin": 15}) == date(2026, 12, 15)
    assert obligations.due("2025", "annuelle", {"mois": 4, "jour": 30}) == date(2026, 4, 30)
    assert obligations.due("2026-T4", "trimestrielle", {"jours_calendaires_apres_fin": 30}) == date(2027, 1, 30)
    assert obligations.due("2026", "a_parametrer", {}) is None


def test_calendar_tracking_reminders_and_proof(monkeypatch):
    st = MemStore()
    from app import notifications
    monkeypatch.setattr(notifications, "STORE", st)
    item = next(o for o in packs.load("umoa")["obligations"] if o["id"] == "rfe-comptes-rendus-mensuels")

    async def go():
        monkeypatch.setattr(obligations, "today", lambda: date(2026, 11, 20))  # après l'échéance d'octobre
        oid = await obligations.install(st, "umoa", item, "1")
        o = await st.get_object("obligation", oid)
        ps = obligations.periods(o, date(2026, 12, 10))
        assert [p["periode"] for p in ps] == ["2026-11", "2026-12"]  # rien n'est réclamé avant le début du suivi
        assert ps[0]["echeance"] == "2026-12-14" and ps[0]["statut"] == "a_faire"
        assert await obligations.remind(st, date(2026, 12, 10)) == 1  # J-4 → rappel « j5 »
        assert await obligations.remind(st, date(2026, 12, 10)) == 1
        notes = await st.list_objects("notification", 10)
        assert len(notes) == 1 and notes[0]["roles"] == ["conformite"]  # même étape : pas de doublon
        await obligations.remind(st, date(2026, 12, 16))  # en retard
        assert any(n["niveau"] == "alerte" for n in await st.list_objects("notification", 10))
        with pytest.raises(ValueError, match="preuve"):
            await obligations.mark_done(st, oid, "2026-11", "", {"name": "C"})
        monkeypatch.setattr(obligations, "today", lambda: date(2026, 12, 16))
        with pytest.raises(ValueError, match="motif du retard"):     # 3.53 : remise après l'échéance du 14/12
            await obligations.mark_done(st, oid, "2026-11", "Envoyé le 16/12, réf. CR-2026-11", {"name": "Conformité"})
        await obligations.mark_done(st, oid, "2026-11", "Envoyé le 16/12, réf. CR-2026-11", {"name": "Conformité"},
                                    motif_retard="Indisponibilité de la plateforme du 14 au 15 décembre.")
        o = await st.get_object("obligation", oid)
        p0 = obligations.periods(o, date(2026, 12, 16))[0]
        assert p0["statut"] == "fait" and p0["tardive"] and p0["jours_retard"] == 2
        await obligations.install(st, "umoa", item, "2")  # mise à jour du pack : réalisations conservées
        assert (await st.get_object("obligation", oid))["realisations"]["2026-11"]["par"] == "Conformité"
        # obligation « à paramétrer » : aucune échéance inventée, puis paramétrage par la banque
        ap = next(o for o in packs.load("umoa")["obligations"] if o["id"] == "etats-periodiques")
        aid = await obligations.install(st, "umoa", ap, "1")
        assert obligations.periods(await st.get_object("obligation", aid)) == []
        with pytest.raises(ValueError, match="incomplète"):
            await obligations.set_rule(st, aid, "mensuelle", {}, {"name": "A"})
        await obligations.set_rule(st, aid, "mensuelle", {"jours_calendaires_apres_fin": 20}, {"name": "A"})
        ps = {x["periode"]: x for x in obligations.periods(await st.get_object("obligation", aid), date(2027, 1, 5))}
        assert ps["2026-12"]["echeance"] == "2027-01-20" and "2026-10" not in ps  # échue avant le paramétrage
    asyncio.run(go())


@pytest.fixture(scope="module")
def c():
    with TestClient(app) as client:
        yield client


def test_install_lifecycle_four_eyes_and_drafts(c):
    lst = {p["id"]: p for p in c.get("/api/packs").json()["packs"]}
    assert lst["umoa"]["statut"] == "non_installe" and lst["umoa"]["a_confirmer"] > 0
    a = c.post("/api/packs/umoa/installation", json={"motif": "Mise en place conformité"}).json()
    assert a["kind"] == "installation_pack" and "BROUILLONS" in a["summary"] and "matrice" in a["summary"]
    assert c.post("/api/packs/umoa/installation", json={}).status_code == 409  # déjà en attente
    assert not [d for d in c.get("/api/documents").json()["documents"] if "Pack réglementaire UMOA" in d["titre"]]
    c.post(f"/api/approvals/{a['id']}/decision", json={"decision": "approuvee", "comment": "Contenu examiné"})
    v = c.get("/api/packs/umoa").json()
    assert v["installation"]["statut"] == "installe" and v["installation"]["valide_par"]
    docs = [d for d in c.get("/api/documents").json()["documents"] if "Pack réglementaire UMOA" in d["titre"]]
    assert len(docs) == 2 + len(packs.load("umoa")["domaines"]) and all(d["espace"] == "reglementaire" for d in docs)
    assert all(d["status"] == "pret" for d in docs)
    # missions et assistants : brouillons, jamais lançables sans essai et validation
    mm = c.get("/api/studio/missions/kyc-umoa").json()
    assert mm["statut"] == "brouillon" and mm["origine"].startswith("pack umoa") and mm["erreurs"] == []
    assert "kyc-umoa" not in {m["id"] for m in c.get("/api/missions/modeles").json()["modeles"]}
    asst = c.get("/api/studio/assistants/conformite-umoa").json()
    assert asst["statut"] == "brouillon" and len(asst["cas"]) == 4
    assert "conformite-umoa" not in {x["id"] for x in c.get("/api/assistants").json()["assistants"]}
    ob = {o["id"]: o for o in c.get("/api/obligations").json()["obligations"]}
    assert "umoa:rfe-comptes-rendus-mensuels" in ob and ob["umoa:etats-periodiques"]["periodicite"] == "a_parametrer"
    assert c.post("/api/packs/umoa/installation", json={}).status_code == 409  # même version déjà installée


def test_knowledge_base_answers_from_pack(c):
    r = c.post("/api/search", json={"query": "connaissance de la clientèle instruction 003-03-2025", "k": 5}).json()
    hits = r["resultats"]
    assert any("003-03-2025" in str(h) and "Pack réglementaire UMOA" in h["titre"] for h in hits), [h["titre"] for h in hits]


def test_update_creates_new_versions_and_never_touches_pending_drafts(c, tmp_path, monkeypatch):
    d = tmp_path / "packs"
    shutil.copytree(packs.DIR, d)
    monkeypatch.setattr(packs, "DIR", d)
    p = yaml.safe_load((d / "umoa.yaml").read_text())
    p["version"] = "2027.01.9"
    p["domaines"][0]["obligations"].append("Nouvelle exigence de la circulaire de 2026 (test de mise à jour).")
    (d / "umoa.yaml").write_text(yaml.safe_dump(p, allow_unicode=True, sort_keys=False))
    # le brouillon de mission est en cours de validation : la mise à jour ne doit pas le modifier
    c.post("/api/studio/missions/kyc-umoa/essai", json={"entrees": {"client_id": "CL204871"}})

    async def freeze():
        o = await S["store"].get_object("modele_mission", "concentration-umoa")
        await S["store"].put_object("modele_mission", "concentration-umoa", {**{k: v for k, v in o.items() if k not in (
            "id", "owner", "created_at", "updated_at")}, "statut": "en_validation", "demande_id": "act_x"})
    c.portal.call(freeze)
    a = c.post("/api/packs/umoa/installation", json={}).json()
    assert "mise à jour de v2027.01.8" in a["title"]
    c.post(f"/api/approvals/{a['id']}/decision", json={"decision": "approuvee", "comment": "Mise à jour"})
    v = c.get("/api/packs/umoa").json()["installation"]
    assert v["version"] == "2027.01.9"
    rap = {m["id"]: m for m in v["rapport"]["missions"]}
    assert rap["concentration-umoa"]["resultat"] == "non_modifie"
    docs = [x for x in c.get("/api/documents").json()["documents"] if x["titre"].startswith("Pack réglementaire UMOA — Gouvernance")]
    assert sorted(x["version"] for x in docs) == [1, 2]  # nouvelle version de la seule fiche modifiée
    assert sum(f["resultat"] == "inchangee" for f in v["rapport"]["fiches"]) >= 5


def test_tampered_pack_is_not_installed(c, tmp_path, monkeypatch):
    d = tmp_path / "packs2"
    shutil.copytree(packs.DIR, d)
    monkeypatch.setattr(packs, "DIR", d)
    a = c.post("/api/packs/cemac/installation", json={}).json()
    (d / "cemac.yaml").write_text((d / "cemac.yaml").read_text().replace("Pack réglementaire CEMAC", "Pack altéré"))
    c.post(f"/api/approvals/{a['id']}/decision", json={"decision": "approuvee", "comment": "OK"})
    assert c.get("/api/packs/cemac").json()["installation"]["statut"] == "non_installe"
    assert not [x for x in c.get("/api/documents").json()["documents"] if "Pack altéré" in x["titre"]]


def test_confirmation_anterieure_a_un_changement_de_statut_a_renouveler():
    """3.70 : une confirmation ne vaut que pour le statut du pack sous lequel elle a été donnée."""
    p = packs.load("umoa")
    ancienne = {"statut": "en_vigueur", "le": "2026-12-10T10:00:00", "document": {"titre": "Circulaire 04-2017"}}
    e = packs.effective(p, {"CIRC-04-2017": ancienne})
    r = next(x for x in e["references"] if x["code"] == "CIRC-04-2017")
    assert r["statut"] == "a_confirmer" and r["validation_perimee"] and "validation" not in r
    assert "à renouveler" in packs._ref_line(r, {x["code"]: x for x in e["references"]})
    # confirmation donnée sous le statut actuel : elle s'applique
    e = packs.effective(p, {"CIRC-04-2017": {**ancienne, "statut_pack": "a_confirmer"}})
    r = next(x for x in e["references"] if x["code"] == "CIRC-04-2017")
    assert r["statut"] == "en_vigueur" and r["validation"]
    # référence non marquée « revalider » : une confirmation ancienne (sans statut mémorisé) reste valable
    e = packs.effective(p, {"TR-LBC-TG": {"statut": "en_vigueur", "le": "2026-12-10T10:00:00"}})
    assert next(x for x in e["references"] if x["code"] == "TR-LBC-TG")["statut"] == "en_vigueur"
    # confirmation donnée sous un autre statut du pack : périmée
    e = packs.effective(p, {"TR-LBC-TG": {"statut": "en_vigueur", "le": "x", "statut_pack": "en_vigueur"}})
    assert next(x for x in e["references"] if x["code"] == "TR-LBC-TG")["statut"] == "a_confirmer"


def test_veille_2026_references_et_obligations():
    p = packs.load("umoa")
    codes = {r["code"]: r for r in p["references"]}
    assert {f"CIRC-{n:03d}-2026" for n in range(1, 13)} <= set(codes)
    for c in ("CIRC-01-2017", "CIRC-04-2017"):
        assert codes[c]["statut"] == "a_confirmer" and codes[c]["revalider"]
    # abrogation lue sur la page officielle de la BCEAO
    assert codes["CIRC-002-2020"]["statut"] == "abroge" and codes["CIRC-002-2020"]["remplace_par"] == "CIRC-005-2026"
    ob = {o["id"]: o for o in p["obligations"]}
    assert ob["cybersecurite-autoevaluation"]["periodicite"] == "a_parametrer" and ob["cybersecurite-autoevaluation"]["regle"] == {}
    assert "CIRC-006-2026" in ob["rapport-risques-annuel"]["references"]
    # le rapport annuel sur les tests d'intrusion n'a pas d'échéance de calendrier tant que sa première remise n'est pas lue
    assert ob["cybersecurite-tests-intrusion"]["periodicite"] == "a_parametrer" and "2028" in ob["cybersecurite-tests-intrusion"]["note"]
    assert "005-2026" in next(m for m in p["missions"] if m["id"] == "reclamation-umoa")["prompt"]
