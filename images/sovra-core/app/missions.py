"""SOVRA Core · MANDATE — missions autonomes : enchaînement d'étapes d'agent, points de contrôle humains
(validation à quatre yeux), budget d'outils et de durée, rapport final en Markdown, traces d'audit.

Principe : l'agent instruit, l'humain décide. Une mission ne réalise aucune action engageante ; elle s'arrête
aux points de contrôle et ne reprend qu'après validation par une autre personne que celle qui l'a lancée.
"""
import asyncio
import logging
import os
import socket
import time
from datetime import datetime, timezone

from . import audit, groupe, notifications
from .store import new_id

# Bail d'exécution : une mission n'est exécutée que par UNE instance à la fois ; si cette instance disparaît,
# le bail expire et l'instance de traitement reprend la mission à l'étape en cours.
INSTANCE = f"{socket.gethostname()}:{os.getpid()}"
BAIL_S = 120
RENOUVELLEMENT_S = 30

MODELES = {
    "investigation-lcbft": {
        "nom": "Investigation d'alerte LCB-FT", "icone": "ShieldAlert", "roles": ["conformite", "analyste-risque"],
        "description": "Collecte les données du client, analyse l'opération signalée au regard des critères "
                       "internes, puis prépare la conclusion et, si besoin, la déclaration de soupçon.",
        "entrees": [{"nom": "client_id", "libelle": "Identifiant client", "exemple": "CL204871"},
                    {"nom": "alerte", "libelle": "Opération ou alerte à instruire",
                     "exemple": "virement de 9 800 € à 3h vers l'étranger, 7 opérations en 24h"}],
        "prompt": "Tu es enquêteur LCB-FT. Tu instruis une alerte étape par étape, factuellement, en citant "
                  "les données des systèmes et les procédures internes.",
        "budget": {"max_outils": 20, "max_secondes": 900},
        "etapes": [
            {"id": "collecte", "titre": "Collecte des données client", "outils": ["interroger_systeme"],
             "instruction": "Rassemble les données du client {client_id} : comptes et solde, dernières opérations, "
                            "alertes LCB-FT existantes et messages SWIFT récents. Présente-les en tableau."},
            {"id": "analyse", "titre": "Analyse de l'opération", "outils": ["scorer_transaction", "rechercher_documents"],
             "instruction": "Analyse l'opération suivante : {alerte}. Évalue son risque et confronte-la aux "
                            "critères de vigilance de la banque.", "validation_humaine": True},
            {"id": "conclusion", "titre": "Conclusion et suite à donner", "outils": ["rechercher_documents", "proposer_action"],
             "instruction": "Rédige la conclusion de l'investigation pour le client {client_id}. Si le soupçon est "
                            "caractérisé, propose une déclaration de soupçon (proposer_action), motivée."}]},
    "instruction-credit": {
        "nom": "Instruction de dossier de crédit", "icone": "Landmark", "roles": ["analyste-risque", "conseiller"],
        "description": "Situation du client, capacité de remboursement, conformité à la politique de crédit, "
                       "avis motivé et éventuelle dérogation soumise à validation.",
        "entrees": [{"nom": "client_id", "libelle": "Identifiant client", "exemple": "CL204871"},
                    {"nom": "demande", "libelle": "Demande de financement",
                     "exemple": "prêt de 350 000 € sur 25 ans à 3,6 %, revenus 7 200 €"}],
        "prompt": "Tu es analyste crédit. Tu instruis un dossier étape par étape et tu signales toute dérogation "
                  "à la politique de crédit.",
        "budget": {"max_outils": 16, "max_secondes": 900},
        "etapes": [
            {"id": "situation", "titre": "Situation du client", "outils": ["interroger_systeme"],
             "instruction": "Présente la situation du client {client_id} : comptes et solde, rapport du bureau de crédit."},
            {"id": "capacite", "titre": "Capacité de remboursement et score", "outils": ["simuler_pret", "scorer_credit"],
             "instruction": "Simule le prêt demandé : {demande}. Donne mensualité, coût total et taux d'endettement, "
                            "puis score le dossier (probabilité de défaut, classe, motifs principaux)."},
            {"id": "politique", "titre": "Conformité à la politique de crédit", "outils": ["rechercher_documents"],
             "instruction": "Confronte le dossier à la politique de crédit (taux d'endettement, apport, dérogation) "
                            "et liste les écarts éventuels.", "validation_humaine": True},
            {"id": "avis", "titre": "Avis motivé", "outils": ["proposer_action"],
             "instruction": "Rédige l'avis motivé sur la demande ({demande}). En cas d'écart à la politique, "
                            "propose une dérogation de crédit (proposer_action)."}]},
    "revue-kyc": {
        "nom": "Revue KYC périodique", "icone": "UserCheck", "roles": ["conformite", "conseiller"],
        "description": "Met à jour la connaissance client : données des systèmes, obligations applicables, "
                       "pièces à demander et proposition de mise à jour du dossier.",
        "entrees": [{"nom": "client_id", "libelle": "Identifiant client", "exemple": "CL204871"}],
        "prompt": "Tu réalises une revue KYC. Tu distingues données constatées, obligations et pièces manquantes.",
        "budget": {"max_outils": 12, "max_secondes": 600},
        "etapes": [
            {"id": "donnees", "titre": "Données du client", "outils": ["interroger_systeme"],
             "instruction": "Rassemble les comptes et solde, les alertes LCB-FT et le rapport du bureau de crédit "
                            "du client {client_id}."},
            {"id": "obligations", "titre": "Obligations et pièces", "outils": ["rechercher_documents"],
             "instruction": "Quelles pièces et quelles mesures de vigilance renforcée nos procédures exigent-elles "
                            "pour la revue KYC de ce client ?", "validation_humaine": True},
            {"id": "proposition", "titre": "Proposition de mise à jour", "outils": ["proposer_action"],
             "instruction": "Propose la mise à jour KYC du dossier du client {client_id} (proposer_action), "
                            "avec la liste des pièces à obtenir."}]},
}


class _Fmt(dict):
    def __missing__(self, k):
        return "{" + k + "}"


def now():
    return datetime.now(timezone.utc).isoformat()


class Missions:
    def __init__(self, store, runner, on_finish=None):
        self.store, self.runner, self._tasks, self.on_finish = store, runner, set(), on_finish
        self.catalog = None  # modèles publiés depuis le Studio (async → {id: spec}) ; branché par main.py

    async def all_models(self):
        return {**MODELES, **(await self.catalog() if self.catalog else {})}

    async def modeles_for(self, roles):
        r = set(roles)
        return [{"id": k, **{x: m[x] for x in ("nom", "icone", "description", "entrees", "budget")},
                 "version": m.get("version"), "personnalise": k not in MODELES,
                 "etapes": [{"id": e["id"], "titre": e["titre"], "validation_humaine": bool(e.get("validation_humaine"))}
                            for e in m["etapes"]]}
                for k, m in (await self.all_models()).items() if "sovra-admin" in r or r & set(m["roles"])]

    async def launch(self, modele, entrees, user, dossier_id=None, spec=None, essai=False):
        """essai=True (Studio, administrateurs) : exécute le brouillon « spec » en bac à sable — aucune action
        proposée pour de vrai, aucun point de contrôle transformé en demande."""
        if essai:
            if not spec or "sovra-admin" not in user["roles"]:
                raise PermissionError("Essai réservé aux administrateurs du Studio")
            m = spec
        else:
            m = (await self.all_models()).get(modele)
            if not m or modele not in {x["id"] for x in await self.modeles_for(user["roles"])}:
                raise PermissionError("Mission non disponible pour votre profil")
        entrees = {k: str(v).strip()[:1000] for k, v in (entrees or {}).items()}
        if missing := [e["libelle"] for e in m["entrees"] if not entrees.get(e["nom"])]:
            raise ValueError("Entrées manquantes : " + ", ".join(missing))
        mid = new_id("mis_")
        mission = {"modele": modele, "nom": m["nom"] + (" — essai" if essai else ""), "entrees": entrees,
                   "spec": m, "version_modele": m.get("version"), "essai": essai, "statut": "en_cours", "etape_courante": 0,
                   "budget": m["budget"], "consomme": {"outils": 0, "secondes": 0.0},
                   "lanceur": {**{k: user.get(k) for k in ("sub", "name", "roles", "filiale", "filiales",
                                                           "service", "passerelle") if k in user},
                               "id": groupe.identite(user)}, "lancee_le": now(),
                   "filiale": groupe.courante(),
                   "dossier_id": dossier_id,
                   "etapes": [{"id": e["id"], "titre": e["titre"], "statut": "a_faire",
                               "validation_humaine": bool(e.get("validation_humaine"))} for e in m["etapes"]]}
        await self.store.put_object("mission", mid, mission, owner=user.get("sub"))
        await audit.record("mission.lancement", user.get("name"), mid, modele=modele, dossier=dossier_id,
                           empreinte_entrees=audit.fp(entrees), version=m.get("version"), essai=essai)
        self._spawn(mid)
        return await self.store.get_object("mission", mid)

    def _spawn(self, mid):
        t = asyncio.create_task(self._execute(mid))
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)

    async def _save(self, mid, mission):
        from .store import _plus
        if mission.get("statut") != "annulee":   # annulée entre-temps (requête) : la copie de la boucle ne l'efface pas
            enreg = await self.store.get_object("mission", mid)
            if enreg and enreg.get("statut") == "annulee":
                mission.update(statut="annulee", terminee_le=enreg.get("terminee_le"), annulee_par=enreg.get("annulee_par"))
        mission["bail"] = {"instance": INSTANCE, "expire": _plus(BAIL_S)} if mission["statut"] == "en_cours" else None
        await self.store.put_object("mission", mid, {k: v for k, v in mission.items()
                                                     if k not in ("id", "owner", "created_at", "updated_at")})

    async def _heartbeat(self, mid):
        while True:
            await asyncio.sleep(RENOUVELLEMENT_S)
            await self.store.claim_object("mission", mid, INSTANCE, BAIL_S)

    async def _execute(self, mid):
        if not await self.store.claim_object("mission", mid, INSTANCE, BAIL_S):
            return  # déjà exécutée ailleurs (bail valide), ou plus « en cours »
        if groupe.actif():  # reprise par une autre instance : la mission reste dans SA filiale
            m = await self.store.get_object("mission", mid) or {}
            groupe.FILIALE.set(m.get("filiale") or groupe.siege())
        hb = asyncio.create_task(self._heartbeat(mid))
        try:
            await self._steps(mid)
        finally:
            hb.cancel()

    async def _steps(self, mid):
        mission = await self.store.get_object("mission", mid)
        m = mission.get("spec") or MODELES[mission["modele"]]  # le modèle tel qu'il était au lancement
        user, budget = mission["lanceur"], mission["budget"]
        try:
            while mission["statut"] == "en_cours" and mission["etape_courante"] < len(m["etapes"]):
                i = mission["etape_courante"]
                tpl, step = m["etapes"][i], mission["etapes"][i]
                reste_outils = budget["max_outils"] - mission["consomme"]["outils"]
                reste_s = budget["max_secondes"] - mission["consomme"]["secondes"]
                if reste_outils <= 0 or reste_s <= 0:
                    mission["statut"] = "budget_depasse"
                    break
                step.update(statut="en_cours", debut=now())
                await self._save(mid, mission)
                t0, partiel = time.time(), {}
                try:  # le budget s'applique PENDANT l'étape : outils comptés, durée bornée
                    limite = await asyncio.wait_for(self._run_step(mission, m, i, tpl, step, user, reste_outils, partiel),
                                                    timeout=reste_s)
                except asyncio.TimeoutError:
                    limite = "duree"
                    step.update(resultat=("".join(partiel.get("out", [])).strip() + "\n\n_(étape interrompue : "
                                          "durée maximale de la mission atteinte)_").strip(),
                                outils=partiel.get("outils", []), actions=partiel.get("actions", []))
                    mission["consomme"]["outils"] += len(partiel.get("outils", []))
                mission["consomme"]["secondes"] = round(mission["consomme"]["secondes"] + time.time() - t0, 1)
                step.update(statut="terminee" if limite != "duree" else "interrompue", fin=now())
                if limite:
                    step["limite"] = limite
                mission["etape_courante"] = i + 1
                latest = await self.store.get_object("mission", mid)  # annulation demandée pendant l'étape ?
                if latest and latest["statut"] == "annulee":
                    mission["statut"] = "annulee"
                elif limite in ("outils", "duree") and i + 1 < len(m["etapes"]):
                    mission["statut"] = "budget_depasse"
                elif tpl.get("validation_humaine") and i + 1 < len(m["etapes"]) and mission.get("essai"):
                    step["validation"] = {"statut": "essai", "commentaire": None,
                                          "note": "point de contrôle : en service, validation à quatre yeux ici"}
                elif tpl.get("validation_humaine") and i + 1 < len(m["etapes"]):
                    v = step.get("verification") or {}
                    alerte = " — contrôle automatique : à vérifier" if v.get("statut") not in (None, "verifie") else ""
                    a = await self.store.create_approval({
                        "id": new_id("act_"), "kind": "mission_etape", "risk": "modere",
                        "title": f"Mission « {m['nom']} » — valider l'étape « {tpl['titre']} »{alerte}",
                        "summary": (step.get("resultat") or "")[:1500], "requested_by": user.get("name"),
                        # identifiant EXPLICITE du lanceur : jamais celui de la requête en cours (la mission reprend dans
                        # la requête du validateur précédent, ou sans requête : balayage, escalade)
                        "requested_by_id": groupe.identite_demandeur(user, mission=True),
                        "assistant": f"mission:{mission['modele']}", "payload": {"mission_id": mid, "etape": tpl["id"]}})
                    step["validation"] = {"demande": a["id"], "statut": "en_attente"}
                    mission["statut"] = "en_attente_validation"
                await self._save(mid, mission)
            if mission["statut"] == "en_cours":
                mission["statut"] = "terminee"
        except Exception as e:  # la mission s'arrête proprement ; l'erreur est tracée, l'étape peut être reprise
            logging.getLogger("sovra.missions").exception("mission %s", mid)
            mission["statut"], mission["erreur"] = "erreur", str(e)[:500]
            i = mission["etape_courante"]
            if i < len(mission["etapes"]):
                mission["etapes"][i]["statut"] = "erreur"
        if mission["statut"] != "en_attente_validation":
            mission["terminee_le"] = now()
            mission["rapport"] = report(mission, mid, await self._actions(mission))
        await self._save(mid, mission)
        if mission["statut"] != "en_attente_validation":
            await self._finished(mid)

    async def _actions(self, mission):
        """Actions proposées pendant la mission, avec leur sort au moment du rapport."""
        out = []
        for s in mission["etapes"]:
            for aid in s.get("actions", []):
                a = await self.store.get_approval(aid)
                if a:
                    out.append({"id": aid, "etape": s["titre"], "titre": a["title"], "statut": a["status"],
                                "decide_par": a.get("decided_by")})
        return out

    async def _run_step(self, mission, m, i, tpl, step, user, max_tools, partiel):
        prev = "\n\n".join(f"### Étape {j + 1} — {s['titre']}\n{(s.get('resultat') or '')[:3000]}"
                           for j, s in enumerate(mission["etapes"][:i]))
        consignes = [f"- {(s.get('validation') or {}).get('par')} (après « {s['titre']} ») : {s['validation']['commentaire']}"
                     for s in mission["etapes"][:i] if (s.get("validation") or {}).get("commentaire")]
        entrees = "\n".join(f"- {k} : {v}" for k, v in mission["entrees"].items())
        context = (f"MISSION : {m['nom']}. Données d'entrée :\n{entrees}\n\n"
                   + (f"Résultats des étapes précédentes :\n{prev}\n\n" if prev else "")
                   + ("Consignes des valideurs humains, à appliquer en priorité :\n" + "\n".join(consignes) + "\n\n"
                      if consignes else "")
                   + f"Tu réalises UNIQUEMENT l'étape {i + 1}/{len(m['etapes'])} : « {tpl['titre']} ». "
                     "Sois concis et factuel ; termine par les points d'attention.")
        spec = {"name": f"Mission · {m['nom']}", "prompt": m["prompt"], "tools": tpl["outils"], "roles": m["roles"]}
        instruction = tpl["instruction"].format_map(_Fmt(mission["entrees"]))
        out, outils, actions, sources, limite = [], [], [], [], None
        partiel.update(out=out, outils=outils, actions=actions)
        async for ev in self.runner.run(None, [{"role": "user", "content": instruction}], user, spec=spec,
                                        context=context, max_steps=4, origin=f"mission:{mission.get('id', '')}",
                                        sandbox=bool(mission.get("essai")),
                                        max_tools=max_tools, mission={"id": mission.get("id"), "etape": tpl["id"]}):
            if ev["type"] == "token":
                out.append(ev["text"])
            elif ev["type"] == "tool_call":
                outils.append({"nom": ev["name"], "parametres": ev["arguments"]})
            elif ev["type"] == "tool_result" and outils:
                outils[-1]["resume"] = ev["summary"]
                if ev.get("cache"):
                    outils[-1]["cache"] = True
                if ev["name"] == "proposer_action" and (ev.get("data") or {}).get("statut") == "en_attente":
                    if ev["data"]["id"] not in actions:
                        actions.append(ev["data"]["id"])
            elif ev["type"] == "verification":
                step["verification"] = {"statut": ev.get("statut"), "citations": ev.get("citations", []),
                                        "chiffres_non_verifies": ev.get("chiffres_non_verifies", [])}
            elif ev["type"] == "sources":
                sources = [{"n": s["n"], "titre": s.get("titre"), "section": s.get("section"), "doc_id": s.get("doc_id")}
                           for s in ev["sources"]]
            elif ev["type"] == "done":
                step["trace_id"] = ev.get("trace_id")
                limite = ev.get("limite")
            elif ev["type"] == "error":
                raise RuntimeError(ev["message"])
        mission["consomme"]["outils"] += sum(1 for o in outils if not o.get("cache") and "budget" not in o.get("resume", ""))
        step.update(resultat="".join(out).strip(), outils=outils, sources=sources, actions=actions)
        return limite if limite == "outils" else None

    async def on_decision(self, approval):
        """Appelé après une décision « quatre yeux » sur un point de contrôle de mission."""
        mid = (approval.get("payload") or {}).get("mission_id")
        mission = mid and await self.store.get_object("mission", mid)
        if not mission or mission["statut"] != "en_attente_validation":
            return
        step = next(s for s in mission["etapes"] if (s.get("validation") or {}).get("demande") == approval["id"])
        step["validation"].update(statut=approval["status"], par=approval.get("decided_by"),
                                  le=approval.get("decided_at"), commentaire=approval.get("comment"))
        if approval["status"] == "approuvee":
            mission["statut"] = "en_cours"
            await self._save(mid, mission)
            self._spawn(mid)
        else:
            mission.update(statut="arretee", terminee_le=now())
            mission["rapport"] = report(mission, mid, await self._actions(mission))
            await self._save(mid, mission)
            await self._finished(mid)

    async def _finished(self, mid):
        m = await self.store.get_object("mission", mid)
        await notifications.notify("mission.fin", f"Mission « {m['nom']} » : {STATUTS.get(m['statut'], m['statut'])}",
                                   m.get("erreur") or "Le rapport est disponible.", utilisateur=m["lanceur"].get("sub"),
                                   lien=f"agents?mission={mid}", niveau="alerte" if m["statut"] in ("erreur", "budget_depasse")
                                   else "info", cle=f"mis:{mid}:{m['statut']}:{m.get('reprises', 0)}")
        await audit.record("mission.fin", m.get("annulee_par") or "Agent SOVRA", mid, statut=m["statut"],
                           outils=m["consomme"]["outils"],
                           empreinte_rapport=audit.fp(m.get("rapport") or ""))
        if self.on_finish:
            try:
                await self.on_finish(await self.store.get_object("mission", mid))
            except Exception:  # le rattachement au dossier ne doit jamais casser la mission
                pass

    async def cancel(self, mid, user=None):
        mission = await self.store.get_object("mission", mid)
        if mission and mission["statut"] in ("en_cours", "en_attente_validation"):
            mission.update(statut="annulee", terminee_le=now(), annulee_par=(user or {}).get("name"))
            mission["rapport"] = report(mission, mid, await self._actions(mission))
            await self._save(mid, mission)
            await self._finished(mid)
        return mission

    async def resume(self, mid, user):
        """Reprise d'une mission en erreur, à l'étape qui a échoué (les étapes réussies sont conservées)."""
        mission = await self.store.get_object("mission", mid)
        if not mission or mission["statut"] != "erreur":
            raise ValueError("Seule une mission en erreur peut être reprise")
        step = mission["etapes"][mission["etape_courante"]]
        step.update(statut="a_faire")
        mission["reprises"] = mission.get("reprises", 0) + 1
        mission.update(statut="en_cours", erreur=None, rapport=None, terminee_le=None)
        await self.store.put_object("mission", mid, {**{k: v for k, v in mission.items() if k not in (
            "id", "owner", "created_at", "updated_at")}, "bail": None})
        await audit.record("mission.reprise", user.get("name"), mid, etape=step["id"], reprise=mission["reprises"])
        self._spawn(mid)
        return await self.store.get_object("mission", mid)

    async def sweep(self):
        """Reprend les missions « en cours » dont le bail a expiré (instance arrêtée ou disparue)."""
        from .store import _bail_libre
        n = 0
        for o in await self.store.list_objects("mission", 500):
            if o["statut"] == "en_cours" and _bail_libre(o.get("bail"), None):
                self._spawn(o["id"])
                n += 1
        return n

    async def recover(self):  # compatibilité
        return await self.sweep()

    def start(self, every_s=RENOUVELLEMENT_S):
        async def loop():
            while True:
                try:
                    await self.sweep()
                except Exception:
                    logging.getLogger("sovra.missions").exception("reprise des missions")
                await asyncio.sleep(every_s)
        self._sweeper = asyncio.create_task(loop())

    def stop(self):
        if t := getattr(self, "_sweeper", None):
            t.cancel()


STATUTS = {"en_cours": "en cours", "en_attente_validation": "en attente de validation humaine", "terminee": "terminée",
           "arretee": "arrêtée (validation refusée)", "annulee": "annulée", "budget_depasse": "arrêtée (budget dépassé)",
           "erreur": "en erreur", "a_faire": "non réalisée", "interrompue": "interrompue", "en_attente": "en attente", "approuvee": "approuvée", "rejetee": "rejetée"}
LIMITES = {"outils": "Budget d'appels d'outils atteint pendant l'étape : réponse établie avec les éléments obtenus.",
           "etapes": "Nombre maximal d'échanges atteint pendant l'étape : réponse établie avec les éléments obtenus.",
           "duree": "Durée maximale de la mission atteinte : étape interrompue, résultat partiel."}
VERIF = {"verifie": "✅ vérifiée", "a_verifier": "⚠️ à vérifier", "non_source": "⚠️ non sourcée", "erreur": "❌ erreur"}


def report(mission, mid, actions=()):
    """Rapport final, lisible par un comité ou un auditeur."""
    L = [f"# {mission['nom']}", "",
         f"**Référence** : `{mid}` · **Statut** : {STATUTS.get(mission['statut'], mission['statut'])}  ",
         f"**Lancée par** : {mission['lanceur'].get('name')} le {mission['lancee_le'][:16].replace('T', ' ')} UTC  ",
         f"**Consommation** : {mission['consomme']['outils']} appel(s) d'outils / {mission['budget']['max_outils']} · "
         f"{mission['consomme']['secondes']} s / {mission['budget']['max_secondes']} s", "",
         "## Données d'entrée", "", "| Champ | Valeur |", "|---|---|",
         *[f"| {k} | {v} |" for k, v in mission["entrees"].items()], ""]
    if mission.get("essai"):
        L[1:1] = ["", "> 🧪 **Essai du Studio (bac à sable)** : aucune action n'a été proposée pour de vrai et les points "
                      "de contrôle n'ont créé aucune demande. Ce rapport ne vaut pas instruction du dossier."]
    if mission.get("erreur"):
        L += [f"> ❌ Erreur : {mission['erreur']}", ""]
    for n, s in enumerate(mission["etapes"], 1):
        L += [f"## Étape {n} — {s['titre']}", ""]
        if s["statut"] not in ("terminee", "interrompue"):
            L += [f"_Étape {STATUTS.get(s['statut'], s['statut'])}._", ""]
            continue
        if s.get("limite"):
            L += [f"> ⚠️ {LIMITES.get(s['limite'], s['limite'])}", ""]
        v = s.get("verification") or {}
        L += [f"_Contrôle automatique de la réponse : {VERIF.get(v.get('statut'), 'non disponible')}_", "",
              s.get("resultat") or "_(aucun contenu)_", ""]
        if s.get("outils"):
            L += ["**Outils utilisés** : " + " ; ".join(f"`{o['nom']}` → {o.get('resume', '')}" for o in s["outils"]), ""]
        if s.get("sources"):
            L += ["**Sources** : " + " ; ".join(f"[{x['n']}] {x['titre']}" for x in s["sources"]), ""]
        if (val := s.get("validation")) and val["statut"] == "essai":
            L += [f"**Point de contrôle** : {val['note']} (essai : non exercé)", ""]
        elif val:
            txt = f"**Validation humaine** : {STATUTS.get(val['statut'], val['statut'])}"
            if val.get("par"):
                txt += f" par {val['par']}" + (f" — « {val['commentaire']} »" if val.get("commentaire") else "")
            L += [txt, ""]
        if s.get("trace_id"):
            L += [f"<sub>Trace d'exécution : `{s['trace_id']}`</sub>", ""]
    if actions:
        L += ["## Actions proposées", "", "| Référence | Étape | Action | Statut |", "|---|---|---|---|",
              *[f"| `{a['id']}` | {a['etape']} | {a['titre']} | {STATUTS.get(a['statut'], a['statut'])}"
                f"{' par ' + a['decide_par'] if a.get('decide_par') else ''} |" for a in actions], ""]
        if any(a["statut"] == "en_attente" for a in actions):
            L += ["_Les actions en attente restent soumises au circuit de décision, indépendamment de la mission._", ""]
    L += ["---", "_Document produit avec l'assistance d'un système d'IA (SOVRA). Il prépare la décision ; "
                 "toute action engageante reste soumise à validation humaine._"]
    return "\n".join(L)
