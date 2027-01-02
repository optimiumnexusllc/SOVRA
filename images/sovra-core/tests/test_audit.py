"""Journal d'audit infalsifiable : chaque attaque d'un acteur ayant accès en écriture à la base est détectée
(modification, suppression, insertion, réécriture complète de la chaîne, faux sceau, suppression de sceaux,
modification d'une décision ou d'une clôture de dossier), au maillon près. Stockage en mémoire ; le même
scénario est rejoué sur PostgreSQL réel dans test_pgstore.py."""
import asyncio
import base64
import hashlib
import json
import os

import pytest

from app import audit
from app.audit import Journal, Signer, canon, case_fp, decision_fp
from app.store import MemStore


def run(c):
    return asyncio.run(c)


def kinds(report):
    return [(a["type"], a["seq"]) for a in report["anomalies"]]


async def journal(tmp_path, n=6, store=None):
    st = store or MemStore()
    j = Journal(st, Signer(base64.b64encode(os.urandom(32)).decode()), seal_file=tmp_path / "sceaux.jsonl")
    for i in range(1, n + 1):
        await j.record("interaction", f"Utilisateur {i}", f"it_{i}", empreinte=f"{i:064x}")
    return st, j


def test_intact_chain_and_seals(tmp_path):
    async def go():
        st, j = await journal(tmp_path)
        s = await j.seal()
        assert s["seq"] == 6 and await j.seal() is None                     # rien de nouveau à sceller
        await j.record("connexion", "Admin", None)
        r = await j.verify()
        assert r["integre"] and r["entrees"] == 7 and r["dernier_sceau_valide"] == 6 and r["non_scellees"] == 1
        line = json.loads((tmp_path / "sceaux.jsonl").read_text().splitlines()[0])
        assert line["seq"] == 6 and line["cle_publique"] == j.signer.public  # copie externe
        assert json.loads(st.audit[0]["canon"])["prec"] == "0" * 64
        assert "texte" not in st.audit[0]["canon"]                            # métadonnées et empreintes seulement
    run(go())


def test_modified_entry_detected(tmp_path):
    async def go():
        st, j = await journal(tmp_path)
        e = st.audit[2]
        p = json.loads(e["canon"])
        p["acteur"] = "Quelqu'un d'autre"
        e["canon"] = canon(p)                                                  # sans recalculer l'empreinte
        assert kinds(await j.verify()) == [("contenu_modifie", 3), ("metadonnees_modifiees", 3)]
    run(go())


def test_deleted_and_inserted_entries_detected(tmp_path):
    async def go():
        st, j = await journal(tmp_path)
        del st.audit[3]                                                        # suppression du maillon 4
        assert ("maillon_supprime", 4) in kinds(await j.verify())
        st2, j2 = await journal(tmp_path / "b")
        forged = dict(st2.audit[4])
        p = json.loads(forged["canon"])
        p["contenu"] = {"empreinte": "f" * 64}
        forged["canon"] = canon(p)
        forged["hash"] = hashlib.sha256(forged["canon"].encode()).hexdigest()  # empreinte recalculée…
        st2.audit[4] = forged
        assert ("chainage_rompu", 6) in kinds(await j2.verify())               # … mais le maillon suivant la trahit
    run(go())


def test_full_chain_rewrite_is_caught_by_signed_seals(tmp_path):
    """L'attaquant réécrit TOUTE la chaîne de façon cohérente : seuls les sceaux signés le révèlent."""
    async def go():
        st, j = await journal(tmp_path)
        await j.seal()
        prev = "0" * 64
        for e in st.audit:
            p = json.loads(e["canon"])
            if p["seq"] == 2:
                p["acteur"] = "Utilisateur falsifié"
            p["prec"] = prev
            e["canon"], e["acteur"] = canon(p), p["acteur"]
            e["hash"] = hashlib.sha256(e["canon"].encode()).hexdigest()
            prev = e["hash"]
        r = await j.verify()
        assert kinds(r) == [("chaine_reecrite", 6)] and r["dernier_sceau_valide"] is None
        # … et il ne peut pas re-sceller : un sceau signé avec SA clé n'est pas reconnu
        attacker = Journal(st, Signer(base64.b64encode(os.urandom(32)).decode()))
        st.seals.clear()
        await attacker.seal()
        r = await j.verify()
        assert ("sceau_cle_inconnue", 6) in kinds(r) and ("sceau_supprime_en_base", 6) in kinds(r)
    run(go())


def test_forged_seal_signature_detected(tmp_path):
    async def go():
        st, j = await journal(tmp_path)
        s = await j.seal()
        st.seals[0]["signature"] = base64.b64encode(b"x" * 64).decode()
        r = await j.verify()
        assert ("sceau_invalide", s["seq"]) in kinds(r)
    run(go())


def test_business_records_cross_checked(tmp_path):
    async def go():
        st, j = await journal(tmp_path, n=1)
        a = await st.create_approval({"id": "act_1", "kind": "derogation_credit", "title": "t", "payload": {},
                                      "risk": "eleve", "requested_by": "X"})
        a = await st.decide_approval("act_1", "rejetee", "Resp", "Endettement trop élevé")
        await j.record("decision.finale", "Resp", "act_1", statut="rejetee", empreinte=decision_fp(a))
        await st.create_case({"id": "dos_1", "entite": "E", "statut": "clos", "priorite": "normale",
                              "qualification": "faux_positif", "motif_cloture": "Opération justifiée", "clos_par": "A"})
        await j.record("dossier.cloture", "A", "dos_1", empreinte=case_fp(await st.get_case("dos_1")))
        assert (await j.verify())["integre"]
        st.approvals["act_1"]["status"] = "approuvee"                          # décision retournée en base
        st.cases["dos_1"]["qualification"] = "operation_justifiee"
        r = await j.verify()
        assert [x["type"] for x in r["anomalies"]] == ["decision_modifiee", "dossier_modifie"]
    run(go())


def test_concurrent_writes_keep_a_single_chain(tmp_path):
    async def go():
        st, j = await journal(tmp_path, n=0)
        await asyncio.gather(*[j.record("appel", f"u{i}", None) for i in range(50)])
        assert [e["seq"] for e in st.audit] == list(range(1, 51)) and (await j.verify())["integre"]
    run(go())


def test_signing_key_and_noop_default():
    with pytest.raises(ValueError, match="32 octets"):
        Signer(base64.b64encode(b"court").decode())
    s = Signer()
    assert s.ephemere and len(s.id) == 16
    assert run(audit.Journal().record("x")) is None                            # module testé isolément : sans effet


def test_end_to_end_journal_through_real_flows():
    """Flux réels (assistant, outil connecteur, surveillance, dossiers, décisions, document) → journal intègre ;
    puis une décision retournée en base est détectée par la vérification croisée."""
    import time

    from fastapi.testclient import TestClient

    from app import audit as audit_mod
    from app.main import S, app
    with TestClient(app) as c:
        with c.stream("POST", "/api/chat", json={"assistant": "kyc", "messages": [
                {"role": "user", "content": "Montre les alertes LCB-FT du client CL204871"}]}) as s:
            list(s.iter_lines())
        c.post("/api/documents", files={"files": ("note.txt", b"Procedure interne de test.", "text/plain")},
               data={"collection": "sovra-docs", "espace": "general"})
        ouverts = []
        for _ in range(60):                                    # la surveillance de démonstration ouvre des dossiers
            ouverts = [x for x in c.get("/api/dossiers").json()["dossiers"] if x["statut"] == "ouvert"]
            if ouverts:
                break
            time.sleep(0.5)
        d = ouverts[0]
        r = c.post(f"/api/dossiers/{d['id']}/cloture", json={"qualification": "soupcon_declare",
                                                              "motif": "Déclaration déposée auprès de la CENTIF"}).json()
        c.post(f"/api/approvals/{r['demande']['id']}/decision", json={"decision": "approuvee", "comment": "Validé par la conformité"})
        c.post("/api/audit/sceau")
        rep = c.post("/api/audit/verification").json()
        assert rep["integre"], rep["anomalies"]
        assert rep["decisions_controlees"] >= 1 and rep["dossiers_controles"] >= 1 and rep["dernier_sceau_valide"]
        types = {e["type"] for e in c.get("/api/audit/journal?limite=1000").json()["entrees"]}
        for t in ("interaction", "connecteur.appel", "alerte.creation", "dossier.ouverture", "decision.planification",
                  "decision.signature", "decision.finale", "dossier.cloture", "document.ajout"):
            assert t in types, t
        entry = next(e for e in c.get("/api/audit/journal?type=interaction").json()["entrees"])
        assert set(entry["contenu"]) >= {"empreinte_question", "empreinte_reponse"} and "CL204871" not in str(entry)
        # falsification d'une décision directement en base
        aid = r["demande"]["id"]
        S["store"].approvals[aid]["comment"] = "commentaire réécrit en base"
        rep = c.post("/api/audit/verification").json()
        assert not rep["integre"] and [a["type"] for a in rep["anomalies"]] == ["decision_modifiee"]
        keys = c.get("/api/audit/cles").json()
        assert keys["cle_courante"]["id"] == audit_mod.JOURNAL.signer.id


def test_generated_ai_act_documentation():
    from fastapi.testclient import TestClient

    from app import agents
    from app.main import S, app
    with TestClient(app) as c:
        reg = {s["id"]: s for s in c.get("/api/conformite/registre").json()["systemes"]}
        assert {"assistant-credit", "augur-credit", "augur-fraude"} <= set(reg)
        d = c.get("/api/conformite/documentation/augur-credit").json()["markdown"]
        for part in ("# Documentation technique — Scoring crédit AUGUR", "## 1. Description générale", "haut risque potentiel",
                     "## 3. Fonctionnement, contrôle humain et journalisation", "promotion_modele", "Attestation d'intégrité",
                     "Tête de chaîne", "## 4. Performances", "Équité", "## 7. Normes harmonisées", "**À compléter**",
                     "## 9. Surveillance après la mise en service"):
            assert part in d, part
        a = c.get("/api/conformite/documentation/assistant-credit").json()["markdown"]
        assert "derogation_credit" in a and "responsable puis direction" in a            # matrice (proposer_action)
        # assistant du Studio (publié) : annexe des consignes et historique issu du journal
        run(S["store"].put_object("assistant", "doc-v30", {**agents.validate_custom(
            {"id": "doc-v30", "name": "Assistant doc", "prompt": "Tu aides à retrouver les procédures internes.",
             "tools": ["rechercher_documents"], "roles": ["sovra-user"]}, ["sovra-user"]), "version": 1}))
        s = c.get("/api/conformite/documentation/assistant-doc-v30").json()["markdown"]
        assert "Annexe A" in s and "Tu aides à retrouver" in s and "Studio" in s
        full = c.get("/api/conformite/documentation").json()
        assert full["systemes"] >= 10 and full["markdown"].count("# Documentation technique") == full["systemes"]
        assert c.get("/api/conformite/documentation/inconnu").status_code == 404
        assert any(e["type"] == "conformite.documentation" for e in c.get("/api/audit/journal?type=conformite.documentation").json()["entrees"])


def test_independent_verifier_on_real_export(tmp_path):
    """L'outil remis aux auditeurs (sans code SOVRA) valide l'export intact et détecte les falsifications."""
    import subprocess
    import sys
    from pathlib import Path

    from fastapi.testclient import TestClient

    from app import audit as audit_mod
    from app.main import app
    tool = Path(__file__).resolve().parents[3] / "tools/verifier_audit.py"
    with TestClient(app) as c:
        for i in range(5):
            run(audit_mod.record("test.export", f"u{i}", None))
        c.post("/api/audit/sceau")
        j, s = tmp_path / "journal.jsonl", tmp_path / "sceaux.jsonl"
        j.write_text(c.get("/api/audit/export").text)
        s.write_text(c.get("/api/audit/sceaux").text)
        key = c.get("/api/audit/cles").json()["cle_courante"]["publique"]

    def verify(*extra):
        return subprocess.run([sys.executable, str(tool), str(j), "--sceaux", str(s), *extra], capture_output=True, text=True)
    ok = verify("--cle", key)
    assert ok.returncode == 0 and "INTÈGRE" in ok.stdout, ok.stdout + ok.stderr
    nokey = verify()                                                     # sans la clé de l'auditeur : sceau non reconnu
    assert nokey.returncode == 2 and "non reconnu" in nokey.stdout
    lines = j.read_text().splitlines()
    e = json.loads(lines[1])
    e["canon"] = e["canon"].replace('"type":', '"type": ', 1)          # une espace ajoutée suffit
    j.write_text("\n".join([lines[0], json.dumps(e, ensure_ascii=False), *lines[2:]]) + "\n")
    bad = verify("--cle", key)
    assert bad.returncode == 2 and "maillon 2 : contenu modifié" in bad.stdout
