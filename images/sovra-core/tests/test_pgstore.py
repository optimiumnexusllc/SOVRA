"""Le même scénario de persistance est joué sur la mémoire ET sur un vrai PostgreSQL 16 (si disponible).

Le serveur est lancé dans un répertoire temporaire (initdb + pg_ctl), sous un utilisateur non root.
"""
import asyncio
import glob
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

import pytest

from app.store import MemStore, PgStore, new_id

BIN = sorted(glob.glob("/usr/lib/postgresql/*/bin"))
BIN = BIN[-1] if BIN else (os.path.dirname(shutil.which("initdb")) if shutil.which("initdb") else None)


def _run(cmd, user):
    if os.geteuid() == 0:
        cmd = ["runuser", "-u", user, "--", *cmd]
    subprocess.run(cmd, check=True, capture_output=True)


@pytest.fixture(scope="module")
def pg_dsn():
    if not BIN:
        if os.environ.get("SOVRA_EXIGER_PG") == "1":  # CI : le stockage de production n'est jamais « sauté »
            pytest.fail("PostgreSQL exigé (SOVRA_EXIGER_PG=1) mais introuvable")
        pytest.skip("PostgreSQL non installé")
    user = "pgtest" if os.geteuid() == 0 else os.environ.get("USER", "postgres")
    d = Path(tempfile.mkdtemp(prefix="sovra-pg-"))  # hors du répertoire privé de pytest (utilisateur non root)
    os.chmod(d, 0o777)
    data = d / "data"
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    _run([f"{BIN}/initdb", "-D", str(data), "-U", "sovra", "--auth=trust", "-E", "UTF8"], user)
    _run([f"{BIN}/pg_ctl", "-D", str(data), "-o", f"-p {port} -k {d} -c listen_addresses=127.0.0.1", "-l",
          str(d / "log"), "-w", "start"], user)
    subprocess.run([f"{BIN}/createdb", "-h", "127.0.0.1", "-p", str(port), "-U", "sovra", "sovra"], check=True)
    yield f"postgresql://sovra@127.0.0.1:{port}/sovra"
    _run([f"{BIN}/pg_ctl", "-D", str(data), "-m", "fast", "stop"], user)
    shutil.rmtree(d, ignore_errors=True)


@pytest.fixture(params=["memoire", "postgresql"])
def store(request):
    if request.param == "memoire":
        return MemStore()
    return PgStore(request.getfixturevalue("pg_dsn"))


def test_full_persistence_scenario(store):
    async def go():
        await store.init()
        tag = uuid.uuid4().hex[:6]
        # Documents + recherche plein texte française (racinisation : « bénéficiaires » ↔ « bénéficiaire »)
        doc = f"doc_{tag}"
        await store.add_document({"id": doc, "collection": f"c{tag}", "espace": "general", "titre": "KYC",
                                  "source": "kyc.md", "chunks": 2})
        await store.add_chunks([
            {"id": f"{tag}-1", "doc_id": doc, "collection": f"c{tag}", "espace": "general", "section": "Pro",
             "titre": "KYC", "ord": 0, "text": "Le conseiller demande la liste des bénéficiaires effectifs."},
            {"id": f"{tag}-2", "doc_id": doc, "collection": f"c{tag}", "espace": "conformite", "section": "LCB",
             "titre": "KYC", "ord": 1, "text": "Déclaration de soupçon transmise par le responsable."}])
        hits = await store.lexical_search(f"c{tag}", "bénéficiaire effectif", 5, ["general"])
        assert [h[0] for h in hits] == [f"{tag}-1"]
        assert await store.lexical_search(f"c{tag}", "soupçon", 5, ["general"]) == []   # habilitation respectée
        assert any(c["name"] == f"c{tag}" for c in await store.collections())
        # Jobs
        jid = new_id("job_")
        await store.create_job({"id": jid, "filename": "a.pdf", "collection": "x", "espace": "general",
                                "status": "en_file", "progress": 0, "message": "", "created_by": "t"})
        await store.update_job(jid, status="termine", progress=100)
        assert next(j for j in await store.list_jobs() if j["id"] == jid)["status"] == "termine"
        # Décisions quatre yeux (payload JSONB)
        a = await store.create_approval({"id": new_id("act_"), "kind": "autre", "title": "T", "summary": "S",
                                         "payload": {"montant": 12.5, "liste": [1, 2]}, "risk": "eleve",
                                         "requested_by": "agent", "assistant": "kyc"})
        assert a["payload"]["liste"] == [1, 2] and a["status"] == "en_attente"
        d = await store.decide_approval(a["id"], "approuvee", "Chef", "ok")
        assert d["status"] == "approuvee" and d["decided_by"] == "Chef"
        # Alertes : unicité (source, référence)
        al = {"id": new_id("al_"), "source": "swift", "reference": f"R{tag}", "score": 0.9, "niveau": "critique",
              "motifs": ["fractionnement"], "details": {"montant_eur": 9900}}
        assert (await store.add_alert(al))["motifs"] == ["fractionnement"]
        assert await store.add_alert({**al, "id": new_id("al_")}) is None
        up = await store.update_alert(al["id"], statut="close", commentaire="vérifié", traite_par="X")
        assert up["statut"] == "close"
        # Interactions, avis, statistiques
        await store.log_interaction({"id": new_id("it_"), "user_id": "u1", "assistant": "kyc", "question": "q",
                                     "latency_ms": 1200, "sources": 2, "tools": 1, "status": "verifie"})
        await store.add_feedback({"interaction_id": "x", "rating": 1, "user_id": "u1"})
        u = await store.usage(1)
        assert u["verification"]["verifie"] >= 1 and u["aujourdhui"] >= 1
        await store.log_connector_call({"connecteur": "swift", "operation": "mt", "utilisateur": "u", "duree_ms": 5,
                                        "lignes": 3, "erreur": None})
        assert (await store.connector_stats())["swift"]["appels_24h"] >= 1
        # Évaluations (résultats JSONB)
        rid = new_id("eval_")
        await store.create_eval_run({"id": rid, "statut": "en_cours", "progression": 0, "total": 0})
        await store.update_eval_run(rid, statut="termine", score=0.9, resultats=[{"id": "c1", "score": 0.9}])
        assert next(r for r in await store.list_eval_runs() if r["id"] == rid)["resultats"][0]["id"] == "c1"
        # Journal d'audit
        dt = __import__("datetime")  # fenêtre la veille → le lendemain : indépendant de l'heure et du fuseau du test
        d1, d2 = (dt.date.today() - dt.timedelta(days=1)).isoformat(), (dt.date.today() + dt.timedelta(days=1)).isoformat()
        for kind in ("interactions", "decisions", "connecteurs", "alertes"):
            assert await store.audit_rows(kind, d1, d2), kind
        # Objets génériques (studio, missions, traces) : création, mise à jour, propriétaire conservé, filtre
        oid = new_id("mis_")
        await store.put_object("mission", oid, {"statut": "en_cours", "etapes": [{"id": "a"}]}, owner="alice")
        o = await store.put_object("mission", oid, {"statut": "terminee", "etapes": [{"id": "a"}]}, owner="bob")
        assert o["statut"] == "terminee" and o["owner"] == "alice" and o["id"] == oid and o["etapes"][0]["id"] == "a"
        assert oid in {x["id"] for x in await store.list_objects("mission", 10, owner="alice")}
        assert oid not in {x["id"] for x in await store.list_objects("mission", 10, owner="bob")}
        assert await store.delete_object("mission", oid) and not await store.delete_object("mission", oid)
        assert await store.get_object("mission", oid) is None
        # Suppression en cascade
        await store.delete_document(doc)
        assert await store.lexical_search(f"c{tag}", "bénéficiaire", 5, None) == []
    asyncio.run(go())


def test_case_management_persistence(store):
    """Dossiers d'enquête : même comportement en mémoire et sur PostgreSQL réel (dates, JSONB, filtres, étiquettes)."""
    from app.cases import Cases

    async def go():
        await store.init()
        await store.init()   # schéma idempotent (mise à niveau d'une base existante : ALTER … IF NOT EXISTS)
        cases = Cases(store)
        tag = new_id()
        ent = f"Entité {tag}"
        a1 = await store.add_alert({"id": new_id("al_"), "source": "s", "reference": f"P1{tag}", "score": 0.8,
                                    "niveau": "élevé", "motifs": ["fractionnement : 3 opérations"], "details": {"operation": {"montant": 9800}}})
        case, new, _ = await cases.attach(a1, ent, 9800.0)
        assert new and case["priorite"] == "élevée" and case["entite"] == ent
        a2 = await store.add_alert({"id": new_id("al_"), "source": "s", "reference": f"P2{tag}", "score": 0.95,
                                    "niveau": "critique", "motifs": ["correspondance listes de sanctions : X"], "details": {}})
        case2, new2, crit = await cases.attach(a2, ent, 100.0)
        assert not new2 and crit and case2["id"] == case["id"] and case2["nb_alertes"] == 2 and case2["montant_total"] == 9900.0
        assert str(case2["echeance"]) < str(case["echeance"])            # escalade : échéance rapprochée
        assert [c["id"] for c in await store.list_cases(statut="ouvert,en_instruction", entite=ent)] == [case["id"]]
        await cases.assign(case["id"], "Analyste A", "Analyste A")
        await cases.comment(case["id"], "Contact avec le client", "Analyste A")
        c, demand = await cases.request_closure(case["id"], "fraude_confirmee", "Fraude confirmée par le titulaire",
                                                {"name": "Analyste A"})
        await cases.on_decision({**demand, "status": "approuvee", "decided_by": "Conformité B"})
        final = await store.get_case(case["id"])
        assert final["statut"] == "clos" and final["clos_par"] == "Conformité B" and final["clos_le"]
        labels = {a["reference"]: a["qualification"] for a in await store.alerts_for_case(case["id"])}
        assert labels == {f"P1{tag}": "fraude_confirmee", f"P2{tag}": "fraude_confirmee"}
        ev = await store.list_case_events(case["id"])
        assert [e["type"] for e in ev] == ["ouverture", "alerte", "affectation", "commentaire", "demande_cloture", "cloture"]
        assert ev[1]["contenu"]["escalade"] == "critique"
        assert any(q["reference"] == f"P1{tag}" for q in await store.qualified_alerts())
        k = await cases.indicators()
        assert k["delai_moyen_cloture_h"] is not None and k["precision_regles"]["sanctions"]["confirmees"] >= 1
        assert "Fraude confirmée" in await cases.report(case["id"])
    asyncio.run(go())


def test_decision_circuit_persistence(store):
    """Circuit de décision : planification, signatures avec contrôle de concurrence (égalité JSONB), escalade,
    événements — identique en mémoire et sur PostgreSQL réel, y compris sur une base mise à niveau."""
    from datetime import datetime, timedelta, timezone

    from app.decisions import DecisionError, Decisions

    async def go():
        await store.init()
        await store.init()
        d = Decisions(store)
        a = await store.create_approval({"id": new_id("act_"), "kind": "derogation_credit", "title": "Dérogation",
                                         "summary": "s", "payload": {"montant": 2_000_000, "devise": "EUR"},
                                         "risk": "eleve", "requested_by": "Assistant"})
        assert a.get("signatures") is None                             # demande « ancienne » : planification paresseuse
        a = await d.ensure(a)
        assert [s["roles"] for s in a["signatures"]] == [["responsable"], ["direction"]] and a["montant_ref"] == 2_000_000
        assert (await d.ensure(a))["signatures"] == a["signatures"]     # idempotent
        stale = a["signatures"]
        r = await d.sign(a["id"], {"name": "Resp", "roles": ["responsable"]}, "approuvee", "Accord motivé")
        assert r["signatures_faites"] == 1
        assert await store.update_approval_if(a["id"], stale, niveau_escalade=9) is None     # CAS refusé
        with pytest.raises(DecisionError, match="Signature attendue : direction"):
            await d.sign(a["id"], {"name": "Autre resp", "roles": ["responsable"]}, "approuvee", "Accord motivé")
        r = await d.sign(a["id"], {"name": "Dir", "roles": ["direction"]}, "approuvee", "Accord direction")
        assert r["status"] == "approuvee" and r["decided_by"] == "Dir"
        assert [e["type"] for e in await store.list_approval_events(a["id"])] == \
            ["planification", "signature", "signature", "decision"]
        # escalade d'une demande échue
        b = await store.create_approval({"id": new_id("act_"), "kind": "mise_a_jour_kyc", "title": "KYC", "summary": "",
                                         "payload": {}, "risk": "eleve", "requested_by": "Assistant"})
        b = await d.ensure(b)
        await store.update_approval_if(b["id"], b["signatures"],
                                       echeance=datetime.now(timezone.utc) - timedelta(hours=1))
        assert await d.escalate_due() >= 1
        b = await store.get_approval(b["id"])
        assert b["niveau_escalade"] == 1 and d.eligibility(b, {"name": "R", "roles": ["responsable"]})[0]
    asyncio.run(go())


def test_studio_lifecycle_persistence(store):
    """Studio sur stockage réel : brouillon, cas, essai (structure imbriquée), demande, publication, journal."""
    from app.studio import Studio, cases_fingerprint, fingerprint

    async def go():
        await store.init()
        st = Studio(store, runner=None)
        aid = f"pg-{new_id()}"
        admin = {"name": "Admin", "roles": ["sovra-admin"]}
        spec = {"name": "Assistant PG", "prompt": "Tu aides les équipes à retrouver les procédures internes.",
                "tools": ["rechercher_documents"], "roles": ["sovra-user"]}
        v = await st.save_draft(aid, spec, admin)
        assert v["statut"] == "brouillon"
        cas = [{"question": f"Question numéro {i}", "attendu": {"contient": ["x"]}} for i in range(3)]
        await st.set_cases(aid, cas, admin)
        o = await st.get(aid)
        o["essais"] = [{"id": "essai_pg", "le": "2026-11-28T10:00:00+00:00", "par": "Admin", "empreinte": fingerprint(o["brouillon"]),
                        "empreinte_cas": cases_fingerprint(o["cas"]), "score": 0.9, "garde_fous_ok": True, "erreur": None,
                        "resultats": [{"id": "cas-1", "criteres": {"contenu": True}, "score": 1.0}]}]
        await st._save(o, "Admin", "resultats", "score 0.9")
        assert st.view(await st.get(aid))["controles"]["conforme"]
        a = await st.request_publication(aid, "mise en service", admin)
        assert (await st.get(aid))["statut"] == "en_validation"
        await st.on_decision({**a, "status": "approuvee", "decided_by": "Conformité"})
        v = st.view(await st.get(aid))
        assert v["statut"] == "publie" and v["publiee"]["version"] == 1 and v["publiee"]["valide_par"] == "Conformité"
        assert [e["type"] for e in v["journal"]][:2] == ["publication", "demande_publication"]
        assert v["dernier_essai"]["resultats"][0]["criteres"] == {"contenu": True}
    asyncio.run(go())


def test_audit_journal_on_real_postgres(store, tmp_path):
    """PostgreSQL réel : écritures concurrentes sérialisées (verrou), déclencheur « ajout seul », et falsification
    par un administrateur de la base (déclencheur désactivé) détectée par la vérification."""
    import base64
    import os

    from app.audit import Journal, Signer

    async def go():
        await store.init()
        await store.init()
        j = Journal(store, Signer(base64.b64encode(os.urandom(32)).decode()), seal_file=tmp_path / "s.jsonl")
        base = (await store.audit_head() or {"seq": 0})["seq"]
        await asyncio.gather(*[j.record("appel", f"u{i}", f"obj{i}", empreinte=str(i)) for i in range(40)])
        rows = await store.list_audit(after_seq=base, limit=1000)
        assert [r["seq"] for r in rows] == list(range(base + 1, base + 41))
        await j.seal()
        r = await j.verify()
        assert r["integre"], r["anomalies"]
        if not hasattr(store, "pool"):
            return
        target = base + 10
        for sql in ("UPDATE core_audit SET acteur='x' WHERE seq=$1", "DELETE FROM core_audit WHERE seq=$1"):
            with pytest.raises(Exception, match="ajout seul"):
                await store.pool.execute(sql, target)
        with pytest.raises(Exception, match="ajout seul"):
            await store.pool.execute("TRUNCATE core_audit")
        # administrateur de la base : désactive le déclencheur et falsifie une entrée scellée
        async with store.pool.acquire() as c:
            await c.execute("ALTER TABLE core_audit DISABLE TRIGGER core_audit_immuable")
            n = await c.execute("UPDATE core_audit SET canon=replace(canon, '\"appel\"', '\"falsifie\"') WHERE seq=$1", target)
            assert n == "UPDATE 1"
            await c.execute("ALTER TABLE core_audit ENABLE TRIGGER core_audit_immuable")
        r = await j.verify()
        assert not r["integre"] and ("contenu_modifie", target) in [(a["type"], a["seq"]) for a in r["anomalies"]]
    asyncio.run(go())


def test_documents_lease_and_retention(store):
    """v3.6 : seuls les documents « prêts » sont cherchables, bail exclusif atomique, purge par durée."""
    async def go():
        await store.init()
        tag = uuid.uuid4().hex[:6]
        coll = f"c{tag}"
        for did, status, mot in ((f"d1{tag}", "pret", "bareme"), (f"d2{tag}", "quarantaine", "bareme"),
                                 (f"d3{tag}", "remplace", "bareme")):
            await store.add_document({"id": did, "collection": coll, "espace": "general", "titre": did,
                                      "status": "indexation", "sha256": tag, "version": 2, "remplace": "x"})
            await store.add_chunks([{"id": f"{did}-0", "doc_id": did, "collection": coll, "espace": "general",
                                     "section": "", "titre": did, "ord": 0, "text": f"Le {mot} des frais de tenue"}])
            await store.update_document(did, status=status)
        hits = await store.lexical_search(coll, "barème des frais", 10)
        assert [h[2]["doc_id"] for h in hits] == [f"d1{tag}"]  # ni quarantaine ni version remplacée
        assert [c["id"] for c in await store.chunks_of(f"d2{tag}")] == [f"d2{tag}-0"]
        await store.retire_chunks(f"d2{tag}")
        assert await store.chunks_of(f"d2{tag}") == []
        d1 = next(d for d in await store.list_documents(coll) if d["id"] == f"d1{tag}")
        assert d1["sha256"] == tag and d1["version"] == 2 and d1["remplace"] == "x"
        assert next(c for c in await store.collections() if c["name"] == coll)["documents"] == 1

        mid = f"mis{tag}"
        await store.put_object("mission", mid, {"statut": "en_cours"})
        res = await asyncio.gather(*[store.claim_object("mission", mid, f"inst{i}", 60) for i in range(8)])
        assert sum(res) == 1  # une seule instance gagne, même en concurrence
        winner = f"inst{res.index(True)}"
        assert await store.claim_object("mission", mid, winner, 60)
        assert not await store.claim_object("mission", mid, "autre", 60)
        o = await store.get_object("mission", mid)
        await store.put_object("mission", mid, {**{k: v for k, v in o.items() if k not in (
            "id", "owner", "created_at", "updated_at")}, "bail": {"instance": winner, "expire": "2000-01-01T00:00:00+00:00"}})
        assert await store.claim_object("mission", mid, "autre", 60)
        await store.put_object("mission", mid, {"statut": "terminee", "bail": None})
        assert not await store.claim_object("mission", mid, "autre", 60)
        eid = f"env{tag}"  # envois de notifications : même bail exclusif, sur l'état « a_envoyer »
        await store.put_object("envoi", eid, {"statut": "a_envoyer"})
        res = await asyncio.gather(*[store.claim_object("envoi", eid, f"i{i}", 60, statut="a_envoyer") for i in range(6)])
        assert sum(res) == 1 and not await store.claim_object("envoi", eid, "i9", 60)

        await store.put_object("conversation", f"cv{tag}", {"messages": []}, owner="u1")
        assert await store.purge_objects("conversation", "2000-01-01T00:00:00+00:00") == 0
        assert await store.purge_objects("conversation", "2999-01-01T00:00:00+00:00") >= 1
        assert await store.get_object("conversation", f"cv{tag}") is None
    asyncio.run(go())


def test_connector_quality_and_quota_keys(store):
    """v3.7 : complétude des appels (dérive), clés consultées (quota), colonnes de rétablissement de document."""
    async def go():
        await store.init()
        tag = uuid.uuid4().hex[:6]
        for i in range(4):
            await store.log_connector_call({"connecteur": f"cx{tag}", "operation": "op", "utilisateur": f"u{tag}",
                                            "duree_ms": 10 * (i + 1), "lignes": 1, "erreur": None,
                                            "completude": 0.5, "cle": f"k{i % 3}"})
        await store.log_connector_call({"connecteur": f"cx{tag}", "operation": "op", "utilisateur": f"u{tag}",
                                        "duree_ms": 5, "lignes": 0, "erreur": "refus", "completude": None, "cle": "kx"})
        st = (await store.connector_stats())[f"cx{tag}"]
        assert st["appels_24h"] == 5 and st["erreurs_24h"] == 1 and st["completude_24h"] == 0.5 and not st["derive"]
        assert await store.distinct_keys(f"u{tag}", 3600) == {"k0", "k1", "k2"}  # les appels en erreur ne comptent pas
        await store.add_document({"id": f"d{tag}", "collection": "c", "espace": "general", "titre": "t"})
        await store.update_document(f"d{tag}", retablissement_demande="act_1", retabli_par="X")
        d = next(x for x in await store.list_documents("c") if x["id"] == f"d{tag}")
        assert d["retablissement_demande"] == "act_1" and d["retabli_par"] == "X"
    asyncio.run(go())


def test_slo_counts_and_originals(store):
    """v3.8 : indicateurs des objectifs de service (mêmes définitions en mémoire et en SQL), fichiers d'origine."""
    async def go():
        from app import slo
        await store.init()
        before = await store.sli_counts(slo.objectifs(), slo.FENETRES)
        tag = uuid.uuid4().hex[:6]
        for i, st_ in enumerate(["verifie", "verifie", "a_verifier", "erreur"]):
            await store.log_interaction({"id": f"s{tag}{i}", "user_id": "u", "assistant": "a", "question": "q",
                                         "latency_ms": 20000 if i == 1 else 1000, "status": st_})
        after = await store.sli_counts(slo.objectifs(), slo.FENETRES)

        def d(k, w="1h"):
            return tuple(a - b for a, b in zip(after[k][w], before[k][w]))
        assert d("reponses_abouties") == (3, 4)
        assert d("latence_reponses") == (2, 3)  # erreurs exclues du périmètre ; une réponse à 20 s
        assert d("reponses_verifiees") == (2, 3)
        raw = f"original {tag}".encode()
        await store.put_original(f"sha{tag}", raw)
        await store.put_original(f"sha{tag}", b"autre")  # même empreinte : jamais écrasé
        assert await store.get_original(f"sha{tag}") == raw and await store.get_original("absent") is None
        await store.put_original(f"z{tag}", b"zz", 10, True, "s3", 2)  # 3.9 : métadonnées (compression, stockage)
        assert await store.get_original_meta(f"z{tag}") == {"octets": 10, "compresse": True, "stockage": "s3",
                                                             "octets_stockes": 2}
        st0 = await store.originals_stats()
        await store.delete_original(f"z{tag}")
        assert await store.get_original_meta(f"z{tag}") is None and (await store.originals_stats())["nombre"] == st0["nombre"] - 1
        assert f"sha{tag}" in await store.list_originals("base", 100000)  # 3.10 : migration vers S3
        b0 = (await store.originals_stats())["octets_en_base"]
        await store.mark_original_moved(f"sha{tag}", "s3")
        assert await store.get_original(f"sha{tag}") == b"" and (await store.get_original_meta(f"sha{tag}"))["stockage"] == "s3"
        assert f"sha{tag}" not in await store.list_originals("base", 100000)
        assert (await store.originals_stats())["octets_en_base"] == b0 - len(raw)
    asyncio.run(go())


# ── Retour arrière sans perte de données : migrations additives et ancien code sur la base actuelle ──────────
def test_schema_migrations_are_additive():
    """Condition d'un retour arrière SANS restauration de la base : jamais de suppression, de renommage, de
    changement de type ni de contrainte NOT NULL ajoutée à une colonne existante."""
    import re
    from app import store as s
    sql = re.sub(r"--[^\n]*", "", s.SCHEMA).upper()
    for bad in (r"DROP\s+TABLE", r"DROP\s+COLUMN", r"\bRENAME\b", r"ALTER\s+COLUMN\s+\w+\s+(SET\s+DATA\s+)?TYPE",
                r"SET\s+NOT\s+NULL", r"(?<!BEFORE )TRUNCATE\s+(?!ON\b)\w"):
        assert not re.search(bad, sql), bad
    for m in re.finditer(r"ADD\s+COLUMN[^;]*", sql):
        assert "NOT NULL" not in m.group(0) or "DEFAULT" in m.group(0), m.group(0)
    drops = re.findall(r"DROP\s+(\w+)", sql)
    assert set(drops) <= {"TRIGGER"}, drops  # seuls des déclencheurs, recréés aussitôt


@pytest.mark.parametrize("old", ["3.6.0", "3.7.0"])
def test_previous_versions_run_on_the_current_database(pg_dsn, tmp_path, old):
    """Après une mise à jour puis un retour arrière, l'ANCIEN code tourne sur la base migrée, sans rien perdre."""
    import importlib
    import tarfile
    pkg = Path(__file__).resolve().parents[3] / "dist" / f"sovra-{old}.tar.gz"
    if not pkg.exists():
        pytest.skip(f"paquet {old} absent")
    name = "app_v" + old.replace(".", "_")
    dest = tmp_path / name
    dest.mkdir()
    with tarfile.open(pkg) as t:
        for m in t.getmembers():
            if m.name.startswith("./images/sovra-core/app/") and m.name.count("/") == 4 and m.name.endswith(".py"):
                m.name = Path(m.name).name
                t.extract(m, dest, filter="data")
    sys.path.insert(0, str(tmp_path))
    try:
        old_store = importlib.import_module(f"{name}.store")
    finally:
        sys.path.remove(str(tmp_path))

    async def go():
        cur = PgStore(pg_dsn)
        await cur.init()  # schéma actuel (3.8)
        tag = uuid.uuid4().hex[:6]
        await cur.add_document({"id": f"n{tag}", "collection": "c", "espace": "general", "titre": "écrit en 3.8",
                                "sha256": "x", "version": 2})
        o = old_store.PgStore(pg_dsn)
        await o.init()  # l'ancien schéma se rejoue sur la base actuelle sans erreur
        await o.add_document({"id": f"o{tag}", "collection": "c", "espace": "general", "titre": f"écrit en {old}"})
        assert {f"n{tag}", f"o{tag}"} <= {d["id"] for d in await o.list_documents("c")}
        await o.put_object("mission", f"m{tag}", {"statut": "en_cours"})
        await o.log_interaction({"id": f"i{tag}", "user_id": "u", "assistant": "a", "question": "q", "status": "ok"})
        a = await o.create_approval({"id": f"a{tag}", "kind": "x", "title": "t", "payload": {}})
        assert a["status"] == "en_attente"
        # et la version actuelle relit ce que l'ancienne a écrit
        assert next(d for d in await cur.list_documents("c") if d["id"] == f"o{tag}")["status"] == "pret"
        assert (await cur.get_object("mission", f"m{tag}"))["statut"] == "en_cours"
        assert (await cur.get_approval(f"a{tag}"))["kind"] == "x"
    asyncio.run(go())


def test_une_seule_instance_de_traitement(pg_dsn):
    """Deux processus (workers, réplicas) : un seul obtient le rôle de traitement (scellement de l'audit,
    surveillance, envois) ; à son arrêt, l'autre le reprend. Constaté en recette : deux workers scellaient
    chacun la même tête de chaîne, d'où une anomalie « sceau supprimé en base » au redémarrage suivant."""
    async def go():
        a, b = PgStore(pg_dsn), PgStore(pg_dsn)
        await a.init()
        await b.init()
        assert await a.prendre_role_traitement() is True
        assert await b.prendre_role_traitement() is False
        assert await a.prendre_role_traitement() is True  # le détenteur le garde
        await a.pool.release(a._conn_traitement)
        await a.pool.close()  # l'instance de traitement s'arrête : PostgreSQL libère le verrou
        assert await b.prendre_role_traitement() is True
        await b.pool.release(b._conn_traitement)
        await b.pool.close()
        assert await MemStore().prendre_role_traitement() is True
    asyncio.run(go())


def test_revue_330_sur_postgresql(store, monkeypatch):
    """Revue 3.30, sur le stockage de PRODUCTION : demandes en attente sans limite cachée (escalade), identifiant
    stable du demandeur, export d'audit cloisonné par filiale, question chiffrée avec la clé de sa filiale."""
    import asyncio
    import os
    from app import coffre, groupe
    from app.store import _ouvrir_texte

    async def go():
        await store.init()
        tag = uuid.uuid4().hex[:6]
        for i in range(205):
            await store.create_approval({"id": f"act_{tag}_{i}", "kind": "autre", "title": "T", "summary": "",
                                         "payload": {}, "risk": "faible", "requested_by": "x",
                                         "requested_by_id": "id-x"})
        mine = [a for a in await store.list_approvals("en_attente") if a["id"].startswith(f"act_{tag}_")]
        assert len(mine) == 205 and mine[0]["requested_by_id"] == "id-x"   # plus de LIMIT 200 implicite
        assert len(await store.list_approvals(limit=10)) == 10
        groupe.configurer({"actif": True, "siege": "ci", "filiales": {"ci": {}, "sn": {}}})
        monkeypatch.setattr(coffre, "COFFRE", coffre.Coffre(cles={"sn": [os.urandom(32)]}))
        try:
            jeton = groupe.FILIALE.set("sn")
            try:
                await store.log_interaction({"id": f"it_{tag}", "user_id": "u", "assistant": "kyc",
                                             "question": f"question confidentielle {tag}", "latency_ms": 1,
                                             "sources": 0, "tools": 0, "status": "ok"})
            finally:
                groupe.FILIALE.reset(jeton)
            brut = (await store.pool.fetchval("SELECT question FROM core_interactions WHERE id=$1", f"it_{tag}")
                    if hasattr(store, "pool") else next(i["question"] for i in store.interactions if i["id"] == f"it_{tag}"))
            assert tag not in brut and _ouvrir_texte(brut) == f"question confidentielle {tag}"
            jour = __import__("datetime").date.today().isoformat()
            sn = await store.audit_rows("interactions", jour, jour, filiale="sn")
            ci = await store.audit_rows("interactions", jour, jour, filiale="ci")
            assert any(r["id"] == f"it_{tag}" and tag in r["question"] for r in sn)
            assert not any(r["id"] == f"it_{tag}" for r in ci)
        finally:
            groupe.configurer(None)
    asyncio.run(go())


def test_instance_elue_detecte_la_perte_de_son_verrou(pg_dsn):
    """3.31 : connexion de l'instance élue coupée (redémarrage ou bascule de PostgreSQL) → elle le SAIT (vigie),
    pendant qu'une autre reprend le rôle ; elle peut ensuite redevenir candidate sans erreur."""
    import asyncio

    async def go():
        a, b = PgStore(pg_dsn), PgStore(pg_dsn)
        await a.init()
        await b.init()
        assert await a.prendre_role_traitement() and await a.toujours_elu()
        pid = await a._conn_traitement.fetchval("SELECT pg_backend_pid()")
        await b.pool.execute("SELECT pg_terminate_backend($1)", pid)       # coupure de la session de A
        await asyncio.sleep(0.3)
        assert await a.toujours_elu() is False                              # A se sait déchue
        assert await b.prendre_role_traitement() is True                   # B reprend le rôle
        assert await a.prendre_role_traitement() is False                  # A redevient candidate, sans exception
        for s in (a, b):
            await s._liberer_conn_traitement()
            await s.pool.close()
        assert await MemStore().toujours_elu() is True
    asyncio.run(go())
