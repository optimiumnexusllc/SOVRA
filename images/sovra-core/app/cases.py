"""SOVRA Core — dossiers d'enquête (fraude / LCB-FT).

Regroupe les alertes de surveillance par entité (donneur, compte, carte) dans un dossier unique tant qu'il est
ouvert ; calcule priorité et échéance de traitement ; trace chaque fait dans une chronologie en ajout seul ;
encadre la clôture : qualification + motif obligatoires, validation à quatre yeux par la conformité pour les
dossiers sensibles. Les qualifications deviennent les étiquettes des alertes : cible d'apprentissage AUGUR
(requête type fraude_confirmee.sql) et mesure de la précision de chaque règle de surveillance.
"""
from datetime import datetime, timedelta, timezone

from . import audit
from .store import new_id

STATUTS = ("ouvert", "en_instruction", "validation_cloture", "clos")
OUVERTS = "ouvert,en_instruction,validation_cloture"
QUALIFICATIONS = {
    "fraude_confirmee": "Fraude confirmée",
    "soupcon_declare": "Soupçon déclaré (déclaration de soupçon déposée)",
    "faux_positif": "Faux positif",
    "operation_justifiee": "Opération justifiée (pièces probantes)",
}
QUALIF_SENSIBLES = {"fraude_confirmee", "soupcon_declare"}
DELAIS_H = {"critique": 24, "élevée": 72, "normale": 168}
ORDRE_PRIORITE = {"normale": 0, "élevée": 1, "critique": 2}


LIBELLES_STATUT = {"ouvert": "ouvert", "en_instruction": "en instruction", "validation_cloture": "en validation de clôture",
                   "clos": "clos"}


MISSION = {"lancée": "lancée", "en_cours": "en cours", "en_attente_validation": "en attente de validation",
           "terminee": "terminée", "arretee": "arrêtée", "annulee": "annulée", "budget_depasse": "budget dépassé",
           "erreur": "en erreur"}


def euros(v):
    return f"{v:,.2f}".replace(",", " ").replace(".", ",") + " €"


def proba(s):
    return "> 99\u00a0%" if s >= 0.995 else f"{s:.0%}".replace("%", "\u00a0%")


def now():
    return datetime.now(timezone.utc)


def rule_of(motif):
    m = str(motif).lower()
    return "sanctions" if "sanction" in m else "fractionnement" if "fractionnement" in m else "score de fraude"


class CaseError(Exception):
    pass


class Cases:
    def __init__(self, store, cfg=None, seuil_eleve=0.75):
        cfg = cfg or {}
        self.store, self.seuil_eleve = store, seuil_eleve
        self.delais = {**DELAIS_H, **(cfg.get("delais_h") or {})}

    # ── Priorité ─────────────────────────────────────────────────────────────
    def priority(self, case, alert=None, sanctions=False, antecedents=0):
        score = max(case.get("score_max") or 0, (alert or {}).get("score") or 0)
        if sanctions or score >= 0.9:
            p = "critique"
        elif score >= self.seuil_eleve or (case.get("nb_alertes") or 0) >= 3 or antecedents:
            p = "élevée"
        else:
            p = "normale"
        cur = case.get("priorite") or "normale"
        return p if ORDRE_PRIORITE[p] > ORDRE_PRIORITE[cur] else cur  # une priorité ne redescend jamais seule

    # ── Chronologie + journal d'audit (point d'entrée unique) ────────────────
    async def event(self, cid, type_, auteur, contenu=None):
        e = await self.store.add_case_event(cid, type_, auteur, contenu)
        if type_ == "cloture":  # empreinte de l'enregistrement métier : contrôle croisé à la vérification
            await audit.record("dossier.cloture", auteur, cid, empreinte=audit.case_fp(await self.store.get_case(cid)))
        else:
            await audit.record(f"dossier.{type_}", auteur, cid, empreinte=audit.fp(contenu or {}))
        return e

    # ── Rattachement d'une alerte (appelé par la surveillance) ───────────────
    async def attach(self, alert, entite, montant_eur=0.0, sanctions=False):
        """Rattache l'alerte au dossier ouvert de l'entité, ou ouvre un dossier.
        Renvoie (dossier, nouveau, passé_en_critique)."""
        entite = str(entite or "inconnu")[:200]
        from . import groupe
        fil = groupe.courante()  # un même client dans deux filiales : deux dossiers, jamais fusionnés
        opened = await self.store.list_cases(statut=OUVERTS, entite=entite, limit=1, filiale=fil)
        if opened:
            case = opened[0]
            nb = (case.get("nb_alertes") or 0) + 1
            prio = self.priority({**case, "nb_alertes": nb}, alert, sanctions, case.get("antecedents") or 0)
            upd = {"nb_alertes": nb, "montant_total": round((case.get("montant_total") or 0) + montant_eur, 2),
                   "score_max": max(case.get("score_max") or 0, alert["score"]), "priorite": prio}
            if prio != case["priorite"]:  # escalade : l'échéance se rapproche si la nouvelle est plus courte
                due = now() + timedelta(hours=self.delais[prio])
                if due.isoformat() < str(case.get("echeance")):
                    upd["echeance"] = due
            case = await self.store.update_case(case["id"], **upd)
            await self.store.update_alert(alert["id"], case_id=case["id"])
            await self.event(case["id"], "alerte", "Surveillance SOVRA", {
                "alerte_id": alert["id"], "reference": alert["reference"], "score": alert["score"],
                "motifs": alert["motifs"], "escalade": upd["priorite"] if prio != opened[0]["priorite"] else None,
                "pendant_validation": case["statut"] == "validation_cloture"})
            return case, False, prio == "critique" and opened[0]["priorite"] != "critique"
        prior = await self.store.list_cases(statut="clos", entite=entite, limit=50, filiale=fil)
        fraudes = sum(1 for c in prior if c.get("qualification") in QUALIF_SENSIBLES)
        prio = self.priority({"nb_alertes": 1}, alert, sanctions, fraudes)
        case = await self.store.create_case({
            "id": new_id("dos_"), "entite": entite, "titre": f"{entite} — {alert['motifs'][0]}"[:300],
            "statut": "ouvert", "priorite": prio, "score_max": alert["score"], "montant_total": round(montant_eur, 2),
            "nb_alertes": 1, "echeance": now() + timedelta(hours=self.delais[prio]), "antecedents": len(prior)})
        await self.store.update_alert(alert["id"], case_id=case["id"])
        await self.event(case["id"], "ouverture", "Surveillance SOVRA", {
            "alerte_id": alert["id"], "reference": alert["reference"], "priorite": prio,
            "antecedents": len(prior), "antecedents_fraude": fraudes})
        return case, True, prio == "critique"

    # ── Actions des analystes ────────────────────────────────────────────────
    async def _open(self, cid):
        case = await self.store.get_case(cid)
        if not case:
            raise CaseError("Dossier introuvable")
        if case["statut"] == "clos":
            raise CaseError("Dossier clos")
        return case

    async def assign(self, cid, utilisateur, par):
        case = await self._open(cid)
        upd = {"assigne_a": utilisateur}
        if case["statut"] == "ouvert":
            upd["statut"] = "en_instruction"
        case = await self.store.update_case(cid, **upd)
        await self.event(cid, "affectation", par, {"assigne_a": utilisateur})
        return case

    async def comment(self, cid, texte, par):
        await self._open(cid)
        if len(texte.strip()) < 3:
            raise CaseError("Commentaire vide")
        return await self.event(cid, "commentaire", par, {"texte": texte.strip()[:5000]})

    def needs_validation(self, case, qualification):
        return qualification in QUALIF_SENSIBLES or case["priorite"] in ("critique", "élevée")

    async def request_closure(self, cid, qualification, motif, user):
        """Clôture directe (dossier non sensible) ou demande de validation à quatre yeux par la conformité."""
        case = await self._open(cid)
        if qualification not in QUALIFICATIONS:
            raise CaseError("Qualification invalide : " + ", ".join(QUALIFICATIONS))
        if len(motif.strip()) < 15:
            raise CaseError("Motif de clôture obligatoire (15 caractères minimum)")
        if case["statut"] == "validation_cloture":
            raise CaseError("Une demande de clôture est déjà en attente de validation")
        if not self.needs_validation(case, qualification):
            return await self._close(case, qualification, motif, user.get("name"), validee_par=None), None
        a = await self.store.create_approval({
            "id": new_id("act_"), "kind": "cloture_dossier", "risk": "eleve" if case["priorite"] != "critique" else "critique",
            "title": f"Clôture du dossier {case['entite']} — {QUALIFICATIONS[qualification]}",
            "summary": f"{case['nb_alertes']} alerte(s), {euros(case['montant_total'])} (équivalent). Motif : {motif.strip()}",
            "payload": {"dossier_id": cid, "qualification": qualification, "motif": motif.strip()},
            "requested_by": user.get("name"), "assistant": "dossiers"})
        case = await self.store.update_case(cid, statut="validation_cloture", demande_id=a["id"])
        await self.event(cid, "demande_cloture", user.get("name"), {
            "qualification": qualification, "motif": motif.strip(), "demande_id": a["id"]})
        return case, a

    async def _close(self, case, qualification, motif, par, validee_par):
        await self.store.qualify_case_alerts(case["id"], qualification)
        case = await self.store.update_case(case["id"], statut="clos", qualification=qualification,
                                            motif_cloture=motif.strip(), clos_le=now(), clos_par=validee_par or par)
        await self.event(case["id"], "cloture", validee_par or par, {
            "qualification": qualification, "motif": motif.strip(), "demandee_par": par, "validee_par": validee_par})
        return case

    async def on_decision(self, approval):
        """Décision quatre yeux sur une demande de clôture."""
        p = approval.get("payload") or {}
        case = await self.store.get_case(p.get("dossier_id"))
        # la décision ne vaut que pour la demande de clôture EN COURS de ce dossier (jamais pour une demande créée
        # ailleurs avec le même identifiant de dossier)
        if not case or case["statut"] != "validation_cloture" or case.get("demande_id") != approval.get("id"):
            return
        if approval["status"] == "approuvee":
            await self._close(case, p["qualification"], p["motif"], approval.get("requested_by"), approval.get("decided_by"))
        else:
            await self.store.update_case(case["id"], statut="en_instruction", demande_id=None)
            await self.event(case["id"], "cloture_refusee", approval.get("decided_by"),
                                            {"commentaire": approval.get("comment")})

    async def link_mission(self, cid, mission, par):
        await self._open(cid)
        await self.store.update_case(cid, mission_id=mission["id"])
        await self.event(cid, "investigation", par, {"mission_id": mission["id"], "statut": "lancée"})

    async def on_mission_end(self, mission):
        cid = mission.get("dossier_id")
        if cid and await self.store.get_case(cid):
            await self.event(cid, "investigation", "Agent SOVRA", {
                "mission_id": mission["id"], "statut": mission["statut"],
                "etapes": [{"titre": s["titre"], "statut": s["statut"]} for s in mission["etapes"]],
                "rapport": (mission.get("rapport") or "")[:20000]})

    # ── Lecture, indicateurs, rapport ────────────────────────────────────────
    @staticmethod
    def decorate(case):
        due = case.get("echeance")
        late = case["statut"] != "clos" and due is not None and str(due) < now().isoformat()
        return {**case, "en_retard": late}

    async def indicators(self, filiale=None):
        cases = await self.store.list_cases(limit=5000, filiale=filiale)
        dec = [self.decorate(c) for c in cases]
        closed = [c for c in cases if c["statut"] == "clos" and c.get("clos_le")]
        durations = [(datetime.fromisoformat(str(c["clos_le"])) - datetime.fromisoformat(str(c["created_at"]))).total_seconds() / 3600
                     for c in closed]
        qualified = await self.store.qualified_alerts()
        rules = {}
        for a in qualified:
            for r in {rule_of(m) for m in a.get("motifs") or []}:
                x = rules.setdefault(r, {"qualifiees": 0, "confirmees": 0})
                x["qualifiees"] += 1
                x["confirmees"] += a["qualification"] in QUALIF_SENSIBLES
        for x in rules.values():
            x["precision"] = round(x["confirmees"] / x["qualifiees"], 3) if x["qualifiees"] else None
        return {"par_statut": {s: sum(1 for c in cases if c["statut"] == s) for s in STATUTS},
                "en_retard": sum(1 for c in dec if c["en_retard"]),
                "par_priorite": {p: sum(1 for c in cases if c["statut"] != "clos" and c["priorite"] == p) for p in DELAIS_H},
                "delai_moyen_cloture_h": round(sum(durations) / len(durations), 1) if durations else None,
                "qualifications": {q: sum(1 for c in closed if c.get("qualification") == q) for q in QUALIFICATIONS},
                "precision_regles": rules, "alertes_etiquetees": len(qualified)}

    async def report(self, cid):
        case = await self.store.get_case(cid)
        if not case:
            raise CaseError("Dossier introuvable")
        alerts, events = await self.store.alerts_for_case(cid), await self.store.list_case_events(cid)
        L = [f"# Dossier d'enquête — {case['entite']}", "",
             f"**Référence** : `{cid}` · **Statut** : {LIBELLES_STATUT[case['statut']]} · **Priorité** : {case['priorite']}  ",
             f"**Ouvert le** : {str(case['created_at'])[:16].replace('T', ' ')} UTC · **Échéance** : "
             f"{str(case.get('echeance'))[:16].replace('T', ' ')} UTC · **Affecté à** : {case.get('assigne_a') or '—'}  ",
             f"**Alertes** : {case['nb_alertes']} · **Montant cumulé** : {euros(case['montant_total'])} (équivalent) · "
             f"**Score maximal** : {proba(case['score_max'])} · **Dossiers antérieurs** : {case.get('antecedents', 0)}", ""]
        if case["statut"] == "clos":
            L += [f"**Conclusion** : {QUALIFICATIONS.get(case['qualification'], case['qualification'])} — "
                  f"{case.get('motif_cloture')} (clos par {case.get('clos_par')})", ""]
        L += ["## Alertes", "", "| Date | Référence | Score | Motifs | Montant | Contrepartie |", "|---|---|---|---|---|---|"]
        for a in alerts:
            op = (a.get("details") or {}).get("operation") or {}
            L.append(f"| {str(a['created_at'])[:16].replace('T', ' ')} | {a['reference']} | {proba(a['score'])} | "
                     f"{' ; '.join(a['motifs'])} | {op.get('montant', '')} {op.get('devise', '')} | {op.get('beneficiaire', '')} |")
        L += ["", "## Chronologie", ""]
        for e in events:
            c = e.get("contenu") or {}
            detail = {"commentaire": c.get("texte"), "affectation": f"affecté à {c.get('assigne_a')}",
                      "alerte": f"alerte {c.get('reference')} ({proba(c.get('score', 0))})",
                      "ouverture": f"ouverture (priorité {c.get('priorite')})",
                      "demande_cloture": f"demande de clôture : {QUALIFICATIONS.get(c.get('qualification'), '')} — {c.get('motif')}",
                      "cloture_refusee": f"clôture refusée : {c.get('commentaire')}",
                      "cloture": f"clôture : {QUALIFICATIONS.get(c.get('qualification'), '')} (validée par {c.get('validee_par') or '—'})",
                      "investigation": f"investigation IA {c.get('mission_id')} : {MISSION.get(c.get('statut'), c.get('statut'))}",
                      "mesure_proposee": f"mesure conservatoire proposée (quatre yeux) : {c.get('titre')}"}.get(e["type"], e["type"])
            L.append(f"- {str(e['created_at'])[:16].replace('T', ' ')} · **{e.get('auteur')}** · {detail}")
        inv = [e for e in events if e["type"] == "investigation" and (e.get("contenu") or {}).get("rapport")]
        if inv:
            L += ["", "## Rapport d'investigation (agent SOVRA)", "", inv[-1]["contenu"]["rapport"]]
        L += ["", "---", "_Dossier constitué avec l'assistance de SOVRA. Les conclusions et toute déclaration relèvent "
                     "de la décision humaine des personnes habilitées._"]
        return "\n".join(L)
